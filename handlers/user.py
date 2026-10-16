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
                        nsfw_video_tokens = COALESCE(nsfw_video_tokens,0) + 2,
                        referral_count = COALESCE(referral_count,0) + 1 
                    WHERE user_id = $1
                ''', referrer_id)
                ref_user = await conn.fetchrow('SELECT referral_count, rewarded_ref_spins, vip_until FROM users WHERE user_id = $1', referrer_id)
                
                try:
                    await message.bot.send_message(referrer_id, f"🎉 Davet ettiğin bir kullanıcı ({first_name}) bota katıldı! Toplam <b>4 Jeton</b> (2 Fotoğraf, 2 Video) kazandın.", parse_mode="HTML")
                except:
                    pass
                    
                if ref_user:
                    curr_refs = ref_user['referral_count'] or 0
                    prev_rewarded = ref_user['rewarded_ref_spins'] or 0
                    eligible_spins = curr_refs // 3
                    new_spins = eligible_spins - prev_rewarded
                    if new_spins > 0:
                        await conn.execute('''
                            UPDATE users 
                            SET extra_wheel_spins = COALESCE(extra_wheel_spins, 0) + $1,
                                rewarded_ref_spins = $2
                            WHERE user_id = $3
                        ''', new_spins, eligible_spins, referrer_id)
                        try:
                            await message.bot.send_message(referrer_id, f"🎰 <b>Tebrikler!</b> Toplam {curr_refs} davete ulaştığın için <b>+{new_spins} Adet Şans Çarkı (Jackpot) Çevirme Hakkı</b> kazandın!", parse_mode="HTML")
                        except:
                            pass
        
    from utils import get_profile_text
    welcome_text = await get_profile_text(user_id, db, message.bot)
    bot_info = await message.bot.get_me()
    await message.answer(welcome_text, reply_markup=get_main_menu(user_id, bot_info.username), parse_mode="HTML")

@router.callback_query(F.data.startswith("check_sub"))
async def check_sub_callback(call: CallbackQuery, db: Pool):
    try:
        await call.message.delete()
    except: pass
    
    parts = call.data.split("_")
    referrer_id = None
    if len(parts) > 2 and parts[2].isdigit():
        referrer_id = int(parts[2])
        
    user_id = call.from_user.id
    
    if referrer_id and referrer_id != user_id:
        async with db.acquire() as conn:
            await conn.execute('''
                UPDATE users SET 
                    nsfw_photo_tokens = COALESCE(nsfw_photo_tokens,0) + 2,
                    nsfw_video_tokens = COALESCE(nsfw_video_tokens,0) + 2,
                    referral_count = COALESCE(referral_count,0) + 1 
                WHERE user_id = $1
            ''', referrer_id)
            
            ref_user = await conn.fetchrow('SELECT referral_count, rewarded_ref_spins, vip_until FROM users WHERE user_id = $1', referrer_id)
            
            try:
                await call.bot.send_message(referrer_id, f"🎉 Davet ettiğin bir kullanıcı ({call.from_user.first_name}) kanallara katıldı! Toplam <b>4 Jeton</b> (2 Fotoğraf, 2 Video) kazandın.", parse_mode="HTML")
            except:
                pass
                
            if ref_user:
                curr_refs = ref_user['referral_count'] or 0
                prev_rewarded = ref_user['rewarded_ref_spins'] or 0
                eligible_spins = curr_refs // 3
                new_spins = eligible_spins - prev_rewarded
                if new_spins > 0:
                    await conn.execute('''
                        UPDATE users 
                        SET extra_wheel_spins = COALESCE(extra_wheel_spins, 0) + $1,
                            rewarded_ref_spins = $2
                        WHERE user_id = $3
                    ''', new_spins, eligible_spins, referrer_id)
                    try:
                        await call.bot.send_message(referrer_id, f"🎰 <b>Tebrikler!</b> Toplam {curr_refs} davete ulaştığın için <b>+{new_spins} Adet Şans Çarkı (Jackpot) Çevirme Hakkı</b> kazandın!", parse_mode="HTML")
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
        "<i>Bu linkle bota katılan her kişi için <b>4 Jeton (2 Foto, 2 Video)</b> kazanırsın!</i>\n"
        "<i>Ayrıca her 3 davette <b>1 Şans Çarkı (Jackpot) Çevirme Hakkı</b> kazanırsın!</i>"
    )
    
    from keyboards.inline import get_ref_menu
    await message.answer(text, reply_markup=get_ref_menu(user_id, bot_info.username), parse_mode="HTML")

