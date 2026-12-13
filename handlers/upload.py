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
import uuid
from upload_progress import schedule_progress, cancel_progress

from keyboards.inline import get_sub_categories_menu, get_main_menu, get_admin_delete_menu
from states import UploadState
from utils import make_progress_bar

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
        rows = await conn.fetch('SELECT category, COUNT(*) FROM media_hashes WHERE main_category = $1 AND is_available = TRUE GROUP BY category', main_cat)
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
    await state.update_data(category=category, upload_session=uuid.uuid4().hex, uploaded_photos=0, uploaded_videos=0, duplicate_count=0, limit_hit=False)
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
    data = await state.get_data()
    session = data.get('upload_session')
    if not session:
        return await call.answer("Yükleme oturumu bulunamadı; menüden yeniden başlayın.", show_alert=True)
    async with db.acquire() as conn:
        row = await conn.fetchrow('''
            SELECT COUNT(*) AS total,
                COUNT(*) FILTER (WHERE status IN ('pending', 'running')) AS waiting,
                COUNT(*) FILTER (WHERE status = 'failed') AS failed,
                COUNT(*) FILTER (WHERE result->>'status' = 'uploaded') AS uploaded,
                COUNT(*) FILTER (WHERE result->>'status' = 'duplicate') AS duplicate,
                COUNT(*) FILTER (WHERE result->>'status' = 'blocked') AS blocked,
                COUNT(*) FILTER (WHERE result->>'status' = 'limit') AS limited,
                COUNT(*) FILTER (WHERE result->>'status' = 'banned') AS banned,
                COALESCE(SUM((result->>'photo')::int), 0) AS photos,
                COALESCE(SUM((result->>'video')::int), 0) AS videos
            FROM background_jobs WHERE kind = 'upload' AND payload->>'session' = $1
                AND payload->>'user_id' = $2
        ''', session, str(call.from_user.id))
    if row['waiting']:
        return await call.answer(f"⏳ {row['waiting']} içerik sırada. Biraz sonra tekrar kontrol edin.", show_alert=True)
    async with db.acquire() as conn:
        await conn.execute('INSERT INTO closed_upload_sessions (session_id) VALUES ($1) ON CONFLICT DO NOTHING', session)
    await cancel_progress(session)
    text = (f"✅ <b>Yükleme tamamlandı</b>\n\n"
            f"📁 Alınan: <b>{row['total']}</b>\n"
            f"✅ Eklenen: <b>{row['uploaded']}</b>\n🔁 Tekrar: <b>{row['duplicate']}</b>\n⛔ Engellenmiş: <b>{row['blocked']}</b>\n"
            f"⛔ Limit/hesap: <b>{row['limited'] + row['banned']}</b>\n❌ İşlenemeyen: <b>{row['failed']}</b>\n\n"
            f"🎁 Kazanılan: {row['photos']} fotoğraf, {row['videos']} video jetonu.")
    await state.clear()
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    result_menu=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='🔄 Yeni Yükleme',callback_data='menu_upload')],
        [InlineKeyboardButton(text='🔙 Ana Menü',callback_data='menu_main')],
    ])
    try:
        await call.message.edit_text(text,reply_markup=result_menu,parse_mode='HTML')
    except Exception:
        await call.message.answer(text,reply_markup=result_menu,parse_mode='HTML')
    await call.answer()


@router.message(UploadState.waiting_for_media, F.photo | F.video | F.document)
async def handle_media_upload(message: Message, state: FSMContext, db: Pool):
    data = await state.get_data()
    if not data.get('upload_session') or not data.get('category'):
        return await message.answer("Yükleme oturumu bulunamadı; menüden yeniden başlayın.")
    is_document = bool(message.document)
    if is_document and not (message.document.mime_type or '').startswith('image/'):
        return await message.answer("Lütfen fotoğraf veya video gönderin.")
    media = message.document if is_document else (message.photo[-1] if message.photo else message.video)
    media_type = 'photo' if is_document or message.photo else 'video'
    payload = {'session': data['upload_session'], 'user_id': message.from_user.id,
               'category': data['category'], 'main_category': data.get('main_category', 'nsfw'),
               'file_id': media.file_id, 'file_hash': media.file_unique_id,
               'media_type': media_type, 'is_document': is_document, 'prompt_msg_id': data.get('prompt_msg_id')}
    key = f'upload:{message.chat.id}:{message.message_id}'
    async with db.acquire() as conn:
        waiting = await conn.fetchval('''
            SELECT COUNT(*) FROM background_jobs WHERE kind = 'upload' AND status IN ('pending', 'running')
            AND payload->>'user_id' = $1
        ''', str(message.from_user.id))
        if waiting >= 1000:
            return await message.answer("Yükleme kuyruğunuz dolu. Bir kısmı işlendikten sonra devam edebilirsiniz.")
        await conn.execute('''
            INSERT INTO background_jobs (job_key, kind, payload, priority) VALUES ($1, 'upload', $2::jsonb, 3)
            ON CONFLICT (job_key) DO NOTHING
        ''', key, json.dumps(payload))
    schedule_progress(message.bot, db, payload)
