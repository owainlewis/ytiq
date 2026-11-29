"""`ytiq pull`: copy the Cloud Run database to this machine for `ytiq mcp --hosted`.

Restores the Litestream replica (see deploy/README.md) into a read copy at
config.HOSTED_DB_PATH. Never writes the local database. Spec:
docs/specs/2026-11-28-pull-hosted-data.md.
"""

import fcntl
import os
import re
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ytiq import config, db, settings, sync

PULLED_AT = "hosted_pulled_at"

INSTALL_HELP = (
    "Install Litestream v0.3.x or v0.5.7+ (https://litestream.io/install/), "
    "or point YTIQ_LITESTREAM at the binary."
)


class PullError(Exception):
    """A failure with a message the user can act on."""


def replica_url(arg: str | None = None) -> str:
    """--replica, else YTIQ_REPLICA_URL, else the bucket deploy.sh creates for YTIQ_PROJECT."""
    if arg:
        return arg
    if url := os.environ.get("YTIQ_REPLICA_URL"):
        return url
    if project := os.environ.get("YTIQ_PROJECT"):
        return f"gcs://{project}-ytiq-db/ytiq.db"
    raise PullError("Set YTIQ_PROJECT (your Google Cloud project) or YTIQ_REPLICA_URL, or pass --replica.")


def supported(version: str) -> bool:
    """The server writes v0.3 replicas. v0.5.0 to v0.5.6 can't read them; v0.5.7+ can."""
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", version)
    if not m:
        return False
    major, minor, patch = (int(x) for x in m.groups())
    return (major, minor) == (0, 3) or (major, minor, patch) >= (0, 5, 7)


def check_litestream(binary: str) -> str:
    try:
        out = subprocess.run([binary, "version"], capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        raise PullError(f"Litestream not found ({binary}). {INSTALL_HELP}")
    version = (out.stdout or out.stderr).strip()
    if out.returncode != 0 or not supported(version):
        raise PullError(f"Litestream {version or '(unknown version)'} can't restore ytiq's backups. {INSTALL_HELP}")
    return version


def previous_my_channel(path: Path) -> str | None:
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            return settings.get_my_channel(conn)
        finally:
            conn.close()
    except sqlite3.Error:
        return None


@contextmanager
def lock(path: Path, exclusive: bool = True, wait: bool = True) -> Iterator[None]:
    """A cross-process lock on a `.lock` file next to `path`. Raises BlockingIOError if `wait` is False and it is held."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{path}.lock", "a") as f:
        flags = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | (0 if wait else fcntl.LOCK_NB)
        fcntl.flock(f, flags)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def remove(*paths: Path) -> None:
    for p in paths:
        p.unlink(missing_ok=True)


def sidecars(path: Path) -> tuple[Path, Path]:
    return Path(f"{path}-wal"), Path(f"{path}-shm")


def prepare(path: Path, my_channel: str | None) -> dict:
    """Check the restored file and make it a clean read copy. Returns a summary."""
    conn = db.connect(path)
    try:
        if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise PullError("The restored database failed its integrity check. The previous copy is unchanged.")
        db.init(conn)  # brings the schema up to this version of ytiq
        with db.transaction(conn):
            # The copy is for reading: it should not hold API keys.
            conn.execute(f"DELETE FROM settings WHERE name IN ({','.join('?' * len(settings.KEYS))})", list(settings.KEYS))
        if my_channel and not settings.get_my_channel(conn):
            if conn.execute("SELECT 1 FROM channels WHERE id = ? AND tracked = 1", (my_channel,)).fetchone():
                settings.set_my_channel(conn, my_channel)
        pulled_at = sync.ts(sync.now())
        conn.execute(
            "INSERT INTO settings (name, value) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value",
            (PULLED_AT, pulled_at),
        )
        conn.commit()
        row = conn.execute(
            """SELECT (SELECT COUNT(*) FROM channels WHERE tracked = 1) AS channels,
                      (SELECT COUNT(*) FROM videos) AS videos,
                      (SELECT MAX(refreshed_at) FROM channels WHERE tracked = 1) AS newest_refresh"""
        ).fetchone()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return {**dict(row), "pulled_at": pulled_at}
    finally:
        conn.close()


def pull(replica: str, out: Path | None = None, local: Path | None = None, binary: str | None = None) -> dict:
    out = Path(out or config.HOSTED_DB_PATH)
    local = Path(local or config.DB_PATH)
    binary = binary or os.environ.get("YTIQ_LITESTREAM", "litestream")
    if out.resolve() == local.resolve():
        raise PullError(f"The hosted copy path is your local database ({local}). Set YTIQ_HOSTED_DB_PATH to another file.")

    check_litestream(binary)
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = Path(f"{out}.partial")
    try:
        # One pull at a time: they share the partial file.
        with lock(partial, wait=False):
            return _pull(replica, out, partial, binary)
    except BlockingIOError:
        raise PullError("Another `ytiq pull` is running. Wait for it to finish.")


def _pull(replica: str, out: Path, partial: Path, binary: str) -> dict:
    remove(partial, *sidecars(partial))
    try:
        result = subprocess.run([binary, "restore", "-o", str(partial), replica], capture_output=True, text=True)
        if result.returncode != 0:
            raise PullError(f"litestream restore failed:\n{(result.stderr or result.stdout).strip()}")
        if not partial.exists():
            raise PullError(f"No backup found at {replica}.")
        # Hold the copy's lock from reading my_channel to the swap, so a hosted MCP
        # write can't land on the old copy in between and be lost.
        with lock(out):
            try:
                summary = prepare(partial, previous_my_channel(out))
            except sqlite3.DatabaseError as e:
                raise PullError(f"The restored database failed its integrity check ({e}). The previous copy is unchanged.")
            # A stale WAL next to the new file would be applied to it, so drop the old copy's first.
            remove(*sidecars(out), *sidecars(partial))
            os.replace(partial, out)
    except BaseException:
        remove(partial, *sidecars(partial))
        raise
    return {"path": str(out), "replica": replica, **summary}
