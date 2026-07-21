"""Deterministic request pacing with no identity rotation or bypass behavior."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Protocol


class Clock(Protocol):
    def monotonic(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class WindowRateLimiter:
    """Enforce both a minimum spacing and rolling-window request ceiling."""

    def __init__(
        self,
        *,
        minimum_interval_seconds: float,
        hard_limit: int,
        window_seconds: float,
        clock: Clock | None = None,
    ) -> None:
        if not _finite_number(minimum_interval_seconds) or minimum_interval_seconds <= 0:
            raise ValueError("minimum_interval_must_be_positive")
        if isinstance(hard_limit, bool) or not isinstance(hard_limit, int) or hard_limit <= 0:
            raise ValueError("window_limit_must_be_positive")
        if not _finite_number(window_seconds) or window_seconds <= 0:
            raise ValueError("window_limit_must_be_positive")
        self._minimum_interval = minimum_interval_seconds
        self._hard_limit = hard_limit
        self._window = window_seconds
        self._clock = SystemClock() if clock is None else clock
        self._calls: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            self._acquire_locked()

    def _acquire_locked(self) -> None:
        while True:
            now = self._now()
            self._expire(now)

            waits = [0.0]
            if self._calls:
                waits.append(self._calls[-1] + self._minimum_interval - now)
            if len(self._calls) >= self._hard_limit:
                waits.append(self._calls[0] + self._window - now)

            wait_for = max(waits)
            if wait_for <= 0:
                break
            before_sleep = now
            self._clock.sleep(max(wait_for, 0.02))
            if self._now() <= before_sleep:
                raise RuntimeError("rate_limiter_clock_did_not_advance")

        self._calls.append(now)

    def _expire(self, now: float) -> None:
        cutoff = now - self._window
        while self._calls and self._calls[0] <= cutoff:
            self._calls.popleft()

    def _now(self) -> float:
        value = self._clock.monotonic()
        if not _finite_number(value):
            raise RuntimeError("rate_limiter_clock_invalid")
        return float(value)


def _finite_number(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
