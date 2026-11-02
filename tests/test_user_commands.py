"""Tests for the user-facing chat commands (/s1 … /ws … /profile).

Two layers:
* ``command_screens`` — the adapter that lets a command open a real callback
  screen (placeholder message, alert fallback, ``model_copy``, failure path);
* the actual commands — source registration checks plus real handler runs
  through the in-memory harness (``/s4`` and ``/allapp``).
"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import command_screens  # noqa: E402
from command_screens import OPENING_SERVICE, PLACEHOLDER, ScreenCallback, open_screen  # noqa: E402
import asyncio  # noqa: E402

from aiogram import Dispatcher  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402

import allapps  # noqa: E402
import server4  # noqa: E402
from test_allapps_and_server4 import (  # noqa: E402
    FakeBot,
    FakeDB,
    FakeMessage,
    _buttons,
    _install_mock_provider,
    _invoke_command,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class ScreenCallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_placeholder_is_replaced_by_the_real_screen(self):
        msg = FakeMessage(text="/s4")

        async def render(cq):
            self.assertIsInstance(cq, ScreenCallback)
            await cq.message.edit_text("<h2>Server 4</h2>", parse_mode="HTML")

        screen = await open_screen(msg, render)
        # Exactly one bot message was sent (the placeholder), then edited into
        # the real screen — no second message, no leftover "Opening…" bubble.
        self.assertEqual(len(msg.answers), 1)
        self.assertIs(screen, msg.answers[0])
        self.assertEqual(len(screen.edits), 1)
        self.assertEqual(screen.edits[0]["text"], "<h2>Server 4</h2>")
        self.assertEqual(screen.text, "<h2>Server 4</h2>")

    async def test_alert_texts_are_delivered_as_a_reply(self):
        msg = FakeMessage(text="/s3")

        async def render(cq):
            await cq.answer("⚠️ Currently unavailable.", show_alert=True)
            await cq.answer("quiet toast")            # plain toasts stay silent

        await open_screen(msg, render)
        placeholder = msg.answers[0]
        alert_texts = [m.text for m in placeholder.answers if m.text]
        self.assertEqual(len(alert_texts), 1)
        self.assertIn("Currently unavailable", alert_texts[0])

    async def test_alert_only_screen_cleans_up_the_placeholder(self):
        """No render at all → the “Opening…” bubble is removed, not left behind."""
        msg = FakeMessage(text="/store")

        async def render(cq):
            await cq.answer("Store is currently closed.", show_alert=True)

        self.assertIsNone(await open_screen(msg, render))
        self.assertEqual(len(msg.answers), 1)          # just the placeholder
        self.assertEqual(msg.answers[0].deleted, True)

    async def test_model_copy_rewrites_data(self):
        msg = FakeMessage(text="/ws")

        async def render(cq):
            clone = cq.model_copy(update={"data": "buy_server3:wa"})
            self.assertEqual(clone.data, "buy_server3:wa")
            self.assertIs(clone.message, cq.message)
            self.assertEqual(cq.data, "buy_wa")       # original untouched
            await cq.message.edit_text("WhatsApp")

        await open_screen(msg, render, data="buy_wa")
        self.assertEqual(msg.answers[0].text, "WhatsApp")

    async def test_failure_never_leaves_the_placeholder_spinning(self):
        msg = FakeMessage(text="/s1")

        async def render(cq):
            raise RuntimeError("provider exploded")

        with self.assertLogs("command_screens", level="WARNING") as logs:
            result = await open_screen(msg, render)
        self.assertIsNone(result)                     # logged, not raised
        self.assertIn("screen failed", logs.output[0])
        self.assertIn("Could Not Open", msg.answers[0].text)

    async def test_opening_placeholder_is_premium_safe(self):
        self.assertIn("Opening", PLACEHOLDER)
        self.assertIn("Loading", OPENING_SERVICE)


class CommandRegistrationTests(unittest.TestCase):
    """Every requested command exists and is reachable."""

    def test_expected_commands_are_registered(self):
        expectations = {
            "recharge_flow.py": ['Command("recharge")'],
            "bot.py": [
                'Command("menu", "main")',
                'Command("s1", "server1")',
                'Command("s2", "server2")',
                'Command("profile", "account", "me")',
                'Command("store", "shop")',
            ],
            "server3.py": ['Command("s3")', 'Command("ws", "whatsapp", "wa")'],
            "server4.py": ['Command("s4")'],
            "allapps.py": ['Command("allapp", "allapps", "otp")'],
            "smm.py": ['Command("smm")'],
        }
        for filename, tokens in expectations.items():
            src = source(filename)
            for token in tokens:
                self.assertIn(token, src, f"{filename}: missing {token}")

    def test_commands_open_the_real_screens(self):
        """Each command must call the same handler as its button."""
        bot_src = source("bot.py")
        self.assertIn("await open_screen(msg, send_country_menu)", bot_src)
        self.assertIn('data="buy_server2:0"', bot_src)
        self.assertIn("await open_screen(msg, callback_stats)", bot_src)
        self.assertIn("await open_screen(msg, user_store_menu)", bot_src)

        server3 = source("server3.py")
        self.assertIn("await open_screen(msg, s3tg_open", server3)
        self.assertIn("await open_screen(msg, buy_wa_handler", server3)

        server4 = source("server4.py")
        self.assertIn("await open_screen(msg, s4_open", server4)

        smm = source("smm.py")
        self.assertIn("await open_screen(msg, smm_open", smm)

    def test_old_direct_open_is_still_available(self):
        """``/s4`` now opens Server 4; the straight-to-Telegram shortcut is /s4tg."""
        src = source("server4.py")
        self.assertIn('Command("s4tg")', src)
        self.assertIn('await open_service_direct(msg, "Telegram")', src)

    def test_user_command_menu_lists_every_shortcut(self):
        src = source("bot.py")
        menu = src[src.index("await bot.set_my_commands(["):]
        menu = menu[:menu.index("])")]
        for command in ("menu", "s1", "s2", "s3", "s4", "allapp", "ws",
                        "smm", "store", "profile", "recharge", "balance", "ping"):
            self.assertIn(f'BotCommand(command="{command}"', menu, command)

    def test_maintenance_mode_still_blocks_the_shortcuts(self):
        src = source("bot.py")
        block = src[src.index("# ================= USER COMMAND SHORTCUTS"):]
        self.assertIn("def _maintenance_block(", block)
        self.assertGreaterEqual(block.count("_maintenance_block(msg)"), 4)


class CommandRuntimeTests(unittest.IsolatedAsyncioTestCase):
    """Runs the real command handlers through the in-memory harness."""

    async def asyncSetUp(self):
        allapps.clear_s3_rate_cache()
        server4.clear_s4_rate_cache()
        allapps.last_click_time.clear()
        server4.last_click_time.clear()
        self.db = FakeDB()
        self.users = self.db["users"]
        self.orders = self.db["orders"]
        self.users.insert_one({"_id": 1001, "balance": 200.0, "username": "buyer1",
                               "language": "en", "currency": "INR"})
        self.bot = FakeBot()
        self.storage = MemoryStorage()
        self.dp = Dispatcher(storage=self.storage)
        allapps.register_server3_handlers(
            dp=self.dp, bot=self.bot, db=self.db, users_col=self.users,
            orders_col=self.orders, is_admin_func=lambda uid: uid == 9999,
            fmt_curr_func=lambda v: f"₹{float(v):.2f}",
        )
        server4.register_server4_handlers(
            dp=self.dp, bot=self.bot, db=self.db, users_col=self.users,
            orders_col=self.orders, is_admin_func=lambda uid: uid == 9999,
            fmt_curr_func=lambda v: f"₹{float(v):.2f}",
        )
        self.s3_state = _install_mock_provider(allapps.client)
        self.s4_state = _install_mock_provider(server4.client)

    async def test_allapp_command_opens_the_all_apps_root(self):
        msg = await _invoke_command(self.dp, self.storage, self.bot, "/allapp")
        screen = msg.answers[-1]
        self.assertNotEqual(screen.text, "⏳ <i>Opening Server 3…</i>")
        self.assertIn("TGA Store", screen.text)
        cbs = [b.callback_data for b in _buttons(screen.reply_markup)]
        self.assertIn("s3s:tg:0", cbs)

    async def test_allapps_alias_works(self):
        msg = await _invoke_command(self.dp, self.storage, self.bot, "/allapps")
        self.assertIn("TGA Store", msg.answers[-1].text)

    async def test_s4tg_legacy_shortcut_still_jumps_to_telegram(self):
        msg = await _invoke_command(self.dp, self.storage, self.bot, "/s4tg")
        screen = msg.answers[-1]
        self.assertNotIn("Opening", screen.text)
        self.assertIn("Telegram", screen.text)

    async def test_s4_command_opens_server4_countries(self):
        msg = await _invoke_command(self.dp, self.storage, self.bot, "/s4")
        screen = msg.answers[-1]
        self.assertNotIn("Opening", screen.text)
        self.assertIn("Countries", screen.text)
        cbs = [b.callback_data for b in _buttons(screen.reply_markup)]
        self.assertTrue(any((cb or "").startswith("s4c:") for cb in cbs), cbs)


if __name__ == "__main__":
    unittest.main()
