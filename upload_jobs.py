import json
from datetime import datetime

from aiogram.types import BufferedInputFile

import config
from keyboards.inline import get_admin_delete_menu
from handlers.upload import award_media_tokens
from economy import get_setting


async def process_upload(bot, pool, job_key, payload):
    """Process a persisted upload; committed receipts make retries idempotent."""
    async with pool.acquire() as conn:
        receipt = await conn.fetchval('SELECT result FROM upload_receipts WHERE job_key = $1', job_key)
    if receipt:
        return json.loads(receipt) if isinstance(receipt, str) else dict(receipt)

    file_id, file_hash = payload['file_id'], payload['file_hash']
    media_type = payload['media_type']
    if payload.get('is_document'):
        file = await bot.get_file(file_id)
        downloaded = await bot.download_file(file.file_path)
        downloaded.seek(0)
        photo = BufferedInputFile(downloaded.read(), filename='image.jpg')
        temp = await bot.send_photo(chat_id=config.LOG_CHANNEL_ID, photo=photo)
        file_id, file_hash = temp.photo[-1].file_id, temp.photo[-1].file_unique_id
        try:
            await temp.delete()
        except Exception:
            pass

    uid = int(payload['user_id'])
    category, main_cat = payload['category'], payload['main_category']
    if main_cat != 'nsfw' or media_type not in ('photo', 'video'):
        raise ValueError('Invalid upload type or category')
    now = datetime.now()
    async with pool.acquire() as conn:
        async with conn.transaction():
            # Prevent the same media being accepted concurrently by different users.
            await conn.execute('SELECT pg_advisory_xact_lock(hashtextextended($1, 0))', file_hash)
            receipt = await conn.fetchval('SELECT result FROM upload_receipts WHERE job_key = $1', job_key)
            if receipt:
                return json.loads(receipt) if isinstance(receipt, str) else dict(receipt)
            user = await conn.fetchrow('''SELECT is_banned, warnings, is_mod, vip_until,
                uploads_today, last_upload_date, upload_limit_override FROM users WHERE user_id = $1 FOR UPDATE''', uid)
            normal_limit = await get_setting(conn, 'upload_limit_normal')
            if not user or (uid != config.ADMIN_ID and (user['is_banned'] or (user['warnings'] or 0) >= 3)):
                result = {'status': 'banned'}
            elif await conn.fetchval('SELECT 1 FROM blocked_media_hashes WHERE file_hash = $1', file_hash):
                result = {'status': 'duplicate'}
            elif await conn.fetchval('SELECT 1 FROM media_hashes WHERE file_hash = $1', file_hash):
                result = {'status': 'duplicate'}
            elif await conn.fetchval('SELECT 1 FROM pending_media WHERE file_hash = $1', file_hash):
                result = {'status': 'duplicate'}
            elif (uid != config.ADMIN_ID and not user['is_mod'] and
                  (user['upload_limit_override'] is not None or not (user['vip_until'] and user['vip_until'] > now)) and
                  ((user['uploads_today'] or 0) if user['last_upload_date'] == now.date() else 0) >=
                  (user['upload_limit_override'] if user['upload_limit_override'] is not None else normal_limit)):
                result = {'status': 'limit'}
            else:
                thread = await conn.fetchval('SELECT thread_id FROM category_topics WHERE category = $1 AND main_category = $2', category, main_cat)
                caption = f"Kategori: {category}\nGönderen ID: <code>{uid}</code>"
                kwargs = dict(chat_id=config.CONTENT_GROUP_ID, message_thread_id=thread,
                              caption=caption, parse_mode='HTML', reply_markup=get_admin_delete_menu(),
                              protect_content=False)
                if media_type == 'photo':
                    sent = await bot.send_photo(photo=file_id, **kwargs)
                else:
                    sent = await bot.send_video(video=file_id, **kwargs)
                await conn.execute('''INSERT INTO media_hashes
                    (file_hash, uploader_id, message_id, category, main_category, media_type)
                    VALUES ($1, $2, $3, $4, $5, $6)''', file_hash, uid, sent.message_id, category, main_cat, media_type)
                photo, video = await award_media_tokens(conn, uid, main_cat, category,
                                                       int(media_type == 'photo'), int(media_type == 'video'))
                await conn.execute('''UPDATE users SET uploads_today = CASE WHEN last_upload_date = $2
                    THEN COALESCE(uploads_today, 0) + 1 ELSE 1 END, last_upload_date = $2 WHERE user_id = $1''', uid, now.date())
                result = {'status': 'uploaded', 'photo': photo, 'video': video}
            await conn.execute('INSERT INTO upload_receipts (job_key, result) VALUES ($1, $2::jsonb)', job_key, json.dumps(result))
    return result
