"""Clone bots: every buyer can run their own store bot on their own token.

A clone is fully independent — own token, own collections, own admin (the user
who registered the token) — and gets stock from the main Developer API with a
key the main bot's admin sets in **🤖 Clone Bots → 🔑 Master API Key**.

Locked in here:

* slot bookkeeping (`CLONE_BOT_TOKEN1..3` env fallback + panel values, masked),
* the exact user menu the owner asked for and a **direct** country list,
* price math (website formula + clone markup) and cheapest-first ordering,
* per-slot data isolation, the manual-approval recharge flow,
* the owner-only panel gate.
"""

import asyncio
import os
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("ADMIN_IDS", "1")
os.environ.setdefault("MONGO_URI", "mongodb://localhost:27017")

import clone  # noqa: E402
import developer_api  # noqa: E402


def source(name: str = "clone.py") -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class _Settings:
    def __init__(self):
        self.docs = {}

    def find_one(self, flt=None, proj=None):
        doc = self.docs.get((flt or {}).get("_id"))
        return dict(doc) if doc else None

    def insert_one(self, doc):
        self.docs[doc["_id"]] = dict(doc)

    def update_one(self, flt, upd, upsert=False):
        doc = self.docs.setdefault(flt["_id"], {"_id": flt["_id"]})
        doc.update(upd.get("$set", {}))


class _Col(_Settings):
    def __init__(self):
        super().__init__()
        self.docs = {}

    def find(self, flt=None):
        return [dict(d) for d in self.docs.values()]


class _Db:
    def __init__(self):
        self.cols = {}

    def __getitem__(self, name):
        return self.cols.setdefault(name, _Col())


class SlotTests(unittest.TestCase):
    def setUp(self):
        clone.invalidate()
        self.col = _Settings()
        self._env = {k: os.environ.get(k) for k in
                     ("CLONE_BOT_TOKEN1", "CLONE_BOT_TOKEN2", "CLONE_BOT_TOKEN3", "CLONE_SLOTS")}
        for key in ("CLONE_BOT_TOKEN1", "CLONE_BOT_TOKEN2", "CLONE_BOT_TOKEN3"):
            os.environ.pop(key, None)
        os.environ.pop("CLONE_SLOTS", None)

    def tearDown(self):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        clone.invalidate()

    def test_three_slots_by_default(self):
        self.assertEqual(clone.slot_numbers(), [1, 2, 3])
        os.environ["CLONE_SLOTS"] = "5"
        self.assertEqual(clone.slot_numbers(), [1, 2, 3, 4, 5])
        os.environ["CLONE_SLOTS"] = "99"
        self.assertEqual(len(clone.slot_numbers()), clone.MAX_SLOTS)

    def test_env_token_fills_a_slot(self):
        os.environ["CLONE_BOT_TOKEN2"] = "222222222:" + "B" * 35
        slot = clone.slot_config(self.col, 2)
        self.assertEqual(slot["token_source"], "env")
        self.assertTrue(slot["token"].startswith("222222222:"))
        self.assertTrue(slot["enabled"])
        self.assertEqual(clone.slot_config(self.col, 1)["token"], "")

    def test_panel_token_wins_over_env(self):
        os.environ["CLONE_BOT_TOKEN1"] = "111111111:" + "C" * 35
        panel_token = "999999999:" + "D" * 35
        clone.save_slot(self.col, 1, token=panel_token, owner_id=777)
        slot = clone.slot_config(self.col, 1)
        self.assertEqual(slot["token"], panel_token)
        self.assertEqual(slot["token_source"], "panel")
        self.assertEqual(slot["owner_id"], 777)

    def test_slot_numbers_are_bounded(self):
        with self.assertRaises(ValueError):
            clone.save_slot(self.col, 4, token="123456789:" + "E" * 35)

    def test_token_validation(self):
        good = "123456789:" + "A" * 35
        self.assertEqual(clone.validate_token(f" '{good}' "), good)
        for bad in ("", "hello", "123456789", "123456789:short", "abc:defghijklmnopqrstuvwxyz0123456789"):
            with self.assertRaises(ValueError, msg=bad):
                clone.validate_token(bad)

    def test_token_is_masked(self):
        token = "123456789:" + "S" * 40
        masked = clone.mask_token(token)
        self.assertTrue(masked.startswith("123456789:"))
        self.assertIn("••••", masked)
        self.assertLess(len(masked), 25)
        self.assertNotIn("S" * 10, masked)
        self.assertEqual(clone.mask_token(None), "Not set")

    def test_master_key_and_base_are_stored(self):
        key = "TGAS2" + "1234567890"
        clone.set_master_api_key(self.col, key, 1)
        self.assertEqual(clone.master_api_key(self.col), key)
        clone.set_api_base(self.col, "https://api.example.com/api/v1/", 1)
        self.assertEqual(clone.api_base(self.col), "https://api.example.com/api/v1")
        with self.assertRaises(ValueError):
            clone.set_api_base(self.col, "not-a-url")
        with self.assertRaises(ValueError):
            clone.set_master_api_key(self.col, "short")

    def test_api_base_falls_back_to_the_developer_api(self):
        self.assertEqual(clone.api_base(self.col), developer_api.base_url())

    def test_delete_clears_the_slot(self):
        clone.save_slot(self.col, 3, token="123456789:" + "F" * 35, owner_id=5)
        clone.delete_slot(self.col, 3)
        self.assertEqual(clone.slot_config(self.col, 3)["token"], "")


class PricingTests(unittest.TestCase):
    def test_markup_is_applied_on_top_of_the_website_price(self):
        # provider $0.30 → website 0.30 × 1.2 × ₹100 = ₹36 → +10% clone markup
        self.assertEqual(clone.price_inr("0.30", 0), 36.0)
        self.assertEqual(clone.price_inr("0.30", 10), 39.6)

    def test_api_price_skips_the_website_markup(self):
        self.assertEqual(clone.api_price_inr("0.36", 10), 39.6)

    def test_rows_are_cheapest_first_and_out_of_stock_is_dropped(self):
        rows = clone.country_rows({
            "IN": {"name": "India", "qty": 3, "price": "0.40"},
            "PH": {"name": "Philippines", "qty": 1, "price": "0.10"},
            "XX": {"name": "Empty", "qty": 0, "price": "0.05"},
            "BAD": {"name": "Broken", "qty": 2, "price": "abc"},
        }, 0)
        self.assertEqual([r["code"] for r in rows], ["PH", "IN"])
        self.assertEqual(rows[0]["price"], 12.0)

    def test_money_formatting(self):
        self.assertEqual(clone.money(1234.5), "₹1,234.50")
        self.assertEqual(clone.money(None), "₹0.00")


class MenuTests(unittest.TestCase):
    def test_menu_is_exactly_the_requested_layout(self):
        markup = clone.main_menu_markup()
        labels = [[b.text for b in row] for row in markup.inline_keyboard]
        self.assertEqual(labels[0], ["Buy Telegram Account"])
        self.assertEqual(labels[1], ["Recharge", "Account"])
        self.assertEqual(labels[2], ["More", "Support"])

    def test_buttons_carry_premium_icons(self):
        for row in clone.main_menu_markup().inline_keyboard:
            for button in row:
                self.assertTrue(button.icon_custom_emoji_id, button.text)
                self.assertIsNone(re.search(r"[\U0001F300-\U0001FAFF]", button.text or ""),
                                  button.text)

    def test_buy_goes_straight_to_countries(self):
        src = source()
        buy = src[src.index('F.data == "cl_buy"'):]
        buy = buy[:buy.index('F.data.startswith("cl_cp:")')]
        self.assertIn("render_countries(", buy)
        # No server / operator picker anywhere in the clone buy flow.
        self.assertNotIn("Choose Server", src)
        self.assertNotIn("srv2_terms", src)
        self.assertNotIn("cl_server", src)

    def test_country_keyboard_paginates_with_the_page_marker(self):
        rows = [{"code": f"C{i:02d}", "name": f"Country {i}", "qty": 1, "price": 10.0 + i}
                for i in range(45)]
        first = clone.countries_markup(rows, 0)
        page_buttons = [b.text for row in first.inline_keyboard for b in row
                        if str(b.callback_data).startswith("cl_cp:")]
        self.assertEqual(page_buttons[:3], ["• 1 •", "2", "3"])
        self.assertEqual(len([b for row in first.inline_keyboard for b in row
                              if str(b.callback_data).startswith("cl_c:")]), clone.COUNTRY_PAGE)

    def test_welcome_shows_balance(self):
        text = clone.welcome_text("Sonu", {"_id": 42, "balance": 99.5}, "TGA Store 1")
        self.assertIn("42", text)
        self.assertIn("₹99.50", text)


class IsolationTests(unittest.TestCase):
    def test_every_clone_gets_its_own_collections(self):
        db = _Db()
        first = clone.clone_collections(db, 1)
        second = clone.clone_collections(db, 2)
        self.assertIsNot(first["users"], second["users"])
        self.assertEqual(clone.clone_collections(db, 1)["orders"].__class__,
                         clone.clone_collections(db, 1)["users"].__class__)
        for key in ("users", "orders", "deposits", "settings"):
            self.assertNotEqual(first[key], second[key])

    def test_clone_user_and_balance(self):
        col = _Col()
        user = clone.get_or_create_clone_user(col, 5, "buyer")
        self.assertEqual(user["balance"], 0.0)
        self.assertEqual(clone.credit_balance(col, 5, 250), 250.0)
        self.assertEqual(clone.get_or_create_clone_user(col, 5)["balance"], 250.0)


class RechargeTests(unittest.TestCase):
    def test_defaults_keep_manual_approval(self):
        col = _Col()
        cfg = clone.clone_settings(col)
        self.assertIsNone(cfg["upi_id"])
        self.assertIsNone(cfg["upi_qr_file_id"])
        self.assertFalse(cfg["maintenance"])
        self.assertEqual(cfg["min_deposit"], clone.DEFAULT_MIN_DEPOSIT)

    def test_settings_update_merges(self):
        col = _Col()
        clone.update_clone_settings(col, upi_id="pay@bank", min_deposit=100)
        cfg = clone.clone_settings(col)
        self.assertEqual(cfg["upi_id"], "pay@bank")
        self.assertEqual(cfg["min_deposit"], 100)

    def test_no_automatic_gateway_inside_the_clone(self):
        src = source()
        for forbidden in ("create_upi_invoice", "verify_upi_invoice", "verify_fampay_invoice",
                          "verify_cwallet_payment", "oxapay"):
            self.assertNotIn(forbidden, src, forbidden)
        self.assertIn("Owner verify karke balance add karega", src)


class ApiClientTests(unittest.TestCase):
    def test_request_builds_the_documented_query(self):
        seen = {}

        class _Resp:
            @staticmethod
            def json():
                return {"status": "ok", "countries": {}}

        def fake_get(url, params=None, timeout=None, **kwargs):
            seen.update(url=url, params=params)
            return _Resp()

        original = clone.requests.get
        clone.requests.get = fake_get
        try:
            clone.api_request("https://api.example.com/api/v1", "TGAS2KEY", "getNumber",
                              country_code="in")
        finally:
            clone.requests.get = original
        self.assertEqual(seen["params"]["action"], "getNumber")
        self.assertEqual(seen["params"]["apiKey"], "TGAS2KEY")
        self.assertEqual(seen["params"]["country_code"], "in")

    def test_error_status_becomes_an_exception(self):
        class _Resp:
            @staticmethod
            def json():
                return {"status": "error", "message": "Insufficient balance."}

        original = clone.requests.get
        clone.requests.get = lambda *a, **k: _Resp()
        try:
            with self.assertRaises(clone.ApiError):
                clone.api_request("https://x/api/v1", "KEY", "getNumber", country_code="in")
        finally:
            clone.requests.get = original

    def test_missing_key_is_reported(self):
        with self.assertRaises(clone.ApiError):
            clone.api_request("https://x/api/v1", "", "get_balance")


class WiringTests(unittest.TestCase):
    def setUp(self):
        self.bot_src = source("bot.py")

    def test_main_bot_has_the_hub(self):
        self.assertIn("clone_system.register_hub_handlers(", self.bot_src)
        self.assertIn('callback_data="clone_home"', self.bot_src)
        self.assertIn("clone_system.restore_all(", self.bot_src)
        self.assertIn('Command("clone")', source())

    def test_hub_is_admin_only(self):
        body = source()
        hub = body[body.index("def register_hub_handlers("):]
        guards = hub.count("if not is_admin(")
        self.assertGreaterEqual(guards, 12, guards)
        self.assertGreaterEqual(hub.count("⛔ Admin only."), 10)
        self.assertIn("sirf admin ke liye hai (testing)", hub)

    def test_every_hub_action_has_a_handler(self):
        src = source()
        for callback in ("clone_home", "clone_slot:", "clone_new:", "clone_start:", "clone_stop:",
                         "clone_del:", "clone_owner:", "clone_setkey", "clone_setbase",
                         "clone_setmarkup"):
            self.assertIn(callback, src, callback)

    def test_owner_panel_is_owner_only(self):
        src = source()
        self.assertIn("def is_owner(", src)
        self.assertIn("Sirf owner.", src)
        self.assertIn('F.data == "cl_admin"', src)

    def test_clone_buys_through_the_public_api_only(self):
        src = source()
        for action in ("available_countries", "getNumber", "getCode"):
            self.assertIn(f'"{action}"', src, action)
        # No direct provider/database access from the clone engine.
        self.assertNotIn("s3_catalog", src)
        self.assertNotIn("orders_col", src)
        self.assertNotIn("users_col", src)

    def test_shutdown_stops_every_clone(self):
        self.assertIn("clone_system.stop_all()", self.bot_src)

        stopped = []

        class _App:
            async def stop(self):
                stopped.append("app")

        class _Task:
            def done(self):
                return False

            def cancel(self):
                stopped.append("cancel")

            def __await__(self):
                if False:
                    yield

        clone.REGISTRY[901] = _App()
        clone.TASKS[901] = _Task()
        clone.REGISTRY[902] = _App()
        try:
            asyncio.run(clone.stop_all())
        finally:
            clone.REGISTRY.pop(901, None)
            clone.REGISTRY.pop(902, None)
            clone.TASKS.pop(901, None)
        self.assertEqual(stopped.count("app"), 2)
        self.assertEqual(stopped.count("cancel"), 1)
        self.assertNotIn(901, clone.REGISTRY)
        self.assertNotIn(901, clone.TASKS)

    def test_one_clone_crash_does_not_escape_polling(self):
        src = source()
        self.assertIn("a dead clone must never kill the main bot", src)
        self.assertIn("REGISTRY.pop(self.slot, None)", src)

    def test_env_tokens_are_documented(self):
        env = (ROOT / "example.env").read_text(encoding="utf-8")
        for n in (1, 2, 3):
            self.assertIn(f"CLONE_BOT_TOKEN{n}=", env, n)
        self.assertIn("CLONE_SLOTS=", env)


class ProbeTests(unittest.TestCase):
    def test_probe_rejects_a_bad_format_without_network(self):
        ok, message = asyncio.run(clone.probe_token("nonsense"))
        self.assertFalse(ok)
        self.assertTrue(message)

    def test_probe_accepts_a_valid_answer(self):
        class _Me:
            username = "clone_demo_bot"

        class _Bot:
            def __init__(self, token=None, **kwargs):
                self.token = token
                self.session = type("S", (), {"close": staticmethod(lambda: asyncio.sleep(0))})()

            async def get_me(self):
                return _Me()

        original = clone.Bot
        clone.Bot = _Bot
        try:
            ok, username = asyncio.run(clone.probe_token("123456789:" + "A" * 35))
        finally:
            clone.Bot = original
        self.assertTrue(ok)
        self.assertEqual(username, "clone_demo_bot")


if __name__ == "__main__":
    unittest.main()
