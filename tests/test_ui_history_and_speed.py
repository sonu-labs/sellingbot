"""Tests for the owner-requested UI/branding, OTP-history and speed changes.

Covers:
* bot main Premium emoji + Next/Previous arrow emoji IDs and the app icons
* Server 3 / Server 4 "My Orders" history with OTP re-receive
* "All Countries" progressive loading (never dead-ends on "Route Busy")
* Server 2 Search + History layout and stored provider session
* /ping status command with fast/normal/slow badges
* Hot-path caching (settings, force-sub membership, currency resolver)
"""

import asyncio
import json
import time
import pathlib
import re
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from aiogram.types import InlineKeyboardButton  # noqa: E402

import rich_messages as rm  # noqa: E402
import allapps  # noqa: E402
import startup_report  # noqa: E402
import server4  # noqa: E402
import server3  # noqa: E402
import tempora  # noqa: E402

from test_allapps_and_server4 import (  # noqa: E402
    AllAppsAndServer4FlowTests,
    _buttons,
    _invoke_callback,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class PremiumEmojiIdTests(unittest.TestCase):
    def test_main_brand_emoji_is_used_everywhere_in_dashboard(self):
        self.assertEqual(rm.BOT_BRAND_EMOJI_ID, "5071058265660457858")
        self.assertIn('emoji-id="5071058265660457858"', rm.tg_icon())
        # The Telegram service icon keeps its own ID (it marks the service).
        self.assertEqual(rm.TELEGRAM_EMOJI_ID, "5866355487255039002")
        self.assertEqual(rm.EMOJI_IDS["✈️"], rm.BOT_BRAND_EMOJI_ID)

    def test_next_and_previous_arrow_ids(self):
        self.assertEqual(rm.NEXT_ARROW_EMOJI_ID, "5807453545548487345")
        self.assertEqual(rm.PREV_ARROW_EMOJI_ID, "5877629862306385808")
        prev = rm.premium_button(InlineKeyboardButton(text="◀️ Prev", callback_data="x"))
        nxt = rm.premium_button(InlineKeyboardButton(text="Next ▶️", callback_data="x"))
        self.assertEqual(prev.icon_custom_emoji_id, rm.PREV_ARROW_EMOJI_ID)
        self.assertEqual(nxt.icon_custom_emoji_id, rm.NEXT_ARROW_EMOJI_ID)
        # Typographic labels keep the same premium arrows.
        self.assertEqual(
            rm.premium_button(InlineKeyboardButton(text="‹ Previous", callback_data="x")).icon_custom_emoji_id,
            rm.PREV_ARROW_EMOJI_ID,
        )
        self.assertEqual(
            rm.premium_button(InlineKeyboardButton(text="More ›", callback_data="x")).icon_custom_emoji_id,
            rm.NEXT_ARROW_EMOJI_ID,
        )
        self.assertIsNone(rm._UNMAPPED_EMOJI_RE.search(
            rm.premium_button(InlineKeyboardButton(text="Next ▶️", callback_data="x")).text
        ))

    def test_first_page_app_premium_ids(self):
        # App icons must come from the bot's own packs. The old hand-written IDs
        # pointed at a foreign pack, so Telegram rendered unrelated glyphs
        # (mic / poo / shock faces) on the All-Apps and Server 4 app rows.
        pack_ids = set(rm.EMOJI_IDS.values())
        expected_chars = {
            "google / gmail": "\U0001F4E7",
            "instagram": "\U0001F4F8",
            "chatgpt / openai": "\U0001F916",
            "twitter / x": "\U0001F426",
            "tiktok": "\U0001F3B5",
            "facebook": "\U0001F465",
            "amazon": "\U0001F6D2",
            "discord": "\U0001F3AE",
            "netflix": "\U0001F3AC",
            "snapchat": "\U0001F47B",
            "microsoft": "\U0001F4BB",
            "apple": "\U0001F34F",
            "uber": "\U0001F697",
            "paypal": "\U0001F4B3",
            "spotify": "\U0001F3A7",
            "steam": "\U0001F3AE",
            "reddit": "\U0001F47D",
            "tinder": "\U0001F498",
        }
        for label, char in expected_chars.items():
            emoji_id = rm.EMOJI_IDS[char]
            self.assertIn(emoji_id, pack_ids, label)
            self.assertEqual(allapps.app_custom_emoji_id(label), emoji_id, label)
            self.assertEqual(server4.app_custom_emoji_id(label), emoji_id, label)
        # Telegram / WhatsApp keep the owner-supplied brand IDs.
        self.assertEqual(allapps.app_custom_emoji_id("Telegram"), rm.TELEGRAM_EMOJI_ID)
        self.assertEqual(server4.app_custom_emoji_id("WhatsApp"), rm.WHATSAPP_EMOJI_ID)
        # Unknown apps fall back to a pack-verified icon, never a foreign one.
        self.assertIn(allapps.OTHER_APP_CUSTOM_EMOJI_ID, pack_ids)
        self.assertIn(server4.OTHER_APP_CUSTOM_EMOJI_ID, pack_ids)
        self.assertEqual(allapps.app_custom_emoji_id("Bigbasket"), rm.EMOJI_IDS["\U0001F4F2"])
        self.assertEqual(server4.app_custom_emoji_id("Bigbasket"), rm.EMOJI_IDS["\U0001F4F2"])
        # No foreign IDs left in the maps.
        for mapping in (allapps.APP_CUSTOM_EMOJI_IDS, server4.APP_CUSTOM_EMOJI_IDS):
            for label, emoji_id in mapping.items():
                if label in ("telegram", "whatsapp"):
                    continue
                self.assertIn(emoji_id, pack_ids, label)


class AllCountriesResilienceTests(unittest.TestCase):
    def test_full_scan_never_raises_when_partial(self):
        src = source("tempora.py")
        self.assertIn("def _publish()", src)
        self.assertIn("_publish()", src)
        self.assertIn("failed_cids", src)
        # The old "all or nothing" raise must be gone: the scan now keeps
        # whatever it could read and only reports unavailable when nothing
        # at all came back.
        self.assertNotIn('raise ProviderUnavailable("Provider live rates are temporarily busy.", code="CONNECTION")\n\n        self._cache[cache_key]', src)

    def test_all_countries_is_progressive_and_always_complete(self):
        for name in ("allapps.py", "server4.py"):
            src = source(name)
            # Stale-while-revalidate: the list renders from the best snapshot
            # and a background warmer refreshes it with back-off.
            self.assertIn("def schedule_warm(", src)
            self.assertIn("def snapshot_payload(", src)
            self.assertNotIn("loading_all", src)
            self.assertIn("cheapest first", src)
            # The separate "All Countries" button is gone: every page lists all
            # countries (20 per page) with numbered page buttons.
            self.assertNotIn('btn("🌍 All Countries"', src)
            self.assertIn("def country_pager(", src)



class HistorySourceTests(unittest.TestCase):
    def test_server3_and_server4_history_callbacks_exist(self):
        s3 = source("allapps.py")
        for token in ("s3h:", "s3hd:", "s3hr:", "s3t:", "My Orders", "Get OTP Again"):
            self.assertIn(token, s3)
        s4 = source("server4.py")
        for token in ("s4h:", "s4hd:", "s4hr:", "s4t:", "My Orders", "Get OTP Again"):
            self.assertIn(token, s4)
        # The provider activation is stored so a code can be re-requested later.
        self.assertIn('"activation_id": task.get("activation_id")', s3)
        self.assertIn('"activation_id": task.get("activation_id")', s4)

    def test_server2_search_left_history_right_and_session_stored(self):
        src = source("bot.py")
        self.assertIn('InlineKeyboardButton(text="🔍 Search", callback_data="srv2_search_init")', src)
        self.assertIn('InlineKeyboardButton(text="📦 History", callback_data="s2_hist:0")', src)
        for token in ("s2_hist:", "s2_ord:", "s2_code:", "s2_request_code"):
            self.assertIn(token, src)
        self.assertIn('"hash": order_hash', src)

    def test_whatsapp_numbers_are_international_and_copyable(self):
        self.assertEqual(server3.intl_number("919876543210"), "+919876543210")
        self.assertEqual(server3.intl_number("+44 7700 900123"), "+447700900123")
        src = source("server3.py")
        self.assertIn("intl_number(phone_number)", src)
        self.assertIn('CopyTextButton(text=number_intl)', src)
        # No literal newline markers inside the rich WhatsApp flow texts.
        flow = src[src.index("async def user_s3_countries"):src.index("async def process_s3_refund")]
        self.assertNotIn("\\n", flow)


class SpeedAndPingSourceTests(unittest.TestCase):
    def test_ping_command_reports_fast_normal_slow(self):
        src = source("bot.py")
        self.assertIn('Command("ping")', src)
        self.assertIn('"FAST"', src)
        self.assertIn('"NORMAL"', src)
        self.assertIn('"SLOW"', src)
        self.assertIn("Event loop lag", src)

    def test_hot_paths_are_cached(self):
        src = source("bot.py")
        self.assertIn("def cached_value(", src)
        self.assertIn("def server_config()", src)
        self.assertIn("def bot_features()", src)
        self.assertIn("class LatencyMiddleware", src)
        self.assertIn("_resolve_display_currency", src)
        # Feature gate must not do a raw Mongo read per callback.
        gate = src[src.index("class FeatureGateMiddleware"):src.index("ROOT_ADMIN_IDS")]
        self.assertNotIn("settings_col.find_one", gate)

    def test_force_sub_membership_is_cached(self):
        src = source("mustjoin.py")
        self.assertIn("_JOIN_CACHE", src)
        self.assertIn("_JOIN_TTL", src)
        self.assertIn("_DOC_CACHE", src)


def _expire_offer_caches(target_client, offer_cache):
    """Simulate a later session: every rate TTL has passed."""
    for entry in offer_cache.values():
        entry["t"] = 0.0
    for key, value in list(target_client._cache.items()):
        if not isinstance(value, tuple) or len(value) != 2:
            continue
        if str(key).startswith(("offers:", "co:")):
            target_client._cache[key] = (0.0, value[1])


class SnapshotCacheHelperTests(unittest.IsolatedAsyncioTestCase):
    """Unit tests for the stale-while-revalidate snapshot helpers."""

    def test_merge_rows_keeps_everything_when_scan_is_throttled(self):
        old = [{"country_id": "1", "operator": "1", "cost": 1.0},
               {"country_id": "2", "operator": "1", "cost": 2.0}]
        partial = [{"country_id": "1", "operator": "1", "cost": 1.5}]
        merged = allapps._merge_rows(old, partial)
        self.assertEqual(len(merged), 2)                       # nothing lost
        self.assertAlmostEqual(
            next(r for r in merged if r["country_id"] == "1")["cost"], 1.5
        )                                                      # newer row wins

    def test_merge_rows_trusts_a_complete_scan(self):
        old = [{"country_id": str(i), "operator": "1", "cost": 1.0} for i in range(10)]
        fresh = [{"country_id": "1", "operator": "1", "cost": 1.0},
                 {"country_id": "3", "operator": "1", "cost": 1.0}] + [
                    {"country_id": str(i), "operator": "1", "cost": 1.0} for i in range(10, 18)]
        merged = allapps._merge_rows(old, fresh)
        self.assertEqual(len(merged), len(fresh))               # out-of-stock rows dropped
        self.assertEqual(allapps._merge_rows([], fresh), fresh)
        self.assertEqual(allapps._merge_rows(old, []), old)

    def test_snapshot_payload_survives_ttl_and_cleared_fresh_cache(self):
        allapps.clear_s3_rate_cache()
        allapps._s3_offer_cache[("tg", True)] = {
            "t": time.time(), "names": {"22": "India"},
            "rows": [{"country_id": "22", "operator": "1", "cost": 0.1, "count": 5}],
        }
        allapps.remember_snapshot("tg", allapps._s3_offer_cache[("tg", True)]["rows"], {"22": "India"})
        allapps._s3_offer_cache.clear()                          # TTL expiry
        payload = allapps.snapshot_payload("tg")
        self.assertIsNotNone(payload)
        self.assertEqual(payload[0][0]["country_id"], "22")

    async def test_snapshot_round_trips_through_mongo(self):
        sentinel = object()
        allapps.clear_s3_rate_cache()

        class _Coll:
            def __init__(self):
                self.docs = {}

            async def noop(self):
                return None

            def update_one(self, flt, upd, upsert=False):
                doc = dict(upd.get("$set") or {})
                doc["_id"] = flt["_id"]
                self.docs[flt["_id"]] = doc

            def find_one(self, flt=None, proj=None):
                return self.docs.get((flt or {}).get("_id"))

        coll = _Coll()
        allapps._s3_snapshot_coll = coll
        rows = [{"country_id": "22", "operator": "1", "cost": 0.1, "count": 5}]
        allapps.remember_snapshot("tg", rows, {"22": "India"})
        await allapps.persist_snapshot("tg", force=True)
        self.assertIn("s3:tg", coll.docs)

        allapps._s3_last_good.clear()                            # new process
        await allapps.restore_snapshot("tg")
        payload = allapps.snapshot_payload("tg")
        self.assertIsNotNone(payload)
        self.assertEqual(payload[0], rows)
        self.assertEqual(payload[1].get("22"), "India")
        allapps._s3_snapshot_coll = None


class CountryCatalogSpeedTests(unittest.IsolatedAsyncioTestCase):
    """`countries()` must not chain several slow provider round-trips."""

    async def test_country_catalog_fallback_is_parallel(self):
        """A rejected operator must not stack 4 sequential round-trips."""
        client = tempora.TemporaClient("test-api-key")
        valid = {"22": "India", "12": "USA"}

        async def fake_raw(action, *, lane="rates", **params):
            if action == "getOperators":
                return json.dumps({"operators": ["1", "2", "3"]})
            if action == "getCountries":
                if params.get("operator") in (None, "1"):
                    # First operator and the bare call are rejected.
                    return "BAD_OPERATOR" if params.get("operator") else "ERROR"
                await asyncio.sleep(0.1)
                return json.dumps(valid)
            return "ERROR"

        client._raw_request = fake_raw
        started = asyncio.get_running_loop().time()
        countries = await client.countries()
        elapsed = asyncio.get_running_loop().time() - started
        self.assertEqual(countries, valid)
        # Parallel fallback: ~0.1 s instead of 0.2 s+ (one call per operator).
        self.assertLess(elapsed, 0.25, f"country fallback took {elapsed:.2f}s")


class RestartReportTests(unittest.IsolatedAsyncioTestCase):
    """The admin gets a professional report card on every bot restart."""

    def test_duration_formatting(self):
        self.assertEqual(startup_report.format_duration(None), "—")
        self.assertEqual(startup_report.format_duration(9), "9s")
        self.assertEqual(startup_report.format_duration(125), "2m 5s")
        self.assertEqual(startup_report.format_duration(7385), "2h 3m 5s")
        self.assertEqual(startup_report.format_duration(2 * 86400 + 3600 * 4 + 60 * 12), "2d 4h 12m")

    def test_seconds_between_handles_naive_and_aware(self):
        from datetime import datetime, timezone, timedelta

        aware = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
        naive = datetime(2026, 11, 2, 9, 0)
        self.assertEqual(startup_report.seconds_between(aware, aware + timedelta(minutes=5)), 300)
        self.assertEqual(startup_report.seconds_between(naive, aware), 3600)
        self.assertIsNone(startup_report.seconds_between(None, aware))

    def test_report_card_is_professional_and_complete(self):
        from datetime import datetime, timezone

        from test_allapps_and_server4 import FakeBot  # noqa: F401  (import parity)

        text = startup_report.build_restart_report(
            restart_time=datetime(2026, 11, 2, 12, 30, 5, tzinfo=timezone.utc),
            boot_seconds=1.84,
            uptime_seconds=2.5,
            session=12,
            previous_seconds=2 * 86400 + 4 * 3600 + 12 * 60,
            pid=4242,
            version="3.0",
            commit="821f40d",
            runtime="Python 3.11.9",
            host="Render",
            services=[
                {"name": "Server 1", "detail": "Dashboard & Wallet", "online": True},
                {"name": "Server 3", "detail": "All Apps OTP", "online": True},
                {"name": "SMM Panel", "detail": "Social Boosting", "online": False},
            ],
            recipients=3,
            bot_username="@TGAStoreAPIBot",
        )
        self.assertIn("Bot Restarted Successfully", text)
        self.assertIn("02 Nov 2026 · 12:30:05 UTC", text)
        self.assertIn("<code>1s</code>", text)                     # boot duration
        self.assertIn("Session:</b> <code>#12</code>", text)
        self.assertIn("<code>2d 4h 12m</code>", text)              # previous session
        self.assertIn("<code>4242</code>", text)
        self.assertIn("<code>v3.0</code>", text)
        self.assertIn("<code>821f40d</code>", text)
        self.assertIn("<code>Python 3.11.9</code>", text)
        self.assertIn("<code>Render</code>", text)
        self.assertIn("@TGAStoreAPIBot", text)
        self.assertIn("Service Status", text)
        self.assertIn("🟢 <b>Server 3</b> — All Apps OTP · <i>Online</i>", text)
        self.assertIn("🔴 <b>SMM Panel</b> — Social Boosting · <i>Disabled</i>", text)
        self.assertIn("Services online:</b> <code>2/3</code>", text)
        self.assertIn("Recipients:</b> <code>3</code>", text)
        self.assertIn("no action required", text)
        # No leftover format placeholders / raw braces.
        self.assertNotIn("{", text.replace("<code>", ""))

    async def test_report_is_sent_once_per_chat_and_survives_failures(self):
        from test_allapps_and_server4 import FakeBot

        class PickyBot(FakeBot):
            async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
                if chat_id == -100999:
                    raise RuntimeError("chat not found")
                return await super().send_message(chat_id, text, reply_markup, parse_mode)

        bot = PickyBot()
        delivered = await startup_report.send_restart_report(
            bot, [1001, 1001, -100999, 1002], "<h2>Restarted</h2>"
        )
        self.assertEqual(delivered, 2)                              # duplicates collapsed
        self.assertEqual([m["chat_id"] for m in bot.sent], [1001, 1002])
        self.assertTrue(all(m["parse_mode"] == "HTML" for m in bot.sent))

    def test_bot_main_announces_restart_before_polling(self):
        src = source("bot.py")
        self.assertIn("async def _announce_restart()", src)
        self.assertIn("build_restart_report(", src)
        self.assertIn("send_restart_report(", src)
        self.assertIn("PROCESS_STARTED_AT", src)
        self.assertIn("_record_boot(", src)
        announce_at = src.index("await _announce_restart()")
        poll_at = src.index("await dp.start_polling(")
        self.assertLess(announce_at, poll_at)
        # The report is best-effort: a failure must not stop start_polling.
        section = src[announce_at - 200:poll_at]
        self.assertIn("except Exception", section)


class HistoryRuntimeTests(AllAppsAndServer4FlowTests):
    """Runs the real handlers through the in-memory harness."""

    async def test_history_empty_state_and_root_button(self):
        root = await _invoke_callback(self.dp, self.storage, self.bot, "s3_user_root")
        self.assertIn("s3h:0", [b.callback_data for b in _buttons(root.message.reply_markup)])
        empty = await _invoke_callback(self.dp, self.storage, self.bot, "s3h:0", message=root.message)
        self.assertIn("My OTP Orders", empty.message.text)
        self.assertIn("No orders yet", empty.message.text)

    async def test_history_detail_and_get_otp_again(self):
        self.orders.insert_one({
            "_id": "66f000000000000000000001",
            "user_id": 1001, "number": "919988776655", "service": "WhatsApp",
            "country": "India", "price": 25.5, "server": "Server 3",
            "status": "waiting", "activation_id": "900100",
        })
        detail = await _invoke_callback(
            self.dp, self.storage, self.bot, "s3hd:66f000000000000000000001"
        )
        self.assertIn("Order Details", detail.message.text)
        self.assertIn("+919988776655", detail.message.text)
        cbs = [b.callback_data for b in _buttons(detail.message.reply_markup)]
        self.assertIn("s3hr:66f000000000000000000001", cbs)

        otp_call = await _invoke_callback(
            self.dp, self.storage, self.bot, "s3hr:66f000000000000000000001", message=detail.message
        )
        stored = self.orders.find_one({"_id": "66f000000000000000000001"})
        self.assertEqual(stored.get("otp"), "884422")
        self.assertTrue(any("884422" in str(m.get("text")) for m in self.bot.sent))
        self.assertIn("Order Details", otp_call.message.text)

    async def test_server4_history_empty_state(self):
        call = await _invoke_callback(self.dp, self.storage, self.bot, "s4h:0")
        self.assertIn("My Orders", call.message.text)
        self.assertIn("No orders yet", call.message.text)

    async def test_country_page_lists_all_countries_with_numbered_pages(self):
        """No All-Countries button: every page shows the full list, 20 per page."""
        # 45 countries, price rises with the id -> cheap-first == id order.
        ctries = {str(i): f"Country {i:02d}" for i in range(1, 46)}
        prices = {cid: {"edg": {"price": 0.05 * int(cid), "count": 10}} for cid in ctries}

        async def fake_raw(action, *, lane="rates", **params):
            if action == "getOperators":
                return json.dumps({"operators": ["1"]})
            if action == "getServices":
                return json.dumps({"edg": "Telegram"})
            if action == "getCountries":
                return json.dumps(ctries)
            if action == "getPricesV3":
                if not params.get("country") and params.get("service") == "edg":
                    return json.dumps(prices)                    # one bulk call = full list
                cid = str(params.get("country") or "")
                if cid in prices and params.get("service") == "edg":
                    return json.dumps({cid: prices[cid]})
                return "{}"
            return "{}"

        allapps.clear_s3_rate_cache()
        allapps.client.clear_cache()
        allapps.client._raw_request = fake_raw

        def country_btns(call):
            return [b for b in _buttons(call.message.reply_markup)
                    if (b.callback_data or "").startswith("s3c:")]

        first = await _invoke_callback(self.dp, self.storage, self.bot, "s3s:tg:0")
        self.assertNotIn("Route Busy", first.message.text)
        self.assertIn("All Countries", first.message.text)          # heading, not a button
        self.assertIn("Cheapest first", first.message.text)
        cbs = [b.callback_data for b in _buttons(first.message.reply_markup)]
        self.assertNotIn("s3a:tg:0", cbs)                           # old button removed
        self.assertEqual(len(country_btns(first)), 20)              # 20 per page
        # Cheapest first: page 0 starts with Country 01 (not a priority country).
        self.assertIn("Country 01", country_btns(first)[0].text)
        self.assertNotIn("Country 21", " ".join(b.text for b in country_btns(first)))
        # Numbered page buttons: current page marked "• 1 •", other pages 2 and 3.
        labels = [b.text for b in _buttons(first.message.reply_markup)]
        self.assertIn("• 1 •", labels)
        self.assertIn("2", labels)
        self.assertIn("3", labels)
        self.assertIn("s3s:tg:1", cbs)
        self.assertIn("s3s:tg:2", cbs)

        second = await _invoke_callback(self.dp, self.storage, self.bot, "s3s:tg:1", message=first.message)
        self.assertEqual(len(country_btns(second)), 20)
        self.assertIn("Country 21", country_btns(second)[0].text)
        self.assertIn("• 2 •", [b.text for b in _buttons(second.message.reply_markup)])

        third = await _invoke_callback(self.dp, self.storage, self.bot, "s3s:tg:2", message=second.message)
        self.assertEqual(len(country_btns(third)), 5)               # 45 - 40 remaining
        await asyncio.sleep(0.05)

    async def test_countries_survive_a_provider_outage(self):
        """Regression: a throttled provider used to blank every country page."""
        first = await _invoke_callback(self.dp, self.storage, self.bot, "s3s:tg:0")
        self.assertIn("Countries", first.message.text)
        self.assertTrue(allapps.snapshot_payload("tg"))

        async def dead_raw(action, *, lane="rates", **params):
            return "ERROR"                      # provider throttles everything

        allapps.client._raw_request = dead_raw
        _expire_offer_caches(allapps.client, allapps._s3_offer_cache)

        again = await _invoke_callback(
            self.dp, self.storage, self.bot, "s3s:tg:0", message=first.message
        )
        self.assertNotIn("Route Busy", again.message.text)
        self.assertIn("Countries", again.message.text)
        btns = [b for b in _buttons(again.message.reply_markup)
                if (b.callback_data or "").startswith("s3c:")]
        self.assertTrue(btns)
        await asyncio.sleep(0.05)

    async def test_server4_countries_survive_a_provider_outage(self):
        first = await _invoke_callback(self.dp, self.storage, self.bot, "s4s:tg:0")
        self.assertIn("Countries", first.message.text)

        async def dead_raw(action, *, lane="rates", **params):
            return "ERROR"

        server4.client._raw_request = dead_raw
        _expire_offer_caches(server4.client, server4._s4_offer_cache)

        again = await _invoke_callback(
            self.dp, self.storage, self.bot, "s4s:tg:0", message=first.message
        )
        self.assertNotIn("Route Busy", again.message.text)
        self.assertTrue([b for b in _buttons(again.message.reply_markup)
                         if (b.callback_data or "").startswith("s4c:")])
        await asyncio.sleep(0.05)

    async def test_country_routes_open_from_snapshot_during_outage(self):
        """Tapping a country must not need a live provider call either."""
        first = await _invoke_callback(self.dp, self.storage, self.bot, "s3s:tg:0")

        async def dead_raw(action, *, lane="rates", **params):
            return "ERROR"

        allapps.client._raw_request = dead_raw
        _expire_offer_caches(allapps.client, allapps._s3_offer_cache)

        op = await _invoke_callback(self.dp, self.storage, self.bot, "s3c:tg:22", message=first.message)
        self.assertIn("Select Operator", op.message.text)
        cbs = [b.callback_data for b in _buttons(op.message.reply_markup)]
        self.assertIn("s3o:tg:22:1", cbs)
        await asyncio.sleep(0.05)

    async def test_snapshot_is_persisted_and_restored_after_restart(self):
        """A redeploy must not start from an empty country list."""
        await _invoke_callback(self.dp, self.storage, self.bot, "s3s:tg:0")
        await allapps.persist_snapshot("tg", force=True)

        # Simulate a restart: only the Mongo snapshot survives (the catalog is
        # warmed again on boot, the rate snapshots are not).
        allapps._s3_last_good.clear()
        allapps._s3_offer_cache.clear()
        _expire_offer_caches(allapps.client, {})
        await allapps.restore_snapshot("tg")

        async def dead_raw(action, *, lane="rates", **params):
            return "ERROR"

        allapps.client._raw_request = dead_raw
        page = await _invoke_callback(self.dp, self.storage, self.bot, "s3s:tg:0")
        self.assertNotIn("Route Busy", page.message.text)
        self.assertTrue([b for b in _buttons(page.message.reply_markup)
                         if (b.callback_data or "").startswith("s3c:")])
        await asyncio.sleep(0.05)

    async def test_server4_country_page_uses_numbered_pager_and_cheap_sort(self):
        ctries = {str(i): f"Country {i:02d}" for i in range(1, 46)}
        prices = {cid: {"edg": {"price": 0.05 * int(cid), "count": 10}} for cid in ctries}

        async def fake_raw(action, *, lane="rates", **params):
            if action == "getOperators":
                return json.dumps({"operators": ["1"]})
            if action == "getServices":
                return json.dumps({"edg": "Telegram"})
            if action == "getCountries":
                return json.dumps(ctries)
            if action == "getPricesV3":
                if not params.get("country") and params.get("service") == "edg":
                    return json.dumps(prices)
                cid = str(params.get("country") or "")
                if cid in prices and params.get("service") == "edg":
                    return json.dumps({cid: prices[cid]})
                return "{}"
            return "{}"

        server4.clear_s4_rate_cache()
        server4.client.clear_cache()
        server4.client._raw_request = fake_raw

        first = await _invoke_callback(self.dp, self.storage, self.bot, "s4s:tg:0")
        self.assertNotIn("Route Busy", first.message.text)
        self.assertIn("Cheapest first", first.message.text)
        cbs = [b.callback_data for b in _buttons(first.message.reply_markup)]
        self.assertNotIn("s4a:tg:0", cbs)                           # old button removed
        btns = [b for b in _buttons(first.message.reply_markup)
                if (b.callback_data or "").startswith("s4c:")]
        self.assertEqual(len(btns), 20)
        self.assertIn("Country 01", btns[0].text)                   # cheapest first
        self.assertIn("s4n", cbs)                                   # current-page marker
        self.assertIn("s4s:tg:2", cbs)

        last = await _invoke_callback(self.dp, self.storage, self.bot, "s4s:tg:2", message=first.message)
        self.assertEqual(len([b for b in _buttons(last.message.reply_markup)
                              if (b.callback_data or "").startswith("s4c:")]), 5)
        await asyncio.sleep(0.05)

    async def test_active_session_history_entry(self):
        self.db["server3_tasks"].insert_one({
            "activation_id": "900200", "user_id": 1001, "chat_id": 1001, "msg_id": 5,
            "phone": "919900001111", "price": 10.0, "cost": 0.01, "cost_inr": 1.0,
            "sid": "tg", "service": "Telegram", "country_id": "22", "country": "India",
            "operator": "1", "timestamp": __import__("time").time(), "status": "active",
        })
        page = await _invoke_callback(self.dp, self.storage, self.bot, "s3h:0")
        self.assertIn("Active sessions", page.message.text)
        cbs = [b.callback_data for b in _buttons(page.message.reply_markup)]
        self.assertIn("s3t:900200", cbs)


if __name__ == "__main__":
    unittest.main()
