"""Current-page marker ("• 2 •") and the API Docs on/off switch.

The marker used to disappear because every keyboard is normalised through
``rich_messages.premium_markup`` → ``premium_button``, which stripped the
"• … •" wrapper and turned the highlighted page into a plain page number.
"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from aiogram.types import InlineKeyboardButton as IKB  # noqa: E402
from aiogram.types import InlineKeyboardMarkup as IKM  # noqa: E402

import rich_messages as rm  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def labels(markup) -> list[str]:
    return [b.text for row in markup.inline_keyboard for b in row]


class PageMarkerTests(unittest.TestCase):
    def test_marker_survives_the_premium_conversion(self):
        markup = IKM(inline_keyboard=[[
            IKB(text="1", callback_data="p:0"),
            IKB(text="• 2 •", callback_data="noop"),
            IKB(text="3", callback_data="p:2"),
        ]])
        self.assertEqual(labels(rm.premium_markup(markup)), ["1", "• 2 •", "3"])

    def test_marker_stays_through_premium_button_directly(self):
        button = rm.premium_button(IKB(text="• 7 •", callback_data="noop"))
        self.assertEqual(button.text, "• 7 •")
        self.assertIsNone(button.icon_custom_emoji_id)

    def test_normal_labels_are_still_cleaned(self):
        button = rm.premium_button(IKB(text="💳 Recharge", callback_data="recharge"))
        self.assertEqual(button.text, "Recharge")
        self.assertTrue(button.icon_custom_emoji_id)
        # a lone bullet (empty label fallback) must not become "• • •"
        empty = rm.premium_button(IKB(text="•", callback_data="x"))
        self.assertEqual(empty.text, "•")

    def test_every_paginated_list_builds_the_marker(self):
        # Server 2 (bot.py), All-Apps (allapps.py), Server 4 and Server 3.
        expectations = {
            "bot.py": 'text=f"• {p+1} •"',
            "allapps.py": 'f"• {idx + 1} •"',
            "server4.py": 'f"• {idx + 1} •"',
            "server3.py": 'f"• {p+1} •"',
        }
        for name, token in expectations.items():
            self.assertIn(token, source(name), name)


class ApiDocsSwitchTests(unittest.TestCase):
    def test_switch_defaults_to_on(self):
        bot = source("bot.py")
        self.assertIn('"api_docs_enabled": True,', bot)

    def test_dashboard_button_follows_the_switch(self):
        bot = source("bot.py")
        self.assertIn('docs_on = bool(features.get("api_docs_enabled", True))', bot)
        self.assertIn("store_on and docs_on", bot)
        self.assertIn("elif store_on:", bot)

    def test_api_docs_button_is_never_full_width(self):
        """Store ON → ``Store | API Docs``; store OFF → ``API Docs | More``."""
        bot = source("bot.py")
        block = bot[bot.index("def build_main_menu("):bot.index("async def show_main(")]
        self.assertNotIn("rows.append([api_btn])", block)
        self.assertIn("rows.append([store_btn, api_btn])", block)
        self.assertIn("rows.append([api_btn, more_btn])", block)

    def test_callback_is_blocked_when_disabled(self):
        bot = source("bot.py")
        handler = bot[bot.index('F.data == "api_docs"'):]
        handler = handler[:handler.index("await cq.message.edit_text")]
        self.assertIn("api_docs_enabled", handler)
        self.assertIn("show_alert=True", handler)

    def test_admin_can_toggle_it(self):
        bot = source("bot.py")
        self.assertIn('"api_docs": "api_docs_enabled",', bot)
        self.assertIn('callback_data="admin_toggle:api_docs"', bot)
        self.assertIn('callback_data="switch_toggle:api_docs"', bot)
        self.assertIn('callback_data="admin_open:switches"', bot)
        self.assertIn('"api_docs": "API Docs",', bot)

    def test_switches_screen_lists_every_switch(self):
        bot = source("bot.py")
        block = bot[bot.index("def feature_switches_markup"):]
        block = block[:block.index("async def render_feature_switches")]
        for feature in ("smm", "whatsapp", "store", "api_docs", "maintenance"):
            self.assertIn(f'callback_data="switch_toggle:{feature}"', block, feature)
        screen = bot[bot.index("async def render_feature_switches"):]
        screen = screen[:screen.index('@dp.callback_query(F.data.startswith("admin_open:"))')]
        self.assertIn("Dashboard Switches", screen)
        for text in ("SMM", "WhatsApp", "Store", "API Docs", "Maintenance"):
            self.assertIn(text, screen, text)

    def test_toggle_helper_takes_store_offline_too(self):
        bot = source("bot.py")
        block = bot[bot.index("def toggle_feature_switch("):]
        block = block[:block.index('@dp.callback_query(F.data.startswith("admin_toggle:"))')]
        self.assertIn('"store_status": "on" if new_val else "off"', block)
        self.assertIn("invalidate_cache()", block)

    def test_switch_buttons_never_contain_raw_tg_emoji_tags(self):
        """wa_icon() returns a tag; a button label has to stay plain text."""
        bot = source("bot.py")
        block = bot[bot.index("def feature_switches_markup"):]
        block = block[:block.index("async def render_feature_switches")]
        self.assertNotIn("wa_icon()", block)


if __name__ == "__main__":
    unittest.main()


class SingleEmojiTests(unittest.TestCase):
    """An icon literal + a translated label must never show two emojis."""

    def test_the_same_emoji_repeated_is_collapsed(self):
        import rich_messages as rm

        cases = {
            "✈️ ✈️ Buy Telegram Account": "✈️ Buy Telegram Account",
            "🛒 🛒 Server 1 (Main Server)": "🛒 Server 1 (Main Server)",
            "✈️ ✈️ ✈️ Three": "✈️ Three",
            "👨‍💻 👨‍💻 Support": "👨‍💻 Support",
            "⬅️ ⬅️ Menu": "⬅️ Menu",
            "🛠 🛠 Server 1 — Maintenance": "🛠 Server 1 — Maintenance",
        }
        for raw, expected in cases.items():
            self.assertEqual(rm.collapse_double_emoji(raw), expected, raw)

    def test_different_emojis_and_flags_survive(self):
        import rich_messages as rm

        for text in ("🇺🇸 🇮🇳 Two flags", "🇮🇳🇮🇳 Same flag twice",
                     "🟢 LIVE · 🟢 ON", "✅ Done", "💰 💵 Two different"):
            self.assertEqual(rm.collapse_double_emoji(text), text, text)

    def test_it_runs_on_every_outgoing_message_and_button(self):
        import pathlib

        source = (pathlib.Path(__file__).resolve().parent.parent
                  / "rich_messages.py").read_text(encoding="utf-8")
        # message text/caption pass, and the button label cleanup
        self.assertIn("collapse_double_emoji(value)", source)
        self.assertIn("raw_text = collapse_double_emoji(button.text or \"\")", source)
