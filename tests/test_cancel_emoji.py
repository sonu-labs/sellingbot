"""One Premium icon for every Close / Cancel marker (owner-supplied ID)."""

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

from aiogram.types import InlineKeyboardButton  # noqa: E402

import rich_messages as rm  # noqa: E402

CANCEL_ID = "5240241223632954241"


class CancelEmojiTests(unittest.TestCase):
    def test_constant_is_the_owner_id(self):
        self.assertEqual(rm.CANCEL_EMOJI_ID, CANCEL_ID)

    def test_every_cancel_marker_maps_to_the_same_id(self):
        for marker in ("\u274c", "\u2716\ufe0f", "\u2716"):
            self.assertEqual(rm.EMOJI_IDS.get(marker), CANCEL_ID, marker)
        # The premium wrap in message text uses the same ID.
        self.assertIn(f'emoji-id="{CANCEL_ID}"', rm.to_rich_html("\u274c <b>Close</b>"))

    def test_cancel_close_buttons_use_the_cancel_icon(self):
        for label in ("\u274c Cancel", "\u274c Close", "\u274c Cancel Invoice"):
            button = rm.premium_button(InlineKeyboardButton(text=label, callback_data="x"))
            self.assertEqual(button.icon_custom_emoji_id, CANCEL_ID, label)
            self.assertNotIn("\u274c", button.text or "", label)

    def test_no_legacy_cancel_icons_left_in_button_labels(self):
        legacy = ("\U0001F519 Cancel", "\u2b05\ufe0f Cancel", "\u2716\ufe0f Cancel")
        for path in sorted(ROOT.glob("*.py")):
            src = path.read_text(encoding="utf-8")
            for label in legacy:
                self.assertNotIn(label, src, path.name)
        # No hand-written Cancel / Close label without the shared icon.
        for path in sorted(ROOT.glob("*.py")):
            src = path.read_text(encoding="utf-8")
            for match in re.finditer(r'text=f?"([^"\n]*(?:Cancel|Close)[^"\n]*)"', src):
                label = match.group(1)
                if "Canceled" in label or "Cancelled" in label:
                    continue
                self.assertTrue(label.startswith("\u274c "), f"{path.name}: {label}")


if __name__ == "__main__":
    unittest.main()
