import time
import asyncio
import logging
import config
from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

logger = logging.getLogger(__name__)

class CallbackAntiFloodMiddleware(BaseMiddleware):
    """Ignore a duplicate click only while the same action is being handled."""
    def __init__(self):
        super().__init__()
        self.in_flight = set()

    async def __call__(self, handler, event, data):
        if not isinstance(event, CallbackQuery) or not event.from_user:
            return await handler(event, data)
        key = (event.from_user.id, event.data)
        if key in self.in_flight:
            try:
                await event.answer("⏳ İşleminiz devam ediyor.")
            except Exception:
                logger.debug("Duplicate callback could not be acknowledged", exc_info=True)
            return
        self.in_flight.add(key)
        try:
            return await handler(event, data)
        finally:
            self.in_flight.discard(key)

class ActivityTrackingMiddleware(BaseMiddleware):
    """
    Kullanıcının her mesaj veya buton tıklamasında son aktivite zamanını ve is_active durumunu günceller.
    Daha önce botu engelleyip sonradan dönen kullanıcılar (is_active=False olanlar)
    bota herhangi bir mesaj attığında veya butona bastığında ANINDA otomatik olarak is_active=True olur.
    Veritabanını yormamak için aynı kullanıcı için güncelleme 5 dakikada bir (debounce) yapılır.
    """
    def __init__(self, debounce_seconds: float = 300.0):
        super().__init__()
        self.debounce_seconds = debounce_seconds
        self.last_active = {}

    async def __call__(self, handler, event, data):
        from runtime_health import mark
        mark('polling')
        user_id = None
        if isinstance(event, (Message, CallbackQuery)) and event.from_user:
            user_id = event.from_user.id

        if user_id:
            now = time.time()
            last_time = self.last_active.get(user_id, 0.0)
            if (now - last_time) > self.debounce_seconds:
                self.last_active[user_id] = now
                db = data.get("db")
                if db:
                    asyncio.create_task(self._record_activity(db, user_id))

            if len(self.last_active) > 10000:
                cutoff = now - 3600.0
                self.last_active = {uid: t for uid, t in self.last_active.items() if t > cutoff}

        return await handler(event, data)

    async def _record_activity(self, db, user_id: int):
        try:
            async with db.acquire() as conn:
                await conn.execute('''
                    UPDATE users 
                    SET is_active = TRUE, last_activity_at = CURRENT_TIMESTAMP 
                    WHERE user_id = $1
                ''', user_id)
        except Exception:
            pass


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
            
        # Completed payments must be processed even if the buyer is banned or
        # no longer satisfies the membership requirement.
        if isinstance(event, Message) and event.successful_payment:
            return await handler(event, data)

        # Kullanıcıyı DB'ye otomatik kaydet (NoneType hatalarını önler)
        # Eğer /start komutuysa kaydetme, çünkü cmd_start içinde referans sistemi için kayıt yapılıyor.
        skip_auto_insert = False
        if isinstance(event, Message) and event.text and event.text.startswith("/start"):
            skip_auto_insert = True
            
        # Kurucu (Owner) için tüm yasakları ve kontrolleri atla
        if user_id == config.ADMIN_ID:
            db = data.get("db")
            if db and not skip_auto_insert:
                async with db.acquire() as conn:
                    await conn.execute('INSERT INTO users (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING', user_id)
            return await handler(event, data)
            
        db = data.get("db")
        force_sub_enabled = True
        if db:
            async with db.acquire() as conn:
                setting = await conn.fetchval("SELECT value FROM app_settings WHERE key = 'force_sub_enabled'")
                force_sub_enabled = (setting is None or bool(setting))
                if not skip_auto_insert:
                    await conn.execute('''
                        INSERT INTO users (user_id) 
                        VALUES ($1) 
                        ON CONFLICT (user_id) DO NOTHING
                    ''', user_id)
                    
                is_banned = await conn.fetchval('SELECT is_banned FROM users WHERE user_id = $1', user_id)
                if is_banned:
                    allow = False
                    if isinstance(event, Message):
                        if event.text and event.text.startswith("/destek"):
                            allow = True
                        else:
                            has_ticket = await conn.fetchval('SELECT thread_id FROM tickets WHERE user_id = $1 AND is_closed = FALSE', user_id)
                            if has_ticket:
                                allow = True
                            else:
                                state = data.get("state")
                                if state:
                                    current_state = await state.get_state()
                                    if current_state in ("SupportState:waiting_for_message", "TakedownState:waiting_for_details"):
                                        allow = True
                    elif isinstance(event, CallbackQuery):
                        if event.data.startswith("menu_support") or event.data.startswith("support_") or event.data == "cancel_main":
                            allow = True
                            
                    if not allow:
                        if isinstance(event, Message):
                            await event.answer("❌ <b>Hesabınız yasaklanmıştır!</b>\n\nSadece /destek komutunu kullanarak itirazda bulunabilir veya yöneticilerle iletişime geçebilirsiniz.", parse_mode="HTML")
                        elif isinstance(event, CallbackQuery):
                            await event.answer("Hesabınız yasaklı! İtiraz için /destek kullanın.", show_alert=True)
                        return
                        
        if not force_sub_enabled:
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
        except Exception as e:
            # Only membership checks are retried; never execute a handler twice.
            print(f"Force Sub Hatası: {e}")
        return await handler(event, data)
