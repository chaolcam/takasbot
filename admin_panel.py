"""Owner-only interactive controls. All mutations are recorded in admin_audit."""
import re
import uuid
from datetime import datetime, timedelta
from html import escape

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, InlineKeyboardButton, InlineKeyboardMarkup
from asyncpg import Pool

import config
from admin_states import AdminControl
from economy import DEFAULT_SETTINGS, get_setting

router = Router()

ACTIONS = {
    'announce': ('📢 Duyuru', 'Göndermek istediğiniz duyuru metnini yazın. Gönderimden önce önizleme gösterilir.'),
    'coupon_new': ('🎟 Kupon oluştur', 'KOD KULLANIM_SINIRI FOTO_JETON VİDEO_JETON VIP_GÜN\nÖrnek: HEDIYE 100 5 2 0'),
    'coupon_edit': ('✏️ Kuponu düzenle', 'KOD KULLANIM_SINIRI FOTO_JETON VİDEO_JETON VIP_GÜN\nÖrnek: HEDIYE 200 5 2 0'),
    'coupon_on': ('✅ Kuponu aç', 'Açılacak kupon kodunu yazın.'),
    'coupon_off': ('⛔ Kuponu kapat', 'Kapatılacak kupon kodunu yazın.'),
    'price': ('💰 Fiyat değiştir', 'ÜRÜN_KODU YENİ_FİYAT\nÖrnek: stars_photo_10 30\nÜrün kodlarını fiyatlar ekranında görebilirsiniz.'),
    'limits': ('⚙️ Genel limit', 'normal YENİ_LIMIT veya vip YENİ_LIMIT\nÖrnek: normal 100\nVIP limiti günlük ortak içerik hakkıdır.'),
    'inspect': ('🔎 Kullanıcıyı incele', 'Kullanıcı ID yazın.'),
    'photo': ('🖼 Foto jetonu', 'KULLANICI_ID +MİKTAR veya KULLANICI_ID -MİKTAR\nÖrnek: 123456 +10'),
    'video': ('🎥 Video jetonu', 'KULLANICI_ID +MİKTAR veya KULLANICI_ID -MİKTAR'),
    'spin': ('🎰 Çark hakkı', 'KULLANICI_ID +MİKTAR veya KULLANICI_ID -MİKTAR'),
    'vip': ('👑 VIP günü', 'KULLANICI_ID +GÜN veya KULLANICI_ID -GÜN'),
    'upload_limit': ('⬆️ Kullanıcı yükleme limiti', 'KULLANICI_ID LİMİT yazın. Varsayılan kurala dönmek için limit yerine -1 yazın.'),
    'upload_reset': ('🔄 Yükleme sayacını sıfırla', 'Kullanıcı ID yazın.'),
    'vip_bonus': ('👑 VIP günlük hak ekle/çıkar', 'KULLANICI_ID +HAK veya KULLANICI_ID -HAK. Değişiklik günlük ortak limite uygulanır.'),
    'vip_reset': ('🔄 VIP kullanımını sıfırla', 'Kullanıcı ID yazın. VIP arşivi ve ücretsiz takas kullanım sayaçları sıfırlanır.'),
}


def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, callback_data=callback) for label, callback in row] for row in rows])


def owner(call):
    return bool(call.from_user and call.from_user.id == config.ADMIN_ID and call.message and call.message.chat.type == 'private')


@router.callback_query(F.data == 'am_home')
async def manage_home(call: CallbackQuery, state: FSMContext):
    if not owner(call): return await call.answer('Bu panel yalnızca kurucu içindir.', show_alert=True)
    await state.clear()
    rows = [[('🚨 Şikâyetler','ins_reports'), ('🩺 Sistem Durumu','ins_health')],
            [('⚙️ Kuyruk ve Hatalar','ins_queue'), ('📊 Kategoriler','ins_categories')],
            [('👥 Yetkili Yönetimi','ins_roles')], [('👤 Kullanıcı ve haklar','am_users')], [('💰 Market ve fiyatlar','am_shop')],
            [('🎟 Kuponlar','am_coupons')], [('⚙️ Sistem ve limitler','am_system')], [('📜 Yetkili işlemleri','ins_audit')],
            [('📢 Duyuru gönder','am_action_announce')], [('🔙 Panele dön','admin_dashboard')]]
    await call.message.edit_text('🛠 <b>Yönetim Merkezi</b>\n\nBir bölüm seçin:', reply_markup=keyboard(rows), parse_mode='HTML')
    await call.answer()


@router.callback_query(F.data.in_({'am_users','am_shop','am_coupons','am_system'}))
async def manage_section(call: CallbackQuery, db: Pool, state: FSMContext):
    if not owner(call): return await call.answer('Yetkiniz yok.', show_alert=True)
    await state.clear()
    name = call.data[3:]
    if name == 'users':
        keys = ['inspect','photo','video','spin','vip','upload_limit','upload_reset','vip_bonus','vip_reset']
        title = '👤 Kullanıcı ve hak yönetimi'
    elif name == 'shop':
        keys = ['price']
        async with db.acquire() as conn:
            rows_db = await conn.fetch("SELECT key,value FROM app_settings WHERE key LIKE 'stars_%' OR key LIKE 'points_%' ORDER BY key")
        title = '💰 <b>Ürün fiyatları</b>\n\n' + '\n'.join(f"<code>{r['key']}</code>: {r['value']}" for r in rows_db)
    elif name == 'coupons':
        keys = ['coupon_new','coupon_edit','coupon_on','coupon_off']
        async with db.acquire() as conn:
            coupons = await conn.fetch('SELECT code,current_uses,max_uses,is_active FROM promo_codes ORDER BY id DESC LIMIT 15')
        title = '🎟 <b>Son kuponlar</b>\n\n' + ('\n'.join(f"<code>{escape(r['code'])}</code> — {r['current_uses']}/{r['max_uses']} {'✅' if r['is_active'] else '⛔'}" for r in coupons) or 'Kupon yok.')
    else:
        keys = ['limits']
        async with db.acquire() as conn:
            enabled = await get_setting(conn,'force_sub_enabled')
            normal = await get_setting(conn,'upload_limit_normal')
            vip_limit = await get_setting(conn,'vip_daily_limit')
        title = f"⚙️ <b>Sistem</b>\n\nZorunlu katılım: {'Açık' if enabled else 'Kapalı'}\nNormal yükleme: {normal}/gün\nVIP günlük ortak hak: {vip_limit}"
    rows = [[(ACTIONS[key][0],f'am_action_{key}')] for key in keys]
    if name == 'system': rows.append([('🔄 Zorunlu katılımı aç/kapat','am_force_toggle')])
    if name == 'system': rows.append([('🗄 Yedek Durumu','ins_backup')])
    rows.append([('🔙 Yönetim Merkezi','am_home')])
    await call.message.edit_text(title, reply_markup=keyboard(rows), parse_mode='HTML')
    await call.answer()


@router.callback_query(F.data == 'am_audit')
async def recent_admin_actions(call: CallbackQuery, db: Pool):
    if not owner(call): return await call.answer('Yetkiniz yok.', show_alert=True)
    async with db.acquire() as conn:
        rows = await conn.fetch('SELECT action, target, details FROM admin_audit ORDER BY id DESC LIMIT 15')
    lines = [f"• <code>{escape(r['action'])}</code> | {escape(r['target'] or '-')} | {escape((r['details'] or '')[:80])}" for r in rows]
    await call.message.edit_text('📜 <b>Son yönetici işlemleri</b>\n\n' + ('\n'.join(lines) if lines else 'Henüz işlem yok.'), reply_markup=keyboard([[('🔙 Yönetim Merkezi','am_home')]]), parse_mode='HTML')
    await call.answer()


@router.callback_query(F.data == 'am_force_toggle')
async def toggle_force(call: CallbackQuery, db: Pool):
    if not owner(call): return await call.answer('Yetkiniz yok.', show_alert=True)
    async with db.acquire() as conn:
        async with conn.transaction():
            value = await conn.fetchval("UPDATE app_settings SET value=CASE WHEN value=1 THEN 0 ELSE 1 END, updated_at=NOW() WHERE key='force_sub_enabled' RETURNING value")
            await conn.execute('INSERT INTO admin_audit (admin_id,action,details) VALUES ($1,$2,$3)', call.from_user.id, 'force_sub', str(value))
    await call.answer('Zorunlu katılım açıldı.' if value else 'Zorunlu katılım kapatıldı.', show_alert=True)
    # Refresh through a normal section selection.
    await call.message.edit_text('⚙️ Durum güncellendi.', reply_markup=keyboard([[('⚙️ Sistem','am_system')],[('🔙 Yönetim Merkezi','am_home')]]))


@router.callback_query(F.data.startswith('am_action_'))
async def select_action(call: CallbackQuery, state: FSMContext):
    if not owner(call): return await call.answer('Yetkiniz yok.', show_alert=True)
    action = call.data.removeprefix('am_action_')
    if action not in ACTIONS: return await call.answer('İşlem bulunamadı.', show_alert=True)
    await state.set_state(AdminControl.waiting_input)
    await state.set_data({'admin_action': action})
    await call.message.edit_text(f"<b>{ACTIONS[action][0]}</b>\n\n{escape(ACTIONS[action][1])}", reply_markup=keyboard([[('❌ İptal','am_home')]]), parse_mode='HTML')
    await call.answer()


def parse_int(value, minimum=-1000000, maximum=1000000):
    try: number = int(value)
    except (TypeError, ValueError): raise ValueError('Lütfen geçerli bir tam sayı girin.')
    if not minimum <= number <= maximum: raise ValueError(f'Sayı {minimum} ile {maximum} arasında olmalı.')
    return number


async def apply_admin_input(conn, admin_id, action, raw):
    parts = raw.split()
    target = None
    if action in ('coupon_new','coupon_edit'):
        if len(parts) != 5 or not re.fullmatch(r'[A-Za-z0-9]{3,32}', parts[0]):
            raise ValueError('KOD KULLANIM FOTO VİDEO VIP biçiminde girin; kod harf/rakam olmalı.')
        code = parts[0].upper()
        max_uses = parse_int(parts[1],1,10000000)
        photo, video, vip_days = (parse_int(v,0,100000) for v in parts[2:])
        if action == 'coupon_new':
            result = await conn.fetchval('INSERT INTO promo_codes (code,max_uses,photo_reward,video_reward,vip_days) VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING RETURNING code', code,max_uses,photo,video,vip_days)
            if not result: raise ValueError('Bu kupon zaten var; düzenle seçeneğini kullanın.')
        else:
            result = await conn.fetchval('UPDATE promo_codes SET max_uses=$2, photo_reward=$3, video_reward=$4, vip_days=$5 WHERE code=$1 AND current_uses <= $2 RETURNING code', code,max_uses,photo,video,vip_days)
            if not result: raise ValueError('Kupon bulunamadı veya limit mevcut kullanımdan düşük.')
        target = code
    elif action in ('coupon_on','coupon_off'):
        if len(parts) != 1: raise ValueError('Yalnızca kupon kodunu yazın.')
        target = parts[0].upper()
        result = await conn.fetchval('UPDATE promo_codes SET is_active=$2 WHERE code=$1 RETURNING code', target, action == 'coupon_on')
        if not result: raise ValueError('Kupon bulunamadı.')
    elif action == 'price':
        if len(parts) != 2 or parts[0] not in DEFAULT_SETTINGS or not parts[0].startswith(('stars_','points_')):
            raise ValueError('Geçerli ürün kodu ve fiyat girin.')
        target, value = parts[0], parse_int(parts[1],1,1000000)
        await conn.execute('UPDATE app_settings SET value=$2,updated_at=NOW() WHERE key=$1', target,value)
    elif action == 'limits':
        if len(parts) != 2 or parts[0].lower() not in ('normal','vip'):
            raise ValueError('normal LİMİT veya vip LİMİT girin.')
        target = 'upload_limit_normal' if parts[0].lower() == 'normal' else 'vip_daily_limit'
        value = parse_int(parts[1],1,100000)
        await conn.execute('UPDATE app_settings SET value=$2,updated_at=NOW() WHERE key=$1',target,value)
    else:
        if not parts or not parts[0].isdigit(): raise ValueError('Önce kullanıcı ID girin.')
        uid = parse_int(parts[0],1,9223372036854775807)
        target = str(uid)
        user = await conn.fetchrow('SELECT user_id, vip_until, vip_daily_bonus, nsfw_photo_tokens, nsfw_video_tokens, extra_wheel_spins, points_balance, uploads_today, last_upload_date, upload_limit_override FROM users WHERE user_id=$1 FOR UPDATE', uid)
        if not user: raise ValueError('Kullanıcı bulunamadı.')
        if action == 'inspect':
            if len(parts) != 1: raise ValueError('Yalnızca kullanıcı ID girin.')
            expiry = user['vip_until'].strftime('%d.%m.%Y %H:%M') if user['vip_until'] else 'Yok'
            override = user['upload_limit_override'] if user['upload_limit_override'] is not None else 'Varsayılan'
            await conn.execute('INSERT INTO admin_audit (admin_id,action,target,details) VALUES ($1,$2,$3,$4)',admin_id,action,target,raw)
            return (f"👤 Kullanıcı {uid}\nFoto: {user['nsfw_photo_tokens'] or 0} | Video: {user['nsfw_video_tokens'] or 0}\n"
                    f"Çark: {user['extra_wheel_spins'] or 0} | Puan: {user['points_balance'] or 0}\n"
                    f"VIP bitiş: {expiry} | Günlük VIP farkı: {user['vip_daily_bonus'] or 0}\n"
                    f"Yükleme limiti: {override} | Son günlük sayaç: {user['uploads_today'] or 0}")
        if action in ('upload_reset','vip_reset'):
            if len(parts) != 1: raise ValueError('Yalnızca kullanıcı ID girin.')
            if action == 'upload_reset':
                await conn.execute('UPDATE users SET uploads_today=0,last_upload_date=CURRENT_DATE WHERE user_id=$1',uid)
            else:
                await conn.execute('DELETE FROM user_vip_category_pulls WHERE user_id=$1',uid)
                await conn.execute('UPDATE users SET free_pulls_today=0,last_free_pull_day=-1,last_free_pull_date=NULL WHERE user_id=$1',uid)
        else:
            if len(parts) != 2: raise ValueError('Kullanıcı ID ve miktar girin.')
            value = parse_int(parts[1],-100000,100000)
            if action in ('photo','video','spin'):
                col = {'photo':'nsfw_photo_tokens','video':'nsfw_video_tokens','spin':'extra_wheel_spins'}[action]
                updated = await conn.fetchval(f'UPDATE users SET {col}=COALESCE({col},0)+$2 WHERE user_id=$1 AND COALESCE({col},0)+$2 >= 0 RETURNING {col}',uid,value)
                if updated is None: raise ValueError('Bu işlem bakiyeyi sıfırın altına düşürür.')
                await conn.execute('INSERT INTO transaction_logs (user_id,action_type,amount,description) VALUES ($1,$2,$3,$4)',uid,'ADMIN_ADJUST',value,action)
            elif action == 'upload_limit':
                if value < -1: raise ValueError('Limit -1 veya sıfır ve üzeri olmalı.')
                await conn.execute('UPDATE users SET upload_limit_override=$2 WHERE user_id=$1',uid,None if value == -1 else value)
            elif action == 'vip_bonus':
                base = await get_setting(conn,'vip_daily_limit')
                if base + (user['vip_daily_bonus'] or 0) + value < 0: raise ValueError('Günlük VIP limiti sıfırın altına düşemez.')
                await conn.execute('UPDATE users SET vip_daily_bonus=COALESCE(vip_daily_bonus,0)+$2 WHERE user_id=$1',uid,value)
            elif action == 'vip':
                if not -3650 <= value <= 3650 or value == 0: raise ValueError('Gün miktarı -3650 ile 3650 arasında ve sıfırdan farklı olmalı.')
                now = datetime.now(); active = bool(user['vip_until'] and user['vip_until'] > now)
                if value < 0 and not active: raise ValueError('Kullanıcının aktif VIP üyeliği yok.')
                expiry = (user['vip_until'] if active else now) + timedelta(days=value)
                if expiry <= now:
                    await conn.execute('UPDATE users SET vip_until=NULL WHERE user_id=$1',uid)
                elif active:
                    await conn.execute('UPDATE users SET vip_until=$2 WHERE user_id=$1',uid,expiry)
                else:
                    await conn.execute('UPDATE users SET vip_until=$2,vip_started_at=$3,free_pulls_today=0,last_free_pull_day=-1,last_free_pull_date=NULL WHERE user_id=$1',uid,expiry,now)
                    await conn.execute('DELETE FROM user_vip_category_pulls WHERE user_id=$1',uid)
            else: raise ValueError('Bilinmeyen işlem.')
    await conn.execute('INSERT INTO admin_audit (admin_id,action,target,details) VALUES ($1,$2,$3,$4)',admin_id,action,target,raw)
    return f"✅ {ACTIONS[action][0]} işlemi kaydedildi."


@router.message(AdminControl.waiting_input, F.chat.type == 'private')
async def receive_admin_input(message: Message, state: FSMContext, db: Pool):
    if not message.from_user or message.from_user.id != config.ADMIN_ID: return
    data = await state.get_data(); action = data.get('admin_action'); raw = (message.text or '').strip()
    if action not in ACTIONS or not raw: return await message.answer('Geçerli bir metin girin veya panelden iptal edin.')
    if action == 'announce':
        if len(raw) > 3500: return await message.answer('Duyuru en fazla 3500 karakter olabilir.')
        await state.set_state(AdminControl.announce_confirm)
        await state.update_data(announcement=raw)
        return await message.answer('📢 <b>Duyuru Önizleme</b>\n\n' + escape(raw) + '\n\nGönderilsin mi?', reply_markup=keyboard([[('✅ Kuyruğa al','am_announce_confirm')],[('❌ İptal','am_home')]]), parse_mode='HTML')
    try:
        async with db.acquire() as conn:
            async with conn.transaction():
                result = await apply_admin_input(conn, message.from_user.id, action, raw)
    except ValueError as exc:
        return await message.answer(str(exc))
    await state.clear()
    await message.answer(result, reply_markup=keyboard([[('🔙 Yönetim Merkezi','am_home')]]))


@router.callback_query(AdminControl.announce_confirm, F.data == 'am_announce_confirm')
async def confirm_announcement(call: CallbackQuery, state: FSMContext, db: Pool):
    if not owner(call): return await call.answer('Yetkiniz yok.', show_alert=True)
    data = await state.get_data(); text = data.get('announcement')
    if not text: return await call.answer('Duyuru bulunamadı.', show_alert=True)
    broadcast_id = uuid.uuid4().hex
    async with db.acquire() as conn:
        async with conn.transaction():
            result = await conn.execute('''INSERT INTO background_jobs (job_key,kind,payload)
                SELECT 'broadcast:' || $1 || ':' || user_id::text, 'broadcast',
                jsonb_build_object('user_id',user_id,'text',$2::text,'broadcast_id',$1::text)
                FROM users WHERE is_active=TRUE AND is_banned=FALSE ON CONFLICT DO NOTHING''', broadcast_id, escape(text))
            await conn.execute('INSERT INTO admin_audit (admin_id,action,target,details) VALUES ($1,$2,$3,$4)',call.from_user.id,'broadcast',broadcast_id,f'{result} users')
    await state.clear()
    await call.message.edit_text(f"📢 Duyuru kuyruğa alındı: {result.split()[-1]} kullanıcı.\nDurum: /duyuru_durum {broadcast_id}", reply_markup=keyboard([[('🔙 Yönetim Merkezi','am_home')]]))
    await call.answer()
