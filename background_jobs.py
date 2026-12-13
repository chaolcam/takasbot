import asyncio
import json
import logging
import uuid

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
from delivery_limits import delivery_slot
from upload_progress import schedule_progress

logger = logging.getLogger(__name__)


async def enqueue(conn, key, kind, payload):
    """Save work in the caller's transaction; an in-flight change gets another pass."""
    await conn.execute('''
        INSERT INTO background_jobs (job_key, kind, payload, priority)
        VALUES ($1, $2, $3::jsonb, CASE $2 WHEN 'report_card' THEN 0 WHEN 'takedown_card' THEN 0 WHEN 'delete_archive' THEN 1 WHEN 'user_notice' THEN 2 WHEN 'upload' THEN 3 ELSE 4 END)
        ON CONFLICT (job_key) DO UPDATE SET payload = EXCLUDED.payload,
            generation = background_jobs.generation + 1,
            status = CASE WHEN background_jobs.status = 'running' THEN 'running' ELSE 'pending' END,
            run_after = NOW(), attempts = 0, finished_at = NULL
    ''', key, kind, json.dumps(payload))


async def claim_job(pool):
    async with pool.acquire() as conn:
        await conn.execute("UPDATE background_jobs SET status = 'pending', lease_until = NULL, lease_token = NULL WHERE status = 'running' AND lease_until < NOW()")
        return await conn.fetchrow('''
            UPDATE background_jobs SET status = 'running', lease_until = NOW() + INTERVAL '2 minutes', lease_token = $1,
                attempts = attempts + 1
            WHERE id = (
                SELECT id FROM background_jobs
                WHERE status = 'pending' AND run_after <= NOW()
                ORDER BY priority, run_after, id FOR UPDATE SKIP LOCKED LIMIT 1
            ) RETURNING *
        ''', uuid.uuid4().hex)


async def complete_job(pool, job, result=None):
    async with pool.acquire() as conn:
        await conn.execute('''
            UPDATE background_jobs SET
                status = CASE WHEN generation = $2 THEN 'done' ELSE 'pending' END,
                finished_at = CASE WHEN generation = $2 THEN NOW() ELSE NULL END,
                lease_until = NULL, run_after = NOW(), last_error = NULL, result = $4::jsonb
            WHERE id = $1 AND status = 'running' AND lease_token = $3
        ''', job['id'], job['generation'], job['lease_token'], json.dumps(result) if result is not None else None)


async def fail_job(pool, job, error, delay=30, permanent=False):
    async with pool.acquire() as conn:
        await conn.execute('''
            UPDATE background_jobs SET status = CASE WHEN generation <> $2 THEN 'pending'
                WHEN $5 THEN 'failed' ELSE 'pending' END,
                run_after = NOW() + ($3 * INTERVAL '1 second'), lease_until = NULL,
                last_error = $4 WHERE id = $1 AND status = 'running' AND lease_token = $6
        ''', job['id'], job['generation'], delay, str(error)[:1000], permanent, job['lease_token'])


async def update_report_card(bot, pool, message_id):
    async with pool.acquire() as conn:
        case = await conn.fetchrow('''
            SELECT c.message_id, c.card_message_id, c.status, c.last_action, c.decided_by, c.decided_at,
                   c.warning_applied, c.card_is_text, m.category, COALESCE(c.uploader_id, m.uploader_id) AS uploader_id,
                   u.warnings, u.is_banned, m.is_available,
                   (SELECT status FROM background_jobs WHERE job_key = 'delete:' || c.message_id::text) AS delete_status,
                   COUNT(r.user_id) FILTER (WHERE r.active) AS reports,
                   COUNT(r.user_id) FILTER (WHERE r.active AND r.reason = 'pedo') AS pedo,
                   COUNT(r.user_id) FILTER (WHERE r.active AND r.reason = 'cat') AS cat,
                   COUNT(r.user_id) FILTER (WHERE r.active AND r.reason = 'spam') AS spam
            FROM report_cases c LEFT JOIN media_hashes m ON m.message_id = c.message_id
            LEFT JOIN users u ON u.user_id = COALESCE(c.uploader_id, m.uploader_id)
            LEFT JOIN media_reports r ON r.message_id = c.message_id
            WHERE c.message_id = $1 GROUP BY c.message_id, m.category, m.uploader_id, m.is_available, u.warnings, u.is_banned
        ''', message_id)
        history = await conn.fetch('''SELECT reason,approved,actor,reversed_at FROM report_decisions
            WHERE message_id=$1 ORDER BY id DESC LIMIT 5''', message_id)
    if not case:
        return
    import html
    category = html.escape(case['category'] or '-')
    status = 'Silindi' if case['status'] == 'deleted' else ('Yayında' if case['is_available'] else 'Gönderimi durduruldu')
    action_names = {'auto_pedo': 'Ciddi şikâyetle geçici durduruldu', 'threshold_removed': 'Eski otomatik durdurma kaldırıldı', 'undo': 'Karar geri alındı',
                    'hide': 'Yönetici durdurdu', 'restore': 'Yönetici yeniden açtı', 'delete': 'Yönetici kalıcı silme istedi',
                    'approved_cat': 'Kategori düzeltildi', 'rejected_cat': 'Kategori şikâyeti reddedildi',
                    'approved_spam': 'Spam şikâyeti onaylandı', 'rejected_spam': 'Spam şikâyeti reddedildi',
                    'approved_pedo': 'İstismar şikâyeti onaylandı', 'rejected_pedo': 'İstismar şikâyeti reddedildi'}
    last_action = action_names.get(case['last_action'], 'Henüz karar verilmedi')
    actor = f" · Yetkili: <code>{case['decided_by']}</code>" if case['decided_by'] else ''
    action_time = f" · {case['decided_at'].strftime('%d.%m.%Y %H:%M')}" if case['decided_at'] else ''
    text = (f"🚨 <b>İçerik şikâyetleri</b>\n\n"
            f"🆔 İçerik: <code>{message_id}</code>\n"
            f"📂 Kategori: {category}\n👤 Yükleyen: <code>{case['uploader_id'] or 0}</code>\n"
            f"📌 Bekleyen sebepler: {', '.join(label for key, label in [('pedo', 'İstismar'), ('cat', 'Yanlış kategori'), ('spam', 'Spam/kalitesiz')] if case[key]) or 'Yok'}\n"
            f"⚠️ Kullanıcı uyarısı: {case['warnings'] or 0}/5 · {'Banlı' if case['is_banned'] else 'Banlı değil'}\n"
            f"Durum: <b>{status}</b>\n"
            f"Son karar: <b>{last_action}</b>{actor}{action_time}")
    if history:
        labels = {'cat': 'Kategori', 'spam': 'Spam', 'pedo': 'İstismar'}
        lines = [f"{labels.get(d['reason'], 'Şikâyet')}: {'geri alındı' if d['reversed_at'] else ('onaylandı' if d['approved'] else 'reddedildi')} · <code>{d['actor']}</code>" for d in history]
        text += '\n📋 <b>Kararlar:</b>\n' + '\n'.join(lines)
    if case['status'] == 'deleted':
        delete_state = {'done': 'Arşivden silindi', 'failed': 'Arşivden silinemedi; kontrol gerekiyor'}.get(case['delete_status'], 'Arşivden silinmesi bekleniyor')
        text += f'\n🗑 {delete_state}'
    decisions = []
    archive_id = str(config.CONTENT_GROUP_ID)
    if case['pedo'] and archive_id.startswith('-100') and archive_id[4:].isdigit() and case['status'] != 'deleted':
        decisions.append([InlineKeyboardButton(text='🔎 Arşivdeki içeriği incele',
                                               url=f'https://t.me/c/{archive_id[4:]}/{message_id}')])
    for reason, label in [('cat', 'Kategori'), ('spam', 'Spam'), ('pedo', 'İstismar')]:
        if case[reason]:
            decisions.append([InlineKeyboardButton(text=f'✅ {label} onayla', callback_data=f'decision_ok_{reason}_{message_id}'),
                              InlineKeyboardButton(text=f'❌ {label} reddet', callback_data=f'decision_no_{reason}_{message_id}')])
    markup = InlineKeyboardMarkup(inline_keyboard=decisions + [
        [InlineKeyboardButton(text='🔐 Yönetici işlemleri', callback_data=f'case_admin_{message_id}')],
    ])
    text_only = bool(case['pedo']) or case['last_action'] == 'approved_pedo'
    if text_only:
        text += '\n🔒 Hassas şikâyet: içerik log grubuna kopyalanmaz.'
    old_card_id = case['card_message_id']
    if case['card_message_id'] and bool(case['card_is_text']) == text_only:
        try:
            try:
                if text_only:
                    await bot.edit_message_text(chat_id=config.LOG_CHANNEL_ID, message_id=case['card_message_id'],
                                                text=text, reply_markup=markup, parse_mode='HTML')
                else:
                    await bot.edit_message_caption(chat_id=config.LOG_CHANNEL_ID, message_id=case['card_message_id'],
                                                   caption=text, reply_markup=markup, parse_mode='HTML')
            except TelegramBadRequest as exc:
                error = str(exc).lower()
                if 'there is no caption' not in error and 'message can not be edited' not in error:
                    raise
                # Older versions sent text cards; replace them with a media card below.
                case = dict(case)
                case['card_message_id'] = None
            else:
                return
        except TelegramBadRequest as exc:
            error = str(exc).lower()
            if 'message is not modified' in error:
                return
            if 'message to edit not found' not in error:
                raise
    if text_only:
        sent = await bot.send_message(config.LOG_CHANNEL_ID, text, reply_markup=markup,
                                      parse_mode='HTML', protect_content=False)
    else:
        try:
            sent = await bot.copy_message(chat_id=config.LOG_CHANNEL_ID, from_chat_id=config.CONTENT_GROUP_ID,
                                          message_id=message_id, caption=text, reply_markup=markup,
                                          parse_mode='HTML', protect_content=False)
        except TelegramBadRequest:
            # Keep moderation available if the original archive message is no longer accessible.
            sent = await bot.send_message(config.LOG_CHANNEL_ID, text, reply_markup=markup,
                                          parse_mode='HTML', protect_content=False)
            text_only = True
    async with pool.acquire() as conn:
        await conn.execute('UPDATE report_cases SET card_message_id = $2, card_is_text = $3 WHERE message_id = $1', message_id, sent.message_id, text_only)
    if old_card_id and old_card_id != sent.message_id:
        try:
            await bot.delete_message(config.LOG_CHANNEL_ID, old_card_id)
        except TelegramBadRequest:
            logger.warning('Eski şikâyet kartı silinemedi: %s', old_card_id)


async def update_takedown_card(bot, pool, request_id):
    from html import escape
    import re
    async with pool.acquire() as conn:
        row = await conn.fetchrow('SELECT * FROM takedown_requests WHERE id = $1', request_id)
    if not row:
        return
    labels = {'open': 'Bekliyor', 'review': 'İnceleniyor', 'done': 'Sonuçlandırıldı', 'closed': 'Kapatıldı'}
    actor = f"\nYetkili: <code>{row['decided_by']}</code>" if row['decided_by'] else ''
    text = (f"🗑 <b>İçerik Kaldırma Talebi #{request_id}</b>\n"
            f"👤 Kullanıcı: <code>{row['user_id']}</code>\n"
            f"📌 Durum: <b>{labels.get(row['status'], 'Bekliyor')}</b>{actor}\n\n"
            f"{escape(row['details'])}")
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='🔎 İnceleniyor', callback_data=f'takedown_review_{request_id}')],
        [InlineKeyboardButton(text='✅ Sonuçlandır', callback_data=f'takedown_done_{request_id}'),
         InlineKeyboardButton(text='❌ Kapat', callback_data=f'takedown_closed_{request_id}')],
    ])
    chat = str(config.CONTENT_GROUP_ID)
    match = re.search(r'https?://t\.me/c/(\d+)/(\d+)(?:/(\d+))?', row['details'])
    if match and chat.startswith('-100') and match.group(1) == chat[4:]:
        message_id=int(match.group(3) or match.group(2))
        async with pool.acquire() as conn:
            exists = await conn.fetchval('SELECT EXISTS(SELECT 1 FROM media_hashes WHERE message_id=$1)',message_id)
        if exists:
            text += f'\n\n🔎 Eşleşen içerik: <code>{message_id}</code>'
            markup.inline_keyboard.insert(0,[InlineKeyboardButton(text='🔎 İçeriği arşivde gör',url=f'https://t.me/c/{chat[4:]}/{message_id}')])
            markup.inline_keyboard.insert(1,[InlineKeyboardButton(text='⏸ Gönderimi durdur (kurucu)',callback_data=f'takedownhide_{request_id}_{message_id}')])
        else:
            text += '\n\n⚠️ Bağlantı arşivde eşleşmedi; elle incelenmeli.'
    if row['card_message_id']:
        try:
            await bot.edit_message_text(text=text, chat_id=config.LOG_CHANNEL_ID,
                message_id=row['card_message_id'], reply_markup=markup, parse_mode='HTML')
            return
        except TelegramBadRequest as exc:
            error = str(exc).lower()
            if 'message is not modified' in error:
                return
            if 'message to edit not found' not in error:
                raise
            async with pool.acquire() as conn:
                await conn.execute('UPDATE takedown_requests SET card_message_id = NULL WHERE id = $1 AND card_message_id = $2', request_id, row['card_message_id'])
    sent = await bot.send_message(config.LOG_CHANNEL_ID, text, reply_markup=markup,
                                  parse_mode='HTML', protect_content=False)
    async with pool.acquire() as conn:
        await conn.execute('UPDATE takedown_requests SET card_message_id = $2 WHERE id = $1', request_id, sent.message_id)


async def run_worker(bot, pool):
    while True:
        try:
            from runtime_health import mark
            mark('worker')
            job = await claim_job(pool)
            if not job:
                await asyncio.sleep(1)
                continue
            payload = job['payload']
            if isinstance(payload, str):
                payload = json.loads(payload)
            try:
                result = None
                if job['kind'] == 'report_card':
                    await update_report_card(bot, pool, int(payload['message_id']))
                elif job['kind'] == 'takedown_card':
                    await update_takedown_card(bot, pool, int(payload['request_id']))
                elif job['kind'] == 'upload':
                    from upload_jobs import process_upload
                    async with delivery_slot():
                        result = await process_upload(bot, pool, job['job_key'], payload)
                elif job['kind'] in ('broadcast', 'user_notice'):
                    await bot.send_message(int(payload['user_id']), payload['text'], parse_mode='HTML')
                elif job['kind'] == 'delete_archive':
                    try:
                        await bot.delete_message(chat_id=config.CONTENT_GROUP_ID, message_id=int(payload['message_id']))
                    except TelegramBadRequest as exc:
                        if 'message to delete not found' not in str(exc).lower():
                            raise
                else:
                    raise ValueError('Unknown background job kind')
            except TelegramRetryAfter as exc:
                await fail_job(pool, job, exc, int(exc.retry_after) + 1)
            except TelegramForbiddenError as exc:
                await fail_job(pool, job, exc, permanent=True)
            except Exception as exc:
                logger.exception('Background job %s failed', job['id'])
                await fail_job(pool, job, exc, min(300, 2 ** min(job['attempts'], 8)), job['attempts'] >= 10)
            else:
                await complete_job(pool, job, result)
            if job['kind'] == 'delete_archive':
                async with pool.acquire() as conn:
                    await enqueue(conn, f"report:{int(payload['message_id'])}", 'report_card', {'message_id': int(payload['message_id'])})
            if job['kind'] == 'upload':
                schedule_progress(bot, pool, payload)
            await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('Background worker failure')
            await asyncio.sleep(5)
