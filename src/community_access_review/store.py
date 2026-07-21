"""Atomic minimized-current-state store with monotonic deletion handling."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

from community_access_review.models import (
    DeletionTombstone,
    MinimizedObservation,
    MinimizedRecord,
    utc_text,
)


class ApplyOutcome(StrEnum):
    OBSERVATION_APPLIED = "observation_applied"
    TOMBSTONE_APPLIED = "tombstone_applied"
    STALE_OBSERVATION_IGNORED = "stale_observation_ignored"
    STALE_TOMBSTONE_IGNORED = "stale_tombstone_ignored"
    OBSERVATION_BLOCKED_BY_DELETION = "observation_blocked_by_deletion"


@dataclass(frozen=True, slots=True)
class BatchApplyResult:
    outcomes: tuple[ApplyOutcome, ...]

    def count(self, outcome: ApplyOutcome) -> int:
        return self.outcomes.count(outcome)


@dataclass(frozen=True, slots=True)
class StorageControls:
    secure_delete_enabled: bool
    journal_mode: str


class MinimizedStore:
    """Persist no source text, author names, permalinks, or credentials."""

    def __init__(self, path: Path | str) -> None:
        database_path = str(path)
        self._connection = sqlite3.connect(
            database_path,
            timeout=5.0,
            isolation_level=None,
        )
        self._connection.execute("PRAGMA busy_timeout = 5000")
        self._connection.execute("PRAGMA foreign_keys = ON")
        secure_delete = self._connection.execute("PRAGMA secure_delete = ON").fetchone()
        journal_mode = self._connection.execute("PRAGMA journal_mode = DELETE").fetchone()
        secure_delete_enabled = secure_delete is not None and secure_delete[0] == 1
        selected_journal = "" if journal_mode is None else str(journal_mode[0]).lower()
        if not secure_delete_enabled:
            self._connection.close()
            raise RuntimeError("sqlite_secure_delete_not_enabled")
        if database_path != ":memory:" and selected_journal != "delete":
            self._connection.close()
            raise RuntimeError("sqlite_rollback_journal_not_enabled")
        self.storage_controls = StorageControls(
            secure_delete_enabled=secure_delete_enabled,
            journal_mode=selected_journal,
        )
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS current_observations (
                source_key TEXT PRIMARY KEY
                    CHECK(length(source_key) = 64)
                    CHECK(source_key NOT GLOB '*[^0-9a-f]*'),
                updated_at TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                record_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS deletion_tombstones (
                source_key TEXT PRIMARY KEY
                    CHECK(length(source_key) = 64)
                    CHECK(source_key NOT GLOB '*[^0-9a-f]*'),
                last_source_timestamp TEXT NOT NULL,
                observed_at TEXT NOT NULL
            );
            """
        )

    def apply(self, record: MinimizedRecord) -> ApplyOutcome:
        """Atomically apply one validated record."""

        return self.apply_batch((record,)).outcomes[0]

    def apply_batch(self, records: Iterable[MinimizedRecord]) -> BatchApplyResult:
        """Apply a whole collection run atomically and in caller order."""

        batch = tuple(records)
        if not batch:
            return BatchApplyResult(outcomes=())
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            outcomes = tuple(self._apply_in_transaction(record) for record in batch)
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise
        return BatchApplyResult(outcomes=outcomes)

    def _apply_in_transaction(self, record: MinimizedRecord) -> ApplyOutcome:
        if isinstance(record, DeletionTombstone):
            return self._apply_tombstone(record)
        if isinstance(record, MinimizedObservation):
            return self._apply_observation(record)
        raise TypeError("unsupported_minimized_record")

    def _apply_observation(self, record: MinimizedObservation) -> ApplyOutcome:
        blocked = self._connection.execute(
            "SELECT 1 FROM deletion_tombstones WHERE source_key = ?",
            (record.source_key,),
        ).fetchone()
        if blocked is not None:
            return ApplyOutcome.OBSERVATION_BLOCKED_BY_DELETION

        updated_at = utc_text(record.updated_at)
        observed_at = utc_text(record.observed_at)
        current = self._connection.execute(
            """
            SELECT updated_at, observed_at
            FROM current_observations
            WHERE source_key = ?
            """,
            (record.source_key,),
        ).fetchone()
        if current is not None and (updated_at, observed_at) < (
            cast(str, current[0]),
            cast(str, current[1]),
        ):
            return ApplyOutcome.STALE_OBSERVATION_IGNORED

        serialized = json.dumps(
            record.to_record(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        self._connection.execute(
            """
            INSERT INTO current_observations(
                source_key, updated_at, observed_at, record_json
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(source_key) DO UPDATE SET
                updated_at = excluded.updated_at,
                observed_at = excluded.observed_at,
                record_json = excluded.record_json
            """,
            (record.source_key, updated_at, observed_at, serialized),
        )
        return ApplyOutcome.OBSERVATION_APPLIED

    def _apply_tombstone(self, record: DeletionTombstone) -> ApplyOutcome:
        last_source_timestamp = utc_text(record.last_source_timestamp)
        observed_at = utc_text(record.observed_at)
        existing_tombstone = self._connection.execute(
            """
            SELECT last_source_timestamp, observed_at
            FROM deletion_tombstones
            WHERE source_key = ?
            """,
            (record.source_key,),
        ).fetchone()
        if existing_tombstone is not None and (observed_at, last_source_timestamp) <= (
            cast(str, existing_tombstone[1]),
            cast(str, existing_tombstone[0]),
        ):
            return ApplyOutcome.STALE_TOMBSTONE_IGNORED

        current = self._connection.execute(
            """
            SELECT updated_at, observed_at
            FROM current_observations
            WHERE source_key = ?
            """,
            (record.source_key,),
        ).fetchone()
        if current is not None and (observed_at, last_source_timestamp) < (
            cast(str, current[1]),
            cast(str, current[0]),
        ):
            return ApplyOutcome.STALE_TOMBSTONE_IGNORED

        self._connection.execute(
            "DELETE FROM current_observations WHERE source_key = ?",
            (record.source_key,),
        )
        self._connection.execute(
            """
            INSERT INTO deletion_tombstones(
                source_key, last_source_timestamp, observed_at
            ) VALUES (?, ?, ?)
            ON CONFLICT(source_key) DO UPDATE SET
                last_source_timestamp = excluded.last_source_timestamp,
                observed_at = excluded.observed_at
            """,
            (record.source_key, last_source_timestamp, observed_at),
        )
        return ApplyOutcome.TOMBSTONE_APPLIED

    def current_records(self) -> tuple[Mapping[str, object], ...]:
        rows = self._connection.execute(
            "SELECT record_json FROM current_observations ORDER BY source_key"
        ).fetchall()
        return tuple(cast(Mapping[str, object], json.loads(row[0])) for row in rows)

    def tombstones(self) -> tuple[Mapping[str, str], ...]:
        rows = self._connection.execute(
            """
            SELECT source_key, last_source_timestamp, observed_at
            FROM deletion_tombstones
            ORDER BY source_key
            """
        ).fetchall()
        return tuple(
            {
                "source_key": cast(str, source_key),
                "last_source_timestamp": cast(str, last_source_timestamp),
                "observed_at": cast(str, observed_at),
            }
            for source_key, last_source_timestamp, observed_at in rows
        )

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> MinimizedStore:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()
