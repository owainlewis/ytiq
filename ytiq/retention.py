"""Offline retention audit and explicit operator scrub. Never run automatically.

The saved reference IDs and user-authored boards/notes survive. Scrubbing only
removes expired metadata and unapproved derived data, in a single transaction.
Review cached avatars, external transcripts and backup copies independently.
"""
import sqlite3
from pathlib import Path

from ytiq.queries import fresh


def inspect(conn: sqlite3.Connection) -> dict:
    return {name: conn.execute(sql).fetchone()[0] for name, sql in {
        "expired_channels": f"SELECT COUNT(*) FROM channels WHERE NOT {fresh('refreshed_at')}",
        "expired_videos": f"SELECT COUNT(*) FROM videos WHERE NOT {fresh('fetched_at')}",
        "snapshots": "SELECT COUNT(*) FROM video_snapshots",
        "derived_channels": "SELECT COUNT(*) FROM channels WHERE median_views IS NOT NULL",
        "derived_videos": "SELECT COUNT(*) FROM videos WHERE outlier_score IS NOT NULL OR views_per_day IS NOT NULL",
    }.items()}


def scrub(conn: sqlite3.Connection) -> dict:
    with conn:
        before = inspect(conn)
        conn.execute("DELETE FROM video_snapshots")
        conn.execute("UPDATE videos SET outlier_score=NULL, views_per_day=NULL, is_short=0")
        conn.execute("UPDATE channels SET median_views=NULL")
        conn.execute(f"""UPDATE videos SET title='Refresh required', description=NULL,
          thumbnail_url=NULL, published_at='', duration_seconds=NULL, view_count=NULL,
          like_count=NULL, comment_count=NULL, fetched_at=NULL WHERE NOT {fresh('fetched_at')}""")
        conn.execute(f"""UPDATE channels SET title='Refresh required', handle=NULL, thumbnail_url=NULL,
          subscriber_count=NULL, video_count=NULL, view_count=NULL, uploads_playlist_id=NULL, refreshed_at=NULL
          WHERE NOT {fresh('refreshed_at')}""")
    return before


def run(path: Path, apply: bool = False) -> dict:
    if not path.is_file():
        raise FileNotFoundError(path)
    with sqlite3.connect(path.resolve().as_uri() + ("?mode=rw" if apply else "?mode=ro"), uri=True) as conn:
        return {"applied": apply, "counts": scrub(conn) if apply else inspect(conn)}
