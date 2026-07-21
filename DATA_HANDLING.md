# Proposed data handling

This document describes the inactive configuration prepared for review. It is
not an assertion that Reddit has approved the use or that collection has begun.

## Data flow

1. After approval, one OAuth client would issue bounded `GET` requests for new
   posts and comments in the seven named communities.
2. Response bytes, decoded fields, text, and author names would exist briefly in
   process memory.
3. Local code would resolve allowlisted ticker symbols and create keyed
   pseudonyms for identifiers, revision state, and authors.
4. Application code would not intentionally log raw text or names or write them
   to SQLite. Python and the operating system do not provide secure memory
   erasure guarantees.
5. SQLite would retain only the current minimized record for each source object.
6. If a fetched listing exposes an accepted non-stale deletion marker, that
   current record would be removed and a terminal content-free tombstone would
   prevent reingestion; stale tombstones would be ignored.
7. A separate private component may later derive ticker-level aggregates. No
   export or downstream interface exists in this repository.

## Field inventory

| Input or derived value | Persistent handling | Purpose and limitation |
| --- | --- | --- |
| Post/comment text | Not intentionally logged or written to SQLite | Local ticker extraction; transient in response and process memory |
| Raw author name | Not persisted | Creation of a keyed author pseudonym |
| Author pseudonym | Current minimized record only | Intended unique-author aggregation; linkable while the same key exists |
| Source and thread identifiers | Domain-separated keyed HMAC values | Current-state identity and reconciliation |
| Subreddit name | Domain-separated keyed HMAC channel value | Community breadth within the fixed allowlist |
| Object type | Stored as `post` or `comment` | Interpret the minimized record |
| Revision state | Keyed HMAC over source, timestamp, and normalized text | Detect and replace a changed current record without retaining text |
| Publication/edit/observation times | Stored | Point-in-time aggregation and audit |
| Score and comment count | Stored | Aggregate attention measures |
| Resolved allowlisted tickers | Stored | Proposed ticker-level aggregation |
| Permalink/source URL | Ignored and not persisted | No downstream need |
| OAuth credentials and access token | Local environment and process memory only | Proposed authentication, subject to Reddit's approval |

The keyed values are pseudonyms, not anonymization. They are deterministic and
therefore linkable across records created with the same HMAC key. The prototype
does not yet define key rotation or retention periods; it will not operate until
those details are reviewed.

The SQLite schema has no columns for post text, comment text, author names,
permalinks, source URLs, access tokens, refresh tokens, or OAuth client secrets.

## Edits and deletions

If an item reappears in a fetched listing with a non-stale edit, the newly
minimized row replaces its earlier current row. A stale observation is ignored.
Superseded raw text was never written to this store.

If an item appears with a non-stale deletion marker, the current row—including
its author pseudonym and tickers—is deleted. The accepted tombstone is terminal
and blocks later reingestion. A stale tombstone is ignored and cannot purge newer
state. The tombstone contains only a keyed source value, the last source
timestamp observed on the item, and the time the deletion marker was observed.
The last source timestamp is not represented as the deletion time. If Reddit
requires removal of the tombstone as well, the implementation will change
before operation.

Ordinary top-100 listings may not reveal every later edit or deletion. No claim
of complete reconciliation is made. Collection will remain disabled until
Reddit accepts a permitted reconciliation method and service level.

Persistent SQLite construction fails closed unless `secure_delete=ON` is
effective and rollback-journal mode reports `DELETE`. Nonpersistent `:memory:`
test stores use SQLite's memory journal. The application cannot guarantee
physical erasure from storage-device remnants, filesystem snapshots, host
backups, or copies outside the database. No backup lifecycle or
encrypted-at-rest deployment is included here.

## Explicitly excluded uses

The configuration prepared for review does not:

- post, comment, vote, message, subscribe, moderate, or modify Reddit;
- scrape Reddit HTML, consume RSS as a substitute for approval, use browser
  automation, or route through proxies;
- retrieve user histories or construct individual behavioral profiles;
- attempt to reverse pseudonymous values or join them to outside identities;
- train or fine-tune a model or create retained embeddings;
- send Reddit content to an external analytics or AI processor;
- sell, sublicense, redistribute, or publicly display Reddit data; or
- send Reddit text or user-level fields to a broker.

Any material expansion—additional communities, users, retained fields, external
processing, model training, redistribution, or a different commercial use—would
require review before deployment.
