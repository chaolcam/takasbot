import asyncio
import logging
import time
from typing import Dict, Optional

from aiogram import Router, F
from aiogram.types import Message
from aiogram.exceptions import TelegramRetryAfter, TelegramBadRequest
from asyncpg import Pool
import config

logger = logging.getLogger(__name__)

router = Router()

class TopicBatchSession:
    def __init__(self, thread_id: int, category: str, main_category: str):
        self.thread_id = thread_id
        self.category = category
        self.main_category = main_category
        self.added_photos = 0
        self.added_videos = 0
        self.duplicates = 0
        self.total = 0
        self.status_msg_id: Optional[int] = None
        self.last_ui_edit: float = 0.0
        self.finish_timer: Optional[asyncio.Task] = None
        self.lock = asyncio.Lock()

active_sessions: Dict[int, TopicBatchSession] = {}
sessions_lock = asyncio.Lock()

async def get_or_create_session(bot, thread_id: int, category: str, main_cat: str) -> TopicBatchSession:
    async with sessions_lock:
        session = active_sessions.get(thread_id)
        if not session:
            session = TopicBatchSession(thread_id, category, main_cat)
            active_sessions[thread_id] = session
            # Admin özel chatine başlangıç bildirim mesajı gönder
            try:
                is_vip_badge = "👑 VIP" if main_cat == "vip" else "📁 Normal"
                msg = await bot.send_message(
                    chat_id=config.ADMIN_ID,
                    text=(
                        f"📥 <b>Doğrudan Konu Yüklemesi Başladı</b>\n\n"
                        f"📂 <b>Konu:</b> {category} ({is_vip_badge})\n"
                        f"⏳ <i>Medyalar inceleniyor ve veritabanına ekleniyor...</i>\n\n"
                        f"📊 <b>İlerleme:</b> İşlem başladı..."
                    )
                )
                session.status_msg_id = msg.message_id
                session.last_ui_edit = time.time()
            except Exception as e:
                logger.warning(f"Admin private bildirim başlatılamadı: {e}")
        return session

async def trigger_ui_update(bot, session: TopicBatchSession, force: bool = False):
    now = time.time()
    if not session.status_msg_id:
        return
    # Telegram mesaj düzenleme hız limitine takılmamak için en fazla 2 saniyede bir güncelle
    if not force and (now - session.last_ui_edit < 2.0):
        return
    session.last_ui_edit = now
    
    added_total = session.added_photos + session.added_videos
    is_vip_badge = "👑 VIP" if session.main_category == "vip" else "📁 Normal"
    text = (
        f"⏳ <b>Doğrudan Konu Yüklemesi Sürüyor...</b>\n\n"
        f"📂 <b>Konu:</b> {session.category} ({is_vip_badge})\n\n"
        f"✅ <b>Eklenen Yeni:</b> {added_total} (🖼️ {session.added_photos} Foto | 🎥 {session.added_videos} Video)\n"
        f"⚠️ <b>Mükerrer (Silinen):</b> {session.duplicates}\n"
        f"📈 <b>Toplam İşlenen:</b> {session.total}\n\n"
        f"🔄 <i>Yükleme devam ediyor, lütfen bekleyin...</i>"
    )
    try:
        await bot.edit_message_text(
            chat_id=config.ADMIN_ID,
            message_id=session.status_msg_id,
            text=text
        )
    except Exception:
        pass

async def reset_finish_timer(bot, session: TopicBatchSession):
    if session.finish_timer and not session.finish_timer.done():
        session.finish_timer.cancel()
        
    async def _finish():
        try:
            # 6 saniye boyunca yeni medya gelmezse yükleme akışı tamamlandı kabul edilir
            await asyncio.sleep(6.0)
            async with sessions_lock:
                if active_sessions.get(session.thread_id) is session:
                    active_sessions.pop(session.thread_id, None)
                    
            added_total = session.added_photos + session.added_videos
            is_vip_badge = "👑 VIP" if session.main_category == "vip" else "📁 Normal"
            finish_text = (
                f"🎉 <b>Doğrudan Konu Yüklemesi Tamamlandı!</b>\n\n"
                f"📂 <b>Konu / Kategori:</b> {session.category} ({is_vip_badge})\n\n"
                f"✅ <b>Başarıyla Eklenen:</b> {added_total} adet\n"
                f"   • 🖼️ <b>Fotoğraf:</b> {session.added_photos}\n"
                f"   • 🎥 <b>Video:</b> {session.added_videos}\n"
                f"⚠️ <b>Mükerrer (Silinen):</b> {session.duplicates} adet\n"
                f"📊 <b>Toplam Gönderilen:</b> {session.total} adet\n\n"
                f"💾 <i>Tüm yeni içerikler başarıyla veritabanına işlendi!</i>"
            )
            if session.status_msg_id:
                try:
                    await bot.edit_message_text(
                        chat_id=config.ADMIN_ID,
                        message_id=session.status_msg_id,
                        text=finish_text
                    )
                    return
                except Exception:
                    pass
            await bot.send_message(chat_id=config.ADMIN_ID, text=finish_text)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Finish session task hatası: {e}")

    session.finish_timer = asyncio.create_task(_finish())

@router.message(F.chat.id == int(config.CONTENT_GROUP_ID), F.photo | F.video | F.document)
async def handle_topic_upload(message: Message, db: Pool):
    # Botun kendi kopyaladığı / attığı mesajları kesinlikle atla
    if message.from_user and message.from_user.is_bot:
        return

    thread_id = message.message_thread_id
    if not thread_id:
        return
        
    # Konunun kayıtlı bir kategori olup olmadığını kontrol et
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            'SELECT category, main_category FROM category_topics WHERE thread_id = $1',
            thread_id
        )
        if not row:
            return
        category = row['category']
        main_cat = row['main_category']

    # Medya tipini ve Telegram benzersiz ID'sini belirle
    media_type = None
    file_unique_id = None

    if message.document:
        mime = message.document.mime_type or ""
        if mime.startswith("image/"):
            media_type = "photo"
        elif mime.startswith("video/"):
            media_type = "video"
        else:
            return
        file_unique_id = message.document.file_unique_id
    elif message.photo:
        media_type = "photo"
        file_unique_id = message.photo[-1].file_unique_id
    elif message.video:
        media_type = "video"
        file_unique_id = message.video.file_unique_id
    else:
        return

    file_hash = file_unique_id
    async with db.acquire() as conn:
        blocked = await conn.fetchval('SELECT 1 FROM blocked_media_hashes WHERE file_hash = $1', file_hash)
    if blocked:
        try:
            await message.delete()
        except Exception:
            logger.exception("Engellenen içerik Telegram arşivinden silinemedi")
        return

    # Oturumu al veya başlat
    session = await get_or_create_session(message.bot, thread_id, category, main_cat)

    # Sıralı ve güvenli işleme
    async with session.lock:
        session.total += 1

        async with db.acquire() as conn:
            if main_cat == 'vip':
                # VIP Havuz Kontrolü
                exists = await conn.fetchval('SELECT id FROM vip_media_hashes WHERE file_hash = $1', file_hash)
                if exists:
                    session.duplicates += 1
                    try:
                        await message.delete()
                    except TelegramRetryAfter as e:
                        await asyncio.sleep(e.retry_after + 0.5)
                        try:
                            await message.delete()
                        except Exception:
                            pass
                    except Exception:
                        pass
                else:
                    await conn.execute('''
                        INSERT INTO vip_media_hashes (file_hash, message_id, media_type, category)
                        VALUES ($1, $2, $3, $4)
                        ON CONFLICT (file_hash) DO NOTHING
                    ''', file_hash, message.message_id, media_type, category)
                    if media_type == "photo":
                        session.added_photos += 1
                    else:
                        session.added_videos += 1
            else:
                # Normal Takas Havuz Kontrolü
                exists = await conn.fetchval('SELECT id FROM media_hashes WHERE file_hash = $1', file_hash)
                if exists:
                    session.duplicates += 1
                    try:
                        await message.delete()
                    except TelegramRetryAfter as e:
                        await asyncio.sleep(e.retry_after + 0.5)
                        try:
                            await message.delete()
                        except Exception:
                            pass
                    except Exception:
                        pass
                else:
                    uploader_id = message.from_user.id if message.from_user else config.ADMIN_ID
                    await conn.execute('''
                        INSERT INTO media_hashes (file_hash, uploader_id, message_id, category, main_category, phash, media_type)
                        VALUES ($1, $2, $3, $4, $5, $6, $7)
                        ON CONFLICT (file_hash) DO NOTHING
                    ''', file_hash, uploader_id, message.message_id, category, main_cat, None, media_type)
                    if media_type == "photo":
                        session.added_photos += 1
                    else:
                        session.added_videos += 1

        # Canlı sayaç güncellemesi ve zamanlayıcı sıfırlama
        await trigger_ui_update(message.bot, session)
        await reset_finish_timer(message.bot, session)
