# Security

## Credentials and errors

Do not commit OAuth client secrets, tokens, HMAC keys, Reddit usernames, broker
credentials, or captured API responses. Runtime values are read from the local
environment. Secret-bearing dataclass fields are excluded from their
representations, the status command prints no runtime configuration, and
application-defined errors use fixed messages rather than response bodies.

These controls reduce accidental disclosure; they are not a substitute for host
secret management, traceback review, or inspecting every proposed public
commit. The prototype includes no production credential-management system.

## Local storage

SQLite contains only minimized records and content-free tombstones. Persistent
store construction verifies `secure_delete=ON` and `journal_mode=DELETE` or
fails closed; nonpersistent `:memory:` test stores use a memory journal. The
database is not encrypted by this application. The prototype does not manage
filesystem snapshots, storage-device remnants, or backups and therefore cannot
promise physical purge from those copies.

## Reporting

Please use GitHub's private vulnerability-reporting feature for this repository
when available. Do not place credentials, tokens, real Reddit content, or
private account information in a public issue.

## Scope

This repository demonstrates a narrow proposed collector boundary. It does not
contain a broker client, trading strategy, scheduler, deployment service,
external processor, or redistribution interface. Security claims do not extend
to components outside this repository.
