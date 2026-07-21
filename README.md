# Market attention research

This repository contains an inactive prototype of the Reddit-facing collector
for a private, single-user investment-analysis project. It is prepared so Reddit
can inspect the requested access scope and the controls around it.

The repository contains no OAuth credentials, captured Reddit payloads, broker
code, or real trading records. The provided CLI/environment path fails closed
unless an operator supplies the exact enable phrase, locally held credentials,
and a written-approval reference. Direct library construction still relies on
the caller's operator assertion. Neither path can verify that Reddit granted
approval.

## Requested use

If Reddit approves the request, the prototype would read new posts and comments
from seven public investing communities:

- `r/wallstreetbets`
- `r/stocks`
- `r/investing`
- `r/StockMarket`
- `r/TheRaceTo10Million`
- `r/Stocks_Picks`
- `r/TheRaceTo1Million`

Requested collection access does not give every mention positive trading
meaning. In the proposed downstream research, `r/TheRaceTo1Million` and
`r/TheRaceTo10Million` would begin as secondary sources, while
`r/Stocks_Picks` would begin as manipulation-watch evidence with zero positive
downstream trading weight. None of those three sources could independently
qualify a candidate.
That downstream weighting and gating is not implemented in this repository and
would be frozen separately before research begins.

The prototype currently implements an application-only `client_credentials`
token exchange. Reddit content operations are limited to `GET` requests for the
two fixed listing resources. Reddit is asked to confirm the OAuth application
type, authentication flow, and final granted scope.

Response text would be processed locally to identify mentions from an
owner-supplied ticker allowlist. The SQLite record contains keyed pseudonyms,
object type, timestamps, resolved tickers, and engagement observations. It does
not contain raw post/comment text, raw author names, source URLs, or permalinks.

A separate private component may later derive ticker-level aggregates and may
automatically place trades in the owner's own brokerage account. No aggregation
or broker interface is implemented in this repository. There are no clients,
subscribers, managed accounts, ads, or data sales. Reddit is being asked to
classify and authorize this proposed use; this repository does not claim that
approval has been granted.

## Implemented and tested here

- The community allowlist and the `new`/`comments` listing paths are fixed in
  code. Search, `r/all`, RSS, HTML scraping, browser automation, proxy routing,
  posting, voting, messaging, and moderation operations are absent.
- Within one transport instance, requests are spaced by at least 3.2 seconds and
  limited to 19 in a rolling 60-second window. Cross-process coordination is not
  implemented, so production operation must be single-instance unless a shared
  limiter is added and reviewed.
- HTTP 429, authentication, redirect, malformed-response, and policy errors stop
  the bounded run. The client does not retry, rotate identities, follow
  redirects, or use environment/system proxies.
- Each item must match the requested community, stream, and Reddit fullname
  type. Caller-owned keys, symbols, and timestamps are validated before the
  first request.
- Raw text exists transiently in HTTP response bytes, decoded response objects,
  and processing memory. Application code does not intentionally log it or
  write it to SQLite. This is logical non-persistence, not secure memory erasure.
- Raw author names are converted locally to deterministic keyed pseudonyms.
  Those values remain linkable across current records while the same HMAC key is
  retained; they are not anonymous.
- If a fetched listing exposes a non-stale edit, its current minimized row is
  replaced. An accepted non-stale deletion marker removes that row and creates a
  terminal content-free tombstone; a stale tombstone cannot purge newer state.
  This is not a claim of complete deletion discovery.
- Stale observations cannot overwrite newer state. All fourteen bounded source
  responses are minimized before one atomic database batch, so a failed source
  run does not leave a partially stored run.
- Persistent SQLite stores fail closed unless `secure_delete=ON` is effective
  and rollback-journal mode is `DELETE`. Nonpersistent `:memory:` test stores use
  SQLite's memory journal. These controls cannot erase copies in filesystem
  snapshots, host backups, or already exported data.
- The status command and all automated tests are offline. Tests use only
  invented data; two storage tests write temporary synthetic SQLite databases
  that are removed when the tests end.

The evidence for these statements is mapped in [CLAIMS.md](CLAIMS.md).

## Deliberately pending before operation

This prototype does not include a scheduler or deployment configuration. It
will remain inactive while the following are unresolved:

- Reddit's classification, written approval, OAuth application type, and final
  scope;
- an approved edit/deletion reconciliation method and service level;
- a single-instance deployment or shared cross-process rate limiter;
- retention periods and HMAC key rotation;
- host, storage-encryption, snapshot, and backup-deletion controls; and
- any downstream aggregate-only interface.

An intended post-approval deployment would run on one owner-controlled host,
during regular U.S. market hours, and within any stricter rate, retention,
deletion, or attribution requirements in Reddit's response. Those operating
details are proposals, not controls demonstrated by this repository.

## Local review

Python 3.12 or later is required. The package has no runtime dependencies:

```text
python -m pip install --no-build-isolation -e .
python -m unittest discover -s tests -v
python -m community_access_review.cli status
```

The live `run-once` command also requires `--confirm-approved-use` and all of:

- `REDDIT_API_LIVE_ENABLED=I_HAVE_WRITTEN_APPROVAL`
- `REDDIT_APPROVAL_REFERENCE`
- `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, and a descriptive
  `REDDIT_USER_AGENT`
- `REDDIT_AUTHOR_HMAC_KEY_HEX` and an owner-supplied ticker file

No secrets belong in this repository.

## Data handling and policy

See [DATA_HANDLING.md](DATA_HANDLING.md) for the field-level lifecycle and
[SECURITY.md](SECURITY.md) for credential and storage limitations.

Use remains subject to Reddit's approval and applicable terms, including the
[Responsible Builder Policy](https://support.reddithelp.com/hc/en-us/articles/42728983564564-Responsible-Builder-Policy),
[Developer Terms](https://redditinc.com/policies/developer-terms), and
[Data API Terms](https://redditinc.com/policies/data-api-terms).

This project is not sponsored, endorsed, or approved by Reddit. Its neutral app
name is “Market attention research.” Reddit is referenced only to identify the
platform for which access is requested. The MIT license covers original code in
this repository only; it grants no rights to Reddit content, APIs, data, or
trademarks, or to any broker or market-data service.
