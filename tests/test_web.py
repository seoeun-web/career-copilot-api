"""홈페이지(/, /privacy, /terms)와 그 API: 키 유출 없음, 경로 제한, 로그인 필요, 에이전트 중계 (네트워크 없음)."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from app import main
from app import users
from app.main import WEB, app

A = users.User("uid-a", "a@example.invalid", "tok-a")
FORBIDDEN = ("SUPABASE_SERVICE_ROLE_KEY", "service_role", "NOTION_TOKEN_KEY", "AGENT_TOKEN_SECRET",
             "DIFY_API_KEY", "NOTION_OAUTH_CLIENT_SECRET", "SERVER_API_KEY")


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k, v in {"SUPABASE_URL": "https://sb.example.invalid", "SUPABASE_ANON_KEY": "anon-public",
                 "SUPABASE_SERVICE_ROLE_KEY": "service-secret-xyz", "AGENT_TOKEN_SECRET": "s" * 40}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DIFY_API_BASE", raising=False)
    monkeypatch.delenv("DIFY_API_KEY", raising=False)
    monkeypatch.setattr(users, "verify_token", lambda t: A if t == "tok-a" else (_ for _ in ()).throw(users.UserError(401, "x")))


H = {"Authorization": "Bearer tok-a"}
c = TestClient(app)


def test_web_files_have_no_secret_names():
    files = list(WEB.iterdir())
    assert {f.name for f in files} >= {"index.html", "privacy.html", "terms.html", "app.js", "style.css", "base.css"}
    for f in [f for f in files if f.is_file()] + list((WEB / "mascot").iterdir()):
        text = f.read_text(encoding="utf-8")
        hits = [w for w in FORBIDDEN if w.lower() in text.lower()]
        assert not hits, f"{f.name}: {hits}"


def test_pages_and_assets():
    assert "로그인" in c.get("/").text and "개인정보처리방침" in c.get("/").text
    assert "암호화" in c.get("/privacy").text and "탈퇴" in c.get("/privacy").text
    assert "수업" in c.get("/terms").text
    assert "mailto:gangseo0505@gmail.com" in c.get("/privacy").text
    assert c.get("/web/app.js").headers["content-type"].startswith("text/javascript")
    assert c.get("/web/base.css").status_code == 200 and c.get("/web/mascot/greet.svg").headers["content-type"] == "image/svg+xml"
    assert c.get("/web/mascot/..%2F..%2F.env.svg").status_code == 404 and c.get("/web/mascot/x.svg").status_code == 404
    assert "notionConnect" in c.get("/").text and "onboard" in c.get("/").text  # 노션 연결은 설정, 첫 로그인 안내
    for bad in ("/web/..%2Fapp%2Fmain.py", "/web/.env", "/web/index.html.bak", "/web/main.py"):
        assert c.get(bad).status_code == 404, bad
    spec = c.get("/openapi.json").text
    assert all(p not in spec for p in ('"/me"', '"/agent/chat"', '"/web/', '"/privacy"'))


def test_config_gives_only_public_values():
    r = c.get("/web/config")
    assert r.json() == {"supabase_url": "https://sb.example.invalid", "supabase_anon_key": "anon-public"}
    assert "service-secret-xyz" not in r.text


def test_me_needs_login_and_delete(monkeypatch):
    assert c.get("/me").status_code == 401
    monkeypatch.setattr(users, "get_profile", lambda u: {"created_at": "2026-11-12T00:00:00Z", "privacy_agreed_at": "2026-11-12T00:00:01Z"})
    assert c.get("/me", headers=H).json() == {"email": "a@example.invalid", "created_at": "2026-11-12T00:00:00Z",
                                              "privacy_agreed_at": "2026-11-12T00:00:01Z"}
    gone = []
    monkeypatch.setattr(users, "delete_account", lambda u: gone.append(u.id))
    assert c.delete("/me").status_code == 401 and not gone
    assert c.delete("/me", headers=H).json() == {"deleted": True} and gone == ["uid-a"]


def test_agent_chat_not_configured_then_relays(monkeypatch):
    r = c.post("/agent/chat", headers=H, json={"query": "안녕"})
    assert r.status_code == 503 and "아직 연결되지" in r.json()["detail"]

    monkeypatch.setenv("DIFY_API_BASE", "https://dify.example.invalid/v1/")
    monkeypatch.setenv("DIFY_API_KEY", "app-dify-secret")
    sent = {}

    class R:
        status_code = 200

        def json(self):
            return {"answer": "반가워요", "conversation_id": "conv-1"}

    import httpx

    def fake_post(url, headers=None, json=None, **kw):
        sent.update(url=url, headers=headers, body=json)
        return R()

    monkeypatch.setattr(httpx, "post", fake_post)
    r = c.post("/agent/chat", headers=H, json={"query": "안녕", "conversation_id": ""})
    assert r.json() == {"answer": "반가워요", "conversation_id": "conv-1"}
    assert sent["url"] == "https://dify.example.invalid/v1/chat-messages" and sent["body"]["user"] == "uid-a"
    assert users.verify_agent_token(sent["body"]["inputs"]["agent_token"]).id == "uid-a"  # 서버가 넣은 사용자
    assert "app-dify-secret" not in r.text
    assert c.post("/agent/chat", json={"query": "x"}).status_code == 401
    assert c.post("/agent/chat", headers=H, json={"query": ""}).status_code == 422
