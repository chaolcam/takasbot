import config
from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

CHANNELS = ["@anonimdunyasi", "@anonimtakass"]

def get_force_sub_menu(referrer_id: str = None):
    builder = InlineKeyboardBuilder()
    builder.add(InlineKeyboardButton(text="📢 Kanal 1'e Katıl", url=f"https://t.me/{CHANNELS[0][1:]}"))
    builder.add(InlineKeyboardButton(text="📢 Kanal 2'ye Katıl", url=f"https://t.me/{CHANNELS[1][1:]}"))
    
    cb_data = f"check_sub_{referrer_id}" if referrer_id else "check_sub"
    builder.add(InlineKeyboardButton(text="✅ Katıldım", callback_data=cb_data))
    builder.adjust(1)
    return builder.as_markup()

class ForceSubMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if isinstance(event, Message):
            if event.chat.type != "private":
                return await handler(event, data)
            user_id = event.from_user.id
            bot = event.bot
        elif isinstance(event, CallbackQuery):
            if event.message and event.message.chat.type != "private":
                return await handler(event, data)
            user_id = event.from_user.id
            bot = event.bot
        else:
            return await handler(event, data)
            
        # Kullanıcıyı DB'ye otomatik kaydet (NoneType hatalarını önler)
        # Eğer /start komutuysa kaydetme, çünkü cmd_start içinde referans sistemi için kayıt yapılıyor.
        skip_auto_insert = False
        if isinstance(event, Message) and event.text and event.text.startswith("/start"):
            skip_auto_insert = True
            
        db = data.get("db")
        if db and not skip_auto_insert:
            async with db.acquire() as conn:
                await conn.execute('''
                    INSERT INTO users (user_id) 
                    VALUES ($1) 
                    ON CONFLICT (user_id) DO NOTHING
                ''', user_id)
            
        # Admini zorlama
        if user_id == config.ADMIN_ID:
            return await handler(event, data)
            
        try:
            not_joined = False
            for ch in CHANNELS:
                member = await bot.get_chat_member(chat_id=ch, user_id=user_id)
                if member.status in ['left', 'kicked', 'restricted']:
                    not_joined = True
                    break
            
            if not_joined:
                if isinstance(event, Message):
                    ref_id = None
                    if event.text and event.text.startswith("/start"):
                        parts = event.text.split()
                        if len(parts) > 1 and parts[1].isdigit():
                            ref_id = parts[1]
                    await event.answer(
                        "⛔ <b>YASAL UYARI VE ZORUNLU KATILIM</b>\n\n"
                        "Topluluğumuzda ÇOCUK İSTİSMARI ve PEDOFİLİ paylaşımları KESİNLİKLE YASAKTIR!\n"
                        "Yapılan tüm paylaşımlar yükleyen kişinin kendi sorumluluğundadır.\n"
                        "Eğer böyle bir içeriğe denk gelirseniz anında <b>Şikayet Butonu</b> ile bize bildiriniz.\n"
                        "Bu kuralın affı yoktur; yasa dışı içerik yükleyenler direkt olarak tespit edilip SÜRESİZ BANLANACAKTIR!\n\n"
                        "Botu kullanmaya başlamak için yasal kuralları kabul etmiş sayılır ve aşağıdaki kanallara katılmanız gerekir:",
                        reply_markup=get_force_sub_menu(ref_id),
                        parse_mode="HTML"
                    )
                elif isinstance(event, CallbackQuery):
                    if event.data.startswith("check_sub"):
                        await event.answer("❌ Kanallara henüz katılmamışsınız!", show_alert=True)
                    else:
                        await event.answer("Kanallara katılmadığınız için işlem engellendi!", show_alert=True)
                        try:
                            await event.message.answer(
                                "⛔ <b>YASAL UYARI VE ZORUNLU KATILIM</b>\n\n"
                                "Topluluğumuzda ÇOCUK İSTİSMARI ve PEDOFİLİ paylaşımları KESİNLİKLE YASAKTIR!\n"
                                "Yapılan tüm paylaşımlar yükleyen kişinin kendi sorumluluğundadır.\n"
                                "Eğer böyle bir içeriğe denk gelirseniz anında <b>Şikayet Butonu</b> ile bize bildiriniz.\n"
                                "Bu kuralın affı yoktur; yasa dışı içerik yükleyenler direkt olarak tespit edilip SÜRESİZ BANLANACAKTIR!\n\n"
                                "Botu kullanmaya başlamak için yasal kuralları kabul etmiş sayılır ve aşağıdaki kanallara katılmanız gerekir:",
                                reply_markup=get_force_sub_menu(),
                                parse_mode="HTML"
                            )
                        except: pass
                return # Engelle ve handler'a iletme
            else:
                return await handler(event, data)
        except Exception as e:
            # Bot kanalda admin değilse veya kanal hatalıysa engelleme ki bot çökmesin
            print(f"Force Sub Hatası: {e}")
            return await handler(event, data)
