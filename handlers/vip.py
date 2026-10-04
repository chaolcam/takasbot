from aiogram import Router, F
from aiogram.types import CallbackQuery, Message
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from asyncpg import Pool
import config
from datetime import datetime

router = Router()

class VIPUploadState(StatesGroup):
    waiting_for_media = State()

@router.callback_query(F.data == "admin_vip_upload")
async def admin_vip_upload_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != config.ADMIN_ID:
        await call.answer("Bu menü sadece admin içindir.", show_alert=True)
        return
        
    await state.set_state(VIPUploadState.waiting_for_media)
    await call.message.edit_text("👑 <b>VIP Havuza İçerik Yükle</b>\n\nLütfen VIP havuzuna eklenecek fotoğraf veya videoyu gönderin.\n(Çoklu gönderim desteklenir)", parse_mode="HTML")

@router.message(VIPUploadState.waiting_for_media, F.photo | F.video)
async def admin_vip_upload_receive(message: Message, state: FSMContext, db: Pool):
    if message.from_user.id != config.ADMIN_ID:
        return
        
    media_type = "photo" if message.photo else "video"
    file_id = message.photo[-1].file_id if message.photo else message.video.file_id
    file_unique_id = message.photo[-1].file_unique_id if message.photo else message.video.file_unique_id
    
    # Doğrudan VIP havuza ekle
    async with db.acquire() as conn:
        try:
            await conn.execute('''
                INSERT INTO vip_media_hashes (file_hash, message_id, media_type)
                VALUES ($1, $2, $3)
            ''', file_unique_id, message.message_id, media_type)
            await message.reply(f"✅ VIP havuza başarıyla eklendi! ({media_type})")
            
            # Mesajı adminin özel onay grubuna veya direkt content grubuna yönlendirebiliriz, 
            # ancak message_id olarak botun kendisine atılan ID'yi kullanıyoruz (Çünkü bot adminden gelen mesajı görebilir).
            # Daha güvenli olması için içeriği CONTENT_GROUP'a kopyalayalım:
            copied = await message.copy_to(config.CONTENT_GROUP_ID)
            await conn.execute('UPDATE vip_media_hashes SET message_id = $1 WHERE file_hash = $2', copied.message_id, file_unique_id)
            
        except Exception as e:
            await message.reply(f"❌ Bu içerik zaten VIP havuzda var veya bir hata oluştu.")

@router.callback_query(F.data == "menu_vip_download")
async def vip_download_start(call: CallbackQuery, db: Pool):
    user_id = call.from_user.id
    
    async with db.acquire() as conn:
        user = await conn.fetchrow('SELECT vip_until, vip_pulls_today, vip_started_at, last_vip_pull_day FROM users WHERE user_id = $1', user_id)
        if not user:
            return
            
        now = datetime.now()
        vip_until = user['vip_until']
        
        if not vip_until or vip_until < now:
            from keyboards.inline import get_store_vip_menu
            await call.message.edit_text("👑 <b>VIP İçerik Al</b>\n\nBu alanı kullanabilmek için VIP üye olmalısınız. VIP üyeler, piyasadaki en nadir içeriklere günde 5 kez erişebilir!\n\n🔓 <b>Ayrıca VIP üyeler bot üzerinden çektikleri TÜM içerikleri telefonlarına kaydedebilir ve başka sohbetlere iletebilirler!</b> (Normal üyelerde bu özellik kapalıdır)", reply_markup=get_store_vip_menu(), parse_mode="HTML")
            return
            
        vip_started = user['vip_started_at']
        current_vip_day = -1
        if vip_started:
            current_vip_day = int((now - vip_started).total_seconds() / 86400)
            
        last_pull_day = user['last_vip_pull_day']
        pulls = user['vip_pulls_today'] if last_pull_day == current_vip_day else 0
            
        if pulls >= 5:
            if vip_started:
                next_reset_seconds = 86400 - ((now - vip_started).total_seconds() % 86400)
                hours_left = int(next_reset_seconds // 3600)
                mins_left = int((next_reset_seconds % 3600) // 60)
                await call.answer(f"❌ Bugünkü limit doldu (5/5).\nHaklarınızın yenilenmesine: {hours_left} saat {mins_left} dk kaldı.", show_alert=True)
            else:
                await call.answer("❌ Günlük VIP limitinize ulaştınız (5/5).", show_alert=True)
            return
            
        # VIP Havuzundan içerik seç (Daha önce görmediği)
        media = await conn.fetchrow('''
            SELECT message_id FROM vip_media_hashes 
            WHERE message_id NOT IN (SELECT message_id FROM user_seen_media WHERE user_id = $1)
            ORDER BY RANDOM() LIMIT 1
        ''', user_id)
        
        if not media:
            await call.answer("Maalesef şu an VIP havuzunda görebileceğin yeni bir içerik kalmadı!", show_alert=True)
            return
            
        # Limiti güncelle
        await conn.execute('UPDATE users SET vip_pulls_today = $1, last_vip_pull_day = $2 WHERE user_id = $3', pulls + 1, current_vip_day, user_id)
        
    try:
        await call.bot.copy_message(
            chat_id=call.from_user.id,
            from_chat_id=config.CONTENT_GROUP_ID,
            message_id=media['message_id'],
            caption="\u200b"
        )
        
        async with db.acquire() as conn:
            await conn.execute('INSERT INTO user_seen_media (user_id, message_id) VALUES ($1, $2) ON CONFLICT DO NOTHING', user_id, media['message_id'])
            
        from keyboards.inline import get_main_menu
        await call.message.edit_text(f"👑 <b>VIP İçerik</b> teslim edildi!\n\nBugünkü kalan hakkınız: {4 - pulls}/5", reply_markup=get_main_menu(call.from_user.id), parse_mode="HTML")
    except Exception as e:
        await call.answer("İçerik getirilirken hata oluştu.", show_alert=True)
        # Hata olduysa limiti geri ver
        async with db.acquire() as conn:
            await conn.execute('UPDATE users SET vip_pulls_today = vip_pulls_today - 1 WHERE user_id = $1', user_id)
