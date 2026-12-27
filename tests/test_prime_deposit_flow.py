"""Static-crypto (Prime Pay USDT) deposits must really work for buyers.

The screen used to hide itself unless **all** of these were true: a saved key,
a saved webhook secret *and* a numeric ``PORT``.  A bot running as a worker —
or an owner who never created a webhook in Prime Wallet — therefore answered
“USDT deposits are currently unavailable” to every buyer while `Check Payment`
(which only needs the key) would have worked fine.

Locked in here:

* the network picker opens with just the ``pws_…`` key (no ``PORT``, no secret),
* the buyer is told honestly how the balance arrives (webhook vs Check Payment),
* a missing key is refused, and the owner gets the real reason in the alert,
* the owner panel shows the key, the secret and the **exact webhook URL**,
* settlement still credits exactly once when the deployment has no
  transactions (standalone MongoDB) — the unique ``_id`` is the guard,
* the background poller keeps its own throttle (``last_auto_check``) so it can
  never block the buyer's own ✅ Check Payment button.
"""

import asyncio
import os
import pathlib
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("ADMIN_IDS", "1")
os.environ.setdefault("MONGO_URI", "mongodb://localhost:27017")

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from aiogram import Dispatcher  # noqa: E402
from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.storage.base import StorageKey  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402

import gateway_settings  # noqa: E402
import prime_pay  # noqa: E402
import recharge_flow  # noqa: E402
from test_clone_system import _Settings  # noqa: E402

USER = 4242
OWNER = 1
ADDRESS = "0x" + "a" * 40
KEY = "pws_" + "k" * 20
SECRET = "whsec_" + "s" * 20


class _Chat:
    def __init__(self, chat_id, kind="private"):
        self.id = chat_id
        self.type = kind


class _Message:
    def __init__(self, chat_id, user_id=USER, kind="private"):
        self.message_id = 1
        self.chat = _Chat(chat_id, kind)
        self.from_user = types.SimpleNamespace(id=user_id, username="u",
                                               full_name="U")
        self.text = ""
        self.answers = []

    async def edit_text(self, text, reply_markup=None, parse_mode=None):
        self.text = text
        self.reply_markup = reply_markup
        return self

    async def answer(self, text, reply_markup=None, parse_mode=None):
        child = _Message(self.chat.id, self.from_user.id)
        child.text = text
        child.reply_markup = reply_markup
        self.answers.append(child)
        return child


class _Callback:
    def __init__(self, data, user_id, message):
        self.id = "cb"
        self.data = data
        self.from_user = types.SimpleNamespace(id=user_id, username="u",
                                               full_name="U")
        self.message = message
        self.toasts = []

    async def answer(self, text=None, show_alert=False, **kwargs):
        self.toasts.append((text, show_alert))


class _Harness:
    def __init__(self, *, terms=True, key=KEY, secret=None):
        self.settings_col = _Settings()
        self.addresses = MagicMock()
        self.addresses.find_one.return_value = {
            "_id": USER, "address": ADDRESS,
            "deposit_url": "https://app.erenlabs.xyz/deposit/dt_test",
            "networks": {"bsc": "bsc", "polygon": "matic"}, "minimum": "0.1",
        }
        self.addresses.database = type("DB", (), {
            "prime_pay_addresses": self.addresses})()
        self.users = MagicMock()
        self.users.find_one.return_value = (
            {"_id": USER, "recharge_terms_accepted": True} if terms else {"_id": USER})
        if key:
            gateway_settings.set_value("prime_pay_api_key", key, self.settings_col)
        if secret:
            gateway_settings.set_value("prime_pay_webhook_secret", secret, self.settings_col)
        self.dp = Dispatcher(storage=MemoryStorage())
        self.bot = MagicMock()
        self.start_sweeper = recharge_flow.register_recharge_handlers(
            self.dp, self.bot, self.users, MagicMock(), MagicMock(),
            self.settings_col, [OWNER], prime_addresses=self.addresses,
        )

    async def cb(self, data, user_id=USER, message=None):
        message = message or _Message(user_id, user_id)
        call = _Callback(data, user_id, message)
        state = FSMContext(storage=self.dp.storage,
                           key=StorageKey(bot_id=1, chat_id=user_id, user_id=user_id))
        for handler in self.dp.callback_query.handlers:
            matched = True
            for flt in handler.filters:
                try:
                    if not await flt.call(call):
                        matched = False
                        break
                except Exception:
                    matched = False
                    break
            if matched:
                kwargs = {"state": state} if "state" in handler.params else {}
                await handler.call(call, **kwargs)
                return call
        raise AssertionError(f"no handler for {data!r}")

    def texts(self, call):
        return " ".join([call.message.text or ""] + [a.text for a in call.message.answers])


def _clear_env():
    for name in ("PRIME_PAY_API_KEY", "PRIME_PAY_WEBHOOK_SECRET", "PORT",
                 "PUBLIC_URL", "RENDER_EXTERNAL_URL", "WEBHOOK_BASE_URL",
                 "BASE_URL", "SERVICE_URL", "SERVICE_URL_0"):
        os.environ.pop(name, None)


class PrimePayGatingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _clear_env()
        gateway_settings.invalidate()

    def tearDown(self):
        _clear_env()
        gateway_settings.invalidate()

    async def test_usdt_opens_with_only_the_key_saved(self):
        """No PORT and no webhook secret — the buyer still gets his address."""
        h = _Harness(key=KEY, secret=None)
        call = await h.cb("recharge_usdt")
        self.assertIn("USDT — Automatic Deposit", call.message.text)
        self.assertEqual(call.toasts, [(None, False)])
        data = [b.callback_data for row in call.message.reply_markup.inline_keyboard
                for b in row]
        self.assertIn("prime_usdt:bsc", data)
        self.assertIn("prime_usdt:polygon", data)

    async def test_address_screen_tells_the_buyer_to_check_payment_without_a_secret(self):
        h = _Harness(key=KEY, secret=None)
        call = await h.cb("prime_usdt:bsc")
        text = h.texts(call)
        self.assertIn(ADDRESS, text)
        self.assertIn("Check Payment", text)
        self.assertIn("not configured", text)
        self.assertNotIn("credited automatically after confirmation", text)

    async def test_address_screen_promises_auto_credit_with_a_secret(self):
        h = _Harness(key=KEY, secret=SECRET)
        call = await h.cb("prime_usdt:bsc")
        text = h.texts(call)
        self.assertIn("credited automatically after confirmation", text)
        self.assertNotIn("not configured", text)

    async def test_missing_key_is_refused_and_names_the_reason_for_the_owner(self):
        h = _Harness(key=None)
        call = await h.cb("recharge_usdt", user_id=OWNER)
        self.assertEqual(call.message.text, "")
        toast, alert = call.toasts[0]
        self.assertTrue(alert)
        self.assertIn("unavailable", toast)
        self.assertIn("Prime Pay API key not set", toast)

    async def test_a_buyer_never_sees_the_owner_diagnostics(self):
        h = _Harness(key=None)
        call = await h.cb("recharge_usdt", user_id=USER)
        toast, _alert = call.toasts[0]
        self.assertNotIn("Owner:", toast)
        self.assertEqual(toast, "USDT deposits are currently unavailable.")

    async def test_unaccepted_terms_still_block_the_screen(self):
        h = _Harness(key=KEY, secret=SECRET, terms=False)
        call = await h.cb("recharge_usdt")
        self.assertIn("unavailable", call.toasts[0][0])

    async def test_disabled_usdt_setting_blocks_the_screen(self):
        h = _Harness(key=KEY, secret=SECRET)
        h.settings_col.update_one({"_id": "payment_gateways"},
                                  {"$set": {"usdt_enabled": False}}, upsert=True)
        call = await h.cb("recharge_usdt")
        self.assertIn("unavailable", call.toasts[0][0])


class PrimePayPanelTests(unittest.TestCase):
    def setUp(self):
        _clear_env()
        gateway_settings.invalidate()

    def tearDown(self):
        _clear_env()
        gateway_settings.invalidate()

    def test_webhook_url_is_built_from_the_host_variables(self):
        self.assertEqual(prime_pay.webhook_url(), "")
        os.environ["RENDER_EXTERNAL_URL"] = "https://store.onrender.com/"
        self.assertEqual(prime_pay.webhook_url(),
                         "https://store.onrender.com/webhooks/prime-pay")
        os.environ.pop("RENDER_EXTERNAL_URL")
        os.environ["PORT"] = "8080"
        self.assertEqual(prime_pay.webhook_url(),
                         "<your-host>/webhooks/prime-pay")

    def test_webhook_rejects_unknown_hosts(self):
        os.environ["PUBLIC_URL"] = "ftp://nope"
        self.assertEqual(prime_pay.webhook_url(), "")


class PrimePayPanelStatusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _clear_env()
        gateway_settings.invalidate()

    def tearDown(self):
        _clear_env()
        gateway_settings.invalidate()

    async def test_payment_panel_shows_the_prime_pay_state_and_webhook(self):
        os.environ["RENDER_EXTERNAL_URL"] = "https://store.onrender.com"
        h = _Harness(key=KEY, secret=SECRET)
        call = await h.cb("pset_back", user_id=OWNER)
        text = call.message.text
        self.assertIn("Static Crypto (Prime Pay USDT)", text)
        self.assertNotIn(KEY, text)          # masked, never the raw key
        self.assertNotIn(SECRET, text)
        self.assertIn("https://store.onrender.com/webhooks/prime-pay", text)
        self.assertIn("auto (webhook)", text)

    async def test_panel_falls_back_to_the_placeholder_without_a_host(self):
        h = _Harness(key=KEY)
        call = await h.cb("pset_back", user_id=OWNER)
        self.assertIn("https://YOUR-HOST/webhooks/prime-pay", call.message.text)
        self.assertIn("poll + Check Payment", call.message.text)

    async def test_secret_prompt_names_the_exact_url(self):
        os.environ["PUBLIC_URL"] = "https://bot.example.com"
        h = _Harness(key=KEY)
        call = await h.cb("pset:prime_pay_webhook_secret", user_id=OWNER)
        prompt = call.message.answers[-1]
        self.assertIn("https://bot.example.com/webhooks/prime-pay", prompt.text)


class PrimePayFallbackSettlementTests(unittest.TestCase):
    """A deployment without replica-set transactions must still credit once."""

    def _db(self, *, insert_error=None, address=ADDRESS):
        db = MagicMock()
        db.prime_pay_addresses.find_one.return_value = {
            "address": address, "networks": {"bsc": "bsc"}}
        session = db.client.start_session.return_value.__enter__.return_value
        session.with_transaction.side_effect = prime_pay.OperationFailure(
            "Transaction numbers are only allowed on a replica set member or mongos",
            code=20)
        db.users.find_one_and_update.return_value = {"balance": 25}
        db.transactions.find_one.return_value = None
        if insert_error is not None:
            db.transactions.insert_one.side_effect = insert_error
        return db

    def _data(self):
        return dict(user_ref=str(USER), deposit_id="dp_" + "2" * 16,
                    status="received", credited=True, amount="0.05",
                    currency="USDT", chain="bsc", address=ADDRESS)

    def test_standalone_mongo_still_credits_the_wallet(self):
        db = self._db()
        tx, balance = prime_pay.settle(db, self._data())
        self.assertEqual((tx["amount"], balance), (5, 25))
        db.transactions.insert_one.assert_called_once()
        self.assertIsNone(db.transactions.insert_one.call_args.kwargs.get("session"))

    def test_a_duplicate_deposit_is_never_credited_twice(self):
        db = self._db(insert_error=prime_pay.DuplicateKeyError("dup"))
        self.assertIsNone(prime_pay.settle(db, self._data()))
        db.users.find_one_and_update.assert_not_called()

    def test_an_unrelated_database_error_is_not_swallowed(self):
        db = self._db()
        session = db.client.start_session.return_value.__enter__.return_value
        session.with_transaction.side_effect = prime_pay.OperationFailure("auth failed")
        with self.assertRaises(prime_pay.OperationFailure):
            prime_pay.settle(db, self._data())


class PrimePayPollerTests(unittest.TestCase):
    def test_the_poller_keeps_its_own_throttle(self):
        db = MagicMock()
        db.prime_pay_addresses.update_one.return_value.modified_count = 0
        with self.assertRaises(prime_pay.CheckUnavailable):
            prime_pay.check_deposits(db, 5, KEY, stamp="last_auto_check", cooldown=180)
        flt = db.prime_pay_addresses.update_one.call_args.args[0]
        self.assertIn("last_auto_check", str(flt))
        db.prime_pay_addresses.update_one.assert_called_once()
        self.assertIn("last_auto_check",
                      db.prime_pay_addresses.update_one.call_args.args[1]["$set"])

    def test_the_sweep_loop_calls_the_prime_poller(self):
        source = (ROOT / "recharge_flow.py").read_text(encoding="utf-8")
        self.assertIn("async def _prime_sweep()", source)
        self.assertIn("await _prime_sweep()", source)
        self.assertIn("PRIME_POLL_INTERVAL_SEC", source)
        self.assertLess(source.index("async def _prime_sweep()"),
                        source.index("async def _auto_sweep_loop()"))


if __name__ == "__main__":
    unittest.main()
