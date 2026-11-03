"""FamPay must work out of the box: credentials are hard-coded in config.py."""

import os
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("ADMIN_IDS", "1")
os.environ.setdefault("MONGO_URI", "mongodb://localhost:27017")

import config  # noqa: E402
import auto_pay  # noqa: E402


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class FamPayDefaultsTests(unittest.TestCase):
    def test_config_ships_working_credentials(self):
        self.assertEqual(config.FAMPAY_UPI, "swatireceiver@fam")
        self.assertTrue(config.FAMPAY_API_KEY.startswith("fw_live_"))
        self.assertEqual(
            config.FAMPAY_VERIFY_API_URL,
            "https://fampay.rulebreaker.cc/api/v1/payment/verify",
        )

    def test_verify_sends_the_hardcoded_key(self):
        seen = {}

        class _Resp:
            status_code = 200

            @staticmethod
            def json():
                return {
                    "success": True,
                    "received": True,
                    "already_verified": False,
                    "amount": 100,
                    "currency": "INR",
                    "transaction_id": "TX1",
                    "utr": "123456789012",
                }

        def _fake_post(url, headers=None, json=None, timeout=None):
            seen["url"] = url
            seen["headers"] = headers or {}
            seen["json"] = json
            return _Resp()

        original = auto_pay.requests.post
        auto_pay.requests.post = _fake_post
        try:
            res = auto_pay.verify_fampay_invoice("123456789012")
        finally:
            auto_pay.requests.post = original

        self.assertTrue(res.get("success"))
        self.assertEqual(seen["url"], config.FAMPAY_VERIFY_API_URL)
        self.assertEqual(
            seen["headers"].get("Authorization"), f"Bearer {config.FAMPAY_API_KEY}"
        )
        self.assertEqual(seen["json"], {"utr": "123456789012"})

    def test_missing_key_override_is_an_outage_not_a_config_error(self):
        original = auto_pay.FAMPAY_API_KEY
        auto_pay.FAMPAY_API_KEY = ""
        try:
            with self.assertLogs("AutoPay", level="ERROR"):
                res = auto_pay.verify_fampay_invoice("123456789012")
        finally:
            auto_pay.FAMPAY_API_KEY = original
        self.assertEqual(res.get("status_code"), 503)
        self.assertNotIn("not configured", str(res.get("message", "")).lower())

    def test_user_facing_config_error_text_is_gone(self):
        self.assertNotIn("not configured correctly", source("recharge_flow.py"))
        self.assertIn("FAMPAY_UPI", source("recharge_flow.py"))
        self.assertIn("swatireceiver@fam", source("config.py"))


if __name__ == "__main__":
    unittest.main()
