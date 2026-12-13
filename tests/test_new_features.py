import os
import unittest
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import database_backup
from admin_insights import role_apply, retry
from keyboards.inline import get_main_menu
from tests.test_critical import Pool, Context


class FeatureTests(unittest.IsolatedAsyncioTestCase):
    def test_menu_uses_sections(self):
        markup=get_main_menu(123)
        callbacks={b.callback_data for row in markup.inline_keyboard for b in row}
        self.assertTrue({'menu_profile','menu_rewards','store_main','menu_upload','menu_download'} <= callbacks)
        self.assertNotIn('menu_daily_claim',callbacks)

    def test_backup_timezone_and_database_credentials_are_not_arguments(self):
        env=database_backup.pg_environment('postgresql://user:secret@localhost:5432/takasbot_test')
        self.assertEqual(env['PGPASSWORD'],'secret')
        self.assertEqual(env['PGHOST'],'localhost')
        instant=datetime(2026,12,12,21,0,tzinfo=timezone.utc)
        self.assertEqual(instant.astimezone(database_backup.ISTANBUL).date().isoformat(),'2026-12-13')

    def test_archive_reference_validates_chat_and_topic(self):
        from archive_reference import archive_message_id
        self.assertEqual(archive_message_id('https://t.me/c/123/45/67',-100123),67)
        self.assertEqual(archive_message_id('Mesaj ID: 67',-100123),67)
        self.assertIsNone(archive_message_id('https://t.me/c/999/67',-100123))

    def test_report_results_show_reason_status_and_deciding_moderator(self):
        from admin_insights import report_details
        row={'message_id':123,'category':'Test','pending_reasons':['spam'],'status':'hidden',
             'last_action':'approved_spam','decided_by':456}
        text=report_details(row)
        for value in ('Spam/kalitesiz','Pasif','Spam onaylandı','456'):
            self.assertIn(value,text)

    async def test_failed_blocked_notice_does_not_requeue(self):
        conn=SimpleNamespace(fetchrow=AsyncMock(return_value={'kind':'user_notice','last_error':'bot was blocked by the user'}),execute=AsyncMock())
        call=SimpleNamespace(from_user=SimpleNamespace(id=999),message=SimpleNamespace(chat=SimpleNamespace(type='private')),data='insretry_123',answer=AsyncMock())
        with patch('config.ADMIN_ID',999):
            await retry(call,Pool(conn))
        conn.execute.assert_not_awaited()

    async def test_role_change_rejects_non_owner(self):
        message=SimpleNamespace(from_user=SimpleNamespace(id=123),text='456 mod ekle',answer=AsyncMock())
        state=SimpleNamespace(clear=AsyncMock())
        conn=SimpleNamespace(transaction=lambda:Context(None),fetchval=AsyncMock(),execute=AsyncMock())
        with patch('config.ADMIN_ID',999):
            await role_apply(message,state,Pool(conn))
        conn.fetchval.assert_not_awaited()

    async def test_polling_health_tracks_success_and_failure(self):
        from aiogram.methods import GetUpdates
        from runtime_health import PollingHealthMiddleware, snapshot
        middleware=PollingHealthMiddleware()
        failed=AsyncMock(side_effect=RuntimeError('offline'))
        with self.assertRaises(RuntimeError):
            await middleware(failed,None,GetUpdates())
        self.assertIn('RuntimeError',snapshot()['polling'])
        successful=AsyncMock(return_value=[])
        await middleware(successful,None,GetUpdates())
        self.assertIn('Son faaliyet',snapshot()['polling'])
