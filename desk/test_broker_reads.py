"""FYERS request budget checks. All broker responses are synthetic."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from . import broker_reads as reads
from . import fyers, tests

AUTH = {"id": "example", "token": "fixture", "owner": "first"}
QUOTE = "/data/quotes"
DEPTH = "/data/depth"
OK = Mock(status_code=200, json=lambda: {"s": "ok"})


class BrokerReads(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch.dict(reads._budgets, {}, clear=True))
        self.clock = self.enterContext(patch.object(reads, "_clock", return_value=100))
        self.http = self.enterContext(patch("requests.request", return_value=OK))
        cache.clear()
        self.addCleanup(cache.clear)

    def test_shared_budget_and_recovery(self):
        self.http.side_effect = [
            Mock(
                status_code=429,
                headers={"Retry-After": "6", "X-Retry-After-Ms": "7100"},
            ),
            OK,
            OK,
            Mock(status_code=429, headers={}),
            OK,
            Mock(status_code=429, headers={}),
        ]
        with self.assertRaises(reads.Throttled) as err:
            fyers.call(QUOTE, AUTH)
        self.assertEqual(err.exception.seconds, 8)
        self.clock.return_value += 3
        self.assertEqual(reads.delays(AUTH), {"data": 5})
        for path in (DEPTH, "/data/options-chain-v3", "/data/history"):
            with self.assertRaises(reads.Throttled):
                fyers.call(path, AUTH)
        self.assertEqual(self.http.call_count, 1)
        fyers.call("/api/v3/tradebook", AUTH)
        fyers.call(QUOTE, {**AUTH, "owner": "other"})
        self.clock.return_value += 5
        with self.assertRaises(reads.Throttled) as err:
            fyers.call(DEPTH, AUTH)
        self.assertEqual(err.exception.seconds, 10)
        self.clock.return_value += 10
        fyers.call(DEPTH, AUTH)
        self.assertEqual(reads.delays(AUTH), {})
        with self.assertRaises(reads.Throttled) as err:
            fyers.call(QUOTE, AUTH)
        self.assertEqual(err.exception.seconds, 5)

    def test_one_probe_after_failure(self):
        self.http.return_value = Mock(status_code=429, headers={})
        with self.assertRaises(reads.Throttled):
            fyers.call(QUOTE, AUTH)
        self.clock.return_value += 5

        def probe(*args, **kwargs):
            with self.assertRaises(reads.Throttled):
                fyers.call(DEPTH, AUTH)
            return OK

        self.http.side_effect = probe
        fyers.call(QUOTE, AUTH)
        self.assertEqual(self.http.call_count, 2)

    def test_concurrent_duplicates_and_original_timestamp(self):
        started, waiting = Event(), Event()
        future_result = reads.Future.result

        def wait_for_request(future, *args, **kwargs):
            waiting.set()
            return future_result(future, *args, **kwargs)

        def response(*args, **kwargs):
            started.set()
            self.assertTrue(waiting.wait(4))
            return OK

        self.http.side_effect = response
        with (
            patch.object(reads.Future, "result", wait_for_request),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            one = pool.submit(fyers.call, QUOTE, AUTH, {"a": 1, "b": 2})
            self.assertTrue(started.wait(4))
            two = pool.submit(fyers.call, QUOTE, AUTH, {"b": 2, "a": 1})
            # Wait before reading the outer executor futures.
            self.assertTrue(waiting.wait(4))
        self.assertEqual(one.result(), two.result())
        self.assertEqual(
            one.result()["_received"],
            fyers.call(QUOTE, AUTH, {"a": 1, "b": 2})["_received"],
        )
        self.assertEqual(self.http.call_count, 1)

    def test_local_windows(self):
        with patch.dict(reads.LIMITS, {"data": (1, 2, 3)}):
            budget = reads.Budget()
            budget.reserve("data")
            with self.assertRaises(reads.Throttled) as err:
                budget.reserve("data")
            self.assertEqual(err.exception.seconds, 1)
            self.clock.return_value += 1
            budget.reserve("data")
            with self.assertRaises(reads.Throttled) as err:
                budget.reserve("data")
            self.assertEqual(err.exception.seconds, 59)
            self.clock.return_value += 59
            budget.reserve("data")
            with self.assertRaises(reads.Throttled):
                budget.reserve("data")

    def test_manual_checks_always_fresh_and_no_write_retry(self):
        fyers.call(DEPTH, AUTH)
        fyers.call(DEPTH, AUTH)
        fyers.call(DEPTH, {**AUTH, "fresh": True})
        self.assertEqual(self.http.call_count, 2)
        self.http.return_value = Mock(status_code=429, headers={})
        with self.assertRaises(reads.Throttled):
            fyers.call("/api/v3/orders/sync", AUTH, body={"fixture": True})
        self.assertEqual(self.http.call_count, 3)


class ThrottleResponse(TestCase):
    post = tests.Hosted.post
    connect = tests.Hosted.connect

    def test_retry_after(self):
        tests.Hosted.setUp(self)
        self.enterContext(patch.dict(reads._budgets, {}, clear=True))
        client = self.connect("fixture888")
        with (
            patch.object(fyers, "lookup"),
            patch(
                "requests.request",
                return_value=Mock(status_code=429, headers={"Retry-After": "16"}),
            ) as http,
        ):
            for _ in range(2):
                response = client.get("/api/quote", {"symbols": fyers.INDEXES[0]})
                self.assertEqual(response.status_code, 429)
                self.assertEqual(response["Retry-After"], "16")
                self.assertEqual(response.json()["pool"], "data")
                self.assertEqual(response.json()["retryAfter"], 16)
            self.assertEqual(http.call_count, 1)
