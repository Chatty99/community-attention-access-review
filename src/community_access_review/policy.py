"""Fixed source scope and fail-closed approval boundary."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final, Literal, cast

type Stream = Literal["posts", "comments"]

APPROVED_SUBREDDITS: Final[tuple[str, ...]] = (
    "investing",
    "stocks",
    "stocks_picks",
    "stockmarket",
    "theraceto10million",
    "theraceto1million",
    "wallstreetbets",
)
ALLOWED_STREAMS: Final[frozenset[str]] = frozenset({"posts", "comments"})


class PolicyError(ValueError):
    """A request falls outside the access scope prepared for review."""


@dataclass(frozen=True, slots=True)
class SourcePolicy:
    """Immutable source scope prepared for Reddit's review."""

    live_enabled: bool = False
    approval_reference: str | None = None
    minimum_interval_seconds: float = 3.2
    hard_limit: int = 19
    window_seconds: float = 60.0

    def assert_live_allowed(self) -> None:
        if not self.live_enabled or not self.approval_reference:
            raise PolicyError("written_approval_not_configured")

    def subreddit(self, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in APPROVED_SUBREDDITS:
            raise PolicyError("subreddit_not_allowlisted")
        return normalized

    def stream(self, value: str) -> Stream:
        if value not in ALLOWED_STREAMS:
            raise PolicyError("stream_not_allowlisted")
        return cast(Stream, value)

    def __post_init__(self) -> None:
        if type(self.live_enabled) is not bool:
            raise ValueError("live_enabled_not_boolean")
        if not _finite_number(self.minimum_interval_seconds):
            raise ValueError("minimum_interval_not_finite")
        if self.minimum_interval_seconds < 3.2:
            raise ValueError("minimum_interval_below_submitted_limit")
        if isinstance(self.hard_limit, bool) or not isinstance(self.hard_limit, int):
            raise ValueError("hard_limit_not_integer")
        if not 1 <= self.hard_limit <= 19:
            raise ValueError("hard_limit_out_of_bounds")
        if not _finite_number(self.window_seconds):
            raise ValueError("window_not_finite")
        if self.window_seconds < 60.0:
            raise ValueError("window_too_short")
        if self.approval_reference is not None:
            reference = self.approval_reference.strip()
            if not 3 <= len(reference) <= 200:
                raise ValueError("approval_reference_invalid")
            if any(ord(character) < 32 or ord(character) == 127 for character in reference):
                raise ValueError("approval_reference_invalid")
            object.__setattr__(self, "approval_reference", reference)


def _finite_number(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
