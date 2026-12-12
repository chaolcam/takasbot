"""Price and limit defaults; persisted settings override these values."""

DEFAULT_SETTINGS = {
    'force_sub_enabled': 1,
    'upload_limit_normal': 100,
    'vip_daily_limit': 30,
    'stars_photo_10': 30, 'stars_photo_20': 50, 'stars_photo_30': 70,
    'stars_photo_40': 90, 'stars_photo_50': 100,
    'stars_video_10': 60, 'stars_video_20': 100, 'stars_video_30': 140,
    'stars_video_40': 180, 'stars_video_50': 200,
    'stars_vip_3': 250, 'stars_vip_7': 500, 'stars_vip_30': 1000,
    'stars_spin_1': 20, 'stars_spin_5': 90, 'stars_spin_10': 180, 'stars_spin_20': 340,
    'points_photo_20': 50, 'points_video_10': 50,
    'points_vip_3': 300, 'points_vip_7': 500, 'points_vip_30': 1500,
}

POINT_PRODUCTS = {
    'photo20': ('points_photo_20', '20 Fotoğraf Jetonu', 'photo', 20),
    'video10': ('points_video_10', '10 Video Jetonu', 'video', 10),
    'vip3': ('points_vip_3', '3 Gün VIP', 'vip', 3),
    'vip7': ('points_vip_7', '7 Gün VIP', 'vip', 7),
    'vip30': ('points_vip_30', '30 Gün VIP', 'vip', 30),
}


async def get_setting(conn, key):
    value = await conn.fetchval('SELECT value FROM app_settings WHERE key=$1', key)
    return int(value) if value is not None else DEFAULT_SETTINGS[key]


async def credit_spend_points(conn, user_id):
    return await conn.fetchrow('''
        UPDATE users SET points_balance = points_balance +
            ((GREATEST(COALESCE(total_stars_spent, 0), 0)::bigint / 100) - points_credited_steps) * 50,
            points_credited_steps = GREATEST(COALESCE(total_stars_spent, 0), 0)::bigint / 100
        WHERE user_id = $1 AND (GREATEST(COALESCE(total_stars_spent, 0), 0)::bigint / 100) > points_credited_steps
        RETURNING points_balance, points_credited_steps
    ''', user_id)


async def get_prices(conn, prefix):
    keys = [key for key in DEFAULT_SETTINGS if key.startswith(prefix)]
    rows = await conn.fetch('SELECT key, value FROM app_settings WHERE key = ANY($1::text[])', keys)
    found = {row['key']: int(row['value']) for row in rows}
    return {int(key.rsplit('_', 1)[1]): found.get(key, DEFAULT_SETTINGS[key]) for key in keys}
