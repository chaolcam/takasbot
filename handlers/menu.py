from aiogram import Router, F
from aiogram.types import CallbackQuery, Message
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from asyncpg import Pool
import config
import io

from keyboards.inline import get_main_menu, get_sub_categories_menu, get_cancel_menu, get_report_menu, get_admin_delete_menu, get_log_actions_menu, get_download_success_menu, get_finish_upload_menu
from states import UploadState, DownloadState
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import InlineKeyboardButton
import asyncio
import logging

logger = logging.getLogger(__name__)

router = Router()

# --- Jeton Hesaplama Yardımcısı ---
import json
import os

async def award_media_tokens(conn, user_id: int, main_cat: str, sub_cat: str, photo_count: int, video_count: int) -> tuple[int, int]:
    """
    Belirli kategori oranlarına (ratios) göre küsüratlı hesaplama yapar ve kullanıcıya jetonlarını ekler.
    Kazanılan net (tam) fotoğraf ve video jetonu miktarını (photo_earned, video_earned) döndürür.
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
        print(f"Ratio okunurken hata: {e}")
        
    # Her 1 medya için 1000 puan (tam jeton = 1000 puan). Eğer ratio 4 ise (4 medya = 1 jeton), 1 medya = 1000 / 4 = 250 puan.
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

# --- ANA MENÜ YÖNLENDİRMELERİ ---
@router.callback_query(F.data == "menu_ref")
async def show_ref_menu(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT referral_count FROM users WHERE user_id = $1', user_id)
        if not user:
            return await call.answer("Hata oluştu.")
            
    bot_info = await call.bot.get_me()
    text = (
        "👥 <b>Referans (Davet) Sistemi</b>\n\n"
        f"Davet Ettiğin Kişi Sayısı: <b>{user['referral_count']}</b>\n\n"
        "🔗 <b>Davet Linkin:</b>\n"
        f"<code>https://t.me/{bot_info.username}?start={user_id}</code>\n\n"
        "<i>Bu linkle bota katılan her kişi için <b>6 Jeton (2 Foto, 4 Video)</b> kazanırsın!</i>\n"
        "<i>Ayrıca her 10 davette 1 Günlük VIP kazanırsın!</i>"
    )
    
    from keyboards.inline import get_ref_menu
    try:
        await call.message.edit_text(text, reply_markup=get_ref_menu(user_id, bot_info.username), parse_mode="HTML")
    except TelegramBadRequest:
        pass
    await call.answer()

@router.callback_query(F.data == "menu_main")
async def back_to_main(call: CallbackQuery, state: FSMContext, db: Pool):
    await state.clear()
    from utils import get_profile_text
    info_text = await get_profile_text(call.from_user.id, db, call.bot)
    bot_info = await call.bot.get_me()
    
    try:
        await call.message.edit_text(
            info_text,
            reply_markup=get_main_menu(call.from_user.id, bot_info.username),
            parse_mode="HTML"
        )
    except TelegramBadRequest:
        pass
    await call.answer()

@router.callback_query(F.data == "menu_upload")
async def start_upload(call: CallbackQuery, state: FSMContext, db: Pool):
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


@router.callback_query(F.data.in_(["menu_download", "menu_dl"]))
async def start_download(call: CallbackQuery, state: FSMContext, db: Pool):
    main_cat = "nsfw"
    counts = {}
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT is_banned, warnings, nsfw_photo_tokens, nsfw_video_tokens FROM users WHERE user_id = $1', call.from_user.id)
        if call.from_user.id != config.ADMIN_ID and user and (user['is_banned'] or user['warnings'] >= 3):
            await call.answer("❌ Hesabınız kural ihlali nedeniyle yasaklanmıştır!", show_alert=True)
            return
            
        rows = await conn.fetch('''
            SELECT category, COUNT(*) FROM media_hashes 
            WHERE uploader_id != $1 
            AND main_category = $2
            AND message_id NOT IN (SELECT message_id FROM user_seen_media WHERE user_id = $1)
            GROUP BY category
        ''', call.from_user.id, main_cat)
        for row in rows:
            counts[row['category']] = row['count']
            
    await state.clear()
    await state.update_data(main_category=main_cat)
    await state.set_state(DownloadState.waiting_for_category)
    
    photo_t = user[f'{main_cat}_photo_tokens']
    video_t = user[f'{main_cat}_video_tokens']
    
    try:
        await call.message.edit_text(
            f"📥 <b>İçerik Al</b>\n"
            f"🪙 Jetonların: {photo_t} Fotoğraf | {video_t} Video\n\n"
            f"Hangi kategoriden içerik almak istiyorsun?",
            reply_markup=get_sub_categories_menu(main_cat, "dl", counts),
            parse_mode="HTML"
        )
    except TelegramBadRequest:
        pass
    await call.answer()


@router.callback_query(F.data.startswith("cat_dl_"))
async def category_selected_for_download(call: CallbackQuery, state: FSMContext, db: Pool):
    data_parts = call.data.split("_")
    category = data_parts[2]
    
    data = await state.get_data()
    main_cat = data.get("main_category", "nsfw")
    await state.update_data(category=category)
    
    logger.info(f"Category selected for download: {category} | callback_data: {call.data}")
    from keyboards.inline import get_download_type_menu
    
    try:
        await call.message.edit_text(
            f"📂 Seçilen Kategori: <b>{category}</b>\n\n"
            "İçerik almak için türü seçin:\n\n"
            "💡 <b>Bilgi:</b> Alacağın her 1 fotoğraf 1 Fotoğraf Jetonu, her 1 video ise 2 Video Jetonu harcar.",
            reply_markup=get_download_type_menu(category),
            parse_mode="HTML"
        )
    except TelegramBadRequest:
        pass
    await call.answer()

@router.callback_query(F.data.startswith("dltype_"))
async def select_download_type(call: CallbackQuery, state: FSMContext, db: Pool):
    logger.info(f"Download type selected | callback_data: {call.data}")
    parts = call.data.split("_")
    
    category = parts[1]
    dl_type = parts[2] # photo or video
        
    data = await state.get_data()
    main_cat = data.get("main_category", "nsfw")
    type_tr = "Fotoğraf" if dl_type == "photo" else "Video"
    
    logger.info(f"Resolved main_cat: {main_cat}, category: {category}, dl_type: {dl_type}")
    
    # Check tokens
    async with db.acquire() as conn:
        user = await conn.fetchrow(f'SELECT {main_cat}_{dl_type}_tokens, vip_until, free_pulls_today, vip_started_at, last_free_pull_day FROM users WHERE user_id = $1', call.from_user.id)
        if not user: return
        
        token_col = f'{main_cat}_{dl_type}_tokens'
        tokens = user[token_col]
        
        from datetime import datetime
        now = datetime.now()
        
        is_vip = False
        current_vip_day = -1
        vip_started = user['vip_started_at']
        
        if user['vip_until'] and user['vip_until'] > now:
            is_vip = True
            if vip_started:
                current_vip_day = int((now - vip_started).total_seconds() / 86400)
            
        last_free_pull = user['last_free_pull_day']
        free_pulls_today = user['free_pulls_today'] if last_free_pull == current_vip_day else 0
        
        cost = 1 if dl_type == "photo" else 2
        used_free_pull = False
        if is_vip and free_pulls_today + cost <= 10:
            used_free_pull = True
            
        if not used_free_pull:
            if tokens is None or tokens < cost:
                await call.answer(f"❌ Yeterli {type_tr} Jetonun yok! {type_tr} almak için en az {cost} {main_cat.upper()} jetonuna ihtiyacın var.", show_alert=True)
                return
                
    await state.update_data(dl_type=dl_type)
    await state.set_state(DownloadState.waiting_for_amount)
    
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="1", callback_data="dlamount_1"))
    builder.add(InlineKeyboardButton(text="3", callback_data="dlamount_3"))
    builder.add(InlineKeyboardButton(text="5", callback_data="dlamount_5"))
    builder.add(InlineKeyboardButton(text="10", callback_data="dlamount_10"))
    builder.adjust(4)
    builder.row(InlineKeyboardButton(text="🔙 İptal", callback_data="menu_download"))
    
    try:
        msg_text = (
            f"📥 <b>İçerik Al</b>\n"
            f"🪙 Mevcut Jetonun: <b>{tokens} {type_tr} Jetonu</b>\n"
        )
        if is_vip:
            msg_text += f"👑 VIP Bedava Hakkın: <b>{10 - free_pulls_today} adet</b>\n"
            
        msg_text += (
            f"\n📂 Kategori: <b>{category}</b>\n"
            f"🎥 Tür: <b>{type_tr}</b>\n\n"
            f"Lütfen kaç adet içerik çekmek istediğini seç (veya sohbete sayıyla yaz):"
        )
        await call.message.edit_text(
            msg_text,
            reply_markup=builder.as_markup(),
            parse_mode="HTML"
        )
    except Exception as e:
        pass
    await call.answer()

async def execute_bulk_download(message_or_call, user_id: int, amount: int, category: str, dl_type: str, main_cat: str, db: Pool, state: FSMContext, bot):
    type_tr = "Fotoğraf" if dl_type == "photo" else "Video"
    cost_per_item = 1 if dl_type == "photo" else 2
    
    async with db.acquire() as conn:
        user = await conn.fetchrow(f'SELECT {main_cat}_{dl_type}_tokens, vip_until, free_pulls_today, vip_started_at, last_free_pull_day, is_mod FROM users WHERE user_id = $1', user_id)
        if not user: return
        
        token_col = f'{main_cat}_{dl_type}_tokens'
        tokens = user[token_col]
        is_mod = user['is_mod']
        
        from datetime import datetime
        now = datetime.now()
        is_vip = False
        current_vip_day = -1
        vip_started = user['vip_started_at']
        
        if user['vip_until'] and user['vip_until'] > now:
            is_vip = True
            
        can_save_content = True if (is_vip or is_mod or user_id == config.ADMIN_ID) else False
        
        if is_vip:
            if vip_started:
                current_vip_day = int((now - vip_started).total_seconds() / 86400)
                
        last_free_pull = user['last_free_pull_day']
        free_pulls_today = user['free_pulls_today'] if last_free_pull == current_vip_day else 0
        
        available_free = 0
        if is_vip:
            available_free = max(0, 10 - free_pulls_today)
            
        # Calculate how many we can afford
        affordable_amount = 0
        cost_free_items = 0
        cost_token_items = 0
        
        # Greedy logic: Use free pulls first, then tokens
        for i in range(amount):
            if available_free >= cost_per_item:
                available_free -= cost_per_item
                cost_free_items += 1
                affordable_amount += 1
            else:
                if tokens >= (cost_token_items + 1) * cost_per_item:
                    cost_token_items += 1
                    affordable_amount += 1
                else:
                    break
                    
        if affordable_amount == 0:
            msg = f"❌ Yeterli {type_tr} Jetonun yok! 1 {type_tr} almak için en az {cost_per_item} {main_cat.upper()} jetonuna ihtiyacın var."
            if isinstance(message_or_call, CallbackQuery):
                await message_or_call.answer(msg, show_alert=True)
            else:
                await message_or_call.answer(msg)
            return
            
        # Inform if capped
        if affordable_amount < amount:
            msg = f"⚠️ Jetonun/Hakkın sadece {affordable_amount} adet almaya yetti. {affordable_amount} adet gönderiliyor..."
            if isinstance(message_or_call, CallbackQuery):
                await message_or_call.answer(msg)
            else:
                await message_or_call.answer(msg)
        
        # Get media
        medias = await conn.fetch(f'''
            SELECT id, message_id FROM media_hashes 
            WHERE category = $1 AND media_type = $2 AND main_category = $4
            AND uploader_id != $3
            AND message_id NOT IN (SELECT message_id FROM user_seen_media WHERE user_id = $3)
            ORDER BY RANDOM() LIMIT $5
        ''', category, dl_type, user_id, main_cat, affordable_amount)
        
        if not medias:
            msg = f"Maalesef {category} havuzunda şu an senin için uygun (daha önce görmediğin) yeni bir {type_tr.lower()} yok!"
            if isinstance(message_or_call, CallbackQuery):
                await message_or_call.answer(msg, show_alert=True)
            else:
                await message_or_call.answer(msg)
            return
            
        actual_fetched = len(medias)
        if actual_fetched < affordable_amount:
            msg = f"⚠️ Havuzda sadece {actual_fetched} adet yeni içerik bulundu."
            if isinstance(message_or_call, CallbackQuery):
                await message_or_call.answer(msg)
            else:
                await message_or_call.answer(msg)
                
        # Re-calculate exact costs based on actual_fetched
        final_free_items = 0
        final_token_items = 0
        temp_free = max(0, 10 - free_pulls_today) if is_vip else 0
        
        for i in range(actual_fetched):
            if temp_free >= cost_per_item:
                temp_free -= cost_per_item
                final_free_items += 1
            else:
                final_token_items += 1
                
        total_free_cost = final_free_items * cost_per_item
        total_token_cost = final_token_items * cost_per_item
        
        # Deduct
        if total_free_cost > 0:
            await conn.execute('''
                UPDATE users 
                SET free_pulls_today = CASE WHEN last_free_pull_day = $2 THEN free_pulls_today + $3 ELSE $3 END,
                    last_free_pull_day = $2
                WHERE user_id = $1
            ''', user_id, current_vip_day, total_free_cost)
            
        if total_token_cost > 0:
            await conn.execute(f'UPDATE users SET {token_col} = {token_col} - $2 WHERE user_id = $1', user_id, total_token_cost)
            t_type = "SPEND_PHOTO" if dl_type == "photo" else "SPEND_VIDEO"
            await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, t_type, total_token_cost, f'{category} kategorisinden içerik çekimi ({final_token_items} adet)')
            
        # Send Medias
        import asyncio
        from keyboards.inline import get_report_menu
        sent_count = 0
        for m in medias:
            try:
                caption_text = "\u200b" if can_save_content else "<i>ℹ️ Bu medyayı telefonunuza kaydetmek veya başka birine iletmek için VIP olabilirsiniz.</i>"
                await bot.copy_message(
                    chat_id=user_id,
                    from_chat_id=config.CONTENT_GROUP_ID,
                    message_id=m['message_id'],
                    caption=caption_text,
                    parse_mode="HTML",
                    reply_markup=get_report_menu(m['message_id'], can_save_content),
                    protect_content=not can_save_content
                )
                sent_count += 1
                await conn.execute('INSERT INTO user_seen_media (user_id, message_id) VALUES ($1, $2) ON CONFLICT DO NOTHING', user_id, m['message_id'])
                await asyncio.sleep(0.3) # prevent flood limit
            except Exception as e:
                logger.error(f"Download copy error: {e}")
                
        await state.clear()
        
        if isinstance(message_or_call, CallbackQuery):
            try:
                await message_or_call.message.delete()
            except: pass
        
        info_text = f"✅ Toplam <b>{sent_count} adet</b> {type_tr} gönderildi!"
        if total_token_cost > 0:
            info_text += f"\n🪙 Harcanan: <b>{total_token_cost} Jeton</b>"
        if total_free_cost > 0:
            info_text += f"\n🎁 VIP Bedava Hakkından Düşülen: <b>{total_free_cost} limit</b>"
            
        if not can_save_content:
            info_text += f"\n\n<i>ℹ️ İçerikleri galerine kaydetmek ve iletmek ister misin? Mağazadan VIP alarak kısıtlamaları kaldırabilirsin!</i>"
            
        from utils import get_profile_text
        from keyboards.inline import get_main_menu
        bot_info = await bot.get_me()
        
        try:
            profile = await get_profile_text(user_id, db, bot)
            await bot.send_message(user_id, info_text + "\n\n" + profile, reply_markup=get_main_menu(user_id, bot_info.username), parse_mode="HTML")
        except: pass

@router.callback_query(F.data.startswith("dlamount_"))
async def amount_selected(call: CallbackQuery, state: FSMContext, db: Pool):
    amount = int(call.data.split("_")[1])
    data = await state.get_data()
    category = data.get("category")
    dl_type = data.get("dl_type")
    main_cat = data.get("main_category", "nsfw")
    
    if not category or not dl_type:
        return await call.answer("Oturum süresi doldu, lütfen baştan işlem yapın.", show_alert=True)
        
    await call.answer(f"{amount} adet içerik getiriliyor...")
    await execute_bulk_download(call, call.from_user.id, amount, category, dl_type, main_cat, db, state, call.bot)

@router.message(DownloadState.waiting_for_amount)
async def amount_typed(message: Message, state: FSMContext, db: Pool):
    if not message.text or not message.text.isdigit():
        return await message.answer("Lütfen geçerli bir SAYI girin (Örn: 5) veya İptal'e basın:")
        
    amount = int(message.text)
    if amount <= 0:
        return await message.answer("Sayı 0'dan büyük olmalı.")
    if amount > 50:
        amount = 50
        await message.answer("⚠️ Güvenlik sebebiyle tek seferde en fazla 50 içerik çekilebilir. 50 adet gönderiliyor...")
        
    data = await state.get_data()
    category = data.get("category")
    dl_type = data.get("dl_type")
    main_cat = data.get("main_category", "nsfw")
    
    await execute_bulk_download(message, message.from_user.id, amount, category, dl_type, main_cat, db, state, message.bot)



# --- KATEGORİ SEÇİMİ (YÜKLEME) ---
@router.callback_query(F.data.startswith("cat_upload_"))
async def category_selected_for_upload(call: CallbackQuery, state: FSMContext):
    category = call.data.split("_")[2]
    await state.update_data(category=category, uploaded_photos=0, uploaded_videos=0, duplicate_count=0, limit_hit=False)
    await state.set_state(UploadState.waiting_for_media)
    
    await call.message.delete()
    
    import json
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
    except:
        pass
        
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="✅ Yüklemeyi Tamamla", callback_data="upload_done"))
    builder.add(InlineKeyboardButton(text="🔙 İptal / Ana Menü", callback_data="menu_main"))
    builder.adjust(1)
    
    warning_text = "ℹ️ <i>Unutma: Alakasız içerikler şikayet edilirse uyarı ve ceza alırsın.</i>"
    if category == "Normal içerikler":
        warning_text = "⚠️ <b>ÖNEMLİ:</b> Bu kategoriye SADECE ifşa OLMAYAN, normal (günlük) içerikler yükleyiniz! İfşa içerikler yüklerseniz banlanırsınız."
    
    await call.message.answer(
        f"📂 Seçilen Kategori: <b>{category}</b>\n\n"
        "Takaslamak istediğiniz fotoğrafı, videoyu veya dosyayı şimdi gönderebilirsiniz. <b>Tüm yüklemeleriniz bittikten sonra aşağıdaki butona basmayı unutmayın!</b>\n\n"
        f"💡 <b>Bilgi:</b> Bu kategori için oranlar: Her <b>{photo_ratio} Fotoğraf = 1 Fotoğraf Jetonu</b>, her <b>{video_ratio} Video = 1 Video Jetonu</b> kazandırır. (Küsüratlar birikir)\n\n"
        f"{warning_text}",
        reply_markup=builder.as_markup(),
        parse_mode="HTML"
    )
    await call.answer()

user_upload_locks = {}

@router.callback_query(F.data == "upload_done")
async def finish_upload(call: CallbackQuery, state: FSMContext, db: Pool):
    user_id = call.from_user.id
    if user_id in user_upload_locks and user_upload_locks[user_id].locked():
        return await call.answer("⏳ İçerikleriniz arka planda işleniyor. Lütfen birkaç saniye bekleyip tekrar tıklayın...", show_alert=True)
        
    data = await state.get_data()
    photos = data.get("uploaded_photos", 0)
    videos = data.get("uploaded_videos", 0)
    dups = data.get("duplicate_count", 0)
    limit_hit = data.get("limit_hit", False)
    category = data.get("category", "")
    
    count = photos + videos
    
    limit_text = f"\n❌ <b>Günlük yükleme sınırına ulaştığın için bazı içerikler reddedildi.</b>" if limit_hit else ""
    dup_text = f"\n⚠️ {dups} içerik zaten havuzda mevcut olduğu için atlandı." if dups > 0 else ""
    
    msg_text = ""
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
    except:
        await call.message.answer(msg_text, parse_mode="HTML")
    
    from utils import get_profile_text
    from keyboards.inline import get_main_menu
    bot_info = await call.bot.get_me()
    info_text = await get_profile_text(call.from_user.id, db, call.bot)
    await call.message.answer(info_text, reply_markup=get_main_menu(call.from_user.id, bot_info.username), parse_mode="HTML")
    await state.clear()

# --- MEDYA YAKALAMA VE HAVUZA İLETME ---
@router.message(UploadState.waiting_for_media, F.photo | F.video | F.document)
async def handle_media_upload(message: Message, state: FSMContext, db: Pool):
    user_id = message.from_user.id
    if user_id not in user_upload_locks:
        user_upload_locks[user_id] = asyncio.Lock()
        
    async with user_upload_locks[user_id]:
        await _process_media_upload(message, state, db)

async def _process_media_upload(message: Message, state: FSMContext, db: Pool):
    data = await state.get_data()
    category = data.get("category")
    main_cat = data.get("main_category", "nsfw") # varsayılan normal
    user_id = message.from_user.id
    group_id = message.media_group_id
    
    if message.document:
        if not message.document.mime_type or not message.document.mime_type.startswith("image/"):
            if not group_id:
                await message.answer("Lütfen sadece resim/video dosyası gönderin!")
            return
            
        # Convert document to photo using a temp message in LOG_CHANNEL
        from aiogram.types import BufferedInputFile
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
            if not group_id:
                await message.answer("Dosya dönüştürülürken hata oluştu.")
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
                await message.answer("❌ Hesabınız çok fazla kural ihlali (3/3 Uyarı) nedeniyle kalıcı olarak yasaklanmıştır!")
            await state.clear()
            return
            
        trust_score = user_row['trust_score'] if user_row and user_row['trust_score'] is not None else 0
        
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
            return

    # 1. Birebir Aynı Dosya Kontrolü (Hash ve Pending)
    async with db.acquire() as conn:
        exists = await conn.fetchval('SELECT id FROM media_hashes WHERE file_hash = $1', file_hash)
        if not exists:
            exists = await conn.fetchval('SELECT id FROM pending_media WHERE file_hash = $1', file_hash)
            
        if exists:
            await update_state(media_type, is_dup=True)
            return
            

    # 2. Medyayı havuza doğrudan yükle (Tüm içerikler anında onaylanır)
    from aiogram.exceptions import TelegramRetryAfter
    import asyncio
    
    try:
        await asyncio.sleep(0.1) # Hızlı yükleme için süreyi düşürdük
        
        # Fetch topic thread_id
        async with db.acquire() as conn:
            thread_id = await conn.fetchval('SELECT thread_id FROM category_topics WHERE category = $1', category)
            
        # We must use send_photo if it was originally a document to prevent sending it as a document.
        if is_document:
            sent_msg = await message.bot.send_photo(
                chat_id=config.CONTENT_GROUP_ID,
                message_thread_id=thread_id,
                photo=file_id,
                caption=f"Kategori: {category}\nGönderen ID: <code>{user_id}</code>",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu()
            )
        else:
            sent_msg = await message.copy_to(
                chat_id=config.CONTENT_GROUP_ID,
                message_thread_id=thread_id,
                caption=f"Kategori: {category}\nGönderen ID: <code>{user_id}</code>",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu()
            )
    except TelegramRetryAfter as e:
        print(f"Telegram Limitine Takıldı! {e.retry_after} saniye bekleniyor...")
        await asyncio.sleep(e.retry_after + 1)
        if is_document:
            sent_msg = await message.bot.send_photo(
                chat_id=config.CONTENT_GROUP_ID,
                message_thread_id=thread_id,
                photo=file_id,
                caption=f"Kategori: {category}\nGönderen ID: <code>{user_id}</code>",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu()
            )
        else:
            sent_msg = await message.copy_to(
                chat_id=config.CONTENT_GROUP_ID,
                message_thread_id=thread_id,
                caption=f"Kategori: {category}\nGönderen ID: <code>{user_id}</code>",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu()
            )
    except Exception as e:
        if not group_id:
            await message.answer("Sistemsel bir hata oluştu.")
        print(f"Hata: {e}")
        return
    
    async with db.acquire() as conn:
        await conn.execute('''
            INSERT INTO media_hashes (file_hash, uploader_id, message_id, category, main_category, phash, media_type)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
        ''', file_hash, user_id, sent_msg.message_id, category, main_cat, phash_str, media_type)
        
        # Award tokens using fractional points
        photo_count = 1 if media_type == 'photo' else 0
        video_count = 1 if media_type == 'video' else 0
        p_earned, v_earned = await award_media_tokens(conn, user_id, main_cat, category, photo_count, video_count)
        
        # Update upload stats
        await conn.execute('''
            UPDATE users 
            SET uploads_today = CASE WHEN last_upload_date = $2 THEN uploads_today + 1 ELSE 1 END,
                last_upload_date = $2
            WHERE user_id = $1
        ''', user_id, current_date)
        
        # Save earned tokens in session state for finish_upload summary
        if p_earned > 0 or v_earned > 0:
            session_p = data.get("session_p", 0) + p_earned
            session_v = data.get("session_v", 0) + v_earned
            data["session_p"] = session_p
            data["session_v"] = session_v
            await state.update_data(session_p=session_p, session_v=session_v)
    
    await update_state(media_type)


# --- ADMİN ONAY İŞLEMLERİ (ÖN ONAY SİSTEMİ) ---
@router.callback_query(F.data.startswith("app_"))
async def approve_single(call: CallbackQuery, db: Pool):
    pending_id = int(call.data.split("_")[1])
    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT * FROM pending_media WHERE id = $1', pending_id)
        if not media:
            await call.answer("Bu içerik zaten işlenmiş!", show_alert=True)
            return
            
        try:
            from keyboards.inline import get_admin_delete_menu
            sent_msg = await call.bot.copy_message(
                chat_id=config.CONTENT_GROUP_ID,
                from_chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                caption=f"Kategori: {media['category']}\nGönderen ID: <code>{media['uploader_id']}</code>\n🛡️ Onaylandı",
                parse_mode="HTML",
                reply_markup=get_admin_delete_menu()
            )
            
            await conn.execute('''
                INSERT INTO media_hashes (file_hash, uploader_id, message_id, category, main_category, phash, media_type)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
            ''', media['file_hash'], media['uploader_id'], sent_msg.message_id, media['category'], media['main_category'], media['phash'], media['media_type'])
            
            main_cat = media['main_category']
            photo_count = 1 if media['media_type'] == 'photo' else 0
            video_count = 1 if media['media_type'] == 'video' else 0
            
            p_earned, v_earned = await award_media_tokens(conn, media['uploader_id'], main_cat, media['category'], photo_count, video_count)
            await conn.execute('UPDATE users SET trust_score = trust_score + 1 WHERE user_id = $1', media['uploader_id'])
            await conn.execute('DELETE FROM pending_media WHERE id = $1', pending_id)
            
            if p_earned > 0 or v_earned > 0:
                reward_text = []
                if p_earned > 0: reward_text.append(f"<b>{p_earned} Foto Jetonu</b>")
                if v_earned > 0: reward_text.append(f"<b>{v_earned} Video Jetonu</b>")
                try:
                    await call.bot.send_message(media['uploader_id'], f"🎉 <b>{media['category']}</b> kategorisine gönderdiğiniz içerik ONAYLANDI! +{' ve +'.join(reward_text)} kazandınız.", parse_mode="HTML")
                except: pass
            
            await call.message.edit_caption(caption=f"✅ İçerik ONAYLANDI ve havuza eklendi.\nGönderen: <code>{media['uploader_id']}</code>", parse_mode="HTML")
        except Exception as e:
            print(f"Onaylama hatasi: {e}")

@router.callback_query(F.data.startswith("rej_"))
async def reject_single(call: CallbackQuery, db: Pool):
    pending_id = int(call.data.split("_")[1])
    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT * FROM pending_media WHERE id = $1', pending_id)
        if not media:
            try: await call.message.delete()
            except: pass
            return
            
        await conn.execute('UPDATE users SET trust_score = trust_score - 1 WHERE user_id = $1', media['uploader_id'])
        await conn.execute('DELETE FROM pending_media WHERE id = $1', pending_id)
        
        try:
            await call.bot.send_message(media['uploader_id'], f"❌ <b>{media['category']}</b> kategorisine gönderdiğiniz içerik REDDEDİLDİ!", parse_mode="HTML")
        except: pass
        
        await call.message.edit_caption(caption=f"❌ İçerik REDDEDİLDİ.\nGönderen: <code>{media['uploader_id']}</code>", parse_mode="HTML")

@router.callback_query(F.data.startswith("appg_"))
async def approve_album(call: CallbackQuery, db: Pool):
    group_id = call.data.split("_")[1]
    async with db.acquire() as conn:
        medias = await conn.fetch('SELECT * FROM pending_media WHERE group_id = $1', group_id)
        if not medias:
            await call.answer("Bu albüm zaten işlenmiş!", show_alert=True)
            return
            
        uploader_id = medias[0]['uploader_id']
        category = medias[0]['category']
        count = len(medias)
        photo_count = sum(1 for m in medias if m['media_type'] == 'photo')
        video_count = sum(1 for m in medias if m['media_type'] == 'video')
        
        from keyboards.inline import get_admin_delete_menu
        for media in medias:
            try:
                if media['media_type'] == 'photo':
                    sent_msg = await call.bot.send_photo(chat_id=config.CONTENT_GROUP_ID, photo=media['file_id'], caption=f"Kategori: {category}\nGönderen ID: <code>{uploader_id}</code>\n🛡️ Albümden Onaylandı", parse_mode="HTML", reply_markup=get_admin_delete_menu())
                else:
                    sent_msg = await call.bot.send_video(chat_id=config.CONTENT_GROUP_ID, video=media['file_id'], caption=f"Kategori: {category}\nGönderen ID: <code>{uploader_id}</code>\n🛡️ Albümden Onaylandı", parse_mode="HTML", reply_markup=get_admin_delete_menu())
                    
                await conn.execute('INSERT INTO media_hashes (file_hash, uploader_id, message_id, category, main_category, phash, media_type) VALUES ($1, $2, $3, $4, $5, $6, $7)', media['file_hash'], uploader_id, sent_msg.message_id, category, media['main_category'], media['phash'], media['media_type'])
            except Exception as e:
                print(e)
                
        main_cat = medias[0]['main_category']
        p_earned, v_earned = await award_media_tokens(conn, uploader_id, main_cat, category, photo_count, video_count)
        
        await conn.execute('UPDATE users SET trust_score = trust_score + 1 WHERE user_id = $1', uploader_id)
        await conn.execute('DELETE FROM pending_media WHERE group_id = $1', group_id)
        
        if p_earned > 0 or v_earned > 0:
            reward_text = []
            if p_earned > 0: reward_text.append(f"<b>{p_earned} Foto Jetonu</b>")
            if v_earned > 0: reward_text.append(f"<b>{v_earned} Video Jetonu</b>")
            try:
                await call.bot.send_message(uploader_id, f"🎉 <b>{category}</b> kategorisine gönderdiğiniz ALBÜM ({count} medya) ONAYLANDI! +{' ve +'.join(reward_text)} kazandınız.", parse_mode="HTML")
            except: pass
        else:
            try:
                await call.bot.send_message(uploader_id, f"✅ <b>{category}</b> kategorisine gönderdiğiniz ALBÜM ({count} medya) ONAYLANDI! (Jeton oranını doldurduğunuzda hesabınıza eklenecektir)", parse_mode="HTML")
            except: pass
        
        await call.message.edit_text(text=f"✅ Albüm ONAYLANDI ve havuza eklendi ({count} medya).\nGönderen: <code>{uploader_id}</code>", parse_mode="HTML")

@router.callback_query(F.data.startswith("rejg_"))
async def reject_album(call: CallbackQuery, db: Pool):
    group_id = call.data.split("_")[1]
    async with db.acquire() as conn:
        medias = await conn.fetch('SELECT * FROM pending_media WHERE group_id = $1', group_id)
        if not medias:
            try: await call.message.delete()
            except: pass
            return
            
        uploader_id = medias[0]['uploader_id']
        category = medias[0]['category']
            
        await conn.execute('UPDATE users SET trust_score = trust_score - 1 WHERE user_id = $1', uploader_id)
        await conn.execute('DELETE FROM pending_media WHERE group_id = $1', group_id)
        
        try:
            await call.bot.send_message(uploader_id, f"❌ <b>{category}</b> kategorisine gönderdiğiniz ALBÜM REDDEDİLDİ!", parse_mode="HTML")
        except: pass
        
        await call.message.edit_text(text=f"❌ Albüm REDDEDİLDİ.\nGönderen: <code>{uploader_id}</code>", parse_mode="HTML")


# --- ŞİKAYET ET (REPORT) AŞAMA 1 ---
@router.callback_query(F.data.startswith("report_"))
async def start_report(call: CallbackQuery):
    reported_msg_id = int(call.data.split("_")[1])
    from keyboards.inline import get_report_reasons_menu
    await call.message.edit_caption(
        caption="⚠️ <b>Şikayet Sistemi Kuralları:</b>\n<i>Haklı şikayette harcadığınız jeton iade edilir.\nAncak asılsız şikayetlerde ceza olarak <b>1 jetonunuz kesilir</b> ve sistem uyarısı alırsınız!</i>\n\nLütfen bir sebep seçin:",
        reply_markup=get_report_reasons_menu(reported_msg_id),
        parse_mode="HTML"
    )

@router.callback_query(F.data.startswith("cancel_rep_"))
async def cancel_report(call: CallbackQuery):
    reported_msg_id = int(call.data.split("_")[2])
    from keyboards.inline import get_report_menu
    await call.message.edit_caption(caption="\u200b", reply_markup=get_report_menu(reported_msg_id))

# --- ŞİKAYET ET AŞAMA 2 (SEBEP SEÇİMİ) ---
@router.callback_query(F.data.startswith("rep_"))
async def handle_report_reason(call: CallbackQuery, db: Pool):
    data_parts = call.data.split("_")
    
    # report callback could be rep_pedo_123, rep_cat_123, rep_spam_123
    reason_code = data_parts[1]
    reported_msg_id = int(data_parts[2])
    
    if reason_code not in ["pedo", "cat", "spam"]:
        return # in case of other buttons like cancel_rep
        
    reason_texts = {
        "pedo": "🚨 Pedofili İçeriği",
        "cat": "❓ Kategori Alakasız",
        "spam": "🗑️ Saçma İçerik"
    }
    reason_text = reason_texts.get(reason_code)
    
    reporter_id = call.from_user.id
    
    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT uploader_id, category FROM media_hashes WHERE message_id = $1', reported_msg_id)
        
    if not media:
        await call.answer("Bu içerik zaten havuzdan silinmiş!", show_alert=True)
        await call.message.delete()
        return
        
    uploader_id = media['uploader_id']
    category = media['category']
    
    try:
        from keyboards.inline import get_admin_report_menu
        await call.bot.copy_message(
            chat_id=config.LOG_CHANNEL_ID,
            from_chat_id=config.CONTENT_GROUP_ID,
            message_id=reported_msg_id,
            caption=(
                f"🚨 <b>YENİ ŞİKAYET</b> 🚨\n\n"
                f"📂 <b>Kategori:</b> {category}\n"
                f"⚠️ <b>Sebep:</b> <b>{reason_text}</b>\n"
                f"👤 <b>Yükleyen:</b> <code>{uploader_id}</code>\n"
                f"🕵️‍♂️ <b>Şikayet Eden:</b> <code>{reporter_id}</code>\n\n"
                f"Lütfen aşağıdaki butonlardan aksiyon alın:"
            ),
            parse_mode="HTML",
            reply_markup=get_admin_report_menu(reported_msg_id, reason_code)
        )
    except Exception as e:
        print(f"Log kanalına gönderilemedi: {e}")
    
    await call.answer("Şikayetiniz alındı! İçerik ekranınızdan siliniyor...", show_alert=True)
    try:
        await call.message.delete()
    except:
        await call.message.edit_caption(caption="✅ Şikayetiniz incelemeye alındı.", reply_markup=None)

# --- MODERATÖR AKSİYONLARI ---
@router.callback_query(F.data.startswith("admrep_"))
async def mod_process_report(call: CallbackQuery, db: Pool):
    data_parts = call.data.split("_")
    action = data_parts[1] # "ok" or "no"
    message_id = int(data_parts[2])
    reason_code = data_parts[3]
    
    # Retrieve user IDs from the caption
    caption = call.message.caption
    uploader_id = None
    reporter_id = None
    
    import re
    u_match = re.search(r"Yükleyen:\s+(\d+)", caption)
    r_match = re.search(r"Şikayet Eden:\s+(\d+)", caption)
    
    if u_match: uploader_id = int(u_match.group(1))
    if r_match: reporter_id = int(r_match.group(1))
    
    if not uploader_id or not reporter_id:
        return await call.answer("Kullanıcı kimlikleri bulunamadı!")
        
    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT media_type, main_category FROM media_hashes WHERE message_id = $1', message_id)
        if not media and action != "no":
            return await call.answer("İçerik havuzda yok!", show_alert=True)
            
        token_col = f"{media['main_category']}_photo_tokens" if media and media['media_type'] == "photo" else f"{media['main_category']}_video_tokens" if media else "nsfw_photo_tokens"
        cost = 1 if media and media['media_type'] == "photo" else 2 if media else 1
            
        if action == "del":
            await conn.execute(f'UPDATE users SET {token_col} = {token_col} + $2 WHERE user_id = $1', reporter_id, cost)
            await conn.execute(f'UPDATE users SET {token_col} = COALESCE({token_col}, 0) - 1 WHERE user_id = $1', uploader_id)
            await conn.execute('DELETE FROM media_hashes WHERE message_id = $1', message_id)
            try: await call.bot.delete_message(chat_id=config.CONTENT_GROUP_ID, message_id=message_id)
            except: pass
            
            try: await call.bot.send_message(reporter_id, f"✅ <b>Şikayetiniz Sonuçlandı:</b>\nŞikayet ettiğiniz içerik genel kurallara aykırı (çöp/spam) bulunduğu için sistemden tamamen silindi ve harcadığınız jeton iade edildi.", parse_mode="HTML")
            except: pass
            
            await call.message.edit_caption(caption=f"{caption}\n\n✅ <b>SONUÇ:</b> İçerik havuzdan tamamen silindi. Yükleyenden gizlice jeton kesildi, şikayetçiye jetonu iade edildi.", parse_mode="HTML")
            return
            
        if reason_code == "pedo":
            if action == "ok":
                # Uploader SÜRESİZ BAN, Reporter Jeton İade
                await conn.execute('UPDATE users SET is_banned = TRUE WHERE user_id = $1', uploader_id)
                await conn.execute(f'UPDATE users SET {token_col} = {token_col} + $2 WHERE user_id = $1', reporter_id, cost)
                await conn.execute('DELETE FROM media_hashes WHERE message_id = $1', message_id)
                try: await call.bot.delete_message(chat_id=config.CONTENT_GROUP_ID, message_id=message_id)
                except: pass
                try: await call.bot.send_message(uploader_id, "🚨 <b>HESABINIZ YASAKLANDI!</b>\nÇocuk istismarı/Pedofili içeriği paylaştığınız için sistemden kalıcı olarak uzaklaştırıldınız.", parse_mode="HTML")
                except: pass
                try: await call.bot.send_message(reporter_id, "✅ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Pedofili' şikayeti haklı bulundu. Kullanıcı sistemden kalıcı olarak banlandı ve harcadığınız jeton iade edildi. Topluluğumuzu temiz tuttuğunuz için teşekkürler!", parse_mode="HTML")
                except: pass
                await call.message.edit_caption(caption=f"{caption}\n\n✅ <b>SONUÇ:</b> Şikayet onaylandı, içerik silindi, yükleyen banlandı, jeton iade edildi.", parse_mode="HTML")
            else:
                # Yanlış: Reporter'dan 2 Jeton ceza kesilir, uyarı verilmez
                await conn.execute(f'UPDATE users SET {token_col} = {token_col} - 2 WHERE user_id = $1', reporter_id)
                try: await call.bot.send_message(reporter_id, "❌ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Pedofili' şikayeti <b>ASILSIZ</b> bulundu. Ağır bir kuralı asılsız yere kullandığınız için hesabınızdan 2 ceza jetonu kesildi.", parse_mode="HTML")
                except: pass
                await call.message.edit_caption(caption=f"{caption}\n\n❌ <b>SONUÇ:</b> Şikayet reddedildi, şikayetçiye 2 jeton ceza verildi.", parse_mode="HTML")
                
        elif reason_code == "cat":
            if action == "ok":
                # Önüne kategori listesi çıkar
                from keyboards.inline import get_admin_report_category_menu
                await call.message.edit_reply_markup(reply_markup=get_admin_report_category_menu(message_id))
                return
            else:
                # Yanlış: Uyarı kaldırıldı, sadece jetonu yanar
                try: await call.bot.send_message(reporter_id, "❌ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Alakasız Kategori' şikayeti <b>ASILSIZ</b> bulundu. Şikayet için harcadığınız jeton yandı.", parse_mode="HTML")
                except: pass
                await call.message.edit_caption(caption=f"{caption}\n\n❌ <b>SONUÇ:</b> Şikayet reddedildi (Şikayetçinin jetonu yandı).", parse_mode="HTML")

        elif reason_code == "spam":
            if action == "ok":
                # Gönderi silinir, Uploader'a 1 Uyarı eklenir. Reporter'a Jeton İade.
                await conn.execute('UPDATE users SET warnings = warnings + 1 WHERE user_id = $1', uploader_id)
                await conn.execute(f'UPDATE users SET {token_col} = {token_col} + $2 WHERE user_id = $1', reporter_id, cost)
                await conn.execute('DELETE FROM media_hashes WHERE message_id = $1', message_id)
                try: await call.bot.delete_message(chat_id=config.CONTENT_GROUP_ID, message_id=message_id)
                except: pass
                try: await call.bot.send_message(uploader_id, "⚠️ <b>UYARI!</b>\nYüklediğiniz bir içerik 'Saçma/Kalitesiz' bulunduğu için silindi ve sicilinize 1 uyarı işlendi.", parse_mode="HTML")
                except: pass
                try: await call.bot.send_message(reporter_id, "✅ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Saçma İçerik' şikayeti haklı bulundu. İçerik silindi, yükleyene uyarı verildi ve jetonunuz iade edildi.", parse_mode="HTML")
                except: pass
                await call.message.edit_caption(caption=f"{caption}\n\n✅ <b>SONUÇ:</b> Şikayet onaylandı, içerik silindi, yükleyene uyarı, şikayetçiye jeton iade.", parse_mode="HTML")
            else:
                # Yanlış: Uyarı kaldırıldı, sadece jetonu yanar
                try: await call.bot.send_message(reporter_id, "❌ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Saçma İçerik' şikayeti <b>ASILSIZ</b> bulundu. Şikayet için harcadığınız jeton yandı.", parse_mode="HTML")
                except: pass
                await call.message.edit_caption(caption=f"{caption}\n\n❌ <b>SONUÇ:</b> Şikayet reddedildi (Şikayetçinin jetonu yandı).", parse_mode="HTML")

        # Check for bans on 3 warnings (for uploader or reporter)
        for u_id in [uploader_id, reporter_id]:
            warns = await conn.fetchval('SELECT warnings FROM users WHERE user_id = $1', u_id)
            if warns and warns >= 3:
                await conn.execute('UPDATE users SET is_banned = TRUE WHERE user_id = $1', u_id)
                try: await call.bot.send_message(u_id, "🚨 <b>HESABINIZ YASAKLANDI!</b>\n3 uyarı sınırına ulaştığınız için sistemden uzaklaştırıldınız.", parse_mode="HTML")
                except: pass
                
@router.callback_query(F.data.startswith("admcat_"))
async def mod_category_change(call: CallbackQuery, db: Pool):
    data_parts = call.data.split("_")
    message_id = int(data_parts[1])
    new_cat = data_parts[2]
    
    caption = call.message.caption
    uploader_id = None
    reporter_id = None
    import re
    u_match = re.search(r"Yükleyen:\s+(\d+)", caption)
    r_match = re.search(r"Şikayet Eden:\s+(\d+)", caption)
    if u_match: uploader_id = int(u_match.group(1))
    if r_match: reporter_id = int(r_match.group(1))
    
    if not uploader_id or not reporter_id:
        return await call.answer("Kullanıcı kimlikleri bulunamadı!")
        
    async with db.acquire() as conn:
        await conn.execute('UPDATE media_hashes SET category = $1 WHERE message_id = $2', new_cat, message_id)
        media = await conn.fetchrow('SELECT media_type, main_category FROM media_hashes WHERE message_id = $1', message_id)
        if media:
            main_cat = media['main_category']
            token_col = f"{main_cat}_photo_tokens" if media['media_type'] == "photo" else f"{main_cat}_video_tokens"
            cost = 1 if media['media_type'] == "photo" else 2
            
            # Reporter'a Jeton İade
            await conn.execute(f'UPDATE users SET {token_col} = {token_col} + $2 WHERE user_id = $1', reporter_id, cost)
            
            # Send notifications
            try: await call.bot.send_message(reporter_id, f"✅ <b>Şikayetiniz Sonuçlandı:</b>\nYaptığınız 'Alakasız Kategori' şikayeti haklı bulundu. İçeriğin kategorisi <b>{new_cat}</b> olarak düzeltildi ve jetonunuz iade edildi.", parse_mode="HTML")
            except: pass
            
            try: await call.bot.send_message(uploader_id, f"ℹ️ <b>BİLGİLENDİRME:</b>\nYüklediğiniz bir içerik yanlış kategoride olduğu için yöneticiler tarafından <b>{new_cat}</b> kategorisine taşındı. Lütfen içeriklerinizi doğru kategoriye yüklemeye dikkat edin.", parse_mode="HTML")
            except: pass
                
    try:
        from keyboards.inline import get_admin_delete_menu
        await call.bot.edit_message_caption(
            chat_id=config.CONTENT_GROUP_ID,
            message_id=message_id,
            caption=f"Kategori: {new_cat}\nGönderen ID: <code>{uploader_id}</code>",
            parse_mode="HTML",
            reply_markup=get_admin_delete_menu()
        )
    except: pass
    
    await call.message.edit_caption(caption=f"{caption}\n\n✅ <b>SONUÇ:</b> Şikayet onaylandı, kategori <b>{new_cat}</b> yapıldı. Yükleyici bilgilendirildi, şikayetçiye jeton iade.", parse_mode="HTML")

# --- ADMİN: HAVUZDAN VE DB'DEN SİLME ---
@router.callback_query(F.data == "admin_delete_media")
async def admin_delete_media(call: CallbackQuery, db: Pool):
    message_id = call.message.message_id
    
    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT uploader_id, media_type, main_category FROM media_hashes WHERE message_id = $1', message_id)
        if media:
            uploader_id = media['uploader_id']
            media_type = media['media_type'] or "photo"
            main_cat = media['main_category'] or "nsfw"
            
            token_col = f"{main_cat}_{media_type}_tokens"
            
            # Arka planda jetonu kes
            await conn.execute(f'UPDATE users SET {token_col} = COALESCE({token_col}, 0) - 1 WHERE user_id = $1', uploader_id)
            
        await conn.execute('DELETE FROM media_hashes WHERE message_id = $1', message_id)
        
    try:
        await call.message.delete()
    except:
        pass 
    
    await call.answer("✅ Medya silindi ve arka planda yükleyenden 1 jeton kesildi!", show_alert=True)
