import os
import sqlite3
import stat
import sys
from pathlib import Path

import pytest

from ytiq import db, mcp_server, pull, settings
from tests.test_mcp import A, B, call, error, seed

FAKE_LITESTREAM = """#!{python}
# Stands in for litestream: `version` prints FAKE_VERSION, `restore -o OUT URL` copies the file at URL.
import os, shutil, sys
args = sys.argv[1:]
if args[0] == "version":
    print(os.environ.get("FAKE_VERSION", "v0.3.13"))
    sys.exit(0)
assert args[:2] == ["restore", "-o"], args
out, url = args[2], args[3]
src = url.removeprefix("file://")
if not os.path.exists(src):
    print("no matching backups found", file=sys.stderr)
    sys.exit(1)
assert not os.path.exists(out), "litestream refuses to overwrite"
shutil.copy(src, out)
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A fake litestream, a 'hosted' database to restore, and local and copy paths."""
    binary = tmp_path / "litestream"
    binary.write_text(FAKE_LITESTREAM.format(python=sys.executable))
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("YTIQ_LITESTREAM", str(binary))

    hosted = tmp_path / "replica.db"
    conn = db.connect(hosted)
    db.init(conn)
    seed(conn, A, [("a1", "10 ideas", 5.0, 30), ("a2", "Plain", 1.0, 30)])
    seed(conn, B, [("b1", "Why?", 3.0, 40)])
    settings.put(conn, "youtube_api_key", "secret-key-123456")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()

    local = tmp_path / "ytiq.db"
    out = tmp_path / "hosted.db"
    monkeypatch.setattr(db.config, "DB_PATH", local)
    monkeypatch.setattr(db.config, "HOSTED_DB_PATH", out)
    return {"replica": f"file://{hosted}", "hosted": hosted, "local": local, "out": out}


def read(path: Path, sql: str, *args):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


# --- pull --------------------------------------------------------------------

def test_pull_writes_a_clean_copy_and_leaves_local_alone(env):
    summary = pull.pull(env["replica"])
    assert summary["channels"] == 2 and summary["videos"] == 3 and summary["path"] == str(env["out"])
    assert not env["local"].exists()
    assert read(env["out"], "SELECT name FROM settings WHERE name = 'youtube_api_key'") == []
    assert read(env["out"], "SELECT value FROM settings WHERE name = ?", pull.PULLED_AT)[0][0] == summary["pulled_at"]
    assert not Path(f"{env['out']}.partial").exists()


def test_pull_keeps_my_channel_across_pulls(env):
    pull.pull(env["replica"])
    conn = db.connect(env["out"])
    settings.set_my_channel(conn, A)
    conn.close()
    pull.pull(env["replica"])
    assert read(env["out"], "SELECT value FROM settings WHERE name = ?", settings.MY_CHANNEL)[0][0] == A


def test_second_pull_is_refused(env):
    with pull.lock(Path(f"{env['out']}.partial")):
        with pytest.raises(pull.PullError, match="Another `ytiq pull` is running"):
            pull.pull(env["replica"])


def test_pull_refuses_to_write_the_local_database(env):
    with pytest.raises(pull.PullError, match="local database"):
        pull.pull(env["replica"], out=env["local"])


def test_failed_restore_keeps_previous_copy(env):
    pull.pull(env["replica"])
    before = env["out"].read_bytes()
    with pytest.raises(pull.PullError, match="no matching backups"):
        pull.pull("file:///nowhere/ytiq.db")
    assert env["out"].read_bytes() == before
    assert not Path(f"{env['out']}.partial").exists()


def test_corrupt_restore_keeps_previous_copy(env):
    pull.pull(env["replica"])
    before = env["out"].read_bytes()
    env["hosted"].write_bytes(b"not a database" * 100)
    with pytest.raises(pull.PullError, match="integrity check"):
        pull.pull(env["replica"])
    assert env["out"].read_bytes() == before
    assert not Path(f"{env['out']}.partial").exists()


@pytest.mark.parametrize("version, ok", [
    ("v0.3.13", True), ("v0.3.14", True), ("v0.5.7", True), ("v0.6.0", True),
    ("v0.5.0", False), ("v0.5.6", False), ("development build", False),
])
def test_litestream_version(version, ok):
    assert pull.supported(version) is ok


def test_unsupported_litestream_fails_with_help(env, monkeypatch):
    monkeypatch.setenv("FAKE_VERSION", "v0.5.2")
    with pytest.raises(pull.PullError, match="v0.5.7"):
        pull.pull(env["replica"])


def test_missing_litestream_fails_with_help(env, monkeypatch):
    monkeypatch.setenv("YTIQ_LITESTREAM", "/no/such/litestream")
    with pytest.raises(pull.PullError, match="not found"):
        pull.pull(env["replica"])


def test_replica_url(monkeypatch):
    monkeypatch.delenv("YTIQ_REPLICA_URL", raising=False)
    monkeypatch.delenv("YTIQ_PROJECT", raising=False)
    with pytest.raises(pull.PullError, match="YTIQ_PROJECT"):
        pull.replica_url()
    monkeypatch.setenv("YTIQ_PROJECT", "proj")
    assert pull.replica_url() == "gcs://proj-ytiq-db/ytiq.db"
    monkeypatch.setenv("YTIQ_REPLICA_URL", "file:///r/ytiq.db")
    assert pull.replica_url() == "file:///r/ytiq.db"
    assert pull.replica_url("gcs://x/y") == "gcs://x/y"


# --- mcp --hosted ------------------------------------------------------------

@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setattr(mcp_server, "HOSTED", True)


def test_hosted_mcp_reads_the_copy(env, hosted):
    pull.pull(env["replica"])
    status = call("status")
    assert status["db_path"] == str(env["out"])
    assert status["source"]["kind"] == "hosted" and status["source"]["pulled_at"]
    assert status["counts"]["tracked_channels"] == 2
    assert [v["id"] for v in call("search_videos")["videos"]] == ["a1", "b1", "a2"]
    assert not env["local"].exists()


def test_hosted_mcp_refuses_board_writes(env, hosted):
    pull.pull(env["replica"])
    assert "hosted ytiq app" in error("create_board", name="Ideas")
    assert "hosted ytiq app" in error("save_to_board", board_id=1, video_id="a1")
    assert read(env["out"], "SELECT COUNT(*) FROM boards")[0][0] == 0


def test_hosted_mcp_can_set_my_channel(env, hosted):
    pull.pull(env["replica"])
    assert call("set_my_channel", channel_id=A)["my_channel"]["id"] == A


def test_hosted_mcp_without_a_copy_says_to_pull(env, hosted):
    assert "ytiq pull" in error("status")
    assert not env["out"].exists()


def test_local_mcp_reports_local_source(env):
    conn = db.connect(env["local"])
    db.init(conn)
    conn.close()
    assert call("status")["source"] == {"kind": "local"}
