import asyncio
import json
import socket
import threading
import time
from datetime import timedelta

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from tests.conftest import EMAIL, PASSWORD
from tests.test_mcp import niche
from ytiq import app as app_module
from ytiq import auth, db, sync


# --- Passwords and accounts --------------------------------------------------

def test_password_hash_round_trip():
    stored = auth.hash_password("correct horse battery")
    assert stored.startswith("scrypt$") and "correct" not in stored
    assert auth.verify_password("correct horse battery", stored)
    assert not auth.verify_password("wrong horse battery", stored)
    assert not auth.verify_password("x", "not a hash")


def test_set_user_checks_and_updates(conn):
    with pytest.raises(ValueError, match="12 characters"):
        auth.set_user(conn, EMAIL, "short")
    with pytest.raises(ValueError, match="email"):
        auth.set_user(conn, "nobody", PASSWORD)
    uid = auth.set_user(conn, EMAIL, PASSWORD)
    assert auth.set_user(conn, "ME@example.com", "a different password") == uid  # same account, new password
    assert auth.check_login(conn, EMAIL, "a different password") == uid
    assert auth.check_login(conn, EMAIL, PASSWORD) is None
    assert auth.check_login(conn, "other@example.com", PASSWORD) is None


def test_default_user_from_env(conn, monkeypatch):
    monkeypatch.setenv("YTIQ_ADMIN_EMAIL", EMAIL)
    monkeypatch.setenv("YTIQ_ADMIN_PASSWORD", PASSWORD)
    auth.ensure_default_user(conn)
    assert auth.check_login(conn, EMAIL, PASSWORD)
    monkeypatch.setenv("YTIQ_ADMIN_PASSWORD", "rotated password here")
    auth.ensure_default_user(conn)
    assert auth.check_login(conn, EMAIL, "rotated password here") and not auth.check_login(conn, EMAIL, PASSWORD)
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


def test_no_default_user_without_env(conn, monkeypatch):
    monkeypatch.delenv("YTIQ_ADMIN_EMAIL", raising=False)
    auth.ensure_default_user(conn)
    assert not auth.has_users(conn)


# --- Web sign-in -------------------------------------------------------------

def test_api_needs_a_session(anon):
    for method, path in [("get", "/api/status"), ("get", "/api/videos"), ("get", "/api/settings"),
                         ("post", "/api/channels"), ("delete", "/api/boards/1"), ("get", "/api/tokens"),
                         ("get", "/api/channels/x/avatar")]:
        assert getattr(anon, method)(path).status_code == 401, path
    me = anon.get("/api/auth/me")
    assert me.status_code == 401 and me.json()["has_users"] is True
    assert anon.get("/").status_code == 200  # the UI itself is public
    assert "openapi" not in anon.get("/openapi.json").text  # no API schema: the SPA answers instead


def test_login_me_logout(anon):
    assert anon.post("/api/auth/login", json={"email": EMAIL, "password": "wrong password!"}).status_code == 401
    r = anon.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 200 and r.json() == {"email": EMAIL}
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=2592000" in cookie
    assert anon.get("/api/auth/me").json() == {"email": EMAIL}
    assert anon.get("/api/status").status_code == 200
    assert anon.post("/api/auth/logout").status_code == 204
    assert anon.get("/api/status").status_code == 401


def test_secure_cookie_behind_https_proxy(anon):
    r = anon.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}, headers={"X-Forwarded-Proto": "https"})
    assert "Secure" in r.headers["set-cookie"]


def test_expired_session_is_refused(anon):
    anon.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    conn = db.connect()
    conn.execute("UPDATE sessions SET expires_at = ?", (sync.ts(sync.now() - timedelta(seconds=1)),))
    conn.commit()
    conn.close()
    assert anon.get("/api/status").status_code == 401


def test_failed_logins_are_limited(anon):
    for _ in range(10):
        assert anon.post("/api/auth/login", json={"email": EMAIL, "password": "wrong password!"}).status_code == 401
    r = anon.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 429  # even the right password, until the window passes


def test_junk_emails_dont_lock_out_the_owner(anon):
    for i in range(150):
        anon.post("/api/auth/login", json={"email": f"x{i}@example.com", "password": "wrong password!"})
    assert anon.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 200


def test_limiter_counts_attempts_up_front():
    now = [0.0]
    limiter = auth.LoginLimiter(per_email=2, window=60, clock=lambda: now[0])
    assert limiter.try_attempt("a@x.com") and limiter.try_attempt("A@x.com ")
    assert not limiter.try_attempt("a@x.com") and limiter.try_attempt("b@x.com")
    limiter.succeeded("a@x.com")
    assert limiter.try_attempt("a@x.com")
    limiter.try_attempt("a@x.com")
    now[0] = 61
    assert limiter.try_attempt("a@x.com")


def test_new_password_ends_sessions(anon):
    anon.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    conn = db.connect()
    auth.set_user(conn, EMAIL, "a brand new password")
    conn.close()
    assert anon.get("/api/status").status_code == 401


def test_pages_cannot_be_framed(anon):
    r = anon.get("/")
    assert r.headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in r.headers["content-security-policy"]


# --- Tokens ------------------------------------------------------------------

def test_tokens_shown_once_and_revocable(client):
    created = client.post("/api/tokens", json={"name": "Laptop"}).json()
    assert created["token"].startswith("ytiq_") and created["prefix"] == created["token"][:12]
    listed = client.get("/api/tokens").json()
    assert [t["name"] for t in listed] == ["Laptop"] and "token" not in listed[0]
    conn = db.connect()
    assert auth.token_user(conn, created["token"]) is not None
    assert client.delete(f"/api/tokens/{created['id']}").status_code == 204
    assert auth.token_user(conn, created["token"]) is None
    conn.close()
    assert client.delete(f"/api/tokens/{created['id']}").status_code == 404


# --- MCP over HTTP -----------------------------------------------------------

@pytest.fixture
def live(tmp_path, monkeypatch):
    """The real app on a real port, with one account, one token and some data."""
    path = tmp_path / "live.db"
    monkeypatch.setattr(db.config, "DB_PATH", path)
    app_module.app.state.refresh_on_start = False
    conn = db.connect(path)
    db.init(conn)
    niche(conn)
    token = auth.create_token(conn, auth.set_user(conn, EMAIL, PASSWORD), "test")["token"]

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app_module.app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    yield {"url": f"http://127.0.0.1:{port}/mcp", "token": token, "conn": conn}
    server.should_exit = True
    thread.join(5)
    conn.close()


def mcp_session(url: str, token: str | None, fn):
    async def run():
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with httpx2.AsyncClient(headers=headers) as http:
            async with Client(streamable_http_client(url, http_client=http)) as c:
                return await fn(c)

    return asyncio.run(run())


def test_mcp_over_http_with_a_token(live):
    async def use(c):
        tools = {t.name for t in (await c.list_tools()).tools}
        found = json.loads((await c.call_tool("search_videos", {})).content[0].text)
        board = json.loads((await c.call_tool("create_board", {"name": "Ideas"})).content[0].text)
        await c.call_tool("save_to_board", {"board_id": board["id"], "video_id": "a1", "note": "pitch"})
        return tools, found

    tools, found = mcp_session(live["url"], live["token"], use)
    assert "get_transcript" in tools and found["videos"][0]["id"] == "a1"
    # The write landed in the live database.
    assert live["conn"].execute("SELECT note FROM board_items WHERE video_id = 'a1'").fetchone()[0] == "pitch"
    assert live["conn"].execute("SELECT last_used_at FROM api_tokens").fetchone()[0] is not None


@pytest.mark.parametrize("token", [None, "ytiq_wrong", "not-a-ytiq-token"])
def test_mcp_refuses_without_a_good_token(live, token):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = httpx2.post(live["url"], headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
