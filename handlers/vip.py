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
async def admin_vip_upload_done(call: CallbackQuery, state: FSMContext):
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
    await call.message.answer("Ana menüye dönüldü:", reply_markup=get_main_menu(call.from_user.id, bot_info.username))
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

@router.callback_query(F.data == "menu_vip_download")
async def vip_download_start(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id
    now = datetime.now()
    today = now.date()
    
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT vip_until, vip_started_at FROM users WHERE user_id = $1', user_id)
        if not user or not user['vip_until'] or user['vip_until'] <= now:
            await call.message.edit_text(
                "👑 <b>VIP İçerik Al</b>\n\n"
                "Bu alanı kullanabilmek için aktif bir VIP üyeliğinizin olması gerekir.\n\n"
                "💎 <b>VIP Üyelik Ayrıcalıkları:</b>\n"
                "• Her VIP kategorisinden günde <b>3 Fotoğraf ve 3 Video</b> özel içerik çekebilme\n"
                "• Normal takas kategorilerinden günde <b>10 adet Bedava İçerik</b> çekme hakkı\n"
                "• Çektiğiniz tüm medyaları galeriye kaydetme ve iletme özgürlüğü\n"
                "• Günlük 100 içerik yükleme limiti (Normal üyeler: 50)\n\n"
                "👇 <i>Hemen VIP üye olmak için aşağıdaki butonu kullanabilirsiniz:</i>",
                reply_markup=get_store_vip_menu(),
                parse_mode="HTML"
            )
            await call.answer()
            return
            
        vip_started = user['vip_started_at'] or now
        current_vip_day = int((now - vip_started).total_seconds() / 86400)

        rows = await conn.fetch('''
            SELECT category, photo_pulls_today, video_pulls_today, last_pull_vip_day, last_pull_date 
            FROM user_vip_category_pulls 
            WHERE user_id = $1
        ''', user_id)
        
    user_pulls = {}
    for r in rows:
        p_date = r['last_pull_date']
        is_today = (r['last_pull_vip_day'] == current_vip_day) and (p_date is not None and p_date >= vip_started.date())
        if is_today:
            user_pulls[r['category']] = {
                "photo": r['photo_pulls_today'] or 0,
                "video": r['video_pulls_today'] or 0
            }
        else:
            user_pulls[r['category']] = {"photo": 0, "video": 0}
            
    cats = get_vip_categories()
    if not cats:
        await call.answer("Henüz aktif bir VIP kategorisi bulunmuyor.", show_alert=True)
        return

    status_lines = []
    total_p_rem = 0
    total_v_rem = 0
    total_p_max = len(cats) * 3
    total_v_max = len(cats) * 3
    
    for cat in cats:
        cp = user_pulls.get(cat, {})
        p_used = cp.get("photo", 0)
        v_used = cp.get("video", 0)
        rem_p = max(0, 3 - p_used)
        rem_v = max(0, 3 - v_used)
        total_p_rem += rem_p
        total_v_rem += rem_v
        status_lines.append(f"• <b>{cat}:</b> {rem_p}/3 🖼️ Foto | {rem_v}/3 🎥 Video")
        
    text = (
        "👑 <b>VIP ÖZEL ARŞİV</b> 👑\n\n"
        "VIP üyelerimiz her kategoriden günde <b>3 Fotoğraf ve 3 Video</b> özel içerik çekebilir!\n\n"
        "📊 <b>Bugünkü Kalan Haklarınız:</b>\n"
        + "\n".join(status_lines) +
        f"\n\n🌟 <b>Toplam Kalan:</b> <b>{total_p_rem}/{total_p_max} Foto | {total_v_rem}/{total_v_max} Video</b>\n\n"
        "👇 <i>İçerik almak istediğiniz kategoriyi seçin:</i>"
    )
    
    await call.message.edit_text(
        text,
        reply_markup=get_vip_categories_download_menu(user_pulls),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("vip_selcat_"))
async def vip_select_category_type(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id
    category = call.data.replace("vip_selcat_", "", 1)
    now = datetime.now()
    
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT vip_until, vip_started_at FROM users WHERE user_id = $1', user_id)
        if not user or not user['vip_until'] or user['vip_until'] <= now:
            await call.answer("❌ VIP süreniz sona ermiş!", show_alert=True)
            return
            
        vip_started = user['vip_started_at'] or now
        current_vip_day = int((now - vip_started).total_seconds() / 86400)

        pull_row = await conn.fetchrow('''
            SELECT photo_pulls_today, video_pulls_today, last_pull_vip_day, last_pull_date 
            FROM user_vip_category_pulls 
            WHERE user_id = $1 AND category = $2
        ''', user_id, category)
        
    p_used = 0
    v_used = 0
    if pull_row:
        p_date = pull_row['last_pull_date']
        is_today = (pull_row['last_pull_vip_day'] == current_vip_day) and (p_date is not None and p_date >= vip_started.date())
        if is_today:
            p_used = pull_row['photo_pulls_today'] or 0
            v_used = pull_row['video_pulls_today'] or 0
        
    rem_p = max(0, 3 - p_used)
    rem_v = max(0, 3 - v_used)
    
    if rem_p <= 0 and rem_v <= 0:
        await call.answer(f"❌ '{category}' kategorisinde bugünkü tüm haklarınız doldu!", show_alert=True)
        return
        
    from keyboards.inline import get_vip_type_menu
    text = (
        f"👑 <b>VIP Özel Arşiv — {category}</b>\n\n"
        "Hangi tür içerik almak istiyorsunuz?\n\n"
        f"🖼️ <b>Kalan Fotoğraf Hakkınız:</b> {rem_p}/3\n"
        f"🎥 <b>Kalan Video Hakkınız:</b> {rem_v}/3\n\n"
        "👇 <i>Lütfen seçiminizi yapın:</i>"
    )
    await call.message.edit_text(
        text,
        reply_markup=get_vip_type_menu(category, rem_p, rem_v),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("vip_dl_photo_") | F.data.startswith("vip_dl_video_"))
async def vip_download_media_item(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id
    now = datetime.now()
    
    if call.data.startswith("vip_dl_photo_"):
        media_type = "photo"
        category = call.data.replace("vip_dl_photo_", "", 1)
        type_tr = "Fotoğraf"
    else:
        media_type = "video"
        category = call.data.replace("vip_dl_video_", "", 1)
        type_tr = "Video"
        
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT vip_until, vip_started_at FROM users WHERE user_id = $1', user_id)
        if not user or not user['vip_until'] or user['vip_until'] <= now:
            await call.answer("❌ VIP süreniz sona ermiş!", show_alert=True)
            return
            
        vip_started = user['vip_started_at'] or now
        current_vip_day = int((now - vip_started).total_seconds() / 86400)

        pull_row = await conn.fetchrow('''
            SELECT photo_pulls_today, video_pulls_today, last_pull_vip_day, last_pull_date 
            FROM user_vip_category_pulls 
            WHERE user_id = $1 AND category = $2
        ''', user_id, category)
        
        p_used = 0
        v_used = 0
        if pull_row:
            p_date = pull_row['last_pull_date']
            is_today = (pull_row['last_pull_vip_day'] == current_vip_day) and (p_date is not None and p_date >= vip_started.date())
            if is_today:
                p_used = pull_row['photo_pulls_today'] or 0
                v_used = pull_row['video_pulls_today'] or 0
            
        target_used = p_used if media_type == "photo" else v_used
        if target_used >= 3:
            await call.answer(f"❌ '{category}' kategorisinde bugünkü 3 {type_tr} hakkınız doldu!\nLütfen diğer türü veya diğer kategorileri seçiniz.", show_alert=True)
            return
            
        # Kullanıcının daha önce görmediği rastgele medya seç
        media = await conn.fetchrow('''
            SELECT message_id FROM vip_media_hashes 
            WHERE category = $1 
              AND media_type = $2
              AND message_id NOT IN (SELECT message_id FROM user_seen_media WHERE user_id = $3)
            ORDER BY RANDOM() LIMIT 1
        ''', category, media_type, user_id)
        
        if not media:
            await call.answer(f"❌ '{category}' kategorisinde henüz görmediğiniz yeni bir {type_tr} kalmadı!\nLütfen diğer türü veya kategorileri deneyiniz.", show_alert=True)
            return
            
        # Hak artırımı ve görülen medyaya ekleme
        inc_p = 1 if media_type == "photo" else 0
        inc_v = 1 if media_type == "video" else 0
        
        await conn.execute('''
            INSERT INTO user_vip_category_pulls (user_id, category, photo_pulls_today, video_pulls_today, last_pull_vip_day, last_pull_date)
            VALUES ($1, $2, $3, $4, $5, CURRENT_DATE)
            ON CONFLICT (user_id, category) DO UPDATE
            SET photo_pulls_today = CASE 
                WHEN user_vip_category_pulls.last_pull_vip_day = $5 AND (user_vip_category_pulls.last_pull_date IS NOT NULL AND user_vip_category_pulls.last_pull_date >= $6)
                THEN user_vip_category_pulls.photo_pulls_today + $3 
                ELSE $3 
            END,
            video_pulls_today = CASE 
                WHEN user_vip_category_pulls.last_pull_vip_day = $5 AND (user_vip_category_pulls.last_pull_date IS NOT NULL AND user_vip_category_pulls.last_pull_date >= $6)
                THEN user_vip_category_pulls.video_pulls_today + $4 
                ELSE $4 
            END,
            last_pull_vip_day = $5,
            last_pull_date = CURRENT_DATE;
        ''', user_id, category, inc_p, inc_v, current_vip_day, vip_started.date())
        
        await conn.execute('''
            INSERT INTO user_seen_media (user_id, message_id) 
            VALUES ($1, $2) 
            ON CONFLICT DO NOTHING
        ''', user_id, media['message_id'])

        # Toplam kalan hakları hesapla
        all_pulls = await conn.fetch('''
            SELECT category, photo_pulls_today, video_pulls_today, last_pull_vip_day, last_pull_date 
            FROM user_vip_category_pulls 
            WHERE user_id = $1
        ''', user_id)

    cats = get_vip_categories()
    pulls_map = {}
    for r in all_pulls:
        p_date = r['last_pull_date']
        is_today = (r['last_pull_vip_day'] == current_vip_day) and (p_date is not None and p_date >= vip_started.date())
        pulls_map[r['category']] = {
            "photo": r['photo_pulls_today'] if is_today else 0,
            "video": r['video_pulls_today'] if is_today else 0
        }
    
    tot_rem_p = sum(max(0, 3 - pulls_map.get(c, {}).get("photo", 0)) for c in cats)
    tot_rem_v = sum(max(0, 3 - pulls_map.get(c, {}).get("video", 0)) for c in cats)
    tot_max_p = len(cats) * 3
    tot_max_v = len(cats) * 3
    
    cat_curr = pulls_map.get(category, {})
    new_rem_p = max(0, 3 - cat_curr.get("photo", 0))
    new_rem_v = max(0, 3 - cat_curr.get("video", 0))

    # İçeriği kullanıcıya gönder
    try:
        await call.bot.copy_message(
            chat_id=user_id,
            from_chat_id=config.CONTENT_GROUP_ID,
            message_id=media['message_id'],
            caption="\u200b",
            protect_content=False
        )
    except Exception as e:
        logger.error(f"VIP medya teslim hatası: {e}")
        # Hata olduysa hakkı iade et
        async with db.acquire() as conn:
            if media_type == "photo":
                await conn.execute('UPDATE user_vip_category_pulls SET photo_pulls_today = GREATEST(0, photo_pulls_today - 1) WHERE user_id = $1 AND category = $2', user_id, category)
            else:
                await conn.execute('UPDATE user_vip_category_pulls SET video_pulls_today = GREATEST(0, video_pulls_today - 1) WHERE user_id = $1 AND category = $2', user_id, category)
        await call.answer("İçerik teslim edilirken bir hata oluştu.", show_alert=True)
        return

    from keyboards.inline import get_vip_delivery_success_menu
    result_card = (
        "👑 <b>VIP İçerik Başarıyla Teslim Edildi!</b>\n\n"
        f"📂 Kategori: <b>{category}</b>\n"
        f"🏷️ Tür: <b>{type_tr}</b>\n"
        f"🎟️ Bu kategoride kalan: <b>{new_rem_p}/3 Foto | {new_rem_v}/3 Video</b>\n"
        f"🌟 Toplam kalan VIP hak: <b>{tot_rem_p}/{tot_max_p} Foto | {tot_rem_v}/{tot_max_v} Video</b>\n\n"
        "<i>VIP ayrıcalığınız sayesinde bu içeriği telefonunuza kaydedebilir veya iletebilirsiniz!</i>"
    )
    
    try:
        await call.message.edit_text(result_card, reply_markup=get_vip_delivery_success_menu(category, new_rem_p, new_rem_v), parse_mode="HTML")
    except Exception:
        await call.message.answer(result_card, reply_markup=get_vip_delivery_success_menu(category, new_rem_p, new_rem_v), parse_mode="HTML")
        
    await call.answer(f"✅ VIP {type_tr} teslim edildi!")

@router.callback_query(F.data == "vip_typefull_photo")
async def vip_full_photo_alert(call: CallbackQuery):
    await call.answer("❌ Bu kategoride bugünkü 3 fotoğraf hakkınız doldu!\nVideo alabilir veya diğer VIP kategorilerini seçebilirsiniz.", show_alert=True)

@router.callback_query(F.data == "vip_typefull_video")
async def vip_full_video_alert(call: CallbackQuery):
    await call.answer("❌ Bu kategoride bugünkü 3 video hakkınız doldu!\nFotoğraf alabilir veya diğer VIP kategorilerini seçebilirsiniz.", show_alert=True)

@router.callback_query(F.data.startswith("vip_full_"))
async def vip_category_all_full_alert(call: CallbackQuery):
    cat = call.data.replace("vip_full_", "", 1)
    await call.answer(f"❌ '{cat}' kategorisinde bugünkü tüm haklarınız (3 Foto + 3 Video) doldu!\nLütfen diğer VIP kategorilerinden seçim yapınız.", show_alert=True)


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
        
    async with db.acquire() as conn:
        await conn.execute('DELETE FROM vip_media_hashes WHERE message_id = $1', msg_id)
        
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
        
    await call.answer("🗑️ Bu içerik VIP arşivinden ve veritabanından kalıcı olarak silindi!", show_alert=True)
