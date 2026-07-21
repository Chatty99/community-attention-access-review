"""Complete persistent record types; raw Reddit text is intentionally absent."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

type ObjectType = Literal["post", "comment"]

_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_TICKER = re.compile(r"^[A-Z][A-Z0-9.-]{0,9}$")
_MIN_SCORE = -1_000_000_000
_MAX_COUNT = 1_000_000_000
MAX_SOURCE_CLOCK_SKEW = timedelta(minutes=5)


def utc_text(value: datetime) -> str:
    _require_aware_datetime(value, "timestamp")
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class MinimizedObservation:
    """One current, privacy-minimized post or comment observation."""

    source_key: str
    thread_key: str
    object_type: ObjectType
    channel_key: str
    revision_key: str
    published_at: datetime
    updated_at: datetime
    observed_at: datetime
    author_key: str
    tickers: tuple[str, ...]
    score: int
    comment_count: int

    def __post_init__(self) -> None:
        for name, value in (
            ("source_key", self.source_key),
            ("thread_key", self.thread_key),
            ("channel_key", self.channel_key),
            ("revision_key", self.revision_key),
            ("author_key", self.author_key),
        ):
            _require_digest(value, name)
        if not isinstance(self.object_type, str) or self.object_type not in {"post", "comment"}:
            raise ValueError("object_type_invalid")

        _require_aware_datetime(self.published_at, "published_at")
        _require_aware_datetime(self.updated_at, "updated_at")
        _require_aware_datetime(self.observed_at, "observed_at")
        if self.updated_at < self.published_at:
            raise ValueError("updated_before_published")
        if self.updated_at > self.observed_at + MAX_SOURCE_CLOCK_SKEW:
            raise ValueError("observed_before_updated")

        if not isinstance(self.tickers, tuple) or any(
            not isinstance(ticker, str) or _TICKER.fullmatch(ticker) is None
            for ticker in self.tickers
        ):
            raise ValueError("tickers_invalid")
        if self.tickers != tuple(sorted(set(self.tickers))):
            raise ValueError("tickers_not_canonical")
        _require_integer(
            self.score,
            "score",
            minimum=_MIN_SCORE,
            maximum=_MAX_COUNT,
        )
        _require_integer(
            self.comment_count,
            "comment_count",
            minimum=0,
            maximum=_MAX_COUNT,
        )

    def to_record(self) -> dict[str, object]:
        return {
            "record_type": "minimized_observation_v1",
            "source_key": self.source_key,
            "thread_key": self.thread_key,
            "object_type": self.object_type,
            "channel_key": self.channel_key,
            "revision_key": self.revision_key,
            "published_at": utc_text(self.published_at),
            "updated_at": utc_text(self.updated_at),
            "observed_at": utc_text(self.observed_at),
            "author_key": self.author_key,
            "tickers": list(self.tickers),
            "score": self.score,
            "comment_count": self.comment_count,
        }


@dataclass(frozen=True, slots=True)
class DeletionTombstone:
    """Content-free marker used to purge and prevent accidental reingestion."""

    source_key: str
    last_source_timestamp: datetime
    observed_at: datetime

    def __post_init__(self) -> None:
        _require_digest(self.source_key, "source_key")
        _require_aware_datetime(self.last_source_timestamp, "last_source_timestamp")
        _require_aware_datetime(self.observed_at, "observed_at")
        if self.last_source_timestamp > self.observed_at + MAX_SOURCE_CLOCK_SKEW:
            raise ValueError("observed_before_last_source_timestamp")

    def to_record(self) -> dict[str, object]:
        return {
            "record_type": "deletion_tombstone_v1",
            "source_key": self.source_key,
            "last_source_timestamp": utc_text(self.last_source_timestamp),
            "observed_at": utc_text(self.observed_at),
        }


type MinimizedRecord = MinimizedObservation | DeletionTombstone


def _require_digest(value: object, name: str) -> None:
    if not isinstance(value, str) or _DIGEST.fullmatch(value) is None:
        raise ValueError(f"{name}_invalid")


def _require_aware_datetime(value: object, name: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name}_not_timezone_aware")


def _require_integer(value: object, name: str, *, minimum: int, maximum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name}_not_integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{name}_out_of_bounds")
