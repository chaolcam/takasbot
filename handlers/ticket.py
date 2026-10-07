from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from asyncpg import Pool
import config
from states import SupportState

router = Router()

# This is handled in menu.py now, but let's keep the command as a redirect to the menu
@router.message(Command("destek"))
async def cmd_destek(message: Message, db: Pool):
    from keyboards.inline import get_support_menu
    await message.answer(
        "🎧 <b>Destek bölümündesiniz</b>, lütfen sorununuzu aşağıdaki seçeneklerden seçiniz.\n"
        "Sorununuz burada yer almıyorsa 'Diğer' seçeneğine basarak bize anlatabilirsiniz.",
        reply_markup=get_support_menu(),
        parse_mode="HTML"
    )

@router.callback_query(F.data == "menu_support")
async def call_support_menu(call: CallbackQuery, db: Pool):
    from keyboards.inline import get_support_menu
    try:
        await call.message.edit_text(
            "🎧 <b>Destek bölümündesiniz</b>, lütfen sorununuzu aşağıdaki seçeneklerden seçiniz.\n"
            "Sorununuz burada yer almıyorsa 'Diğer' seçeneğine basarak bize anlatabilirsiniz.",
            reply_markup=get_support_menu(),
            parse_mode="HTML"
        )
    except Exception:
        pass
    await call.answer()

@router.callback_query(F.data.startswith("support_topic_"))
async def support_topic_selected(call: CallbackQuery, state: FSMContext, db: Pool):
    topic = call.data.split("_")[2]
    
    topic_names = {
        "ban": "🔓 Ban açtırma / Uyarı sildirme",
        "jeton": "🪙 Jeton Yüklenmedi",
        "vip": "👑 VIP Üyelik Sorunu",
        "bug": "🐛 Botta Hata/Bug Var",
        "collab": "🤝 Reklam ve İşbirliği",
        "other": "💬 Diğer"
    }
    
    topic_name = topic_names.get(topic, "Diğer")
    await state.update_data(support_topic=topic_name)
    await state.set_state(SupportState.waiting_for_message)
    
    from keyboards.inline import get_cancel_menu
    await call.message.edit_text(
        f"Seçtiğiniz konu: <b>{topic_name}</b>\n\n"
        "Lütfen sorununuzu detaylı bir şekilde mesaj olarak yazıp gönderin.\n"
        "<i>Gereksiz mesajlar uzaklaştırma sebebi olabilir.</i>",
        reply_markup=get_cancel_menu(),
        parse_mode="HTML"
    )
    await call.answer()

@router.message(SupportState.waiting_for_message)
async def process_support_message(message: Message, state: FSMContext, db: Pool):
    user_msg = message.text or message.caption or "Medya İçeriği"
    user_id = message.from_user.id
    
    data = await state.get_data()
    topic_name = data.get("support_topic", "Diğer")
    
    await state.clear()
    
    if not config.SUPPORT_GROUP_ID:
        return await message.answer("⚠️ Destek sistemi şu an kapalı.")
        
    async with db.acquire() as conn:
        # Check if user already has an open ticket
        existing = await conn.fetchrow('SELECT thread_id, is_closed FROM tickets WHERE user_id = $1', user_id)
        
        if existing:
            thread_id = existing['thread_id']
            try:
                # Try to reopen in case it was closed
                try:
                    await message.bot.reopen_forum_topic(chat_id=config.SUPPORT_GROUP_ID, message_thread_id=thread_id)
                except Exception:
                    pass # Already open or no permissions
                    
                # Mark as open again
                await conn.execute('UPDATE tickets SET is_closed = FALSE WHERE user_id = $1', user_id)
                
                # Forward the message to the existing topic
                await message.bot.send_message(
                    chat_id=config.SUPPORT_GROUP_ID,
                    message_thread_id=thread_id,
                    text=f"👤 <b>Kullanıcı:</b> <code>{user_id}</code>\n💬 <b>Konu:</b> {topic_name}\n💬 <b>Mesaj:</b> {user_msg}",
                    parse_mode="HTML"
                )
                await message.answer("✅ Mesajınız destek ekibine iletildi.")
            except Exception as e:
                print(f"Ticket error: {e}")
                await message.answer("⚠️ Mesaj iletilemedi, lütfen daha sonra tekrar deneyin.")
        else:
            try:
                # Create a new topic
                topic = await message.bot.create_forum_topic(
                    chat_id=config.SUPPORT_GROUP_ID,
                    name=f"🎟️ Destek: {message.from_user.first_name}"
                )
                thread_id = topic.message_thread_id
                
                # Save to DB
                await conn.execute('''
                    INSERT INTO tickets (user_id, thread_id, is_closed) 
                    VALUES ($1, $2, FALSE)
                    ON CONFLICT (user_id) DO UPDATE SET thread_id = $2, is_closed = FALSE
                ''', user_id, thread_id)
                
                # Send the first message
                await message.bot.send_message(
                    chat_id=config.SUPPORT_GROUP_ID,
                    message_thread_id=thread_id,
                    text=f"🆕 <b>Yeni Destek Talebi!</b>\n\n👤 <b>Kullanıcı:</b> {message.from_user.first_name} (<code>{user_id}</code>)\n💬 <b>Konu:</b> {topic_name}\n💬 <b>Mesaj:</b> {user_msg}\n\n<i>Bu konuya yazdığınız her cevap doğrudan kullanıcıya iletilecektir. Sorun çözülünce /kapat yazabilirsiniz.</i>",
                    parse_mode="HTML"
                )
                await message.answer("✅ Destek talebiniz oluşturuldu ve yetkililere iletildi. Lütfen yanıt bekleyin.")
            except Exception as e:
                print(f"Topic creation error: {e}")
                await message.answer("⚠️ Destek talebi oluşturulamadı. Lütfen yöneticiyle iletişime geçin.")

# Catch admin replies in the support group
@router.message(F.chat.id == config.SUPPORT_GROUP_ID)
async def admin_reply_to_ticket(message: Message, db: Pool):
    if not message.message_thread_id:
        return
        
    # If the admin wants to close the ticket
    if message.text and message.text.strip().lower() == "/kapat":
        async with db.acquire() as conn:
            ticket = await conn.fetchrow('SELECT user_id FROM tickets WHERE thread_id = $1', message.message_thread_id)
            if ticket:
                await conn.execute('UPDATE tickets SET is_closed = TRUE WHERE thread_id = $1', message.message_thread_id)
                # Notify user
                try:
                    await message.bot.send_message(ticket['user_id'], "✅ <b>Destek talebiniz çözümlenmiş ve kapatılmıştır.</b>", parse_mode="HTML")
                except:
                    pass
                    
                # Close the forum topic
                try:
                    await message.bot.close_forum_topic(chat_id=config.SUPPORT_GROUP_ID, message_thread_id=message.message_thread_id)
                    await message.answer("✅ Destek talebi başarıyla kapatıldı.")
                except Exception as e:
                    print(f"Topic close error: {e}")
                    await message.answer("✅ Kullanıcıya bilgi verildi ve bilet kapatıldı. (Forum konusu kapatılamadı, yetkileri kontrol edin)")
            else:
                await message.answer("⚠️ Bu konuya ait bir kayıt bulunamadı.")
        return
        
    # If it's a normal reply from admin, send it to the user
    # Don't forward system messages or service messages
    if message.from_user.is_bot:
        return
        
    async with db.acquire() as conn:
        ticket = await conn.fetchrow('SELECT user_id FROM tickets WHERE thread_id = $1', message.message_thread_id)
        if ticket:
            try:
                await message.bot.copy_message(
                    chat_id=ticket['user_id'],
                    from_chat_id=config.SUPPORT_GROUP_ID,
                    message_id=message.message_id
                )
                await message.bot.send_message(ticket['user_id'], "<i>Yetkili bir mesaj gönderdi. Cevap vermek için doğrudan bu mesaja yanıt olarak yazabilirsiniz.</i>", parse_mode="HTML")
            except Exception as e:
                print(f"Admin reply error: {e}")
                await message.answer(f"⚠️ Kullanıcıya mesaj iletilemedi. Belki botu engellemiştir. Hata: {e}")

@router.message(F.chat.type == "private")
async def handle_user_reply_to_ticket(message: Message, state: FSMContext, db: Pool):
    # Komutları yok say (başka handler'lar işlesin)
    if message.text and message.text.startswith("/"):
        return
        
    # Eğer kullanıcı aktif bir FSM durumundaysa araya girme
    current_state = await state.get_state()
    if current_state is not None:
        return

    user_id = message.from_user.id
    async with db.acquire() as conn:
        existing = await conn.fetchrow('SELECT thread_id FROM tickets WHERE user_id = $1 AND is_closed = FALSE', user_id)
        if not existing:
            return
            
        thread_id = existing['thread_id']
        try:
            if message.text:
                await message.bot.send_message(
                    chat_id=config.SUPPORT_GROUP_ID,
                    message_thread_id=thread_id,
                    text=f"👤 <b>Kullanıcı Yanıtı:</b>\n{message.text}",
                    parse_mode="HTML"
                )
            else:
                await message.bot.copy_message(
                    chat_id=config.SUPPORT_GROUP_ID,
                    from_chat_id=message.chat.id,
                    message_id=message.message_id,
                    message_thread_id=thread_id
                )
            await message.answer("✅ Yanıtınız destek ekibine iletildi.")
        except Exception as e:
            print(f"Ticket reply error: {e}")
