"""Standard-mode retention, with an offline read-only audit for operators.

Source metadata lives at most 29 days (a one-day margin for maintenance).
Only user-authored boards and the minimal identifiers they reference survive;
explicitly tracked channels retain their reference ID and tracked flag.
"""
import re
import sqlite3
import time
from pathlib import Path

from ytiq import config, db
from ytiq.queries import fresh

# Cloud Run must be kept awake or an independent scheduled maintenance job must
# execute this policy before the 30-day limit. Backups and WAL require separate review.
EXPIRY_DAYS = config.METADATA_RETENTION_DAYS - 1
INTERVAL_SECONDS = 3600
AVATAR_NAME = re.compile(r"UC[A-Za-z0-9_-]{22}\.(?:jpg|tmp)")


def expires(column: str) -> str:
    return f"NOT {fresh(column, days=EXPIRY_DAYS)}"


VIDEO_CLEAR = """title='Refresh required', description=NULL, thumbnail_url=NULL,
    published_at='', duration_seconds=NULL, is_short=0, view_count=NULL,
    like_count=NULL, comment_count=NULL, outlier_score=NULL, views_per_day=NULL,
    fetched_at=NULL"""
CHANNEL_CLEAR = """title='Refresh required', handle=NULL, thumbnail_url=NULL,
    subscriber_count=NULL, video_count=NULL, view_count=NULL,
    uploads_playlist_id=NULL, median_views=NULL, refreshed_at=NULL"""


def inspect(conn: sqlite3.Connection) -> dict:
    return {name: conn.execute(sql).fetchone()[0] for name, sql in {
        "expired_channels": f"SELECT COUNT(*) FROM channels WHERE {expires('refreshed_at')} AND refreshed_at IS NOT NULL",
        "expired_videos": f"SELECT COUNT(*) FROM videos WHERE {expires('fetched_at')} AND fetched_at IS NOT NULL",
        "snapshots": "SELECT COUNT(*) FROM video_snapshots",
        "transcripts": "SELECT COUNT(*) FROM video_transcripts",
        "derived_channels": "SELECT COUNT(*) FROM channels WHERE median_views IS NOT NULL",
        "derived_videos": "SELECT COUNT(*) FROM videos WHERE outlier_score IS NOT NULL OR views_per_day IS NOT NULL OR is_short != 0",
    }.items()}


def forget_videos(conn: sqlite3.Connection, predicate: str, params: tuple = ()) -> None:
    """Clear a trusted SQL predicate's source rows without losing authored notes."""
    conn.execute(f"DELETE FROM video_transcripts WHERE video_id IN (SELECT id FROM videos WHERE {predicate})", params)
    conn.execute(f"DELETE FROM video_snapshots WHERE video_id IN (SELECT id FROM videos WHERE {predicate})", params)
    conn.execute(f"""DELETE FROM videos WHERE ({predicate})
        AND NOT EXISTS (SELECT 1 FROM board_items WHERE video_id=videos.id)""", params)
    conn.execute(f"""UPDATE videos SET {VIDEO_CLEAR}
        WHERE ({predicate}) AND (fetched_at IS NOT NULL OR title != 'Refresh required' OR published_at != ''
        OR description IS NOT NULL OR thumbnail_url IS NOT NULL OR duration_seconds IS NOT NULL
        OR view_count IS NOT NULL OR like_count IS NOT NULL OR comment_count IS NOT NULL
        OR outlier_score IS NOT NULL OR views_per_day IS NOT NULL OR is_short != 0)""", params)


def forget_channel(conn: sqlite3.Connection, channel_id: str) -> None:
    """An explicit source lookup confirmed the channel is unavailable."""
    forget_videos(conn, "channel_id=?", (channel_id,))
    conn.execute(f"UPDATE channels SET {CHANNEL_CLEAR} WHERE id=?", (channel_id,))


def scrub(conn: sqlite3.Connection) -> dict:
    # Prevent deleted SQLite content surviving in newly written free pages.
    # The WAL and replicated historical backups still need operator cleanup.
    conn.execute("PRAGMA secure_delete=ON")
    with conn:
        before = inspect(conn)
        conn.execute("DELETE FROM video_snapshots")
        # Unreviewed external transcript data is not authored editorial notes.
        conn.execute("DELETE FROM video_transcripts")
        conn.execute("UPDATE videos SET outlier_score=NULL, views_per_day=NULL, is_short=0 WHERE outlier_score IS NOT NULL OR views_per_day IS NOT NULL OR is_short != 0")
        conn.execute("UPDATE channels SET median_views=NULL WHERE median_views IS NOT NULL")
        # Unsaved source records are deleted. Saved video rows become reference
        # placeholders. Existence checks keep foreign-key cascades from touching notes.
        forget_videos(conn, expires("fetched_at"))
        conn.execute(f"""DELETE FROM channels WHERE {expires('refreshed_at')} AND tracked=0
          AND NOT EXISTS (SELECT 1 FROM videos WHERE channel_id=channels.id)
          AND id NOT IN (SELECT value FROM settings WHERE name='my_channel_id')""")
        conn.execute(f"""UPDATE channels SET {CHANNEL_CLEAR} WHERE {expires('refreshed_at')}
          AND (refreshed_at IS NOT NULL OR title != 'Refresh required' OR handle IS NOT NULL
          OR thumbnail_url IS NOT NULL OR subscriber_count IS NOT NULL OR video_count IS NOT NULL
          OR view_count IS NOT NULL OR uploads_playlist_id IS NOT NULL OR median_views IS NOT NULL)""")
    return before


def expire_avatars(conn: sqlite3.Connection, directory: Path) -> int:
    """Remove only generated YouTube cache filenames, never other user files."""
    if not directory.is_dir():
        return 0
    current = {r[0] for r in conn.execute(f"SELECT id FROM channels WHERE {fresh('refreshed_at', days=EXPIRY_DAYS)}")}
    now = time.time()
    cutoff = now - EXPIRY_DAYS * 86400
    removed = 0
    for p in directory.iterdir():
        if not AVATAR_NAME.fullmatch(p.name) or not p.is_file() or p.is_symlink():
            continue
        try:
            # A temp file can be in flight; only remove a stale one.
            mtime = p.stat().st_mtime
            if mtime <= cutoff or mtime > now + 60 or (p.suffix == ".jpg" and p.stem not in current):
                p.unlink()
                removed += 1
        except FileNotFoundError:
            pass
    return removed


def maintain() -> dict:
    """Local maintenance only. No API calls, no external backup operations."""
    conn = db.connect()
    try:
        counts = scrub(conn)
        counts["avatars_removed"] = expire_avatars(conn, config.AVATAR_DIR)
        return counts
    finally:
        conn.close()


def run(path: Path, apply: bool = False) -> dict:
    if not path.is_file():
        raise FileNotFoundError(path)
    conn = sqlite3.connect(path.resolve().as_uri() + ("?mode=rw" if apply else "?mode=ro"), uri=True)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        return {"applied": apply, "counts": scrub(conn) if apply else inspect(conn)}
    finally:
        conn.close()
