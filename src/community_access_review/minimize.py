"""Convert API listings to bounded records without retaining raw content."""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import cast

from community_access_review.models import (
    MAX_SOURCE_CLOCK_SKEW,
    DeletionTombstone,
    MinimizedObservation,
    MinimizedRecord,
    ObjectType,
    utc_text,
)
from community_access_review.policy import SourcePolicy, Stream

MAX_LISTING_ITEMS = 100
MAX_TEXT_CHARACTERS = 200_000
_SYMBOL = re.compile(r"^[A-Z][A-Z0-9.-]{0,9}$")
_CASHTAG = re.compile(r"(?<![A-Z0-9])\$([A-Z][A-Z0-9.-]{0,9})(?![A-Z0-9])")
_UPPER_TOKEN = re.compile(r"(?<![A-Z0-9$])([A-Z][A-Z0-9.-]{0,9})(?![A-Z0-9])")
_FINANCE_CONTEXT = re.compile(
    r"\b(stock|stocks|share|shares|ticker|position|buy|bought|sell|sold|"
    r"bull|bear|long|short|call|calls|put|puts|earnings|market|price|volume)\b",
    re.IGNORECASE,
)
_AMBIGUOUS = frozenset(
    {"A", "AI", "ALL", "ARE", "ATM", "BE", "CEO", "DD", "FOR", "I", "IT", "ON", "OR"}
)
_REMOVAL_MARKERS = frozenset({"[deleted]", "[removed]"})
_FULLNAME = re.compile(r"^t(?P<kind>[13])_[A-Za-z0-9]{1,100}$")


class MinimizationError(ValueError):
    """Stable parse error that does not reproduce source content."""


def minimize_listing(
    document: Mapping[str, object],
    *,
    expected_subreddit: str,
    expected_stream: str,
    observed_at: datetime,
    author_hmac_key: bytes,
    allowed_symbols: frozenset[str],
    policy: SourcePolicy,
) -> tuple[MinimizedRecord, ...]:
    """Minimize one listing page entirely in memory."""

    community, stream, canonical_observed_at, symbols = _minimization_preflight(
        expected_subreddit=expected_subreddit,
        expected_stream=expected_stream,
        observed_at=observed_at,
        author_hmac_key=author_hmac_key,
        allowed_symbols=allowed_symbols,
        policy=policy,
    )

    root_data = _object(document.get("data"), "listing_data_invalid")
    children = root_data.get("children")
    if not isinstance(children, list) or len(children) > MAX_LISTING_ITEMS:
        raise MinimizationError("listing_children_invalid")

    records: list[MinimizedRecord] = []
    for child in children:
        child_object = _object(child, "listing_child_invalid")
        kind = child_object.get("kind")
        raw = _object(child_object.get("data"), "listing_child_data_invalid")
        records.append(
            _minimize_item(
                kind=kind,
                raw=raw,
                expected_subreddit=community,
                expected_stream=stream,
                observed_at=canonical_observed_at,
                author_hmac_key=author_hmac_key,
                allowed_symbols=symbols,
                policy=policy,
            )
        )
    return tuple(records)


def validate_minimization_preflight(
    *,
    expected_subreddit: str,
    expected_stream: str,
    observed_at: datetime,
    author_hmac_key: bytes,
    allowed_symbols: frozenset[str],
    policy: SourcePolicy,
) -> None:
    """Validate caller-owned minimization inputs before any network request."""

    _minimization_preflight(
        expected_subreddit=expected_subreddit,
        expected_stream=expected_stream,
        observed_at=observed_at,
        author_hmac_key=author_hmac_key,
        allowed_symbols=allowed_symbols,
        policy=policy,
    )


def _minimization_preflight(
    *,
    expected_subreddit: str,
    expected_stream: str,
    observed_at: datetime,
    author_hmac_key: bytes,
    allowed_symbols: frozenset[str],
    policy: SourcePolicy,
) -> tuple[str, Stream, datetime, frozenset[str]]:
    if type(expected_subreddit) is not str:
        raise MinimizationError("expected_subreddit_invalid")
    if type(expected_stream) is not str:
        raise MinimizationError("expected_stream_invalid")
    if type(observed_at) is not datetime or observed_at.tzinfo is None:
        raise MinimizationError("observed_at_not_timezone_aware")
    try:
        observed_offset = observed_at.utcoffset()
    except (OverflowError, ValueError) as exc:
        raise MinimizationError("observed_at_invalid") from exc
    if observed_offset is None:
        raise MinimizationError("observed_at_not_timezone_aware")
    if type(author_hmac_key) is not bytes:
        raise MinimizationError("author_hmac_key_type_invalid")
    if len(author_hmac_key) < 32:
        raise MinimizationError("author_hmac_key_too_short")

    community = policy.subreddit(expected_subreddit)
    stream = policy.stream(expected_stream)
    symbols = _symbols(allowed_symbols)
    try:
        canonical_observed_at = observed_at.astimezone(UTC)
    except (OverflowError, ValueError) as exc:
        raise MinimizationError("observed_at_invalid") from exc
    return community, stream, canonical_observed_at, symbols


def extract_tickers(text: str, *, allowed_symbols: frozenset[str]) -> tuple[str, ...]:
    """Resolve explicit cashtags and contextual uppercase tokens locally."""

    symbols = _symbols(allowed_symbols)
    explicit = {
        match.group(1) for match in _CASHTAG.finditer(text.upper()) if match.group(1) in symbols
    }
    contextual: set[str] = set()
    if _FINANCE_CONTEXT.search(text):
        contextual = {
            match.group(1)
            for match in _UPPER_TOKEN.finditer(text)
            if match.group(1) in symbols and match.group(1) not in _AMBIGUOUS
        }
    return tuple(sorted(explicit | contextual))


def _minimize_item(
    *,
    kind: object,
    raw: Mapping[str, object],
    expected_subreddit: str,
    expected_stream: Stream,
    observed_at: datetime,
    author_hmac_key: bytes,
    allowed_symbols: frozenset[str],
    policy: SourcePolicy,
) -> MinimizedRecord:
    expected_kind = "t3" if expected_stream == "posts" else "t1"
    if kind != expected_kind:
        raise MinimizationError("listing_kind_stream_mismatch")
    object_type: ObjectType = "post" if expected_stream == "posts" else "comment"

    source_name = _fullname(
        raw.get("name"),
        expected_kind=expected_kind,
        code="source_fullname_kind_mismatch",
    )
    source_key = _keyed_digest(author_hmac_key, purpose="source", value=source_name)
    subreddit = policy.subreddit(
        _bounded_text(raw.get("subreddit"), "subreddit_invalid", maximum=100)
    )
    if subreddit != expected_subreddit:
        raise MinimizationError("subreddit_source_mismatch")

    if object_type == "post":
        thread_name = source_name
        title = _optional_text(raw.get("title"), maximum=MAX_TEXT_CHARACTERS)
        body = _optional_text(raw.get("selftext"), maximum=MAX_TEXT_CHARACTERS)
        comment_count = _bounded_integer(raw.get("num_comments"), minimum=0)
    else:
        thread_name = _fullname(
            raw.get("link_id"),
            expected_kind="t3",
            code="thread_fullname_kind_mismatch",
        )
        title = ""
        body = _optional_text(raw.get("body"), maximum=MAX_TEXT_CHARACTERS)
        comment_count = 0

    published_at = _unix_timestamp(raw.get("created_utc"), "published_at_invalid")
    updated_at = _edited_timestamp(raw.get("edited"), published_at=published_at)
    author = _optional_text(raw.get("author"), maximum=200).strip()
    removed_by = raw.get("removed_by_category")
    removed = (
        author.lower() == "[deleted]"
        or body.strip().lower() in _REMOVAL_MARKERS
        or (removed_by is not None and removed_by is not False and str(removed_by).strip() != "")
    )
    if updated_at - observed_at > MAX_SOURCE_CLOCK_SKEW:
        code = "observed_before_last_source_timestamp" if removed else "observed_before_updated"
        raise MinimizationError(code)
    if removed:
        return DeletionTombstone(
            source_key=source_key,
            last_source_timestamp=max(updated_at, published_at),
            observed_at=observed_at,
        )

    normalized_text = " ".join(f"{title} {body}".split())
    revision_key = _keyed_digest(
        author_hmac_key,
        purpose="revision",
        value="|".join((source_name, utc_text(updated_at), normalized_text)),
    )
    author_key = _keyed_digest(
        author_hmac_key,
        purpose="author",
        value=author.lower() or "[unknown]",
    )
    score = _bounded_integer(raw.get("score"), minimum=-1_000_000_000)

    return MinimizedObservation(
        source_key=source_key,
        thread_key=_keyed_digest(author_hmac_key, purpose="thread", value=thread_name),
        object_type=object_type,
        channel_key=_keyed_digest(author_hmac_key, purpose="channel", value=subreddit),
        revision_key=revision_key,
        published_at=published_at,
        updated_at=updated_at,
        observed_at=observed_at,
        author_key=author_key,
        tickers=extract_tickers(normalized_text, allowed_symbols=allowed_symbols),
        score=score,
        comment_count=comment_count,
    )


def _object(value: object, code: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise MinimizationError(code)
    return cast(Mapping[str, object], value)


def _bounded_text(value: object, code: str, *, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise MinimizationError(code)
    return value.strip()


def _fullname(value: object, *, expected_kind: str, code: str) -> str:
    text = _bounded_text(value, code, maximum=103)
    match = _FULLNAME.fullmatch(text)
    if match is None or f"t{match.group('kind')}" != expected_kind:
        raise MinimizationError(code)
    return text


def _optional_text(value: object, *, maximum: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > maximum:
        raise MinimizationError("text_field_invalid")
    return value


def _bounded_integer(value: object, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise MinimizationError("integer_field_invalid")
    if not minimum <= value <= 1_000_000_000:
        raise MinimizationError("integer_field_out_of_bounds")
    return value


def _unix_timestamp(value: object, code: str) -> datetime:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MinimizationError(code)
    if not 0 <= float(value) <= 4_102_444_800:
        raise MinimizationError(code)
    try:
        return datetime.fromtimestamp(float(value), tz=UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise MinimizationError(code) from exc


def _edited_timestamp(value: object, *, published_at: datetime) -> datetime:
    if value is False or value is None:
        return published_at
    edited_at = _unix_timestamp(value, "edited_at_invalid")
    if edited_at < published_at:
        raise MinimizationError("edited_before_published")
    return edited_at


def _symbols(values: frozenset[str]) -> frozenset[str]:
    if type(values) is not frozenset or any(type(value) is not str for value in values):
        raise MinimizationError("symbol_allowlist_invalid")
    normalized = frozenset(value.upper() for value in values)
    if not normalized or any(_SYMBOL.fullmatch(value) is None for value in normalized):
        raise MinimizationError("symbol_allowlist_invalid")
    return normalized


def _keyed_digest(key: bytes, *, purpose: str, value: str) -> str:
    message = f"community-attention-review:{purpose}\0{value}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()
