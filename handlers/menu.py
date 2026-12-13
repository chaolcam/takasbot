from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, LabeledPrice
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from asyncpg import Pool
import config
from datetime import datetime, date, timedelta
import asyncio
import logging

from keyboards.inline import get_main_menu, get_ref_menu, get_wheel_menu
from utils import get_profile_text, get_home_text

logger = logging.getLogger(__name__)

router = Router()

@router.callback_query(F.data == "menu_main")
async def back_to_main(call: CallbackQuery, state: FSMContext, db: Pool):
    data = await state.get_data()
    upload_session = data.get('upload_session')
    if upload_session:
        from upload_progress import cancel_progress
        async with db.acquire() as conn:
            await conn.execute('INSERT INTO closed_upload_sessions (session_id) VALUES ($1) ON CONFLICT DO NOTHING', upload_session)
        await cancel_progress(upload_session)
    await state.clear()
    from handlers.upload import user_upload_stats
    user_upload_stats.pop(call.from_user.id, None)
    info_text = await get_home_text(call.from_user.id, db)
    bot_info = await call.bot.get_me()

    try:
        await call.message.edit_text(
            info_text,
            reply_markup=get_main_menu(call.from_user.id, bot_info.username),
            parse_mode="HTML"
        )
    except TelegramBadRequest as exc:
        if 'message is not modified' not in str(exc).lower():
            await call.message.answer(info_text, reply_markup=get_main_menu(call.from_user.id, bot_info.username), parse_mode='HTML')
    await call.answer()

@router.callback_query(F.data.in_({'menu_profile', 'menu_rewards'}))
async def profile_or_rewards(call: CallbackQuery, db: Pool):
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    if call.data == 'menu_profile':
        text = await get_profile_text(call.from_user.id, db, call.bot)
        rows = [[('👑 VIP Haklarım', 'menu_profile_vip'), ('💎 Puanlarım', 'menu_profile_points')],
                [('📋 İşlemlerim', 'menu_profile_history')], [('🔙 Ana Menü', 'menu_main')]]
    else:
        text = '🎁 <b>Ödüller</b>\n\nGünlük ödülünü alabilir veya çarkı çevirebilirsin.'
        rows = [[('🎁 Günlük Ödül', 'menu_daily_claim')], [('🎰 Şans Çarkı', 'menu_wheel')], [('🔙 Ana Menü', 'menu_main')]]
    await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t,callback_data=c) for t,c in row] for row in rows]), parse_mode='HTML')
    await call.answer()

@router.callback_query(F.data.in_({'menu_profile_vip', 'menu_profile_points', 'menu_profile_history'}))
async def profile_detail(call: CallbackQuery, db: Pool):
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    if call.data == 'menu_profile_vip':
        from utils import get_vip_text
        text = await get_vip_text(call.from_user.id, db)
    elif call.data == 'menu_profile_points':
        async with db.acquire() as conn:
            r = await conn.fetchrow('SELECT points_balance,total_stars_spent FROM users WHERE user_id=$1', call.from_user.id)
        spent = max(0, r['total_stars_spent'] or 0)
        text = f"💎 <b>Puanların</b>\n\nPuan: <b>{r['points_balance'] or 0}</b>\nKayıtlı harcama: <b>{spent} ⭐</b>\nSonraki 50 puan için: <b>{100 - spent % 100} ⭐</b>"
    else:
        from html import escape
        async with db.acquire() as conn:
            rows = await conn.fetch('SELECT action_type,amount,description FROM transaction_logs WHERE user_id=$1 ORDER BY id DESC LIMIT 10', call.from_user.id)
        lines = [f"• {escape(str(x['description'] or x['action_type']))} ({x['amount']})" for x in rows]
        text = '📋 <b>Son kayıtlı işlemlerin</b>\n\n' + ('\n'.join(lines) if lines else 'Kayıtlı işlem bulunamadı.') + '\n\n<i>Yalnızca mevcut kayıtlar gösterilir; bazı eski işlemler eksik olabilir.</i>'
    buttons = [[InlineKeyboardButton(text='🔙 Profilim',callback_data='menu_profile')]]
    if call.data == 'menu_profile_vip': buttons.insert(0,[InlineKeyboardButton(text='👑 VIP İçeriklere Git',callback_data='menu_vip_download')])
    if call.data == 'menu_profile_points': buttons.insert(0,[InlineKeyboardButton(text='🎁 Puan Marketi',callback_data='store_points')])
    await call.message.edit_text(text,reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),parse_mode='HTML')
    await call.answer()

@router.callback_query(F.data == "menu_ref")
async def show_ref_menu(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT referral_count FROM users WHERE user_id = $1', user_id)
        if not user:
            return await call.answer("Hata oluştu.")

    bot_info = await call.bot.get_me()
    text = (
        "👥 <b>Referans (Davet) Sistemi</b>\n\n"
        f"Davet Ettiğin Kişi Sayısı: <b>{user['referral_count']}</b>\n\n"
        "🔗 <b>Davet Linkin:</b>\n"
        f"<code>https://t.me/{bot_info.username}?start={user_id}</code>\n\n"
        "<i>Bu linkle bota katılan her kişi için <b>4 Jeton (2 Foto, 2 Video)</b> kazanırsın!</i>\n"
        "<i>Ayrıca her 3 davette <b>1 Şans Çarkı (Jackpot) Çevirme Hakkı</b> kazanırsın!</i>"
    )

    try:
        await call.message.edit_text(text, reply_markup=get_ref_menu(user_id, bot_info.username), parse_mode="HTML")
    except TelegramBadRequest:
        pass
    await call.answer()

# --- GÜNLÜK ÖDÜL (DAILY CLAIM / STREAK) ---
@router.callback_query(F.data == "menu_daily_claim")
async def daily_claim_handler(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id
    now = datetime.now()
    today = now.date()
    yesterday = today - timedelta(days=1)

    async with db.acquire() as conn:
        async with conn.transaction():
            user = await conn.fetchrow('SELECT last_daily_claim, daily_streak, nsfw_photo_tokens, nsfw_video_tokens FROM users WHERE user_id = $1 FOR UPDATE', user_id)
            if not user:
                return await call.answer("Kullanıcı kaydı bulunamadı.", show_alert=True)

            last_claim = user['last_daily_claim']
            streak = user['daily_streak'] or 0

            if last_claim == today:
                tomorrow = datetime(now.year, now.month, now.day) + timedelta(days=1)
                remaining_seconds = int((tomorrow - now).total_seconds())
                hours_left = remaining_seconds // 3600
                mins_left = (remaining_seconds % 3600) // 60
                return await call.answer(
                    f"⏳ Bugünün ödülünü zaten aldınız!\n\n"
                    f"🔥 Mevcut Seriniz: {streak} Gün\n"
                    f"Yeni ödül için kalan süre: {hours_left} saat {mins_left} dakika.",
                    show_alert=True
                )

            # Streak hesapla
            if last_claim == yesterday:
                new_streak = streak + 1
            else:
                new_streak = 1

            # Ödülleri tanımla: 1 Foto, 2 Video
            photo_reward = 1
            video_reward = 2
            spin_bonus = 0
            bonus_text = ""

            # 3. gün streak bonusu (Her 3 gün üst üste girişte: 3, 6, 9, 12...): +1 Şans Çarkı (Jackpot) Çevirme Hakkı!
            if new_streak > 0 and new_streak % 3 == 0:
                spin_bonus = 1
                bonus_text += "\n\n🎰 <b>3 GÜNLÜK SERİ ÖDÜLÜ:</b> 3 gün üst üste giriş yaptığınız için <b>+1 Şans Çarkı (Jackpot) Çevirme Hakkı</b> kazandınız!"

            # 7. gün streak bonusu: Ekstra +2 Foto, +2 Video
            if new_streak > 0 and new_streak % 7 == 0:
                photo_reward += 2
                video_reward += 2
                bonus_text += "\n\n🔥 <b>7 GÜNLÜK SERİ BONUSU:</b> Ekstra +2 Fotoğraf ve +2 Video Jetonu hediye edildi!"

            await conn.execute('''
                UPDATE users
                SET nsfw_photo_tokens = COALESCE(nsfw_photo_tokens, 0) + $1,
                    nsfw_video_tokens = COALESCE(nsfw_video_tokens, 0) + $2,
                    extra_wheel_spins = COALESCE(extra_wheel_spins, 0) + $3,
                    last_daily_claim = $4,
                    daily_streak = $5
                WHERE user_id = $6
            ''', photo_reward, video_reward, spin_bonus, today, new_streak, user_id)

            await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, 'EARN_DAILY', photo_reward + video_reward, f'Günlük giriş ödülü (Seri: {new_streak})')
            if spin_bonus > 0:
                await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, 'EARN_WHEEL_STREAK', spin_bonus, f'3 Günlük seri jackpot hakkı (Seri: {new_streak})')

    await call.answer(f"🎉 Günlük ödülün hesabına eklendi! (+{photo_reward} Foto, +{video_reward} Video)", show_alert=True)

    bot_info = await call.bot.get_me()
    info_text = await get_home_text(user_id, db)
    claim_msg = (
        f"🎁 <b>GÜNLÜK GİRİŞ ÖDÜLÜ ALINDI!</b>\n\n"
        f"🖼️ +{photo_reward} Fotoğraf Jetonu\n"
        f"🎥 +{video_reward} Video Jetonu\n"
        f"🔥 Giriş Serisi: <b>{new_streak} Gün</b>"
        f"{bonus_text}\n\n"
        f"<i>Yarın tekrar gelerek serinizi koruyun ve ekstra ödüller kazanın!</i>"
    )
    try:
        await call.message.edit_text(claim_msg + "\n\n" + info_text, reply_markup=get_main_menu(user_id, bot_info.username), parse_mode="HTML")
    except TelegramBadRequest as exc:
        if 'message is not modified' not in str(exc).lower():
            await call.message.answer(claim_msg + '\n\n' + info_text, reply_markup=get_main_menu(user_id, bot_info.username), parse_mode='HTML')

# --- ŞANS ÇARKI (SLOT MAKİNESİ / LUCKY WHEEL) ---
@router.callback_query(F.data == "menu_wheel")
async def show_wheel_menu(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id

    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT extra_wheel_spins, daily_streak FROM users WHERE user_id = $1', user_id)
        if not user:
            return await call.answer("Kullanıcı kaydı bulunamadı.", show_alert=True)

        extra_spins = user['extra_wheel_spins'] or 0
        streak = user['daily_streak'] or 0

    days_to_next = 3 - (streak % 3)
    if days_to_next == 0:
        days_to_next = 3

    text = (
        "🎰 <b>ŞANS ÇARKI (SLOT MAKİNESİ)</b> 🎰\n\n"
        "Şansını dene ve büyük ödüller kazan!\n\n"
        f"🎟️ <b>Mevcut Çevirme Hakların:</b> <b>{extra_spins} Adet</b>\n"
        f"🔥 <b>Giriş Seriniz:</b> <b>{streak} Gün</b> <i>(Sonraki çark hakkına {days_to_next} gün kaldı)</i>\n\n"
        "🏆 <b>Olası Ödüller:</b>\n"
        "💎 <b>777 (Mega Jackpot):</b> 1 Gün VIP + 3 Foto + 3 Video Jetonu!\n"
        "🥇 <b>3 Aynı Sembol:</b> 3 Fotoğraf + 3 Video Jetonu!\n"
        "🥈 <b>2 Aynı Sembol:</b> 1 Fotoğraf + 1 Video Jetonu!\n"
        "🥉 <b>Teselli Ödülü:</b> 1 Fotoğraf Jetonu!\n\n"
        "💡 <b>Nasıl Çevirme Hakkı Kazanırım?</b>\n"
        "• 🎁 <b>Her 3 gün üst üste</b> günlük giriş yaparak <b>+1 Hak</b>\n"
        "• 👥 <b>Her 3 arkadaşını</b> davet ederek <b>+1 Hak</b>\n"
        "• 🛒 <b>Mağaza'dan</b> Yıldız ile çevirme hakkı satın alarak"
    )

    try:
        await call.message.edit_text(text, reply_markup=get_wheel_menu(extra_spins), parse_mode="HTML")
    except TelegramBadRequest:
        pass
    await call.answer()

@router.callback_query(F.data == "wheel_no_spins")
async def wheel_no_spins_alert(call: CallbackQuery):
    await call.answer(
        "❌ Çevirme hakkınız bulunmuyor!\n\n"
        "🎁 Her 3 gün üst üste günlük ödülünüzü alarak (+1 Hak),\n"
        "👥 Arkadaşlarınızı davet ederek (3 kişi = +1 Hak) veya\n"
        "🛒 Mağaza'dan Yıldız ile hak satın alabilirsiniz.",
        show_alert=True
    )

@router.callback_query(F.data == "wheel_buy_spin_stars")
async def buy_wheel_spin_stars(call: CallbackQuery, db: Pool):
    from keyboards.inline import get_store_spins_menu
    from economy import get_prices
    async with db.acquire() as conn:
        prices = await get_prices(conn, 'stars_spin_')
    await call.message.edit_text(
        "🎰 <b>Şans Çarkı (Jackpot) Çevirme Hakları</b>\n\n"
        "Şansınızı deneyerek büyük ödüller, jetonlar ve VIP kazanabileceğiniz avantajlı paketler:\n\n"
        "İstediğiniz paketi seçerek Yıldız ile anında satın alabilirsiniz:",
        reply_markup=get_store_spins_menu(prices),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "wheel_spin")
async def spin_wheel(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id
    now = datetime.now()

    async with db.acquire() as conn:
        remaining = await conn.fetchval('''
            UPDATE users SET extra_wheel_spins = extra_wheel_spins - 1
            WHERE user_id = $1 AND COALESCE(extra_wheel_spins, 0) > 0
            RETURNING extra_wheel_spins
        ''', user_id)
        if remaining is None:
            return await call.answer("❌ Çevirme hakkınız kalmadı!", show_alert=True)

    await call.answer("🎰 Slot makinesi çevriliyor...")

    # Telegram slot makinesi animasyonu başlat
    try:
        dice_msg = await call.message.answer_dice(emoji="🎰")
    except Exception:
        async with db.acquire() as conn:
            await conn.execute('UPDATE users SET extra_wheel_spins = COALESCE(extra_wheel_spins, 0) + 1 WHERE user_id = $1', user_id)
        raise
    dice_val = dice_msg.dice.value # 1 ile 64 arasında

    # Slot makinesi dönerken bekle (Telegram animasyon süresi)
    await asyncio.sleep(2.6)

    # Telegram Slot Makinesi Değer Haritalandırması (1-64):
    v = dice_val - 1
    r1 = v & 3
    r2 = (v >> 2) & 3
    r3 = (v >> 4) & 3

    reward_desc = ""
    photo_win = 0
    video_win = 0
    vip_win = 0

    if dice_val == 64:
        # 777 Jackpot!
        reward_desc = "🔥 <b>MEGA JACKPOT! (777)</b>\n👑 1 Gün VIP + 3 Foto + 3 Video Jetonu Kazandınız!"
        photo_win = 3
        video_win = 3
        vip_win = 1
    elif r1 == r2 == r3:
        # 3 Aynı Sembol
        reward_desc = "🎉 <b>BÜYÜK ÖDÜL! (3 AYNI SEMBOL)</b>\n🎁 3 Fotoğraf ve 3 Video Jetonu Kazandınız!"
        photo_win = 3
        video_win = 3
    elif r1 == r2 or r2 == r3 or r1 == r3:
        # 2 Aynı Sembol
        reward_desc = "✨ <b>İKİLİ EŞLEŞME!</b>\n🎁 1 Fotoğraf ve 1 Video Jetonu Kazandınız!"
        photo_win = 1
        video_win = 1
    else:
        # Teselli Ödülü
        reward_desc = "🍀 <b>TESELLİ ÖDÜLÜ!</b>\n🎁 1 Fotoğraf Jetonu Kazandınız!"
        photo_win = 1

    async with db.acquire() as conn:
        async with conn.transaction():
            if photo_win > 0 or video_win > 0:
                await conn.execute('''
                    UPDATE users
                    SET nsfw_photo_tokens = COALESCE(nsfw_photo_tokens, 0) + $1,
                        nsfw_video_tokens = COALESCE(nsfw_video_tokens, 0) + $2
                    WHERE user_id = $3
                ''', photo_win, video_win, user_id)
                await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, 'EARN_WHEEL', photo_win + video_win, f'Slot makinesi kazancı (Değer: {dice_val})')

            if vip_win > 0:
                user = await conn.fetchrow('SELECT vip_until FROM users WHERE user_id = $1 FOR UPDATE', user_id)
                current_vip = user['vip_until']
                if current_vip and current_vip > now:
                    new_vip = current_vip + timedelta(days=vip_win)
                    await conn.execute('UPDATE users SET vip_until = $1 WHERE user_id = $2', new_vip, user_id)
                else:
                    new_vip = now + timedelta(days=vip_win)
                    await conn.execute('''
                        UPDATE users
                        SET vip_until = $1,
                            vip_started_at = $3,
                            vip_pulls_today = 0,
                            free_pulls_today = 0,
                            last_vip_pull_day = -1,
                            last_free_pull_day = -1,
                            last_free_pull_date = NULL,
                            last_vip_pull_date = NULL
                        WHERE user_id = $2
                    ''', new_vip, user_id, now)
                    await conn.execute('DELETE FROM user_vip_category_pulls WHERE user_id = $1', user_id)
                await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, 'EARN_VIP_WHEEL', vip_win, 'Slot makinesinden 1 Gün VIP kazanıldı (777 Mega Jackpot)')

            updated_user = await conn.fetchrow('SELECT extra_wheel_spins, nsfw_photo_tokens, nsfw_video_tokens, vip_until FROM users WHERE user_id = $1', user_id)

    rem_extra = updated_user['extra_wheel_spins'] or 0
    rem_photo = updated_user['nsfw_photo_tokens'] or 0
    rem_video = updated_user['nsfw_video_tokens'] or 0
    user_vip_until = updated_user['vip_until']

    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from aiogram.types import InlineKeyboardButton

    builder = InlineKeyboardBuilder()
    if rem_extra > 0:
        builder.row(InlineKeyboardButton(text=f"🎰 Tekrar Çevir ({rem_extra} Hak)", callback_data="wheel_spin"))
    builder.row(InlineKeyboardButton(text="🛒 Mağazadan Çevirme Hakkı Al", callback_data="wheel_buy_spin_stars"))
    builder.row(InlineKeyboardButton(text="🔙 Ana Menü", callback_data="menu_main"))

    spin_status_text = f"<b>{rem_extra} Adet</b>"

    vip_status_line = ""
    if vip_win > 0:
        vip_status_line = "\n👑 <b>VIP Durumu:</b> ✅ 1 Gün Eklendi (Aktif!)"
    elif user_vip_until and user_vip_until > now:
        vip_status_line = "\n👑 <b>VIP Durumu:</b> ✅ Aktif"

    result_text = (
        f"🎰 <b>ŞANS ÇARKI SONUCU</b> 🎰\n\n"
        f"{reward_desc}\n\n"
        f"🎟️ <b>Kalan Çevirme Hakkınız:</b> {spin_status_text}\n"
        f"🪙 <b>Güncel Bakiyeniz:</b> {rem_photo} Fotoğraf | {rem_video} Video"
        f"{vip_status_line}"
    )

    await call.message.answer(result_text, reply_markup=builder.as_markup(), parse_mode="HTML")

    # 777 Mega Jackpot kazananı için özel kutlama mesajı
    if vip_win > 0:
        vip_congrats_text = (
            "🎉 <b>TEBRİKLER! 1 GÜNLÜK VIP KAZANDINIZ!</b> 👑\n\n"
            "🔥 <b>777 Mega Jackpot</b> tutturarak hesabınıza <b>1 Günlük VIP Üyelik</b> tanımlandı!\n\n"
            "💎 <b>VIP Ayrıcalıklarınız Anında Aktif:</b>\n"
            "• VIP arşivinden günlük ortak içerik çekme hakkı\n"
            "• Normal takas kategorilerinden günde <b>10 adet Bedava İçerik</b> çekme hakkı\n"
            "• İndirdiğiniz tüm medyaları telefonunuza kaydetme ve iletme özgürlüğü\n"
            "• VIP üyelerine günlük yükleme sınırı yok\n\n"
            "✨ <i>Ana menüden <b>👑 VIP İçerik Al</b> butonuna basarak özel arşivin tadını çıkarabilirsiniz!</i>"
        )
        try:
            await call.message.answer(vip_congrats_text, parse_mode="HTML")
        except Exception:
            pass

        try:
            admin_msg = (
                f"🎰 <b>777 MEGA JACKPOT KAZANILDI!</b>\n\n"
                f"👤 <b>Kullanıcı:</b> <code>{user_id}</code>\n"
                f"👑 <b>Ödül:</b> 1 Gün VIP + 3 Fotoğraf + 3 Video Jetonu"
            )
            await call.bot.send_message(config.ADMIN_ID, admin_msg, parse_mode="HTML")
        except Exception:
            pass
