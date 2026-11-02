"""Country flags (Server 1–4 lists) and admin-managed Server 2 API keys.

Flag background: the bundled flag pack is *restricted* custom emoji, so a
``<tg-emoji>`` flag or an ``icon_custom_emoji_id`` flag renders as nothing on a
bot message.  Country lists therefore show the plain Unicode flag.
"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import country_flags  # noqa: E402
import rich_messages as rm  # noqa: E402
import server2_settings  # noqa: E402
from test_allapps_and_server4 import (  # noqa: E402
    FakeDB,
    FakeMessage,
    _buttons,
    _install_mock_provider,
    _invoke_callback,
)

import allapps  # noqa: E402
import server4  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class CountryFlagTests(unittest.TestCase):
    def test_common_countries_resolve(self):
        self.assertEqual(country_flags.flag("India"), "🇮🇳")
        self.assertEqual(country_flags.flag("Brazil"), "🇧🇷")
        self.assertEqual(country_flags.flag("Nigeria"), "🇳🇬")
        self.assertEqual(country_flags.flag("IND"), "🇮🇳")       # ISO-3
        self.assertEqual(country_flags.flag("IN"), "🇮🇳")        # ISO-2

    def test_provider_spellings_and_accents(self):
        cases = {
            "USA": "🇺🇸",
            "United States": "🇺🇸",
            "UK": "🇬🇧",
            "United Kingdom": "🇬🇧",
            "UAE": "🇦🇪",
            "Côte d'Ivoire": "🇨🇮",
            "Ivory Coast": "🇨🇮",
            "Réunion": "🇷🇪",
            "Turkiye": "🇹🇷",
            "Viet Nam": "🇻🇳",
            "Brunei Darussalam": "🇧🇳",
        }
        for name, flag in cases.items():
            self.assertEqual(country_flags.flag(name), flag, name)

    def test_subdivision_flags(self):
        self.assertEqual(allapps.flag_for("England"), country_flags.SUBDIVISION_FLAGS["england"])
        self.assertEqual(country_flags.SUBDIVISION_FLAGS["england"][:1], "🏴")

    def test_unknown_country_has_no_flag(self):
        self.assertEqual(country_flags.flag("Nowhere-Land"), "")
        self.assertEqual(country_flags.label("Nowhere-Land"), "Nowhere-Land")

    def test_label_puts_flag_first_and_strips_stored_emoji(self):
        self.assertEqual(country_flags.label("India"), "🇮🇳 India")
        self.assertEqual(country_flags.label("🇮🇳 India"), "🇮🇳 India")
        self.assertEqual(country_flags.label(""), "Country")

    def test_is_flag_detection(self):
        self.assertTrue(country_flags.is_flag("🇮🇳"))
        self.assertTrue(country_flags.is_flag("🇮🇳 India"))
        self.assertFalse(country_flags.is_flag("🎲"))
        self.assertFalse(country_flags.is_flag("India"))


class FlagRenderingTests(unittest.TestCase):
    def test_rich_html_keeps_flags_plain(self):
        out = rm.to_rich_html("<h2>🌍 Country</h2><p>🇮🇳 India · 🇧🇷 Brazil</p>")
        self.assertIn("🇮🇳", out)
        self.assertIn("🇧🇷", out)
        self.assertNotIn("tg-emoji emoji-id=\"5447419223242449630\"", out)
        # non-flag emoji still become Premium custom emoji
        self.assertIn("<tg-emoji", out)

    def test_country_buttons_keep_the_flag_as_text(self):
        for module in (allapps, server4):
            flag = module.flag_for("India")
            self.assertEqual(flag, "🇮🇳")
            button = module.btn(f"{flag} India · ₹25.00", "cb")
            self.assertIn("🇮🇳", button.text)
            self.assertIsNone(button.icon_custom_emoji_id)

    def test_server_flag_helpers_are_plain_unicode(self):
        self.assertEqual(allapps.flag_for("India"), "🇮🇳")
        self.assertEqual(server4.flag_for("India"), "🇮🇳")
        self.assertNotIn("<tg-emoji", allapps.flag_for("Brazil"))
        self.assertNotIn("<tg-emoji", server4.flag_for("Brazil"))
        # the premium ids are still reachable for anything that needs them
        self.assertEqual(allapps.flag_unicode_id("India"), rm.emoji_id("🇮🇳"))
        self.assertEqual(server4.flag_unicode_id("India"), rm.emoji_id("🇮🇳"))

    def test_premiumize_keeps_flags_but_prices_emoji(self):
        for module in (allapps, server4):
            out = module.premiumize_text("✅ 🇮🇳 India")
            self.assertIn("🇮🇳", out)
            self.assertNotIn("🇮🇳</tg-emoji>", out)

    def test_all_country_lists_use_the_flag_helper(self):
        # Server 3 (Telegram market) rows + labels
        s3 = source("server3.py")
        self.assertIn("country_flags.label(c['name'])", s3)
        self.assertIn("country_flags.label(country_name)", s3)
        self.assertIn("country_flags.label(item['country_name'])", s3)
        # Server 1 + Server 2 rows in bot.py
        bot = source("bot.py")
        self.assertIn("country_flags.label(c['name'])", bot)
        self.assertIn("country_flags.label(country_name)", bot)
        # Server 3 all-apps + Server 4 rows
        self.assertIn('f"{r[\'flag\']} {r[\'name\'][:20]}', source("allapps.py"))
        self.assertIn('f"{r[\'flag\']} {r[\'name\'][:20]}', source("server4.py"))


class CountryListFlowTests(unittest.IsolatedAsyncioTestCase):
    """The rendered country screens really carry visible flags."""

    async def test_server3_allapps_rows_show_flags(self):
        allapps.clear_s3_rate_cache()
        db = FakeDB()
        users, orders = db["users"], db["orders"]
        users.insert_one({"_id": 1001, "balance": 500.0, "username": "buyer", "language": "en"})
        from aiogram import Dispatcher
        from aiogram.fsm.storage.memory import MemoryStorage
        from test_allapps_and_server4 import FakeBot

        bot, storage = FakeBot(), MemoryStorage()
        dp = Dispatcher(storage=storage)
        allapps.register_server3_handlers(
            dp=dp, bot=bot, db=db, users_col=users, orders_col=orders,
            is_admin_func=lambda uid: False, fmt_curr_func=lambda v: f"₹{float(v):.2f}",
        )
        _install_mock_provider(allapps.client)
        call = await _invoke_callback(dp, storage, bot, "s3s:tg:0")
        labels = [b.text for b in _buttons(call.message.reply_markup)]
        flagged = [label for label in labels if country_flags.is_flag(label)]
        self.assertTrue(flagged, labels)
        for label in labels:
            self.assertNotIn("<tg-emoji", label)

    async def test_server4_rows_show_flags(self):
        server4.clear_s4_rate_cache()
        db = FakeDB()
        users, orders = db["users"], db["orders"]
        users.insert_one({"_id": 1001, "balance": 500.0, "username": "buyer", "language": "en"})
        from aiogram import Dispatcher
        from aiogram.fsm.storage.memory import MemoryStorage
        from test_allapps_and_server4 import FakeBot

        bot, storage = FakeBot(), MemoryStorage()
        dp = Dispatcher(storage=storage)
        server4.register_server4_handlers(
            dp=dp, bot=bot, db=db, users_col=users, orders_col=orders,
            is_admin_func=lambda uid: False, fmt_curr_func=lambda v: f"₹{float(v):.2f}",
        )
        _install_mock_provider(server4.client)
        call = await _invoke_callback(dp, storage, bot, "s4s:tg:0")
        labels = [b.text for b in _buttons(call.message.reply_markup)]
        self.assertTrue([label for label in labels if country_flags.is_flag(label)], labels)
        for label in labels:
            self.assertNotIn("<tg-emoji", label)


class Server2SettingsTests(unittest.TestCase):
    def setUp(self):
        server2_settings.invalidate()
        self.col = FakeDB()["settings"]
        self.env = {"TGLION_API_KEY": "", "TGLION_ID": "", "TGPVA_API_KEY": ""}

    def tearDown(self):
        server2_settings.invalidate()

    def test_defaults_are_empty_and_env_falls_back(self):
        rows = server2_settings.status_lines(self.col, {"TGPVA_API_KEY": "env-tgpva-key-1234"})
        values = {label: (masked, source) for label, masked, source in rows}
        self.assertEqual(values["TGPVA API key"], ("••••••••1234", "env"))
        self.assertEqual(values["TG-Lion API key"], ("Not set", "missing"))

    def test_admin_set_value_wins_over_env(self):
        server2_settings.set_value(self.col, "tgpva_api_key", "panel-key-9999", admin_id=42)
        value, source = server2_settings.resolve(
            server2_settings.get_settings(self.col), "tgpva_api_key", "env-key-1111"
        )
        self.assertEqual((value, source), ("panel-key-9999", "database"))
        self.assertEqual(server2_settings.effective(self.col, "tgpva_api_key", "env-key-1111"),
                         "panel-key-9999")

    def test_clear_restores_the_env_value(self):
        server2_settings.set_value(self.col, "tglion_api_key", "panel-key-8888", admin_id=42)
        server2_settings.clear_value(self.col, "tglion_api_key", admin_id=42)
        self.assertEqual(
            server2_settings.effective(self.col, "tglion_api_key", "env-key-2222"), "env-key-2222"
        )

    def test_masking_never_leaks_the_key(self):
        self.assertEqual(server2_settings.mask_value(""), "Not set")
        self.assertEqual(server2_settings.mask_value("short"), "••••")
        masked = server2_settings.mask_value("abcdef1234567890")
        self.assertEqual(masked, "••••••••7890")
        self.assertNotIn("abcdef", masked)

    def test_validation_rejects_bad_input(self):
        for bad in ("", "   ", "has space", "x" * 600):
            with self.assertRaises(ValueError):
                server2_settings.validate_value("tgpva_api_key", bad)
        with self.assertRaises(ValueError):
            server2_settings.validate_value("tglion_id", "abc123")
        self.assertEqual(server2_settings.validate_value("tglion_id", "12345678"), "12345678")
        with self.assertRaises(ValueError):
            server2_settings.validate_value("unknown_field", "abcdefgh")

    def test_status_lines_mask_panel_values(self):
        server2_settings.set_value(self.col, "tglion_api_key", "abcdefgh1234", admin_id=1)
        rows = dict((label, (masked, src)) for label, masked, src in
                    server2_settings.status_lines(self.col, self.env))
        self.assertEqual(rows["TG-Lion API key"], ("••••••••1234", "panel"))
        self.assertNotIn("abcdefgh", str(rows))


class Server2WiringTests(unittest.TestCase):
    """bot.py must read the keys from the panel, not from import-time constants."""

    def test_every_server2_request_uses_the_runtime_key(self):
        bot = source("bot.py")
        for token in ("TGPVA_API_KEY", "TGLION_API_KEY", "TGLION_ID"):
            self.assertNotIn(f"={{{token}}}", bot, token)
        self.assertGreaterEqual(bot.count("s2_cred('tgpva_api_key')"), 3)
        self.assertGreaterEqual(bot.count("s2_cred('tglion_api_key')"), 3)
        self.assertGreaterEqual(bot.count("s2_cred('tglion_id')"), 3)

    def test_admin_panel_exposes_the_key_editor(self):
        bot = source("bot.py")
        self.assertIn('callback_data="s2keys_home"', bot)
        self.assertIn('Command("manageserver")', bot)
        self.assertIn('async def s2_key_set(cq: CallbackQuery, state: FSMContext)', bot)
        self.assertIn('async def save_s2_key(msg: Message, state: FSMContext)', bot)
        self.assertIn('async def s2_key_clear(cq: CallbackQuery, state: FSMContext)', bot)
        self.assertIn("waiting_s2_key = State()", bot)
        # a saved key must never show up in chat
        self.assertIn("await msg.delete()          # never leave a raw key sitting in the chat", bot)

    def test_source_has_no_hardcoded_provider_keys(self):
        for name in ("config.py", "bot.py", "server2_settings.py"):
            text = source(name)
            self.assertNotRegex(text, r'(TGLION_API_KEY|TGPVA_API_KEY|TGLION_ID)\s*=\s*"[^"]{8,}"')


if __name__ == "__main__":
    unittest.main()
