import asyncio
import logging
from html import escape

from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)
_tasks = {}


async def refresh_progress(bot, pool, payload):
    session = payload['session']
    async with pool.acquire() as conn:
        closed = await conn.fetchval('SELECT 1 FROM closed_upload_sessions WHERE session_id=$1', session)
        if closed:
            return
        row = await conn.fetchrow('''SELECT COUNT(*) AS total,
            COUNT(*) FILTER (WHERE status IN ('pending','running')) AS waiting,
            COUNT(*) FILTER (WHERE status='failed') AS failed,
            COUNT(*) FILTER (WHERE result->>'status'='uploaded') AS uploaded,
            COUNT(*) FILTER (WHERE result->>'status'='duplicate') AS duplicates,
            COUNT(*) FILTER (WHERE result->>'status'='blocked') AS blocked,
            COUNT(*) FILTER (WHERE result->>'status' IN ('limit','banned')) AS rejected
            FROM background_jobs WHERE kind='upload' AND payload->>'session'=$1
              AND payload->>'user_id'=$2''', session, str(payload['user_id']))
    text = (f"📤 <b>Yükleme Durumu — {escape(payload['category'])}</b>\n\n"
            f"📦 Toplam: <b>{row['total']}</b>\n"
            f"⏳ Sırada: <b>{row['waiting']}</b>\n"
            f"✅ Eklenen: <b>{row['uploaded']}</b>\n"
            f"🔁 Tekrar: <b>{row['duplicates']}</b>\n"
            f"⛔ Engellenmiş: <b>{row['blocked']}</b>\n"
            f"⛔ Limit / hesap engeli: <b>{row['rejected']}</b>\n"
            f"⚠️ Hatalı: <b>{row['failed']}</b>\n\n"
            "Gönderiminiz bittiyse aşağıdaki butondan sonucu alabilirsiniz.")
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='✅ Yüklemeyi Tamamla', callback_data='upload_done')],
        [InlineKeyboardButton(text='🔙 Ana Menü', callback_data='menu_main')],
    ])
    try:
        await bot.edit_message_text(chat_id=int(payload['user_id']), message_id=int(payload['prompt_msg_id']),
                                    text=text, reply_markup=markup, parse_mode='HTML')
    except TelegramBadRequest as exc:
        if 'message is not modified' not in str(exc).lower():
            logger.warning('Upload progress update rejected: %s', exc)
    except TelegramRetryAfter as exc:
        logger.warning('Upload progress update rate limited: %s', exc.retry_after)
    except Exception:
        logger.exception('Upload progress update failed')


def schedule_progress(bot, pool, payload):
    if not payload.get('prompt_msg_id') or not payload.get('session'):
        return
    key = payload['session']
    if key in _tasks:
        _tasks[key]['dirty'] = True
        return
    entry = {'dirty': False, 'task': None}
    _tasks[key] = entry
    async def update():
        try:
            while True:
                entry['dirty'] = False
                await asyncio.sleep(2)
                await refresh_progress(bot, pool, payload)
                if not entry['dirty']:
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('Upload progress task failed')
        finally:
            if _tasks.get(key) is entry:
                _tasks.pop(key, None)
    entry['task'] = asyncio.create_task(update())


async def cancel_progress(session):
    entry = _tasks.pop(session, None)
    if entry and entry['task']:
        entry['task'].cancel()
        await asyncio.gather(entry['task'], return_exceptions=True)
