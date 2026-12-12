import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from handlers import moderation
from handlers.moderation import ModeratorGuard
from payment_reconciliation import reconcile_payments
from upload_jobs import process_upload
from tests.test_critical import Pool, Context


class ReportConn:
    def __init__(self):
        self.users = set()
        self.available = True
        self.notices = []
    def transaction(self): return Context(self)
    async def fetchrow(self, sql, *args):
        return {'message_id': 44, 'is_available': self.available, 'uploader_id': 99}
    async def fetchval(self, sql, *args):
        if 'user_seen_media' in sql: return 1
        if 'INSERT INTO media_reports' in sql:
            uid = args[1]
            if uid in self.users: return None
            self.users.add(uid)
            return uid
        if 'COUNT(*) FROM media_reports' in sql: return len(self.users)
        return None
    async def execute(self, sql, *args):
        if 'is_available = FALSE' in sql: self.available = False


def report_call(user):
    return SimpleNamespace(data='rep_spam_44', from_user=SimpleNamespace(id=user),
                           answer=AsyncMock(), message=SimpleNamespace(delete=AsyncMock()))


class FlowsTest(unittest.IsolatedAsyncioTestCase):
    async def test_five_unique_reports_do_not_hide(self):
        conn = ReportConn()
        with patch.object(moderation, 'enqueue', AsyncMock()) as queue:
            for user in (1, 2, 3, 4):
                await moderation.handle_report_reason(report_call(user), Pool(conn))
                self.assertTrue(conn.available)
            await moderation.handle_report_reason(report_call(1), Pool(conn))
            self.assertTrue(conn.available)
            await moderation.handle_report_reason(report_call(5), Pool(conn))
            self.assertTrue(conn.available)
            self.assertEqual(len(conn.users), 5)
            self.assertEqual(sum(c.args[2] == 'user_notice' for c in queue.await_args_list), 0)

    async def test_unseen_user_cannot_report(self):
        conn = ReportConn()
        async def fetchval(sql, *args): return None
        conn.fetchval = fetchval
        with patch.object(moderation, 'enqueue', AsyncMock()) as queue:
            await moderation.handle_report_reason(report_call(6), Pool(conn))
            queue.assert_not_awaited()
            self.assertTrue(conn.available)

    async def test_moderation_requires_role(self):
        conn = SimpleNamespace(fetchval=AsyncMock(return_value=False))
        event = SimpleNamespace(data='case_delete_44', from_user=SimpleNamespace(id=789), answer=AsyncMock(), message=SimpleNamespace(chat=SimpleNamespace(id=moderation.config.LOG_CHANNEL_ID)))
        handler = AsyncMock()
        with patch.object(moderation.config, 'ADMIN_ID', 999):
            await ModeratorGuard()(handler, event, {'db': Pool(conn)})
        handler.assert_not_awaited()
        event.answer.assert_awaited_once()

    async def test_moderator_cannot_use_owner_controls(self):
        conn = SimpleNamespace(fetchval=AsyncMock(return_value=True))
        event = SimpleNamespace(data='case_admin_44', from_user=SimpleNamespace(id=789), answer=AsyncMock(), message=SimpleNamespace(chat=SimpleNamespace(id=moderation.config.LOG_CHANNEL_ID)))
        handler = AsyncMock()
        with patch.object(moderation.config, 'ADMIN_ID', 999):
            await ModeratorGuard()(handler, event, {'db': Pool(conn)})
        handler.assert_not_awaited()
        event.answer.assert_awaited_once()

    async def test_untrusted_invoice_price_is_rejected(self):
        from handlers import store
        call = SimpleNamespace(data='buy_spin_20_1', answer=AsyncMock(),
            bot=SimpleNamespace(send_invoice=AsyncMock()))
        conn = SimpleNamespace(fetchval=AsyncMock(return_value=340))
        await store.buy_spin_invoice(call, Pool(conn))
        call.bot.send_invoice.assert_not_awaited()
        call.answer.assert_awaited_once()

    async def test_committed_upload_receipt_is_not_sent_again(self):
        conn = SimpleNamespace(fetchval=AsyncMock(return_value='{"status":"uploaded","photo":1,"video":0}'))
        bot = SimpleNamespace(send_photo=AsyncMock())
        result = await process_upload(bot, Pool(conn), 'upload:1:2', {})
        self.assertEqual(result['status'], 'uploaded')
        bot.send_photo.assert_not_awaited()

    async def test_upload_success_records_receipt_and_reward(self):
        now = datetime.now()
        conn = SimpleNamespace(transaction=lambda: Context(None), execute=AsyncMock(),
            fetchval=AsyncMock(side_effect=[None, None, 100, None, None, None, 123]),
            fetchrow=AsyncMock(return_value={'is_banned': False, 'warnings': 0, 'is_mod': False,
                'upload_limit_override': None, 'vip_until': None, 'last_upload_date': now.date(), 'uploads_today': 99}))
        bot = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(message_id=77)))
        payload = {'file_id':'f', 'file_hash':'h', 'media_type':'photo', 'user_id':1,
                   'category':'test', 'main_category':'nsfw'}
        with patch('upload_jobs.award_media_tokens', AsyncMock(return_value=(1, 0))):
            result = await process_upload(bot, Pool(conn), 'upload:1:2', payload)
        self.assertEqual(result, {'status':'uploaded', 'photo':1, 'video':0})
        bot.send_photo.assert_awaited_once()
        self.assertTrue(any('INSERT INTO upload_receipts' in c.args[0] for c in conn.execute.await_args_list))

    async def test_normal_upload_limit_denies_without_sending(self):
        now = datetime.now()
        conn = SimpleNamespace(transaction=lambda: Context(None), execute=AsyncMock(),
            fetchval=AsyncMock(side_effect=[None, None, 100, None, None, None]),
            fetchrow=AsyncMock(return_value={'is_banned':False, 'warnings':0, 'is_mod':False,
                'upload_limit_override': None, 'vip_until':None, 'last_upload_date':now.date(), 'uploads_today':100}))
        bot = SimpleNamespace(send_photo=AsyncMock())
        payload = {'file_id':'f', 'file_hash':'h', 'media_type':'photo', 'user_id':1,
                   'category':'test', 'main_category':'nsfw'}
        with patch('upload_jobs.config.ADMIN_ID', 999):
            result = await process_upload(bot, Pool(conn), 'upload:1:2', payload)
        self.assertEqual(result['status'], 'limit')
        bot.send_photo.assert_not_awaited()

    async def test_vip_upload_above_100_is_allowed(self):
        now = datetime.now()
        conn = SimpleNamespace(transaction=lambda: Context(None), execute=AsyncMock(),
            fetchval=AsyncMock(side_effect=[None, None, 100, None, None, None, 123]),
            fetchrow=AsyncMock(return_value={'is_banned':False, 'warnings':0, 'is_mod':False,
                'upload_limit_override': None, 'vip_until':now + timedelta(days=1), 'last_upload_date':now.date(), 'uploads_today':1000}))
        bot = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(message_id=77)))
        payload = {'file_id':'f', 'file_hash':'h', 'media_type':'photo', 'user_id':1,
                   'category':'test', 'main_category':'nsfw'}
        with patch('upload_jobs.award_media_tokens', AsyncMock(return_value=(1, 0))):
            result = await process_upload(bot, Pool(conn), 'upload:1:2', payload)
        self.assertEqual(result['status'], 'uploaded')
        bot.send_photo.assert_awaited_once()

    async def test_reconcile_new_incoming_invoice_only(self):
        now = datetime.now(timezone.utc)
        conn = SimpleNamespace(fetchrow=AsyncMock(return_value={'activated_at': now-timedelta(hours=1), 'checked_at': now-timedelta(minutes=1)}), execute=AsyncMock())
        user = SimpleNamespace(id=9)
        incoming = SimpleNamespace(date=now, id='c1', amount=10,
            source=SimpleNamespace(transaction_type='invoice_payment', invoice_payload='spin_1', user=user))
        outgoing = SimpleNamespace(date=now, id='c2', amount=10, source=None)
        bot = SimpleNamespace(get_star_transactions=AsyncMock(return_value=SimpleNamespace(transactions=[incoming, outgoing])), send_message=AsyncMock())
        with patch('payment_reconciliation.apply_payment', AsyncMock(return_value='ok')) as apply:
            await reconcile_payments(bot, Pool(conn))
        apply.assert_awaited_once()
        self.assertEqual(apply.await_args.args[0].telegram_payment_charge_id, 'c1')
        bot.send_message.assert_awaited_once()

if __name__ == '__main__': unittest.main()
