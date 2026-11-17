"""사용자별 노션 연결 (OAuth): state 서명·만료, 토큰 암호화 저장, 라우트 (네트워크 없음)."""
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import notion_connect as nc
from app import users
from app.main import app

KEY = Fernet.generate_key().decode()
A = users.User("uid-a", "a@example.invalid", "tok-a")


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k, v in {"AGENT_TOKEN_SECRET": "s" * 40, "NOTION_OAUTH_CLIENT_ID": "cid", "NOTION_OAUTH_CLIENT_SECRET": "csecret",
                 "NOTION_OAUTH_REDIRECT_URI": "https://api.example.invalid/notion/callback", "NOTION_TOKEN_KEY": KEY,
                 "HOME_URL": "https://home.example.invalid/", "SUPABASE_URL": "https://sb.example.invalid",
                 "SUPABASE_ANON_KEY": "anon", "SUPABASE_SERVICE_ROLE_KEY": "service"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(users, "verify_token", lambda t: A if t == "tok-a" else (_ for _ in ()).throw(users.UserError(401, "x")))


class FakeDB:
    """notion_connections 하나를 흉내 내는 PostgREST + 노션 토큰 엔드포인트."""

    def __init__(self):
        self.rows, self.calls = {}, []

    def request(self, method, url, headers=None, json=None, **kw):
        self.calls.append((method, url, headers))
        assert headers["Authorization"] == "Bearer service"  # 이 테이블은 service_role로만
        uid = url.split("user_id=eq.")[1].split("&")[0] if "user_id=eq." in url else None
        if method == "POST":
            self.rows[json["user_id"]] = dict(json, updated_at="2026-11-12T10:00:00+00:00")
            return R(201, [self.rows[json["user_id"]]])
        if method == "GET":
            return R(200, [self.rows[uid]] if uid in self.rows else [])
        if method == "DELETE":
            self.rows.pop(uid, None)
            return R(204, None)
        raise AssertionError(method)

    def post(self, url, auth=None, json=None, **kw):
        assert url.endswith("/oauth/token") and auth == ("cid", "csecret") and json["code"] == "good-code"
        assert json["redirect_uri"] == "https://api.example.invalid/notion/callback"
        return R(200, {"access_token": "ntn_secret", "bot_id": "bot1", "workspace_id": "ws1", "workspace_name": "내 워크스페이스"})


class R:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.content = b"" if body is None else b"x"

    def json(self):
        return self._body


@pytest.fixture
def db(monkeypatch):
    f = FakeDB()
    monkeypatch.setattr(nc.httpx, "request", f.request)
    monkeypatch.setattr(nc.httpx, "post", f.post)
    return f


def test_state_roundtrip_expiry_and_tamper():
    s = nc.make_state(A, now=1000)
    assert nc.verify_state(s, now=1000 + nc.STATE_TTL - 1) == "uid-a"
    with pytest.raises(users.UserError):
        nc.verify_state(s, now=1000 + nc.STATE_TTL + 1)
    body, sig = s.split(".")
    other = nc.make_state(users.User("uid-b", "", None), now=1000).split(".")[0]
    with pytest.raises(users.UserError):
        nc.verify_state(f"{other}.{sig}", now=1000)  # 다른 사람 uid에 내 서명


def test_state_is_not_an_agent_token():
    with pytest.raises(users.UserError):
        users.verify_agent_token(nc.make_state(A))


def test_connect_flow_stores_encrypted_token(db):
    c = TestClient(app)
    assert c.get("/notion/connect").status_code == 401
    r = c.get("/notion/connect", headers={"Authorization": "Bearer tok-a"})
    q = parse_qs(urlsplit(r.json()["authorize_url"]).query)
    assert q["client_id"] == ["cid"] and q["owner"] == ["user"] and "csecret" not in r.text

    r = c.get("/notion/callback", params={"code": "good-code", "state": q["state"][0]}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://home.example.invalid/?notion=connected"
    row = db.rows["uid-a"]
    assert "ntn_secret" not in str(row)  # 평문 토큰은 DB에 가지 않는다
    assert row["todo_database_id"] is None and row["todo_data_source_id"] is None  # 다시 연결하면 할 일 DB를 새로 찾는다
    assert row["records_database_id"] is None and row["records_data_source_id"] is None  # 일정 DB도
    assert row["exams_database_id"] is None and row["exams_data_source_id"] is None  # 시험 DB도
    assert nc.token_for(A) == "ntn_secret"

    r = c.get("/notion/connection", headers={"Authorization": "Bearer tok-a"})
    assert r.json() == {"connected": True, "workspace_name": "내 워크스페이스", "connected_at": "2026-11-12T10:00:00+00:00"}
    assert c.delete("/notion/connection", headers={"Authorization": "Bearer tok-a"}).json() == {"connected": False}
    assert c.get("/notion/connection", headers={"Authorization": "Bearer tok-a"}).json() == {"connected": False}
    with pytest.raises(users.UserError) as e:
        nc.token_for(A)
    assert e.value.status == 409


def test_callback_rejects_forged_state_and_handles_cancel(db):
    c = TestClient(app)
    r = c.get("/notion/callback", params={"code": "good-code", "state": "forged.sig"}, follow_redirects=False)
    assert r.headers["location"].endswith("?notion=error&why=invalid") and not db.rows
    r = c.get("/notion/callback", params={"error": "access_denied"}, follow_redirects=False)
    assert r.headers["location"].endswith("?notion=cancelled")


def test_changed_key_asks_to_reconnect(db, monkeypatch):
    db.rows["uid-a"] = {"user_id": "uid-a", "access_token_enc": Fernet(Fernet.generate_key()).encrypt(b"t").decode()}
    with pytest.raises(users.UserError) as e:
        nc.token_for(A)
    assert e.value.status == 409


def test_notion_connect_routes_not_in_dify_openapi():
    spec = TestClient(app).get("/openapi.json").text
    assert all(p not in spec for p in ('"/notion/connect"', '"/notion/callback"', '"/notion/connection"'))
