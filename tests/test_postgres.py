"""Real local PostgreSQL integration tests. Never connect this suite to a remote DB."""
import asyncio
import os
import unittest
import uuid
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlparse

import asyncpg
import database
from background_jobs import claim_job, complete_job, enqueue, run_worker, update_report_card, update_takedown_card
from upload_progress import refresh_progress
from fsm_storage import PostgresStorage
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import Message, Chat, User
from middlewares import ForceSubMiddleware
from handlers import download, moderation, store, ticket, admin, vip, user as user_handlers
from economy import DEFAULT_SETTINGS, get_prices
from admin_panel import apply_admin_input, toggle_force
from points_market import points_buy, points_menu, points_offer
from utils import get_profile_text
from upload_jobs import process_upload

TEST_URL = os.environ.get('TAKAS_TEST_DATABASE_URL', '')
parsed = urlparse(TEST_URL)
if TEST_URL and (parsed.hostname not in ('127.0.0.1', 'localhost', '::1') or parsed.path != '/takasbot_test'):
    raise RuntimeError('Integration tests require a local database named takasbot_test')


@unittest.skipUnless(TEST_URL, 'Set TAKAS_TEST_DATABASE_URL to an isolated local PostgreSQL')
class PostgresIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pool = await asyncpg.create_pool(TEST_URL, min_size=1, max_size=5, statement_cache_size=0)
        await database.init_db(self.pool)
        async with self.pool.acquire() as conn:
            await conn.execute('''TRUNCATE category_stockouts, report_decisions, media_reports, report_cases, blocked_media_hashes,
                background_jobs, upload_receipts, fsm_storage, processed_payments, transaction_logs,
                user_seen_media, media_hashes, vip_media_hashes, user_vip_category_pulls, takedown_requests,
                closed_upload_sessions, points_orders, admin_audit, user_promo_codes, promo_codes, users CASCADE''')
            await conn.executemany('UPDATE app_settings SET value=$2 WHERE key=$1', list(DEFAULT_SETTINGS.items()))

    async def asyncTearDown(self):
        await self.pool.close()

    async def add_user(self, uid, tokens=0):
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id, nsfw_photo_tokens) VALUES ($1, $2)', uid, tokens)

    async def prepare_broadcast_recipients(self):
        for uid in (1, 2, 3, 4):
            await self.add_user(uid)
        async with self.pool.acquire() as conn:
            await conn.execute('UPDATE users SET is_active=FALSE WHERE user_id=3')
            await conn.execute('UPDATE users SET is_banned=TRUE WHERE user_id=4')

    async def assert_broadcast_delivered(self, expected_text):
        async with self.pool.acquire() as conn:
            jobs = await conn.fetch("SELECT kind,status,payload FROM background_jobs ORDER BY id")
        self.assertEqual(len(jobs), 2)
        payloads = [json.loads(job['payload']) for job in jobs]
        self.assertEqual({p['user_id'] for p in payloads}, {1, 2})
        self.assertEqual(len({p['broadcast_id'] for p in payloads}), 1)
        self.assertTrue(all(job['kind'] == 'broadcast' and job['status'] == 'pending' for job in jobs))
        self.assertTrue(all(p['text'] == expected_text for p in payloads))
        bot = SimpleNamespace(send_message=AsyncMock())
        worker = asyncio.create_task(run_worker(bot, self.pool))
        try:
            async with asyncio.timeout(8):
                while True:
                    async with self.pool.acquire() as conn:
                        done = await conn.fetchval("SELECT COUNT(*) FROM background_jobs WHERE status='done'")
                    if done == 2:
                        break
                    await asyncio.sleep(0.05)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        self.assertEqual(bot.send_message.await_count, 2)
        self.assertEqual({call.args[0] for call in bot.send_message.await_args_list}, {1, 2})
        for call in bot.send_message.await_args_list:
            self.assertEqual(call.args[1], expected_text)
            self.assertEqual(call.kwargs['parse_mode'], 'HTML')

    async def test_panel_announcement_reaches_queue_and_worker(self):
        from admin_panel import receive_admin_input, confirm_announcement
        await self.prepare_broadcast_recipients()
        data = {'admin_action': 'announce'}
        async def update_data(**values):
            data.update(values)
        state = SimpleNamespace(get_data=AsyncMock(side_effect=lambda: dict(data)),
            update_data=update_data, set_state=AsyncMock(), clear=AsyncMock())
        message = SimpleNamespace(from_user=SimpleNamespace(id=999),
            text='Yeni duyuru\nTürkçe & <örnek>', answer=AsyncMock())
        call = SimpleNamespace(from_user=SimpleNamespace(id=999), answer=AsyncMock(),
            message=SimpleNamespace(chat=SimpleNamespace(type='private'), edit_text=AsyncMock()))
        with patch('config.ADMIN_ID', 999):
            await receive_admin_input(message, state, self.pool)
            async with self.pool.acquire() as conn:
                self.assertEqual(await conn.fetchval('SELECT COUNT(*) FROM background_jobs'), 0)
            await confirm_announcement(call, state, self.pool)
        state.clear.assert_awaited_once()
        self.assertIn('2 kullanıcı', call.message.edit_text.await_args.args[0])
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM admin_audit WHERE action='broadcast'"), 1)
        await self.assert_broadcast_delivered('Yeni duyuru\nTürkçe &amp; &lt;örnek&gt;')

    async def test_command_announcement_reaches_queue_and_worker(self):
        await self.prepare_broadcast_recipients()
        text = '<b>Yeni duyuru</b>\nTürkçe &amp; açıklama'
        message = SimpleNamespace(from_user=SimpleNamespace(id=999),
            html_text='/duyuru ' + text, answer=AsyncMock())
        with patch('config.ADMIN_ID', 999):
            await admin.cmd_duyuru(message, self.pool)
        self.assertIn('2 kullanıcı', message.answer.await_args.args[0])
        await self.assert_broadcast_delivered(text)

    async def test_migration_is_repeatable(self):
        await database.init_db(self.pool)
        async with self.pool.acquire() as conn:
            self.assertTrue(await conn.fetchval("SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'media_hashes' AND column_name = 'is_available')"))

    async def test_startup_and_shutdown_use_isolated_database(self):
        import main as app
        fake_bot = SimpleNamespace(delete_webhook=AsyncMock(), session=SimpleNamespace(close=AsyncMock(),middleware=SimpleNamespace(register=lambda middleware: None)),
            get_star_transactions=AsyncMock(return_value=SimpleNamespace(transactions=[])))
        runner = SimpleNamespace(app={}, cleanup=AsyncMock())
        with patch.object(app.config, 'BOT_TOKEN', 'test-token'), patch.object(app.config, 'DB_URL', TEST_URL), \
             patch.object(app, 'Bot', return_value=fake_bot), patch.object(app, 'start_web_server', AsyncMock(return_value=runner)), \
             patch.object(app.Dispatcher, 'start_polling', AsyncMock()):
            await asyncio.wait_for(app.main(), 5)
        fake_bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=False)
        runner.cleanup.assert_awaited_once()
        fake_bot.session.close.assert_awaited_once()

    async def test_vip30_price_upgrade_only_once_preserves_later_changes(self):
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM app_migrations WHERE migration_key='vip30_points_default_1500'")
            await conn.execute("UPDATE app_settings SET value=700 WHERE key='points_vip_30'")
        await database.init_db(self.pool)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT value FROM app_settings WHERE key='points_vip_30'"),1500)
            await conn.execute("UPDATE app_settings SET value=700 WHERE key='points_vip_30'")
        await database.init_db(self.pool)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT value FROM app_settings WHERE key='points_vip_30'"),700)

    async def test_historical_points_backfill_and_future_threshold_once(self):
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,total_stars_spent) VALUES (1,250)')
        await database.init_db(self.pool)
        await database.init_db(self.pool)
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow('SELECT points_balance,points_credited_steps FROM users WHERE user_id=1')
            self.assertEqual((row['points_balance'],row['points_credited_steps']), (100,2))
        payment = SimpleNamespace(invoice_payload='spin_1',currency='XTR',telegram_payment_charge_id='newcharge',total_amount=50)
        await asyncio.gather(store.apply_payment(payment,1,self.pool),store.apply_payment(payment,1,self.pool))
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow('SELECT points_balance,points_credited_steps,total_stars_spent FROM users WHERE user_id=1')
            self.assertEqual((row['points_balance'],row['points_credited_steps'],row['total_stars_spent']), (150,3,300))
        await database.init_db(self.pool)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT points_balance FROM users WHERE user_id=1'),150)

    async def test_points_market_displays_requested_prices(self):
        await self.add_user(1)
        call=SimpleNamespace(from_user=SimpleNamespace(id=1),answer=AsyncMock(),message=SimpleNamespace(edit_text=AsyncMock()))
        await points_menu(call,self.pool)
        markup=call.message.edit_text.await_args.kwargs['reply_markup']
        labels=[button.text for row in markup.inline_keyboard for button in row]
        self.assertTrue(any('20 Fotoğraf' in label and '50 puan' in label for label in labels))
        self.assertTrue(any('10 Video' in label and '50 puan' in label for label in labels))
        self.assertTrue(any('3 Gün VIP' in label and '300 puan' in label for label in labels))
        self.assertTrue(any('7 Gün VIP' in label and '500 puan' in label for label in labels))
        self.assertTrue(any('30 Gün VIP' in label and '1500 puan' in label for label in labels))

    async def test_expired_points_order_cannot_charge_user(self):
        order='e'*32
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,points_balance) VALUES (1,50)')
            await conn.execute("INSERT INTO points_orders (id,user_id,product,cost,created_at) VALUES ($1,1,'photo20',50,NOW()-INTERVAL '16 minutes')",order)
        call=SimpleNamespace(data='pt_buy_'+order,from_user=SimpleNamespace(id=1),answer=AsyncMock(),message=SimpleNamespace(edit_text=AsyncMock()))
        await points_buy(call,self.pool)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT points_balance FROM users WHERE user_id=1'),50)
            self.assertEqual(await conn.fetchval('SELECT nsfw_photo_tokens FROM users WHERE user_id=1'),0)
        call.message.edit_text.assert_not_awaited()

    async def test_points_order_is_idempotent_under_concurrency(self):
        order = 'a' * 32
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,points_balance) VALUES (1,50)')
            await conn.execute("INSERT INTO points_orders (id,user_id,product,cost) VALUES ($1,1,'photo20',50)",order)
        def call(): return SimpleNamespace(data='pt_buy_'+order, from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=SimpleNamespace(edit_text=AsyncMock()))
        await asyncio.gather(points_buy(call(),self.pool),points_buy(call(),self.pool))
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow('SELECT points_balance,nsfw_photo_tokens FROM users WHERE user_id=1')
            self.assertEqual((row['points_balance'],row['nsfw_photo_tokens']), (0,20))
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM transaction_logs WHERE action_type='SPEND_POINTS'"),1)

    async def test_different_orders_cannot_overspend_points(self):
        orders = ['a'*32,'b'*32]
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,points_balance) VALUES (1,50)')
            await conn.executemany("INSERT INTO points_orders (id,user_id,product,cost) VALUES ($1,1,'video10',50)",[(o,) for o in orders])
        def call(o): return SimpleNamespace(data='pt_buy_'+o, from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=SimpleNamespace(edit_text=AsyncMock()))
        await asyncio.gather(*(points_buy(call(o),self.pool) for o in orders))
        async with self.pool.acquire() as conn:
            row=await conn.fetchrow('SELECT points_balance,nsfw_video_tokens FROM users WHERE user_id=1')
            self.assertEqual((row['points_balance'],row['nsfw_video_tokens']),(0,10))

    async def test_admin_actions_update_prices_coupons_and_user_rights(self):
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,nsfw_photo_tokens,uploads_today) VALUES (1,2,10)')
            async with conn.transaction():
                for action, raw in [('price','stars_photo_10 40'),('limits','vip 40'),('coupon_new','TEST123 25 2 1 0'),('coupon_off','TEST123'),('photo','1 +3'),('upload_limit','1 0'),('upload_reset','1'),('vip_bonus','1 +5')]:
                    await apply_admin_input(conn,999,action,raw)
            self.assertEqual((await get_prices(conn,'stars_photo_'))[10],40)
            self.assertFalse(await conn.fetchval("SELECT is_active FROM promo_codes WHERE code='TEST123'"))
            row=await conn.fetchrow('SELECT nsfw_photo_tokens,upload_limit_override,uploads_today,vip_daily_bonus FROM users WHERE user_id=1')
            self.assertEqual(tuple(row.values()),(5,0,0,5))
            self.assertEqual(await conn.fetchval('SELECT COUNT(*) FROM admin_audit'),8)

    async def test_admin_toggle_force_subscription(self):
        call=SimpleNamespace(from_user=SimpleNamespace(id=999),message=SimpleNamespace(chat=SimpleNamespace(type='private'),edit_text=AsyncMock()),answer=AsyncMock())
        with patch('config.ADMIN_ID',999):
            await toggle_force(call,self.pool)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT value FROM app_settings WHERE key='force_sub_enabled'"),0)
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM admin_audit WHERE action='force_sub'"),1)

    async def test_adjusted_star_price_is_enforced(self):
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE app_settings SET value=40 WHERE key='stars_photo_10'")
        def call(price):
            return SimpleNamespace(data=f'buy_token_nsfw_photo_10_{price}',answer=AsyncMock(),message=SimpleNamespace(chat=SimpleNamespace(id=1)),bot=SimpleNamespace(send_invoice=AsyncMock()))
        stale=call(30); await store.buy_token_invoice(stale,self.pool)
        stale.bot.send_invoice.assert_not_awaited()
        fresh=call(40); await store.buy_token_invoice(fresh,self.pool)
        fresh.bot.send_invoice.assert_awaited_once()
        self.assertEqual(fresh.bot.send_invoice.await_args.kwargs['prices'][0].amount,40)

    async def test_points_vip_prices_and_duration(self):
        for uid,(key,cost,days) in enumerate([('vip3',300,3),('vip7',500,7),('vip30',1500,30)],1):
            order = format(uid, '032x')
            async with self.pool.acquire() as conn:
                await conn.execute('INSERT INTO users (user_id,points_balance) VALUES ($1,$2)',uid,cost)
                await conn.execute('INSERT INTO points_orders (id,user_id,product,cost) VALUES ($1,$2,$3,$4)',order,uid,key,cost)
            call=SimpleNamespace(data='pt_buy_'+order,from_user=SimpleNamespace(id=uid),answer=AsyncMock(),message=SimpleNamespace(edit_text=AsyncMock()))
            start=datetime.now()
            await points_buy(call,self.pool)
            async with self.pool.acquire() as conn:
                row=await conn.fetchrow('SELECT points_balance,vip_until FROM users WHERE user_id=$1',uid)
            self.assertEqual(row['points_balance'],0)
            self.assertGreaterEqual((row['vip_until']-start).total_seconds(),days*86400-5)
            self.assertLessEqual((row['vip_until']-start).total_seconds(),days*86400+5)

    async def test_admin_vip_bonus_and_usage_reset(self):
        now=datetime.now()
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,vip_until,vip_started_at,free_pulls_today) VALUES (1,$1,$2,3)',now+timedelta(days=1),now)
            await conn.execute("INSERT INTO user_vip_category_pulls (user_id,category,photo_pulls_today,last_pull_vip_day,last_pull_date) VALUES (1,'test',3,0,CURRENT_DATE)")
            async with conn.transaction():
                await apply_admin_input(conn,999,'vip_bonus','1 +5')
                await apply_admin_input(conn,999,'vip_reset','1')
            remaining,_=await vip.vip_remaining(conn,1,now,now)
            self.assertEqual(remaining,35)
            self.assertEqual(await conn.fetchval('SELECT free_pulls_today FROM users WHERE user_id=1'),0)
            self.assertEqual(await conn.fetchval('SELECT COUNT(*) FROM user_vip_category_pulls WHERE user_id=1'),0)

    async def test_zero_upload_limit_rejects_first_upload(self):
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,upload_limit_override,uploads_today,last_upload_date) VALUES (1,0,0,NULL)')
        bot=SimpleNamespace(send_photo=AsyncMock())
        payload={'file_id':'f','file_hash':'h','media_type':'photo','user_id':1,'category':'test','main_category':'nsfw'}
        with patch('upload_jobs.config.ADMIN_ID',999):
            result=await process_upload(bot,self.pool,'upload-test',payload)
        self.assertEqual(result['status'],'limit')
        bot.send_photo.assert_not_awaited()

    async def test_force_subscription_disabled_skips_channel_checks(self):
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id) VALUES (1)')
            await conn.execute("UPDATE app_settings SET value=0 WHERE key='force_sub_enabled'")
        bot=SimpleNamespace(get_chat_member=AsyncMock())
        event=Message(message_id=1,date=datetime.now(),chat=Chat(id=1,type='private'),from_user=User(id=1,is_bot=False,first_name='Test'),text='hello').as_(bot)
        handler=AsyncMock(return_value='ok')
        with patch('config.ADMIN_ID',999):
            result=await ForceSubMiddleware()(handler,event,{'db':self.pool})
        self.assertEqual(result,'ok')
        bot.get_chat_member.assert_not_awaited()

    async def test_panel_coupon_can_be_redeemed_then_disabled(self):
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id) VALUES (1),(2)')
            async with conn.transaction():
                await apply_admin_input(conn,999,'coupon_new','SAVE123 2 5 2 0')
        msg=SimpleNamespace(text='/kod SAVE123',from_user=SimpleNamespace(id=1),answer=AsyncMock())
        await user_handlers.cmd_kod(msg,self.pool)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT nsfw_photo_tokens FROM users WHERE user_id=1'),5)
            async with conn.transaction():
                await apply_admin_input(conn,999,'coupon_off','SAVE123')
        second=SimpleNamespace(text='/kod SAVE123',from_user=SimpleNamespace(id=2),answer=AsyncMock())
        await user_handlers.cmd_kod(second,self.pool)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT nsfw_photo_tokens FROM users WHERE user_id=2'),0)

    async def test_points_order_cannot_be_used_by_other_user(self):
        order='d'*32
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,points_balance) VALUES (1,50),(2,50)')
            await conn.execute("INSERT INTO points_orders (id,user_id,product,cost) VALUES ($1,1,'photo20',50)",order)
        call=SimpleNamespace(data='pt_buy_'+order,from_user=SimpleNamespace(id=2),answer=AsyncMock(),message=SimpleNamespace(edit_text=AsyncMock()))
        await points_buy(call,self.pool)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT points_balance FROM users WHERE user_id=1'),50)
            self.assertEqual(await conn.fetchval('SELECT points_balance FROM users WHERE user_id=2'),50)
        call.message.edit_text.assert_not_awaited()

    async def test_profile_displays_current_points_and_vip_limits(self):
        now=datetime.now()
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,points_balance,vip_until,vip_started_at,vip_daily_bonus) VALUES (1,150,$1,$2,10)',now+timedelta(days=1),now)
        bot=SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username='testbot')))
        text=await get_profile_text(1,self.pool,bot)
        self.assertIn('Puan: <b>150</b>',text)
        self.assertIn('40/40',text)
        self.assertIn('Sınırsız',text)

    async def test_configured_vip_limit_and_bonus_are_used(self):
        now=datetime.now()
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,vip_daily_bonus) VALUES (1,5)')
            await conn.execute("UPDATE app_settings SET value=40 WHERE key='vip_daily_limit'")
            remaining,_=await vip.vip_remaining(conn,1,now,now)
        self.assertEqual(remaining,45)

    async def test_dashboard_shows_daily_metrics(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO users (user_id) VALUES (1)")
            await conn.execute("INSERT INTO upload_receipts (job_key,result) VALUES ('x', '{\"status\":\"uploaded\"}'::jsonb)")
            await conn.execute("INSERT INTO user_seen_media (user_id,message_id) VALUES (1,42)")
            await conn.execute("INSERT INTO processed_payments (charge_id,user_id,payload,amount) VALUES ('pay',1,'spin_1',20)")
            await conn.execute("INSERT INTO takedown_requests (user_id,details) VALUES (1,'test request')")
        text = await admin.dashboard_text(self.pool)
        self.assertIn('Yüklenen: <b>1</b>', text)
        self.assertIn('Teslim edilen: <b>1</b>', text)
        self.assertIn('20 Yıldız', text)
        self.assertIn('Açık kaldırma talebi: <b>1</b>', text)

    async def test_takedown_submission_status_and_notification(self):
        state = SimpleNamespace(clear=AsyncMock())
        msg = SimpleNamespace(text='https://example.com/content', caption=None, from_user=SimpleNamespace(id=1), answer=AsyncMock())
        with patch('config.LOG_CHANNEL_ID', 777), patch('config.ADMIN_ID', 999):
            await ticket.submit_takedown(msg, state, self.pool)
            async with self.pool.acquire() as conn:
                request_id = await conn.fetchval('SELECT id FROM takedown_requests WHERE user_id=1')
            self.assertIsNotNone(request_id)
            call = SimpleNamespace(data=f'takedown_review_{request_id}', message=SimpleNamespace(chat=SimpleNamespace(id=777)), from_user=SimpleNamespace(id=999), answer=AsyncMock())
            await ticket.decide_takedown(call, self.pool)
            async with self.pool.acquire() as conn:
                self.assertEqual(await conn.fetchval('SELECT status FROM takedown_requests WHERE id=$1', request_id), 'review')
                self.assertEqual(await conn.fetchval("SELECT count(*) FROM background_jobs WHERE kind='user_notice'"), 1)
            bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=55)))
            await update_takedown_card(bot, self.pool, request_id)
            self.assertFalse(bot.send_message.await_args.kwargs['protect_content'])
            self.assertIn('İnceleniyor', bot.send_message.await_args.args[1])

    async def test_upload_progress_shows_counts_and_stops_when_closed(self):
        payload = {'session':'abc', 'user_id':1, 'category':'test', 'prompt_msg_id':17}
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO background_jobs (job_key,kind,payload,status,result) VALUES ('a','upload',$1::jsonb,'done','{\"status\":\"uploaded\"}'::jsonb),('b','upload',$1::jsonb,'pending',NULL),('c','upload',$1::jsonb,'done','{\"status\":\"duplicate\"}'::jsonb)", json.dumps(payload))
        bot = SimpleNamespace(edit_message_text=AsyncMock())
        await refresh_progress(bot, self.pool, payload)
        text = bot.edit_message_text.await_args.kwargs['text']
        self.assertIn('Sırada: <b>1</b>', text)
        self.assertIn('Eklenen: <b>1</b>', text)
        self.assertIn('Tekrar: <b>1</b>', text)
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO closed_upload_sessions (session_id) VALUES ('abc')")
        await refresh_progress(bot, self.pool, payload)
        self.assertEqual(bot.edit_message_text.await_count, 1)

    async def test_report_decision_and_preview_in_admin_chat(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type,is_available) VALUES ('x',99,44,'test','nsfw','photo',false)")
            await conn.execute("INSERT INTO report_cases (message_id,status,last_action) VALUES (44,'hidden','auto_hidden')")
        with patch('config.LOG_CHANNEL_ID', 777):
            call = SimpleNamespace(data='recover_0_44', from_user=SimpleNamespace(id=999), answer=AsyncMock())
            with patch('config.ADMIN_ID',999):
                await moderation.recover_content(call, self.pool)
            async with self.pool.acquire() as conn:
                case = await conn.fetchrow('SELECT status,last_action,decided_by FROM report_cases WHERE message_id=44')
                self.assertEqual((case['status'],case['last_action'],case['decided_by']), ('restored','restore',999))
            bot = SimpleNamespace(copy_message=AsyncMock(return_value=SimpleNamespace(message_id=55)))
            await update_report_card(bot, self.pool, 44)
            self.assertIn('Yönetici yeniden açtı', bot.copy_message.await_args.kwargs['caption'])
            preview = SimpleNamespace(data='case_preview_44', message=SimpleNamespace(chat=SimpleNamespace(id=777)), bot=SimpleNamespace(copy_message=AsyncMock()), answer=AsyncMock())
            await moderation.process_report_case(preview, self.pool)
            self.assertFalse(preview.bot.copy_message.await_args.kwargs['protect_content'])

    async def test_upgrade_legacy_schema_preserves_existing_data(self):
        schema = 'legacy_upgrade_' + uuid.uuid4().hex
        async with self.pool.acquire() as conn:
            await conn.execute(f'CREATE SCHEMA "{schema}"')
        old_pool = await asyncpg.create_pool(TEST_URL, min_size=1, max_size=2,
            statement_cache_size=0, server_settings={'search_path':schema})
        try:
            async with old_pool.acquire() as conn:
                await conn.execute('''CREATE TABLE IF NOT EXISTS users (
                    user_id BIGINT PRIMARY KEY, username TEXT, first_name TEXT,
                    tokens INTEGER DEFAULT 0, video_tokens INTEGER DEFAULT 0,
                    warnings INTEGER DEFAULT 0, is_banned BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
                await conn.execute('''CREATE TABLE IF NOT EXISTS media_hashes (
                    id SERIAL PRIMARY KEY, file_hash TEXT UNIQUE NOT NULL,
                    uploader_id BIGINT NOT NULL, message_id INTEGER, category TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
                await conn.execute('''CREATE TABLE IF NOT EXISTS pending_media (
                    id SERIAL PRIMARY KEY, file_hash TEXT, file_id TEXT, media_type TEXT,
                    uploader_id BIGINT, category TEXT, phash TEXT, group_id TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
                await conn.execute("INSERT INTO users (user_id,tokens,video_tokens) VALUES (100,7,3) ON CONFLICT DO NOTHING")
            await database.init_db(old_pool)
            await database.init_db(old_pool)
            async with old_pool.acquire() as conn:
                row = await conn.fetchrow('SELECT normal_photo_tokens, normal_video_tokens FROM users WHERE user_id=100')
                self.assertEqual((row['normal_photo_tokens'],row['normal_video_tokens']),(7,3))
                self.assertTrue(await conn.fetchval("SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema=$1 AND table_name='pending_media' AND column_name='main_category')", schema))
        finally:
            await old_pool.close()

    async def test_five_concurrent_distinct_reports_quarantine_once(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO users (user_id) SELECT generate_series(1,5)")
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type) VALUES ('h',99,44,'test','nsfw','photo')")
            await conn.execute('INSERT INTO user_seen_media (user_id,message_id) SELECT generate_series(1,5),44')
        def call(uid):
            return SimpleNamespace(data='rep_spam_44', from_user=SimpleNamespace(id=uid), answer=AsyncMock(), message=SimpleNamespace(delete=AsyncMock()))
        await asyncio.gather(*(moderation.handle_report_reason(call(uid), self.pool) for uid in range(1,6)))
        await moderation.handle_report_reason(call(1), self.pool)
        async with self.pool.acquire() as conn:
            self.assertTrue(await conn.fetchval('SELECT is_available FROM media_hashes WHERE message_id=44'))
            self.assertEqual(await conn.fetchval('SELECT COUNT(*) FROM media_reports WHERE message_id=44 AND active'), 5)
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM background_jobs WHERE kind='user_notice'"), 0)
            self.assertEqual(await conn.fetchval("SELECT generation FROM background_jobs WHERE job_key='report:44'"), 5)

    async def test_two_downloads_cannot_spend_same_token(self):
        await self.add_user(1, 1)
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type) VALUES ('a',99,41,'test','nsfw','photo'),('b',99,42,'test','nsfw','photo')")
        bot = SimpleNamespace(copy_message=AsyncMock(), get_me=AsyncMock(return_value=SimpleNamespace(username='testbot')), send_message=AsyncMock())
        calls = [SimpleNamespace(answer=AsyncMock()), SimpleNamespace(answer=AsyncMock())]
        states = [SimpleNamespace(clear=AsyncMock()), SimpleNamespace(clear=AsyncMock())]
        with patch.object(download, 'get_home_text', AsyncMock(return_value='profile')):
            await asyncio.gather(*(download.execute_bulk_download(calls[i], 1, 1, 'test', 'photo', 'nsfw', self.pool, states[i], bot) for i in range(2)))
        self.assertEqual(bot.copy_message.await_count, 1)
        self.assertTrue(bot.copy_message.await_args.kwargs['protect_content'])
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT nsfw_photo_tokens FROM users WHERE user_id=1'), 0)

    async def test_vip_private_delivery_is_unprotected(self):
        now = datetime.now()
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,vip_until,vip_started_at) VALUES (1,$1,$2)', now + timedelta(days=1), now)
            await conn.execute("INSERT INTO vip_media_hashes (file_hash,message_id,media_type,category) VALUES ('vip',88,'photo','test')")
        bot = SimpleNamespace(copy_message=AsyncMock())
        call = SimpleNamespace(from_user=SimpleNamespace(id=1), data='vip_dl_photo_test', bot=bot,
            answer=AsyncMock(), message=SimpleNamespace(edit_text=AsyncMock(),answer=AsyncMock()))
        await vip.vip_download_media_item(call, self.pool)
        self.assertFalse(bot.copy_message.await_args.kwargs['protect_content'])

    async def test_busy_downloads_leave_pool_room_for_other_work(self):
        async with self.pool.acquire() as conn:
            await conn.execute('INSERT INTO users (user_id,nsfw_photo_tokens) SELECT generate_series(1,5),1')
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type) VALUES ('a',99,41,'test','nsfw','photo')")
        release = asyncio.Event()
        two_started = asyncio.Event()
        active = 0
        peak = 0
        async def slow_copy(**kwargs):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            if active == 2: two_started.set()
            await release.wait()
            active -= 1
        bot = SimpleNamespace(copy_message=AsyncMock(side_effect=slow_copy), get_me=AsyncMock(return_value=SimpleNamespace(username='testbot')), send_message=AsyncMock())
        calls = [SimpleNamespace(answer=AsyncMock()) for _ in range(5)]
        states = [SimpleNamespace(clear=AsyncMock()) for _ in range(5)]
        with patch.object(download, 'get_home_text', AsyncMock(return_value='profile')):
            tasks = [asyncio.create_task(download.execute_bulk_download(calls[i], i+1, 1, 'test', 'photo', 'nsfw', self.pool, states[i], bot)) for i in range(5)]
            try:
                await asyncio.wait_for(two_started.wait(), 3)
                self.assertEqual(await asyncio.wait_for(self.pool.fetchval('SELECT 1'), 1), 1)
            finally:
                release.set()
                await asyncio.gather(*tasks)
        self.assertEqual(peak, 2)
        self.assertEqual(bot.copy_message.await_count, 5)

    async def test_concurrent_duplicate_upload_awarded_once(self):
        await self.add_user(1)
        await self.add_user(2)
        bot = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(message_id=77)))
        def payload(uid): return {'file_id':'f', 'file_hash':'same', 'media_type':'photo', 'user_id':uid, 'category':'İfşa', 'main_category':'nsfw'}
        with patch('upload_jobs.award_media_tokens', AsyncMock(return_value=(1,0))) as award:
            results = await asyncio.gather(process_upload(bot, self.pool, 'one', payload(1)), process_upload(bot, self.pool, 'two', payload(2)))
        self.assertEqual(sorted(r['status'] for r in results), ['duplicate','uploaded'])
        self.assertEqual(bot.send_photo.await_count, 1)
        self.assertEqual(award.await_count, 1)

    async def test_same_payment_applied_once_concurrently(self):
        payment = SimpleNamespace(invoice_payload='token_nsfw_photo_10', currency='XTR', telegram_payment_charge_id='charge', total_amount=30)
        results = await asyncio.gather(store.apply_payment(payment, 1, self.pool), store.apply_payment(payment, 1, self.pool))
        self.assertEqual(sum(bool(x) for x in results), 1)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT nsfw_photo_tokens FROM users WHERE user_id=1'), 10)

    async def test_expired_queue_lease_is_recovered_without_stale_completion(self):
        async with self.pool.acquire() as conn:
            await enqueue(conn, 'retry:1', 'report_card', {'message_id':1})
        first = await claim_job(self.pool)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE background_jobs SET lease_until=NOW()-INTERVAL '1 second' WHERE id=$1", first['id'])
        recovered = await claim_job(self.pool)
        self.assertEqual(first['id'], recovered['id'])
        self.assertNotEqual(first['lease_token'], recovered['lease_token'])
        await complete_job(self.pool, first)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT status FROM background_jobs WHERE id=$1', first['id']), 'running')
        await complete_job(self.pool, recovered)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT status FROM background_jobs WHERE id=$1', first['id']), 'done')

    async def test_report_card_worker_creates_one_card(self):
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type) VALUES ('h',99,44,'test','nsfw','photo')")
            await conn.execute('INSERT INTO report_cases (message_id) VALUES (44)')
            await conn.execute("INSERT INTO media_reports (message_id,user_id,reason) VALUES (44,1,'spam')")
            await enqueue(conn, 'report:44', 'report_card', {'message_id':44})
        bot = SimpleNamespace(copy_message=AsyncMock(return_value=SimpleNamespace(message_id=500)))
        worker = asyncio.create_task(run_worker(bot, self.pool))
        try:
            for _ in range(50):
                async with self.pool.acquire() as conn:
                    status = await conn.fetchval("SELECT status FROM background_jobs WHERE job_key='report:44'")
                if status == 'done': break
                await asyncio.sleep(0.05)
            self.assertEqual(status, 'done')
            bot.copy_message.assert_awaited_once()
            self.assertIn('Spam/kalitesiz', bot.copy_message.await_args.kwargs['caption'])
            async with self.pool.acquire() as conn:
                self.assertEqual(await conn.fetchval('SELECT card_message_id FROM report_cases WHERE message_id=44'), 500)
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    async def test_case_warning_and_ban_controls_are_idempotent(self):
        await self.add_user(99)
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO report_cases (message_id,uploader_id) VALUES (44,99)")
        call = SimpleNamespace(from_user=SimpleNamespace(id=123), answer=AsyncMock())
        with patch('config.ADMIN_ID', 999):
            await moderation.moderate_case_user(call, self.pool, 44, 'warn')
            await moderation.moderate_case_user(call, self.pool, 44, 'warn')
            async with self.pool.acquire() as conn:
                self.assertEqual(await conn.fetchval('SELECT warnings FROM users WHERE user_id=99'), 1)
            await moderation.moderate_case_user(call, self.pool, 44, 'ban')
            await moderation.moderate_case_user(call, self.pool, 44, 'unwarn')
            async with self.pool.acquire() as conn:
                state = await conn.fetchrow('SELECT warnings,is_banned FROM users WHERE user_id=99')
                self.assertEqual((state['warnings'], state['is_banned']), (0, True))
            await moderation.moderate_case_user(call, self.pool, 44, 'unban')
            async with self.pool.acquire() as conn:
                self.assertFalse(await conn.fetchval('SELECT is_banned FROM users WHERE user_id=99'))

    async def test_category_decision_refunds_once_and_restores_under_five(self):
        for uid in (99, 1, 2, 3, 4, 5): await self.add_user(uid)
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type,is_available) VALUES ('cat1',99,44,'İfşa','nsfw','photo',false)")
            await conn.execute("INSERT INTO report_cases (message_id,uploader_id,status,last_action) VALUES (44,99,'hidden','auto_hidden')")
            await conn.executemany("INSERT INTO media_reports (message_id,user_id,reason) VALUES (44,$1,'cat')", [(i,) for i in range(1,6)])
        call = SimpleNamespace(from_user=SimpleNamespace(id=999), answer=AsyncMock())
        # category index 0 is Gizli Çekim
        await moderation.resolve_reports(call, self.pool, 44, 'cat', True, 0)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT category FROM media_hashes WHERE message_id=44'), 'Gizli Çekim')
            self.assertTrue(await conn.fetchval('SELECT is_available FROM media_hashes WHERE message_id=44'))
            self.assertEqual(await conn.fetchval('SELECT SUM(nsfw_photo_tokens) FROM users WHERE user_id BETWEEN 1 AND 5'), 5)
            self.assertEqual(await conn.fetchval('SELECT warnings FROM users WHERE user_id=99'), 0)
        await moderation.resolve_reports(call, self.pool, 44, 'cat', True, 0)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT SUM(nsfw_photo_tokens) FROM users WHERE user_id BETWEEN 1 AND 5'), 5)

    async def test_spam_video_refund_warns_once_and_fifth_warning_bans(self):
        await self.add_user(99); await self.add_user(1)
        async with self.pool.acquire() as conn:
            await conn.execute('UPDATE users SET warnings=4 WHERE user_id=99')
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type) VALUES ('v1',99,44,'İfşa','nsfw','video')")
            await conn.execute('INSERT INTO report_cases (message_id,uploader_id) VALUES (44,99)')
            await conn.execute("INSERT INTO media_reports (message_id,user_id,reason) VALUES (44,1,'spam')")
        call = SimpleNamespace(from_user=SimpleNamespace(id=999), answer=AsyncMock())
        await asyncio.gather(*(moderation.resolve_reports(call, self.pool, 44, 'spam', True) for _ in range(2)))
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval('SELECT nsfw_video_tokens FROM users WHERE user_id=1'),1)
            state=await conn.fetchrow('SELECT warnings,is_banned FROM users WHERE user_id=99')
            self.assertEqual((state['warnings'],state['is_banned']),(5,True))
            self.assertFalse(await conn.fetchval('SELECT is_available FROM media_hashes WHERE message_id=44'))

    async def test_serious_report_immediately_hides_then_reject_restores(self):
        await self.add_user(99); await self.add_user(1)
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type) VALUES ('p1',99,44,'İfşa','nsfw','photo')")
            await conn.execute('INSERT INTO user_seen_media (user_id,message_id) VALUES (1,44)')
        call = SimpleNamespace(data='rep_pedo_44', from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=SimpleNamespace(delete=AsyncMock()))
        await moderation.handle_report_reason(call, self.pool)
        async with self.pool.acquire() as conn:
            self.assertFalse(await conn.fetchval('SELECT is_available FROM media_hashes WHERE message_id=44'))
        decider = SimpleNamespace(from_user=SimpleNamespace(id=999),answer=AsyncMock())
        await moderation.resolve_reports(decider, self.pool, 44, 'pedo', False)
        async with self.pool.acquire() as conn:
            self.assertTrue(await conn.fetchval('SELECT is_available FROM media_hashes WHERE message_id=44'))
            self.assertEqual(await conn.fetchval('SELECT nsfw_photo_tokens FROM users WHERE user_id=1'),0)

    async def test_sensitive_report_card_links_to_original_without_copy(self):
        await self.add_user(99)
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type) VALUES ('s1',99,44,'İfşa','nsfw','photo')")
            await conn.execute('INSERT INTO report_cases (message_id,uploader_id) VALUES (44,99)')
            await conn.execute("INSERT INTO media_reports (message_id,user_id,reason) VALUES (44,1,'pedo')")
        bot=SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=55)), copy_message=AsyncMock())
        with patch('config.CONTENT_GROUP_ID', -100123456):
            await update_report_card(bot, self.pool, 44)
        bot.copy_message.assert_not_awaited()
        markup=bot.send_message.await_args.kwargs['reply_markup']
        urls=[button.url for row in markup.inline_keyboard for button in row if button.url]
        self.assertEqual(urls, ['https://t.me/c/123456/44'])

    async def test_owner_can_undo_spam_and_recover_in_selected_category(self):
        await self.add_user(99); await self.add_user(1)
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type) VALUES ('restore1',99,44,'İfşa','nsfw','photo')")
            await conn.execute('INSERT INTO report_cases (message_id,uploader_id) VALUES (44,99)')
            await conn.execute("INSERT INTO media_reports (message_id,user_id,reason) VALUES (44,1,'spam')")
        call=SimpleNamespace(from_user=SimpleNamespace(id=999), answer=AsyncMock())
        await moderation.resolve_reports(call,self.pool,44,'spam',True)
        async with self.pool.acquire() as conn:
            decision_id=await conn.fetchval('SELECT id FROM report_decisions WHERE message_id=44')
            self.assertEqual(await conn.fetchval('SELECT warnings FROM users WHERE user_id=99'),1)
        call.data=f'undo_{decision_id}_44'
        with patch('config.ADMIN_ID',999):
            await moderation.undo_report_decision(call,self.pool)
            call.data='recover_0_44'
            await moderation.recover_content(call,self.pool)
        async with self.pool.acquire() as conn:
            media=await conn.fetchrow('SELECT category,is_available FROM media_hashes WHERE message_id=44')
            self.assertEqual((media['category'],media['is_available']),('Gizli Çekim',True))
            self.assertEqual(await conn.fetchval('SELECT warnings FROM users WHERE user_id=99'),0)
            self.assertEqual(await conn.fetchval('SELECT nsfw_photo_tokens FROM users WHERE user_id=1'),1)

    async def test_spam_decision_keeps_sensitive_report_pending(self):
        for uid in (99,1,2): await self.add_user(uid)
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type,is_available) VALUES ('both1',99,44,'İfşa','nsfw','photo',false)")
            await conn.execute('INSERT INTO report_cases (message_id,uploader_id) VALUES (44,99)')
            await conn.execute("INSERT INTO media_reports (message_id,user_id,reason) VALUES (44,1,'spam'),(44,2,'pedo')")
        call=SimpleNamespace(from_user=SimpleNamespace(id=999),answer=AsyncMock())
        await moderation.resolve_reports(call,self.pool,44,'spam',True)
        async with self.pool.acquire() as conn:
            self.assertTrue(await conn.fetchval("SELECT active FROM media_reports WHERE message_id=44 AND reason='pedo'"))
        call.data='recover_0_44'
        with patch('config.ADMIN_ID',999): await moderation.recover_content(call,self.pool)
        async with self.pool.acquire() as conn:
            self.assertFalse(await conn.fetchval('SELECT is_available FROM media_hashes WHERE message_id=44'))

    async def test_retired_threshold_migration_keeps_sensitive_holds(self):
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM app_migrations WHERE migration_key='remove_five_report_hold_v1'")
            await conn.execute("INSERT INTO media_hashes (file_hash,uploader_id,message_id,category,main_category,media_type,is_available) VALUES ('threshold1',99,44,'İfşa','nsfw','photo',false),('threshold2',99,45,'İfşa','nsfw','photo',false)")
            await conn.execute("INSERT INTO report_cases (message_id,status,last_action) VALUES (44,'hidden','auto_hidden'),(45,'hidden','auto_hidden')")
            await conn.execute("INSERT INTO media_reports (message_id,user_id,reason) VALUES (45,1,'pedo')")
        await database.init_db(self.pool)
        async with self.pool.acquire() as conn:
            self.assertTrue(await conn.fetchval('SELECT is_available FROM media_hashes WHERE message_id=44'))
            self.assertFalse(await conn.fetchval('SELECT is_available FROM media_hashes WHERE message_id=45'))

    async def test_daily_backup_uses_one_archive_per_istanbul_day(self):
        import database_backup
        import shutil
        from datetime import timezone, timedelta
        candidate=os.path.join(os.environ.get('TEMP',''),'takasbot-pgdump','bin','pg_dump.exe') if os.name=='nt' else shutil.which('pg_dump')
        if not candidate or not os.path.exists(candidate):self.skipTest('PostgreSQL backup tools unavailable')
        async with self.pool.acquire() as conn:
            await conn.execute('UPDATE backup_state SET topic_id=123,last_success_date=NULL,last_success_at=NULL,last_error=NULL,lease_token=NULL,lease_until=NULL WHERE singleton')
        env=os.environ.copy(); env.update(PGHOST='127.0.0.1',PGPORT=str(parsed.port or 5432),PGUSER=parsed.username or 'takastest',PGPASSWORD=parsed.password or '',PGDATABASE='takasbot_test',PGSSLMODE='disable')
        bot=SimpleNamespace(send_document=AsyncMock(),create_forum_topic=AsyncMock())
        now=datetime(2026,12,13,0,0,tzinfo=timezone(timedelta(hours=3)))
        with patch.dict(os.environ,{'PG_DUMP_PATH':candidate}), patch.object(database_backup,'pg_environment',return_value=env), patch('config.CONTENT_GROUP_ID',-100123):
            self.assertTrue(await database_backup.backup_once(bot,self.pool,now))
            self.assertFalse(await database_backup.backup_once(bot,self.pool,now))
        bot.send_document.assert_awaited_once()
        async with self.pool.acquire() as conn:
            self.assertEqual(str(await conn.fetchval('SELECT last_success_date FROM backup_state WHERE singleton')),'2026-12-13')

    async def test_daily_reward_uses_short_home_not_full_profile(self):
        from handlers import menu
        await self.add_user(999)
        call=SimpleNamespace(from_user=SimpleNamespace(id=999),answer=AsyncMock(),
            bot=SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username='testbot'))),
            message=SimpleNamespace(edit_text=AsyncMock(),answer=AsyncMock()))
        with patch.object(menu,'get_home_text',AsyncMock(return_value='KISA ANA MENÜ')), patch.object(menu,'get_profile_text',AsyncMock(side_effect=AssertionError('old profile'))):
            await menu.daily_claim_handler(call,self.pool)
        self.assertIn('KISA ANA MENÜ',call.message.edit_text.await_args.args[0])

    async def test_owner_queue_and_audit_date_screens_run_on_postgres(self):
        import admin_insights
        await self.add_user(999)
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO background_jobs(job_key,kind,payload,status,last_error) VALUES ('test-notice','user_notice','{}','failed','bot was blocked by the user'),('test-delete','delete_archive','{\"message_id\":44}','failed','message cannot be deleted')")
            await conn.execute("INSERT INTO admin_audit(admin_id,action,target) VALUES(999,'example','1')")
            await conn.execute("INSERT INTO report_decisions(message_id,reason,approved,actor) VALUES(44,'spam',TRUE,999)")
        call=SimpleNamespace(data='ins_queue',from_user=SimpleNamespace(id=999),message=SimpleNamespace(chat=SimpleNamespace(type='private'),edit_text=AsyncMock()),answer=AsyncMock())
        state=SimpleNamespace(clear=AsyncMock())
        with patch('config.ADMIN_ID',999):
            await admin_insights.insights(call,self.pool,state)
            text=call.message.edit_text.await_args.args[0]
            self.assertIn('İncelenecek: 1',text);self.assertIn('Ulaşılamayan kullanıcı: 1',text)
            call.data='insaudit_today';await admin_insights.audit_by_date(call,self.pool)
            self.assertIn('example',call.message.edit_text.await_args.args[0])
            call.data='ins_audit';await admin_insights.insights(call,self.pool,state)
            self.assertIn('spam',call.message.edit_text.await_args.args[0])

    async def test_queue_report_pagination_and_demand_screens(self):
        import admin_insights
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO report_cases(message_id,status) SELECT generate_series(1,12),'open'")
            await conn.execute("INSERT INTO background_jobs(job_key,kind,payload,status) SELECT 'page-'||generate_series(1,12),'upload','{}','failed'")
            await conn.execute("INSERT INTO category_stockouts(user_id,main_category,category,media_type) VALUES(1,'nsfw','İfşa','photo')")
        call=SimpleNamespace(data='insfilter_all_0',from_user=SimpleNamespace(id=999),message=SimpleNamespace(chat=SimpleNamespace(type='private'),edit_text=AsyncMock()),answer=AsyncMock())
        with patch('config.ADMIN_ID',999):
            await admin_insights.report_filter(call,self.pool)
            keyboard=call.message.edit_text.await_args.kwargs['reply_markup']
            self.assertTrue(any(b.callback_data=='insfilter_all_1' for row in keyboard.inline_keyboard for b in row))
            call.data='insq_all_0';await admin_insights.queue_page(call,self.pool)
            keyboard=call.message.edit_text.await_args.kwargs['reply_markup']
            self.assertTrue(any(b.callback_data=='insq_all_1' for row in keyboard.inline_keyboard for b in row))
            call.data='insdemand_7';await admin_insights.category_demand(call,self.pool)
            self.assertIn('İçeriği tükenen: 1',call.message.edit_text.await_args.args[0])

    async def test_vip_profile_shows_distinct_allowances(self):
        from utils import get_vip_text
        await self.add_user(1)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE users SET vip_until=NOW()+INTERVAL '2 days',vip_started_at=NOW()-INTERVAL '1 hour' WHERE user_id=1")
        text=await get_vip_text(1,self.pool)
        self.assertIn('VIP arşivi:',text);self.assertIn('Normal arşiv ücretsiz:',text);self.assertIn('Sonraki hak yenileme:',text)

    async def test_blocked_upload_reports_blocked_not_duplicate(self):
        await self.add_user(1)
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO blocked_media_hashes(file_hash,reason) VALUES ('blocked-test','removed')")
        payload={'file_id':'x','file_hash':'blocked-test','media_type':'photo','user_id':1,'category':'İfşa','main_category':'nsfw'}
        result=await process_upload(SimpleNamespace(),self.pool,'blocked-job',payload)
        self.assertEqual(result['status'],'blocked')

    async def test_fsm_state_survives_storage_reconstruction(self):
        key = StorageKey(bot_id=1, chat_id=2, user_id=3)
        first = PostgresStorage(self.pool)
        await first.set_state(key, 'UploadState:waiting_for_media')
        await first.set_data(key, {'category':'test'})
        second = PostgresStorage(self.pool)
        self.assertEqual(await second.get_state(key), 'UploadState:waiting_for_media')
        self.assertEqual(await second.update_data(key, {'upload_session':'abc'}), {'category':'test', 'upload_session':'abc'})
        self.assertEqual((await first.get_data(key))['upload_session'], 'abc')

    async def test_queue_claims_each_job_once(self):
        async with self.pool.acquire() as conn:
            for i in range(5): await enqueue(conn, f'report:{i}', 'report_card', {'message_id':i})
        jobs = await asyncio.gather(*(claim_job(self.pool) for _ in range(5)))
        self.assertEqual(len({j['id'] for j in jobs}), 5)
        await asyncio.gather(*(complete_job(self.pool, j) for j in jobs))
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM background_jobs WHERE status='done'"), 5)

