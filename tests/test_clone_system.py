"""Clone bots: every buyer can run their own store bot on their own token.

A clone is fully independent — own token, own collections, own admin (the user
who registered the token) — and gets stock from the main Developer API with a
key its owner pastes inside his own ``/admin`` panel.

Locked in here (all English, like the main bot):

* slot bookkeeping (``CLONE_BOT_TOKEN1..3`` env fallback + panel values, masked),
* **one user = one clone**, and one token can never run twice,
* the exact main-bot menus the owner asked for (Buy / Recharge·Account /
  Refer & Earn·More / Support and Balance·Transfer / Redeem·History / Settings),
* language + currency per clone user, the dashboard showing the *clone bot's*
  own name and the user's real first name (never “Friend”),
* price maths (website formula + profit %) and cheapest-first stock,
* the sectioned owner panel (Business · API · Payments · Pricing · Settings ·
  Statistics) with its own FamPay / UPI / Binance / OxaPay guides,
* per-slot data isolation, the manual-approval recharge flow,
* the restart notice and the “one bad clone never kills the main bot” rules.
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
import clone_app  # noqa: E402
import clone_core  # noqa: E402
import clone_flows  # noqa: E402
import clone_pay  # noqa: E402
import clone_s1  # noqa: E402
import clone_ui  # noqa: E402
import developer_api  # noqa: E402

CLONE_MODULES = ("clone.py", "clone_core.py", "clone_pay.py", "clone_ui.py",
                 "clone_app.py", "clone_flows.py")


def source(name: str = "clone.py") -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class _Settings:
    """Tiny in-memory Mongo stand-in (find_one / insert_one / update_one)."""

    def __init__(self):
        self.docs = {}

    @staticmethod
    def _match(doc, flt):
        for key, want in (flt or {}).items():
            have = doc.get(key)
            if isinstance(want, dict):
                if "$gte" in want and not (have is not None and have >= want["$gte"]):
                    return False
                if "$ne" in want and have == want["$ne"]:
                    return False
            elif have != want:
                return False
        return True

    def find_one(self, flt=None, proj=None):
        for doc in self.docs.values():
            if self._match(doc, flt):
                return dict(doc)
        return None

    def find(self, flt=None, proj=None):
        return [dict(d) for d in self.docs.values() if self._match(d, flt)]

    def count_documents(self, flt=None):
        return len(self.find(flt))

    def insert_one(self, doc):
        self.docs.setdefault(doc["_id"], dict(doc))
        return type("R", (), {"inserted_id": doc["_id"]})()

    def update_one(self, flt, upd, upsert=False):
        for doc in list(self.docs.values()):
            if self._match(doc, flt):
                if "$set" in upd:
                    doc.update(upd["$set"])
                if "$inc" in upd:
                    for key, delta in upd["$inc"].items():
                        doc[key] = doc.get(key, 0) + delta
                return type("R", (), {"modified_count": 1})()
        if upsert:
            doc = {"_id": (flt or {}).get("_id")}
            if "$set" in upd:
                doc.update(upd["$set"])
            if "$inc" in upd:
                for key, delta in upd["$inc"].items():
                    doc[key] = doc.get(key, 0) + delta
            self.docs[doc["_id"]] = doc
            return type("R", (), {"modified_count": 1})()
        return type("R", (), {"modified_count": 0})()


class _Col(_Settings):
    pass


class _Db:
    def __init__(self):
        self.cols = {}

    def __getitem__(self, name):
        return self.cols.setdefault(name, _Col())


class _User:
    """Minimal aiogram user."""

    def __init__(self, user_id=7, username="buyer", first_name="Sonu"):
        self.id = user_id
        self.username = username
        self.first_name = first_name


def _reset_env():
    for key in ("CLONE_BOT_TOKEN1", "CLONE_BOT_TOKEN2", "CLONE_BOT_TOKEN3", "CLONE_SLOTS",
                "CLONE_OWNER1"):
        os.environ.pop(key, None)
    clone.invalidate()


def clone_collections_owner(db, owner_id: int) -> dict:
    return clone.clone_collections(db, 1, owner_id)


def clone_collections_legacy(db, n: int) -> dict:
    """Old per-slot naming (``clone1_users`` …) used before the owner-scoped move."""
    prefix = f"clone{int(n)}_"
    return {name: db[prefix + name]
            for name in ("users", "orders", "deposits", "settings")}


def _token(n: int) -> str:
    return f"{n}{n}{n}{n}{n}{n}{n}{n}{n}:" + chr(64 + n) * 35


# ==========================================================================
#  slots & settings
# ==========================================================================
class SlotTests(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in
                     ("CLONE_BOT_TOKEN1", "CLONE_BOT_TOKEN2", "CLONE_BOT_TOKEN3",
                      "CLONE_SLOTS", "CLONE_OWNER1")}
        _reset_env()
        self.col = _Settings()

    def tearDown(self):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        _reset_env()

    def test_slot_range_defaults_and_grows(self):
        self.assertEqual(clone.slot_numbers(), list(range(1, clone.DEFAULT_SLOTS + 1)))
        os.environ["CLONE_SLOTS"] = "5"
        self.assertEqual(clone.slot_numbers(), [1, 2, 3, 4, 5])
        os.environ["CLONE_SLOTS"] = "99"
        self.assertEqual(len(clone.slot_numbers()), clone.MAX_SLOTS)

    def test_saved_slots_extend_the_range(self):
        clone.save_slot(self.col, 12, token=_token(1), owner_id=11)
        self.assertIn(12, clone.slot_numbers(self.col))
        self.assertEqual(clone.slot_config(self.col, 12)["owner_id"], 11)

    def test_env_token_fills_a_slot(self):
        os.environ["CLONE_BOT_TOKEN2"] = _token(2)
        slot = clone.slot_config(self.col, 2)
        self.assertEqual(slot["token_source"], "env")
        self.assertTrue(slot["enabled"])
        self.assertEqual(clone.slot_config(self.col, 1)["token"], "")

    def test_panel_token_wins_over_env(self):
        os.environ["CLONE_BOT_TOKEN1"] = _token(1)
        panel_token = _token(3)
        clone.save_slot(self.col, 1, token=panel_token, owner_id=777)
        slot = clone.slot_config(self.col, 1)
        self.assertEqual(slot["token"], panel_token)
        self.assertEqual(slot["token_source"], "panel")
        self.assertEqual(slot["owner_id"], 777)

    def test_slots_are_bounded(self):
        with self.assertRaises(ValueError):
            clone.save_slot(self.col, clone.MAX_SLOTS + 1, token=_token(1))
        with self.assertRaises(ValueError):
            clone.save_slot(self.col, 0, token=_token(1))

    def test_token_validation(self):
        good = _token(9)
        self.assertEqual(clone.validate_token(f" '{good}' "), good)
        for bad in ("", "hello", "123456789", "123456789:short",
                    "abc:defghijklmnopqrstuvwxyz0123456789"):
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

    def test_shared_config_base_and_markup(self):
        clone.set_api_base(self.col, "https://api.example.com/api/v1/", 1)
        self.assertEqual(clone.api_base(self.col), "https://api.example.com/api/v1")
        self.assertEqual(clone.set_default_markup(self.col, "18"), 18.0)
        self.assertEqual(clone.default_markup(self.col), 18.0)
        with self.assertRaises(ValueError):
            clone.set_api_base(self.col, "not-a-url")
        with self.assertRaises(ValueError):
            clone.set_default_markup(self.col, "abc")

    def test_a_clone_can_never_borrow_the_store_api_key(self):
        """No fallback: without his own key a clone simply cannot buy."""
        self.assertFalse(hasattr(clone, "master_api_key"))
        self.assertFalse(hasattr(clone, "set_master_api_key"))
        self.assertFalse(hasattr(clone_core, "master_api_key"))

    def test_api_base_falls_back_to_the_developer_api(self):
        self.assertEqual(clone.api_base(self.col), developer_api.base_url())

    def test_delete_clears_the_slot(self):
        clone.save_slot(self.col, 3, token=_token(3), owner_id=5)
        clone.delete_slot(self.col, 3)
        self.assertEqual(clone.slot_config(self.col, 3)["token"], "")


class OneClonePerUserTests(unittest.TestCase):
    def setUp(self):
        _reset_env()
        self.col = _Settings()

    def tearDown(self):
        _reset_env()

    def test_first_clone_takes_the_first_free_slot(self):
        slot = clone.create_clone(self.col, 555, _token(1), username="my_store_bot")
        self.assertEqual(slot, 1)
        cfg = clone.slot_config(self.col, slot)
        self.assertEqual(cfg["owner_id"], 555)
        self.assertEqual(cfg["username"], "my_store_bot")
        self.assertTrue(cfg["enabled"])
        self.assertEqual(clone.owner_slot(self.col, 555), 1)

    def test_second_clone_for_the_same_user_is_rejected(self):
        clone.create_clone(self.col, 555, _token(1))
        with self.assertRaises(ValueError) as ctx:
            clone.create_clone(self.col, 555, _token(2))
        self.assertIn("only one", str(ctx.exception).lower())
        self.assertEqual(clone.owner_slot(self.col, 555), 1)

    def test_the_same_token_cannot_run_twice(self):
        token = _token(3)
        clone.create_clone(self.col, 111, token)
        with self.assertRaises(ValueError):
            clone.create_clone(self.col, 222, token)

    def test_a_second_user_gets_the_next_slot(self):
        self.assertEqual(clone.create_clone(self.col, 111, _token(4)), 1)
        self.assertEqual(clone.create_clone(self.col, 222, _token(5)), 2)
        self.assertEqual(clone.owner_slot(self.col, 222), 2)

    def test_assign_respects_the_rule(self):
        clone.assign_slot(self.col, 1, token=_token(6), owner_id=900)
        with self.assertRaises(ValueError):
            clone.assign_slot(self.col, 2, token=_token(7), owner_id=900)


# ==========================================================================
#  server 1 (store accounts) + server 2 (stock API)
# ==========================================================================
class ServerOneTests(unittest.TestCase):
    def setUp(self):
        _reset_env()
        self.col = _Settings()
        self.db = _Db()

    def tearDown(self):
        _reset_env()

    def _stock(self):
        self.db["countries"].insert_one({"_id": "India", "name": "India", "price": 100.0,
                                         "stock": 2})
        self.db["countries"].insert_one({"_id": "Phil", "name": "Philippines",
                                         "price": 60.0, "stock": 1})
        self.db["countries"].insert_one({"_id": "Gone", "name": "Empty", "price": 90.0,
                                         "stock": 0})
        for n in ("919812345678", "919811111111"):
            self.db["numbers"].insert_one({"_id": n, "number": n, "country": "India",
                                           "used": False, "string_session": "sess",
                                           "password": None})

    def test_rows_apply_the_owner_profit_and_drop_empty_stock(self):
        self._stock()
        rows = clone_s1.stock_rows(self.db, 20)
        self.assertEqual([r["name"] for r in rows], ["Philippines", "India"])
        self.assertEqual(rows[0]["price"], 72.0)          # 60 + 20 %
        self.assertEqual(rows[1]["price"], 120.0)         # 100 + 20 %
        self.assertEqual(clone_s1.stock_rows(self.db, 0)[0]["price"], 60.0)

    def test_a_number_is_sold_only_once(self):
        self._stock()
        first = clone_s1.claim_number(self.db, "India")
        second = clone_s1.claim_number(self.db, "India")
        third = clone_s1.claim_number(self.db, "India")
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertNotEqual(first["number"], second["number"])
        self.assertIsNone(third)
        self.assertEqual(self.db["countries"].find_one({"_id": "India"})["stock"], 0)

    def test_a_rolled_back_number_goes_back_on_the_shelf(self):
        self._stock()
        doc = clone_s1.claim_number(self.db, "India")
        clone_s1.release_number(self.db, "India", doc)
        self.assertEqual(self.db["countries"].find_one({"_id": "India"})["stock"], 2)
        self.assertFalse(self.db["numbers"].find_one({"_id": doc["_id"]})["used"])

    def test_server_1_follows_the_main_bot_switch(self):
        self.assertTrue(clone_s1.server1_active(self.col))
        self.col.update_one({"_id": "server_config"}, {"$set": {"s1": "maintenance"}},
                            upsert=True)
        self.assertFalse(clone_s1.server1_active(self.col))
        self.assertEqual(clone_s1.server1_state(self.col), "maintenance")
        self.col.update_one({"_id": "server_config"}, {"$set": {"s1": "active"}})
        self.assertTrue(clone_s1.server1_active(self.col))

    def test_stock_rows_never_raise_on_a_broken_document(self):
        self.db["countries"].insert_one({"_id": "X", "name": "Broken", "price": "abc",
                                         "stock": "3"})
        self.assertEqual(clone_s1.stock_rows(self.db, 10), [])


class CutBalanceTests(unittest.TestCase):
    def setUp(self):
        self.col = _Settings()
        self.col.insert_one({"_id": 42, "balance": 300.0, "username": "buyer"})

    def test_cut_takes_the_amount_and_returns_the_rest(self):
        cut, left = clone_core.cut_balance(self.col, 42, 120.5)
        self.assertEqual((cut, left), (120.5, 179.5))
        self.assertEqual(self.col.find_one({"_id": 42})["balance"], 179.5)

    def test_cut_never_goes_below_zero(self):
        cut, left = clone_core.cut_balance(self.col, 42, 5000)
        self.assertEqual((cut, left), (300.0, 0.0))

    def test_cut_rejects_bad_input(self):
        for amount in (0, -5, "abc"):
            with self.assertRaises(ValueError):
                clone_core.cut_balance(self.col, 42, amount)
        with self.assertRaises(ValueError):
            clone_core.cut_balance(self.col, 999, 10.0)
        with self.assertRaises(ValueError):
            clone_core.cut_balance(self.col, "abc", 10.0)

    def test_stats_expose_the_money_held_in_wallets(self):
        db = _Db()
        cols = clone_collections_owner(db, 7)
        cols["users"].insert_one({"_id": 1, "balance": 100.0})
        cols["users"].insert_one({"_id": 2, "balance": 50.5})
        stats = clone.clone_stats(db, 1, 7)
        self.assertEqual(stats["users"], 2)
        self.assertEqual(stats["balances"], 150.5)


# ==========================================================================
#  stop / disconnect / data follows the owner
# ==========================================================================
class StopAndDisconnectTests(unittest.TestCase):
    def setUp(self):
        _reset_env()
        self.col = _Settings()
        self.db = _Db()

    def tearDown(self):
        _reset_env()

    def test_stop_only_pauses_the_bot_and_keeps_the_token(self):
        clone.create_clone(self.col, 4242, _token(1), username="my_bot")
        clone.save_slot(self.col, 1, enabled=False)          # what Stop does
        cfg = clone.slot_config(self.col, 1)
        self.assertEqual(cfg["token"], _token(1))
        self.assertFalse(cfg["enabled"])
        self.assertEqual(clone.owner_slot(self.col, 4242), 1)
        self.assertTrue(cfg["owner_id"] == 4242)

    def test_disconnect_removes_the_token_but_frees_the_slot(self):
        clone.create_clone(self.col, 4242, _token(1))
        clone.disconnect_slot(self.col, 1)
        cfg = clone.slot_config(self.col, 1)
        self.assertEqual(cfg["token"], "")
        self.assertIsNone(clone.owner_slot(self.col, 4242))
        self.assertEqual(clone.create_clone(self.col, 4242, _token(2)), 1)

    def test_data_belongs_to_the_owner_not_to_the_slot(self):
        cols = clone.clone_collections(self.db, 1, 4242)
        self.assertIn("clone_u4242_users", self.db.cols)
        cols["users"].insert_one({"_id": 99, "balance": 250.0})
        cols["orders"].insert_one({"_id": "o1", "price": 50.0, "code": "123456"})
        clone.update_clone_settings(cols["settings"], bot_name="Sonu Store", markup=15)

        clone.create_clone(self.col, 4242, _token(1))
        clone.disconnect_slot(self.col, 1)
        slot = clone.create_clone(self.col, 4242, _token(2))   # brand-new slot
        self.assertEqual(slot, 1)

        again = clone.clone_collections(self.db, slot, 4242)
        self.assertIs(again["users"], cols["users"])
        self.assertEqual(again["users"].find_one({"_id": 99})["balance"], 250.0)
        self.assertEqual(clone.clone_settings(again["settings"])["bot_name"], "Sonu Store")
        self.assertEqual(clone.clone_settings(again["settings"])["markup"], 15)
        stats = clone.clone_stats(self.db, slot, 4242)
        self.assertEqual(stats["users"], 1)
        self.assertEqual(stats["orders"], 1)
        self.assertEqual(stats["sales"], 50.0)

    def test_two_owners_never_share_collections(self):
        first = clone.clone_collections(self.db, 1, 111)
        second = clone.clone_collections(self.db, 2, 222)
        self.assertIsNot(first["users"], second["users"])
        self.assertIn("clone_u111_users", self.db.cols)
        self.assertIn("clone_u222_users", self.db.cols)
        first["users"].insert_one({"_id": 1, "balance": 10.0})
        self.assertIsNone(second["users"].find_one({"_id": 1}))

    def test_legacy_per_slot_data_is_migrated_once(self):
        clone.create_clone(self.col, 777, _token(1))
        legacy = clone_collections_legacy(self.db, 1)
        legacy["users"].insert_one({"_id": 5, "balance": 99.0})
        legacy["orders"].insert_one({"_id": "old-1", "price": 12.0})
        self.assertTrue(clone.migrate_slot_data(self.db, self.col, 1))
        owner = clone.clone_collections(self.db, 1, 777)
        self.assertEqual(owner["users"].find_one({"_id": 5})["balance"], 99.0)
        self.assertEqual(owner["orders"].find_one({"_id": "old-1"})["price"], 12.0)
        # second run is a no-op (nothing copied twice)
        self.assertFalse(clone.migrate_slot_data(self.db, self.col, 1))


# ==========================================================================
#  pricing
# ==========================================================================
class PricingTests(unittest.TestCase):
    def test_markup_is_applied_on_top_of_the_website_price(self):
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

    def test_money_and_usdt(self):
        self.assertEqual(clone.money(1234.5), "₹1,234.50")
        self.assertEqual(clone.money(None), "₹0.00")
        self.assertEqual(clone_core.usdt_to_inr(2.5), 250.0)


# ==========================================================================
#  menus / English / dashboard
# ==========================================================================
class MenuTests(unittest.TestCase):
    def test_main_menu_is_exactly_the_requested_layout(self):
        labels = [[b.text for b in row] for row in clone.main_menu_markup().inline_keyboard]
        self.assertEqual(labels[0], ["Buy Telegram Account"])
        self.assertEqual(labels[1], ["Recharge", "Account"])
        self.assertEqual(labels[2], ["Refer & Earn", "More"])
        self.assertEqual(labels[3], ["Support"])

    def test_more_menu_is_exactly_the_requested_layout(self):
        labels = [[b.text for b in row] for row in clone.more_markup().inline_keyboard]
        self.assertEqual(labels[0], ["Balance", "Transfer Balance"])
        self.assertEqual(labels[1], ["Redeem", "History"])
        self.assertEqual(labels[2], ["Settings"])

    def test_buttons_carry_premium_icons_without_plain_emoji(self):
        for markup in (clone.main_menu_markup(), clone.more_markup()):
            for row in markup.inline_keyboard:
                for button in row:
                    self.assertTrue(button.icon_custom_emoji_id, button.text)
                    self.assertIsNone(
                        re.search(r"[\U0001F300-\U0001FAFF]", button.text or ""),
                        button.text)

    def test_buy_opens_the_two_servers(self):
        """Server 1 = store accounts (clone profit), Server 2 = the stock API."""
        src = source("clone_app.py")
        buy = src[src.index('F.data == "cl_buy"'):]
        buy = buy[:buy.index('F.data.startswith("cl_cp:")')]
        self.assertIn("render_servers(", buy)
        for callback in ('F.data == "cl_srv:1"', 'F.data == "cl_srv:2"',
                         'F.data.startswith("cl_s1c:")',
                         'F.data.startswith("cl_s1go:")'):
            self.assertIn(callback, src, callback)
        labels = [b.text for row in clone_ui.servers_markup(True).inline_keyboard
                  for b in row]
        self.assertIn("Server 1 (Main Server)", labels)
        self.assertIn("Server 2 (Good Quality)", labels)
        off = [b.text for row in clone_ui.servers_markup(False).inline_keyboard
               for b in row]
        self.assertTrue(any("Server 1 (Main Server) — OFF" == text for text in off), off)

    def test_server_titles_keep_the_store_wording(self):
        self.assertEqual(clone_ui.SERVER_TITLES[1], "Server 1 (Main Server)")
        self.assertEqual(clone_ui.SERVER_TITLES[2], "Server 2 (Good Quality)")
        text = clone_ui.servers_text(True, {"balance": 10})
        self.assertIn("Server 1 (Main Server)", text)
        self.assertIn("Server 2 (Good Quality)", text)

    def test_country_keyboard_paginates_with_the_page_marker(self):
        rows = [{"code": f"C{i:02d}", "name": f"Country {i}", "qty": 1, "price": 10.0 + i}
                for i in range(45)]
        first = clone.countries_markup(rows, 0)
        page_buttons = [b.text for row in first.inline_keyboard for b in row
                        if str(b.callback_data).startswith("cl_cp:")]
        self.assertIn("• 1 •", page_buttons)
        self.assertIn("2", page_buttons)

    def test_dashboard_shows_the_real_name_and_the_clone_bot_name(self):
        text = clone_ui.dashboard_text(_User(first_name="Ravi", username="ravi"),
                                       "Sonu Store",
                                       account={"_id": 42, "balance": 99.5,
                                                "first_name": "Ravi"})
        self.assertIn("Ravi", text)
        self.assertIn("Sonu Store", text)
        self.assertIn("₹99.50", text)
        self.assertNotIn("Friend", text)
        self.assertNotIn("TGA Store", text)

    def test_dashboard_falls_back_to_the_username_then_a_friendly_word(self):
        without_name = clone_ui.dashboard_text(None, "My Shop",
                                               account={"_id": 1, "username": "ravi"})
        self.assertIn("@ravi", without_name)
        empty = clone_ui.dashboard_text(None, "My Shop", account={"_id": 1})
        self.assertIn("there", empty)

    def test_every_clone_module_is_english_only(self):
        devanagari = re.compile(r"[\u0900-\u097F]")
        for name in CLONE_MODULES:
            text = source(name)
            found = devanagari.findall(text)
            self.assertFalse(found, f"{name} has Hindi text: {found[:5]}")

    def test_language_and_currency_are_available(self):
        lang_markup = clone_ui.language_markup("en")
        codes = [b.callback_data for row in lang_markup.inline_keyboard for b in row]
        for code in ("cl_lang:en", "cl_lang:ru", "cl_lang:ar", "cl_lang:zh", "cl_lang:id"):
            self.assertIn(code, codes)
        cur_markup = clone_ui.currency_markup("INR")
        cbs = [b.callback_data for row in cur_markup.inline_keyboard for b in row]
        self.assertIn("cl_cur:INR", cbs)
        self.assertIn("cl_cur:USD", cbs)

    def test_currency_changes_the_displayed_amount(self):
        inr = clone_ui.display_money({"currency": "INR"}, 500)
        usd = clone_ui.display_money({"currency": "USD"}, 500)
        self.assertEqual(inr, "₹500.00")
        self.assertEqual(usd, "$5.00")


# ==========================================================================
#  wallet / referral
# ==========================================================================
class WalletTests(unittest.TestCase):
    def test_every_clone_gets_its_own_collections(self):
        db = _Db()
        first = clone.clone_collections(db, 1)
        second = clone.clone_collections(db, 2)
        for key in ("users", "orders", "deposits", "settings"):
            self.assertIsNot(first[key], second[key])

    def test_clone_user_and_balance(self):
        col = _Col()
        user = clone.get_or_create_clone_user(col, 5, "buyer", "Ravi")
        self.assertEqual(user["balance"], 0.0)
        self.assertEqual(user["first_name"], "Ravi")
        self.assertEqual(clone.credit_balance(col, 5, 250), 250.0)
        self.assertTrue(clone_core.debit_balance(col, 5, 50))
        self.assertEqual(clone.get_or_create_clone_user(col, 5)["balance"], 200.0)
        self.assertFalse(clone_core.debit_balance(col, 5, 10_000))

    def test_transfer_between_two_clone_users(self):
        col = _Col()
        clone.get_or_create_clone_user(col, 1, "a")
        clone.get_or_create_clone_user(col, 2, "b")
        clone.credit_balance(col, 1, 500)
        ok, msg = clone_core.transfer_balance(col, 1, 2, 200)
        self.assertTrue(ok, msg)
        self.assertEqual(col.find_one({"_id": 1})["balance"], 300.0)
        self.assertEqual(col.find_one({"_id": 2})["balance"], 200.0)
        ok, msg = clone_core.transfer_balance(col, 1, 99, 10)
        self.assertFalse(ok)
        ok, msg = clone_core.transfer_balance(col, 1, 1, 10)
        self.assertFalse(ok)
        ok, msg = clone_core.transfer_balance(col, 1, 2, 10_000)
        self.assertFalse(ok)

    def test_referral_link_and_commission(self):
        col = _Col()
        clone.get_or_create_clone_user(col, 10, "a")
        clone.get_or_create_clone_user(col, 20, "b")
        self.assertEqual(clone_core.referral_link("@my_store_bot", 10),
                         "https://t.me/my_store_bot?start=ref_10")
        self.assertTrue(clone_core.register_referral(col, 20, 10))
        self.assertEqual(col.find_one({"_id": 10})["referrals"], 1)
        bonus = clone_core.apply_referral(col, 20, 10, 2, 1000)
        self.assertEqual(bonus, 20.0)
        self.assertEqual(col.find_one({"_id": 10})["balance"], 20.0)
        self.assertEqual(clone_core.apply_referral(col, 20, 20, 2, 1000), 0.0)

    def test_stats_count_users_orders_sales_and_recharges(self):
        db = _Db()
        cols = clone.clone_collections(db, 1)
        cols["users"].insert_one({"_id": 5, "balance": 10.0})
        cols["users"].insert_one({"_id": 6, "balance": 0.0})
        cols["orders"].insert_one({"_id": "o1", "user_id": 5, "price": 33.0, "code": "1"})
        cols["orders"].insert_one({"_id": "o2", "user_id": 6, "price": 12.5})
        cols["deposits"].insert_one({"_id": "d1", "amount": 100.0, "status": "approved"})
        cols["deposits"].insert_one({"_id": "d2", "amount": 50.0, "status": "pending"})
        stats = clone.clone_stats(db, 1)
        self.assertEqual(stats["users"], 2)
        self.assertEqual(stats["orders"], 2)
        self.assertEqual(stats["sales"], 45.5)
        self.assertEqual(stats["deposits"], 100.0)
        self.assertEqual(stats["codes"], 1)
        self.assertEqual(stats["pending_deposits"], 1)


# ==========================================================================
#  payments
# ==========================================================================
class PaymentTests(unittest.TestCase):
    def setUp(self):
        self.col = _Col()

    def test_every_requested_gateway_exists_with_a_guide(self):
        for provider in ("fampay", "upi_gateway", "binance", "oxapay",
                         "manual_upi"):
            spec = clone_pay.PROVIDERS[provider]
            self.assertTrue(spec["guide"].startswith("<h2>"), provider)
            self.assertGreater(len(spec["guide"]), 200, provider)
            self.assertTrue(spec["fields"], provider)
        # FamPay is the provider the owner named explicitly.
        self.assertIn("fampay.rulebreaker.cc", clone_pay.PROVIDERS["fampay"]["guide"])

    def test_a_provider_is_ready_only_when_required_fields_are_set(self):
        cfg = clone.clone_settings(self.col)
        self.assertFalse(clone_pay.provider_ready(cfg, "fampay"))
        clone_pay.set_payment_field(self.col, "fampay_key", "KEY123456")
        cfg = clone.clone_settings(self.col)
        self.assertFalse(clone_pay.provider_ready(cfg, "fampay"))
        clone_pay.set_payment_field(self.col, "fampay_upi", "name@fam")
        cfg = clone.clone_settings(self.col)
        self.assertTrue(clone_pay.provider_ready(cfg, "fampay"))
        self.assertIn("fampay", clone_pay.available_methods(cfg))

    def test_payment_fields_are_validated(self):
        with self.assertRaises(ValueError):
            clone_pay.set_payment_field(self.col, "fampay_upi", "not-a-upi")
        with self.assertRaises(ValueError):
            clone_pay.set_payment_field(self.col, "upi_gateway_url", "nope")
        with self.assertRaises(ValueError):
            clone_pay.set_payment_field(self.col, "binance_key", "short")
        with self.assertRaises(ValueError):
            clone_pay.set_payment_field(self.col, "fampay_qr_file_id", "text")

    def test_secrets_are_masked_in_the_panel(self):
        clone_pay.set_payment_field(self.col, "fampay_key", "ABCDEF1234567890")
        cfg = clone.clone_settings(self.col)
        shown = clone_pay.field_value(cfg, "fampay_key")
        self.assertNotIn("ABCDEF1234567890", shown)
        self.assertIn("••", shown)

    def test_fampay_verification_uses_the_owner_key(self):
        seen = {}

        def fake(reference, api_key=None):
            seen.update(reference=reference, api_key=api_key)
            return {"success": True, "amount": 500, "received": True}

        original = clone_pay.auto_pay.verify_fampay_invoice
        clone_pay.auto_pay.verify_fampay_invoice = fake
        try:
            cfg = {"fampay_key": "OWNERKEY1"}
            result = clone_pay.verify_fampay(cfg, "123456789012")
        finally:
            clone_pay.auto_pay.verify_fampay_invoice = original
        self.assertTrue(result["success"])
        self.assertEqual(seen["api_key"], "OWNERKEY1")
        self.assertEqual(seen["reference"], "123456789012")

    def test_binance_passes_owner_credentials(self):
        calls = {}
        original_b = clone_pay.auto_pay.verify_binance_order

        def fake_b(order_id, **kwargs):
            calls["binance"] = (order_id, kwargs)
            return {"success": True, "amount": 5}

        clone_pay.auto_pay.verify_binance_order = fake_b
        try:
            clone_pay.verify_binance({"binance_key": "BK", "binance_secret": "BS"}, "ord1")
        finally:
            clone_pay.auto_pay.verify_binance_order = original_b
        self.assertEqual(calls["binance"][1]["api_key"], "BK")
        self.assertEqual(calls["binance"][1]["api_secret"], "BS")

    def test_cwallet_is_gone_everywhere(self):
        """Only OxaPay stays for crypto — no Cwallet address / txid flow."""
        self.assertNotIn("cwallet", clone_pay.PROVIDERS)
        self.assertNotIn("cwallet", clone_pay.PROVIDER_ORDER)
        self.assertFalse(hasattr(clone_pay, "verify_cwallet"))
        self.assertFalse(hasattr(clone_ui, "cwallet_pay_text"))
        self.assertNotIn("cwallet_key", clone.clone_settings(self.col))

    def test_oxapay_is_an_invoice_link_not_an_address(self):
        spec = clone_pay.PROVIDERS["oxapay"]
        self.assertEqual(spec["fields"], ["oxapay_key"])
        for word in ("invoice", "link"):
            self.assertIn(word, spec["guide"].lower())
        self.assertIn("no wallet address", spec["guide"].lower())

    def test_oxapay_invoice_converts_inr_to_usdt(self):
        original = clone_pay.oxapay.create_invoice
        seen = {}

        def fake(amount_usd, order_id, api_key=None):
            seen.update(amount=amount_usd, order=order_id, key=api_key)
            return {"success": True, "data": {"track_id": "T1", "payment_url": "https://p"}}

        clone_pay.oxapay.create_invoice = fake
        try:
            result = clone_pay.create_oxapay({"oxapay_key": "OK"}, 500, "order-1")
        finally:
            clone_pay.oxapay.create_invoice = original
        self.assertTrue(result["success"])
        self.assertEqual(seen["amount"], 5.0)
        self.assertEqual(seen["key"], "OK")

    def test_deposit_ledger_prevents_double_credits(self):
        deposits = _Col()
        self.assertFalse(clone_pay.reference_used(deposits, "UTR1"))
        clone_pay.record_deposit(deposits, user_id=5, username="a", amount=100,
                                 method="fampay", reference="UTR1", status="approved")
        self.assertTrue(clone_pay.reference_used(deposits, "UTR1"))
        self.assertFalse(clone_pay.reference_used(deposits, "UTR2"))

    def test_recharge_menu_only_lists_ready_methods(self):
        cfg = clone.clone_settings(self.col)
        self.assertEqual(clone_pay.available_methods(cfg), [])
        text = clone_ui.recharge_text(cfg, [], {})
        self.assertIn("No payment method", text)
        clone_pay.set_payment_field(self.col, "manual_upi_id", "owner@upi")
        cfg = clone.clone_settings(self.col)
        methods = clone_pay.available_methods(cfg)
        self.assertEqual(methods, ["manual_upi"])
        markup = clone_ui.recharge_markup(methods)
        cbs = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertIn("cl_pay:manual_upi", cbs)

    def test_no_gateway_call_is_made_inside_the_clone_code(self):
        for name in ("clone.py", "clone_app.py", "clone_flows.py", "clone_pay.py"):
            text = source(name)
            self.assertNotIn("requests.post", text)
            self.assertNotIn("requests.get", text)


# ==========================================================================
#  owner panel
# ==========================================================================
class OwnerPanelTests(unittest.TestCase):
    def setUp(self):
        _reset_env()
        self.settings_col = _Settings()
        self.db = _Db()
        self.new = lambda owner=7: clone.CloneApp(
            1, _token(1), db=self.db, settings_col=self.settings_col, owner_id=owner,
            title="TGA Store 1")

    def tearDown(self):
        _reset_env()

    def test_panel_has_the_sections_and_no_clone_banner(self):
        app = self.new()
        cfg = app.settings()
        labels = [b.text for row in clone_ui.admin_home_markup(cfg).inline_keyboard
                  for b in row]
        for expected in ("Business", "API & Stock", "Payments", "Pricing",
                         "Settings", "Statistics"):
            self.assertIn(expected, labels)
        text = clone_ui.admin_home_text(cfg, {"users": 3, "orders": 2, "sales": 50.0,
                                              "deposits": 500.0},
                                        bot_username="my_store_bot")
        self.assertIn("Admin Control Panel", text)
        self.assertNotIn("Clone #", text)
        self.assertNotIn("Clone tets", text)

    def test_owner_can_change_the_bot_name(self):
        app = self.new()
        clone.update_clone_settings(app.cols["settings"], bot_name="Ravi Store")
        self.assertEqual(app.bot_name(), "Ravi Store")
        cfg = app.settings()
        self.assertIn("Ravi Store", clone_ui.admin_section_text("business", cfg, {}))

    def test_bot_name_falls_back_to_the_telegram_name(self):
        app = self.new()
        self.assertEqual(app.bot_name(), "TGA Store 1")

    def test_card_footer_uses_the_clone_bot_and_the_owner_channel(self):
        app = self.new()
        app.username = "my_store_bot"
        clone.update_clone_settings(app.cols["settings"], updates_channel="@sonu_updates")
        footer = app.card_footer()
        self.assertIn("@my_store_bot", footer)
        self.assertIn("@sonu_updates", footer)
        # the main store handles can never appear in a clone
        self.assertNotIn("TGAForu", footer)
        self.assertNotIn("TGAStore1Bot", footer)

    def test_card_footer_falls_back_to_the_bot_name(self):
        app = self.new()
        app.username = "my_store_bot"
        clone.update_clone_settings(app.cols["settings"], bot_name="Sonu Store")
        footer = app.card_footer()
        self.assertIn("@my_store_bot", footer)
        self.assertIn("Sonu Store", footer)

    def test_public_card_carries_the_clone_footer_not_the_main_one(self):
        app = self.new()
        app.username = "my_store_bot"
        clone.update_clone_settings(app.cols["settings"], updates_channel="@sonu_updates")
        text = app.public_card(country="India", application="Telegram",
                               number="+919876543210", code="123456", price="₹99.00")
        self.assertIn("@my_store_bot", text)
        self.assertIn("@sonu_updates", text)
        self.assertNotIn("TGAForu", text)

    def test_owner_sets_his_own_stock_key_and_profit(self):
        app = self.new()
        key = "TGAS2" + "1234567890"
        clone.set_clone_api_key(app.cols["settings"], key)
        self.assertEqual(app.api_key(), key)
        clone.update_clone_settings(app.cols["settings"], markup=25)
        self.assertEqual(app.markup(), 25.0)
        with self.assertRaises(ValueError):
            clone.set_clone_api_key(app.cols["settings"], "short")
        with self.assertRaises(ValueError):
            clone.set_clone_api_key(app.cols["settings"], "has space")

    def test_endpoint_is_never_editable_by_a_clone(self):
        """The stock endpoint is fixed — an owner can never see or change it."""
        app = self.new()
        self.assertEqual(app.endpoint(), clone.api_base(self.settings_col))
        self.assertFalse(hasattr(clone, "set_clone_api_base"))
        self.assertNotIn("api_base", clone.clone_settings(app.cols["settings"]))
        self.assertNotIn("api_base", clone_app.ADMIN_FIELDS)
        api_buttons = [b.text for row in
                       clone_ui.admin_section_markup("api", app.settings()).inline_keyboard
                       for b in row]
        self.assertNotIn("🌐 API Endpoint", api_buttons)
        self.assertNotIn("api/v1", clone_ui.admin_section_text("api", app.settings(), {}))

    def test_a_clone_without_a_key_shows_service_busy(self):
        app = self.new()
        self.assertFalse(app.has_api_key())
        self.assertEqual(app.api_key(), "")
        # the buyer never learns why, and is told to contact the admin
        busy = app.public_reason("The stock API key is not set", user_id=1234)
        self.assertIn("contact the admin", busy)
        self.assertNotIn("API key", busy)
        # the owner sees the real reason (only he has the panel)
        self.assertIn("API key", app.public_reason("The stock API key is not set",
                                                   user_id=app.owner_id))

    def test_the_store_key_is_never_used_as_a_fallback(self):
        app = self.new()
        clone.set_api_base(self.settings_col, "https://store.example/api/v1")
        self.assertEqual(app.api_key(), "")
        self.assertEqual(app.endpoint(), "https://store.example/api/v1")

    def test_payments_section_lists_every_provider(self):
        app = self.new()
        cfg = app.settings()
        text = clone_ui.admin_section_text("payments", cfg, {})
        for spec in clone_pay.PROVIDERS.values():
            self.assertIn(spec["title"].split(" (")[0], text)
        markup = clone_ui.admin_section_markup("payments", cfg)
        cbs = [b.callback_data for row in markup.inline_keyboard for b in row]
        for provider in clone_pay.PROVIDERS:
            self.assertIn(f"cl_adm:pay:{provider}", cbs)

    def test_provider_screen_shows_the_guide_and_the_fields(self):
        app = self.new()
        cfg = app.settings()
        text = clone_ui.provider_text("fampay", cfg)
        self.assertIn("Setup Guide", text)
        self.assertIn("fampay.rulebreaker.cc", text)
        cbs = [b.callback_data for row in clone_ui.provider_markup("fampay", cfg).inline_keyboard
               for b in row]
        self.assertIn("cl_payf:fampay_key", cbs)
        self.assertIn("cl_payf:fampay_qr_file_id", cbs)

    def test_pricing_and_stats_sections(self):
        app = self.new()
        clone.update_clone_settings(app.cols["settings"], markup=15, min_deposit=100)
        cfg = app.settings()
        pricing = clone_ui.admin_section_text("pricing", cfg, {})
        self.assertIn("15%", pricing)
        self.assertIn("₹100.00", pricing)
        stats = clone_ui.admin_section_text("stats", cfg, {"users": 9, "orders": 4,
                                                           "sales": 250.0})
        self.assertIn("9", stats)
        self.assertIn("₹250.00", stats)

    def test_clone_uses_richbot_and_keeps_main_bot_signals(self):
        from rich_messages import RichBot
        app = self.new()
        self.assertIsInstance(app.bot, RichBot)
        start = source("clone_app.py")
        start = start[start.index("async def start(self)"):]
        self.assertIn("handle_signals=False", start)
        self.assertIn("close_bot_session=False", start)


class GiftCodeTests(unittest.TestCase):
    def setUp(self):
        self.users = _Col()
        self.settings = _Col()
        clone.get_or_create_clone_user(self.users, 5, "buyer", "Ravi")
        self.settings.update_one({"_id": "gift:GIFTABC12345"},
                                 {"$set": {"amount": 75.0, "used_by": None}},
                                 upsert=True)

    def test_a_gift_code_credits_once(self):
        self.assertEqual(clone_app.redeem_gift_code(self.users, self.settings, 5,
                                                    " giftabc12345 "), 75.0)
        self.assertEqual(self.users.find_one({"_id": 5})["balance"], 75.0)
        self.assertEqual(clone_app.redeem_gift_code(self.users, self.settings, 5,
                                                    "GIFTABC12345"), 0.0)
        self.assertEqual(clone_app.redeem_gift_code(self.users, self.settings, 5,
                                                    "NOPE"), 0.0)
        self.assertEqual(self.users.find_one({"_id": 5})["balance"], 75.0)

    def test_owner_can_create_gift_codes(self):
        src = source("clone_flows.py")
        self.assertIn('callback_data="cl_gift"', source("clone_ui.py"))
        self.assertIn('"cl_gift"', src)
        self.assertIn("gift:", src)
        self.assertIn("async def on_gift_amount(", src)


# ==========================================================================
#  lifecycle
# ==========================================================================
class LifecycleTests(unittest.TestCase):
    def setUp(self):
        _reset_env()
        clone.REGISTRY.clear()
        clone.TASKS.clear()
        clone.LAST_ERROR.clear()
        self.settings_col = _Settings()
        self.db = _Db()
        self.app = clone.CloneApp(3, _token(3), db=self.db,
                                  settings_col=self.settings_col, owner_id=77,
                                  title="TGA Store 3")
        self.calls = {}
        self.sent = []
        app = self.app

        async def fake_delete_webhook(**kwargs):
            self.calls["webhook"] = kwargs

        async def fake_get_me():
            from types import SimpleNamespace
            return SimpleNamespace(first_name="Sonu Store", username="sonu_store_bot")

        async def fake_send(chat_id, text, **kwargs):
            self.sent.append((chat_id, text))

        async def fake_polling(*bots, **kwargs):
            self.calls["polling"] = kwargs
            self.calls["registered"] = app.slot in clone.REGISTRY

        app.bot.delete_webhook = fake_delete_webhook
        app.bot.get_me = fake_get_me
        app.bot.send_message = fake_send
        app.dp.start_polling = fake_polling

    def tearDown(self):
        clone.REGISTRY.clear()
        clone.TASKS.clear()
        clone.LAST_ERROR.clear()
        _reset_env()

    def test_start_runs_polling_without_stealing_signals(self):
        asyncio.run(self.app.start())
        self.assertTrue(self.calls.get("registered"))
        self.assertIs(self.calls["polling"]["handle_signals"], False)
        self.assertIs(self.calls["polling"]["close_bot_session"], False)
        self.assertEqual(self.app.bot_title, "Sonu Store")
        self.assertEqual(self.app.username, "sonu_store_bot")

    def test_first_start_is_silent_and_a_restart_messages_the_owner(self):
        asyncio.run(self.app.start())
        self.assertEqual(self.sent, [])
        asyncio.run(self.app.start())
        self.assertEqual(self.sent, [(77, clone.RESTART_TEXT)])
        self.assertEqual(clone.RESTART_TEXT, "✅ Bot Restarted Successfully")

    def test_a_dead_clone_records_why_and_leaves_the_registry(self):
        async def boom(*bots, **kwargs):
            raise RuntimeError("Unauthorized")

        self.app.dp.start_polling = boom
        asyncio.run(self.app.start())
        self.assertNotIn(3, clone.REGISTRY)
        self.assertIn("Unauthorized", clone.LAST_ERROR[3])

    def test_start_slot_never_raises(self):
        original = clone.CloneApp

        def broken(*args, **kwargs):
            raise RuntimeError("bad token")

        clone.CloneApp = broken
        try:
            clone.assign_slot(self.settings_col, 1, token=_token(4), owner_id=5)
            ok, msg = asyncio.run(clone.start_slot(
                1, db=self.db, settings_col=self.settings_col))
        finally:
            clone.CloneApp = original
        self.assertFalse(ok)
        self.assertIn("could not start", msg)
        self.assertIn("bad token", clone.LAST_ERROR[1])

    def test_restore_all_brings_every_enabled_clone_up(self):
        started = []

        class FakeApp:
            def __init__(self, slot, token, **kwargs):
                self.slot = slot

            def spawn(self):
                started.append(self.slot)

        original = clone.CloneApp
        clone.CloneApp = FakeApp
        try:
            col = _Settings()
            clone.assign_slot(col, 1, token=_token(5), owner_id=11)
            clone.assign_slot(col, 2, token=_token(6), owner_id=22)
            slots = asyncio.run(clone.restore_all(db=self.db, settings_col=col))
        finally:
            clone.CloneApp = original
        self.assertEqual(sorted(slots), [1, 2])
        self.assertEqual(sorted(started), [1, 2])

    def test_stop_all_stops_every_clone(self):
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
        asyncio.run(clone.stop_all())
        self.assertEqual(stopped.count("app"), 2)
        self.assertEqual(stopped.count("cancel"), 1)
        self.assertNotIn(901, clone.REGISTRY)


# ==========================================================================
#  main-bot wiring
# ==========================================================================
class WiringTests(unittest.TestCase):
    def setUp(self):
        self.bot_src = source("bot.py")

    def test_main_bot_has_the_hub_and_the_user_flow(self):
        self.assertIn("clone_system.register_hub_handlers(", self.bot_src)
        self.assertIn("clone_system.register_user_handlers(", self.bot_src)
        self.assertIn('callback_data="clone_home"', self.bot_src)
        self.assertIn("clone_system.restore_all(", self.bot_src)
        self.assertIn("clone_system.stop_all()", self.bot_src)
        self.assertIn('Command("clone")', source())

    def test_user_menu_has_my_own_bot(self):
        self.assertIn('InlineKeyboardButton(text="🤖 My Own Bot", callback_data="myclone")',
                      self.bot_src)
        self.assertIn('Command("mybot")', source())

    def test_every_hub_action_has_a_handler(self):
        src = source()
        for callback in ("clone_home", "clone_slot:", "clone_new:", "clone_start:",
                         "clone_stop:", "clone_del:", "clone_del_yes:", "clone_owner:",
                         "clone_guide", "clone_setbase", "clone_setmarkup"):
            self.assertIn(callback, src, callback)
        for callback in ("myclone", "myclone_new", "myclone_start", "myclone_stop",
                         "myclone_disconnect", "myclone_disconnect_yes"):
            self.assertIn(callback, src, callback)
        self.assertNotIn("clone_setkey", src)

    def test_hub_is_admin_only(self):
        src = source()
        hub = src[src.index("def register_hub_handlers("):]
        self.assertGreaterEqual(hub.count("if not is_admin("), 12)
        self.assertGreaterEqual(hub.count("⛔ Admin only."), 10)

    def test_clone_buys_through_the_public_api_only(self):
        core = source("clone_core.py")
        for action in ("available_countries", "getNumber", "getCode"):
            self.assertIn(f'"{action}"', core, action)
        for forbidden in ("s3_catalog", "orders_col", "users_col", "db.users"):
            self.assertNotIn(forbidden, core)

    def test_user_controls_only_his_own_bot(self):
        """A user may start / stop / disconnect *his* bot — never all clones."""
        src = source()
        user_block = src[src.index("def register_user_handlers("):src.index("__all__ = [")]
        for forbidden in ("stop_all(", "hub_text(", "slot_markup(", "all_slots("):
            self.assertNotIn(forbidden, user_block, forbidden)
        # every control has to resolve the caller's own slot first
        self.assertIn('owner_slot(settings_col, cq.from_user.id)', user_block)
        for callback in ("myclone_start", "myclone_stop", "myclone_disconnect"):
            self.assertIn(callback, user_block, callback)

    def test_hub_has_a_guide_and_the_start_stop_disconnect_buttons(self):
        source_text = source()
        guide = clone.guide_text()
        self.assertIn("How It Works", guide)
        for step in ("BotFather", "/newbot", "API &amp; Stock", "Stop", "Disconnect"):
            self.assertIn(step, guide, step)
        labels = [b.text for row in clone.hub_markup(_Settings()).inline_keyboard
                  for b in row]
        self.assertIn("How It Works", labels)
        self.assertNotIn("Fallback API Key", labels)
        self.assertIn("clone_guide", source_text)

    def test_mybot_screen_explains_how_to_create_and_controls_the_bot(self):
        empty = clone.mybot_text(None, {})
        for step in ("BotFather", "/newbot", "token", "one clone bot"):
            self.assertIn(step, empty.lower() if step == "token" else empty, step)
        labels = [b.text for row in clone.mybot_markup(None).inline_keyboard for b in row]
        self.assertIn("Create My Bot", labels)

        stopped = {"slot": 2, "username": "my_bot", "running": False, "token": _token(2),
                   "owner_id": 5, "token_source": "panel", "enabled": False,
                   "markup": None, "created_at": None}
        text = clone.mybot_text(stopped, {"users": 3, "orders": 4, "sales": 100.0},
                                bot_name="Sonu Store")
        self.assertIn("Sonu Store", text)
        self.assertIn("stopped", text)
        labels = [b.text for row in clone.mybot_markup(stopped).inline_keyboard for b in row]
        self.assertIn("Start Bot", labels)
        self.assertIn("Disconnect Bot", labels)
        running = dict(stopped, running=True)
        labels = [b.text for row in clone.mybot_markup(running).inline_keyboard for b in row]
        self.assertIn("Stop Bot", labels)

    def test_env_tokens_are_documented(self):
        env = (ROOT / "example.env").read_text(encoding="utf-8")
        for n in (1, 2, 3):
            self.assertIn(f"CLONE_BOT_TOKEN{n}=", env, n)
        self.assertIn("CLONE_SLOTS=", env)


# ==========================================================================
#  API client + probe
# ==========================================================================
class ApiClientTests(unittest.TestCase):
    def test_request_builds_the_documented_query(self):
        import requests
        seen = {}

        class _Resp:
            @staticmethod
            def json():
                return {"status": "ok", "countries": {}}

        def fake_get(url, params=None, timeout=None, **kwargs):
            seen.update(url=url, params=params)
            return _Resp()

        original = requests.get
        requests.get = fake_get
        try:
            clone.api_request("https://api.example.com/api/v1", "TGAS2KEY", "getNumber",
                              country_code="in")
        finally:
            requests.get = original
        self.assertEqual(seen["params"]["action"], "getNumber")
        self.assertEqual(seen["params"]["apiKey"], "TGAS2KEY")
        self.assertEqual(seen["params"]["country_code"], "in")

    def test_error_status_becomes_an_exception(self):
        import requests

        class _Resp:
            @staticmethod
            def json():
                return {"status": "error", "message": "Insufficient balance."}

        original = requests.get
        requests.get = lambda *a, **k: _Resp()
        try:
            with self.assertRaises(clone.ApiError):
                clone.api_request("https://x/api/v1", "KEY", "getNumber", country_code="in")
        finally:
            requests.get = original

    def test_missing_key_is_reported(self):
        with self.assertRaises(clone.ApiError):
            clone.api_request("https://x/api/v1", "", "get_balance")

    def test_probe_rejects_a_bad_format_without_network(self):
        ok, message = asyncio.run(clone.probe_token("nonsense"))
        self.assertFalse(ok)
        self.assertTrue(message)


class ProbeTests(unittest.TestCase):
    def test_probe_accepts_a_valid_answer(self):
        class _Me:
            username = "clone_demo_bot"

        original = clone_app.RichBot

        class _FakeBot:
            def __init__(self, token=None, **kwargs):
                pass

            async def get_me(self):
                return _Me()

            class session:
                @staticmethod
                async def close():
                    return None

        import aiogram
        original_bot = aiogram.Bot
        aiogram.Bot = _FakeBot
        try:
            ok, info = asyncio.run(clone.probe_token(_token(8)))
        finally:
            aiogram.Bot = original_bot
            clone_app.RichBot = original
        self.assertTrue(ok, info)
        self.assertEqual(info, "clone_demo_bot")
