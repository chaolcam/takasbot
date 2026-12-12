from aiogram import Router, F, BaseMiddleware
from background_jobs import enqueue
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from asyncpg import Pool
import config
import re
import logging
import uuid

from keyboards.inline import (
    get_report_reasons_menu, 
    get_report_menu, 
    get_admin_report_menu, 
    get_admin_report_category_menu, 
    get_admin_delete_menu
    , get_sub_categories
)
from handlers.upload import award_media_tokens

logger = logging.getLogger(__name__)

router = Router()

class ModeratorGuard(BaseMiddleware):
    async def __call__(self, handler, event, data):
        action = event.data or ""
        if action.startswith(("case_", "decision_", "casecat_", "recover_", "undo_")) and (not event.message or event.message.chat.id != config.LOG_CHANNEL_ID):
            return await event.answer("Bu işlem yalnızca yönetici kanalında kullanılabilir.", show_alert=True)
        if action == "admin_delete_media" and (not event.message or event.message.chat.id != config.CONTENT_GROUP_ID):
            return await event.answer("Bu işlem yalnızca içerik arşivinde kullanılabilir.", show_alert=True)
        protected = ("admrep_", "admcat_", "admin_delete_media", "app_", "rej_", "appg_", "rejg_", "case_", "decision_", "casecat_", "recover_", "undo_")
        if action.startswith(protected) and event.from_user.id != config.ADMIN_ID:
            if action.startswith(('case_', 'recover_', 'undo_', 'admin_delete_media')) and not action.startswith('case_menu_'):
                return await event.answer('Bu işlem yalnızca bot sahibine açıktır.', show_alert=True)
            async with data["db"].acquire() as conn:
                is_mod = await conn.fetchval("SELECT is_mod FROM users WHERE user_id = $1", event.from_user.id)
            if not is_mod:
                return await event.answer("Bu işlem yalnızca yöneticiler içindir.", show_alert=True)
        return await handler(event, data)

router.callback_query.outer_middleware(ModeratorGuard())

# --- ŞİKAYET ET (REPORT) AŞAMA 1 ---
@router.callback_query(F.data.startswith("report_"))
async def start_report(call: CallbackQuery):
    reported_msg_id = int(call.data.split("_")[1])
    await call.message.edit_caption(
        caption="⚠️ <b>İçerik Şikâyeti</b>\n\nLütfen bir sebep seçin. Aynı içerik için tek bir aktif şikâyet sayılır.",
        reply_markup=get_report_reasons_menu(reported_msg_id),
        parse_mode="HTML"
    )

@router.callback_query(F.data.startswith("cancel_rep_"))
async def cancel_report(call: CallbackQuery):
    reported_msg_id = int(call.data.split("_")[2])
    await call.message.edit_caption(caption="\u200b", reply_markup=get_report_menu(reported_msg_id))

# --- ŞİKAYET ET AŞAMA 2 (SEBEP SEÇİMİ) ---
@router.callback_query(F.data.startswith("rep_"))
async def handle_report_reason(call: CallbackQuery, db: Pool):
    parts = call.data.split("_")
    if len(parts) != 3 or parts[1] not in ("pedo", "cat", "spam") or not parts[2].isdigit():
        return await call.answer("Geçersiz şikâyet.", show_alert=True)
    reason, message_id, user_id = parts[1], int(parts[2]), call.from_user.id
    async with db.acquire() as conn:
        async with conn.transaction():
            media = await conn.fetchrow('SELECT message_id, is_available, uploader_id FROM media_hashes WHERE message_id = $1 FOR UPDATE', message_id)
            if not media:
                return await call.answer("İçerik artık arşivde bulunmuyor.", show_alert=True)
            seen = await conn.fetchval('SELECT 1 FROM user_seen_media WHERE user_id = $1 AND message_id = $2', user_id, message_id)
            if not seen:
                return await call.answer("Yalnızca size gönderilen içeriği şikâyet edebilirsiniz.", show_alert=True)
            await conn.execute("INSERT INTO report_cases (message_id, uploader_id) VALUES ($1, $2) ON CONFLICT DO NOTHING", message_id, media['uploader_id'])
            inserted = await conn.fetchval('''
                INSERT INTO media_reports (message_id, user_id, reason, active)
                VALUES ($1, $2, $3, TRUE)
                ON CONFLICT (message_id, user_id) DO UPDATE SET reason = EXCLUDED.reason,
                    active = TRUE, created_at = NOW() WHERE NOT media_reports.active
                RETURNING user_id
            ''', message_id, user_id, reason)
            if not inserted:
                return await call.answer("Bu içerik için şikâyetiniz zaten kayıtlı.", show_alert=True)
            if reason == 'pedo':
                if media['is_available'] and media['uploader_id']:
                    await enqueue(conn, f'report-notify:{message_id}', 'user_notice', {
                        'user_id': media['uploader_id'],
                        'text': 'Yüklediğiniz bir içeriğin gönderimi, alınan şikâyetler nedeniyle inceleme için geçici olarak durduruldu.'
                    })
                await conn.execute('UPDATE media_hashes SET is_available = FALSE WHERE message_id = $1', message_id)
                await conn.execute("UPDATE report_cases SET status = 'hidden', last_action = 'auto_pedo', decided_by = NULL, decided_at = NOW(), updated_at = NOW() WHERE message_id = $1", message_id)
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})
    await call.answer("Şikâyetiniz kaydedildi. Teşekkürler.", show_alert=True)
    try:
        await call.message.delete()
    except Exception:
        logger.warning("Şikâyet eden kullanıcının medya mesajı silinemedi", exc_info=True)


@router.callback_query(F.data.startswith("case_"))
async def process_report_case(call: CallbackQuery, db: Pool):
    parts = call.data.split("_")
    if len(parts) != 3 or parts[1] not in ("hide", "restore", "delete", "erase", "preview", "warn", "unwarn", "ban", "unban", "menu", "admin", "history") or not parts[2].isdigit():
        return await call.answer("Geçersiz işlem.", show_alert=True)
    action, message_id = parts[1], int(parts[2])
    if action == 'menu':
        async with db.acquire() as conn:
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})
        return await call.answer('Şikâyet kartı yenileniyor.')
    if action == 'admin':
        async with db.acquire() as conn:
            case = await conn.fetchrow('SELECT warning_applied,uploader_id FROM report_cases WHERE message_id=$1', message_id)
            banned = await conn.fetchval('SELECT is_banned FROM users WHERE user_id=$1', case['uploader_id']) if case and case['uploader_id'] else False
        if not case:
            return await call.answer('Şikâyet kaydı bulunamadı.', show_alert=True)
        buttons = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text='⏸ Gönderimi durdur', callback_data=f'case_hide_{message_id}'), InlineKeyboardButton(text='📤 Geri yükle', callback_data=f'case_restore_{message_id}')],
            [InlineKeyboardButton(text='↩️ Uyarıyı kaldır' if case['warning_applied'] else '⚠️ Uyar', callback_data=f"case_{'unwarn' if case['warning_applied'] else 'warn'}_{message_id}"), InlineKeyboardButton(text='🔓 Ban kaldır' if banned else '🚫 Banla', callback_data=f"case_{'unban' if banned else 'ban'}_{message_id}")],
            [InlineKeyboardButton(text='📋 Kararları geri al', callback_data=f'case_history_{message_id}')],
            [InlineKeyboardButton(text='🔙 Şikâyet kartı', callback_data=f'case_menu_{message_id}')],
        ])
        await call.message.edit_reply_markup(reply_markup=buttons)
        return await call.answer('Yönetici işlemleri')
    if action == 'history':
        async with db.acquire() as conn:
            decisions = await conn.fetch('SELECT id, reason, approved FROM report_decisions WHERE message_id=$1 AND reversed_at IS NULL ORDER BY id DESC LIMIT 15', message_id)
        labels = {'cat': 'Kategori', 'spam': 'Spam', 'pedo': 'İstismar'}
        buttons = [[InlineKeyboardButton(text=f"↩️ {labels.get(d['reason'], d['reason'])} {'onayı' if d['approved'] else 'reddi'} #{d['id']}", callback_data=f"undo_{d['id']}_{message_id}")] for d in decisions]
        buttons.append([InlineKeyboardButton(text='🔙 Yönetim', callback_data=f'case_admin_{message_id}')])
        await call.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        return await call.answer('Geri alınacak kararı seçin.' if decisions else 'Geri alınacak kayıtlı karar yok.')
    if action == 'restore':
        async with db.acquire() as conn:
            media = await conn.fetchrow('SELECT main_category FROM media_hashes WHERE message_id=$1', message_id)
        if not media:
            return await call.answer('İçerik arşivde mevcut değil; eski silinmiş dosyalar geri getirilemeyebilir.', show_alert=True)
        cats = get_sub_categories(media['main_category'])
        buttons = [[InlineKeyboardButton(text=cat, callback_data=f'recover_{i}_{message_id}')] for i, cat in enumerate(cats)]
        buttons.append([InlineKeyboardButton(text='🔙 Yönetim', callback_data=f'case_admin_{message_id}')])
        await call.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        return await call.answer('İçeriğin yayınlanacağı kategoriyi seçin.')
    if action == 'delete':
        buttons = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text='⏸ Evet, gönderimi durdur', callback_data=f'case_erase_{message_id}')],
            [InlineKeyboardButton(text='🔙 Vazgeç', callback_data=f'case_menu_{message_id}')],
        ])
        await call.message.edit_reply_markup(reply_markup=buttons)
        return await call.answer('İçeriğin gönderimi durdurulacak; onaylayın.', show_alert=True)
    if action in ('warn', 'unwarn', 'ban', 'unban'):
        return await moderate_case_user(call, db, message_id, action)
    if action == 'preview':
        try:
            await call.bot.copy_message(chat_id=call.message.chat.id, from_chat_id=config.CONTENT_GROUP_ID, message_id=message_id, protect_content=False)
        except Exception:
            return await call.answer("Arşivdeki içerik gösterilemedi.", show_alert=True)
        return await call.answer()
    async with db.acquire() as conn:
        async with conn.transaction():
            media = await conn.fetchrow('SELECT file_hash FROM media_hashes WHERE message_id = $1 FOR UPDATE', message_id)
            if not media:
                return await call.answer("İçerik arşivde bulunmuyor.", show_alert=True)
            if action == 'erase':
                await conn.execute('UPDATE media_hashes SET is_available = FALSE WHERE message_id = $1', message_id)
                await conn.execute('UPDATE report_cases SET manual_hidden = TRUE WHERE message_id = $1', message_id)
                status = 'hidden'
                action = 'hide'
            else:
                await conn.execute('UPDATE media_hashes SET is_available = FALSE WHERE message_id = $1', message_id)
                await conn.execute('UPDATE report_cases SET manual_hidden = TRUE WHERE message_id = $1', message_id)
                status = 'hidden'
            await conn.execute('UPDATE report_cases SET status = $2, last_action = $3, decided_by = $4, decided_at = NOW(), updated_at = NOW() WHERE message_id = $1', message_id, status, action, call.from_user.id)
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})
    await call.answer("İşlem kaydedildi.", show_alert=True)


@router.callback_query(F.data.startswith('decision_'))
async def report_decision(call: CallbackQuery, db: Pool):
    parts = call.data.split('_')
    if len(parts) != 4 or parts[1] not in ('ok', 'no') or parts[2] not in ('cat', 'spam', 'pedo') or not parts[3].isdigit():
        return await call.answer('Geçersiz karar.', show_alert=True)
    decision, reason, message_id = parts[1], parts[2], int(parts[3])
    if decision == 'ok' and reason == 'cat':
        async with db.acquire() as conn:
            row = await conn.fetchrow('SELECT main_category FROM media_hashes WHERE message_id = $1', message_id)
            pending = await conn.fetchval("SELECT EXISTS(SELECT 1 FROM media_reports WHERE message_id=$1 AND reason='cat' AND active)", message_id)
        if not row or not pending:
            return await call.answer('İçerik veya bekleyen kategori şikâyeti bulunamadı.', show_alert=True)
        cats = get_sub_categories(row['main_category'])
        buttons = [[InlineKeyboardButton(text=cat, callback_data=f'casecat_{index}_{message_id}')]
                   for index, cat in enumerate(cats)]
        buttons.append([InlineKeyboardButton(text='🔙 Vazgeç', callback_data=f'case_menu_{message_id}')])
        await call.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        return await call.answer('Doğru kategoriyi seçin.')
    await resolve_reports(call, db, message_id, reason, decision == 'ok')


@router.callback_query(F.data.startswith('casecat_'))
async def choose_report_category(call: CallbackQuery, db: Pool):
    parts = call.data.split('_')
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        return await call.answer('Geçersiz kategori.', show_alert=True)
    await resolve_reports(call, db, int(parts[2]), 'cat', True, int(parts[1]))


@router.callback_query(F.data.startswith('recover_'))
async def recover_content(call: CallbackQuery, db: Pool):
    if call.from_user.id != config.ADMIN_ID:
        return await call.answer('Bu işlem yalnızca bot sahibine açıktır.', show_alert=True)
    parts = call.data.split('_')
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        return await call.answer('Geçersiz seçim.', show_alert=True)
    index, message_id = int(parts[1]), int(parts[2])
    async with db.acquire() as conn:
        async with conn.transaction():
            media = await conn.fetchrow('SELECT main_category FROM media_hashes WHERE message_id=$1 FOR UPDATE', message_id)
            if not media:
                return await call.answer('Arşivde geri yüklenecek içerik bulunamadı.', show_alert=True)
            if await conn.fetchval("SELECT EXISTS(SELECT 1 FROM media_reports WHERE message_id=$1 AND active AND reason='pedo')", message_id):
                return await call.answer('Önce bekleyen hassas şikâyeti değerlendirin.', show_alert=True)
            cats = get_sub_categories(media['main_category'])
            if index >= len(cats):
                return await call.answer('Geçersiz kategori.', show_alert=True)
            await conn.execute('UPDATE media_hashes SET category=$2,is_available=TRUE WHERE message_id=$1', message_id, cats[index])
            await conn.execute("UPDATE report_cases SET manual_hidden=FALSE,status='restored',last_action='restore',decided_by=$2,decided_at=NOW() WHERE message_id=$1", message_id, call.from_user.id)
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})
    await call.answer('İçerik seçilen kategoride yayına açıldı.', show_alert=True)


@router.callback_query(F.data.startswith('undo_'))
async def undo_report_decision(call: CallbackQuery, db: Pool):
    if call.from_user.id != config.ADMIN_ID:
        return await call.answer('Bu işlem yalnızca bot sahibine açıktır.', show_alert=True)
    parts = call.data.split('_')
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        return await call.answer('Geçersiz karar.', show_alert=True)
    decision_id, message_id = int(parts[1]), int(parts[2])
    async with db.acquire() as conn:
        async with conn.transaction():
            media = await conn.fetchrow('SELECT category FROM media_hashes WHERE message_id=$1 FOR UPDATE', message_id)
            case = await conn.fetchrow('SELECT uploader_id,warning_applied FROM report_cases WHERE message_id=$1 FOR UPDATE', message_id)
            decision = await conn.fetchrow('SELECT * FROM report_decisions WHERE id=$1 AND message_id=$2 FOR UPDATE', decision_id, message_id)
            if not case or not decision or decision['reversed_at']:
                return await call.answer('Karar bulunamadı veya zaten geri alınmış.', show_alert=True)
            if await conn.fetchval('SELECT EXISTS(SELECT 1 FROM report_decisions WHERE message_id=$1 AND reason=$2 AND id>$3 AND reversed_at IS NULL)', message_id, decision['reason'], decision_id):
                return await call.answer('Önce bu sebebe ait daha yeni kararı geri alın.', show_alert=True)
            if media and decision['reason'] == 'cat' and decision['approved']:
                if decision['previous_category'] is None:
                    return await call.answer('Eski kategori kaydedilmemiş; geri yükle menüsünden kategoriyi seçin.', show_alert=True)
                if media['category'] != decision['new_category']:
                    return await call.answer('Kategori daha sonra değiştirilmiş; otomatik geri alınamaz.', show_alert=True)
                await conn.execute('UPDATE media_hashes SET category=$2 WHERE message_id=$1', message_id, decision['previous_category'])
            if decision['warning_added'] and case['warning_applied']:
                await conn.execute('UPDATE users SET warnings=GREATEST(0,COALESCE(warnings,0)-1) WHERE user_id=$1', case['uploader_id'])
                await conn.execute('UPDATE report_cases SET warning_applied=FALSE WHERE message_id=$1', message_id)
            await conn.execute('UPDATE report_decisions SET reversed_at=NOW(),reversed_by=$2 WHERE id=$1', decision_id, call.from_user.id)
            if media:
                await conn.execute("UPDATE media_reports SET active=TRUE,decision=NULL WHERE message_id=$1 AND reason=$2 AND decision=$3", message_id, decision['reason'], 'approved' if decision['approved'] else 'rejected')
                if decision['reason'] == 'pedo':
                    await conn.execute('UPDATE media_hashes SET is_available=FALSE WHERE message_id=$1', message_id)
            await conn.execute("UPDATE report_cases SET last_action='undo',decided_by=$2,decided_at=NOW() WHERE message_id=$1", message_id, call.from_user.id)
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})
    await call.answer('Karar geri alındı. İade edilen jetonlar korunur; ban ayrıca yönetilir.', show_alert=True)


async def resolve_reports(call, db, message_id, reason, approved, category_index=None):
    async with db.acquire() as conn:
        async with conn.transaction():
            media = await conn.fetchrow('SELECT * FROM media_hashes WHERE message_id=$1 FOR UPDATE', message_id)
            case = await conn.fetchrow('SELECT * FROM report_cases WHERE message_id=$1 FOR UPDATE', message_id)
            if not media or not case:
                return await call.answer('İçerik artık havuzda bulunmuyor.', show_alert=True)
            reports = await conn.fetch('SELECT user_id, refund_granted FROM media_reports WHERE message_id=$1 AND reason=$2 AND active FOR UPDATE', message_id, reason)
            if not reports:
                return await call.answer('Bu sebeple ilgili bekleyen şikâyet kalmadı.', show_alert=True)
            old_category = media['category']
            if approved and reason == 'cat':
                categories = get_sub_categories(media['main_category'])
                if category_index is None or category_index >= len(categories):
                    return await call.answer('Kategori geçersiz; tekrar seçin.', show_alert=True)
                category = categories[category_index]
                if category == old_category:
                    return await call.answer('İçerik zaten bu kategoride.', show_alert=True)
                await conn.execute('UPDATE media_hashes SET category=$2 WHERE message_id=$1', message_id, category)
                await enqueue(conn, f'category-notice:{message_id}:{uuid.uuid4().hex}', 'user_notice', {'user_id': media['uploader_id'], 'text': f'ℹ️ İçeriğinizin kategorisi düzeltildi: {category}.'})
            await conn.execute('UPDATE media_reports SET active=FALSE, decision=$3 WHERE message_id=$1 AND reason=$2 AND active', message_id, reason, 'approved' if approved else 'rejected')
            if approved:
                main_cat = media['main_category']
                media_type = media['media_type']
                if main_cat not in ('nsfw', 'normal') or media_type not in ('photo', 'video'):
                    raise ValueError('Unsupported media type or category for refund')
                token_col = f'{main_cat}_{media_type}_tokens'
                for report in reports:
                    if not report['refund_granted']:
                        await conn.execute(f'UPDATE users SET {token_col}=COALESCE({token_col},0)+1 WHERE user_id=$1', report['user_id'])
                        await conn.execute('UPDATE media_reports SET refund_granted=TRUE WHERE message_id=$1 AND user_id=$2', message_id, report['user_id'])
            for report in reports:
                text = '✅ Şikâyetiniz onaylandı.' if approved else '❌ Şikâyetiniz incelendi ve reddedildi.'
                if approved and not report['refund_granted']:
                    text += ' İlgili içerik türünde 1 jeton hesabınıza eklendi.'
                await enqueue(conn, f'decision-notice:{message_id}:{report["user_id"]}:{uuid.uuid4().hex}', 'user_notice', {'user_id': report['user_id'], 'text': text})
            action = ('approved_' if approved else 'rejected_') + reason
            warning_added = False
            if approved and reason in ('spam', 'pedo'):
                uploader = await conn.fetchrow('SELECT warnings,is_banned FROM users WHERE user_id=$1 FOR UPDATE', media['uploader_id'])
                if uploader:
                    warnings = uploader['warnings'] or 0
                    if reason == 'spam' and not case['warning_applied']:
                        warnings += 1
                        warning_added = True
                        await conn.execute('UPDATE report_cases SET warning_applied=TRUE WHERE message_id=$1', message_id)
                    banned = bool(uploader['is_banned']) or reason == 'pedo' or warnings >= 5
                    await conn.execute('UPDATE users SET warnings=$2,is_banned=$3 WHERE user_id=$1', media['uploader_id'], warnings, banned)
                    notice = '🚫 İçeriğiniz hakkında şikâyet onaylandı ve hesabınız yasaklandı.' if reason == 'pedo' else f'⚠️ İçeriğiniz spam/kalitesiz bulundu ve kaldırıldı. Uyarı: {warnings}/5.' + (' Hesabınız yasaklandı.' if banned else '')
                    await enqueue(conn, f'uploader-decision:{message_id}:{uuid.uuid4().hex}', 'user_notice', {'user_id': media['uploader_id'], 'text': notice})
                if reason == 'pedo':
                    await conn.execute("INSERT INTO blocked_media_hashes (file_hash,reason) VALUES ($1,$2) ON CONFLICT DO NOTHING", media['file_hash'], reason)
                    await conn.execute('DELETE FROM media_hashes WHERE message_id=$1', message_id)
                    await enqueue(conn, f'delete:{message_id}', 'delete_archive', {'message_id': message_id})
                    status = 'deleted'
                else:
                    await conn.execute('UPDATE media_hashes SET is_available=FALSE WHERE message_id=$1', message_id)
                    await conn.execute('UPDATE report_cases SET manual_hidden=TRUE WHERE message_id=$1', message_id)
                    status = 'hidden'
                remaining = await conn.fetch("SELECT user_id FROM media_reports WHERE message_id=$1 AND active AND (reason<>'pedo' OR $2='pedo')", message_id, reason)
                await conn.execute("UPDATE media_reports SET active=FALSE, decision='content_removed' WHERE message_id=$1 AND active AND (reason<>'pedo' OR $2='pedo')", message_id, reason)
                for other in remaining:
                    await enqueue(conn, f'closed-notice:{message_id}:{other["user_id"]}:{uuid.uuid4().hex}', 'user_notice', {'user_id': other['user_id'], 'text': 'ℹ️ Şikâyet ettiğiniz içerik kaldırıldığı için bekleyen şikâyetiniz kapatıldı.'})
            else:
                pending = await conn.fetchval("SELECT EXISTS(SELECT 1 FROM media_reports WHERE message_id=$1 AND active AND reason='pedo')", message_id)
                available = not case['manual_hidden'] and not pending
                await conn.execute('UPDATE media_hashes SET is_available=$2 WHERE message_id=$1', message_id, available)
                status = 'open' if available else 'hidden'
            await conn.execute('''INSERT INTO report_decisions (message_id,reason,approved,actor,previous_category,new_category,warning_added)
                VALUES ($1,$2,$3,$4,$5,$6,$7)''', message_id, reason, approved, call.from_user.id,
                old_category if reason == 'cat' and approved else None,
                category if reason == 'cat' and approved else None, warning_added)
            await conn.execute('UPDATE report_cases SET status=$2,last_action=$3,decided_by=$4,decided_at=NOW(),updated_at=NOW() WHERE message_id=$1', message_id, status, action, call.from_user.id)
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})
    await call.answer('Karar kaydedildi.', show_alert=True)


async def moderate_case_user(call, db, message_id, action):
    async with db.acquire() as conn:
        async with conn.transaction():
            case = await conn.fetchrow('SELECT uploader_id, warning_applied FROM report_cases WHERE message_id = $1 FOR UPDATE', message_id)
            if not case or not case['uploader_id']:
                return await call.answer('İçeriği yükleyen kullanıcı bulunamadı.', show_alert=True)
            user_id = case['uploader_id']
            if user_id == config.ADMIN_ID:
                return await call.answer('Bot sahibine bu işlem uygulanamaz.', show_alert=True)
            user = await conn.fetchrow('SELECT warnings, is_banned FROM users WHERE user_id = $1 FOR UPDATE', user_id)
            if not user:
                return await call.answer('Kullanıcı bulunamadı.', show_alert=True)
            warnings = user['warnings'] or 0
            banned = bool(user['is_banned'])
            if action == 'warn':
                if case['warning_applied']:
                    return await call.answer('Bu şikâyetten zaten uyarı verilmiş.', show_alert=True)
                warnings += 1
                banned = banned or warnings >= 5
                await conn.execute('UPDATE report_cases SET warning_applied = TRUE WHERE message_id = $1', message_id)
                notice = f'⚠️ Şikâyet edilen içeriğiniz nedeniyle uyarı aldınız. Uyarı sayınız: {warnings}/5.'
                if banned:
                    notice += ' Hesabınız yasaklandı.'
            elif action == 'unwarn':
                if not case['warning_applied']:
                    return await call.answer('Bu şikâyete ait kaldırılacak uyarı yok.', show_alert=True)
                warnings = max(0, warnings - 1)
                await conn.execute('UPDATE report_cases SET warning_applied = FALSE WHERE message_id = $1', message_id)
                notice = f'✅ Şikâyete bağlı bir uyarınız kaldırıldı. Uyarı sayınız: {warnings}/5.'
            elif action == 'ban':
                if banned:
                    return await call.answer('Kullanıcı zaten yasaklı.', show_alert=True)
                banned = True
                notice = '🚫 Şikâyet edilen içeriğiniz nedeniyle hesabınız yasaklandı.'
            else:
                if not banned:
                    return await call.answer('Kullanıcı zaten yasaklı değil.', show_alert=True)
                banned = False
                notice = '✅ Hesabınızın yasağı kaldırıldı.'
            await conn.execute('UPDATE users SET warnings = $2, is_banned = $3 WHERE user_id = $1', user_id, warnings, banned)
            await enqueue(conn, f'case-notice:{message_id}:{uuid.uuid4().hex}', 'user_notice', {'user_id': user_id, 'text': notice})
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})
    await call.answer('İşlem kaydedildi. Kullanıcıya bildirim sıraya alındı.', show_alert=True)

# --- MODERATÖR AKSİYONLARI ---
@router.callback_query(F.data.startswith("admrep_"))
async def mod_process_report(call: CallbackQuery, db: Pool):
    # Old cards cannot safely repeat refunds; decisions use current cards.
    return await call.answer('Bu eski şikâyet kartı kullanılamıyor; güncel log kartını kullanın.', show_alert=True)

@router.callback_query(F.data.startswith("admcat_"))
async def mod_category_change(call: CallbackQuery, db: Pool):
    return await call.answer('Bu eski kategori menüsü kullanılamıyor; güncel log kartını kullanın.', show_alert=True)

# --- ADMİN: ARŞİVDEN VE DB'DEN SİLME ---
@router.callback_query(F.data == "admin_delete_media")
async def admin_delete_media(call: CallbackQuery, db: Pool):
    message_id = call.message.message_id
    
    async with db.acquire() as conn:
        async with conn.transaction():
            media = await conn.fetchrow('SELECT uploader_id, media_type, main_category FROM media_hashes WHERE message_id = $1 FOR UPDATE', message_id)
            if not media:
                return await call.answer("İçerik zaten silinmiş.", show_alert=True)
            await conn.execute('UPDATE media_hashes SET is_available=FALSE WHERE message_id=$1', message_id)
            await conn.execute("""INSERT INTO report_cases (message_id,uploader_id,status,manual_hidden,last_action,decided_by,decided_at)
                VALUES ($1,$2,'hidden',TRUE,'hide',$3,NOW()) ON CONFLICT (message_id) DO UPDATE
                SET manual_hidden=TRUE,status='hidden',last_action='hide',decided_by=$3,decided_at=NOW()""", message_id, media['uploader_id'], call.from_user.id)
            await enqueue(conn, f'report:{message_id}', 'report_card', {'message_id': message_id})

    await call.answer("✅ İçeriğin gönderimi durduruldu; arşivde korundu.", show_alert=True)

# --- ADMİN ONAY İŞLEMLERİ (ÖN ONAY SİSTEMİ) ---
@router.callback_query(F.data.startswith("app_"))
async def approve_single(call: CallbackQuery, db: Pool):
    pending_id = int(call.data.split("_")[1])
    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT * FROM pending_media WHERE id = $1', pending_id)
        if not media:
            await call.answer("Bu içerik zaten işlenmiş!", show_alert=True)
            return
            
        try:
            sent_msg = await call.bot.copy_message(
                chat_id=config.CONTENT_GROUP_ID,
                from_chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                caption=f"Kategori: {media['category']}\nGönderen ID: <code>{media['uploader_id']}</code>\n🛡️ Onaylandı",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu(),
                protect_content=False
            )
            
            await conn.execute('''
                INSERT INTO media_hashes (file_hash, uploader_id, message_id, category, main_category, phash, media_type)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
            ''', media['file_hash'], media['uploader_id'], sent_msg.message_id, media['category'], media['main_category'], media['phash'], media['media_type'])
            
            main_cat = media['main_category']
            photo_count = 1 if media['media_type'] == 'photo' else 0
            video_count = 1 if media['media_type'] == 'video' else 0
            
            p_earned, v_earned = await award_media_tokens(conn, media['uploader_id'], main_cat, media['category'], photo_count, video_count)
            await conn.execute('UPDATE users SET trust_score = trust_score + 1 WHERE user_id = $1', media['uploader_id'])
            await conn.execute('DELETE FROM pending_media WHERE id = $1', pending_id)
            
            if p_earned > 0 or v_earned > 0:
                reward_text = []
                if p_earned > 0: reward_text.append(f"<b>{p_earned} Foto Jetonu</b>")
                if v_earned > 0: reward_text.append(f"<b>{v_earned} Video Jetonu</b>")
                try:
                    await call.bot.send_message(media['uploader_id'], f"🎉 <b>{media['category']}</b> kategorisine gönderdiğiniz içerik ONAYLANDI! +{' ve +'.join(reward_text)} kazandınız.", parse_mode="HTML")
                except Exception: pass
            
            await call.message.edit_caption(caption=f"✅ İçerik ONAYLANDI ve arşive eklendi.\nGönderen: <code>{media['uploader_id']}</code>", parse_mode="HTML")
        except Exception as e:
            logger.error(f"Onaylama hatasi: {e}")

@router.callback_query(F.data.startswith("rej_"))
async def reject_single(call: CallbackQuery, db: Pool):
    pending_id = int(call.data.split("_")[1])
    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT * FROM pending_media WHERE id = $1', pending_id)
        if not media:
            try: await call.message.delete()
            except Exception: pass
            return
            
        await conn.execute('UPDATE users SET trust_score = trust_score - 1 WHERE user_id = $1', media['uploader_id'])
        await conn.execute('DELETE FROM pending_media WHERE id = $1', pending_id)
        
        try:
            await call.bot.send_message(media['uploader_id'], f"❌ <b>{media['category']}</b> kategorisine gönderdiğiniz içerik REDDEDİLDİ!", parse_mode="HTML")
        except Exception: pass
        
        await call.message.edit_caption(caption=f"❌ İçerik REDDEDİLDİ.\nGönderen: <code>{media['uploader_id']}</code>", parse_mode="HTML")

@router.callback_query(F.data.startswith("appg_"))
async def approve_album(call: CallbackQuery, db: Pool):
    group_id = call.data.split("_")[1]
    async with db.acquire() as conn:
        medias = await conn.fetch('SELECT * FROM pending_media WHERE group_id = $1', group_id)
        if not medias:
            await call.answer("Bu albüm zaten işlenmiş!", show_alert=True)
            return
            
        uploader_id = medias[0]['uploader_id']
        category = medias[0]['category']
        count = len(medias)
        photo_count = sum(1 for m in medias if m['media_type'] == 'photo')
        video_count = sum(1 for m in medias if m['media_type'] == 'video')
        
        for media in medias:
            try:
                if media['media_type'] == 'photo':
                    sent_msg = await call.bot.send_photo(chat_id=config.CONTENT_GROUP_ID, photo=media['file_id'], caption=f"Kategori: {category}\nGönderen ID: <code>{uploader_id}</code>\n🛡️ Albümden Onaylandı", parse_mode="HTML", reply_markup=get_admin_delete_menu(), protect_content=False)
                else:
                    sent_msg = await call.bot.send_video(chat_id=config.CONTENT_GROUP_ID, video=media['file_id'], caption=f"Kategori: {category}\nGönderen ID: <code>{uploader_id}</code>\n🛡️ Albümden Onaylandı", parse_mode="HTML", reply_markup=get_admin_delete_menu(), protect_content=False)
                    
                await conn.execute('INSERT INTO media_hashes (file_hash, uploader_id, message_id, category, main_category, phash, media_type) VALUES ($1, $2, $3, $4, $5, $6, $7)', media['file_hash'], uploader_id, sent_msg.message_id, category, media['main_category'], media['phash'], media['media_type'])
            except Exception as e:
                logger.error(f"Album send error: {e}")
                
        main_cat = medias[0]['main_category']
        p_earned, v_earned = await award_media_tokens(conn, uploader_id, main_cat, category, photo_count, video_count)
        
        await conn.execute('UPDATE users SET trust_score = trust_score + 1 WHERE user_id = $1', uploader_id)
        await conn.execute('DELETE FROM pending_media WHERE group_id = $1', group_id)
        
        if p_earned > 0 or v_earned > 0:
            reward_text = []
            if p_earned > 0: reward_text.append(f"<b>{p_earned} Foto Jetonu</b>")
            if v_earned > 0: reward_text.append(f"<b>{v_earned} Video Jetonu</b>")
            try:
                await call.bot.send_message(uploader_id, f"🎉 <b>{category}</b> kategorisine gönderdiğiniz ALBÜM ({count} medya) ONAYLANDI! +{' ve +'.join(reward_text)} kazandınız.", parse_mode="HTML")
            except Exception: pass
        else:
            try:
                await call.bot.send_message(uploader_id, f"✅ <b>{category}</b> kategorisine gönderdiğiniz ALBÜM ({count} medya) ONAYLANDI!", parse_mode="HTML")
            except Exception: pass
        
        await call.message.edit_text(text=f"✅ Albüm ONAYLANDI ve arşive eklendi ({count} medya).\nGönderen: <code>{uploader_id}</code>", parse_mode="HTML")

@router.callback_query(F.data.startswith("rejg_"))
async def reject_album(call: CallbackQuery, db: Pool):
    group_id = call.data.split("_")[1]
    async with db.acquire() as conn:
        medias = await conn.fetch('SELECT * FROM pending_media WHERE group_id = $1', group_id)
        if not medias:
            try: await call.message.delete()
            except Exception: pass
            return
            
        uploader_id = medias[0]['uploader_id']
        category = medias[0]['category']
            
        await conn.execute('UPDATE users SET trust_score = trust_score - 1 WHERE user_id = $1', uploader_id)
        await conn.execute('DELETE FROM pending_media WHERE group_id = $1', group_id)
        
        try:
            await call.bot.send_message(uploader_id, f"❌ <b>{category}</b> kategorisine gönderdiğiniz ALBÜM REDDEDİLDİ!", parse_mode="HTML")
        except Exception: pass
        
        await call.message.edit_text(text=f"❌ Albüm REDDEDİLDİ.\nGönderen: <code>{uploader_id}</code>", parse_mode="HTML")
