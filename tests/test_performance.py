"""Tests for the speed work: no event-loop blocking on the hot paths.

Covers:
* ``perf_cache.CachedCollection``: TTL caching, deep-copied results, cache
  invalidation on every write, bypass for non-``_id`` queries;
* the rich-message circuit breaker (no double round-trip per message when the
  connected Bot API server rejects Rich Messages);
* source checks that the blocking driver / gateway calls moved off the loop
  (ban check, settings refresher, recharge gateways, OTP + SMM background
  loops, Server 2 history, Account counters).
"""

import asyncio
import pathlib
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import perf_cache  # noqa: E402
import rich_messages as rm  # noqa: E402
from perf_cache import CachedCollection, cached_db  # noqa: E402
from test_allapps_and_server4 import FakeDB  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class CachedCollectionTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.raw = self.db["users"]
        self.raw.insert_one({"_id": 7, "balance": 100.0, "banned": False})
        self.col = CachedCollection(self.raw, ttl=5.0)

    def test_repeated_reads_hit_the_cache(self):
        first = self.col.find_one({"_id": 7})
        second = self.col.find_one({"_id": 7})
        self.assertEqual(first, second)
        self.assertEqual(self.col.stats()["hits"], 1)
        self.assertEqual(self.col.stats()["misses"], 1)

    def test_results_are_copies(self):
        doc = self.col.find_one({"_id": 7})
        doc["balance"] = 0.0
        self.assertEqual(self.col.find_one({"_id": 7})["balance"], 100.0)

    def test_writes_invalidate_the_entry(self):
        self.col.find_one({"_id": 7})
        self.col.update_one({"_id": 7}, {"$set": {"balance": 42.0}})
        self.assertEqual(self.col.find_one({"_id": 7})["balance"], 42.0)

        self.col.find_one({"_id": 7})
        self.col.update_one({"banned": True}, {"$set": {"banned": False}})   # bulk filter
        self.assertEqual(self.col.stats()["entries"], 0)

    def test_ttl_expiry_and_other_queries_bypass_cache(self):
        col = CachedCollection(self.raw, ttl=0.05)
        col.find_one({"_id": 7})
        time.sleep(0.06)
        col.find_one({"_id": 7})
        self.assertEqual(col.stats()["hits"], 0)

        before = col.stats()["entries"]
        col.find_one({"balance": {"$gte": 0}})
        col.find_one({"_id": 7}, {"balance": 1})
        self.assertEqual(col.stats()["entries"], before)                    # nothing cached

    def test_unknown_collections_pass_through(self):
        db = cached_db(self.db, "users", ttl=5.0)
        self.assertIsInstance(db["users"], CachedCollection)
        self.assertNotIsInstance(db["orders"], CachedCollection)
        self.assertIs(db["users"], db["users"])                             # memoised
        self.assertIn("users", db.cached())

    def test_zero_ttl_disables_caching(self):
        col = CachedCollection(self.raw, ttl=0)
        col.find_one({"_id": 7})
        col.find_one({"_id": 7})
        self.assertEqual(col.stats()["entries"], 0)


class RichBreakerTests(unittest.TestCase):
    def tearDown(self):
        rm.reset_rich_breaker()

    def test_hard_rejection_trips_the_breaker(self):
        self.assertTrue(rm.rich_messages_available())
        tripped = rm.note_rich_failure("Bad Request: method not found")
        self.assertTrue(tripped)
        self.assertFalse(rm.rich_messages_available())
        rm.reset_rich_breaker()
        self.assertTrue(rm.rich_messages_available())

    def test_formatting_failure_does_not_trip_it(self):
        self.assertFalse(rm.note_rich_failure("Bad Request: can't find end tag"))
        self.assertTrue(rm.rich_messages_available())


class NoBlockingHotPathTests(unittest.TestCase):
    """Source-level guarantees that blocking work runs in worker threads."""

    def test_ban_check_is_a_worker_thread_with_no_extra_query(self):
        src = source("bot.py")
        self.assertIn("async def is_user_banned(", src)
        self.assertIn("await asyncio.to_thread(users_col.find_one, {\"_id\": user_id})", src)
        middleware = src[src.index("class BanCheckMiddleware"):]
        middleware = middleware[:middleware.index("return await handler(event, data)")]
        self.assertNotIn("users_col.find_one(", middleware)
        self.assertIn("await is_user_banned(user.id)", middleware)

    def test_settings_caches_are_refreshed_off_loop(self):
        src = source("bot.py")
        self.assertIn("async def settings_refresh_loop(", src)
        self.assertIn('name="settings-refresher"', src)
        for doc_id in ("server_config", "bot_features", "admin_config", "force_sub_config"):
            self.assertIn(doc_id, src)
        self.assertIn("prime_force_sub_cache(", source("mustjoin.py"))

    def test_mongo_client_is_tuned(self):
        src = source("bot.py")
        self.assertIn("maxPoolSize=", src)
        self.assertIn("connectTimeoutMS=", src)
        self.assertIn("cached_db(", src)

    def test_gateway_calls_run_in_threads(self):
        src = source("recharge_flow.py")
        for call in (
            "await asyncio.to_thread(create_upi_invoice, amount)",
            "await asyncio.to_thread(verify_upi_invoice, order_id)",
            "await asyncio.to_thread(verify_fampay_invoice, reference, fampay_key)",
            "await asyncio.to_thread(verify_binance_order, target)",
            "await asyncio.to_thread(create_invoice, usdt, order_id)",
            "await asyncio.to_thread(check_invoice, track_id)",
        ):
            self.assertIn(call, src)
        # The auto-sweeper must not block either.
        self.assertIn("await _pending_upi_transactions(now)", src)
        self.assertIn("await asyncio.to_thread(verify_upi_invoice, tx[\"_id\"])", src)

    def test_background_loops_do_not_block(self):
        otp_src = source("otp.py")
        self.assertIn("async def _prepare_indexes(", otp_src)
        self.assertIn("async def _pollable_orders(", otp_src)
        worker = otp_src[otp_src.index("async def worker():"):]
        loop = worker[:worker.index("await asyncio.sleep(30)")]
        self.assertNotIn("create_index(", loop)          # not re-created every cycle
        self.assertNotIn("orders.update_many(", loop)    # moved into the thread
        self.assertIn("await _pollable_orders()", loop)

        smm_src = source("smm.py")
        checker = smm_src[smm_src.index("async def check_active_orders():"):]
        checker = checker[:checker.index("async def poll_chunk(")]
        self.assertIn("await asyncio.to_thread(", checker)
        self.assertIn("lambda: list(smm_orders.find(query)", checker)
        self.assertNotIn("\n        orders = list(smm_orders.find(", checker)

    def test_user_screens_query_in_threads(self):
        src = source("bot.py")
        stats_handler = src[src.index('F.data == "stats"'):src.index("callback_howto")]
        self.assertIn("asyncio.to_thread(_count_orders)", stats_handler)
        self.assertIn("asyncio.gather(", stats_handler)
        history = src[src.index("async def s2_history("):]
        self.assertIn("await asyncio.to_thread(_load_history)", history)
        self.assertIn("DB cache:", src)

class EventLoopNonBlockingTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_driver_read_does_not_stall_the_loop(self):
        """A slow driver read must not stall other coroutines."""

        class SlowCol:
            def find_one(self, *_a, **_k):
                time.sleep(0.15)             # pretend Mongo is slow
                return {"_id": 1, "banned": True}

        async def check(col):
            try:
                doc = await asyncio.to_thread(col.find_one, {"_id": 1})
            except Exception:
                return False
            return bool(doc and doc.get("banned"))

        ticks = 0

        async def ticker():
            nonlocal ticks
            for _ in range(5):
                await asyncio.sleep(0.02)
                ticks += 1

        banned, _ = await asyncio.gather(check(SlowCol()), ticker())
        self.assertTrue(banned)
        self.assertEqual(ticks, 5)           # the loop kept running meanwhile


if __name__ == "__main__":
    unittest.main()
