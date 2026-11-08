"""UPI + Cwallet gateway keys are admin-panel managed, and Server 2 buys are guarded.

Two things are locked down here:

* the UPI and USDT (Cwallet) API keys can be set from the admin panel, are
  masked in the UI and never leak into user-facing text; ``auto_pay`` resolves
  them at call time so a new key applies without a redeploy;
* one ``srv2_buy:`` tap can only ever create one order — the purchase handler
  takes a per-user lock, keeps a short cooldown and always posts an admin log
  the moment money is spent.
"""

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

import config  # noqa: E402
import gateway_settings  # noqa: E402
import auto_pay  # noqa: E402


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def function_body(src: str, name: str) -> str:
    start = src.index(f"def {name}(")
    rest = src[start:]
    match = re.search(r"\n(?=(async )?def |@dp\.|# =)", rest)
    return rest[: match.start()] if match else rest


class _Settings:
    """Minimal stand-in for the Mongo ``settings`` collection."""

    def __init__(self):
        self.docs = {}

    def find_one(self, query):
        doc = self.docs.get(query.get("_id"))
        return dict(doc) if doc else None

    def insert_one(self, doc):
        self.docs[doc["_id"]] = dict(doc)

    def update_one(self, query, update, upsert=False):
        doc = self.docs.setdefault(query["_id"], {"_id": query["_id"]})
        doc.update(update.get("$set", {}))


class GatewaySettingsResolutionTests(unittest.TestCase):
    def setUp(self):
        gateway_settings.invalidate()
        self.col = _Settings()
        self._saved = {
            name: getattr(config, name, None)
            for name in ("UPI_API_KEY", "UPI_API_URL", "CWALLET_API_KEY", "CWALLET_API_URL")
        }
        for name in self._saved:
            setattr(config, name, "")

    def tearDown(self):
        for name, value in self._saved.items():
            if value is None:
                if hasattr(config, name):
                    delattr(config, name)
            else:
                setattr(config, name, value)
        gateway_settings.invalidate()

    def test_panel_value_wins_over_env(self):
        gateway_settings.set_value("upi_api_key", "panel_key_1234", self.col)
        config.UPI_API_KEY = "env_key_9999"
        value, src = gateway_settings.resolve("upi_api_key", self.col)
        self.assertEqual(value, "panel_key_1234")
        self.assertEqual(src, "panel")

    def test_env_is_the_fallback(self):
        config.CWALLET_API_KEY = "env_cwallet_key"
        value, src = gateway_settings.resolve("cwallet_api_key", self.col)
        self.assertEqual((value, src), ("env_cwallet_key", "env"))

    def test_url_default_when_nothing_is_set(self):
        gateway_settings.invalidate()
        value, src = gateway_settings.resolve("cwallet_api_url", self.col)
        self.assertEqual(src, "default")
        self.assertTrue(value.startswith("https://"))

    def test_clear_falls_back_to_env(self):
        gateway_settings.set_value("upi_api_key", "panel_key_1234", self.col)
        gateway_settings.clear_value("upi_api_key", self.col)
        config.UPI_API_KEY = "env_key_9999"
        value, src = gateway_settings.resolve("upi_api_key", self.col)
        self.assertEqual((value, src), ("env_key_9999", "env"))

    def test_mask_hides_everything_but_the_last_four(self):
        masked = gateway_settings.mask_value("supersecretkey9876")
        self.assertTrue(masked.endswith("9876"))
        self.assertNotIn("supersecret", masked)
        self.assertIn("•", masked)
        self.assertEqual(gateway_settings.mask_value(None), "Not set")
        self.assertNotIn("key", gateway_settings.mask_url("https://pay.example.com/api.php"))

    def test_validation_rejects_junk(self):
        for field in gateway_settings.FIELDS:
            for raw in ("", "  ", "has space", "short"):
                with self.assertRaises(ValueError, msg=f"{field}={raw!r}"):
                    gateway_settings.validate_value(field, raw)
        for field in gateway_settings.URL_FIELDS:
            for raw in ("not-a-url", "ftp://x.example.com", "https://"):
                with self.assertRaises(ValueError, msg=f"{field}={raw!r}"):
                    gateway_settings.validate_value(field, raw)
        self.assertEqual(
            gateway_settings.validate_value("cwallet_api_url", "https://x.example.com/"),
            "https://x.example.com",
        )
        self.assertEqual(
            gateway_settings.validate_value("upi_api_key", " 'abcdef123456' "),
            "abcdef123456",
        )

    def test_panel_text_shows_only_masked_keys(self):
        gateway_settings.set_value("upi_api_key", "uplive_secret_4711", self.col)
        rows = dict((field, (shown, src)) for field, _label, shown, src
                    in gateway_settings.status_lines(self.col))
        shown, src = rows["upi_api_key"]
        self.assertNotIn("uplive_secret", shown)
        self.assertTrue(shown.endswith("4711"))
        self.assertEqual(src, "panel")


class AutoPayUsesPanelKeysTests(unittest.TestCase):
    def setUp(self):
        gateway_settings.invalidate()
        self.col = _Settings()
        gateway_settings.bind(self.col)
        self._saved_post = auto_pay.requests.post

    def tearDown(self):
        auto_pay.requests.post = self._saved_post
        gateway_settings.bind(None)
        gateway_settings.invalidate()

    def _fake_post(self, seen):
        class _Resp:
            def __init__(self, payload):
                self._payload = payload

            def json(self):
                return self._payload

        def post(url, json=None, headers=None, timeout=None, **kwargs):
            seen.append({"url": url, "json": json, "headers": headers or {}})
            return _Resp({"success": True, "received": True, "amount": 10,
                          "currency": "USDT", "status": "success",
                          "order_id": "ord_1", "qr_url": "https://qr"})

        return post

    def test_upi_calls_use_the_panel_key(self):
        gateway_settings.set_value("upi_api_key", "panel_upi_key_5555", self.col)
        gateway_settings.set_value("upi_api_url", "https://upi.example.com/pay", self.col)
        seen = []
        auto_pay.requests.post = self._fake_post(seen)
        auto_pay.create_upi_invoice(199)
        self.assertEqual(seen[0]["url"], "https://upi.example.com/pay")
        self.assertEqual(seen[0]["json"]["api_key"], "panel_upi_key_5555")
        self.assertEqual(seen[0]["json"]["action"], "create")

    def test_binance_calls_use_the_panel_key_and_secret(self):
        gateway_settings.set_value("binance_api_key", "panel_binance_key_1212", self.col)
        gateway_settings.set_value("binance_secret", "panel_binance_secret_3434", self.col)
        self.assertEqual(
            auto_pay.binance_credentials(),
            ("panel_binance_key_1212", "panel_binance_secret_3434"),
        )
        seen = []
        original_get = auto_pay.requests.get

        class _Resp:
            @staticmethod
            def json():
                return {"data": []}

        def get(url, headers=None, timeout=None, **kwargs):
            seen.append({"url": url, "headers": headers or {}})
            return _Resp()

        auto_pay.requests.get = get
        try:
            auto_pay.get_binance_pay_transactions()
        finally:
            auto_pay.requests.get = original_get
        self.assertEqual(seen[0]["headers"]["X-MBX-APIKEY"], "panel_binance_key_1212")
        self.assertIn("signature=", seen[0]["url"])
        self.assertNotIn("panel_binance_secret_3434", seen[0]["url"])

    def test_binance_without_keys_reports_instead_of_calling_out(self):
        config.BINANCE_API_KEY = ""
        config.BINANCE_SECRET = ""
        self.assertEqual(auto_pay.get_binance_pay_transactions(), {"data": []})

    def test_binance_fields_are_masked(self):
        gateway_settings.set_value("binance_secret", "supersecret_9876", self.col)
        rows = dict((field, shown) for field, _label, shown, _src
                    in gateway_settings.status_lines(self.col))
        self.assertNotIn("supersecret", rows["binance_secret"])
        self.assertTrue(rows["binance_secret"].endswith("9876"))

    def test_cwallet_calls_use_the_panel_key(self):
        gateway_settings.set_value("cwallet_api_key", "panel_cwallet_key_7777", self.col)
        gateway_settings.set_value("cwallet_api_url", "https://cwallet.example.com", self.col)
        seen = []
        auto_pay.requests.post = self._fake_post(seen)
        auto_pay.verify_cwallet_payment("txn-1")
        self.assertEqual(seen[0]["url"], "https://cwallet.example.com/api/v1/payment/verify")
        self.assertEqual(seen[0]["headers"]["Authorization"], "Bearer panel_cwallet_key_7777")

    def test_missing_key_is_reported_not_crashed(self):
        config.UPI_API_KEY = ""
        res = auto_pay.create_upi_invoice(50)
        self.assertFalse(res.get("success"))


class Server2BuyGuardTests(unittest.TestCase):
    def setUp(self):
        self.src = source("bot.py")

    def test_buy_handler_is_single_shot(self):
        body = function_body(self.src, "srv2_buy_number")
        self.assertIn("_s2_buy_guard_acquire(", body)
        self.assertIn("_s2_buy_guard_release(", body)
        self.assertIn("finally", body)
        # Only one place may call the real purchase implementation.
        self.assertEqual(self.src.count("await _s2_buy_number_impl("), 1)

    def test_guard_functions_exist_and_use_a_lock(self):
        for name in ("_s2_buy_guard_acquire", "_s2_buy_guard_release",
                     "_s2_buy_guard_in_cooldown"):
            self.assertIn(f"def {name}(", self.src)
        body = function_body(self.src, "_s2_buy_guard_acquire")
        self.assertIn("_s2_buy_inflight", body)
        self.assertIn('return "busy"', body)
        release = function_body(self.src, "_s2_buy_guard_release")
        self.assertIn("S2_BUY_COOLDOWN_SECONDS", self.src)
        self.assertIn("_s2_buy_last_success", release)

    def test_every_purchase_posts_an_admin_log(self):
        body = function_body(self.src, "_s2_buy_number_impl")
        self.assertIn("await s2_log_number_purchase(", body)
        # ... and before the success message, so it also fires when the card fails.
        self.assertLess(body.index("await s2_log_number_purchase("),
                        body.index("Account Purchased"))
        helper = function_body(self.src, "s2_log_number_purchase")
        self.assertIn("ADMINLOG", helper)
        self.assertIn("logger.error", helper)
        self.assertIn("Number Purchased", helper)

    def test_failed_purchase_is_reported_to_admins(self):
        body = function_body(self.src, "_s2_buy_number_impl")
        self.assertIn("Number Not Issued", body)
        self.assertIn("No balance was deducted", body)

    def test_failure_card_hides_api_balance_and_asks_for_support(self):
        body = function_body(self.src, "_s2_buy_number_impl")
        # The buyer never learns that a provider balance/API broke.
        self.assertNotIn("Balance is low", body)
        self.assertNotIn("API Balance", body)
        self.assertEqual(body.count("S2_PURCHASE_FAILED_TEXT"), 2)
        self.assertIn("Contact Support", body)

        start = self.src.index("S2_PURCHASE_FAILED_TEXT = (")
        const = self.src[start:self.src.index("\n)", start)].lower()
        self.assertIn("purchase failed", const)
        self.assertIn("contact support", const)
        for leak in ("balance", "api", "provider", "stock", "server"):
            self.assertNotIn(leak, const, const)

    def test_buy_again_was_removed_from_the_success_screen(self):
        body = function_body(self.src, "_s2_buy_number_impl")
        self.assertNotIn("Buy Again", body)
        self.assertNotIn("srv2_info:", body)
        # ... but it is offered once the login code arrived.
        otp = function_body(self.src, "srv2_get_otp")
        self.assertIn("Buy Again", otp)
        self.assertIn("s2_again:", otp)


class GatewayPanelWiringTests(unittest.TestCase):
    def setUp(self):
        self.rc = source("recharge_flow.py")
        self.bot_src = source("bot.py")

    def test_admin_panel_offers_all_six_fields(self):
        for callback in ("pset_upi_key", "pset_upi_url", "pset_cwallet_key", "pset_cwallet_url",
                         "pset_binance_key", "pset_binance_secret", "pset_binance_clear"):
            self.assertIn(f'callback_data="{callback}"', self.rc, callback)
            self.assertIn(f'F.data == "{callback}"', self.rc, callback)

    def test_states_are_registered(self):
        for state in ("admin_upi_key", "admin_upi_url", "admin_cwallet_key", "admin_cwallet_url",
                      "admin_binance_key", "admin_binance_secret"):
            self.assertIn(f"    {state} = State()", self.rc, state)
            self.assertIn(f"RechargeState.{state}", self.rc, state)

    def test_raw_keys_are_deleted_from_the_chat(self):
        body = function_body(self.rc, "_gateway_save")
        self.assertIn("_delete_message(message)", body)
        self.assertIn("gateway_settings.set_value", body)
        self.assertIn("gateway_settings.clear_value", body)

    def test_collection_is_bound_for_live_resolution(self):
        self.assertIn("gateway_settings.bind(settings_col)", self.bot_src)
        self.assertIn("gateway_settings.bind(settings_col)", self.rc)

    def test_no_new_hardcoded_gateway_secret(self):
        # Keys must never be committed; only env fallbacks in config.py.
        for name in ("gateway_settings.py", "auto_pay.py", "recharge_flow.py"):
            text = source(name)
            self.assertNotRegex(text, r"['\"](sk|fw|pk)_live_[A-Za-z0-9]{8,}", name)


if __name__ == "__main__":
    unittest.main()
