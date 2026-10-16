from aiogram import Router, F
from aiogram.types import CallbackQuery, PreCheckoutQuery, Message, LabeledPrice
from asyncpg import Pool
import config
from datetime import datetime, timedelta

from keyboards.inline import get_store_main_menu, get_store_tokens_menu, get_store_packages_menu, get_store_vip_menu, get_store_spins_menu

router = Router()

@router.callback_query(F.data == "store_main")
async def store_main(call: CallbackQuery):
    await call.message.edit_text("💳 <b>Mağaza</b>\n\nLütfen satın almak istediğiniz paketi seçin:", reply_markup=get_store_main_menu(), parse_mode="HTML")

@router.callback_query(F.data == "store_tokens")
async def store_tokens(call: CallbackQuery):
    main_cat = "nsfw"
    await call.message.edit_text("🪙 <b>Jeton Satın Al</b>\n\nHangi tür jeton almak istiyorsunuz?", reply_markup=get_store_tokens_menu(main_cat), parse_mode="HTML")

@router.callback_query(F.data == "store_spins")
async def store_spins(call: CallbackQuery):
    await call.message.edit_text(
        "🎰 <b>Şans Çarkı (Jackpot) Çevirme Hakları</b>\n\n"
        "Şansınızı deneyerek büyük ödüller, jetonlar ve VIP kazanabileceğiniz avantajlı paketler:\n\n"
        "İstediğiniz paketi seçerek Yıldız ile anında satın alabilirsiniz:",
        reply_markup=get_store_spins_menu(),
        parse_mode="HTML"
    )

@router.callback_query(F.data.startswith("buy_spin_"))
async def buy_spin_invoice(call: CallbackQuery):
    parts = call.data.split("_")
    amount = int(parts[2])
    price_stars = int(parts[3])
    
    title = f"{amount} Adet Çevirme Hakkı"
    description = f"Slot makinesinde şansınızı denemeniz için {amount} adet çevirme hakkı."
    payload = f"spin_{amount}"
    
    await call.bot.send_invoice(
        chat_id=call.message.chat.id,
        title=title,
        description=description,
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=title, amount=price_stars)]
    )
    await call.answer()

@router.callback_query(F.data.startswith("store_photo_"))
async def store_photo(call: CallbackQuery):
    main_cat = call.data.split("_")[2]
    await call.message.edit_text("🖼️ <b>Fotoğraf Jetonu Paketleri</b>", reply_markup=get_store_packages_menu("photo", main_cat), parse_mode="HTML")

@router.callback_query(F.data.startswith("store_video_"))
async def store_video(call: CallbackQuery):
    main_cat = call.data.split("_")[2]
    await call.message.edit_text("🎥 <b>Video Jetonu Paketleri</b>", reply_markup=get_store_packages_menu("video", main_cat), parse_mode="HTML")

@router.callback_query(F.data == "store_vip")
async def store_vip(call: CallbackQuery):
    await call.message.edit_text(
        "👑 <b>VIP Satın Al</b>\n\n"
        "💎 <b>VIP Üyelik Avantajları:</b>\n"
        "• VIP özel arşivindeki her kategoriden günde <b>3 Fotoğraf ve 3 Video</b> çekme hakkı\n"
        "• Normal takas kategorilerinden günde <b>10 adet Bedava İçerik</b> alma hakkı\n"
        "• Çektiğiniz TÜM içerikleri galeriye kaydetme ve iletme özgürlüğü\n"
        "• Günlük 100 içerik yükleme limiti\n\n"
        "<i>(Tüm haklar VIP satın alma saatinden itibaren her 24 saatte bir yenilenir.)</i>",
        reply_markup=get_store_vip_menu(),
        parse_mode="HTML"
    )

@router.callback_query(F.data == "buy_vip_from_media")
async def buy_vip_from_media(call: CallbackQuery):
    await call.message.answer(
        "👑 <b>VIP Satın Al</b>\n\n"
        "💎 <b>VIP Üyelik Avantajları:</b>\n"
        "• VIP özel arşivindeki her kategoriden günde <b>3 Fotoğraf ve 3 Video</b> çekme hakkı\n"
        "• Normal takas kategorilerinden günde <b>10 adet Bedava İçerik</b> alma hakkı\n"
        "• Çektiğiniz TÜM içerikleri galeriye kaydetme ve iletme özgürlüğü\n"
        "• Günlük 100 içerik yükleme limiti\n\n"
        "<i>(Tüm haklar VIP satın alma saatinden itibaren her 24 saatte bir yenilenir.)</i>",
        reply_markup=get_store_vip_menu(),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("buy_token_"))
async def buy_token_invoice(call: CallbackQuery):
    parts = call.data.split("_")
    main_cat = parts[2]
    media_type = parts[3]
    amount = int(parts[4])
    price_stars = int(parts[5])
    
    title = f"{amount} Fotoğraf Jetonu" if media_type == "photo" else f"{amount} Video Jetonu"
    description = f"Bot içerisinde kullanabileceğiniz {amount} adet jeton."
    payload = f"token_{main_cat}_{media_type}_{amount}"
    
    await call.bot.send_invoice(
        chat_id=call.message.chat.id,
        title=title,
        description=description,
        payload=payload,
        provider_token="", # Stars için boş bırakılır
        currency="XTR",
        prices=[LabeledPrice(label=title, amount=price_stars)]
    )
    await call.answer()

@router.callback_query(F.data.startswith("buy_vip_"))
async def buy_vip_invoice(call: CallbackQuery):
    parts = call.data.split("_")
    days = int(parts[2])
    price_stars = int(parts[3])
    
    title = f"{days} Günlük VIP"
    description = f"VIP özel arşivi (kategori başı 3 foto + 3 video) ve günde 10 bedava takas hakkı sağlayan {days} günlük VIP üyelik."
    payload = f"vip_{days}"
    
    await call.bot.send_invoice(
        chat_id=call.message.chat.id,
        title=title,
        description=description,
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=title, amount=price_stars)]
    )
    await call.answer()

@router.pre_checkout_query()
async def on_pre_checkout_query(pre_checkout_query: PreCheckoutQuery):
    await pre_checkout_query.answer(ok=True)

@router.message(F.successful_payment)
async def on_successful_payment(message: Message, db: Pool):
    payload = message.successful_payment.invoice_payload
    user_id = message.from_user.id
    
    async with db.acquire() as conn:
        if payload.startswith("token_"):
            parts = payload.split("_")
            main_cat = parts[1]
            media_type = parts[2]
            amount = int(parts[3])
            
            token_col = f"{main_cat}_photo_tokens" if media_type == "photo" else f"{main_cat}_video_tokens"
            await conn.execute(f'UPDATE users SET {token_col} = {token_col} + $1, total_stars_spent = total_stars_spent + $3 WHERE user_id = $2', amount, user_id, message.successful_payment.total_amount)
            
            type_tr = "Fotoğraf" if media_type == "photo" else "Video"
            await message.answer(f"🎉 <b>Ödemeniz başarıyla alındı!</b>\nHesabınıza {amount} {main_cat.capitalize()} {type_tr} Jetonu eklendi.", parse_mode="HTML")
            
        elif payload.startswith("vip_"):
            days = int(payload.split("_")[1])
            
            user = await conn.fetchrow('SELECT vip_until FROM users WHERE user_id = $1', user_id)
            current_vip = user['vip_until']
            now = datetime.now()
            
            if current_vip and current_vip > now:
                new_vip = current_vip + timedelta(days=days)
                await conn.execute('UPDATE users SET vip_until = $1, total_stars_spent = total_stars_spent + $3 WHERE user_id = $2', new_vip, user_id, message.successful_payment.total_amount)
            else:
                new_vip = now + timedelta(days=days)
                await conn.execute('''
                    UPDATE users 
                    SET vip_until = $1, 
                        vip_started_at = $4, 
                        vip_pulls_today = 0, 
                        free_pulls_today = 0, 
                        last_vip_pull_day = -1, 
                        last_free_pull_day = -1, 
                        last_free_pull_date = NULL,
                        last_vip_pull_date = NULL,
                        total_stars_spent = total_stars_spent + $3 
                    WHERE user_id = $2
                ''', new_vip, user_id, message.successful_payment.total_amount, now)
                await conn.execute('DELETE FROM user_vip_category_pulls WHERE user_id = $1', user_id)
            
            await message.answer(f"👑 <b>Ödemeniz başarıyla alındı!</b>\n{days} günlük VIP üyeliğiniz aktif edildi. VIP İçerik Al menüsünü hemen kullanmaya başlayabilirsiniz!", parse_mode="HTML")
            
        elif payload.startswith("spin_"):
            spin_count = int(payload.split("_")[1])
            await conn.execute('''
                UPDATE users 
                SET extra_wheel_spins = COALESCE(extra_wheel_spins, 0) + $1, 
                    total_stars_spent = total_stars_spent + $2 
                WHERE user_id = $3
            ''', spin_count, message.successful_payment.total_amount, user_id)
            await message.answer(f"🎰 <b>Ödemeniz başarıyla alındı!</b>\nHesabınıza {spin_count} adet Şans Çarkı (Jackpot) çevirme hakkı eklendi. Menüden hemen şansınızı deneyebilirsiniz!", parse_mode="HTML")
            
    # Admin notification
    stars = message.successful_payment.total_amount
    product = "Bilinmeyen Ürün"
    if payload.startswith("token_"):
        parts = payload.split("_")
        product = f"{parts[3]} {parts[1].capitalize()} {('Fotoğraf' if parts[2]=='photo' else 'Video')} Jetonu"
    elif payload.startswith("vip_"):
        product = f"{payload.split('_')[1]} Günlük VIP"
    elif payload.startswith("spin_"):
        product = f"{payload.split('_')[1]} Adet Şans Çarkı Hakkı"
        
    user_info = f"@{message.from_user.username}" if message.from_user.username else message.from_user.first_name
    admin_msg = f"💰 <b>YENİ SATIN ALIM!</b>\n\n👤 <b>Kullanıcı:</b> {user_info} (<code>{user_id}</code>)\n📦 <b>Satın Alınan:</b> {product}\n⭐️ <b>Ödenen:</b> {stars} Yıldız"
    try:
        import config
        await message.bot.send_message(config.ADMIN_ID, admin_msg, parse_mode="HTML")
    except Exception as e:
        print("Admin bildirim hatası:", e)
