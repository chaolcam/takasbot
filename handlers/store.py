from aiogram import Router, F
from aiogram.types import CallbackQuery, PreCheckoutQuery, Message, LabeledPrice
from asyncpg import Pool
import config
from economy import credit_spend_points, get_setting, get_prices, DEFAULT_SETTINGS
from datetime import datetime, timedelta

from keyboards.inline import get_store_main_menu, get_store_tokens_menu, get_store_packages_menu, get_store_vip_menu, get_store_spins_menu

router = Router()

@router.callback_query(F.data == "store_main")
async def store_main(call: CallbackQuery):
    await call.message.edit_text("💳 <b>Mağaza</b>\n\nLütfen satın almak istediğiniz paketi seçin:", reply_markup=get_store_main_menu(), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "store_tokens")
async def store_tokens(call: CallbackQuery):
    main_cat = "nsfw"
    await call.message.edit_text("🪙 <b>Jeton Satın Al</b>\n\nHangi tür jeton almak istiyorsunuz?", reply_markup=get_store_tokens_menu(main_cat), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "store_spins")
async def store_spins(call: CallbackQuery, db: Pool):
    async with db.acquire() as conn:
        prices = await get_prices(conn, "stars_spin_")
    await call.message.edit_text(
        "🎰 <b>Şans Çarkı (Jackpot) Çevirme Hakları</b>\n\n"
        "Şansınızı deneyerek büyük ödüller, jetonlar ve VIP kazanabileceğiniz avantajlı paketler:\n\n"
        "İstediğiniz paketi seçerek Yıldız ile anında satın alabilirsiniz:",
        reply_markup=get_store_spins_menu(prices),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("buy_spin_"))
async def buy_spin_invoice(call: CallbackQuery, db: Pool):
    parts = call.data.split("_")
    if len(parts) != 4 or not parts[2].isdigit() or not parts[3].isdigit():
        return await call.answer("Geçersiz paket.", show_alert=True)
    amount, price_stars = int(parts[2]), int(parts[3])
    async with db.acquire() as conn:
        expected = await get_setting(conn, f'stars_spin_{amount}') if f'stars_spin_{amount}' in DEFAULT_SETTINGS else None
    if expected != price_stars:
        return await call.answer("Paket fiyatı geçersiz; mağazayı yenileyin.", show_alert=True)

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
async def store_photo(call: CallbackQuery, db: Pool):
    async with db.acquire() as conn:
        prices = await get_prices(conn, "stars_photo_")
    main_cat = call.data.split("_")[2]
    await call.message.edit_text("🖼️ <b>Fotoğraf Jetonu Paketleri</b>", reply_markup=get_store_packages_menu("photo", main_cat, prices), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("store_video_"))
async def store_video(call: CallbackQuery, db: Pool):
    async with db.acquire() as conn:
        prices = await get_prices(conn, "stars_video_")
    main_cat = call.data.split("_")[2]
    await call.message.edit_text("🎥 <b>Video Jetonu Paketleri</b>", reply_markup=get_store_packages_menu("video", main_cat, prices), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "store_vip")
async def store_vip(call: CallbackQuery, db: Pool):
    async with db.acquire() as conn:
        prices = await get_prices(conn, "stars_vip_")
        vip_limit = await get_setting(conn, "vip_daily_limit")
    await call.message.edit_text(
        "👑 <b>VIP Satın Al</b>\n\n"
        "💎 <b>VIP Üyelik Avantajları:</b>\n"
        f"• VIP özel arşivinden günde <b>toplam {vip_limit} Fotoğraf veya Video</b> çekme hakkı\n"
        "• Normal takas kategorilerinden günde <b>10 adet Bedava İçerik</b> alma hakkı\n"
        "• Çektiğiniz TÜM içerikleri galeriye kaydetme ve iletme özgürlüğü\n"
        "• VIP üyelerine günlük yükleme sınırı yok\n\n"
        "<i>(Tüm haklar VIP satın alma saatinden itibaren her 24 saatte bir yenilenir.)</i>",
        reply_markup=get_store_vip_menu(prices),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "buy_vip_from_media")
async def buy_vip_from_media(call: CallbackQuery, db: Pool):
    async with db.acquire() as conn:
        prices = await get_prices(conn, "stars_vip_")
        vip_limit = await get_setting(conn, "vip_daily_limit")
    await call.message.answer(
        "👑 <b>VIP Satın Al</b>\n\n"
        "💎 <b>VIP Üyelik Avantajları:</b>\n"
        f"• VIP özel arşivinden günde <b>toplam {vip_limit} Fotoğraf veya Video</b> çekme hakkı\n"
        "• Normal takas kategorilerinden günde <b>10 adet Bedava İçerik</b> alma hakkı\n"
        "• Çektiğiniz TÜM içerikleri galeriye kaydetme ve iletme özgürlüğü\n"
        "• VIP üyelerine günlük yükleme sınırı yok\n\n"
        "<i>(Tüm haklar VIP satın alma saatinden itibaren her 24 saatte bir yenilenir.)</i>",
        reply_markup=get_store_vip_menu(prices),
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data.startswith("buy_token_"))
async def buy_token_invoice(call: CallbackQuery, db: Pool):
    parts = call.data.split("_")
    if len(parts) != 6 or not parts[4].isdigit() or not parts[5].isdigit():
        return await call.answer("Geçersiz paket.", show_alert=True)
    main_cat, media_type, amount, price_stars = parts[2], parts[3], int(parts[4]), int(parts[5])
    key = f'stars_{media_type}_{amount}'
    async with db.acquire() as conn:
        expected = await get_setting(conn, key) if key in DEFAULT_SETTINGS and media_type in ('photo','video') else None
    if main_cat != 'nsfw' or expected != price_stars:
        return await call.answer("Paket fiyatı geçersiz; mağazayı yenileyin.", show_alert=True)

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
async def buy_vip_invoice(call: CallbackQuery, db: Pool):
    parts = call.data.split("_")
    if len(parts) != 4 or not parts[2].isdigit() or not parts[3].isdigit():
        return await call.answer("Geçersiz paket.", show_alert=True)
    days, price_stars = int(parts[2]), int(parts[3])
    async with db.acquire() as conn:
        expected = await get_setting(conn, f'stars_vip_{days}') if f'stars_vip_{days}' in DEFAULT_SETTINGS else None
    if expected != price_stars:
        return await call.answer("Paket fiyatı geçersiz; mağazayı yenileyin.", show_alert=True)

    title = f"{days} Günlük VIP"
    description = f"VIP özel arşivi ve günde 10 bedava takas hakkı sağlayan {days} günlük VIP üyelik."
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

async def apply_payment(payment, user_id: int, db: Pool):
    payload = payment.invoice_payload
    parts = payload.split("_")
    # Accept invoices already sent before deployment as well as new ones.
    if payment.currency != "XTR" or not payment.telegram_payment_charge_id:
        raise ValueError("Invalid payment currency or charge ID")
    if len(parts) == 4 and parts[0] == "token" and parts[1] in ("normal", "nsfw") and parts[2] in ("photo", "video") and parts[3].isdigit() and int(parts[3]) > 0:
        kind, amount = "token", int(parts[3])
        column = f"{parts[1]}_{parts[2]}_tokens"
        confirmation = f"🎉 Ödemeniz alındı. Hesabınıza {amount} jeton eklendi."
    elif len(parts) == 2 and parts[0] in ("vip", "spin") and parts[1].isdigit() and int(parts[1]) > 0:
        kind, amount = parts[0], int(parts[1])
        confirmation = f"🎉 Ödemeniz alındı. {amount} " + ("günlük VIP üyeliğiniz aktifleştirildi." if kind == "vip" else "çevirme hakkı eklendi.")
    else:
        raise ValueError(f"Unknown payment payload: {payload!r}")

    async with db.acquire() as conn:
        async with conn.transaction():
            inserted = await conn.fetchval('''
                INSERT INTO processed_payments (charge_id, user_id, payload, amount)
                VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING RETURNING charge_id
            ''', payment.telegram_payment_charge_id, user_id, payload, payment.total_amount)
            if not inserted:
                return
            await conn.execute('INSERT INTO users (user_id) VALUES ($1) ON CONFLICT DO NOTHING', user_id)
            if kind == "token":
                await conn.execute(f'UPDATE users SET {column} = COALESCE({column}, 0) + $1, total_stars_spent = COALESCE(total_stars_spent, 0) + $2 WHERE user_id = $3', amount, payment.total_amount, user_id)
            elif kind == "spin":
                await conn.execute('UPDATE users SET extra_wheel_spins = COALESCE(extra_wheel_spins, 0) + $1, total_stars_spent = COALESCE(total_stars_spent, 0) + $2 WHERE user_id = $3', amount, payment.total_amount, user_id)
            else:
                user = await conn.fetchrow('SELECT vip_until FROM users WHERE user_id = $1 FOR UPDATE', user_id)
                now = datetime.now()
                active = user['vip_until'] and user['vip_until'] > now
                expires = (user['vip_until'] if active else now) + timedelta(days=amount)
                if active:
                    await conn.execute('UPDATE users SET vip_until = $1, total_stars_spent = COALESCE(total_stars_spent, 0) + $2 WHERE user_id = $3', expires, payment.total_amount, user_id)
                else:
                    await conn.execute('''UPDATE users SET vip_until = $1, vip_started_at = $2,
                        vip_pulls_today = 0, free_pulls_today = 0, last_vip_pull_day = -1,
                        last_free_pull_day = -1, last_free_pull_date = NULL, last_vip_pull_date = NULL,
                        total_stars_spent = COALESCE(total_stars_spent, 0) + $3 WHERE user_id = $4''', expires, now, payment.total_amount, user_id)
                    await conn.execute('DELETE FROM user_vip_category_pulls WHERE user_id = $1', user_id)
            await credit_spend_points(conn, user_id)
    return confirmation

@router.message(F.successful_payment)
async def on_successful_payment(message: Message, db: Pool):
    payment = message.successful_payment
    payload, user_id = payment.invoice_payload, message.from_user.id
    confirmation = await apply_payment(payment, user_id, db)
    if not confirmation:
        return
    try:
        await message.answer(confirmation)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Payment confirmation delivery failed for user %s", user_id)
    try:
        await message.bot.send_message(config.ADMIN_ID, f"💰 Yeni ödeme: kullanıcı {user_id}, ürün {payload}, {payment.total_amount} Yıldız")
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Payment admin notification failed")
