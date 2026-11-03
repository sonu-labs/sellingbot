"""Every sales log must be the same Server-3-style card (sales_log.py)."""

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

import branding  # noqa: E402
import rich_messages as rm  # noqa: E402
import sales_log  # noqa: E402


class _Brand:
    """Temporarily pin the runtime bot username used by every footer."""

    def __init__(self, username):
        self.username = username

    def __enter__(self):
        self._old = branding._RUNTIME_BOT_USERNAME
        branding._RUNTIME_BOT_USERNAME = self.username
        return self.username

    def __exit__(self, *exc):
        branding._RUNTIME_BOT_USERNAME = self._old
        return False


def _footer_of(text):
    match = re.search(r"<p>(.*?)</p>$", text, flags=re.S)
    return match.group(1) if match else ""


class UnifiedCardTests(unittest.TestCase):
    def test_public_card_shape_and_row_order(self):
        text = sales_log.public_card(
            country="Myanmar",
            application="Telegram",
            number="+95977481234",
            code="123456",
            password="pass123",
            server="s3",
            price="₹25.50",
        )
        self.assertTrue(text.startswith("<h2>"))
        self.assertIn(sales_log.TICK_EMOJI_ID, text)
        self.assertIn("New Number Purchase Successful", text)
        self.assertEqual(text.count("<blockquote>"), 1)
        self.assertEqual(_footer_of(text), sales_log.log_footer())

        rows = re.findall(r"<b>([^<]+):</b>", text)
        self.assertEqual(
            rows,
            ["Country", "Application", "Number", "Code", "Server", "Password", "Price"],
        )
        self.assertNotIn("OTP", text)
        self.assertIn("🇲🇲", text)                       # real country flag
        self.assertIn("(3)", text)                       # Server 3 label
        self.assertIn("<code>+9597748****34</code>", text)   # masked number
        # The public sales channel never shows the real code.
        self.assertIn(f"<code>{sales_log.MASKED_CODE}</code>", text)
        self.assertNotIn("123456", text)
        # Buyer details never leak into the sales channel.
        for hidden in ("Buyer", "User ID", "Balance", "Profit"):
            self.assertNotIn(hidden, text)

    def test_admin_card_keeps_buyer_rows_and_real_code(self):
        text = sales_log.admin_card(
            country="India",
            application="WhatsApp",
            number="+919876543210",
            code="884422",
            server="s2",
            price="₹100",
            buyer="@buyer",
            user_id=1001,
            balance="₹200.00",
            profit="₹25.00",
        )
        rows = re.findall(r"<b>([^<]+):</b>", text)
        self.assertEqual(
            rows,
            ["Country", "Application", "Number", "Code", "Server", "Price",
             "Buyer", "User ID", "Balance", "Profit"],
        )
        self.assertIn("<code>884422</code>", text)
        self.assertNotIn("<p>", text)                    # admin log has no footer

    def test_every_server_uses_its_own_label(self):
        for key, label in sales_log.SERVER_LABELS.items():
            text = sales_log.public_card(country="India", number="+919876543210",
                                         server=key, price="₹1")
            self.assertIn(f"<b>Server:</b> {re.escape(label)}".replace("\\", ""), text, key)
            if key != "smm":
                self.assertNotIn("OTP", text)

    def test_app_row_is_always_the_verified_phone_icon(self):
        text = sales_log.public_card(country="India", application="Telegram",
                                     number="+919876543210", server="allapps", price="₹1")
        self.assertIn('emoji-id="5819062970998590994"', rm.to_rich_html(text))
        for bad in ("💩", "😲", "🤣", "🎤"):
            self.assertNotIn(bad, text)

    def test_public_card_masks_a_real_code(self):
        text = sales_log.public_card(country="India", application="Telegram",
                                     number="+919876543210", code="884422",
                                     server="s1", price="\u20b910")
        self.assertNotIn("884422", text)
        self.assertIn(sales_log.MASKED_CODE, text)

    def test_number_masking_is_shared(self):
        self.assertEqual(sales_log.mask_number("+95977481234"), "+9597748****34")
        self.assertEqual(sales_log.mask_number("123456"), "+12****")
        self.assertEqual(sales_log.mask_number(""), "Hidden")
        self.assertEqual(sales_log.mask_number("unknown"), "Hidden")

    def test_smm_footer_carries_both_handles(self):
        import smm

        with _Brand("TGAStore1Bot"):
            footer = smm._smm_log_footer()
        self.assertIn("@TGAStore1Bot", footer)
        self.assertIn("@TGAForu", footer)
        self.assertIn("||", footer)

        with _Brand("TGAStore1Bot"):
            post = sales_log.smm_card(
                platform="Telegram",
                service="Telegram Post View",
                quantity=500,
                price="₹1.00",
                link_label="Telegram [hidden]",
                footer=smm._smm_log_footer(),
            )
        self.assertTrue(post.startswith("<h2>"))
        self.assertIn(sales_log.TICK_EMOJI_ID, post)
        self.assertIn("New SMM Order Placed", post)
        self.assertIn("@TGAStore1Bot", post)
        self.assertIn("@TGAForu", post)

    def test_public_footer_shows_both_handles_for_every_server(self):
        with _Brand("TGAStore1Bot"):
            for key in sales_log.SERVER_LABELS:
                text = sales_log.public_card(country="India", number="+919876543210",
                                             server=key, price="₹1")
                footer = _footer_of(text)
                self.assertIn("@TGAStore1Bot", footer, key)
                self.assertIn("@TGAForu", footer, key)


if __name__ == "__main__":
    unittest.main()
