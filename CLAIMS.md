# Claim-to-code map

This map separates implemented prototype controls from operating details that
remain subject to Reddit's approval.

| Statement | Evidence and exact boundary |
| --- | --- |
| Content operations are GET-only | `transport.py` uses the documented application-only `client_credentials` token exchange and builds only `GET` calls to two listing paths. `test_transport.py` checks the exact methods, origins, and body. The token exchange itself is `POST`; application type and final granted scope remain pending Reddit confirmation. |
| Seven communities only | `policy.py` contains the immutable allowlist; `test_policy.py` and `test_minimize.py` reject other communities. |
| Responses are bound to their request | `minimize.py` checks the requested community, stream, source fullname type, and comment thread fullname. `test_minimize.py` and `test_collector.py` exercise mismatches and verify no state is written. |
| Per-transport pacing and rolling ceiling | `rate_limit.py` and `policy.py` require at least 3.2 seconds between calls and no more than 19 calls in 60 seconds. `test_rate_limit.py` uses a deterministic clock. This does not coordinate separate processes. |
| No intentional raw-text persistence | `models.py` defines the complete serialized record, `store.py` stores only that record, and `test_minimize.py` checks the exact schema and absence of invented text. Raw text still exists transiently in response and process memory. |
| Persistent records enforce a minimized schema | `models.py` validates lowercase keyed digests, object type, canonical tickers, numeric bounds, aware timestamp ordering, and a five-minute source-clock-skew ceiling for observations and tombstones. `test_policy.py` exercises those invariants. |
| Raw author names are not persisted | `minimize.py` creates a domain-separated HMAC value; serialization tests confirm the invented raw name is absent. The stable pseudonym remains linkable while the key is retained. |
| An accepted non-stale deletion purges the current row | `store.py` and `test_store.py` verify logical removal, a terminal content-free tombstone, blocked reingestion, and rejection of stale tombstones. This applies only when a fetched listing exposes the deletion marker. |
| Collection writes are atomic and monotonic | `collector.py` minimizes all fourteen bounded responses before calling `store.apply_batch`. `store.py` uses `BEGIN IMMEDIATE`, rejects stale observations/tombstones, and commits or rolls back the batch. Collector/store tests cover failed runs, stale ordering, in-batch tombstones, and two connections. |
| Persistent SQLite controls are effective or construction fails | `store.py` verifies `secure_delete=ON` and requires `journal_mode=DELETE` for on-disk paths. `test_store.py` checks both on a temporary persistent database. Nonpersistent `:memory:` stores use a memory journal. |
| The provided CLI/environment path fails closed by default | `config.py` requires the exact enable phrase and a nonempty approval reference; `test_policy.py` and `test_cli.py` exercise that path. `transport.py` and `collector.py` require an enabled `SourcePolicy`, but direct library callers can construct one. Both paths rely on an operator assertion rather than proof of approval. |
| Limits are not retried around | `transport.py` raises on redirects, 429, authentication, and malformed responses; it disables proxy discovery. `test_transport.py` verifies a single attempted listing call for error cases. |
| Tests contain no captured payloads | Tests construct invented records and response objects in source. No cassettes, databases, logs, screenshots, or downloaded fixtures are included. |
| No broker or redistribution component is included | The release tree contains only the collector, minimized store, configuration boundary, documentation, and synthetic tests. This is a source-tree scope statement, not a claim about private systems outside the repository. |

Still proposed rather than proven operationally:

- Reddit's classification and written approval of the own-account trading use.
- The permitted OAuth application type, credentials, and final granted scope.
- Complete edit/deletion discovery and an accepted reconciliation schedule.
- Single-instance deployment or a shared cross-process rate limiter.
- HMAC key rotation, record retention, encrypted storage, and backup deletion.
- Historical data or backfill.
- The owner-controlled deployment host and market-hours schedule.
- Any downstream aggregate-only or broker interface.
