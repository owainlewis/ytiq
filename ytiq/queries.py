"""Read queries shared by the HTTP API and the MCP server.

No FastAPI here: functions return None when a row is missing, and each
caller turns that into its own error.
"""

import json
import sqlite3

from ytiq import config

CHANNEL_SELECT = """
SELECT c.*,
  (SELECT COUNT(*) FROM videos v WHERE v.channel_id = c.id AND v.is_short = 0
     AND v.published_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-30 days')) AS videos_30d,
  (SELECT MAX(published_at) FROM videos v WHERE v.channel_id = c.id) AS last_upload,
  (SELECT MAX(outlier_score) FROM videos v WHERE v.channel_id = c.id AND v.is_short = 0
     AND v.published_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-90 days')) AS top_score_90d
FROM channels c
"""

VIDEO_SELECT = """
SELECT v.id, v.channel_id, v.title, v.thumbnail_url, v.published_at, v.duration_seconds, v.is_short,
       v.view_count, v.like_count, v.comment_count, v.outlier_score, v.views_per_day,
       c.title AS channel_title, c.thumbnail_url AS channel_thumbnail, c.handle AS channel_handle,
       c.median_views AS channel_median_views, c.subscriber_count AS channel_subscribers,
       (SELECT json_group_array(board_id) FROM board_items b WHERE b.video_id = v.id) AS board_ids
FROM videos v JOIN channels c ON c.id = v.channel_id
"""

def fresh(column: str, *, days: int | None = None) -> str:
    days = config.METADATA_RETENTION_DAYS if days is None else days
    return f"COALESCE(datetime({column}) > datetime('now', '-{days} days') AND datetime({column}) <= datetime('now'), 0)"


def channel_select() -> str:
    if config.ANALYTICS_APPROVED:
        return CHANNEL_SELECT
    fields = ", ".join(f"CASE WHEN {fresh('c.refreshed_at')} THEN c.{k} END AS {k}" for k in (
        "handle", "thumbnail_url", "subscriber_count", "video_count", "view_count", "uploads_playlist_id"
    ))
    return f"""SELECT c.id, c.tracked, c.added_at, c.refreshed_at,
        CASE WHEN {fresh('c.refreshed_at')} THEN c.title ELSE 'Refresh required' END AS title,
        {fields}, NULL AS median_views, NULL AS videos_30d, NULL AS last_upload, NULL AS top_score_90d,
        NOT {fresh('c.refreshed_at')} AS metadata_expired FROM channels c"""


def video_select() -> str:
    if config.ANALYTICS_APPROVED:
        return VIDEO_SELECT
    fields = ", ".join(f"CASE WHEN {fresh('v.fetched_at')} THEN v.{k} END AS {k}" for k in (
        "thumbnail_url", "duration_seconds", "view_count", "like_count", "comment_count"
    ))
    return f"""SELECT v.id, v.channel_id,
        CASE WHEN {fresh('v.fetched_at')} THEN v.title ELSE 'Refresh required' END AS title,
        CASE WHEN {fresh('v.fetched_at')} THEN v.published_at ELSE '' END AS published_at,
        {fields}, 0 AS is_short, NULL AS outlier_score, NULL AS views_per_day,
        CASE WHEN {fresh('c.refreshed_at')} THEN c.title ELSE 'Refresh required' END AS channel_title,
        CASE WHEN {fresh('c.refreshed_at')} THEN c.thumbnail_url END AS channel_thumbnail,
        CASE WHEN {fresh('c.refreshed_at')} THEN c.handle END AS channel_handle,
        NULL AS channel_median_views,
        CASE WHEN {fresh('c.refreshed_at')} THEN c.subscriber_count END AS channel_subscribers,
        (SELECT json_group_array(board_id) FROM board_items b WHERE b.video_id = v.id) AS board_ids,
        NOT {fresh('v.fetched_at')} AS metadata_expired
        FROM videos v JOIN channels c ON c.id = v.channel_id"""


SORTS = {
    "newest": "v.published_at DESC",
    "score": "v.outlier_score DESC NULLS LAST, v.view_count DESC",
    "views": "v.view_count DESC NULLS LAST",
    # Velocity relative to channel size, so small channels' breakouts surface too.
    "rising": "CAST(v.views_per_day AS REAL) / MAX(c.median_views, 1) DESC NULLS LAST",
}


def _video(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["board_ids"] = json.loads(d["board_ids"] or "[]")
    d["is_short"] = bool(d["is_short"])
    return d


def video_rows(conn, where: list[str], params: list, sort: str, limit: int, offset: int) -> list[dict]:
    if not config.ANALYTICS_APPROVED:
        where = [*where, fresh("v.fetched_at")]
        sort = sort if sort in ("newest", "views") else "newest"
    sql = video_select() + (" WHERE " + " AND ".join(where) if where else "")
    sql += f" ORDER BY {SORTS.get(sort, SORTS['newest'])} LIMIT ? OFFSET ?"
    return [_video(r) for r in conn.execute(sql, [*params, limit, offset])]


def video_filters(
    days: int | None,
    channel_id: str | None,
    shorts: bool,
    min_score: float | None,
    q: str | None,
    exclude_channel_id: str | None = None,
    max_score: float | None = None,
) -> tuple[list[str], list]:
    where, params = [] if channel_id else ["c.tracked = 1"], []
    if not shorts and config.ANALYTICS_APPROVED:
        where.append("v.is_short = 0")
    if days:
        where.append("v.published_at >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)")
        params.append(f"-{days} days")
    if channel_id:
        where.append("v.channel_id = ?")
        params.append(channel_id)
    elif exclude_channel_id:
        where.append("v.channel_id != ?")
        params.append(exclude_channel_id)
    if min_score is not None and config.ANALYTICS_APPROVED:
        where.append("v.outlier_score >= ?")
        params.append(min_score)
    if max_score is not None and config.ANALYTICS_APPROVED:
        where.append("v.outlier_score <= ?")
        params.append(max_score)
    if q:
        where.append("v.title LIKE ?")
        params.append(f"%{q}%")
    return where, params


def video_detail(conn: sqlite3.Connection, video_id: str) -> dict | None:
    description = "v.description" if config.ANALYTICS_APPROVED else f"CASE WHEN {fresh('v.fetched_at')} THEN v.description ELSE '' END"
    sql = video_select().replace("FROM videos v", f", {description} AS description FROM videos v", 1)
    where = " WHERE v.id = ?"
    if not config.ANALYTICS_APPROVED:
        where += f" AND ({fresh('v.fetched_at')} OR EXISTS (SELECT 1 FROM board_items WHERE video_id = v.id))"
    # Description is part of the same read as the rest of the metadata. A
    # concurrent retention sweep cannot remove the row between two lookups.
    row = conn.execute(sql + where, (video_id,)).fetchone()
    if row is None:
        return None
    video = _video(row)
    video["snapshots"] = [
        dict(r)
        for r in conn.execute(
            "SELECT taken_at, view_count FROM video_snapshots WHERE video_id = ? ORDER BY taken_at", (video_id,)
        )
    ] if config.ANALYTICS_APPROVED else []
    video["boards"] = [
        dict(r)
        for r in conn.execute(
            "SELECT b.id, b.name, i.note FROM board_items i JOIN boards b ON b.id = i.board_id WHERE i.video_id = ?",
            (video_id,),
        )
    ]
    return video


# --- Boards ------------------------------------------------------------------

def board_list(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        f"""SELECT b.*, COUNT(i.video_id) AS item_count,
             (SELECT json_group_array(thumbnail_url) FROM (
                SELECT v.thumbnail_url FROM board_items i2 JOIN videos v ON v.id = i2.video_id
                WHERE i2.board_id = b.id AND ({fresh("v.fetched_at") if not config.ANALYTICS_APPROVED else "1"}) ORDER BY i2.added_at DESC LIMIT 4)) AS covers
           FROM boards b LEFT JOIN board_items i ON i.board_id = b.id
           GROUP BY b.id ORDER BY b.name COLLATE NOCASE"""
    ).fetchall()
    return [{**dict(r), "covers": json.loads(r["covers"] or "[]")} for r in rows]


def board(conn: sqlite3.Connection, board_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM boards WHERE id = ?", (board_id,)).fetchone()
    return dict(row) if row else None


def board_items(conn: sqlite3.Connection, board_id: int) -> list[dict]:
    rows = conn.execute(
        video_select().replace("FROM videos v", ", i.note, i.added_at FROM videos v JOIN board_items i ON i.video_id = v.id")
        + " WHERE i.board_id = ? ORDER BY i.added_at DESC",
        (board_id,),
    ).fetchall()
    return [_video(r) for r in rows]
