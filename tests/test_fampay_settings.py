"""FamPay API key is admin-panel managed — nothing is hard-coded in the repo."""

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
import fampay_settings  # noqa: E402
import auto_pay  # noqa: E402


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class _Settings:
    """Minimal stand-in for the Mongo ``settings`` collection."""

    def __init__(self):
        self.docs = {}

    def find_one(self, query):
        return self.docs.get(query.get("_id"))

    def insert_one(self, doc):
        self.docs[doc["_id"]] = dict(doc)

    def update_one(self, query, update, upsert=False):
        doc = self.docs.setdefault(query["_id"], {"_id": query["_id"]})
        doc.update(update.get("$set", {}))


class FamPayPanelKeyTests(unittest.TestCase):
    def setUp(self):
        fampay_settings.invalidate()
        self.col = _Settings()

    def tearDown(self):
        fampay_settings.invalidate()

    def test_no_key_is_hard_coded_anywhere(self):
        # The old default key prefix must be gone from every shipped file.
        prefix = "fw_" + "live_"
        for path in ROOT.rglob("*"):
            if not path.is_file() or ".git" in path.parts:
                continue
            if path.suffix not in {".py", ".env", ".json", ".md", ".txt", ".yml", ".yaml"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            self.assertNotIn(prefix, text, str(path))
        # config only exposes the optional env fallback.
        self.assertEqual(source("config.py").count('_getenv("FAMPAY_API_KEY")'), 1)
        self.assertEqual(config.FAMPAY_API_KEY, "")

    def test_key_is_saved_in_the_database_and_masked(self):
        fampay_settings.set_key("  panel-key-1234567890  ", self.col, admin_id=42)
        doc = self.col.docs[fampay_settings.SETTINGS_ID]
        self.assertEqual(doc["api_key"], "panel-key-1234567890")
        self.assertEqual(doc["updated_by"], 42)

        masked, source_label, is_set = fampay_settings.status(self.col)
        self.assertEqual(source_label, "panel")
        self.assertTrue(is_set)
        self.assertTrue(masked.endswith("7890"))
        self.assertNotIn("panel-key", masked)

    def test_panel_key_wins_and_env_is_only_a_fallback(self):
        self.assertEqual(
            fampay_settings.resolve_api_key(self.col, env_value="env-key-1234567890"),
            ("env-key-1234567890", "env"),
        )
        fampay_settings.set_key("panel-key-1234567890", self.col, admin_id=1)
        self.assertEqual(
            fampay_settings.resolve_api_key(self.col, env_value="env-key-1234567890"),
            ("panel-key-1234567890", "panel"),
        )

    def test_clear_falls_back_to_env(self):
        fampay_settings.set_key("panel-key-1234567890", self.col, admin_id=1)
        fampay_settings.clear_key(self.col, admin_id=1)
        self.assertIsNone(self.col.docs[fampay_settings.SETTINGS_ID]["api_key"])
        self.assertEqual(fampay_settings.resolve_api_key(self.col), ("", None))

    def test_invalid_keys_are_rejected(self):
        for bad in ("", "   ", "short", "has space 1234567890", "x" * 600):
            with self.assertRaises(ValueError):
                fampay_settings.validate_key(bad)
        self.assertEqual(
            fampay_settings.validate_key('  "panel-key-1234567890" '), "panel-key-1234567890"
        )

    def _fake_post(self, seen):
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

        def _post(url, headers=None, json=None, timeout=None):
            seen["headers"] = headers or {}
            seen["json"] = json
            return _Resp()

        return _post

    def test_verification_uses_the_panel_key(self):
        fampay_settings.set_key("panel-key-1234567890", self.col, admin_id=1)
        key, _source = fampay_settings.resolve_api_key(self.col)
        seen = {}
        original = auto_pay.requests.post
        auto_pay.requests.post = self._fake_post(seen)
        try:
            res = auto_pay.verify_fampay_invoice("123456789012", key)
        finally:
            auto_pay.requests.post = original
        self.assertTrue(res.get("success"))
        self.assertEqual(seen["headers"].get("Authorization"), "Bearer panel-key-1234567890")
        self.assertEqual(seen["json"], {"utr": "123456789012"})

    def test_missing_key_is_a_neutral_outage(self):
        with self.assertLogs("AutoPay", level="ERROR"):
            res = auto_pay.verify_fampay_invoice("123456789012", "")
        self.assertEqual(res.get("status_code"), 503)
        self.assertNotIn("not configured", str(res.get("message", "")).lower())

    def test_recharge_flow_reads_the_panel_key(self):
        recharge = source("recharge_flow.py")
        self.assertIn("fampay_settings", recharge)
        self.assertIn("pset_fampay_key", recharge)
        self.assertIn("admin_fampay_key", recharge)
        self.assertIn("pset_fampay_key_clear", recharge)
        self.assertNotIn("not configured correctly", recharge)
        # No provider key literal remains in the flow either.
        self.assertNotIn("fw_" + "live_", recharge)
        # bot.py binds the shared settings collection.
        self.assertIn("fampay_settings.bind(settings_col)", source("bot.py"))


if __name__ == "__main__":
    unittest.main()
