import time
import asyncio
import logging
from datetime import datetime, date

from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, BufferedInputFile, InlineKeyboardButton
from aiogram.exceptions import TelegramRetryAfter
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from asyncpg import Pool
import config
from delivery_limits import delivery_slot
from economy import get_setting, get_prices
from keyboards.inline import (
    get_vip_categories, 
    get_vip_categories_download_menu, 
    get_vip_categories_upload_menu, 
    get_vip_media_admin_menu,
    get_store_vip_menu,
    get_main_menu
)

logger = logging.getLogger(__name__)

router = Router()

class VIPUploadState(StatesGroup):
    waiting_for_category = State()
    waiting_for_media = State()

admin_vip_upload_stats = {}
admin_vip_upload_locks = {}

def make_vip_progress_bar(processed: int, total: int, length: int = 8) -> str:
    if total <= 0:
        return "░" * length
    filled = int(length * processed / total)
    return "█" * filled + "░" * (length - filled)

async def refresh_vip_upload_ui(bot, user_id: int, state: FSMContext, force: bool = False):
    stats = admin_vip_upload_stats.get(user_id)
    if not stats: return
    
    now = time.time()
    processed = stats.get("processed", 0)
    queued = stats.get("queued", 0)
    is_finished = (processed >= queued and queued > 0)
    
    if not force and not is_finished:
        if now - stats.get("last_edit", 0.0) < 1.2:
            if not stats.get("pending_ui_task"):
                async def _delayed():
                    await asyncio.sleep(1.3)
                    if user_id in admin_vip_upload_stats:
                        admin_vip_upload_stats[user_id]["pending_ui_task"] = None
                        await refresh_vip_upload_ui(bot, user_id, state, force=False)
                stats["pending_ui_task"] = asyncio.create_task(_delayed())
            return

    if stats.get("pending_ui_task"):
        try:
            stats["pending_ui_task"].cancel()
        except Exception:
            pass
        stats["pending_ui_task"] = None

    stats["last_edit"] = now
    data = await state.get_data()
    prompt_msg_id = data.get("prompt_msg_id")
    if not prompt_msg_id: return
    
    category = data.get("vip_category", "")
    photos = data.get("uploaded_photos", 0)
    videos = data.get("uploaded_videos", 0)
    dups = data.get("duplicate_count", 0)
    
    bar = make_vip_progress_bar(processed, queued, length=8)
    dup_info = f"\n⚠️ <i>{dups} mükerrer içerik atlandı.</i>" if dups > 0 else ""
    
    builder = InlineKeyboardBuilder()
    if is_finished:
        text = (
            f"👑 <b>VIP Arşive İçerik Yükle</b>\n"
            f"📂 Kategori: <b>{category}</b>\n\n"
            f"✅ <b>Tüm İçerikler İşlendi!</b>\n"
            f"📊 <b>Durum:</b> [{bar}] <b>({processed}/{queued}) Tamamlandı</b>\n\n"
            f"🖼️ {photos} Fotoğraf | 🎥 {videos} Video başarıyla VIP arşive eklendi."
            f"{dup_info}\n\n"
            f"👇 <b>İşlemi tamamlamak için aşağıdaki butona basın:</b>"
        )
        builder.add(InlineKeyboardButton(text="✅ Yüklemeyi Tamamla", callback_data="vip_upload_done"))
        builder.add(InlineKeyboardButton(text="🔙 İptal / Ana Menü", callback_data="menu_main"))
    else:
        text = (
            f"👑 <b>VIP Arşive İçerik Yükle</b>\n"
            f"📂 Kategori: <b>{category}</b>\n\n"
            f"⏳ <b>İçerikler Kaydediliyor...</b>\n"
            f"📊 <b>İlerleme:</b> [{bar}] <b>({processed}/{queued})</b>\n\n"
            f"🖼️ {photos} Fotoğraf | 🎥 {videos} Video işlendi."
            f"{dup_info}"
        )
        builder.add(InlineKeyboardButton(text="⏳ İşleniyor...", callback_data="none"))
        
    builder.adjust(1)
    try:
        await bot.edit_message_text(
            chat_id=user_id,
            message_id=prompt_msg_id,
            text=text,
            reply_markup=builder.as_markup(),
            parse_mode="HTML"
        )
    except Exception:
        pass


# --- 1. ADMIN VIP YÜKLEME AKIŞI ---

@router.callback_query(F.data == "admin_vip_upload")
async def admin_vip_upload_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != config.ADMIN_ID:
        await call.answer("Bu menü sadece admin içindir.", show_alert=True)
        return
        
    await state.set_state(VIPUploadState.waiting_for_category)
    await call.message.edit_text(
        "👑 <b>VIP Arşive İçerik Yükle</b>\n\n"
        "Lütfen içerik yüklemek istediğiniz VIP kategorisini seçin:\n"
        "<i>(Kategoriler categories.json dosyasından otomatik yüklenir)</i>",
        reply_markup=get_vip_categories_upload_menu(),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("vip_upcat_"))
async def admin_vip_category_selected(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != config.ADMIN_ID: return
    
    category = call.data.replace("vip_upcat_", "", 1)
    await state.update_data(
        vip_category=category, 
        uploaded_photos=0, 
        uploaded_videos=0, 
        duplicate_count=0
    )
    await state.set_state(VIPUploadState.waiting_for_media)
    
    try:
        await call.message.delete()
    except Exception:
        pass
        
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="✅ Yüklemeyi Tamamla", callback_data="vip_upload_done"))
    builder.add(InlineKeyboardButton(text="🔙 İptal / Ana Menü", callback_data="menu_main"))
    builder.adjust(1)
    
    prompt_msg = await call.message.answer(
        f"👑 <b>VIP Arşive İçerik Yükle</b>\n"
        f"📂 Seçilen Kategori: <b>{category}</b>\n\n"
        "Fotoğraf, video veya albümleri şimdi gönderebilirsiniz.\n"
        "Mükerrer içerikler otomatik kontrol edilir ve elenir.\n\n"
        "<b>Tüm yüklemeler bittikten sonra aşağıdaki butona basmayı unutmayın!</b>",
        reply_markup=builder.as_markup(),
        parse_mode="HTML"
    )
    await state.update_data(prompt_msg_id=prompt_msg.message_id)
    await call.answer()

@router.callback_query(F.data == "vip_upload_done")
async def admin_vip_upload_done(call: CallbackQuery, state: FSMContext, db: Pool):
    data = await state.get_data()
    category = data.get("vip_category", "")
    photos = data.get("uploaded_photos", 0)
    videos = data.get("uploaded_videos", 0)
    dups = data.get("duplicate_count", 0)
    
    admin_vip_upload_stats.pop(call.from_user.id, None)
    admin_vip_upload_locks.pop(call.from_user.id, None)
    await state.clear()
    
    dup_text = f"\n⚠️ <i>{dups} mükerrer dosya atlandı.</i>" if dups > 0 else ""
    summary = (
        f"✅ <b>VIP Arşive Yükleme Başarıyla Tamamlandı!</b>\n\n"
        f"📂 Kategori: <b>{category}</b>\n"
        f"🖼️ Eklenen Fotoğraf: <b>{photos}</b>\n"
        f"🎥 Eklenen Video: <b>{videos}</b>"
        f"{dup_text}\n\n"
        "İçerikler VIP arşivine eklendi ve ilgili forum konusuna aktarıldı."
    )
    try:
        await call.message.edit_text(summary, parse_mode="HTML")
    except Exception:
        await call.message.answer(summary, parse_mode="HTML")
        
    bot_info = await call.bot.get_me()
    from utils import get_home_text
    await call.message.answer(await get_home_text(call.from_user.id, db), reply_markup=get_main_menu(call.from_user.id, bot_info.username), parse_mode='HTML')
    await call.answer()

@router.message(VIPUploadState.waiting_for_media, F.photo | F.video | F.document)
async def admin_vip_media_receive(message: Message, state: FSMContext, db: Pool):
    user_id = message.from_user.id
    if user_id != config.ADMIN_ID: return
    
    if user_id not in admin_vip_upload_locks:
        admin_vip_upload_locks[user_id] = asyncio.Lock()
        
    stats = admin_vip_upload_stats.setdefault(user_id, {
        "queued": 0,
        "processed": 0,
        "last_edit": 0.0,
        "pending_ui_task": None
    })
    stats["queued"] += 1
    
    if stats["queued"] == 1:
        await refresh_vip_upload_ui(message.bot, user_id, state, force=True)
    else:
        await refresh_vip_upload_ui(message.bot, user_id, state, force=False)
        
    async with admin_vip_upload_locks[user_id]:
        await _process_vip_media_upload(message, state, db)

async def _process_vip_media_upload(message: Message, state: FSMContext, db: Pool):
    data = await state.get_data()
    category = data.get("vip_category")
    user_id = message.from_user.id
    group_id = message.media_group_id
    
    async def update_stats(is_dup: bool = False, media_t: str = None):
        photos = data.get("uploaded_photos", 0)
        videos = data.get("uploaded_videos", 0)
        dups = data.get("duplicate_count", 0)
        if is_dup:
            dups += 1
        elif media_t == "photo":
            photos += 1
        elif media_t == "video":
            videos += 1
        data["uploaded_photos"] = photos
        data["uploaded_videos"] = videos
        data["duplicate_count"] = dups
        await state.update_data(uploaded_photos=photos, uploaded_videos=videos, duplicate_count=dups)
        if user_id in admin_vip_upload_stats:
            admin_vip_upload_stats[user_id]["processed"] += 1
            await refresh_vip_upload_ui(message.bot, user_id, state)

    if message.document:
        if not message.document.mime_type or not message.document.mime_type.startswith("image/"):
            if user_id in admin_vip_upload_stats:
                admin_vip_upload_stats[user_id]["processed"] += 1
                await refresh_vip_upload_ui(message.bot, user_id, state)
            return
            
        file_id = message.document.file_id
        file_hash = message.document.file_unique_id
        media_type = "photo"
    else:
        file_id = message.photo[-1].file_id if message.photo else message.video.file_id
        file_hash = message.photo[-1].file_unique_id if message.photo else message.video.file_unique_id
        media_type = "photo" if message.photo else "video"

    # 1. Birebir Aynı Dosya Kontrolü (Telegram Medya ID)
    async with db.acquire() as conn:
        exists = await conn.fetchval('SELECT 1 FROM blocked_media_hashes WHERE file_hash = $1', file_hash)
        if not exists:
            exists = await conn.fetchval('SELECT id FROM vip_media_hashes WHERE file_hash = $1', file_hash)
        if exists:
            logger.info(f"VIP mükerrer atlandı: file_hash={file_hash} (Mevcut DB ID: {exists})")
            await update_stats(is_dup=True)
            return

    # 2. Forum Konusunu Bul veya Otomatik Oluştur
    async with db.acquire() as conn:
        thread_id = await conn.fetchval('SELECT thread_id FROM category_topics WHERE category = $1 AND main_category = \'vip\'', category)

    if not thread_id:
        try:
            topic = await message.bot.create_forum_topic(chat_id=config.CONTENT_GROUP_ID, name=f"👑 {category}")
            thread_id = topic.message_thread_id
            async with db.acquire() as conn:
                await conn.execute('''
                    INSERT INTO category_topics (category, main_category, thread_id)
                    VALUES ($1, $2, $3)
                    ON CONFLICT DO NOTHING
                ''', category, 'vip', thread_id)
        except Exception as e:
            logger.error(f"VIP forum konusu otomatik oluşturma hatası: {e}")

    # 3. İçeriği Arşiv Grubundaki Forum Konusuna Aktar (Flood Korumalı)
    copied = None
    for attempt in range(5):
        try:
            await asyncio.sleep(0.35)
            if thread_id:
                copied = await message.copy_to(
                    chat_id=config.CONTENT_GROUP_ID,
                    message_thread_id=thread_id,
                    protect_content=False
                )
            else:
                copied = await message.copy_to(
                    chat_id=config.CONTENT_GROUP_ID,
                    protect_content=False
                )
            break
        except TelegramRetryAfter as e:
            logger.warning(f"VIP kopyalama flood limiti: {e.retry_after} sn bekleniyor...")
            await asyncio.sleep(e.retry_after + 1)
        except Exception as e:
            logger.error(f"VIP kopyalama denemesi ({attempt+1}) hatası: {e}")
            await asyncio.sleep(1)

    if not copied:
        logger.error(f"VIP medya kopyalanamadı ({file_hash}), atlanıyor.")
        if user_id in admin_vip_upload_stats:
            admin_vip_upload_stats[user_id]["processed"] += 1
            await refresh_vip_upload_ui(message.bot, user_id, state)
        return

    # Kopyalanan mesaja silme butonu ekle
    try:
        await message.bot.edit_message_reply_markup(
            chat_id=config.CONTENT_GROUP_ID,
            message_id=copied.message_id,
            reply_markup=get_vip_media_admin_menu(copied.message_id)
        )
    except Exception:
        pass

    # 4. VIP Veritabanına Kaydet
    async with db.acquire() as conn:
        await conn.execute('''
            INSERT INTO vip_media_hashes (file_hash, message_id, media_type, category)
            VALUES ($1, $2, $3, $4)
        ''', file_hash, copied.message_id, media_type, category)

    await update_stats(is_dup=False, media_t=media_type)


# --- 2. VIP İÇERİK ALMA (KULLANICI AKIŞI) ---

async def vip_remaining(conn, user_id, started, now):
    day = int((now - started).total_seconds() / 86400)
    used = await conn.fetchval('''
        SELECT COALESCE(SUM(COALESCE(photo_pulls_today, 0) + COALESCE(video_pulls_today, 0)), 0)
        FROM user_vip_category_pulls WHERE user_id = $1 AND last_pull_vip_day = $2
          AND last_pull_date >= $3
    ''', user_id, day, started.date())
    limit = await get_setting(conn, 'vip_daily_limit')
    bonus = await conn.fetchval('SELECT vip_daily_bonus FROM users WHERE user_id = $1', user_id)
    return max(0, limit + (bonus or 0) - used), day

@router.callback_query(F.data == "menu_vip_download")
async def vip_download_start(call: CallbackQuery, db: Pool):
    now = datetime.now()
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT vip_until, vip_started_at FROM users WHERE user_id = $1', call.from_user.id)
        if not user or not user['vip_until'] or user['vip_until'] <= now:
            prices = await get_prices(conn, 'stars_vip_')
            await call.message.edit_text("👑 VIP arşivi için aktif VIP üyelik gerekir.", reply_markup=get_store_vip_menu(prices))
            await call.answer()
            return
        remaining, _ = await vip_remaining(conn, call.from_user.id, user['vip_started_at'] or now, now)
    await call.message.edit_text(f"👑 <b>VIP ÖZEL ARŞİV</b>\n\nGünlük ortak kalan hakkınız: <b>{remaining}</b>\nFotoğraf veya videoyu istediğiniz kategoriden alabilirsiniz. Haklar VIP başlangıç saatinden itibaren 24 saatte bir yenilenir.", reply_markup=get_vip_categories_download_menu(remaining), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("vip_selcat_"))
async def vip_select_category_type(call: CallbackQuery, db: Pool):
    from keyboards.inline import get_vip_type_menu
    category = call.data.replace("vip_selcat_", "", 1)
    now = datetime.now()
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT vip_until, vip_started_at FROM users WHERE user_id = $1', call.from_user.id)
        if not user or not user['vip_until'] or user['vip_until'] <= now:
            return await call.answer("❌ VIP süreniz sona ermiş!", show_alert=True)
        remaining, _ = await vip_remaining(conn, call.from_user.id, user['vip_started_at'] or now, now)
    await call.message.edit_text(f"👑 <b>VIP Arşiv — {category}</b>\n\nOrtak kalan hak: <b>{remaining}</b>\nİstediğiniz içerik türünü seçin.", reply_markup=get_vip_type_menu(category, remaining), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("vip_dl_photo_") | F.data.startswith("vip_dl_video_"))
async def vip_download_media_item(call: CallbackQuery, db: Pool):
    async with delivery_slot():
        return await _vip_download_media_item(call, db)

async def _vip_download_media_item(call: CallbackQuery, db: Pool):
    from keyboards.inline import get_vip_delivery_success_menu
    user_id, now = call.from_user.id, datetime.now()
    media_type = "photo" if call.data.startswith("vip_dl_photo_") else "video"
    category = call.data.replace(f"vip_dl_{media_type}_", "", 1)
    async with db.acquire() as conn:
        async with conn.transaction():
            user = await conn.fetchrow('SELECT vip_until, vip_started_at FROM users WHERE user_id = $1 FOR UPDATE', user_id)
            if not user or not user['vip_until'] or user['vip_until'] <= now:
                return await call.answer("❌ VIP süreniz sona ermiş!", show_alert=True)
            started = user['vip_started_at'] or now
            remaining, day = await vip_remaining(conn, user_id, started, now)
            if remaining <= 0:
                return await call.answer("❌ Günlük VIP içerik hakkınız doldu.", show_alert=True)
            media = await conn.fetchrow('''
                SELECT message_id FROM vip_media_hashes WHERE category = $1 AND media_type = $2
                AND message_id NOT IN (SELECT message_id FROM user_seen_media WHERE user_id = $3)
                ORDER BY RANDOM() LIMIT 1
            ''', category, media_type, user_id)
            if not media:
                return await call.answer("Bu kategoride görmediğiniz içerik kalmadı.", show_alert=True)
            try:
                await call.bot.copy_message(chat_id=user_id, from_chat_id=config.CONTENT_GROUP_ID,
                    message_id=media['message_id'], caption="\u200b", protect_content=False)
            except Exception:
                logger.exception("VIP medya teslim hatası")
                return await call.answer("İçerik teslim edilemedi, hakkınız korunuyor.", show_alert=True)
            await conn.execute('''
                INSERT INTO user_vip_category_pulls (user_id, category, photo_pulls_today, video_pulls_today, last_pull_vip_day, last_pull_date)
                VALUES ($1, $2, $3, $4, $5, CURRENT_DATE)
                ON CONFLICT (user_id, category) DO UPDATE SET
                photo_pulls_today = CASE WHEN user_vip_category_pulls.last_pull_vip_day = $5 AND user_vip_category_pulls.last_pull_date >= $6 THEN COALESCE(user_vip_category_pulls.photo_pulls_today, 0) + $3 ELSE $3 END,
                video_pulls_today = CASE WHEN user_vip_category_pulls.last_pull_vip_day = $5 AND user_vip_category_pulls.last_pull_date >= $6 THEN COALESCE(user_vip_category_pulls.video_pulls_today, 0) + $4 ELSE $4 END,
                last_pull_vip_day = $5, last_pull_date = CURRENT_DATE
            ''', user_id, category, int(media_type == 'photo'), int(media_type == 'video'), day, started.date())
            await conn.execute('INSERT INTO user_seen_media (user_id, message_id) VALUES ($1, $2) ON CONFLICT DO NOTHING', user_id, media['message_id'])
    remaining -= 1
    text = f"✅ VIP içerik teslim edildi.\n\nOrtak kalan günlük hakkınız: <b>{remaining}</b>"
    try:
        await call.message.edit_text(text, reply_markup=get_vip_delivery_success_menu(category, remaining), parse_mode="HTML")
    except Exception:
        await call.message.answer(text, reply_markup=get_vip_delivery_success_menu(category, remaining), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("vip_full_") | F.data.startswith("vip_typefull_"))
async def vip_full_alert(call: CallbackQuery):
    await call.answer("Günlük VIP hakkınızı kontrol etmek için menüyü yenileyin.", show_alert=True)

# --- 3. ADMIN VIP İÇERİK SİLME ---

@router.callback_query(F.data.startswith("vip_del_"))
async def admin_delete_vip_media(call: CallbackQuery, db: Pool):
    if call.from_user.id != config.ADMIN_ID:
        await call.answer("Yalnızca yönetici bu işlemi yapabilir.", show_alert=True)
        return
        
    try:
        msg_id = int(call.data.split("_")[2])
    except Exception:
        return
        
    if not call.message or call.message.chat.id != config.CONTENT_GROUP_ID or call.message.message_id != msg_id:
        return await call.answer("Bu işlem yalnızca arşivde yapılabilir.", show_alert=True)
    from background_jobs import enqueue
    async with db.acquire() as conn:
        async with conn.transaction():
            removed = await conn.fetchrow('DELETE FROM vip_media_hashes WHERE message_id = $1 RETURNING file_hash', msg_id)
            if not removed:
                return await call.answer("İçerik zaten silinmiş.", show_alert=True)
            await conn.execute("INSERT INTO blocked_media_hashes (file_hash, reason) VALUES ($1, 'vip_removed') ON CONFLICT DO NOTHING", removed['file_hash'])
            await enqueue(conn, f'delete:{msg_id}', 'delete_archive', {'message_id': msg_id})
    await call.answer("VIP içeriği gönderimden kaldırıldı; arşivden silme sıraya alındı.", show_alert=True)
