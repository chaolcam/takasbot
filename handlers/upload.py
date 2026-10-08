from aiogram import Router, F, Bot
from aiogram.types import CallbackQuery, Message, BufferedInputFile, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder
from asyncpg import Pool
import config
import json
import asyncio
import logging
import time

from keyboards.inline import get_sub_categories_menu, get_main_menu, get_admin_delete_menu
from states import UploadState
from utils import get_profile_text, make_progress_bar

logger = logging.getLogger(__name__)

router = Router()
user_upload_locks = {}
user_upload_stats = {}

async def award_media_tokens(conn, user_id: int, main_cat: str, sub_cat: str, photo_count: int, video_count: int) -> tuple[int, int]:
    """
    Kategori oranlarına göre küsuratlı puan hesaplar ve kullanıcıya jeton ekler.
    """
    photo_ratio = 1.0
    video_ratio = 1.0
    
    try:
        with open("categories.json", "r", encoding="utf-8") as f:
            cat_data = json.load(f)
            ratios = cat_data.get("main_categories", {}).get(main_cat, {}).get("ratios", {})
            if sub_cat in ratios:
                sub_ratio = ratios[sub_cat]
                photo_ratio = float(sub_ratio.get("photo", 1))
                video_ratio = float(sub_ratio.get("video", 1))
    except Exception as e:
        logger.error(f"Ratio okunurken hata: {e}")
        
    photo_pts_to_add = int((photo_count * 1000) / photo_ratio) if photo_ratio > 0 else 0
    video_pts_to_add = int((video_count * 1000) / video_ratio) if video_ratio > 0 else 0
    
    row = await conn.fetchrow(f'SELECT {main_cat}_photo_points, {main_cat}_video_points FROM users WHERE user_id = $1', user_id)
    if not row:
        return 0, 0
        
    current_photo_pts = row[f'{main_cat}_photo_points'] or 0
    current_video_pts = row[f'{main_cat}_video_points'] or 0
    
    new_photo_pts = current_photo_pts + photo_pts_to_add
    new_video_pts = current_video_pts + video_pts_to_add
    
    photo_earned = new_photo_pts // 1000
    video_earned = new_video_pts // 1000
    
    remainder_photo_pts = new_photo_pts % 1000
    remainder_video_pts = new_video_pts % 1000
    
    await conn.execute(f'''
        UPDATE users 
        SET {main_cat}_photo_tokens = COALESCE({main_cat}_photo_tokens, 0) + $1,
            {main_cat}_video_tokens = COALESCE({main_cat}_video_tokens, 0) + $2,
            {main_cat}_photo_points = $3,
            {main_cat}_video_points = $4
        WHERE user_id = $5
    ''', photo_earned, video_earned, remainder_photo_pts, remainder_video_pts, user_id)
    
    if photo_earned > 0:
        await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, 'EARN_PHOTO', photo_earned, f'{sub_cat} kategorisine yükleme')
    if video_earned > 0:
        await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, 'EARN_VIDEO', video_earned, f'{sub_cat} kategorisine yükleme')
        
    return photo_earned, video_earned

async def refresh_upload_ui(bot: Bot, user_id: int, state: FSMContext, force: bool = False):
    stats = user_upload_stats.get(user_id)
    if not stats:
        return
        
    now = time.time()
    last_edit = stats.get("last_edit", 0.0)
    queued = stats.get("queued", 0)
    processed = stats.get("processed", 0)
    is_finished = (processed >= queued and queued > 0)
    
    # Çok hızlı çağrılarda Telegram hız limitini korumak için debounce yap
    if not is_finished and not force:
        if now - last_edit < 1.3:
            if not stats.get("pending_ui_task"):
                async def _delayed():
                    await asyncio.sleep(1.3)
                    if user_id in user_upload_stats:
                        user_upload_stats[user_id]["pending_ui_task"] = None
                        await refresh_upload_ui(bot, user_id, state, force=False)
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
    if not prompt_msg_id:
        return
        
    category = data.get("category", "")
    photos = data.get("uploaded_photos", 0)
    videos = data.get("uploaded_videos", 0)
    dups = data.get("duplicate_count", 0)
    limit_hit = data.get("limit_hit", False)
    
    bar = make_progress_bar(processed, queued, length=8)
    dup_info = f"\n⚠️ <i>{dups} mükerrer dosya atlandı.</i>" if dups > 0 else ""
    limit_info = f"\n❌ <i>Günlük yükleme sınırına ulaşıldı!</i>" if limit_hit else ""

    builder = InlineKeyboardBuilder()
    if is_finished:
        text = (
            f"📂 Seçilen Kategori: <b>{category}</b>\n\n"
            f"✅ <b>Tüm İçerikler Kaydedildi!</b>\n"
            f"📊 <b>Durum:</b> [{bar}] <b>({processed}/{queued}) Tamamlandı</b>\n\n"
            f"🖼️ {photos} Fotoğraf | 🎥 {videos} Video başarıyla işlendi."
            f"{dup_info}{limit_info}\n\n"
            f"👇 <b>İşlemi tamamlayıp jetonlarınızı almak için aşağıdaki butona basın:</b>"
        )
        builder.add(InlineKeyboardButton(text="✅ Yüklemeyi Tamamla", callback_data="upload_done"))
        builder.add(InlineKeyboardButton(text="🔙 İptal / Ana Menü", callback_data="menu_main"))
    else:
        text = (
            f"📂 Seçilen Kategori: <b>{category}</b>\n\n"
            f"⏳ <b>İçerikler Kaydediliyor...</b>\n"
            f"📊 <b>İlerleme:</b> [{bar}] <b>({processed}/{queued})</b>\n\n"
            f"🖼️ {photos} Fotoğraf | 🎥 {videos} Video işlendi."
            f"{dup_info}{limit_info}\n\n"
            f"<i>Lütfen tüm içerikler kaydedilene kadar bekleyin. Tamamlandığında aşağıdaki buton aktifleşecektir.</i>"
        )
        builder.add(InlineKeyboardButton(text=f"⏳ Kaydediliyor... ({processed}/{queued})", callback_data="upload_progress_info"))
        builder.add(InlineKeyboardButton(text="🔙 İptal / Ana Menü", callback_data="menu_main"))
        
    builder.adjust(1)
    
    try:
        await bot.edit_message_text(
            chat_id=user_id,
            message_id=prompt_msg_id,
            text=text,
            reply_markup=builder.as_markup(),
            parse_mode="HTML"
        )
    except TelegramRetryAfter as e:
        await asyncio.sleep(e.retry_after + 0.3)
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
    except Exception:
        pass

@router.callback_query(F.data == "upload_progress_info")
async def upload_progress_info_cb(call: CallbackQuery):
    user_id = call.from_user.id
    stats = user_upload_stats.get(user_id)
    if stats:
        await call.answer(f"⏳ İçerikleriniz kaydediliyor ({stats['processed']}/{stats['queued']}). Lütfen tamamlanmasını bekleyin!", show_alert=True)
    else:
        await call.answer("⏳ İçerikleriniz kaydediliyor. Lütfen bekleyin!", show_alert=True)

@router.callback_query(F.data == "menu_upload")
async def start_upload(call: CallbackQuery, state: FSMContext, db: Pool):
    user_upload_stats.pop(call.from_user.id, None)
    main_cat = "nsfw"
    await state.clear()
    await state.update_data(main_category=main_cat)
    await state.set_state(UploadState.waiting_for_category)
    
    counts = {}
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT nsfw_photo_tokens, nsfw_video_tokens FROM users WHERE user_id = $1', call.from_user.id)
        rows = await conn.fetch('SELECT category, COUNT(*) FROM media_hashes WHERE main_category = $1 GROUP BY category', main_cat)
        for row in rows:
            counts[row['category']] = row['count']
            
    photo_t = user[f'{main_cat}_photo_tokens']
    video_t = user[f'{main_cat}_video_tokens']
    
    try:
        await call.message.edit_text(
            f"📤 <b>İçerik Yükle</b>\n"
            f"🪙 Jetonların: {photo_t} Fotoğraf | {video_t} Video\n\n"
            f"Lütfen bir kategori seç:\n(Parantez içindeki sayılar o kategorideki toplam medya sayılarıdır)\n\n"
            f"⚠️ <b>DİKKAT:</b> Lütfen kategorilere ifşa olmayan, alakasız içerikler yüklemeyiniz yoksa hesabınız banlanır. Normal (ifşa olmayan) fotoğraf ve videolarınızı lütfen <b>Normal içerikler</b> kategorisine atınız.",
            reply_markup=get_sub_categories_menu(main_cat, "upload", counts),
            parse_mode="HTML"
        )
    except TelegramBadRequest:
        pass
    await call.answer()

@router.callback_query(F.data.startswith("cat_upload_"))
async def category_selected_for_upload(call: CallbackQuery, state: FSMContext):
    category = call.data.split("_")[2]
    await state.update_data(category=category, uploaded_photos=0, uploaded_videos=0, duplicate_count=0, limit_hit=False)
    await state.set_state(UploadState.waiting_for_media)
    
    try:
        await call.message.delete()
    except Exception:
        pass
    
    photo_ratio = 1
    video_ratio = 1
    try:
        data_state = await state.get_data()
        main_cat = data_state.get("main_category", "nsfw")
        with open("categories.json", "r", encoding="utf-8") as f:
            cat_data = json.load(f)
            ratios = cat_data.get("main_categories", {}).get(main_cat, {}).get("ratios", {})
            if category in ratios:
                photo_ratio = ratios[category].get("photo", 1)
                video_ratio = ratios[category].get("video", 1)
    except Exception:
        pass
        
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="✅ Yüklemeyi Tamamla", callback_data="upload_done"))
    builder.add(InlineKeyboardButton(text="🔙 İptal / Ana Menü", callback_data="menu_main"))
    builder.adjust(1)
    
    warning_text = "ℹ️ <i>Unutma: Alakasız içerikler şikayet edilirse uyarı ve ceza alırsın.</i>"
    if category == "Normal içerikler":
        warning_text = "⚠️ <b>ÖNEMLİ:</b> Bu kategoriye SADECE ifşa OLMAYAN, normal (günlük) içerikler yükleyiniz! İfşa içerikler yüklerseniz banlanırsınız."
    
    prompt_msg = await call.message.answer(
        f"📂 Seçilen Kategori: <b>{category}</b>\n\n"
        "Takaslamak istediğiniz fotoğrafı, videoyu veya albümü şimdi gönderebilirsiniz. <b>Tüm yüklemeleriniz bittikten sonra aşağıdaki butona basmayı unutmayın!</b>\n\n"
        f"💡 <b>Bilgi:</b> Bu kategori için oranlar: Her <b>{photo_ratio} Fotoğraf = 1 Foto Jetonu</b>, her <b>{video_ratio} Video = 1 Video Jetonu</b> kazandırır.\n\n"
        f"{warning_text}",
        reply_markup=builder.as_markup(),
        parse_mode="HTML"
    )
    
    user_upload_stats[call.from_user.id] = {
        "queued": 0,
        "processed": 0,
        "last_edit": 0.0,
        "pending_ui_task": None
    }
    await state.update_data(prompt_msg_id=prompt_msg.message_id)
    await call.answer()

@router.callback_query(F.data == "upload_done")
async def finish_upload(call: CallbackQuery, state: FSMContext, db: Pool):
    user_id = call.from_user.id
    if user_id in user_upload_locks and user_upload_locks[user_id].locked():
        return await call.answer("⏳ İçerikleriniz arka planda kaydediliyor. Lütfen birkaç saniye bekleyip tekrar tıklayın...", show_alert=True)
        
    stats = user_upload_stats.get(user_id)
    if stats and stats["processed"] < stats["queued"]:
        return await call.answer(f"⏳ İçerikleriniz hala kaydediliyor ({stats['processed']}/{stats['queued']}). Lütfen tamamlanmasını bekleyin!", show_alert=True)
        
    user_upload_stats.pop(user_id, None)
    
    data = await state.get_data()
    photos = data.get("uploaded_photos", 0)
    videos = data.get("uploaded_videos", 0)
    dups = data.get("duplicate_count", 0)
    limit_hit = data.get("limit_hit", False)
    category = data.get("category", "")
    
    count = photos + videos
    
    limit_text = f"\n❌ <b>Günlük yükleme sınırına ulaştığın için bazı içerikler reddedildi.</b>" if limit_hit else ""
    dup_text = f"\n⚠️ {dups} içerik sistemde zaten kayıtlı olduğu için atlandı." if dups > 0 else ""
    
    if count == 0:
        msg_text = f"Herhangi bir yeni içerik yüklenmedi.{dup_text}{limit_text}"
    else:
        p_earned = data.get("session_p", 0)
        v_earned = data.get("session_v", 0)
        
        reward_text = []
        if p_earned > 0: reward_text.append(f"<b>{p_earned} Foto Jetonu</b>")
        if v_earned > 0: reward_text.append(f"<b>{v_earned} Video Jetonu</b>")
        
        msg_text = f"✅ <b>{category}</b> kategorisine {count} adet içerik başarıyla yüklendi!{dup_text}{limit_text}\n"
        if reward_text:
            msg_text += f"Hesabına {' ve '.join(reward_text)} eklendi."
        else:
            msg_text += f"<i>(Kategori oranlarına göre hak ettiğiniz jetonlar hesabınıza tanımlanmıştır.)</i>"
            
    try:
        await call.message.edit_text(msg_text, parse_mode="HTML")
    except Exception:
        await call.message.answer(msg_text, parse_mode="HTML")
    
    bot_info = await call.bot.get_me()
    info_text = await get_profile_text(call.from_user.id, db, call.bot)
    await call.message.answer(info_text, reply_markup=get_main_menu(call.from_user.id, bot_info.username), parse_mode="HTML")
    await state.clear()

@router.message(UploadState.waiting_for_media, F.photo | F.video | F.document)
async def handle_media_upload(message: Message, state: FSMContext, db: Pool):
    user_id = message.from_user.id
    if user_id not in user_upload_locks:
        user_upload_locks[user_id] = asyncio.Lock()
        
    stats = user_upload_stats.setdefault(user_id, {
        "queued": 0,
        "processed": 0,
        "last_edit": 0.0,
        "pending_ui_task": None
    })
    stats["queued"] += 1
    
    # Kuyruğa ilk eleman eklendiğinde hemen butonu ve ilerlemeyi kullanıcıya göster
    if stats["queued"] == 1:
        await refresh_upload_ui(message.bot, user_id, state, force=True)
    else:
        await refresh_upload_ui(message.bot, user_id, state, force=False)
        
    async with user_upload_locks[user_id]:
        await _process_media_upload(message, state, db)

async def _process_media_upload(message: Message, state: FSMContext, db: Pool):
    data = await state.get_data()
    category = data.get("category")
    main_cat = data.get("main_category", "nsfw")
    user_id = message.from_user.id
    group_id = message.media_group_id
    
    if message.document:
        if not message.document.mime_type or not message.document.mime_type.startswith("image/"):
            if not group_id:
                await message.answer("Lütfen sadece resim/video dosyası gönderin!")
            if user_id in user_upload_stats:
                user_upload_stats[user_id]["processed"] += 1
                await refresh_upload_ui(message.bot, user_id, state)
            return
            
        file = await message.bot.get_file(message.document.file_id)
        downloaded = await message.bot.download_file(file.file_path)
        downloaded.seek(0)
        photo_file = BufferedInputFile(downloaded.read(), filename="image.jpg")
        
        try:
            temp_msg = await message.bot.send_photo(chat_id=config.LOG_CHANNEL_ID, photo=photo_file)
            file_id = temp_msg.photo[-1].file_id
            file_hash = temp_msg.photo[-1].file_unique_id
            await temp_msg.delete()
        except Exception as e:
            logger.error(f"Doc convert error: {e}")
            if not group_id:
                await message.answer("Dosya dönüştürülürken hata oluştu.")
            if user_id in user_upload_stats:
                user_upload_stats[user_id]["processed"] += 1
                await refresh_upload_ui(message.bot, user_id, state)
            return
            
        media_type = "photo"
        is_document = True
    else:
        file_id = message.photo[-1].file_id if message.photo else message.video.file_id
        file_hash = message.photo[-1].file_unique_id if message.photo else message.video.file_unique_id
        media_type = "photo" if message.photo else "video"
        is_document = False
        
    phash_str = None
    
    async def update_state(media_t=None, is_dup=False, is_limit=False):
        photos = data.get("uploaded_photos", 0)
        videos = data.get("uploaded_videos", 0)
        dups = data.get("duplicate_count", 0)
        limit = data.get("limit_hit", False)
        
        if is_dup: dups += 1
        elif is_limit: limit = True
        elif media_t == "photo": photos += 1
        elif media_t == "video": videos += 1
        
        data["uploaded_photos"] = photos
        data["uploaded_videos"] = videos
        data["duplicate_count"] = dups
        data["limit_hit"] = limit
        
        await state.update_data(uploaded_photos=photos, uploaded_videos=videos, duplicate_count=dups, limit_hit=limit)

    async with db.acquire() as conn:
        user_row = await conn.fetchrow('SELECT is_banned, warnings, trust_score, uploads_today, last_upload_date, vip_until, is_mod FROM users WHERE user_id = $1', user_id)
        if user_id != config.ADMIN_ID and user_row and (user_row['is_banned'] or user_row['warnings'] >= 3):
            if not group_id:
                await message.answer("❌ Hesabınız kural ihlali nedeniyle kalıcı olarak yasaklanmıştır!")
            if user_id in user_upload_stats:
                user_upload_stats[user_id]["processed"] += 1
                await refresh_upload_ui(message.bot, user_id, state)
            await state.clear()
            return
            
        from datetime import datetime
        now = datetime.now()
        current_date = now.date()
        
        is_vip = user_row['vip_until'] and user_row['vip_until'] > now
        upload_limit = 100 if is_vip else 50
        if user_id == config.ADMIN_ID or user_row['is_mod']:
            upload_limit = 999999
        
        last_up = user_row['last_upload_date']
        uploads_today = user_row['uploads_today'] if last_up == current_date else 0
        
        if uploads_today >= upload_limit:
            await update_state(is_limit=True)
            if user_id in user_upload_stats:
                user_upload_stats[user_id]["processed"] += 1
                await refresh_upload_ui(message.bot, user_id, state)
            return

    # 1. Birebir Aynı Dosya Kontrolü
    async with db.acquire() as conn:
        exists = await conn.fetchval('SELECT id FROM media_hashes WHERE file_hash = $1', file_hash)
        if not exists:
            exists = await conn.fetchval('SELECT id FROM pending_media WHERE file_hash = $1', file_hash)
            
        if exists:
            await update_state(media_type, is_dup=True)
            if user_id in user_upload_stats:
                user_upload_stats[user_id]["processed"] += 1
                await refresh_upload_ui(message.bot, user_id, state)
            return

    # 2. Medyayı arşive doğrudan yükle
    try:
        await asyncio.sleep(0.08)
        
        async with db.acquire() as conn:
            thread_id = await conn.fetchval('SELECT thread_id FROM category_topics WHERE category = $1 AND main_category = $2', category, main_cat)
            
        if is_document:
            sent_msg = await message.bot.send_photo(
                chat_id=config.CONTENT_GROUP_ID,
                message_thread_id=thread_id,
                photo=file_id,
                caption=f"Kategori: {category}\nGönderen ID: <code>{user_id}</code>",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu(),
                protect_content=False
            )
        else:
            sent_msg = await message.copy_to(
                chat_id=config.CONTENT_GROUP_ID,
                message_thread_id=thread_id,
                caption=f"Kategori: {category}\nGönderen ID: <code>{user_id}</code>",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu(),
                protect_content=False
            )
    except TelegramRetryAfter as e:
        logger.warning(f"Telegram Limitine Takıldı! {e.retry_after} saniye bekleniyor...")
        await asyncio.sleep(e.retry_after + 1)
        if is_document:
            sent_msg = await message.bot.send_photo(
                chat_id=config.CONTENT_GROUP_ID,
                message_thread_id=thread_id,
                photo=file_id,
                caption=f"Kategori: {category}\nGönderen ID: <code>{user_id}</code>",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu(),
                protect_content=False
            )
        else:
            sent_msg = await message.copy_to(
                chat_id=config.CONTENT_GROUP_ID,
                message_thread_id=thread_id,
                caption=f"Kategori: {category}\nGönderen ID: <code>{user_id}</code>",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu(),
                protect_content=False
            )
    except Exception as e:
        if not group_id:
            await message.answer("Sistemsel bir hata oluştu.")
        logger.error(f"Upload hatası: {e}")
        if user_id in user_upload_stats:
            user_upload_stats[user_id]["processed"] += 1
            await refresh_upload_ui(message.bot, user_id, state)
        return
    
    async with db.acquire() as conn:
        await conn.execute('''
            INSERT INTO media_hashes (file_hash, uploader_id, message_id, category, main_category, phash, media_type)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
        ''', file_hash, user_id, sent_msg.message_id, category, main_cat, phash_str, media_type)
        
        photo_count = 1 if media_type == 'photo' else 0
        video_count = 1 if media_type == 'video' else 0
        p_earned, v_earned = await award_media_tokens(conn, user_id, main_cat, category, photo_count, video_count)
        
        await conn.execute('''
            UPDATE users 
            SET uploads_today = CASE WHEN last_upload_date = $2 THEN uploads_today + 1 ELSE 1 END,
                last_upload_date = $2
            WHERE user_id = $1
        ''', user_id, current_date)
        
        if p_earned > 0 or v_earned > 0:
            session_p = data.get("session_p", 0) + p_earned
            session_v = data.get("session_v", 0) + v_earned
            data["session_p"] = session_p
            data["session_v"] = session_v
            await state.update_data(session_p=session_p, session_v=session_v)
    
    await update_state(media_type)
    if user_id in user_upload_stats:
        user_upload_stats[user_id]["processed"] += 1
        await refresh_upload_ui(message.bot, user_id, state)
