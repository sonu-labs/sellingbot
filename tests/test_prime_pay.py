import hmac
import os
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault('BOT_TOKEN', 'test')
os.environ.setdefault('ADMIN_IDS', '1')
os.environ.setdefault('MONGO_URI', 'mongodb://localhost:27017')

import prime_pay


class PrimePayTests(unittest.TestCase):
    def test_signature_binds_timestamp_and_raw_body(self):
        raw = b'{"event": "deposit.received"}'
        ts = str(int(time.time()))
        sign = lambda stamp: 'sha256=' + hmac.digest(b'secret', stamp.encode() + b'.' + raw, 'sha256').hex()
        self.assertTrue(prime_pay.valid_signature('secret', ts, sign(ts), raw))
        self.assertFalse(prime_pay.valid_signature('secret', ts, sign(ts), raw + b' '))
        old = str(int(ts) - 301)
        self.assertFalse(prime_pay.valid_signature('secret', old, sign(old), raw))

    def test_provision_filters_networks_and_reuses_saved_address(self):
        col = MagicMock()
        col.find_one.return_value = None
        with patch('prime_pay.requests.post') as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {'ok': True, 'user': {
                'user_ref': '123', 'address': '0x' + 'a' * 40,
                'deposit_url': 'https://app.erenlabs.xyz/deposit/dt_test', 'min_deposit': '0.1',
                'networks': [{'currency': 'USDT', 'chain': chain, 'network': network}
                             for chain, network in [('bsc', 'BNB Smart Chain'), ('matic', 'Polygon'), ('eth', 'Ethereum')]],
            }}
            saved = prime_pay.provision(col, 123, 'pws_test')
            self.assertEqual(saved['networks'], {'bsc': 'bsc', 'polygon': 'matic'})
            col.find_one.return_value = saved
            self.assertEqual(prime_pay.provision(col, 123, 'pws_test'), saved)
            post.assert_called_once()
            self.assertEqual(post.call_args.kwargs['json'], {'user_ref': '123'})

    def test_settlement_uses_one_session_and_skips_duplicate(self):
        db = MagicMock()
        address = '0x' + 'a' * 40
        db.prime_pay_addresses.find_one.return_value = {'address': address, 'networks': {'bsc': 'bsc'}}
        session = db.client.start_session.return_value.__enter__.return_value
        session.with_transaction.side_effect = lambda callback, **kwargs: callback(session)
        db.users.find_one_and_update.return_value = {'balance': 25}
        db.transactions.find_one.return_value = None
        data = dict(user_ref='123', deposit_id='dp_' + '1' * 16, status='received',
                    credited=True, amount='0.05', currency='USDT', chain='bsc', address=address)
        tx, balance = prime_pay.settle(db, data)
        self.assertEqual((tx['amount'], balance), (5, 25))
        self.assertIs(db.transactions.insert_one.call_args.kwargs['session'], session)
        self.assertIs(db.users.find_one_and_update.call_args.kwargs['session'], session)
        db.transactions.find_one.return_value = tx
        self.assertIsNone(prime_pay.settle(db, data))
        self.assertIsNone(prime_pay.settle(db, dict(data, chain='eth')))
        with self.assertRaises(ValueError):
            prime_pay.settle(db, dict(data, status='confirming'))
        with self.assertRaises(ValueError):
            prime_pay.settle(db, dict(data, amount='NaN'))
        db.users.find_one_and_update.assert_called_once()


class PrimePayWebhookTests(unittest.IsolatedAsyncioTestCase):
    async def test_signed_events_only_notify_after_new_credit(self):
        import asyncio
        from unittest.mock import AsyncMock
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer

        db = MagicMock()
        db.settings.find_one.return_value = {'prime_pay_webhook_secret': 'secret'}
        bot = MagicMock(send_message=AsyncMock())
        app = web.Application()
        prime_pay.register_webhook(app, db, bot)
        async with TestClient(TestServer(app)) as client:
            async def send(raw, signed=True):
                ts = str(int(time.time()))
                sig = hmac.digest(b'secret', ts.encode() + b'.' + raw, 'sha256').hex()
                return await client.post(prime_pay.PATH, data=raw, headers={
                    'X-PrimePay-Timestamp': ts, 'X-PrimePay-Signature': 'sha256=' + sig if signed else ''})

            received = b'{"event":"deposit.received","data":{}}'
            with patch('prime_pay.settle') as settle:
                self.assertEqual((await send(received, False)).status, 401)
                self.assertEqual((await send(b'{"event":"deposit.confirming"}')).status, 200)
                self.assertEqual((await send(b'{"event":"deposit.below_min"}')).status, 200)
                settle.assert_not_called()
                bot.send_message.assert_not_awaited()
                settle.side_effect = [({'user_id': 123, 'network': 'Polygon', 'amount_usdt': '2',
                                        'amount': 200, 'deposit_id': 'dp_example'}, 200), None]
                self.assertEqual((await send(received)).status, 200)
                self.assertEqual((await send(received)).status, 200)
                await asyncio.sleep(0)
                bot.send_message.assert_awaited_once()


class PrimePayManualCheckTests(unittest.TestCase):
    @patch('prime_pay.settle')
    @patch('prime_pay.requests.post')
    def test_only_requested_users_received_usdt_is_settled(self, post, settle):
        db = MagicMock()
        paid = dict(user_ref='123', status='received', currency='USDT')
        post.return_value.status_code = 200
        post.return_value.json.return_value = {'ok': True, 'deposits': [
            dict(paid, user_ref='456'), dict(paid, status='confirming'),
            dict(paid, status='below_min'), dict(paid, currency='USDC'), paid]}
        settle.return_value = ('transaction', 100)
        self.assertEqual(prime_pay.check_deposits(db, 123, 'pws_test'), ([('transaction', 100)], False))
        settle.assert_called_once_with(db, paid)
        self.assertEqual(post.call_args.kwargs['json'], {'user_ref': '123', 'limit': 100})
        db.prime_pay_addresses.update_one.return_value.modified_count = 0
        with self.assertRaises(prime_pay.CheckUnavailable):
            prime_pay.check_deposits(db, 123, 'pws_test')
        post.assert_called_once()
