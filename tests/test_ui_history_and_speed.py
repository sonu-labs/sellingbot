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
import pathlib
import re
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from aiogram.types import InlineKeyboardButton  # noqa: E402

import rich_messages as rm  # noqa: E402
import allapps  # noqa: E402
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
        expected = {
            "Facebook": "5933728045067145810",
            "Amazon": "5877216935560613534",
            "Discord": "5935845927800551672",
            "Netflix": "5877576553172308576",
            "Snapchat": "5359441366554255082",
            "Microsoft": "5812213339975060848",
            "Apple": "4988036964440606257",
            "Uber": "5298715455316303708",
            "PayPal": "5352652333224310553",
            "Spotify": "5868508172108435919",
            "Steam": "5373144051690258848",
            "Reddit": "5330321861949539755",
            "Tinder": "5174973624997642929",
        }
        for label, emoji_id in expected.items():
            self.assertEqual(allapps.app_custom_emoji_id(label), emoji_id, label)
            self.assertEqual(server4.app_custom_emoji_id(label), emoji_id, label)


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

    def test_all_countries_is_progressive(self):
        for name in ("allapps.py", "server4.py"):
            src = source(name)
            self.assertIn("loading_all", src)
            # The old gate only made the direct (fast) opens progressive.
            self.assertNotIn("if full and fast and not _cache_fresh(", src)
            self.assertIn("Full country list is loading", src)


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

    async def test_all_countries_button_does_not_dead_end(self):
        call = await _invoke_callback(self.dp, self.storage, self.bot, "s3a:tg:0")
        self.assertIn("Select Country", call.message.text)
        self.assertNotIn("Route Busy", call.message.text)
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
