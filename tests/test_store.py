from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from community_access_review.models import (
    DeletionTombstone,
    MinimizedObservation,
    MinimizedRecord,
)
from community_access_review.store import ApplyOutcome, MinimizedStore

NOW = datetime(2026, 1, 2, 15, 30, tzinfo=UTC)


class MinimizedStoreTests(unittest.TestCase):
    def test_edit_replaces_current_record(self) -> None:
        with MinimizedStore(":memory:") as store:
            self.assertEqual(
                store.apply(_observation("4" * 64)),
                ApplyOutcome.OBSERVATION_APPLIED,
            )
            self.assertEqual(
                store.apply(_observation("5" * 64, observed_at=NOW + timedelta(minutes=1))),
                ApplyOutcome.OBSERVATION_APPLIED,
            )
            records = store.current_records()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["revision_key"], "5" * 64)

    def test_stale_observation_cannot_replace_newer_current_state(self) -> None:
        with MinimizedStore(":memory:") as store:
            newer = _observation(
                "5" * 64,
                updated_at=NOW,
                observed_at=NOW,
            )
            older = _observation(
                "4" * 64,
                updated_at=NOW - timedelta(minutes=2),
                observed_at=NOW - timedelta(minutes=1),
            )
            self.assertEqual(store.apply(newer), ApplyOutcome.OBSERVATION_APPLIED)
            self.assertEqual(
                store.apply(older),
                ApplyOutcome.STALE_OBSERVATION_IGNORED,
            )
            self.assertEqual(store.current_records()[0]["revision_key"], "5" * 64)

    def test_deletion_purges_record_and_blocks_reingestion(self) -> None:
        with MinimizedStore(":memory:") as store:
            observation = _observation("4" * 64)
            tombstone = _tombstone(observed_at=NOW + timedelta(minutes=1))
            self.assertEqual(store.apply(observation), ApplyOutcome.OBSERVATION_APPLIED)
            self.assertEqual(store.apply(tombstone), ApplyOutcome.TOMBSTONE_APPLIED)
            self.assertEqual(store.current_records(), ())
            self.assertEqual(
                set(store.tombstones()[0]),
                {"source_key", "last_source_timestamp", "observed_at"},
            )
            self.assertEqual(
                store.apply(
                    _observation(
                        "5" * 64,
                        updated_at=NOW + timedelta(minutes=2),
                        observed_at=NOW + timedelta(minutes=2),
                    )
                ),
                ApplyOutcome.OBSERVATION_BLOCKED_BY_DELETION,
            )

    def test_stale_tombstone_does_not_purge_newer_observation(self) -> None:
        with MinimizedStore(":memory:") as store:
            current = _observation("5" * 64, updated_at=NOW, observed_at=NOW)
            stale = _tombstone(
                last_source_timestamp=NOW - timedelta(minutes=2),
                observed_at=NOW - timedelta(minutes=1),
            )
            store.apply(current)
            self.assertEqual(
                store.apply(stale),
                ApplyOutcome.STALE_TOMBSTONE_IGNORED,
            )
            self.assertEqual(len(store.current_records()), 1)
            self.assertEqual(store.tombstones(), ())

    def test_batch_is_atomic_and_tombstone_blocks_later_batch_record(self) -> None:
        with MinimizedStore(":memory:") as store:
            observation = _observation("4" * 64)
            result = store.apply_batch(
                (
                    observation,
                    _tombstone(observed_at=NOW + timedelta(minutes=1)),
                    _observation(
                        "5" * 64,
                        updated_at=NOW + timedelta(minutes=2),
                        observed_at=NOW + timedelta(minutes=2),
                    ),
                )
            )
            self.assertEqual(
                result.outcomes,
                (
                    ApplyOutcome.OBSERVATION_APPLIED,
                    ApplyOutcome.TOMBSTONE_APPLIED,
                    ApplyOutcome.OBSERVATION_BLOCKED_BY_DELETION,
                ),
            )
            self.assertEqual(store.current_records(), ())

            with self.assertRaisesRegex(TypeError, "unsupported_minimized_record"):
                store.apply_batch(
                    (
                        _observation(
                            "6" * 64,
                            source_key="f" * 64,
                            observed_at=NOW + timedelta(minutes=3),
                        ),
                        cast(MinimizedRecord, object()),
                    )
                )
            self.assertFalse(
                any(record["source_key"] == "f" * 64 for record in store.current_records())
            )

    def test_two_connections_observe_terminal_tombstone(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.sqlite3"
            with MinimizedStore(path) as first, MinimizedStore(path) as second:
                first.apply(_observation("4" * 64))
                second.apply(_tombstone(observed_at=NOW + timedelta(minutes=1)))
                self.assertEqual(
                    first.apply(
                        _observation(
                            "5" * 64,
                            updated_at=NOW + timedelta(minutes=2),
                            observed_at=NOW + timedelta(minutes=2),
                        )
                    ),
                    ApplyOutcome.OBSERVATION_BLOCKED_BY_DELETION,
                )

    def test_disk_controls_and_minimized_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.sqlite3"
            with MinimizedStore(path) as store:
                self.assertTrue(store.storage_controls.secure_delete_enabled)
                self.assertEqual(store.storage_controls.journal_mode, "delete")
                store.apply(_observation("4" * 64))
            payload = path.read_bytes()
            self.assertNotIn(b"SyntheticAuthor001", payload)
            self.assertNotIn(b"invented body", payload)


def _observation(
    revision_key: str,
    *,
    source_key: str = "1" * 64,
    updated_at: datetime = NOW,
    observed_at: datetime = NOW,
) -> MinimizedObservation:
    return MinimizedObservation(
        source_key=source_key,
        thread_key="2" * 64,
        object_type="post",
        channel_key="3" * 64,
        revision_key=revision_key,
        published_at=NOW - timedelta(hours=1),
        updated_at=updated_at,
        observed_at=observed_at,
        author_key="a" * 64,
        tickers=("ZZQQ",),
        score=3,
        comment_count=2,
    )


def _tombstone(
    *,
    last_source_timestamp: datetime = NOW,
    observed_at: datetime = NOW,
) -> DeletionTombstone:
    return DeletionTombstone(
        source_key="1" * 64,
        last_source_timestamp=last_source_timestamp,
        observed_at=observed_at,
    )


if __name__ == "__main__":
    unittest.main()
