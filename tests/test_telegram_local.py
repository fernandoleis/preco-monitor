import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import private_store
try:
    from telethon import types
    from telegram_local import prepare_login
    LOCAL = True
except ModuleNotFoundError:
    LOCAL = False


class PrivateStoreTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'DPAPI é específico do Windows')
    def test_repeated_writes_are_encrypted_and_atomic(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'state.dpapi'
            for i in range(10):
                private_store.write(path, {'valor':i,'texto':'nunca em texto puro'})
            self.assertEqual(private_store.read(path)['valor'],9)
            self.assertNotIn(b'nunca em texto puro',path.read_bytes())
            self.assertFalse(list(Path(temp).glob('*.tmp')))


@unittest.skipUnless(LOCAL, 'Instale requirements-local.txt para testar autorização local')
class LoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_qr_and_late_confirmation(self):
        token=types.auth.LoginToken(expires=datetime.now(timezone.utc),token=b'example')
        qr=SimpleNamespace(_resp=token)
        client=SimpleNamespace(qr_login=AsyncMock(return_value=qr))
        self.assertIs(await prepare_login(client),qr)
        client.qr_login.return_value=SimpleNamespace(_resp=types.auth.LoginTokenSuccess(authorization=types.auth.Authorization(user=types.User(id=1))))
        self.assertIsNone(await prepare_login(client))

    async def test_late_data_center_migration(self):
        success=types.auth.LoginTokenSuccess(authorization=types.auth.Authorization(user=types.User(id=1)))
        class Client:
            qr_login=AsyncMock(return_value=SimpleNamespace(_resp=types.auth.LoginTokenMigrateTo(dc_id=4,token=b'example')))
            _switch_dc=AsyncMock()
            async def __call__(self, request):
                return success
        client=Client()
        self.assertIsNone(await prepare_login(client))
        client._switch_dc.assert_awaited_once_with(4)
