"""Read-only owner dashboards for reports, queues, categories and audit."""
import json
from html import escape

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.types import Message
from aiogram.fsm.context import FSMContext
from admin_states import AdminControl

import config

router = Router()


def buttons(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(**item) for item in row] for row in rows])


def cb(text, value):
    return {'text': text, 'callback_data': value}


def owner(call):
    return bool(call.from_user.id == config.ADMIN_ID and call.message and call.message.chat.type == 'private')


def report_label(action):
    labels={'approved_cat':'Kategori onaylandı','rejected_cat':'Kategori reddedildi',
            'approved_spam':'Spam onaylandı','rejected_spam':'Spam reddedildi',
            'approved_pedo':'İstismar onaylandı','rejected_pedo':'İstismar reddedildi',
            'undo':'Karar geri alındı','hide':'Gönderim durduruldu','restore':'Yayına alındı',
            'auto_pedo':'Hassas şikâyet nedeniyle durduruldu','threshold_removed':'Eski durdurma kaldırıldı'}
    return labels.get(action,'İnceleme bekliyor' if not action else action)


@router.callback_query(F.data.in_({'ins_queue', 'ins_health', 'ins_categories', 'ins_reports', 'ins_audit', 'ins_backup', 'ins_roles'}))
async def insights(call: CallbackQuery, db, state: FSMContext):
    if not owner(call):
        return await call.answer('Bu ekran yalnızca bot sahibine açıktır.', show_alert=True)
    await state.clear()
    kind = call.data[4:]
    rows = []
    async with db.acquire() as conn:
        if kind == 'queue':
            counts = await conn.fetch('SELECT status,count(*) n FROM background_jobs GROUP BY status')
            failed = await conn.fetch("SELECT id,kind,last_error,payload FROM background_jobs WHERE status='failed' ORDER BY id DESC LIMIT 15")
            text = '⚙️ <b>Kuyruk ve Hatalar</b>\n\n' + '\n'.join(f"{escape(r['status'])}: {r['n']}" for r in counts)
            for r in failed:
                error = (r['last_error'] or '').lower()
                label = ('Kullanıcı botu engellemiş' if 'blocked by the user' in error else
                         'Kullanıcı hesabı devre dışı' if 'user is deactivated' in error else
                         'Arşiv mesajı silinemedi' if r['kind'] == 'delete_archive' else 'İşlem başarısız; ayrıntı kontrol edilmeli')
                text += f"\n\n#{r['id']} · {escape(r['kind'])}\n{label}"
                payload = json.loads(r['payload']) if isinstance(r['payload'],str) else r['payload']
                chat = str(config.CONTENT_GROUP_ID)
                if r['kind'] == 'delete_archive' and chat.startswith('-100') and chat[4:].isdigit() and str(payload.get('message_id','')).isdigit():
                    rows.append([{'text': f"🔎 #{r['id']} Arşiv mesajı", 'url': f"https://t.me/c/{chat[4:]}/{payload['message_id']}"}])
                rows.append([cb(f"🔄 #{r['id']} Tekrar dene", f"insretry_{r['id']}")])
            if not failed: text += '\n\nBaşarısız iş yok.'
        elif kind == 'health':
            result = await conn.fetchrow("SELECT NOW() AS now, (SELECT count(*) FROM background_jobs WHERE status='pending') pending, (SELECT count(*) FROM background_jobs WHERE status='running') running, (SELECT count(*) FROM background_jobs WHERE status='failed') failed, (SELECT max(finished_at) FROM background_jobs WHERE status='done') last_done")
            from runtime_health import snapshot
            health = snapshot()
            text = (f"🩺 <b>Sistem Durumu</b>\n\n🟢 Veritabanı: Bağlı\n"
                    f"Telegram bağlantısı: {health['polling']}\nSon işlenen olay: {health['event']}\nKuyruk çalışanı: {health['worker']}\n"
                    f"⏳ Bekleyen: {result['pending']} · İşlenen: {result['running']} · Hatalı: {result['failed']}\n"
                    f"Son tamamlanan iş: {result['last_done'] or 'Henüz yok'}\n\n<i>Bu ekran yalnızca bu çalışan örneğin bilgisini gösterir.</i>")
        elif kind == 'categories':
            categories = await conn.fetch("SELECT category,COUNT(*) FILTER(WHERE is_available AND media_type='photo') photo,COUNT(*) FILTER(WHERE is_available AND media_type='video') video,COUNT(*) FILTER(WHERE NOT is_available) inactive FROM media_hashes GROUP BY category ORDER BY category")
            text = '📊 <b>Kategori İstatistikleri</b>\n\n' + ('\n'.join(f"<b>{escape(r['category'] or '-')}</b> · 📸 {r['photo']} · 🎬 {r['video']} · ⏸ {r['inactive']}" for r in categories) or 'Kayıt yok.')
        elif kind == 'reports':
            report_rows = await conn.fetch("SELECT c.message_id,c.status,c.last_action,c.card_message_id,m.category FROM report_cases c LEFT JOIN media_hashes m ON m.message_id=c.message_id ORDER BY c.updated_at DESC LIMIT 20")
            text = '🚨 <b>Son Şikâyetler</b>\n\n' + ('\n'.join(f"• <code>{r['message_id']}</code> · {escape(r['category'] or '-')} · {escape(report_label(r['last_action']))}" for r in report_rows) or 'Şikâyet yok.')
            chat=str(config.LOG_CHANNEL_ID)
            if chat.startswith('-100') and chat[4:].isdigit():
                for r in report_rows[:10]:
                    if r['card_message_id']: rows.append([{'text':f"📄 #{r['message_id']} kartı",'url':f"https://t.me/c/{chat[4:]}/{r['card_message_id']}"}])
            rows.insert(0,[cb('⏳ Bekleyen','insfilter_pending'),cb('⏸ Pasif','insfilter_hidden')])
            rows.insert(1,[cb('✅ Onay','insfilter_approved'),cb('❌ Ret','insfilter_rejected'),cb('↩️ Geri alınan','insfilter_reversed')])
            rows.insert(2,[cb('🔎 İçerik / kullanıcı ara','inssearch')])
        elif kind == 'roles':
            members=await conn.fetch('SELECT user_id,is_mod,is_support FROM users WHERE is_mod OR is_support ORDER BY user_id LIMIT 50')
            text='👥 <b>Yetkili Yönetimi</b>\n\n'+ ('\n'.join(f"<code>{r['user_id']}</code> · {'Moderatör ' if r['is_mod'] else ''}{'Destek' if r['is_support'] else ''}" for r in members) or 'Kayıtlı yetkili yok.')
            rows.append([cb('➕ / ➖ Yetki Değiştir','insrole_change')])
        elif kind == 'backup':
            state = await conn.fetchrow('SELECT topic_id,last_success_date,last_success_at,last_error,lease_until,client_status FROM backup_state WHERE singleton')
            text = ('🗄 <b>Veritabanı Yedeği</b>\n\n'
                    f"Son başarılı gün: {state['last_success_date'] or 'Henüz yok'}\n"
                    f"Son başarılı işlem: {state['last_success_at'] or 'Henüz yok'}\n"
                    f"Konu: {'Hazır' if state['topic_id'] else 'Henüz oluşturulmadı'}\n"
                    f"Sunucu aracı: {escape(state['client_status'] or 'Henüz kontrol edilmedi')}\n"
                    f"Son hata: {escape(state['last_error'] or 'Yok')}\n\n"
                    '<i>Her gün Türkiye saatine göre tam yedek denenir. Servis kapalıysa açıldığında tamamlanır.</i>')
        else:
            actions = await conn.fetch("SELECT admin_id,action,target,created_at FROM admin_audit ORDER BY id DESC LIMIT 15")
            decisions = await conn.fetch("SELECT actor,reason,approved,created_at FROM report_decisions ORDER BY id DESC LIMIT 15")
            lines = [(r['created_at'],f"{r['admin_id']} · {escape(r['action'])} · {escape(r['target'] or '-')}") for r in actions]
            from database_backup import ISTANBUL
            lines += [(r['created_at'].astimezone(ISTANBUL).replace(tzinfo=None),f"{r['actor']} · {escape(r['reason'])} · {'onay' if r['approved'] else 'ret'}") for r in decisions]
            lines.sort(key=lambda x:x[0],reverse=True)
            text = '📜 <b>Yetkili İşlemleri</b>\n\n' + ('\n'.join(f"{when:%d.%m %H:%M} · {line}" for when,line in lines[:15]) or 'Kayıt yok.')
            rows.append([cb('🔎 Yetkili veya hedef ID ara','insaudit_search')])
    rows.append([cb('🔙 Yönetim Merkezi','am_home')])
    await call.message.edit_text(text,reply_markup=buttons(rows),parse_mode='HTML')
    await call.answer()


@router.callback_query(F.data == 'insaudit_search')
async def audit_search_start(call: CallbackQuery,state: FSMContext):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    await state.set_state(AdminControl.audit_search)
    await call.message.edit_text('Yetkili veya hedef kullanıcı/içerik ID yazın.',reply_markup=buttons([[cb('🔙 İptal','ins_audit')]]))
    await call.answer()


@router.message(AdminControl.audit_search,F.chat.type == 'private')
async def audit_search_input(message: Message,state: FSMContext,db):
    if message.from_user.id != config.ADMIN_ID:return
    value=(message.text or '').strip()
    if not value.isdigit():return await message.answer('Lütfen sayısal bir ID yazın.')
    async with db.acquire() as conn:
        actions=await conn.fetch('SELECT admin_id,action,target,details,created_at FROM admin_audit WHERE admin_id=$1 OR target=$2 ORDER BY id DESC LIMIT 15',int(value),value)
        decisions=await conn.fetch('SELECT actor,reason,approved,reversed_at,created_at FROM report_decisions WHERE actor=$1 OR message_id=$1 ORDER BY id DESC LIMIT 15',int(value))
    from database_backup import ISTANBUL
    lines=[(r['created_at'],f"{r['admin_id']} · {escape(r['action'])} · {escape(r['target'] or '-')} · {escape((r['details'] or '')[:80])}") for r in actions]
    lines += [(r['created_at'].astimezone(ISTANBUL).replace(tzinfo=None),f"{r['actor']} · {escape(r['reason'])} · {'geri alındı' if r['reversed_at'] else 'onay' if r['approved'] else 'ret'}") for r in decisions]
    lines.sort(key=lambda item:item[0],reverse=True)
    text='📜 <b>Yetkili İşlemleri</b>\n\n'+ ('\n'.join(f"{date:%d.%m %H:%M} · {line}" for date,line in lines[:20]) or 'Kayıt bulunamadı.')
    await state.clear();await message.answer(text,parse_mode='HTML',reply_markup=buttons([[cb('🔙 Yetkili İşlemleri','ins_audit')]]))


@router.callback_query(F.data == 'insrole_change')
async def role_start(call: CallbackQuery,state: FSMContext):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    await state.set_state(AdminControl.role_input)
    await call.message.edit_text('Kullanıcı ID, rol ve işlem yazın.\nÖrnek: <code>123456 mod ekle</code>\nRoller: <code>mod</code>, <code>destek</code> · İşlem: <code>ekle</code>, <code>kaldir</code>',parse_mode='HTML',reply_markup=buttons([[cb('🔙 İptal','ins_roles')]]))
    await call.answer()


@router.message(AdminControl.role_input,F.chat.type == 'private')
async def role_apply(message: Message,state: FSMContext,db):
    if message.from_user.id != config.ADMIN_ID:return
    parts=(message.text or '').lower().split()
    if len(parts)!=3 or not parts[0].isdigit() or parts[1] not in ('mod','destek') or parts[2] not in ('ekle','kaldir'):
        return await message.answer('Örnek: 123456 mod ekle')
    uid=int(parts[0]); column='is_mod' if parts[1]=='mod' else 'is_support'; active=parts[2]=='ekle'
    if uid==config.ADMIN_ID:return await message.answer('Bot sahibinin rolü değiştirilemez.')
    async with db.acquire() as conn:
        async with conn.transaction():
            changed=await conn.fetchval(f'UPDATE users SET {column}=$2 WHERE user_id=$1 RETURNING user_id',uid,active)
            if changed:await conn.execute("INSERT INTO admin_audit(admin_id,action,target,details) VALUES($1,'role_change',$2,$3)",message.from_user.id,str(uid),f'{parts[1]} {parts[2]}')
    if not changed:return await message.answer('Kullanıcı bulunamadı; önce botu başlatmalı.')
    await state.clear()
    await message.answer('✅ Yetki güncellendi.',reply_markup=buttons([[cb('👥 Yetkili Yönetimi','ins_roles')]]))


@router.callback_query(F.data.startswith('insfilter_'))
async def report_filter(call: CallbackQuery, db):
    if not owner(call): return await call.answer('Yetkiniz yok.',show_alert=True)
    mode=call.data.removeprefix('insfilter_')
    queries = {
        'pending': "EXISTS(SELECT 1 FROM media_reports r WHERE r.message_id=c.message_id AND r.active)",
        'hidden': "c.status='hidden'",
        'approved': "EXISTS(SELECT 1 FROM report_decisions d WHERE d.message_id=c.message_id AND d.approved AND d.reversed_at IS NULL)",
        'rejected': "EXISTS(SELECT 1 FROM report_decisions d WHERE d.message_id=c.message_id AND NOT d.approved AND d.reversed_at IS NULL)",
        'reversed': "EXISTS(SELECT 1 FROM report_decisions d WHERE d.message_id=c.message_id AND d.reversed_at IS NOT NULL)",
    }
    if mode not in queries:return await call.answer('Geçersiz filtre.',show_alert=True)
    async with db.acquire() as conn:
        records=await conn.fetch(f"SELECT c.message_id,c.card_message_id,c.status,c.last_action FROM report_cases c WHERE {queries[mode]} ORDER BY c.updated_at DESC LIMIT 20")
    await show_report_results(call,records)


async def show_report_results(call, records):
    text='🚨 <b>Şikâyet Sonuçları</b>\n\n' + ('\n'.join(f"• <code>{r['message_id']}</code> · {escape(report_label(r['last_action']))}" for r in records) or 'Kayıt bulunamadı.')
    rows=[]; chat=str(config.LOG_CHANNEL_ID)
    if chat.startswith('-100') and chat[4:].isdigit():
        rows += [[{'text':f"📄 #{r['message_id']} kartı",'url':f"https://t.me/c/{chat[4:]}/{r['card_message_id']}"}] for r in records[:15] if r['card_message_id']]
    rows.append([cb('🔙 Şikâyet Merkezi','ins_reports')])
    await call.message.edit_text(text,reply_markup=buttons(rows),parse_mode='HTML')
    await call.answer()


@router.callback_query(F.data == 'inssearch')
async def report_search_start(call: CallbackQuery,state: FSMContext):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    await state.set_state(AdminControl.report_search)
    await call.message.edit_text('İçerik veya kullanıcı ID yazın.',reply_markup=buttons([[cb('🔙 İptal','ins_reports')]]))
    await call.answer()


@router.message(AdminControl.report_search, F.chat.type == 'private')
async def report_search_input(message: Message, state: FSMContext, db):
    if message.from_user.id != config.ADMIN_ID:return
    value=(message.text or '').strip()
    if not value.isdigit():return await message.answer('Lütfen sayısal bir ID yazın.')
    async with db.acquire() as conn:
        rows=await conn.fetch('SELECT message_id,card_message_id,status,last_action FROM report_cases WHERE message_id=$1 OR uploader_id=$1 ORDER BY updated_at DESC LIMIT 20',int(value))
    await state.clear()
    text='🚨 <b>Arama Sonuçları</b>\n\n'+ ('\n'.join(f"• <code>{r['message_id']}</code> · {escape(report_label(r['last_action']))}" for r in rows) or 'Kayıt bulunamadı.')
    controls=[]; chat=str(config.LOG_CHANNEL_ID)
    if chat.startswith('-100') and chat[4:].isdigit():
        controls += [[{'text':f"📄 #{r['message_id']} kartı",'url':f"https://t.me/c/{chat[4:]}/{r['card_message_id']}"}] for r in rows[:15] if r['card_message_id']]
    controls.append([cb('🔙 Şikâyet Merkezi','ins_reports')])
    await message.answer(text,parse_mode='HTML',reply_markup=buttons(controls))


@router.callback_query(F.data.startswith('insretry_'))
async def retry(call: CallbackQuery, db):
    if not owner(call): return await call.answer('Yetkiniz yok.',show_alert=True)
    value = call.data.removeprefix('insretry_')
    if not value.isdigit(): return await call.answer('Geçersiz iş.',show_alert=True)
    async with db.acquire() as conn:
        job = await conn.fetchrow('SELECT kind,last_error FROM background_jobs WHERE id=$1 AND status=\'failed\'',int(value))
        if not job: return await call.answer('Başarısız iş bulunamadı.',show_alert=True)
        if job['kind'] == 'user_notice' and any(x in (job['last_error'] or '').lower() for x in ('blocked by the user','user is deactivated')):
            return await call.answer('Kullanıcıya şu anda ulaşılamıyor; tekrar denemek durumu değiştirmez.',show_alert=True)
        await conn.execute("UPDATE background_jobs SET status='pending',attempts=0,run_after=NOW(),last_error=NULL WHERE id=$1 AND status='failed'",int(value))
        await conn.execute("INSERT INTO admin_audit(admin_id,action,target) VALUES ($1,'queue_retry',$2)",call.from_user.id,value)
    await call.answer('İş yeniden sıraya alındı.',show_alert=True)
