# Interim standard mode: YouTube data

The hosted lineage previously stored rolling snapshots indefinitely and computed outlier, velocity and title-pattern metrics. The [Developer Policies](https://developers.google.com/youtube/terms/developer-policies) and [Analytics and Reporting amendment](https://developers.google.com/youtube/terms/derived-metrics-policy) require a scope review; no acceptance is recorded in this repository. That is not proof of a violation or absence of approval.

This candidate defaults to standard mode; it stops new history, disabled calculations (including the client-side like ratio), unofficial Shorts probes, and third-party transcript fetching pending a separate source review. Startup auto-refresh is paused; an explicit saved-video fetch does not collect the rest of its channel. It suppresses raw metadata at or beyond 30 days, including thumbnails, CSV and MCP paths. Board notes and identifiers survive, with a refresh-required placeholder. The dormant analytics implementation is retained only so its behavior remains reviewable; there is no operator switch to bypass the default. A documented accepted scope and separately reviewed changes would be needed before re-enabling any feature.

## Existing data and launch gate

No production operation is part of this change. On a disposable copy, run:

    uv run ytiq retention --db /absolute/path/to/copy.db

Dry-run reports counts without modifying rows or migrating a database. Only after reviewing scope, operator authorization and test results, an explicit scrub is available:

    uv run ytiq retention --db /absolute/path/to/copy.db --apply

This removes history/derived values in a transaction and clears expired metadata columns, keeping user-authored notes, board membership, and minimal saved reference identifiers. It is not a complete deletion guarantee: SQLite free pages/WAL, backups, local image caches, logs and third-party transcript provenance/storage require separately reviewed handling. Confirm the permissible treatment of saved reference identifiers, API data aggregation and exports; review cache and backup retention and implement an appropriate recurring refresh/deletion process before resuming API collection. Test on a copy and reconcile the actual deployed revision, not just the source repository. Until these gates are resolved do not represent the deployment as compliant.

Current title and thumbnail are the latest observed packaging, not necessarily the version that earned historical views. Do not infer that a current title or thumbnail caused a video's performance. No additional competitor collection is warranted by that limitation.
