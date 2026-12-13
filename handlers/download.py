from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder
from asyncpg import Pool
from datetime import datetime
import config
from background_jobs import enqueue
from delivery_limits import delivery_slot
import asyncio
import logging

from keyboards.inline import get_sub_categories_menu, get_download_type_menu, get_report_menu, get_main_menu
from states import DownloadState
from utils import get_home_text

logger = logging.getLogger(__name__)

router = Router()

@router.callback_query(F.data.in_(["menu_download", "menu_dl"]))
async def start_download(call: CallbackQuery, state: FSMContext, db: Pool):
    main_cat = "nsfw"
    counts = {}
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT is_banned, warnings, nsfw_photo_tokens, nsfw_video_tokens FROM users WHERE user_id = $1', call.from_user.id)
        if call.from_user.id != config.ADMIN_ID and user and user['is_banned']:
            await call.answer("❌ Hesabınız kural ihlali nedeniyle yasaklanmıştır!", show_alert=True)
            return

        rows = await conn.fetch('''
            SELECT category, COUNT(*) FROM media_hashes
            WHERE uploader_id != $1
            AND is_available = TRUE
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

    try:
        await call.message.edit_text(
            f"📂 Seçilen Kategori: <b>{category}</b>\n\n"
            "İçerik almak için türü seçin:\n\n"
            "💡 <b>Bilgi:</b> Alacağınız her 1 içerik 1 Jeton harcar (1 Fotoğraf = 1 Foto Jetonu, 1 Video = 1 Video Jetonu).",
            reply_markup=get_download_type_menu(category),
            parse_mode="HTML"
        )
    except TelegramBadRequest:
        pass
    await call.answer()

@router.callback_query(F.data.startswith("dltype_"))
async def select_download_type(call: CallbackQuery, state: FSMContext, db: Pool):
    parts = call.data.split("_")
    category = parts[1]
    dl_type = parts[2] # photo or video

    data = await state.get_data()
    main_cat = data.get("main_category", "nsfw")
    type_tr = "Fotoğraf" if dl_type == "photo" else "Video"

    async with db.acquire() as conn:
        user = await conn.fetchrow(f'SELECT {main_cat}_{dl_type}_tokens, vip_until, free_pulls_today, vip_started_at, last_free_pull_day, last_free_pull_date FROM users WHERE user_id = $1', call.from_user.id)
        if not user: return

        token_col = f'{main_cat}_{dl_type}_tokens'
        tokens = user[token_col] or 0
        now = datetime.now()
        is_vip = bool(user['vip_until'] and user['vip_until'] > now)

        current_vip_day = -1
        if is_vip and user['vip_started_at']:
            current_vip_day = int((now - user['vip_started_at']).total_seconds() / 86400)

        free_date = user['last_free_pull_date']
        is_free_today = (user['last_free_pull_day'] == current_vip_day) and (free_date is not None and user['vip_started_at'] and free_date >= user['vip_started_at'].date())
        used_free = user['free_pulls_today'] if is_free_today else 0
        available_free = max(0, 10 - used_free) if is_vip else 0

        if available_free == 0 and tokens < 1:
            await call.answer(f"❌ Yeterli {type_tr} Jetonun veya bedava hakkın yok!", show_alert=True)
            return

    await state.update_data(dl_type=dl_type)
    await state.set_state(DownloadState.waiting_for_amount)

    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="1", callback_data="dlamount_1"))
    builder.add(InlineKeyboardButton(text="3", callback_data="dlamount_3"))
    builder.add(InlineKeyboardButton(text="5", callback_data="dlamount_5"))
    builder.add(InlineKeyboardButton(text="10", callback_data="dlamount_10"))
    builder.adjust(4)
    builder.row(InlineKeyboardButton(text="🔙 İptal", callback_data="menu_download"))

    try:
        msg_text = f"📥 <b>İçerik Al</b>\n"
        if is_vip:
            msg_text += f"👑 VIP Bedava Takas Hakkın: <b>{available_free}/10 adet</b>\n"
        msg_text += (
            f"🪙 Mevcut Jetonun: <b>{tokens} {type_tr} Jetonu</b>\n\n"
            f"📂 Kategori: <b>{category}</b>\n"
            f"🎥 Tür: <b>{type_tr}</b>\n\n"
            f"Lütfen kaç adet içerik çekmek istediğini seç (veya sohbete sayıyla yaz):"
        )
        await call.message.edit_text(
            msg_text,
            reply_markup=builder.as_markup(),
            parse_mode="HTML"
        )
    except Exception:
        pass
    await call.answer()

async def execute_bulk_download(message_or_call, user_id: int, amount: int, category: str, dl_type: str, main_cat: str, db: Pool, state: FSMContext, bot):
    async with delivery_slot():
        return await _execute_bulk_download(message_or_call, user_id, amount, category, dl_type, main_cat, db, state, bot)

async def _execute_bulk_download(message_or_call, user_id: int, amount: int, category: str, dl_type: str, main_cat: str, db: Pool, state: FSMContext, bot):
    if main_cat not in ('nsfw', 'normal') or dl_type not in ('photo', 'video') or not isinstance(amount, int) or amount < 1 or amount > 50:
        if isinstance(message_or_call, CallbackQuery):
            await message_or_call.message.answer("Geçersiz içerik isteği; menüden yeniden deneyin.")
        else:
            await message_or_call.answer("Geçersiz içerik isteği; menüden yeniden deneyin.")
        return
    type_tr = "Fotoğraf" if dl_type == "photo" else "Video"
    cost_per_item = 1

    async with db.acquire() as conn:
        async with conn.transaction():
            user = await conn.fetchrow(f'SELECT {main_cat}_photo_tokens, {main_cat}_video_tokens, vip_until, free_pulls_today, vip_started_at, last_free_pull_day, last_free_pull_date, is_mod FROM users WHERE user_id = $1 FOR UPDATE', user_id)
            if not user: return

            token_col = f'{main_cat}_{dl_type}_tokens'
            tokens = user[token_col] or 0
            is_mod = user['is_mod']

            now = datetime.now()
            is_vip = bool(user['vip_until'] and user['vip_until'] > now)
            can_save_content = True if is_vip else False

            current_vip_day = -1
            if is_vip and user['vip_started_at']:
                current_vip_day = int((now - user['vip_started_at']).total_seconds() / 86400)

            free_date = user['last_free_pull_date']
            is_free_today = (user['last_free_pull_day'] == current_vip_day) and (free_date is not None and user['vip_started_at'] and free_date >= user['vip_started_at'].date())
            used_free = user['free_pulls_today'] if is_free_today else 0
            available_free = max(0, 10 - used_free) if is_vip else 0

            # Alınabilecek adet hesaplaması (önce bedava haklar, sonra jetonlar)
            free_can_use = min(amount, available_free)
            tokens_can_use = min(amount - free_can_use, tokens // cost_per_item)
            affordable_amount = free_can_use + tokens_can_use

            if affordable_amount == 0:
                msg = f"❌ Yeterli {type_tr} Jetonun veya VIP bedava hakkın yok! En az 1 jetona ihtiyacın var."
                if isinstance(message_or_call, CallbackQuery):
                    await message_or_call.message.answer(msg)
                else:
                    await message_or_call.answer(msg)
                return

            if affordable_amount < amount:
                msg = f"⚠️ Jetonun/Bedava hakkın sadece {affordable_amount} adet almaya yetti. {affordable_amount} adet gönderiliyor..."
                if isinstance(message_or_call, CallbackQuery):
                    await message_or_call.message.answer(msg)
                else:
                    await message_or_call.answer(msg)

            medias = await conn.fetch(f'''
                SELECT id, message_id FROM media_hashes
                WHERE category = $1 AND media_type = $2 AND main_category = $4 AND is_available = TRUE
                AND uploader_id != $3
                AND message_id NOT IN (SELECT message_id FROM user_seen_media WHERE user_id = $3)
                ORDER BY RANDOM() LIMIT $5 FOR SHARE
            ''', category, dl_type, user_id, main_cat, affordable_amount)

            if not medias:
                await conn.execute('''INSERT INTO category_stockouts(user_id,main_category,category,media_type)
                    VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING''',user_id,main_cat,category,dl_type)
                msg = f"Maalesef {category} kategorisinde şu an senin için uygun (daha önce görmediğin) yeni bir {type_tr.lower()} kalmadı!"
                if isinstance(message_or_call, CallbackQuery):
                    await message_or_call.message.answer(msg)
                else:
                    await message_or_call.answer(msg)
                return

            actual_fetched = len(medias)
            if actual_fetched < affordable_amount:
                msg = f"⚠️ Bu kategoride sadece {actual_fetched} adet yeni içerik bulundu."
                if isinstance(message_or_call, CallbackQuery):
                    await message_or_call.message.answer(msg)
                else:
                    await message_or_call.answer(msg)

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
                except Exception as e:
                    logger.error("Download copy error: %s", e)
                    continue
                sent_count += 1
                await conn.execute('INSERT INTO user_seen_media (user_id, message_id) VALUES ($1, $2) ON CONFLICT DO NOTHING', user_id, m['message_id'])
                await asyncio.sleep(0.3)

            actual_free_used = min(sent_count, available_free)
            actual_tokens_used = sent_count - actual_free_used
            total_token_cost = actual_tokens_used * cost_per_item

            if actual_free_used > 0:
                vip_start_d = user['vip_started_at'].date() if user['vip_started_at'] else now.date()
                await conn.execute('''
                    UPDATE users
                    SET free_pulls_today = CASE
                            WHEN last_free_pull_day = $2 AND (last_free_pull_date IS NOT NULL AND last_free_pull_date >= $4)
                            THEN free_pulls_today + $3
                            ELSE $3
                        END,
                        last_free_pull_day = $2,
                        last_free_pull_date = CURRENT_DATE
                    WHERE user_id = $1
                ''', user_id, current_vip_day, actual_free_used, vip_start_d)

            if total_token_cost > 0:
                await conn.execute(f'UPDATE users SET {token_col} = {token_col} - $2 WHERE user_id = $1', user_id, total_token_cost)
                t_type = "SPEND_PHOTO" if dl_type == "photo" else "SPEND_VIDEO"
                await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', user_id, t_type, total_token_cost, f'{category} kategorisinden içerik çekimi ({actual_tokens_used} adet)')

        # Güncel bakiyeleri çek
        updated_user = await conn.fetchrow('SELECT nsfw_photo_tokens, nsfw_video_tokens FROM users WHERE user_id = $1', user_id)
        rem_photo = updated_user['nsfw_photo_tokens'] or 0
        rem_video = updated_user['nsfw_video_tokens'] or 0

    await state.clear()

    if isinstance(message_or_call, CallbackQuery):
        try:
            await message_or_call.message.delete()
        except Exception:
            pass

    info_text = f"✅ <b>{sent_count} adet {type_tr}</b> teslim edildi!\n\n"
    if is_vip:
        new_rem_free = max(0, available_free - actual_free_used)
        info_text += f"👑 <b>Kalan VIP Bedava Hak:</b> {new_rem_free}/10\n"
    info_text += f"🪙 <b>Kalan Jetonların:</b> {rem_photo} Fotoğraf | {rem_video} Video"
    if total_token_cost > 0:
        info_text += f"\n💸 Harcanan: <b>{total_token_cost} Jeton</b>"

    if not can_save_content:
        info_text += f"\n\n<i>ℹ️ İçerikleri galerine kaydetmek ve iletmek ister misin? Mağazadan VIP alarak kısıtlamaları kaldırabilirsin!</i>"

    bot_info = await bot.get_me()
    try:
        profile = await get_home_text(user_id, db)
        await bot.send_message(user_id, info_text + "\n\n" + profile, reply_markup=get_main_menu(user_id, bot_info.username), parse_mode="HTML")
    except Exception:
        pass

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

# --- MEDYA BEĞENİ / BEĞENMEME (LIKE / DISLIKE) SİSTEMİ ---
@router.callback_query(F.data.startswith("like_"))
async def handle_media_like(call: CallbackQuery, db: Pool):
    try:
        message_id = int(call.data.split("_")[1])
    except Exception:
        return await call.answer("Hata oluştu.")

    user_id = call.from_user.id

    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT id, uploader_id, category, media_type, likes, rewarded_likes FROM media_hashes WHERE message_id = $1', message_id)
        if not media:
            return await call.answer("Bu içerik artık mevcut değil.", show_alert=True)

        uploader_id = media['uploader_id']
        current_likes = media['likes'] or 0
        rewarded_likes = media['rewarded_likes'] or 0

        existing_vote = await conn.fetchval('SELECT reaction_type FROM media_reactions WHERE user_id = $1 AND message_id = $2', user_id, message_id)

        if existing_vote == 'like':
            return await call.answer("Bu içeriği zaten beğendiniz! 👍")

        if existing_vote == 'dislike':
            await conn.execute('UPDATE media_reactions SET reaction_type = $1 WHERE user_id = $2 AND message_id = $3', 'like', user_id, message_id)
            updated = await conn.fetchrow('''
                UPDATE media_hashes
                SET likes = likes + 1,
                    dislikes = GREATEST(0, dislikes - 1)
                WHERE message_id = $1
                RETURNING likes, rewarded_likes
            ''', message_id)
        else:
            await conn.execute('INSERT INTO media_reactions (user_id, message_id, reaction_type) VALUES ($1, $2, $3)', user_id, message_id, 'like')
            updated = await conn.fetchrow('''
                UPDATE media_hashes
                SET likes = likes + 1
                WHERE message_id = $1
                RETURNING likes, rewarded_likes
            ''', message_id)

        new_likes = updated['likes'] if updated else (current_likes + 1)
        prev_rewarded = updated['rewarded_likes'] if updated else rewarded_likes

        # Her 10 likede yükleyiciye 1 foto + 2 video jetonu ver
        if new_likes >= 10 and (new_likes // 10) > (prev_rewarded // 10):
            await conn.execute('UPDATE media_hashes SET rewarded_likes = $1 WHERE message_id = $2', new_likes, message_id)
            if uploader_id and uploader_id != user_id:
                await conn.execute('''
                    UPDATE users
                    SET nsfw_photo_tokens = COALESCE(nsfw_photo_tokens, 0) + 1,
                        nsfw_video_tokens = COALESCE(nsfw_video_tokens, 0) + 2
                    WHERE user_id = $1
                ''', uploader_id)
                await conn.execute('INSERT INTO transaction_logs (user_id, action_type, amount, description) VALUES ($1, $2, $3, $4)', uploader_id, 'EARN_REWARD', 3, f'{message_id} ID içerik {new_likes} beğeni ödülü')
                try:
                    await call.bot.send_message(
                        uploader_id,
                        f"🎉 <b>Tebrikler!</b> Yüklediğin bir içerik <b>{new_likes} beğeniye (Like)</b> ulaştı!\n\n"
                        f"🎁 Hesabına <b>+1 Fotoğraf</b> ve <b>+2 Video</b> jetonu eklendi!",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass

    await call.answer("Beğendiniz! 👍")

@router.callback_query(F.data.startswith("dislike_"))
async def handle_media_dislike(call: CallbackQuery, db: Pool):
    try:
        message_id = int(call.data.split("_")[1])
    except Exception:
        return await call.answer("Hata oluştu.")

    user_id = call.from_user.id

    async with db.acquire() as conn:
        media = await conn.fetchrow('SELECT id, uploader_id, category, media_type, dislikes FROM media_hashes WHERE message_id = $1', message_id)
        if not media:
            return await call.answer("Bu içerik artık mevcut değil.", show_alert=True)

        uploader_id = media['uploader_id']
        category = media['category']
        media_type = media['media_type']

        existing_vote = await conn.fetchval('SELECT reaction_type FROM media_reactions WHERE user_id = $1 AND message_id = $2', user_id, message_id)

        if existing_vote == 'dislike':
            return await call.answer("Bu içeriği zaten beğenmediniz! 👎")

        if existing_vote == 'like':
            await conn.execute('UPDATE media_reactions SET reaction_type = $1 WHERE user_id = $2 AND message_id = $3', 'dislike', user_id, message_id)
            updated = await conn.fetchrow('''
                UPDATE media_hashes
                SET dislikes = dislikes + 1,
                    likes = GREATEST(0, likes - 1)
                WHERE message_id = $1
                RETURNING dislikes
            ''', message_id)
        else:
            await conn.execute('INSERT INTO media_reactions (user_id, message_id, reaction_type) VALUES ($1, $2, $3)', user_id, message_id, 'dislike')
            updated = await conn.fetchrow('''
                UPDATE media_hashes
                SET dislikes = dislikes + 1
                WHERE message_id = $1
                RETURNING dislikes
            ''', message_id)

        new_dislikes = updated['dislikes'] if updated else 1

        # 10 dislike kontrolü
        if new_dislikes >= 10:
            # DB'den sil: artık indirmelerde çekilemez
            await conn.execute("WITH removed AS (DELETE FROM media_hashes WHERE message_id = $1 RETURNING file_hash) INSERT INTO blocked_media_hashes (file_hash, reason) SELECT file_hash, 'removed' FROM removed ON CONFLICT DO NOTHING", message_id)
            await enqueue(conn, f'delete:{message_id}', 'delete_archive', {'message_id': message_id})

            # Log kanalına bildirim gönder
            try:
                type_tr = "Fotoğraf" if media_type == "photo" else "Video"
                await call.bot.send_message(
                    config.LOG_CHANNEL_ID,
                    f"🚨 <b>İÇERİK YAYINDAN KALDIRILDI!</b>\n\n"
                    f"Bu içerik <b>10 Dislike (Beğenmeme)</b> aldığı için sistemden silindi ve artık kullanıcılara gönderilmeyecek.\n\n"
                    f"🆔 <b>Mesaj ID:</b> <code>{message_id}</code>\n"
                    f"📂 <b>Kategori:</b> {category}\n"
                    f"🎥 <b>Tür:</b> {type_tr}\n"
                    f"👤 <b>Yükleyen ID:</b> <code>{uploader_id}</code>",
                    parse_mode="HTML"
                )
            except Exception as e:
                logger.error(f"Dislike log send error: {e}")

    await call.answer("Görüşünüz kaydedildi! 👎")

