import os
import time
import asyncio
import logging
from datetime import datetime

os.environ['TZ'] = 'Europe/Istanbul'
if hasattr(time, 'tzset'):
    time.tzset()
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter, TelegramServerError, TelegramNetworkError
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
from points_market import router as points_router
from admin_panel import router as controls_router
from admin_insights import router as insights_router
from background_jobs import run_worker
from fsm_storage import PostgresStorage
from payment_reconciliation import run_payment_reconciliation
from database_backup import run_backup_worker
from middlewares import (
    ForceSubMiddleware, 
    CallbackAntiFloodMiddleware, 
    ActivityTrackingMiddleware
)

# Loglama ayarları
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

async def run_winback_worker(bot: Bot, pool):
    """
    Kullanıcı Geri Kazanım (Win-Back) Arka Plan Servisi:
    - Her gün saat 20:00'da (İstanbul saati) tetiklenir.
    - Son 48 saat boyunca bota hiç mesaj atmayan / etkileşimde bulunmayan kullanıcıları tespit eder.
    - 2 günde bir nezaket ve teşvik mesajı ile Şans Çarkı / Ücretsiz Haklar hatırlatması yapar.
    - Botu engellemiş olanları is_active = FALSE olarak günceller.
    """
    logger.info("Geri kazanım (Win-back) servisi başlatıldı.")
    last_run_day = None
    
    while True:
        try:
            now = datetime.now()
            # Her gün saat 20:00'de bir kez çalışır
            if now.hour == 20 and last_run_day != now.date():
                last_run_day = now.date()
                logger.info("Win-back hatırlatma gönderimi başlatılıyor...")
                
                async with pool.acquire() as conn:
                    # 48 saattir aktif olmayan ve son 48 saatte winback almamış kullanıcılar
                    inactive_users = await conn.fetch('''
                        SELECT user_id FROM users
                        WHERE is_active = TRUE
                          AND is_banned = FALSE
                          AND last_activity_at < (CURRENT_TIMESTAMP - INTERVAL '48 hours')
                          AND (last_winback_at IS NULL OR last_winback_at < (CURRENT_TIMESTAMP - INTERVAL '48 hours'))
                        ORDER BY last_activity_at ASC
                        LIMIT 500
                    ''')
                
                if inactive_users:
                    logger.info(f"Win-back için {len(inactive_users)} kullanıcı tespit edildi.")
                    builder = InlineKeyboardBuilder()
                    builder.row(InlineKeyboardButton(text="🎰 Şans Çarkı'nı Çevir", callback_data="menu_wheel"))
                    builder.row(InlineKeyboardButton(text="🏠 Ana Menü", callback_data="menu_main"))
                    markup = builder.as_markup()
                    
                    winback_text = (
                        "✨ <b>Seni Özledik!</b>\n\n"
                        "🎁 <b>Ücretsiz Günlük Hakların ve Yeni İçerikler Seni Bekliyor!</b>\n\n"
                        "🎰 Şans Çarkı'nı çevirerek bedava jeton veya VIP üyelik kazanabilir, "
                        "arşivdeki en yeni fotoğrafları ve videoları keşfedebilirsin!\n\n"
                        "👇 <i>Hemen aşağıdaki butona basarak şansını dene:</i>"
                    )
                    
                    sent_count = 0
                    blocked_ids = []
                    success_ids = []
                    
                    for row in inactive_users:
                        uid = row['user_id']
                        try:
                            await bot.send_message(uid, winback_text, reply_markup=markup, parse_mode="HTML")
                            sent_count += 1
                            success_ids.append(uid)
                        except TelegramRetryAfter as e:
                            await asyncio.sleep(e.retry_after)
                            try:
                                await bot.send_message(uid, winback_text, reply_markup=markup, parse_mode="HTML")
                                sent_count += 1
                                success_ids.append(uid)
                            except Exception:
                                blocked_ids.append(uid)
                        except TelegramForbiddenError:
                            blocked_ids.append(uid)
                        except Exception as e:
                            err_msg = str(e).lower()
                            if "blocked" in err_msg or "deactivated" in err_msg or "chat not found" in err_msg:
                                blocked_ids.append(uid)
                                
                        await asyncio.sleep(0.05)
                        
                        if len(blocked_ids) >= 20:
                            try:
                                async with pool.acquire() as conn:
                                    await conn.execute('UPDATE users SET is_active = FALSE WHERE user_id = ANY($1::bigint[])', blocked_ids)
                                blocked_ids.clear()
                            except Exception:
                                pass
                                
                        if len(success_ids) >= 20:
                            try:
                                async with pool.acquire() as conn:
                                    await conn.execute('UPDATE users SET last_winback_at = CURRENT_TIMESTAMP WHERE user_id = ANY($1::bigint[])', success_ids)
                                success_ids.clear()
                            except Exception:
                                pass
                                
                    if blocked_ids:
                        try:
                            async with pool.acquire() as conn:
                                await conn.execute('UPDATE users SET is_active = FALSE WHERE user_id = ANY($1::bigint[])', blocked_ids)
                        except Exception:
                            pass
                            
                    if success_ids:
                        try:
                            async with pool.acquire() as conn:
                                await conn.execute('UPDATE users SET last_winback_at = CURRENT_TIMESTAMP WHERE user_id = ANY($1::bigint[])', success_ids)
                        except Exception:
                            pass
                            
                    logger.info(f"Win-back gönderimi tamamlandı: {sent_count} kişiye iletildi.")
                    
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Win-back döngüsünde hata: {e}")
            
        # 10 dakikada bir saati kontrol et
        await asyncio.sleep(600)

from aiohttp import web

async def handle_health_check(request):
    return web.Response(text="TakasBot is running! 🚀", status=200)

async def handle_readiness(request):
    pool = request.app.get("db_pool")
    if pool is None:
        return web.Response(text="Database not ready", status=503)
    try:
        async with asyncio.timeout(5):
            async with pool.acquire() as conn:
                await conn.fetchval("SELECT 1")
    except Exception:
        logger.exception("Readiness database check failed")
        return web.Response(text="Database unavailable", status=503)
    return web.Response(text="Database ready; polling status not verified", status=200)

async def handle_monitor(request):
    from runtime_health import operational
    if not operational():
        return web.Response(text='Service unavailable',status=503)
    ready=await handle_readiness(request)
    return web.Response(text='Service ready' if ready.status==200 else 'Service unavailable',status=ready.status)

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", handle_health_check)
    app.router.add_get("/health", handle_health_check)
    app.router.add_get("/ready", handle_readiness)
    app.router.add_get("/monitor", handle_monitor)
    port = int(os.getenv("PORT", 8080))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info(f"Health check web sunucusu {port} portunda başlatıldı.")
    return runner

async def main():
    if not config.BOT_TOKEN:
        logger.error("BOT_TOKEN bulunamadı! Lütfen .env dosyasını kontrol edin.")
        return

    # Render web portunu bağla (Health Check)
    web_runner = await start_web_server()

    # Veritabanına bağlan
    try:
        db_pool = await database.create_pool(config.DB_URL)
        await database.init_db(db_pool)
        web_runner.app["db_pool"] = db_pool
    except Exception as e:
        logger.error(f"Veritabanı hatası: {e}")
        await web_runner.cleanup()
        return

    # Bot ve Dispatcher nesnelerini oluştur
    bot = Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML
        )
    )
    from runtime_health import PollingHealthMiddleware
    bot.session.middleware.register(PollingHealthMiddleware())
    dp = Dispatcher(storage=PostgresStorage(db_pool), events_isolation=SimpleEventIsolation())
    
    # db_pool nesnesini handler'lara aktarabilmek için dispatcher içine koyuyoruz
    dp["db"] = db_pool

    # Middleware'ler:
    # 1. Kullanıcı aktivite ve otomatik yeniden etkinleştirme (is_active=True)
    dp.message.outer_middleware(ActivityTrackingMiddleware())
    dp.callback_query.outer_middleware(ActivityTrackingMiddleware())

    # 2. Aynı buton işlemi sürerken yinelenen tıklamaları engelle
    dp.callback_query.outer_middleware(CallbackAntiFloodMiddleware())

    # 3. Zorunlu kanal takibi ve kullanıcı kaydı
    dp.message.middleware(ForceSubMiddleware())
    dp.callback_query.middleware(ForceSubMiddleware())

    # Router'ları (işleyicileri) dahil et
    dp.include_router(controls_router)
    dp.include_router(insights_router)
    dp.include_router(admin_router)
    dp.include_router(user_router)
    dp.include_router(points_router)
    dp.include_router(store_router)
    dp.include_router(vip_router)
    dp.include_router(upload_router)
    dp.include_router(download_router)
    dp.include_router(moderation_router)
    dp.include_router(menu_router)
    dp.include_router(topic_router)
    dp.include_router(ticket_router)

    logger.info("Bot başlatılıyor...")
    
    # Win-back arka plan görevini başlat
    winback_task = asyncio.create_task(run_winback_worker(bot, db_pool))
    background_task = asyncio.create_task(run_worker(bot, db_pool))
    payment_task = asyncio.create_task(run_payment_reconciliation(bot, db_pool))
    backup_task = asyncio.create_task(run_backup_worker(bot, db_pool))
    
    try:
        # Telegram API geçici sunucu hatalarına (Bad Gateway vb.) karşı güvenli webhook silme döngüsü
        for attempt in range(1, 6):
            try:
                logger.info(f"Webhook siliniyor (deneme {attempt}/5)...")
                await bot.delete_webhook(drop_pending_updates=False)
                logger.info("Webhook başarıyla silindi.")
                break
            except (TelegramServerError, TelegramNetworkError) as e:
                logger.warning(f"Telegram sunucu/bağlantı hatası ({e}). 3 saniye sonra tekrar deneniyor...")
                await asyncio.sleep(3)
            except Exception as e:
                logger.warning(f"Webhook silinirken hata: {e}. 2 saniye sonra tekrar deneniyor...")
                await asyncio.sleep(2)
        else:
            logger.error("Webhook silinemedi, ancak polling yine de başlatılacak.")

        # Polling döngüsü (geçici Telegram 502/ağ kesintilerinde botun çökmesini önler)
        while True:
            try:
                logger.info("Polling başlatılıyor...")
                await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
                break
            except (TelegramServerError, TelegramNetworkError) as e:
                logger.warning(f"Telegram sunucu/ağ hatası nedeniyle polling kesildi: {e}. 5 saniye sonra yeniden bağlanılıyor...")
                await asyncio.sleep(5)
            except Exception as e:
                logger.error(f"Polling sırasında beklenmeyen hata: {e}")
                await asyncio.sleep(5)
    finally:
        await web_runner.cleanup()
        winback_task.cancel()
        background_task.cancel()
        payment_task.cancel()
        backup_task.cancel()
        await asyncio.gather(winback_task, background_task, payment_task, backup_task, return_exceptions=True)
        await db_pool.close()
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())

