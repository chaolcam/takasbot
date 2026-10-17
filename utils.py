import config
from asyncpg import Pool
from aiogram import Bot

async def get_profile_text(user_id: int, db: Pool, bot: Bot) -> str:
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT nsfw_photo_tokens, nsfw_video_tokens, warnings, trust_score, vip_until, vip_pulls_today, last_vip_pull_date, referral_count, uploads_today, last_upload_date, free_pulls_today, last_free_pull_date, vip_started_at, last_vip_pull_day, last_free_pull_day, daily_streak, extra_wheel_spins FROM users WHERE user_id = $1', user_id)
        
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

        # VIP Kategori bazlı kalan hakları hesapla (Her kategori günde 3 foto, 3 video)
        from keyboards.inline import get_vip_categories
        vip_cats = get_vip_categories()
        total_p_max = len(vip_cats) * 3 if vip_cats else 3
        total_v_max = len(vip_cats) * 3 if vip_cats else 3
        
        async with db.acquire() as conn:
            cat_pulls = await conn.fetch('''
                SELECT category, photo_pulls_today, video_pulls_today, last_pull_vip_day, last_pull_date 
                FROM user_vip_category_pulls 
                WHERE user_id = $1
            ''', user_id)
            
        pulls_map = {}
        for r in cat_pulls:
            p_date = r['last_pull_date']
            is_pull_today = (r['last_pull_vip_day'] == current_vip_day) and (p_date is not None and vip_started and p_date >= vip_started.date())
            pulls_map[r['category']] = {
                "photo": r['photo_pulls_today'] if is_pull_today else 0,
                "video": r['video_pulls_today'] if is_pull_today else 0
            }
        total_p_rem = sum(max(0, 3 - pulls_map.get(c, {}).get("photo", 0)) for c in vip_cats) if vip_cats else 0
        total_v_rem = sum(max(0, 3 - pulls_map.get(c, {}).get("video", 0)) for c in vip_cats) if vip_cats else 0
        
        vip_text = (
            f"✅ <b>Aktif</b> (Kalan: {time_left_str})\n"
            f"👑 Kalan VIP Hak: <b>{total_p_rem}/{total_p_max} Foto | {total_v_rem}/{total_v_max} Video</b>\n"
            f"🎁 Kalan Bedava Takas: <b>{rem_free}/10</b>"
        )
        
    current_date = now.date()
    up_today = uploads_today if last_upload_date == current_date else 0
    limit = 100 if (vip_until and vip_until > now) else 50
    
    streak_text = ""
    if streak > 0:
        days_to_spin = 3 - (streak % 3)
        if days_to_spin == 0:
            days_to_spin = 3
        streak_text = f"🔥 Giriş Serisi: <b>{streak} Gün</b> <i>(Çark hakkına {days_to_spin} gün kaldı)</i>\n"
    
    info_text = (
        "👤 <b>Profil ve Ana Menü</b>\n\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"👑 VIP Üyelik: {vip_text}\n\n"
        f"🔞 <b>Jetonların:</b>\n"
        f"🖼️ Fotoğraf: <b>{nsfw_p_tokens}</b> | 🎥 Video: <b>{nsfw_v_tokens}</b>\n"
        f"🎰 Şans Çarkı Hakkı: <b>{extra_spins} Adet</b>\n\n"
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

