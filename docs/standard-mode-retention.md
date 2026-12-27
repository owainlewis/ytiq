# Interim standard mode: YouTube data

The hosted lineage previously stored rolling snapshots indefinitely and computed outlier, velocity and title-pattern metrics. The [Developer Policies](https://developers.google.com/youtube/terms/developer-policies) and [Analytics and Reporting amendment](https://developers.google.com/youtube/terms/derived-metrics-policy) require a scope review; no acceptance is recorded in this repository. That is not proof of a violation or absence of approval.

This candidate defaults to standard mode; it stops new history, disabled calculations (including the client-side like ratio), unofficial Shorts probes, and third-party transcript fetching pending a separate source review. Startup auto-refresh is paused; an explicit saved-video fetch does not collect the rest of its channel. It suppresses raw metadata at or beyond 30 days, including thumbnails, CSV and MCP paths. Board notes and identifiers survive, with a refresh-required placeholder. The dormant analytics implementation is retained only so its behavior remains reviewable; there is no operator switch to bypass the default. A documented accepted scope and separately reviewed changes would be needed before re-enabling any feature.

## Continuous maintenance (review-only candidate)

- Standard mode runs a local retention sweep before accepting requests at startup and hourly while running. It makes no API requests. A startup sweep failing to complete prevents serving traffic; runtime failures set `retention.healthy=false` in authenticated status. A 29-day threshold gives one day of scheduling margin before the 30-day policy limit.
- Unsaved expired API video rows are deleted. Saved video rows lose all external metadata, leaving only the minimal source identifiers required for the user-authored board membership. Expired untracked channels with no live video references are removed; user tracking and saved reference IDs survive without stale titles, statistics, timestamps or avatar URLs.
- Unapproved historical snapshots and external transcript storage are cleared; original board notes are not transcript cache records and are untouched. Local generated avatar files are expired by time or removed when their channel no longer has current metadata. Other files are not touched.
- A successful API lookup explicitly missing a requested video or channel clears its source metadata; a transport failure does not mark a failed refresh as successful. The absence of an older video from the latest-50 list is not deletion evidence. Saved older videos are refreshed only if specifically requested, otherwise their metadata expires.
- The standard-mode detail view links to YouTube instead of embedding the player until Made for Kids classification and associated tracking requirements have been verified. Current metadata remains browseable.

## Existing data and launch gate

No production operation is part of this change. On a disposable copy, run:

    uv run ytiq retention --db /absolute/path/to/copy.db

Dry run reports database counts without modifying rows or migrating the database. After reviewing scope, operator authorization and test results, the database-only scrub is available:

    uv run ytiq retention --db /absolute/path/to/copy.db --apply

The periodic application sweep additionally handles its configured cache directory. The explicit offline command never discovers or mutates an adjacent image directory. No current production database, key, or cloud replica is read or modified by development tests.

**Do not deploy automatically.** The current deployment lineage may scale to zero. Startup/hourly maintenance alone cannot meet retention while no instance is running. The candidate deploy script refuses to run until explicitly approved and an independent wake has been verified. It does not change the existing min=0, max=1 or CPU settings. Prefer an existing low-cost scheduler if available: configure an authenticated monitored hourly wake, verify the application reports a successful retention sweep across restart and scale-to-zero, and alert on missed runs before the one-day margin is exhausted. Alternatively explicitly approve and test an always-on compute configuration in a separate change, including its recurring cost. Verify deployment revision and the applicable approval scope. Review/test rollback and a recoverable migration on a disposable replica. Removing source data in SQLite is not a guarantee that free pages/WAL, historical Litestream/GCS generations, exported CSVs, logs or old image files are gone. Secure deletion is enabled for the sweep, but separately review the actual replica retention and cleanup plan with explicit operator authorization. Confirm permissible handling of saved source identifiers and the scope of aggregation and exports. Do not claim service compliance until these gates are met.

Current title and thumbnail are the latest observed packaging, not necessarily the version that earned historical views. Do not infer that a current title or thumbnail caused a video's performance. No additional competitor collection is warranted by that limitation.
