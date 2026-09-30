from aiogram import Router, F
from aiogram.types import Message
from asyncpg import Pool
from PIL import Image
import imagehash
import config

import asyncio

router = Router()
topic_ingestion_lock = asyncio.Lock()

@router.message(F.chat.id == int(config.CONTENT_GROUP_ID), F.photo | F.video | F.document)
async def handle_topic_upload(message: Message, db: Pool):
    async with topic_ingestion_lock:
        await _process_topic_upload(message, db)

async def _process_topic_upload(message: Message, db: Pool):
    # Get thread_id
    thread_id = message.message_thread_id
    if not thread_id: return
    
    # Check if thread is a registered category topic
    async with db.acquire() as conn:
        row = await conn.fetchrow('SELECT category, main_category FROM category_topics WHERE thread_id = $1', thread_id)
        if not row: return
        category = row['category']
        main_cat = row['main_category']
        
    media_type = "document" if message.document else ("photo" if message.photo else "video")
    if media_type == "document":
        if not message.document.mime_type or not message.document.mime_type.startswith("image/"):
            return
        file_id = message.document.file_id
        file_unique_id = message.document.file_unique_id
        media_type = "photo" # Convert to photo logic
    else:
        file_id = message.photo[-1].file_id if media_type == "photo" else message.video.file_id
        file_unique_id = message.photo[-1].file_unique_id if media_type == "photo" else message.video.file_unique_id
        
    file_hash = file_unique_id
    phash_str = None
    
    # 1. Exact Duplicate Check
    async with db.acquire() as conn:
        exists = await conn.fetchval('SELECT id FROM media_hashes WHERE file_hash = $1', file_hash)
        if exists:
            await message.delete()
            return
            
    # 2. pHash Duplicate Check
    if media_type == "photo":
        try:
            file = await message.bot.get_file(file_id)
            downloaded = await message.bot.download_file(file.file_path)
            img = Image.open(downloaded)
            phash = imagehash.phash(img)
            phash_str = str(phash)
            
            async with db.acquire() as conn:
                records = await conn.fetch('SELECT phash FROM media_hashes WHERE phash IS NOT NULL')
                for record in records:
                    existing_hash = imagehash.hex_to_hash(record['phash'])
                    if phash - existing_hash < 5:
                        await message.delete()
                        return
        except Exception as e:
            print(f"Topic Hash Hatasi: {e}")
            
    # 3. Add to pool automatically
    async with db.acquire() as conn:
        await conn.execute('''
            INSERT INTO media_hashes (file_hash, uploader_id, message_id, category, main_category, phash, media_type)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
        ''', file_hash, message.from_user.id, message.message_id, category, main_cat, phash_str, media_type)
        
    # Successfully added to DB! No user token rewards or limits needed for admin bulk ingestion.
