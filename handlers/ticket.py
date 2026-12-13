from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from asyncpg import Pool
import config
from html import escape
from handlers.admin import is_mod_or_owner
from states import SupportState, TakedownState
from background_jobs import enqueue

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
    user_msg = escape(message.text or message.caption or "Medya İçeriği")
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
                    text=f"🆕 <b>Yeni Destek Talebi!</b>\n\n👤 <b>Kullanıcı:</b> {escape(message.from_user.first_name)} (<code>{user_id}</code>)\n💬 <b>Konu:</b> {topic_name}\n💬 <b>Mesaj:</b> {user_msg}\n\n<i>Bu konuya yazdığınız her cevap doğrudan kullanıcıya iletilecektir. Sorun çözülünce /kapat yazabilirsiniz.</i>",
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
    if not message.from_user:
        return
    if message.from_user.id != config.ADMIN_ID:
        async with db.acquire() as conn:
            permitted = await conn.fetchval('SELECT COALESCE(is_mod,FALSE) OR COALESCE(is_support,FALSE) FROM users WHERE user_id=$1',message.from_user.id)
        if not permitted:return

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

@router.callback_query(F.data == "support_remove")
async def start_takedown(call: CallbackQuery, state: FSMContext):
    from keyboards.inline import get_cancel_menu
    await state.set_state(TakedownState.waiting_for_details)
    await call.message.edit_text(
        "🗑 <b>İçerik Kaldırma Talebi</b>\n\n"
        "Lütfen içeriği bulmamıza yardımcı olacak bağlantıyı, mesaj numarasını veya açıklamayı yazın. "
        "İsterseniz neden kaldırılmasını istediğinizi de ekleyin.",
        reply_markup=get_cancel_menu(), parse_mode="HTML")
    await call.answer()

@router.message(TakedownState.waiting_for_details, F.chat.type == "private")
async def submit_takedown(message: Message, state: FSMContext, db: Pool):
    details = (message.text or message.caption or '').strip()
    if len(details) < 5 or len(details) > 2500:
        return await message.answer("Lütfen 5–2500 karakter arasında bağlantı veya açıklama gönderin.")
    if not config.LOG_CHANNEL_ID:
        return await message.answer("Talep sistemi şu anda kullanılamıyor. Lütfen destekle iletişime geçin.")
    async with db.acquire() as conn:
        async with conn.transaction():
            request_id = await conn.fetchval(
                'INSERT INTO takedown_requests (user_id, details) VALUES ($1, $2) RETURNING id',
                message.from_user.id, details)
            await enqueue(conn, f'takedown:{request_id}', 'takedown_card', {'request_id': request_id})
    await state.clear()
    await message.answer(f"✅ Kaldırma talebiniz kaydedildi. Talep numarası: {request_id}. Durumu destek menüsündeki ‘Kaldırma Taleplerim’ bölümünden görebilirsiniz.")

@router.callback_query(F.data == "support_my_removals")
async def list_takedowns(call: CallbackQuery, db: Pool):
    from keyboards.inline import get_support_menu
    async with db.acquire() as conn:
        rows = await conn.fetch('SELECT id, status, created_at FROM takedown_requests WHERE user_id = $1 ORDER BY id DESC LIMIT 10', call.from_user.id)
    labels = {'open': 'Bekliyor', 'review': 'İnceleniyor', 'done': 'Sonuçlandırıldı', 'closed': 'Kapatıldı'}
    lines = [f"• #{r['id']} — {labels.get(r['status'], 'Bekliyor')}" for r in rows]
    await call.message.edit_text("📋 <b>Kaldırma Taleplerim</b>\n\n" + ('\n'.join(lines) if lines else 'Henüz talebiniz bulunmuyor.'), reply_markup=get_support_menu(), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("takedown_"))
async def decide_takedown(call: CallbackQuery, db: Pool):
    if not call.message or call.message.chat.id != config.LOG_CHANNEL_ID:
        return await call.answer("Bu işlem yalnızca yönetici kanalında yapılabilir.", show_alert=True)
    if call.from_user.id != config.ADMIN_ID:
        async with db.acquire() as conn:
            is_mod = await conn.fetchval('SELECT COALESCE(is_mod,FALSE) OR COALESCE(is_support,FALSE) FROM users WHERE user_id = $1', call.from_user.id)
        if not is_mod:
            return await call.answer("Bu işlem yalnızca yetkililer içindir.", show_alert=True)
    parts = call.data.split('_')
    if len(parts) != 3 or parts[1] not in ('review', 'done', 'closed') or not parts[2].isdigit():
        return await call.answer("Geçersiz işlem.", show_alert=True)
    status, request_id = parts[1], int(parts[2])
    async with db.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow('SELECT user_id, status FROM takedown_requests WHERE id = $1 FOR UPDATE', request_id)
            if not row:
                return await call.answer("Talep bulunamadı.", show_alert=True)
            if row['status'] in ('done', 'closed'):
                return await call.answer("Talep zaten sonuçlandırılmış.", show_alert=True)
            if row['status'] == status:
                return await call.answer("Bu durum zaten kayıtlı.")
            await conn.execute('UPDATE takedown_requests SET status=$2, decided_by=$3, updated_at=NOW() WHERE id=$1', request_id, status, call.from_user.id)
            await enqueue(conn, f'takedown:{request_id}', 'takedown_card', {'request_id': request_id})
            labels = {'review': 'inceleniyor', 'done': 'sonuçlandırıldı', 'closed': 'kapatıldı'}
            await enqueue(conn, f'takedown-notice:{request_id}:{status}', 'user_notice', {
                'user_id': row['user_id'], 'text': f'#{request_id} numaralı içerik kaldırma talebiniz {labels[status]}. Ayrıntı için destekle iletişime geçebilirsiniz.'})
    await call.answer("Talep durumu kaydedildi.")

@router.callback_query(F.data.startswith('takedownhide_'))
async def takedown_hide(call: CallbackQuery, db: Pool):
    if call.from_user.id != config.ADMIN_ID or not call.message or call.message.chat.id != config.LOG_CHANNEL_ID:
        return await call.answer('Bu işlem yalnızca bot sahibine açıktır.',show_alert=True)
    parts=call.data.split('_')
    if len(parts)!=3 or not parts[1].isdigit() or not parts[2].isdigit():
        return await call.answer('Geçersiz işlem.',show_alert=True)
    request_id, message_id = int(parts[1]),int(parts[2])
    import re
    async with db.acquire() as conn:
        async with conn.transaction():
            request=await conn.fetchrow('SELECT details FROM takedown_requests WHERE id=$1 FOR UPDATE',request_id)
            media=await conn.fetchrow('SELECT uploader_id FROM media_hashes WHERE message_id=$1 FOR UPDATE',message_id)
            chat=str(config.CONTENT_GROUP_ID)
            match=re.search(r'https?://t\.me/c/(\d+)/(\d+)(?:/(\d+))?',request['details']) if request else None
            if not media or not match or not chat.startswith('-100') or match.group(1)!=chat[4:] or int(match.group(3) or match.group(2))!=message_id:
                return await call.answer('İçerik eşleşmesi doğrulanamadı.',show_alert=True)
            await conn.execute('UPDATE media_hashes SET is_available=FALSE WHERE message_id=$1',message_id)
            await conn.execute("""INSERT INTO report_cases(message_id,uploader_id,status,manual_hidden,last_action,decided_by,decided_at)
                VALUES($1,$2,'hidden',TRUE,'hide',$3,NOW()) ON CONFLICT(message_id) DO UPDATE SET status='hidden',manual_hidden=TRUE,last_action='hide',decided_by=$3,decided_at=NOW()""",message_id,media['uploader_id'],call.from_user.id)
            await conn.execute("INSERT INTO admin_audit(admin_id,action,target,details) VALUES($1,'takedown_hide',$2,$3)",call.from_user.id,str(message_id),f'talep {request_id}')
            await enqueue(conn,f'report:{message_id}','report_card',{'message_id':message_id})
            await enqueue(conn,f'takedown:{request_id}','takedown_card',{'request_id':request_id})
    await call.answer('Gönderim durduruldu. Talebi ayrıca sonuçlandırabilirsiniz.',show_alert=True)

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
                    text=f"👤 <b>Kullanıcı Yanıtı:</b>\n{escape(message.text)}",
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
