"""Developer API keys: bot ⇄ website parity.

The bot's **API Docs** screen is live: a user mints a key, copies it, resets it,
revokes it and reads the request log.  Keys and logs live in the *same* MongoDB
collections the website (`tgastore.rulebreaker.cc`) uses, so a key created in
the bot authenticates `/api/v1` and every website request shows up in the bot's
**API Logs** screen.
"""

import os
import pathlib
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("ADMIN_IDS", "1")
os.environ.setdefault("MONGO_URI", "mongodb://localhost:27017")

import developer_api  # noqa: E402


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class _Result:
    def __init__(self, count=0, inserted=None):
        self.deleted_count = count
        self.modified_count = count
        self.matched_count = count
        self.inserted_id = inserted


class _Keys:
    """Minimal ``api_keys`` stand-in with the same document shape."""

    def __init__(self):
        self.docs = []

    @staticmethod
    def _match(doc, flt):
        for key, value in (flt or {}).items():
            if key == "$or":
                if not any(_Keys._match(doc, sub) for sub in value):
                    return False
                continue
            if key == "$and":
                if not all(_Keys._match(doc, sub) for sub in value):
                    return False
                continue
            if isinstance(value, dict):
                continue
            if doc.get(key) != value:
                return False
        return True

    def find(self, flt=None):
        return [dict(d) for d in self.docs if self._match(d, flt)]

    def insert_one(self, doc):
        if any(d.get("_id") == doc.get("_id") for d in self.docs):
            raise type("DuplicateKeyError", (Exception,), {})()
        self.docs.append(dict(doc))
        return _Result(1, doc.get("_id"))

    def delete_many(self, flt=None):
        before = len(self.docs)
        self.docs = [d for d in self.docs if not self._match(d, flt)]
        return _Result(before - len(self.docs))


class KeyFormatTests(unittest.TestCase):
    def test_key_format_matches_the_website(self):
        for _ in range(25):
            key = developer_api.generate_key()
            self.assertRegex(key, r"^TGAS[1-9]\d{10}$", key)
            self.assertEqual(key[:4], "TGAS")
            self.assertEqual(key[4], developer_api.api_server_tag())

    def test_server_tag_is_env_driven(self):
        previous = os.environ.get("API_KEY_SERVER")
        try:
            os.environ["API_KEY_SERVER"] = "3"
            self.assertEqual(developer_api.api_server_tag(), "3")
            self.assertTrue(developer_api.generate_key().startswith("TGAS3"))
            os.environ["API_KEY_SERVER"] = ""
            self.assertEqual(developer_api.api_server_tag(), "2")
        finally:
            if previous is None:
                os.environ.pop("API_KEY_SERVER", None)
            else:
                os.environ["API_KEY_SERVER"] = previous

    def test_keys_are_unique(self):
        keys = {developer_api.generate_key() for _ in range(200)}
        self.assertEqual(len(keys), 200)

    def test_masking_never_shows_the_middle(self):
        # Split so this file does not contain a literal key of its own.
        masked = developer_api.mask_key("TGAS2" + "1234567890")
        self.assertTrue(masked.startswith("TGAS2"))
        self.assertTrue(masked.endswith("7890"))
        self.assertNotIn("1234567", masked)

    def test_docs_and_base_url(self):
        self.assertEqual(developer_api.docs_url(), "https://tgastore.rulebreaker.cc/docs")
        self.assertEqual(developer_api.base_url(), "https://tgastore.rulebreaker.cc/api/v1")


class KeyLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.keys = _Keys()

    def test_create_one_key_per_user(self):
        ok, key = developer_api.create_key(self.keys, 555)
        self.assertTrue(ok)
        doc = self.keys.docs[0]
        self.assertEqual(doc["_id"], key)
        self.assertEqual(doc["user_id"], "555")      # website stores a string
        self.assertEqual(doc["user_telegram"], 555)  # ... and the numeric id
        self.assertIsNone(doc["last_used_at"])
        self.assertIn("created_at", doc)

        again, message = developer_api.create_key(self.keys, 555)
        self.assertFalse(again)
        self.assertIn("already have", message.lower())

    def test_revoke_only_removes_own_keys(self):
        _, mine = developer_api.create_key(self.keys, 555)
        _, other = developer_api.create_key(self.keys, 777)
        self.assertEqual(developer_api.revoke_key(self.keys, 777), 1)
        remaining = [str(d["_id"]) for d in self.keys.docs]
        self.assertEqual(remaining, [mine])
        self.assertNotIn(other, remaining)

    def test_reset_replaces_the_key(self):
        _, first = developer_api.create_key(self.keys, 555)
        ok, second = developer_api.reset_key(self.keys, 555)
        self.assertTrue(ok)
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.keys.docs), 1)
        self.assertEqual(str(self.keys.docs[0]["_id"]), second)

    def test_active_key_finds_website_created_rows(self):
        # A key minted on the website only carries user_telegram / user_id.
        website_key = "TGAS2" + "0000000001"
        self.keys.insert_one({"_id": website_key, "user_id": "555",
                              "user_telegram": 555, "created_at": datetime.now(timezone.utc)})
        doc = developer_api.active_key(self.keys, 555)
        self.assertIsNotNone(doc)
        self.assertEqual(str(doc["_id"]), website_key)
        self.assertIsNone(developer_api.active_key(self.keys, 999))


class _Logs(_Keys):
    pass


class LogTests(unittest.TestCase):
    def setUp(self):
        self.logs = _Logs()
        now = datetime.now(timezone.utc)
        for idx, (action, code) in enumerate([("get_balance", 200), ("getNumber", 402)]):
            self.logs.insert_one({
                "_id": f"log-{idx}", "user_id": "555", "user_telegram": 555,
                "action": action, "method": "GET", "status_code": code,
                "success": code < 400, "created_at": now - timedelta(minutes=idx),
                "duration_ms": 10 + idx,
            })

    def test_logs_are_newest_first_and_owner_scoped(self):
        rows = developer_api.recent_logs(self.logs, 555)
        self.assertEqual([r["action"] for r in rows], ["get_balance", "getNumber"])
        self.assertEqual(developer_api.recent_logs(self.logs, 999), [])

    def test_log_summary_success_flag(self):
        rows = developer_api.recent_logs(self.logs, 555)
        first = developer_api.log_summary(rows[0])
        second = developer_api.log_summary(rows[1])
        self.assertTrue(first["success"])
        self.assertFalse(second["success"])
        self.assertEqual(second["status_code"], 402)
        self.assertIn(first["when"], {"just now", "1 min ago", "0 min ago"})

    def test_limit_is_capped(self):
        self.assertEqual(len(developer_api.recent_logs(self.logs, 555, limit=999)), 2)
        self.assertEqual(len(developer_api.recent_logs(self.logs, 555, limit=0)), 2)


class BotWiringTests(unittest.TestCase):
    def setUp(self):
        self.src = source("bot.py")

    def test_api_docs_is_a_real_screen(self):
        body = self.src[self.src.index('F.data == "api_docs"'):]
        body = body[: body.index("# ================= Balance")] if "# ================= Balance" in body else body
        self.assertIn("render_api_docs(", body)
        self.assertNotIn("coming_soon", body)
        self.assertIn("api_docs_enabled", body)
        self.assertIn("show_alert=True", body)

    def test_every_user_action_has_a_handler(self):
        for callback in ("apidoc_create", "apidoc_reset", "apidoc_revoke", "apidoc_logs"):
            self.assertIn(f'F.data == "{callback}"', self.src, callback)

    def test_docs_screen_shows_only_the_base_url(self):
        """Endpoint + quick test + action list were removed on request."""
        block = self.src[self.src.index("def api_docs_text("):]
        block = block[:block.index("async def render_api_docs(")]
        self.assertIn('"<blockquote>🔗 <b>Base URL:</b> ', block)
        self.assertNotIn("Quick test", block)
        self.assertNotIn("Actions:", block)
        self.assertNotIn("action=get_balance", block)
        self.assertNotIn("available_countries", block)

    def test_dashboard_button_opens_the_new_screen(self):
        self.assertIn('callback_data="api_docs"', self.src)
        self.assertIn('API_DOCS_EMOJI_ID', self.src)

    def test_shared_collections_are_used(self):
        self.assertIn('api_keys_col = db["api_keys"]', self.src)
        self.assertIn('api_logs_col = db["api_logs"]', self.src)
        self.assertIn("developer_api.create_key", self.src)
        self.assertIn("developer_api.reset_key", self.src)
        self.assertIn("developer_api.revoke_key", self.src)
        self.assertIn("developer_api.recent_logs", self.src)

    def test_documentation_button_points_at_the_live_docs(self):
        self.assertIn('text="📘 API Documentation"', self.src)
        self.assertIn("developer_api.docs_url()", self.src)
        self.assertIn("https://tgastore.rulebreaker.cc/docs", source("developer_api.py"))

    def test_no_hardcoded_key_is_shipped(self):
        for path in ROOT.rglob("*.py"):
            if ".git" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            needle = "TGAS2" + "1234567890"
            self.assertNotIn(needle, text, f"committed API key in {path}")

    def test_key_events_reach_the_admin_log(self):
        self.assertIn("notify_api_key_event", self.src)
        self.assertIn("API Key ", self.src)
        body = self.src[self.src.index("async def notify_api_key_event"):]
        body = body[: body.index('@dp.callback_query(F.data == "api_docs")')]
        self.assertIn("ADMINLOG", body)
        self.assertIn("developer_api.mask_key", body)


if __name__ == "__main__":
    unittest.main()
