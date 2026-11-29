"""Read queries shared by the HTTP API and the MCP server.

No FastAPI here: functions return None when a row is missing, and each
caller turns that into its own error.
"""

import json
import sqlite3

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
    sql = VIDEO_SELECT + (" WHERE " + " AND ".join(where) if where else "")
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
    if not shorts:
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
    if min_score is not None:
        where.append("v.outlier_score >= ?")
        params.append(min_score)
    if max_score is not None:
        where.append("v.outlier_score <= ?")
        params.append(max_score)
    if q:
        where.append("v.title LIKE ?")
        params.append(f"%{q}%")
    return where, params


def stored_analysis(conn: sqlite3.Connection, video_id: str) -> dict | None:
    row = conn.execute(
        "SELECT a.analysis, t.content IS NOT NULL AS has_transcript, a.model, a.created_at "
        "FROM video_analyses a LEFT JOIN video_transcripts t ON t.video_id = a.video_id WHERE a.video_id = ?",
        (video_id,),
    ).fetchone()
    if not row:
        return None
    return {**json.loads(row["analysis"]), "has_transcript": bool(row["has_transcript"]), "model": row["model"], "created_at": row["created_at"]}


def video_detail(conn: sqlite3.Connection, video_id: str) -> dict | None:
    rows = video_rows(conn, ["v.id = ?"], [video_id], "newest", 1, 0)
    if not rows:
        return None
    video = rows[0]
    video["description"] = conn.execute("SELECT description FROM videos WHERE id = ?", (video_id,)).fetchone()[0]
    video["snapshots"] = [
        dict(r)
        for r in conn.execute(
            "SELECT taken_at, view_count FROM video_snapshots WHERE video_id = ? ORDER BY taken_at", (video_id,)
        )
    ]
    video["boards"] = [
        dict(r)
        for r in conn.execute(
            "SELECT b.id, b.name, i.note FROM board_items i JOIN boards b ON b.id = i.board_id WHERE i.video_id = ?",
            (video_id,),
        )
    ]
    video["analysis"] = stored_analysis(conn, video_id)
    return video


# --- Boards ------------------------------------------------------------------

def board_list(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT b.*, COUNT(i.video_id) AS item_count,
             (SELECT json_group_array(thumbnail_url) FROM (
                SELECT v.thumbnail_url FROM board_items i2 JOIN videos v ON v.id = i2.video_id
                WHERE i2.board_id = b.id ORDER BY i2.added_at DESC LIMIT 4)) AS covers
           FROM boards b LEFT JOIN board_items i ON i.board_id = b.id
           GROUP BY b.id ORDER BY b.name COLLATE NOCASE"""
    ).fetchall()
    return [{**dict(r), "covers": json.loads(r["covers"] or "[]")} for r in rows]


def board(conn: sqlite3.Connection, board_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM boards WHERE id = ?", (board_id,)).fetchone()
    return dict(row) if row else None


def board_items(conn: sqlite3.Connection, board_id: int) -> list[dict]:
    rows = conn.execute(
        VIDEO_SELECT.replace("FROM videos v", ", i.note, i.added_at FROM videos v JOIN board_items i ON i.video_id = v.id")
        + " WHERE i.board_id = ? ORDER BY i.added_at DESC",
        (board_id,),
    ).fetchall()
    return [_video(r) for r in rows]
