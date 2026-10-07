import os
import time
import asyncio
import logging

os.environ['TZ'] = 'Europe/Istanbul'
if hasattr(time, 'tzset'):
    time.tzset()
from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
import config
from handlers import (
    user_router, 
    menu_router, 
    upload_router, 
    download_router, 
    moderation_router, 
    admin_router, 
    store_router, 
    vip_router, 
    topic_router, 
    ticket_router
)
import database

# Loglama ayarları
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

async def main():
    if not config.BOT_TOKEN:
        logger.error("BOT_TOKEN bulunamadı! Lütfen .env dosyasını kontrol edin.")
        return

    # Veritabanına bağlan
    try:
        db_pool = await database.create_pool(config.DB_URL)
        await database.init_db(db_pool)
    except Exception as e:
        logger.error(f"Veritabanı hatası: {e}")
        return

    # Bot ve Dispatcher nesnelerini oluştur
    bot = Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML)
    )
    dp = Dispatcher()
    
    # db_pool nesnesini handler'lara aktarabilmek için dispatcher içine koyuyoruz
    dp["db"] = db_pool

    from middlewares import ForceSubMiddleware
    dp.message.middleware(ForceSubMiddleware())
    dp.callback_query.middleware(ForceSubMiddleware())

    # Router'ları (işleyicileri) dahil et
    dp.include_router(admin_router)
    dp.include_router(user_router)
    dp.include_router(store_router)
    dp.include_router(vip_router)
    dp.include_router(upload_router)
    dp.include_router(download_router)
    dp.include_router(moderation_router)
    dp.include_router(menu_router)
    dp.include_router(topic_router)
    dp.include_router(ticket_router)

    logger.info("Bot başlatılıyor...")
    
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        await db_pool.close()
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())
