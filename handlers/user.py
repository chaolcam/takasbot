from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.filters import CommandStart, Command
from asyncpg import Pool

from keyboards.inline import get_main_menu

router = Router()

@router.message(CommandStart())
async def cmd_start(message: Message, db: Pool):
    user_id = message.from_user.id
    username = message.from_user.username
    first_name = message.from_user.first_name
    args = message.text.split()
    referrer_id = None
    if len(args) > 1 and args[1].isdigit():
        referrer_id = int(args[1])
        
    async with db.acquire() as conn:
        exists = await conn.fetchval('SELECT user_id FROM users WHERE user_id = $1', user_id)
        if not exists:
            await conn.execute('''
                INSERT INTO users (user_id, username, first_name, nsfw_photo_tokens, nsfw_video_tokens)
                VALUES ($1, $2, $3, 1, 0)
            ''', user_id, username, first_name)
            
            if referrer_id and referrer_id != user_id:
                # Referansa jeton ver
                await conn.execute('''
                    UPDATE users SET 
                        nsfw_photo_tokens = COALESCE(nsfw_photo_tokens,0) + 2,
                        nsfw_video_tokens = COALESCE(nsfw_video_tokens,0) + 4,
                        referral_count = COALESCE(referral_count,0) + 1 
                    WHERE user_id = $1
                ''', referrer_id)
                ref_user = await conn.fetchrow('SELECT referral_count, vip_until FROM users WHERE user_id = $1', referrer_id)
                
                try:
                    await message.bot.send_message(referrer_id, f"🎉 Davet ettiğin bir kullanıcı ({first_name}) bota katıldı! Toplam <b>6 Jeton</b> (2 Fotoğraf, 4 Video) kazandın.", parse_mode="HTML")
                except:
                    pass
                    
                if ref_user and ref_user['referral_count'] > 0 and ref_user['referral_count'] % 10 == 0:
                    current_vip = ref_user['vip_until']
                    from datetime import datetime, timedelta
                    now = datetime.now()
                    if current_vip and current_vip > now:
                        new_vip = current_vip + timedelta(days=1)
                        await conn.execute('UPDATE users SET vip_until = $1 WHERE user_id = $2', new_vip, referrer_id)
                    else:
                        new_vip = now + timedelta(days=1)
                        await conn.execute('UPDATE users SET vip_until = $1, vip_started_at = $3 WHERE user_id = $2', new_vip, referrer_id, now)
                        
                    try:
                        await message.bot.send_message(referrer_id, f"🎊 <b>Tebrikler!</b> Toplam {ref_user['referral_count']} davete ulaştığın için <b>1 GÜNLÜK VIP ÜYELİK</b> kazandın!", parse_mode="HTML")
                    except:
                        pass
        
    from utils import get_profile_text
    welcome_text = await get_profile_text(user_id, db, message.bot)
    bot_info = await message.bot.get_me()
    await message.answer(welcome_text, reply_markup=get_main_menu(user_id, bot_info.username), parse_mode="HTML")

@router.callback_query(F.data.startswith("check_sub"))
async def check_sub_callback(call: CallbackQuery, db: Pool):
    # Eğer bu handler çalışıyorsa middleware'den (üye kontrolünden) başarıyla geçmiş demektir.
    try:
        await call.message.delete()
    except: pass
    
    # Check if there is a referrer ID in the callback data
    parts = call.data.split("_")
    referrer_id = None
    if len(parts) > 2 and parts[2].isdigit():
        referrer_id = int(parts[2])
        
    user_id = call.from_user.id
    
    if referrer_id and referrer_id != user_id:
        async with db.acquire() as conn:
            # Sadece kullanıcı DB'de yeni oluşturulduysa (veya hiç referans bonusu almadıysa)
            # Ama middleware'de auto-insert olduğu için referral_count null/0 olabilir vs kontrolü yapalım
            # Yada basitçe kullanıcının ilk kaydıysa diye bakabilirdik.
            # Şimdilik direkt veriyoruz, çünkü buraya sadece ForceSub'dan yeni geçenler düşüyor
            # Ve force_sub_menu'deki cb_data'da sadece ilk '/start 123' atıldığında ref_id oluyor.
            
            # Daha güvenli olması için kullanıcının ref_by sütunu eklenebilir ama şu an basit tutalım.
            await conn.execute('''
                UPDATE users SET 
                    nsfw_photo_tokens = COALESCE(nsfw_photo_tokens,0) + 2,
                    nsfw_video_tokens = COALESCE(nsfw_video_tokens,0) + 4,
                    referral_count = COALESCE(referral_count,0) + 1 
                WHERE user_id = $1
            ''', referrer_id)
            
            ref_user = await conn.fetchrow('SELECT referral_count, vip_until FROM users WHERE user_id = $1', referrer_id)
            
            try:
                await call.bot.send_message(referrer_id, f"🎉 Davet ettiğin bir kullanıcı ({call.from_user.first_name}) kanallara katıldı! Toplam <b>6 Jeton</b> (2 Fotoğraf, 4 Video) kazandın.", parse_mode="HTML")
            except:
                pass
                
            if ref_user and ref_user['referral_count'] > 0 and ref_user['referral_count'] % 10 == 0:
                current_vip = ref_user['vip_until']
                from datetime import datetime, timedelta
                now = datetime.now()
                if current_vip and current_vip > now:
                    new_vip = current_vip + timedelta(days=1)
                    await conn.execute('UPDATE users SET vip_until = $1 WHERE user_id = $2', new_vip, referrer_id)
                else:
                    new_vip = now + timedelta(days=1)
                    await conn.execute('UPDATE users SET vip_until = $1, vip_started_at = $3 WHERE user_id = $2', new_vip, referrer_id, now)
                    
                try:
                    await call.bot.send_message(referrer_id, f"🎊 <b>Tebrikler!</b> Toplam {ref_user['referral_count']} davete ulaştığın için <b>1 GÜNLÜK VIP ÜYELİK</b> kazandın!", parse_mode="HTML")
                except:
                    pass
    
    from utils import get_profile_text
    welcome_text = await get_profile_text(call.from_user.id, db, call.bot)
    bot_info = await call.bot.get_me()
    
    await call.message.answer("✅ <b>Kanallara katıldığınız için teşekkürler!</b>\n\n" + welcome_text, reply_markup=get_main_menu(call.from_user.id, bot_info.username), parse_mode="HTML")

@router.message(Command("kod"))
async def cmd_kod(message: Message, db: Pool):
    args = message.text.split()
    if len(args) < 2:
        return await message.answer("Kullanım: /kod [Hediye_Kodu]")
        
    code = args[1].upper()
    user_id = message.from_user.id
    
    async with db.acquire() as conn:
        promo = await conn.fetchrow('SELECT * FROM promo_codes WHERE code = $1 AND is_active = TRUE', code)
        
        if not promo:
            return await message.answer("❌ Geçersiz veya süresi dolmuş bir kod girdiniz.")
            
        if promo['current_uses'] >= promo['max_uses']:
            return await message.answer("❌ Maalesef bu kodun kullanım sınırı dolmuş.")
            
        used = await conn.fetchval('SELECT 1 FROM user_promo_codes WHERE user_id = $1 AND code = $2', user_id, code)
        if used:
            return await message.answer("❌ Bu kodu zaten kullandınız.")
            
        # Ödülleri Uygula
        async with conn.transaction():
            await conn.execute('INSERT INTO user_promo_codes (user_id, code) VALUES ($1, $2)', user_id, code)
            await conn.execute('UPDATE promo_codes SET current_uses = current_uses + 1 WHERE code = $1', code)
            
            photo = promo['photo_reward']
            video = promo['video_reward']
            vip = promo['vip_days']
            
            if photo > 0 or video > 0:
                await conn.execute('UPDATE users SET nsfw_photo_tokens = nsfw_photo_tokens + $1, nsfw_video_tokens = nsfw_video_tokens + $2 WHERE user_id = $3', photo, video, user_id)
                
            if vip > 0:
                user = await conn.fetchrow('SELECT vip_until FROM users WHERE user_id = $1', user_id)
                current_vip = user['vip_until']
                from datetime import datetime, timedelta
                now = datetime.now()
                if current_vip and current_vip > now:
                    new_vip = current_vip + timedelta(days=vip)
                    await conn.execute('UPDATE users SET vip_until = $1 WHERE user_id = $2', new_vip, user_id)
                else:
                    new_vip = now + timedelta(days=vip)
                    await conn.execute('UPDATE users SET vip_until = $1, vip_started_at = $3 WHERE user_id = $2', new_vip, user_id, now)
                
    rewards_text = []
    if photo > 0: rewards_text.append(f"<b>{photo} Fotoğraf Jetonu</b>")
    if video > 0: rewards_text.append(f"<b>{video} Video Jetonu</b>")
    if vip > 0: rewards_text.append(f"<b>{vip} Gün VIP Üyelik</b>")
    
    await message.answer(f"🎉 <b>Tebrikler! Kodu başarıyla kullandınız.</b>\n\nHesabınıza eklenenler:\n" + "\n".join([f"🎁 {r}" for r in rewards_text]), parse_mode="HTML")

@router.message(Command("ref"))
async def cmd_ref(message: Message, db: Pool):
    user_id = message.from_user.id
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT referral_count FROM users WHERE user_id = $1', user_id)
        if not user:
            return
            
    bot_info = await message.bot.get_me()
    text = (
        "👥 <b>Referans (Davet) Sistemi</b>\n\n"
        f"Davet Ettiğin Kişi Sayısı: <b>{user['referral_count']}</b>\n\n"
        "🔗 <b>Davet Linkin:</b>\n"
        f"<code>https://t.me/{bot_info.username}?start={user_id}</code>\n\n"
        "<i>Bu linkle bota katılan her kişi için <b>6 Jeton (2 Foto, 4 Video)</b> kazanırsın!</i>\n"
        "<i>Ayrıca her 10 davette 1 Günlük VIP kazanırsın!</i>"
    )
    
    from keyboards.inline import get_ref_menu
    await message.answer(text, reply_markup=get_ref_menu(user_id, bot_info.username), parse_mode="HTML")

