"""Server 3 (WhatsApp / Telegram market) must log every purchase and every code.

The WhatsApp flow used to log **only** when the OTP arrived, from inside the
poller, and the poller bailed out silently when the catalog row had been
re-created by the admin manager.  A paid number could therefore leave no trace
anywhere.  These tests pin the fixed behaviour in place.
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


def flat(text: str) -> str:
    return " ".join(text.split())


def block(src: str, start_marker: str, end_marker: str) -> str:
    start = src.index(start_marker)
    return src[start:src.index(end_marker, start)]


class Server3SourceTests(unittest.TestCase):
    def setUp(self):
        self.src = source("server3.py")
        start = self.src.index("    def s3_price_label(")
        end = self.src.index("    # ============================================================", start)
        self.helpers = self.src[start:end]
        self.purchase_helper = block(
            self.helpers,
            "    async def s3_log_number_purchase(",
            "    async def s3_log_code(",
        )

    def test_purchase_log_helper_sends_to_the_admin_log(self):
        body = flat(self.purchase_helper)
        self.assertIn("Number Purchased — Server 3", body)
        self.assertIn("await s3_send_admin(text)", body)
        # ... and that sender is the one that posts to the admin log.
        sender = block(self.helpers, "    async def s3_send_admin(", "    async def s3_log_number_purchase(")
        self.assertIn("ADMINLOG", sender)
        self.assertIn("logger.error", sender)
        self.assertIn("balance", body)
        self.assertIn("Waiting for the login code", body)

    def test_code_log_helper_sends_both_channels(self):
        body = flat(self.helpers)
        self.assertIn("sales_log.public_card(", body)
        self.assertIn("sales_log.admin_card(", body)
        self.assertIn("bot.send_message( SALES", body)
        self.assertIn("bot.send_message( ADMINLOG", body)
        self.assertIn("server=\"s3\"", body) or self.assertIn('server="s3"', self.helpers)
        self.assertIn("Log Delivery Failed", body)
        # The only swallowed exception allowed here is the best-effort order
        # update; both channel sends must report through the logger.
        self.assertEqual(body.count("except Exception: pass"), 1, body[:200])
        self.assertIn("logger.error", self.helpers)

    def test_code_log_is_posted_once_per_order(self):
        body = flat(self.helpers)
        self.assertIn("public_logged", body)
        self.assertIn("repeat", body)
        self.assertIn("Code Received Again", body)

    def test_purchase_is_logged_before_any_code_exists(self):
        buy = block(self.src,
                    "    async def _srv3_buy_execution(",
                    "    @dp.callback_query(F.data.startswith(\"s3_otp:\"))")
        flat_buy = flat(buy)
        self.assertIn("await s3_log_number_purchase(", flat_buy)
        self.assertIn("auto_otp_checker_s3(", flat_buy)
        self.assertLess(flat_buy.index("s3_log_number_purchase("),
                        flat_buy.index("auto_otp_checker_s3("))

    def test_order_snapshot_survives_a_catalog_rebuild(self):
        buy = source("server3.py")
        self.assertIn('"item_id": str(item_id)', buy)
        self.assertIn('"category": item[\'category\']', buy)
        self.assertIn('"public_logged": False', buy)
        self.assertIn('"source": "bot"', buy)

    def test_poller_does_not_give_up_when_the_catalog_row_is_gone(self):
        poller = block(self.src,
                       "    async def auto_otp_checker_s3(",
                       "    @dp.callback_query(F.data.startswith(\"s3_final_buy:\"))")
        self.assertNotIn("if not item: return", poller)
        self.assertIn("s3_order_app(order, None)", poller)
        self.assertIn("await s3_log_code(", poller)
        self.assertIn("Order Auto-Cancelled — Server 3", poller)

    def test_manual_get_otp_logs_too(self):
        manual = block(self.src,
                       "@dp.callback_query(F.data.startswith(\"s3_otp:\"))",
                       "@dp.callback_query(F.data.startswith(\"s3_change:\"))") \
            if '@dp.callback_query(F.data.startswith("s3_change:")' in self.src else \
            self.src[self.src.index('@dp.callback_query(F.data.startswith("s3_otp:"))'):]
        manual = manual[:manual.index("await cq.answer(\n            \"⏳ SMS not received yet")] \
            if "await cq.answer(\n            \"⏳ SMS not received yet" in manual else manual
        self.assertIn("await s3_log_code(", manual)

    def test_buy_is_single_shot(self):
        body = flat(source("server3.py"))
        self.assertIn("_s3_buy_inflight", body)
        self.assertIn("still processing", body)
        self.assertIn("No money was deducted", body)

    def test_failed_order_insert_is_reported(self):
        self.assertIn("Order Save Failed — Server 3", self.src)

    def test_refund_works_without_the_catalog_row(self):
        body = block(self.src, "    async def process_s3_refund(", "    async def auto_otp_checker_s3(")
        flat_body = flat(body)
        self.assertIn("item_id", flat_body)
        self.assertIn("order.get(\"price\")", flat_body)
        self.assertIn("(item or {})", flat_body)


class AllAppsLoggingTests(unittest.TestCase):
    """All-Apps OTP (same TemporaSMS engine) now announces purchases too."""

    def setUp(self):
        self.src = source("allapps.py")

    def test_purchase_alert_is_sent_right_after_the_activation(self):
        body = block(self.src, "    async def buy_cb(", "    def wait_view(")
        flat_body = flat(body)
        self.assertIn("Number Purchased — Server 3", flat_body)
        self.assertLess(flat_body.index("spawn(otp_worker(task))"),
                        flat_body.index("Number Purchased — Server 3"))

    def test_log_dispatch_failure_reaches_the_admins(self):
        body = block(self.src, "    async def deliver_otp(", "    async def timeout_cancel(")
        flat_body = flat(body)
        self.assertIn("Log Delivery Failed", flat_body)
        self.assertNotIn("log dispatch failed: {e}\")", flat_body)


class SalesCardTests(unittest.TestCase):
    def test_public_card_masks_the_code_and_keeps_the_server(self):
        text = sales_log.public_card(
            country="India", application="WhatsApp", number="+919876543210",
            code="123456", server="s3", price="₹43.23",
        )
        self.assertNotIn("123456", text)
        self.assertIn(sales_log.MASKED_CODE, text)
        self.assertIn("(3)", text)
        self.assertIn("+91987654****10", text)


if __name__ == "__main__":
    unittest.main()
