import config
from asyncpg import Pool
from aiogram import Bot

async def get_home_text(user_id: int, db: Pool) -> str:
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT nsfw_photo_tokens,nsfw_video_tokens,points_balance,vip_until FROM users WHERE user_id=$1', user_id)
    if not user:
        return 'Lütfen önce /start komutunu kullanarak kayıt olun.'
    from datetime import datetime
    vip = 'Aktif' if user['vip_until'] and user['vip_until'] > datetime.now() else 'Yok'
    return (f"👋 <b>Hoş geldin!</b>\n\n🖼 Fotoğraf: <b>{user['nsfw_photo_tokens'] or 0}</b> · "
            f"🎬 Video: <b>{user['nsfw_video_tokens'] or 0}</b>\n"
            f"👑 VIP: <b>{vip}</b> · 💎 Puan: <b>{user['points_balance'] or 0}</b>\n\n👇 Ne yapmak istersin?")

async def get_vip_text(user_id: int, db: Pool) -> str:
    from datetime import datetime, timedelta
    from handlers.vip import vip_remaining
    from economy import get_setting
    now=datetime.now()
    async with db.acquire() as conn:
        user=await conn.fetchrow('SELECT vip_until,vip_started_at,last_free_pull_day,last_free_pull_date,free_pulls_today,vip_daily_bonus FROM users WHERE user_id=$1',user_id)
        if not user:return 'Lütfen önce /start komutunu kullanarak kayıt olun.'
        if not user['vip_until'] or user['vip_until']<=now:return '👑 <b>VIP Durumun</b>\n\nÜyeliğin aktif değil.'
        started=user['vip_started_at'] or now
        remaining,_=await vip_remaining(conn,user_id,started,now)
        limit=max(0,await get_setting(conn,'vip_daily_limit')+(user['vip_daily_bonus'] or 0))
    day=max(0,int((now-started).total_seconds()//86400))
    used=(user['free_pulls_today'] or 0) if user['last_free_pull_day']==day and user['last_free_pull_date'] and user['last_free_pull_date']>=started.date() else 0
    reset=started+timedelta(days=day+1)
    return (f"👑 <b>VIP Durumun</b>\n\n✅ Aktif · Bitiş: <b>{user['vip_until']:%d.%m.%Y %H:%M}</b>\n"
            f"👑 VIP arşivi: <b>{remaining}/{limit}</b>\n📥 Normal arşiv ücretsiz: <b>{max(0,10-used)}/10</b>\n"
            f"🔄 Sonraki hak yenileme: <b>{reset:%d.%m.%Y %H:%M}</b> (TSİ)")

async def get_profile_text(user_id: int, db: Pool, bot: Bot) -> str:
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT nsfw_photo_tokens, nsfw_video_tokens, warnings, trust_score, vip_until, vip_pulls_today, last_vip_pull_date, referral_count, uploads_today, last_upload_date, free_pulls_today, last_free_pull_date, vip_started_at, last_vip_pull_day, last_free_pull_day, daily_streak, extra_wheel_spins, points_balance, upload_limit_override, vip_daily_bonus FROM users WHERE user_id = $1', user_id)
        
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
    extra_spins = user['extra_wheel_spins'] or 0
    
    bot_info = await bot.get_me()
    
    from datetime import datetime
    now = datetime.now()
    
    vip_text = "❌ <i>Yok</i>"
    if vip_until and vip_until > now:
        diff = vip_until - now
        total_hours = int(diff.total_seconds() // 3600)
        days_left = diff.days
        hours_left = total_hours % 24
        
        if days_left > 0:
            time_left_str = f"{days_left} Gün {hours_left} Saat" if hours_left > 0 else f"{days_left} Gün"
        else:
            time_left_str = f"{total_hours} Saat" if total_hours > 0 else "1 Saatten Az"

        current_vip_day = -1
        vip_started = user['vip_started_at']
        if vip_started:
            current_vip_day = int((now - vip_started).total_seconds() / 86400)
            
        last_free_pull_day = user['last_free_pull_day']
        last_free_date = user['last_free_pull_date']
        is_free_today = (last_free_pull_day == current_vip_day) and (last_free_date is not None and vip_started and last_free_date >= vip_started.date())
        used_free = free_pulls_today if is_free_today else 0
        rem_free = max(0, 10 - used_free)

        from handlers.vip import vip_remaining
        from economy import get_setting
        async with db.acquire() as conn:
            remaining, _ = await vip_remaining(conn, user_id, vip_started or now, now)
            vip_limit = max(0, await get_setting(conn, 'vip_daily_limit') + (user['vip_daily_bonus'] or 0))
        vip_text = (
            f"✅ <b>Aktif</b> (Kalan: {time_left_str})\n"
            f"👑 Kalan VIP Hak: <b>{remaining}/{vip_limit}</b>\n"
            f"🎁 Kalan Bedava Takas: <b>{rem_free}/10</b>"
        )

    current_date = now.date()
    up_today = uploads_today if last_upload_date == current_date else 0
    override = user['upload_limit_override']
    if override is not None:
        limit = str(override)
    elif vip_until and vip_until > now:
        limit = 'Sınırsız'
    else:
        from economy import get_setting
        async with db.acquire() as conn:
            limit = str(await get_setting(conn, 'upload_limit_normal'))

    streak_text = ""
    if streak > 0:
        days_to_spin = 3 - (streak % 3)
        if days_to_spin == 0:
            days_to_spin = 3
        streak_text = f"🔥 Giriş Serisi: <b>{streak} Gün</b> <i>(Çark hakkına {days_to_spin} gün kaldı)</i>\n"
    
    info_text = (
        "👤 <b>Profilim</b>\n\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"👑 VIP Üyelik: {vip_text}\n\n"
        f"🔞 <b>Jetonların:</b>\n"
        f"🖼️ Fotoğraf: <b>{nsfw_p_tokens}</b> | 🎥 Video: <b>{nsfw_v_tokens}</b>\n"
        f"🎰 Şans Çarkı Hakkı: <b>{extra_spins} Adet</b>\n"
        f"🎁 Puan: <b>{user['points_balance'] or 0}</b>\n\n"
        f"{streak_text}"
        f"⬆️ Bugün Yüklenen İçerik: <b>{up_today}/{limit}</b>\n"
        f"⚠️ Uyarı Sayısı: <b>{warnings} / 5</b>\n\n"
        "👇 Ne yapmak istersin?"
    )
    return info_text

def make_progress_bar(current: int, total: int, length: int = 8) -> str:
    if total <= 0:
        return "□" * length
    fraction = min(1.0, max(0.0, current / total))
    filled = int(fraction * length)
    return "■" * filled + "□" * (length - filled)

