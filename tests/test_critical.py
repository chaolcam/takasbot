import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from handlers import download, store, vip
from middlewares import ForceSubMiddleware, CallbackAntiFloodMiddleware
from aiogram.types import Message, User, Chat, SuccessfulPayment, CallbackQuery


class Context:
    def __init__(self, value): self.value = value
    async def __aenter__(self): return self.value
    async def __aexit__(self, *args): return False


class PaymentConn:
    def __init__(self): self.charges = set(); self.balance = 0
    def transaction(self): return Context(self)
    async def fetchval(self, query, *args):
        charge = args[0]
        if charge in self.charges: return None
        self.charges.add(charge)
        return charge
    async def execute(self, query, *args):
        if 'nsfw_photo_tokens = COALESCE' in query: self.balance += args[0]
    async def fetchrow(self, query, *args): return None


class Pool:
    def __init__(self, conn): self.conn = conn
    def acquire(self): return Context(self.conn)


class DownloadConn:
    def __init__(self): self.balance = 2; self.seen = []
    def transaction(self): return Context(self)
    async def fetchrow(self, query, *args):
        if 'FOR UPDATE' in query:
            return {'nsfw_photo_tokens': self.balance, 'nsfw_video_tokens': 0,
                    'vip_until': None, 'free_pulls_today': 0, 'vip_started_at': None,
                    'last_free_pull_day': -1, 'last_free_pull_date': None, 'is_mod': False}
        return {'nsfw_photo_tokens': self.balance, 'nsfw_video_tokens': 0}
    async def fetch(self, query, *args): return [{'message_id': 1}, {'message_id': 2}]
    async def execute(self, query, *args):
        if 'INSERT INTO user_seen_media' in query: self.seen.append(args[1])
        if 'nsfw_photo_tokens = nsfw_photo_tokens -' in query: self.balance -= args[1]


class FixesTest(unittest.IsolatedAsyncioTestCase):
    async def test_payment_processed_only_once(self):
        conn = PaymentConn()
        payment = SimpleNamespace(invoice_payload='token_nsfw_photo_5', currency='XTR',
                                  telegram_payment_charge_id='charge', total_amount=10)
        msg = SimpleNamespace(successful_payment=payment, from_user=SimpleNamespace(id=42),
                              answer=AsyncMock(), bot=SimpleNamespace(send_message=AsyncMock()))
        await store.on_successful_payment(msg, Pool(conn))
        await store.on_successful_payment(msg, Pool(conn))
        self.assertEqual(conn.balance, 5)
        self.assertEqual(msg.answer.await_count, 1)

    async def test_failed_delivery_is_not_charged_or_seen(self):
        conn = DownloadConn()
        bot = SimpleNamespace(copy_message=AsyncMock(side_effect=[None, RuntimeError('failure')]),
                              get_me=AsyncMock(return_value=SimpleNamespace(username='bot')),
                              send_message=AsyncMock())
        state = SimpleNamespace(clear=AsyncMock())
        message = SimpleNamespace(answer=AsyncMock())
        with patch.object(download, 'get_profile_text', AsyncMock(return_value='profile')):
            await download.execute_bulk_download(message, 42, 2, 'cat', 'photo', 'nsfw', Pool(conn), state, bot)
        self.assertEqual(conn.balance, 1)
        self.assertEqual(conn.seen, [1])

    async def test_vip_shared_quota(self):
        conn = SimpleNamespace(fetchval=AsyncMock(side_effect=[17, 30, 0]))
        now = datetime.now(); started = now - timedelta(hours=25)
        remaining, day = await vip.vip_remaining(conn, 42, started, now)
        self.assertEqual((remaining, day), (13, 1))
        self.assertIn('SUM(', conn.fetchval.await_args_list[0].args[0])

    async def test_middleware_does_not_rerun_failed_handler(self):
        user = User(id=42, is_bot=False, first_name='Test')
        msg = Message(message_id=1, date=datetime.now(), chat=Chat(id=42, type='private'), from_user=user, text='hello')
        conn = SimpleNamespace(execute=AsyncMock(), fetchval=AsyncMock(return_value=False))
        handler = AsyncMock(side_effect=RuntimeError('handler failed'))
        with patch('middlewares.CHANNELS', []):
            with self.assertRaisesRegex(RuntimeError, 'handler failed'):
                await ForceSubMiddleware()(handler, msg, {'db': Pool(conn)})
        self.assertEqual(handler.await_count, 1)

    async def test_sequential_button_actions_have_no_fixed_wait(self):
        user = User(id=42, is_bot=False, first_name='Test')
        event = CallbackQuery(id='1', from_user=user, chat_instance='test', data='menu_main')
        handler = AsyncMock(return_value='ok')
        middleware = CallbackAntiFloodMiddleware()
        self.assertEqual(await middleware(handler, event, {}), 'ok')
        self.assertEqual(await middleware(handler, event, {}), 'ok')
        self.assertEqual(handler.await_count, 2)

    async def test_vip_failed_delivery_does_not_record_seen_or_charge(self):
        now = datetime.now()
        conn = SimpleNamespace(transaction=lambda: Context(None),
            fetchrow=AsyncMock(side_effect=[{'vip_until': now + timedelta(days=1), 'vip_started_at': now}, {'message_id': 7}]),
            fetchval=AsyncMock(side_effect=[0, 30, 0]), execute=AsyncMock())
        call = SimpleNamespace(from_user=SimpleNamespace(id=42), data='vip_dl_photo_cat',
            bot=SimpleNamespace(copy_message=AsyncMock(side_effect=RuntimeError('failed'))), answer=AsyncMock())
        await vip.vip_download_media_item(call, Pool(conn))
        conn.execute.assert_not_awaited()
        call.answer.assert_awaited_once()

    async def test_successful_payment_bypasses_membership(self):
        user = User(id=42, is_bot=False, first_name='Test')
        payment = SuccessfulPayment(currency='XTR', total_amount=1, invoice_payload='spin_1', telegram_payment_charge_id='c', provider_payment_charge_id='p')
        msg = Message(message_id=1, date=datetime.now(), chat=Chat(id=42, type='private'), from_user=user, successful_payment=payment)
        handler = AsyncMock(return_value='ok')
        self.assertEqual(await ForceSubMiddleware()(handler, msg, {}), 'ok')
        handler.assert_awaited_once()

if __name__ == '__main__': unittest.main()

