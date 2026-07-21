from __future__ import annotations

import math
import threading
import time
import unittest

from community_access_review.rate_limit import WindowRateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FrozenClock(FakeClock):
    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


class WindowRateLimiterTests(unittest.TestCase):
    def test_nonfinite_or_boolean_limits_are_rejected(self) -> None:
        for value in (math.nan, math.inf, -math.inf, True):
            with (
                self.subTest(minimum_interval=value),
                self.assertRaisesRegex(ValueError, "minimum_interval_must_be_positive"),
            ):
                WindowRateLimiter(
                    minimum_interval_seconds=value,
                    hard_limit=19,
                    window_seconds=60.0,
                )
        with self.assertRaisesRegex(ValueError, "window_limit_must_be_positive"):
            WindowRateLimiter(
                minimum_interval_seconds=3.2,
                hard_limit=True,
                window_seconds=60.0,
            )
        with self.assertRaisesRegex(ValueError, "window_limit_must_be_positive"):
            WindowRateLimiter(
                minimum_interval_seconds=3.2,
                hard_limit=19,
                window_seconds=math.nan,
            )

    def test_minimum_spacing_is_enforced(self) -> None:
        clock = FakeClock()
        limiter = WindowRateLimiter(
            minimum_interval_seconds=3.2,
            hard_limit=19,
            window_seconds=60.0,
            clock=clock,
        )
        limiter.acquire()
        limiter.acquire()
        self.assertEqual(clock.sleeps, [3.2])
        self.assertAlmostEqual(clock.now, 3.2)

    def test_rolling_window_ceiling_is_enforced(self) -> None:
        clock = FakeClock()
        limiter = WindowRateLimiter(
            minimum_interval_seconds=0.1,
            hard_limit=2,
            window_seconds=10.0,
            clock=clock,
        )
        limiter.acquire()
        limiter.acquire()
        limiter.acquire()
        self.assertEqual(clock.sleeps, [0.1, 9.9])
        self.assertAlmostEqual(clock.now, 10.0)

    def test_clock_that_does_not_advance_fails_closed(self) -> None:
        clock = FrozenClock()
        limiter = WindowRateLimiter(
            minimum_interval_seconds=3.2,
            hard_limit=19,
            window_seconds=60.0,
            clock=clock,
        )
        limiter.acquire()
        with self.assertRaisesRegex(RuntimeError, "rate_limiter_clock_did_not_advance"):
            limiter.acquire()

    def test_shared_limiter_serializes_concurrent_callers(self) -> None:
        limiter = WindowRateLimiter(
            minimum_interval_seconds=0.01,
            hard_limit=10,
            window_seconds=1.0,
        )
        completions: list[None] = []
        errors: list[BaseException] = []
        output_lock = threading.Lock()

        def acquire() -> None:
            try:
                limiter.acquire()
                with output_lock:
                    completions.append(None)
            except BaseException as exc:  # pragma: no cover - asserted below
                with output_lock:
                    errors.append(exc)

        threads = [threading.Thread(target=acquire) for _ in range(5)]
        started_at = time.monotonic()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2.0)
        elapsed = time.monotonic() - started_at

        self.assertEqual(errors, [])
        self.assertEqual(len(completions), 5)
        self.assertGreaterEqual(elapsed, 0.032)


if __name__ == "__main__":
    unittest.main()
