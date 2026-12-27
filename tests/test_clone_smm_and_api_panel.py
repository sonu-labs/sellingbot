"""Clone panel + clone Social-Media-Services regression tests.

Everything here is a *behaviour* test against the real handlers:

* **Admin → 🔑 API & Stock** opens even when a key is already saved (it used to
  raise ``KeyError: 'api_key'`` inside ``clone_pay.field_value`` and the button
  therefore looked dead),
* a key is stored even when the store cannot be reached (the old verify-first
  flow refused to save anything, so "change API key" never worked),
* 📦 **Check Stock & Balance** / 🔍 **Test Connection** / 🗑 **Remove Key** all
  work and are remembered on the panel,
* 🚀 **Social Media Services** sits directly under ✈️ **Buy Telegram**,
* a clone buyer can really **purchase** an SMM order: the order lands in the
  clone's own ``smm_orders`` collection, the wallet is charged, the clone's own
  log channels get the card, and the **store** log copy carries the
  ``Purchased via Clone Bot`` line — while the store's own SMM orders stay
  untouched.
"""

import asyncio
import os
import pathlib
import sys
import types
import unittest

from bson import ObjectId

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("ADMIN_IDS", "1")
os.environ.setdefault("MONGO_URI", "mongodb://localhost:27017")

from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.storage.base import StorageKey  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402

import clone  # noqa: E402
import clone_app  # noqa: E402
import clone_core  # noqa: E402
import clone_flows  # noqa: E402
import clone_pay  # noqa: E402
import clone_sales  # noqa: E402
import clone_ui  # noqa: E402
import sales_log  # noqa: E402
import smm  # noqa: E402
from test_clone_system import _Db, _Settings  # noqa: E402

OWNER = 7007
BUYER = 7100
TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"


class _Chat:
    def __init__(self, chat_id, kind="private"):
        self.id = chat_id
        self.type = kind


class _Message:
    _next = 500

    def __init__(self, chat_id, user_id, text="", kind="private"):
        _Message._next += 1
        self.message_id = _Message._next
        self.chat = _Chat(chat_id, kind)
        self.from_user = types.SimpleNamespace(id=user_id, username="owner",
                                               full_name="Owner")
        self.text = text
        self.photo = None
        self.answers = []
        self.deleted = False

    async def edit_text(self, text, reply_markup=None, parse_mode=None):
        self.text = text
        self.reply_markup = reply_markup
        return self

    async def answer(self, text, reply_markup=None, parse_mode=None):
        child = _Message(self.chat.id, self.from_user.id, text)
        child.reply_markup = reply_markup
        self.answers.append(child)
        return child

    async def delete(self):
        self.deleted = True
        return True


class _Callback:
    def __init__(self, data, user_id, message):
        self.id = "cb"
        self.data = data
        self.from_user = types.SimpleNamespace(id=user_id, username="owner",
                                               full_name="Owner")
        self.message = message
        self.toasts = []

    async def answer(self, text=None, show_alert=False, **kwargs):
        self.toasts.append((text, show_alert))


class _Harness:
    """One live clone app + helpers that fire its real handlers."""

    def __init__(self, db, settings_col):
        clone.save_slot(settings_col, 1, token=TOKEN, owner_id=OWNER,
                        username="sonu_store_bot")
        self.sent = []
        self.app = clone_app.CloneApp(1, TOKEN, db=db, settings_col=settings_col,
                                      owner_id=OWNER)
        self.app.username = "sonu_store_bot"
        self.app.bot.send_message = self._send
        self.store = MemoryStorage()

    async def _send(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text, kwargs.get("reply_markup")))
        return types.SimpleNamespace(message_id=1)

    def state(self, user_id):
        return FSMContext(
            storage=self.store,
            key=StorageKey(bot_id=7, chat_id=user_id, user_id=user_id))

    async def raw_state(self, user_id):
        return await self.store.get_state(
            StorageKey(bot_id=7, chat_id=user_id, user_id=user_id))

    async def cb(self, data, message=None, user_id=OWNER):
        message = message or _Message(user_id, user_id)
        call = _Callback(data, user_id, message)
        state = self.state(user_id)
        for handler in self.app.dp.callback_query.handlers:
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
        raise AssertionError(f"no callback handler for {data!r}")

    async def msg(self, text, user_id=OWNER, kind="private"):
        message = _Message(user_id, user_id, text, kind)
        state = self.state(user_id)
        raw = await self.raw_state(user_id)
        for handler in self.app.dp.message.handlers:
            matched = True
            for flt in handler.filters:
                try:
                    if not await flt.call(message, raw_state=raw):
                        matched = False
                        break
                except TypeError:
                    try:
                        if not await flt.call(message):
                            matched = False
                            break
                    except Exception:
                        matched = False
                        break
                except Exception:
                    matched = False
                    break
            if matched:
                kwargs = {"state": state} if "state" in handler.params else {}
                await handler.call(message, **kwargs)
                return message
        raise AssertionError(f"no message handler matched {text!r}")

    def texts(self, chat_id=None):
        return [t for c, t, _m in self.sent if chat_id is None or c == chat_id]


class ApiStockPanelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = _Db()
        self.settings_col = _Settings()
        self.h = _Harness(self.db, self.settings_col)
        self._api_request = clone_flows.api_request
        self._api_countries = clone_flows.api_countries

    def tearDown(self):
        clone_flows.api_request = self._api_request
        clone_flows.api_countries = self._api_countries

    # ---------- the crash that made the button look dead ----------
    def test_masking_never_raises_for_the_stock_key(self):
        self.assertEqual(clone_pay.field_value({"api_key": "TGAS21234567890"}, "api_key"),
                         "TGAS2••••••7890")
        self.assertEqual(clone_pay.field_value({}, "api_key"), "Not set")

    def test_api_section_opens_with_a_key_saved(self):
        clone_core.update_clone_settings(self.h.app.settings_doc,
                                         api_key="TGAS21234567890")
        text = clone_ui.admin_section_text("api", self.h.app.settings(), {})
        self.assertIn("API &amp; Stock", text)
        self.assertIn("TGAS2••••••7890", text)
        self.assertNotIn("TGAS21234567890", text)

    async def test_api_section_button_works_with_a_key_saved(self):
        clone_core.update_clone_settings(self.h.app.settings_doc,
                                         api_key="TGAS21234567890")
        call = await self.h.cb("cl_adm:api")
        self.assertIn("API &amp; Stock", call.message.text)
        buttons = [b.callback_data for row in call.message.reply_markup.inline_keyboard
                   for b in row]
        for expected in ("cl_set:api_key", "cl_stock", "cl_apitest", "cl_apiclear"):
            self.assertIn(expected, buttons)

    # ---------- saving a key must never be blocked ----------
    async def test_key_is_saved_even_when_the_store_is_unreachable(self):
        def _offline(base, key, action, **params):
            raise clone_core.ApiError("Could not reach the stock API.")

        clone_flows.api_request = _offline
        await self.h.cb("cl_set:api_key")
        saved = await self.h.msg(" TGAS21234567890 ")
        cfg = clone_core.clone_settings(self.h.app.settings_doc)
        self.assertEqual(cfg["api_key"], "TGAS21234567890")
        self.assertIn("could not be reached", saved.answers[-1].text)
        self.assertIn("stored", saved.answers[-1].text)
        self.assertTrue(saved.deleted, "the raw key message must be removed")

    async def test_key_is_verified_and_reported_when_the_store_answers(self):
        clone_flows.api_request = lambda base, key, action, **params: {
            "status": "success", "balance": "199.50"}
        await self.h.cb("cl_set:api_key")
        saved = await self.h.msg("TGAS21234567890")
        cfg = clone_core.clone_settings(self.h.app.settings_doc)
        self.assertEqual(cfg["api_key_status"], "ok")
        self.assertEqual(cfg["api_key_balance"], 199.5)
        self.assertIn("199.50", saved.answers[-1].text)

    async def test_bad_key_shape_is_still_rejected(self):
        with self.assertRaises(ValueError):
            clone_core.set_clone_api_key(self.h.app.settings_doc, "has space")

    # ---------- stock / connection buttons ----------
    async def test_check_stock_reads_the_shelf_and_remembers_it(self):
        clone_core.update_clone_settings(self.h.app.settings_doc,
                                         api_key="TGAS21234567890")
        clone_flows.api_request = lambda base, key, action, **params: {
            "status": "success", "balance": "90"}
        clone_flows.api_countries = lambda base, key, markup=0.0: [
            {"name": "India", "price": 10.0, "qty": 4},
            {"name": "Nepal", "price": 12.0, "qty": 6},
        ]
        call = await self.h.cb("cl_stock")
        cfg = clone_core.clone_settings(self.h.app.settings_doc)
        self.assertEqual(cfg["api_key_stock"]["countries"], 2)
        self.assertEqual(cfg["api_key_stock"]["numbers"], 10)
        self.assertIn("2</code> countries", call.message.text)
        self.assertIn("verified", call.message.text)
        self.assertTrue(call.toasts)

    async def test_test_connection_reports_a_failure_without_crashing(self):
        clone_core.update_clone_settings(self.h.app.settings_doc,
                                         api_key="TGAS21234567890")

        def _broken(base, key, action, **params):
            raise clone_core.ApiError("HTTP 403")

        clone_flows.api_request = _broken
        call = await self.h.cb("cl_apitest")
        cfg = clone_core.clone_settings(self.h.app.settings_doc)
        self.assertEqual(cfg["api_key_status"], "HTTP 403")
        toast = " ".join(str(t or "") for t, _a in call.toasts)
        self.assertIn("403", toast)

    async def test_remove_key_clears_every_trace(self):
        clone_core.update_clone_settings(
            self.h.app.settings_doc, api_key="TGAS21234567890",
            api_key_status="ok", api_key_balance=10.0,
            api_key_stock={"countries": 1, "numbers": 2, "at": 1.0})
        call = await self.h.cb("cl_apiclear")
        cfg = clone_core.clone_settings(self.h.app.settings_doc)
        self.assertIsNone(cfg["api_key"])
        self.assertIsNone(cfg["api_key_status"])
        self.assertIn("Not set", call.message.text)

    async def test_key_can_not_be_set_in_a_group(self):
        call = await self.h.cb("cl_set:api_key", _Message(OWNER, OWNER, kind="group"))
        self.assertTrue(any("private chat" in str(t or "") for t, _a in call.toasts))


class SmmMenuTests(unittest.TestCase):
    def test_social_media_button_sits_under_buy_telegram(self):
        rows = clone_ui.main_menu_markup().inline_keyboard
        self.assertEqual([b.callback_data for b in rows[0]], ["cl_buy"])
        self.assertEqual([b.callback_data for b in rows[1]], ["smm_open"])
        self.assertIn("Social Media Services", rows[1][0].text)


class CloneSmmPurchaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = _Db()
        self.settings_col = _Settings()
        self.h = _Harness(self.db, self.settings_col)
        self.app = self.h.app
        clone_core.update_clone_settings(self.app.settings_doc, sales_channel=-100111,
                                         admin_channel=-100222, profit_smm=20)
        platform = ObjectId()
        self.platform_id = platform
        self.db["smm_platforms"].insert_one({"_id": platform, "slug": "telegram",
                                             "name": "Telegram", "emoji": "✈️"})
        self.db["smm_panels"].insert_one({"_id": "panel1", "name": "Nice",
                                          "api_url": "https://panel.example/api",
                                          "api_key": "k"})
        self.service_id = ObjectId()
        self.db["smm_services"].insert_one({
            "_id": self.service_id, "platform_id": platform,
            "name": "Telegram Members", "price_per_1000": 50.0,
            "provider_cost_per_1000": 10.0, "min": 100, "max": 100000,
            "provider_service_id": "777", "active": True, "panel_id": "panel1",
        })
        clone_core.get_or_create_clone_user(self.app.users, BUYER, "buyer", "Buyer")
        self.app.users.update_one({"_id": BUYER}, {"$set": {"balance": 500.0}})
        self._api_call = smm.smm_api_call
        smm.smm_api_call = self._fake_api
        self.provider_calls = []

    def tearDown(self):
        smm.smm_api_call = self._api_call

    async def _fake_api(self, panel, action, **params):
        self.provider_calls.append((action, params))
        if action == "add":
            return True, {"order": 555111}, "raw-add"
        if action == "status":
            return True, {"status": "Completed", "start_count": 1, "remains": 0}, "raw"
        if action == "cancel":
            return True, {}, "raw"
        return True, {}, ""

    async def _order(self):
        call = await self.h.cb("smm_open", user_id=BUYER)
        self.assertIn("Social Boost Center", call.message.text)
        call = await self.h.cb(f"smm_plat:{self.platform_id}:0", call.message, user_id=BUYER)
        labels = [b.text for row in call.message.reply_markup.inline_keyboard for b in row]
        self.assertTrue(any("Telegram Members" in label for label in labels), labels)
        call = await self.h.cb(f"smm_svc:{self.service_id}", call.message, user_id=BUYER)
        self.assertIn("Choose a quantity", call.message.text)
        call = await self.h.cb("smm_qset:1000", call.message, user_id=BUYER)
        message = await self.h.msg("https://t.me/durov", user_id=BUYER)
        confirm = message.answers[-1]
        self.assertIn("Confirm This Order", confirm.text)
        placed = await self.h.cb("smm_confirm", confirm, user_id=BUYER)
        return placed

    async def test_catalog_is_not_a_preview_any_more(self):
        placed = await self._order()
        self.assertIn("Order Placed", placed.message.text)
        self.assertNotIn("preview", placed.message.text.lower())
        self.assertNotIn("Catalog preview", placed.message.text)

    async def test_the_order_is_real_and_charged_from_the_clone_wallet(self):
        await self._order()
        self.assertIn("add", [action for action, _p in self.provider_calls])
        order = self.app.smm_orders.find_one({"user_id": BUYER})
        self.assertIsNotNone(order)
        self.assertEqual(order["price"], 60.0)          # ₹50 + 20% clone profit
        self.assertEqual(order["quantity"], 1000)
        self.assertEqual(order["clone_slot"], 1)
        self.assertEqual(order["clone_owner"], OWNER)
        self.assertTrue(order["via_clone"])
        self.assertEqual(self.app.users.find_one({"_id": BUYER})["balance"], 440.0)
        # the store's own SMM orders are untouched
        self.assertFalse(list(self.db["smm_orders"].find({})))

    async def test_clone_log_channels_get_the_card_with_the_clone_footer(self):
        await self._order()
        sales = self.h.texts(-100111)
        admin = self.h.texts(-100222)
        self.assertTrue(sales, "the clone's sales channel got nothing")
        self.assertTrue(any("New SMM Order Placed" in t for t in sales), sales)
        self.assertTrue(any("@sonu_store_bot" in t for t in sales), sales)
        self.assertFalse(any("@TGAForu" in t for t in sales), sales)
        self.assertTrue(any("New SMM order" in t for t in admin), admin)
        # ``• Buy Now •`` points at the clone, never at the store
        urls = [b.url for _c, _t, markup in self.h.sent if markup
                for row in markup.inline_keyboard for b in row if getattr(b, "url", None)]
        self.assertIn("https://t.me/sonu_store_bot?start=smm", urls)

    async def test_store_gets_its_own_copy_with_the_clone_line(self):
        await self._order()
        queued = clone_sales.pending(self.db)
        self.assertTrue(queued, "nothing queued for the store log")
        doc = queued[0]
        self.assertEqual(doc["type"], clone_sales.TYPE_SMM)
        self.assertEqual(doc["owner_id"], OWNER)
        card = clone_sales.card_for(doc)
        self.assertIn("Purchased via Clone Bot", card)
        self.assertIn("Telegram Members", card)
        self.assertIn("₹60.00", card)
        self.assertNotIn("sonu_store_bot", card)     # the clone stays private
        self.assertIn("New SMM Order Placed", card)

    async def test_store_copy_is_posted_once_by_the_main_bot(self):
        await self._order()
        sent = []

        async def _send(chat_id, text, **kwargs):
            sent.append((chat_id, text))

        posted = await clone_sales.publish(types.SimpleNamespace(send_message=_send),
                                           self.db, -100999)
        self.assertEqual(posted, 1)
        self.assertIn("Purchased via Clone Bot", sent[0][1])
        again = await clone_sales.publish(types.SimpleNamespace(send_message=_send),
                                          self.db, -100999)
        self.assertEqual(again, 0)

    async def test_statistics_count_the_clone_smm_sales(self):
        await self._order()
        stats = clone_core.clone_stats(self.db, 1, OWNER)
        self.assertEqual(stats["smm_orders"], 1)
        self.assertEqual(stats["smm_sales"], 60.0)
        text = clone_ui.admin_section_text("stats", self.app.settings(), stats)
        self.assertIn("SMM orders", text)
        self.assertIn("₹60.00", text)

    async def test_buyer_history_counts_and_opens_the_smm_orders(self):
        await self._order()
        call = await self.h.cb("cl_history", user_id=BUYER)
        self.assertIn("SMM orders", call.message.text)
        self.assertIn("₹60.00", call.message.text)
        buttons = [b.callback_data for row in call.message.reply_markup.inline_keyboard
                   for b in row]
        self.assertIn("smm_history", buttons)
        # …and the button really opens this buyer's order list
        opened = await self.h.cb("smm_history", call.message, user_id=BUYER)
        self.assertIn("Telegram Members", opened.message.text)
        self.assertIn("₹60.00", opened.message.text)

    async def test_owner_history_lists_every_clone_smm_order(self):
        await self._order()
        stats = await self.h.cb("cl_adm:stats")
        buttons = [b.callback_data for row in stats.message.reply_markup.inline_keyboard
                   for b in row]
        self.assertIn("cl_smm_all:0", buttons)
        call = await self.h.cb("cl_smm_all:0")
        text = call.message.text
        self.assertIn("SMM Order History", text)
        self.assertIn("Telegram Members", text)
        self.assertIn("₹60.00", text)
        self.assertIn(str(BUYER), text)
        self.assertIn("Page 1/1", text)
        back = [b.callback_data for row in call.message.reply_markup.inline_keyboard
                for b in row]
        self.assertIn("cl_adm:stats", back)

    async def test_owner_smm_history_is_owner_only(self):
        call = await self.h.cb("cl_smm_all:0", user_id=BUYER)
        self.assertTrue(any("Only the owner" in str(t or "") for t, _a in call.toasts))

    async def test_owner_history_shows_an_empty_state(self):
        call = await self.h.cb("cl_smm_all:0")
        self.assertIn("No SMM order", call.message.text)

    async def test_clone_smm_orders_never_mix_between_owners(self):
        other = clone_core.owner_collections(self.db, 1234)
        self.assertEqual(other["smm_orders"].count_documents({}), 0)
        await self._order()
        self.assertEqual(other["smm_orders"].count_documents({}), 0)
        self.assertEqual(self.app.smm_orders.count_documents({}), 1)


class MainBotSmmUnchangedTests(unittest.TestCase):
    def test_smm_card_supports_the_clone_line(self):
        card = sales_log.smm_card(platform="Telegram", service="Members", quantity=500,
                                  price="₹25.00", via_clone="Purchased via Clone Bot")
        self.assertIn("Purchased via Clone Bot", card)

    def test_register_smm_handlers_keeps_the_store_defaults(self):
        import inspect

        params = inspect.signature(smm.register_smm_handlers).parameters
        for name in ("catalog_only", "catalog_markup", "orders_col", "settings_col",
                     "order_meta", "sale_hook", "footer", "buy_url"):
            self.assertIn(name, params)
        self.assertEqual(params["catalog_only"].default, False)
        self.assertIsNone(params["orders_col"].default)

    def test_source_still_uses_the_shared_orders_collection_by_default(self):
        source = (ROOT / "smm.py").read_text(encoding="utf-8")
        self.assertIn('smm_orders = orders_col if orders_col is not None else db["smm_orders"]',
                      source)
