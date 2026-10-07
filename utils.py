import config
from asyncpg import Pool
from aiogram import Bot

async def get_profile_text(user_id: int, db: Pool, bot: Bot) -> str:
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT nsfw_photo_tokens, nsfw_video_tokens, warnings, trust_score, vip_until, vip_pulls_today, last_vip_pull_date, referral_count, uploads_today, last_upload_date, free_pulls_today, last_free_pull_date, vip_started_at, last_vip_pull_day, last_free_pull_day, daily_streak FROM users WHERE user_id = $1', user_id)
        
    if not user:
        return "Lütfen önce /start komutunu kullanarak kayıt olun."
        
    nsfw_p_tokens = user['nsfw_photo_tokens']
    nsfw_v_tokens = user['nsfw_video_tokens']
    warnings = user['warnings']
    vip_until = user['vip_until']
    vip_pulls = user['vip_pulls_today']
    last_vip_date = user['last_vip_pull_date']
    ref_count = user['referral_count']
    uploads_today = user['uploads_today']
    last_upload_date = user['last_upload_date']
    free_pulls_today = user['free_pulls_today']
    last_free_pull_date = user['last_free_pull_date']
    streak = user['daily_streak'] or 0
    
    bot_info = await bot.get_me()
    
    from datetime import datetime
    now = datetime.now()
    
    vip_text = "❌ <i>Yok</i>"
    if vip_until and vip_until > now:
        days_left = (vip_until - now).days
        current_vip_day = -1
        vip_started = user['vip_started_at']
        if vip_started:
            current_vip_day = int((now - vip_started).total_seconds() / 86400)
            
        last_vip_pull_day = user['last_vip_pull_day']
        last_free_pull_day = user['last_free_pull_day']
        
        used_today = vip_pulls if last_vip_pull_day == current_vip_day else 0
        used_free = free_pulls_today if last_free_pull_day == current_vip_day else 0
        vip_text = f"✅ <b>Aktif</b> (Kalan: {days_left} Gün)\n👑 Kalan VIP Hak: {5 - used_today}/5\n🎁 Kalan Bedava İçerik Alma: {10 - used_free}/10"
        
    current_date = now.date()
    up_today = uploads_today if last_upload_date == current_date else 0
    limit = 100 if (vip_until and vip_until > now) else 50
    streak_text = f"🔥 Giriş Serisi: <b>{streak} Gün</b>\n" if streak > 0 else ""
    
    info_text = (
        "👤 <b>Profil ve Ana Menü</b>\n\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"👑 VIP Üyelik: {vip_text}\n\n"
        f"🔞 <b>Jetonların:</b>\n"
        f"🖼️ Fotoğraf: <b>{nsfw_p_tokens}</b> | 🎥 Video: <b>{nsfw_v_tokens}</b>\n\n"
        f"{streak_text}"
        f"⬆️ Bugün Yüklenen İçerik: <b>{up_today}/{limit}</b>\n"
        f"⚠️ Uyarı Sayısı: <b>{warnings} / 3</b>\n\n"
        "👇 Ne yapmak istersin?"
    )
    return info_text

def make_progress_bar(current: int, total: int, length: int = 8) -> str:
    if total <= 0:
        return "□" * length
    fraction = min(1.0, max(0.0, current / total))
    filled = int(fraction * length)
    return "■" * filled + "□" * (length - filled)

