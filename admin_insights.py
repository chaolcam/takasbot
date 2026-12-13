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


def report_details(row):
    reasons={'cat':'Yanlış kategori','spam':'Spam/kalitesiz','pedo':'İstismar'}
    pending = ', '.join(reasons.get(x,x) for x in (row['pending_reasons'] or [])) or 'Yok'
    status={'open':'Yayında','hidden':'Pasif','restored':'Yayında','deleted':'Silinmiş'}.get(row['status'],row['status'])
    actor=f" · Yetkili: <code>{row['decided_by']}</code>" if row['decided_by'] else ''
    return (f"• <code>{row['message_id']}</code> · {escape(row['category'] or '-')}\n"
            f"  Sebep: {escape(pending)} · Durum: {escape(status)}\n"
            f"  Karar: {escape(report_label(row['last_action']))}{actor}")


REPORT_COLUMNS = """c.message_id,c.card_message_id,c.status,c.last_action,c.decided_by,m.category,
    ARRAY(SELECT DISTINCT r.reason FROM media_reports r WHERE r.message_id=c.message_id ORDER BY r.reason) pending_reasons"""


@router.callback_query(F.data.startswith('insq_'))
async def queue_page(call: CallbackQuery, db):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    parts=call.data.split('_')
    filters={
        'attention': "status='failed' AND NOT (kind='user_notice' AND (COALESCE(last_error,'') ILIKE '%blocked by the user%' OR COALESCE(last_error,'') ILIKE '%user is deactivated%'))",
        'unreachable': "status='failed' AND kind='user_notice' AND (last_error ILIKE '%blocked by the user%' OR last_error ILIKE '%user is deactivated%')",
        'retrying': "status IN ('pending','running') AND (attempts>0 OR last_error IS NOT NULL)",
        'all': 'TRUE',
    }
    if len(parts)!=3 or parts[1] not in filters or not parts[2].isdigit():return await call.answer('Geçersiz seçim.',show_alert=True)
    mode=parts[1];page=min(int(parts[2]),100000)
    async with db.acquire() as conn:
        jobs=await conn.fetch(f"SELECT id,kind,status,last_error,payload FROM background_jobs WHERE {filters[mode]} ORDER BY id DESC LIMIT 11 OFFSET $1",page*10)
    more=len(jobs)>10;jobs=jobs[:10]
    text='⚙️ <b>Kuyruk İşleri</b>\n\n' + ('\n'.join(f"• #{r['id']} · {escape(r['kind'])} · {escape(r['status'])}" for r in jobs) or 'Bu sayfada iş yok.')
    rows=[[cb(f"📄 #{r['id']} ayrıntı",f"insjob_{r['id']}")] for r in jobs]
    nav=[]
    if page:nav.append(cb('⬅️ Önceki',f'insq_{mode}_{page-1}'))
    if more:nav.append(cb('Sonraki ➡️',f'insq_{mode}_{page+1}'))
    if nav:rows.append(nav)
    rows.append([cb('🔙 Kuyruk','ins_queue')])
    await call.message.edit_text(text,reply_markup=buttons(rows),parse_mode='HTML');await call.answer()


@router.callback_query(F.data.startswith('insjob_'))
async def queue_job(call: CallbackQuery, db):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    value=call.data.removeprefix('insjob_')
    if not value.isdigit():return await call.answer('Geçersiz iş.',show_alert=True)
    async with db.acquire() as conn:
        job=await conn.fetchrow('SELECT id,kind,status,last_error,payload FROM background_jobs WHERE id=$1',int(value))
        if not job:return await call.answer('İş bulunamadı.',show_alert=True)
        payload=json.loads(job['payload']) if isinstance(job['payload'],str) else job['payload']
        in_pool=await conn.fetchval('SELECT EXISTS(SELECT 1 FROM media_hashes WHERE message_id=$1)',int(payload['message_id'])) if job['kind']=='delete_archive' and str(payload.get('message_id','')).isdigit() else None
    error=(job['last_error'] or '').lower()
    reason=('Kullanıcı botu engellemiş.' if 'blocked by the user' in error else 'Kullanıcı hesabı devre dışı.' if 'user is deactivated' in error else 'Arşiv mesajı silinemedi; bağlantıdan kontrol edin.' if job['kind']=='delete_archive' else 'Hata ayrıntısı: '+escape((job['last_error'] or 'Yok')[:200]))
    text=f"📄 <b>İş #{job['id']}</b>\n\nTür: {escape(job['kind'])}\nDurum: {escape(job['status'])}\n{reason}"
    if in_pool is not None:text += '\nDağıtım havuzunda kayıt: '+('Var' if in_pool else 'Yok')
    rows=[];chat=str(config.CONTENT_GROUP_ID)
    if job['kind']=='delete_archive' and chat.startswith('-100') and chat[4:].isdigit() and str(payload.get('message_id','')).isdigit():
        rows.append([{'text':'🔎 Arşiv Mesajını Aç','url':f"https://t.me/c/{chat[4:]}/{payload['message_id']}"}])
    if job['status']=='failed':rows.append([cb('🔄 Tekrar Dene',f"insretry_{job['id']}")])
    rows.append([cb('🔙 Kuyruk','ins_queue')])
    await call.message.edit_text(text,reply_markup=buttons(rows),parse_mode='HTML');await call.answer()


@router.callback_query(F.data.startswith('inscat_'))
async def category_order(call: CallbackQuery, db):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    order=call.data.removeprefix('inscat_')
    if order not in ('photo','video','inactive'):return await call.answer('Geçersiz seçim.',show_alert=True)
    async with db.acquire() as conn:
        records=await conn.fetch(f"SELECT category,COUNT(*) FILTER(WHERE is_available AND media_type='photo') photo,COUNT(*) FILTER(WHERE is_available AND media_type='video') video,COUNT(*) FILTER(WHERE NOT is_available) inactive FROM media_hashes GROUP BY category ORDER BY {order} DESC,category")
    text='📊 <b>Kategori İstatistikleri</b>\n\n'+('\n'.join(f"{escape(r['category'] or '-')} · 📸 {r['photo']} · 🎬 {r['video']} · ⏸ {r['inactive']}" for r in records) or 'Kayıt yok.')
    await call.message.edit_text(text,reply_markup=buttons([[cb('🔙 Kategoriler','ins_categories')]]),parse_mode='HTML');await call.answer()


@router.callback_query(F.data == 'insdemand_7')
async def category_demand(call: CallbackQuery, db):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    async with db.acquire() as conn:
        deliveries=await conn.fetch("""SELECT m.category,COUNT(*) deliveries FROM user_seen_media s
            JOIN media_hashes m ON m.message_id=s.message_id WHERE s.seen_at>=NOW()-INTERVAL '7 days'
            GROUP BY m.category ORDER BY deliveries DESC LIMIT 25""")
        shortages=await conn.fetch("""SELECT category,COUNT(DISTINCT user_id) people FROM category_stockouts
            WHERE day >= CURRENT_DATE-6 GROUP BY category ORDER BY people DESC LIMIT 25""")
    stock={r['category']:r['people'] for r in shortages}
    categories={r['category']:r['deliveries'] for r in deliveries}
    keys=list(categories)+[r['category'] for r in shortages if r['category'] not in categories]
    text='📈 <b>Son 7 gün</b>\n\n'+ ('\n'.join(f"{escape(key or '-')} · Teslim: {categories.get(key,0)} · İçeriği tükenen: {stock.get(key,0)}" for key in keys) or 'Kayıt yok.')
    text+='\n\n<i>Teslimler yalnızca mevcut medya kayıtlarıyla eşleşen geçmişe dayanır; kategori bugünkü kategoridir. İçeriği tükenen sayacı bu özellik açıldıktan sonra toplanır.</i>'
    await call.message.edit_text(text,parse_mode='HTML',reply_markup=buttons([[cb('🔙 Kategoriler','ins_categories')]]));await call.answer()


@router.callback_query(F.data.in_({'ins_queue', 'ins_health', 'ins_categories', 'ins_reports', 'ins_audit', 'ins_backup', 'ins_roles'}))
async def insights(call: CallbackQuery, db, state: FSMContext):
    if not owner(call):
        return await call.answer('Bu ekran yalnızca bot sahibine açıktır.', show_alert=True)
    await state.clear()
    kind = call.data[4:]
    rows = []
    async with db.acquire() as conn:
        if kind == 'queue':
            counts = await conn.fetchrow("""SELECT COUNT(*) FILTER(WHERE status='pending') pending,
                COUNT(*) FILTER(WHERE status='running') running,
                COUNT(*) FILTER(WHERE status='failed' AND NOT (kind='user_notice' AND (COALESCE(last_error,'') ILIKE '%blocked by the user%' OR COALESCE(last_error,'') ILIKE '%user is deactivated%'))) attention,
                COUNT(*) FILTER(WHERE status='failed' AND kind='user_notice' AND (last_error ILIKE '%blocked by the user%' OR last_error ILIKE '%user is deactivated%')) unreachable
                FROM background_jobs""")
            text = f"⚙️ <b>Kuyruk ve Hatalar</b>\n\n🟢 Bekleyen: {counts['pending']}\n🔄 İşleniyor: {counts['running']}\n🔴 İncelenecek: {counts['attention']}\n⚪ Ulaşılamayan kullanıcı: {counts['unreachable']}"
            rows += [[cb('🔴 İncelenecek','insq_attention_0')],[cb('⚪ Ulaşılamayan','insq_unreachable_0')],
                     [cb('🔄 Tekrar denenen','insq_retrying_0')],[cb('📋 Tüm işler','insq_all_0')]]
        elif kind == 'health':
            result = await conn.fetchrow("SELECT NOW() AS now, (SELECT count(*) FROM background_jobs WHERE status='pending') pending, (SELECT count(*) FROM background_jobs WHERE status='running') running, (SELECT count(*) FROM background_jobs WHERE status='failed') failed, (SELECT max(finished_at) FROM background_jobs WHERE status='done') last_done, (SELECT EXTRACT(EPOCH FROM (NOW()-MIN(run_after)))::bigint FROM background_jobs WHERE status='pending' AND run_after<=NOW()) oldest_due_seconds")
            from runtime_health import snapshot
            health = snapshot()
            text = (f"🩺 <b>Sistem Durumu</b>\n\n🟢 Veritabanı: Bağlı\n"
                    f"Telegram bağlantısı: {health['polling']}\nSon işlenen olay: {health['event']}\nKuyruk çalışanı: {health['worker']}\n"
                    f"⏳ Bekleyen: {result['pending']} · İşlenen: {result['running']} · Hatalı: {result['failed']}\n"
                    f"Son tamamlanan iş: {result['last_done'] or 'Henüz yok'}\n"
                    f"Sıradaki en eski iş: {str(result['oldest_due_seconds'])+' sn' if result['oldest_due_seconds'] is not None else 'Hazır iş yok'}\n"
                    f"Son Telegram hatası: {escape(health['last_error'])}\n\n<i>Bu ekran yalnızca bu çalışan örneğin bilgisini gösterir.</i>")
            rows += [[cb('🔄 Yenile','ins_health'),cb('📋 Son hatalar','insq_attention_0')]]
        elif kind == 'categories':
            categories = await conn.fetch("SELECT category,COUNT(*) FILTER(WHERE is_available AND media_type='photo') photo,COUNT(*) FILTER(WHERE is_available AND media_type='video') video,COUNT(*) FILTER(WHERE NOT is_available) inactive FROM media_hashes GROUP BY category ORDER BY category")
            text = '📊 <b>Kategori İstatistikleri</b>\n\n' + ('\n'.join(f"<b>{escape(r['category'] or '-')}</b> · 📸 {r['photo']} · 🎬 {r['video']} · ⏸ {r['inactive']}" for r in categories) or 'Kayıt yok.')
            rows += [[cb('📸 Fotoğrafa göre','inscat_photo'),cb('🎬 Videoya göre','inscat_video')],[cb('⏸ Pasif içerikler','inscat_inactive')]]
            rows += [[cb('📈 7 günlük talep','insdemand_7')]]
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
            rows.insert(3,[cb('📋 Tüm şikâyetler','insfilter_all_0')])
        elif kind == 'roles':
            members=await conn.fetch('SELECT user_id,is_mod,is_support FROM users WHERE is_mod OR is_support ORDER BY user_id LIMIT 50')
            text='👥 <b>Yetkili Yönetimi</b>\n\n'+ ('\n'.join(f"<code>{r['user_id']}</code> · {'Moderatör ' if r['is_mod'] else ''}{'Destek' if r['is_support'] else ''}" for r in members) or 'Kayıtlı yetkili yok.')
            rows.append([cb('🛡 Moderatörler','insroles_mod'),cb('🎧 Destek Yetkilileri','insroles_support')])
            rows.append([cb('➕ Yetkili Ekle','insrole_add'),cb('➖ Yetki Kaldır','insrole_remove')])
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
            from database_backup import ISTANBUL
            lines = [(r['created_at'].astimezone(ISTANBUL).replace(tzinfo=None),f"{r['admin_id']} · {escape(r['action'])} · {escape(r['target'] or '-')}") for r in actions]
            lines += [(r['created_at'].astimezone(ISTANBUL).replace(tzinfo=None),f"{r['actor']} · {escape(r['reason'])} · {'onay' if r['approved'] else 'ret'}") for r in decisions]
            lines.sort(key=lambda x:x[0],reverse=True)
            text = '📜 <b>Yetkili İşlemleri</b>\n\n' + ('\n'.join(f"{when:%d.%m %H:%M} · {line}" for when,line in lines[:15]) or 'Kayıt yok.')
            rows.append([cb('🔎 Yetkili veya hedef ID ara','insaudit_search')])
            rows.append([cb('📅 Bugün','insaudit_today'),cb('📅 Son 7 gün','insaudit_week')])
    rows.append([cb('🔙 Yönetim Merkezi','am_home')])
    await call.message.edit_text(text,reply_markup=buttons(rows),parse_mode='HTML')
    await call.answer()


@router.callback_query(F.data == 'insaudit_search')
async def audit_search_start(call: CallbackQuery,state: FSMContext):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    await state.set_state(AdminControl.audit_search)
    await call.message.edit_text('Yetkili veya hedef kullanıcı/içerik ID yazın.',reply_markup=buttons([[cb('🔙 İptal','ins_audit')]]))
    await call.answer()


@router.callback_query(F.data.in_({'insaudit_today','insaudit_week'}))
async def audit_by_date(call: CallbackQuery, db):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    days=0 if call.data=='insaudit_today' else 6
    async with db.acquire() as conn:
        actions=await conn.fetch("SELECT admin_id,action,target,created_at FROM admin_audit WHERE created_at >= ((NOW() AT TIME ZONE 'Europe/Istanbul')::date-$1::int)::timestamp AT TIME ZONE 'Europe/Istanbul' ORDER BY created_at DESC LIMIT 30",days)
        decisions=await conn.fetch("SELECT actor,reason,approved,reversed_at,created_at FROM report_decisions WHERE created_at >= ((NOW() AT TIME ZONE 'Europe/Istanbul')::date-$1::int)::timestamp AT TIME ZONE 'Europe/Istanbul' ORDER BY created_at DESC LIMIT 30",days)
    from database_backup import ISTANBUL
    lines=[(r['created_at'].astimezone(ISTANBUL),f"{r['admin_id']} · {escape(r['action'])} · {escape(r['target'] or '-')}") for r in actions]
    lines += [(r['created_at'].astimezone(ISTANBUL),f"{r['actor']} · {escape(r['reason'])} · {'geri alındı' if r['reversed_at'] else 'onay' if r['approved'] else 'ret'}") for r in decisions]
    lines.sort(key=lambda r:r[0],reverse=True)
    text='📜 <b>Yetkili İşlemleri — '+('Bugün' if days==0 else 'Son 7 gün')+'</b>\n\n'+ ('\n'.join(f'{date:%d.%m %H:%M} · {line}' for date,line in lines[:25]) or 'Kayıt yok.')
    await call.message.edit_text(text,parse_mode='HTML',reply_markup=buttons([[cb('🔙 Yetkili İşlemleri','ins_audit')]]));await call.answer()


@router.message(AdminControl.audit_search,F.chat.type == 'private')
async def audit_search_input(message: Message,state: FSMContext,db):
    if message.from_user.id != config.ADMIN_ID:return
    value=(message.text or '').strip()
    if not value.isdigit():return await message.answer('Lütfen sayısal bir ID yazın.')
    async with db.acquire() as conn:
        actions=await conn.fetch('SELECT admin_id,action,target,details,created_at FROM admin_audit WHERE admin_id=$1 OR target=$2 ORDER BY id DESC LIMIT 15',int(value),value)
        decisions=await conn.fetch('SELECT actor,reason,approved,reversed_at,created_at FROM report_decisions WHERE actor=$1 OR message_id=$1 ORDER BY id DESC LIMIT 15',int(value))
    from database_backup import ISTANBUL
    lines=[(r['created_at'].astimezone(ISTANBUL).replace(tzinfo=None),f"{r['admin_id']} · {escape(r['action'])} · {escape(r['target'] or '-')} · {escape((r['details'] or '')[:80])}") for r in actions]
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


@router.callback_query(F.data.in_({'insroles_mod','insroles_support'}))
async def role_list(call: CallbackQuery, db):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    column='is_mod' if call.data=='insroles_mod' else 'is_support'
    async with db.acquire() as conn:
        members=await conn.fetch(f'SELECT user_id,first_name FROM users WHERE {column}=TRUE ORDER BY user_id LIMIT 100')
    title='Moderatörler' if column=='is_mod' else 'Destek Yetkilileri'
    lines=[f"• <code>{r['user_id']}</code> · {escape(r['first_name'] or '-')}" for r in members]
    await call.message.edit_text(f'👥 <b>{title}</b>\n\n'+('\n'.join(lines) if lines else 'Kayıt yok.'),parse_mode='HTML',reply_markup=buttons([[cb('🔙 Yetkili Yönetimi','ins_roles')]]));await call.answer()


@router.callback_query(F.data.in_({'insrole_add','insrole_remove'}))
async def role_change_start(call: CallbackQuery,state: FSMContext):
    if not owner(call):return await call.answer('Yetkiniz yok.',show_alert=True)
    action='ekle' if call.data=='insrole_add' else 'kaldir'
    await state.set_state(AdminControl.role_input);await state.set_data({'role_action':action})
    await call.message.edit_text(f'Kullanıcı ID ve rol yazın.\nÖrnek: <code>123456 mod</code>\nRoller: <code>mod</code>, <code>destek</code>\nİşlem: {action}',parse_mode='HTML',reply_markup=buttons([[cb('🔙 İptal','ins_roles')]]));await call.answer()


@router.message(AdminControl.role_input,F.chat.type == 'private')
async def role_apply(message: Message,state: FSMContext,db):
    if message.from_user.id != config.ADMIN_ID:return
    parts=(message.text or '').lower().split()
    if len(parts)==2:
        action=(await state.get_data()).get('role_action')
        if action in ('ekle','kaldir'):parts.append(action)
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
    parts=call.data.removeprefix('insfilter_').split('_')
    mode=parts[0]
    if len(parts)>2 or (len(parts)==2 and not parts[1].isdigit()):return await call.answer('Geçersiz sayfa.',show_alert=True)
    page=min(int(parts[1]),100000) if len(parts)==2 else 0
    queries = {
        'all': 'TRUE',
        'pending': "EXISTS(SELECT 1 FROM media_reports r WHERE r.message_id=c.message_id AND r.active)",
        'hidden': "c.status='hidden'",
        'approved': "EXISTS(SELECT 1 FROM report_decisions d WHERE d.message_id=c.message_id AND d.approved AND d.reversed_at IS NULL)",
        'rejected': "EXISTS(SELECT 1 FROM report_decisions d WHERE d.message_id=c.message_id AND NOT d.approved AND d.reversed_at IS NULL)",
        'reversed': "EXISTS(SELECT 1 FROM report_decisions d WHERE d.message_id=c.message_id AND d.reversed_at IS NOT NULL)",
    }
    if mode not in queries:return await call.answer('Geçersiz filtre.',show_alert=True)
    async with db.acquire() as conn:
        records=await conn.fetch(f"SELECT {REPORT_COLUMNS} FROM report_cases c LEFT JOIN media_hashes m ON m.message_id=c.message_id WHERE {queries[mode]} ORDER BY c.updated_at DESC,c.message_id DESC LIMIT 11 OFFSET $1",page*10)
    await show_report_results(call,records,mode,page)


async def show_report_results(call, records, mode=None, page=0):
    more=len(records)>10
    records=records[:10]
    text='🚨 <b>Şikâyet Sonuçları</b>\n\n' + ('\n\n'.join(report_details(r) for r in records) or 'Kayıt bulunamadı.')
    rows=[]; chat=str(config.LOG_CHANNEL_ID)
    if chat.startswith('-100') and chat[4:].isdigit():
        rows += [[{'text':f"📄 #{r['message_id']} kartı",'url':f"https://t.me/c/{chat[4:]}/{r['card_message_id']}"}] for r in records[:15] if r['card_message_id']]
    nav=[]
    if mode and page:nav.append(cb('⬅️ Önceki',f'insfilter_{mode}_{page-1}'))
    if mode and more:nav.append(cb('Sonraki ➡️',f'insfilter_{mode}_{page+1}'))
    if nav:rows.append(nav)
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
        rows=await conn.fetch(f'SELECT {REPORT_COLUMNS} FROM report_cases c LEFT JOIN media_hashes m ON m.message_id=c.message_id WHERE c.message_id=$1 OR c.uploader_id=$1 ORDER BY c.updated_at DESC LIMIT 20',int(value))
    await state.clear()
    text='🚨 <b>Arama Sonuçları</b>\n\n'+ ('\n\n'.join(report_details(r) for r in rows) or 'Kayıt bulunamadı.')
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
