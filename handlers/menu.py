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
from utils import get_profile_text

logger = logging.getLogger(__name__)

router = Router()

@router.callback_query(F.data == "menu_main")
async def back_to_main(call: CallbackQuery, state: FSMContext, db: Pool):
    await state.clear()
    from handlers.upload import user_upload_stats
    user_upload_stats.pop(call.from_user.id, None)
    info_text = await get_profile_text(call.from_user.id, db, call.bot)
    bot_info = await call.bot.get_me()
    
    try:
        await call.message.edit_text(
            info_text,
            reply_markup=get_main_menu(call.from_user.id, bot_info.username),
            parse_mode="HTML"
        )
    except TelegramBadRequest:
        pass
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
        user = await conn.fetchrow('SELECT last_daily_claim, daily_streak, nsfw_photo_tokens, nsfw_video_tokens FROM users WHERE user_id = $1', user_id)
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
        bonus_text = ""
        
        # 7. gün streak bonusu: Ekstra +2 Foto, +2 Video
        if new_streak > 0 and new_streak % 7 == 0:
            photo_reward += 2
            video_reward += 2
            bonus_text = "\n\n🔥 <b>7 GÜNLÜK SERİ BONUSU:</b> Ekstra +2 Fotoğraf ve +2 Video Jetonu hediye edildi!"
            
        await conn.execute('''
            UPDATE users 
            SET nsfw_photo_tokens = COALESCE(nsfw_photo_tokens, 0) + $1,
                nsfw_video_tokens = COALESCE(nsfw_video_tokens, 0) + $2,
                last_daily_claim = $3,
                daily_streak = $4
            WHERE user_id = $5
        ''', photo_reward, video_reward, today, new_streak, user_id)
        
        await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, 'EARN_DAILY', photo_reward + video_reward, f'Günlük giriş ödülü (Seri: {new_streak})')
        
    await call.answer(f"🎉 Günlük ödülün hesabına eklendi! (+{photo_reward} Foto, +{video_reward} Video)", show_alert=True)
    
    bot_info = await call.bot.get_me()
    info_text = await get_profile_text(user_id, db, call.bot)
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
    except Exception:
        pass

# --- ŞANS ÇARKI (SLOT MAKİNESİ / LUCKY WHEEL) ---
@router.callback_query(F.data == "menu_wheel")
async def show_wheel_menu(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id
    now = datetime.now()
    today = now.date()
    
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT last_wheel_spin, extra_wheel_spins, nsfw_video_tokens FROM users WHERE user_id = $1', user_id)
        if not user:
            return await call.answer("Kullanıcı kaydı bulunamadı.", show_alert=True)
            
        last_spin = user['last_wheel_spin']
        extra_spins = user['extra_wheel_spins'] or 0
        can_free = (last_spin != today)
        
    text = (
        "🎰 <b>ŞANS ÇARKI (SLOT MAKİNESİ)</b> 🎰\n\n"
        "Her gün şansını dene ve harika hediyeler kazan!\n\n"
        f"🆓 <b>Bugünkü Ücretsiz Hak:</b> {'✅ Var (1 Çevirme)' if can_free else '❌ Kullanıldı'}\n"
        f"🎟️ <b>Ekstra Çevirme Hakların:</b> {extra_spins} Adet\n\n"
        "🏆 <b>Olası Ödüller:</b>\n"
        "💎 <b>777 (Mega Jackpot):</b> 1 Gün VIP + 3 Foto + 3 Video Jetonu!\n"
        "🥇 <b>3 Aynı Sembol:</b> 3 Fotoğraf + 3 Video Jetonu!\n"
        "🥈 <b>2 Aynı Sembol:</b> 1 Fotoğraf + 1 Video Jetonu!\n"
        "🥉 <b>Teselli Ödülü:</b> 1 Fotoğraf Jetonu!\n\n"
        "<i>Ekstra çevirme hakkı almak için <b>Mağazadan</b> çevirme hakkı alabilir veya her 3 davetinizde <b>+1 Hak</b> kazanabilirsiniz!</i>"
    )
    
    try:
        await call.message.edit_text(text, reply_markup=get_wheel_menu(can_free, extra_spins), parse_mode="HTML")
    except TelegramBadRequest:
        pass
    await call.answer()

@router.callback_query(F.data == "wheel_buy_spin_stars")
async def buy_wheel_spin_stars(call: CallbackQuery):
    from keyboards.inline import get_store_spins_menu
    await call.message.edit_text(
        "🎰 <b>Şans Çarkı (Jackpot) Çevirme Hakları</b>\n\n"
        "Şansınızı deneyerek büyük ödüller, jetonlar ve VIP kazanabileceğiniz avantajlı paketler:\n\n"
        "İstediğiniz paketi seçerek Yıldız ile anında satın alabilirsiniz:",
        reply_markup=get_store_spins_menu(),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "wheel_spin")
async def spin_wheel(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id
    now = datetime.now()
    today = now.date()
    
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT last_wheel_spin, extra_wheel_spins, vip_until FROM users WHERE user_id = $1', user_id)
        if not user: return
        
        last_spin = user['last_wheel_spin']
        extra_spins = user['extra_wheel_spins'] or 0
        
        is_free_spin = (last_spin != today)
        if not is_free_spin and extra_spins <= 0:
            return await call.answer("❌ Çevirme hakkınız kalmadı! Aşağıdaki butondan hak alabilirsiniz.", show_alert=True)
            
        # Hakkı düş
        if is_free_spin:
            await conn.execute('UPDATE users SET last_wheel_spin = $1 WHERE user_id = $2', today, user_id)
        else:
            await conn.execute('UPDATE users SET extra_wheel_spins = extra_wheel_spins - 1 WHERE user_id = $1', user_id)

    await call.answer("🎰 Slot makinesi çevriliyor...")
    
    # Telegram slot makinesi animasyonu başlat
    dice_msg = await call.message.answer_dice(emoji="🎰")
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
        if photo_win > 0 or video_win > 0:
            await conn.execute('''
                UPDATE users 
                SET nsfw_photo_tokens = COALESCE(nsfw_photo_tokens, 0) + $1,
                    nsfw_video_tokens = COALESCE(nsfw_video_tokens, 0) + $2
                WHERE user_id = $3
            ''', photo_win, video_win, user_id)
            await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, 'EARN_WHEEL', photo_win + video_win, f'Slot makinesi kazancı (Değer: {dice_val})')
            
        if vip_win > 0:
            user = await conn.fetchrow('SELECT vip_until FROM users WHERE user_id = $1', user_id)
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
                        last_free_pull_day = -1
                    WHERE user_id = $2
                ''', new_vip, user_id, now)
            await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, 'EARN_VIP_WHEEL', vip_win, 'Slot makinesinden 1 Gün VIP kazanıldı (777 Mega Jackpot)')
                
        updated_user = await conn.fetchrow('SELECT extra_wheel_spins, last_wheel_spin, nsfw_photo_tokens, nsfw_video_tokens, vip_until FROM users WHERE user_id = $1', user_id)
        
    rem_extra = updated_user['extra_wheel_spins'] or 0
    can_free = (updated_user['last_wheel_spin'] != today)
    rem_photo = updated_user['nsfw_photo_tokens'] or 0
    rem_video = updated_user['nsfw_video_tokens'] or 0
    user_vip_until = updated_user['vip_until']
    
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    from aiogram.types import InlineKeyboardButton
    
    builder = InlineKeyboardBuilder()
    if can_free or rem_extra > 0:
        btn_text = "🎰 Tekrar Çevir (Ücretsiz)" if can_free else f"🎰 Tekrar Çevir ({rem_extra} Hak)"
        builder.row(InlineKeyboardButton(text=btn_text, callback_data="wheel_spin"))
    builder.row(InlineKeyboardButton(text="🛒 Mağazadan Çevirme Hakkı Al", callback_data="wheel_buy_spin_stars"))
    builder.row(InlineKeyboardButton(text="🔙 Ana Menü", callback_data="menu_main"))
    
    spin_status_text = f"<b>{rem_extra} Adet</b>" if not can_free else f"<b>1 Ücretsiz + {rem_extra} Ekstra</b>"
    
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
            "• Her VIP kategorisinden günde <b>3 Fotoğraf ve 3 Video</b> özel içerik çekme hakkı\n"
            "• Normal takas kategorilerinden günde <b>10 adet Bedava İçerik</b> çekme hakkı\n"
            "• İndirdiğiniz tüm medyaları telefonunuza kaydetme ve iletme özgürlüğü\n"
            "• Günlük 100 içerik yükleme limiti\n\n"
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
