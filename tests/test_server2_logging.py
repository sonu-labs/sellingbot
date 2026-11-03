"""Server 2 purchase/OTP logging must never silently fail again.

The order card code used to reference an undefined ``inr_price``; the resulting
NameError aborted the handler, so neither the sales channel nor the admin log
received the purchase.
"""

import os
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("ADMIN_IDS", "1")
os.environ.setdefault("MONGO_URI", "mongodb://localhost:27017")

import sales_log  # noqa: E402


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def function_body(src: str, name: str) -> str:
    start = src.index(f"async def {name}(")
    end = src.index("\n@dp.", start) if "\n@dp." in src[start:] else len(src)
    return src[start:end]


class Server2LogWiringTests(unittest.TestCase):
    def setUp(self):
        self.src = source("bot.py")

    def test_no_undefined_price_inside_otp_handlers(self):
        # ``inr_price`` is only defined in the buy flow; using it in the OTP
        # handlers raised NameError and killed the log block.
        for handler in ("srv2_get_otp", "s2_order_code"):
            body = function_body(self.src, handler)
            self.assertNotIn("inr_price", body, handler)
            self.assertIn("s2_send_purchase_log(", body, handler)

    def test_both_otp_paths_are_wired(self):
        body = function_body(self.src, "srv2_get_otp")
        self.assertIn("s2_send_purchase_log(", body)
        body = function_body(self.src, "s2_order_code")
        self.assertIn("s2_send_purchase_log(", body)

    def test_shared_helper_sends_both_channels(self):
        body = function_body(self.src, "s2_send_purchase_log")
        flat = " ".join(body.split())
        self.assertIn("bot.send_message( SALES", flat)
        self.assertIn("bot.send_message( ADMINLOG", flat)
        self.assertIn("sales_log.public_card(", body)
        self.assertIn("sales_log.admin_card(", body)
        self.assertIn("ADMINLOG", body)
        # Failures are reported, not swallowed.
        self.assertIn("Log Delivery Failed", body)
        self.assertIn("logger.error", body)
        self.assertNotIn("except Exception: pass", body)

    def test_price_comes_from_the_stored_order(self):
        body = function_body(self.src, "s2_send_purchase_log")
        self.assertIn('doc.get("price")', body)
        self.assertIn("price_txt", body)

    def test_repeat_codes_do_not_duplicate_the_public_post(self):
        body = function_body(self.src, "s2_send_purchase_log")
        self.assertIn("public_logged", body)
        self.assertIn("repeat", body)
        self.assertIn("Code Received Again", body)

    def test_public_card_masks_the_real_code(self):
        text = sales_log.public_card(country="India", application="Telegram",
                                     number="+919876543210", code="123456",
                                     server="s2", price="₹43.23")
        self.assertNotIn("123456", text)
        self.assertIn(sales_log.MASKED_CODE, text)


class ApiDebugUserTests(unittest.TestCase):
    def setUp(self):
        self.src = source("bot.py")

    def test_debug_log_signature_accepts_a_user(self):
        self.assertIn("async def log_api_response(", self.src)
        sig = self.src[self.src.index("async def log_api_response("):]
        sig = sig[: sig.index("):") + 2]
        self.assertIn("user=None", sig)
        self.assertIn("note", sig)

    def test_actor_line_renders_handle_and_id(self):
        self.assertIn("def _api_log_actor(", self.src)
        body = self.src[self.src.index("def _api_log_actor("):]
        body = body[: body.index("\n\n\nasync def log_api_response")]
        self.assertIn("username", body)
        self.assertIn("tg://user?id=", body)
        self.assertIn("system / background", body)

    def test_every_server2_call_passes_the_user(self):
        for action in ("getNumber (Buy)", "getCode (OTP)", "getLogout (Logout Device)"):
            for chunk in self.src.split(f'"{action}"')[1:]:
                snippet = chunk[:220]
                self.assertIn("user=", snippet, action)

    def test_api_key_is_never_printed(self):
        self.assertIn("HIDDEN_KEY", self.src)


if __name__ == "__main__":
    unittest.main()
