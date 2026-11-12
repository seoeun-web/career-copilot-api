"""사용자별 노션 도구 (/notion/templates|pages|create|read|edit): agent_token으로 사용자 확인, 그 사용자의 토큰만 사용 (네트워크 없음)."""
import pytest
from fastapi.testclient import TestClient

from app import notion_connect as nc
from app import notion_templates as nt
from app import users
from app.main import app

c = TestClient(app)
K = {"X-API-Key": "server-key"}


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("SERVER_API_KEY", "server-key")
    monkeypatch.setenv("AGENT_TOKEN_SECRET", "s" * 40)
    tokens = {"uid-a": "ntn_A", "uid-b": "ntn_B"}

    def token_for(user):
        if user.id not in tokens:
            raise users.UserError(409, "노션이 연결되지 않음")
        return tokens[user.id]
    monkeypatch.setattr(nc, "token_for", token_for)


def tok(uid):
    return users.make_agent_token(users.User(uid, "", None))[0]


def test_key_and_agent_token_required():
    assert c.get("/notion/templates").status_code == 401
    assert c.post("/notion/create", headers=K, json={"agent_token": "forged.sig", "template_id": "x", "parent_page_id": "p"}).status_code == 401
    forged = tok("uid-a").split(".")[0] + "." + tok("uid-b").split(".")[1]  # 남의 서명 붙이기
    assert c.get("/notion/read", headers=K, params={"agent_token": forged, "page_id": "p"}).status_code == 401


def test_templates_list():
    r = c.get("/notion/templates", headers=K).json()
    assert r["status"] == "ok" and {t["id"] for t in r["items"]} == {"cert-prep", "project-retro", "exam-schedule", "weekly-plan"}


def test_not_connected_user_gets_guidance():
    r = c.post("/notion/create", headers=K, json={"agent_token": tok("uid-new"), "template_id": "cert-prep", "parent_page_id": "p"}).json()
    assert r["status"] == "not_connected" and "노션 연결" in r["reason"]


def test_create_uses_that_users_token(monkeypatch):
    seen = []
    monkeypatch.setattr(nt, "create", lambda token, tid, inputs, parent: seen.append((token, tid, inputs, parent)) or
                        {"page_id": "pg", "page_url": "https://notion.so/pg", "databases": {}, "manual_steps": []})
    r = c.post("/notion/create", headers=K, json={"agent_token": tok("uid-b"), "template_id": "cert-prep",
                                                  "inputs": {"exam_name": "정보처리기사"}, "parent_page_id": "parent-1"}).json()
    assert r["status"] == "ok" and r["page_url"] == "https://notion.so/pg"
    assert seen == [("ntn_B", "cert-prep", {"exam_name": "정보처리기사"}, "parent-1")]


def test_errors_become_status(monkeypatch):
    def bad(*a, **k):
        raise nt.InputError("'자격증 이름'(exam_name) 값이 필요합니다")
    monkeypatch.setattr(nt, "create", bad)
    r = c.post("/notion/create", headers=K, json={"agent_token": tok("uid-a"), "template_id": "cert-prep", "parent_page_id": "p"}).json()
    assert r == {"status": "invalid", "reason": "'자격증 이름'(exam_name) 값이 필요합니다"}

    def gone(*a, **k):
        raise nt.NotionError(404, "object_not_found", "x")
    monkeypatch.setattr(nt, "read", gone)
    r = c.get("/notion/read", headers=K, params={"agent_token": tok("uid-a"), "page_id": "p"}).json()
    assert r["status"] == "no_access"


def test_edit_passes_fields_and_limits(monkeypatch):
    seen = {}
    monkeypatch.setattr(nt, "edit", lambda token, action, **kw: seen.update(token=token, action=action, **kw) or {"before": {"text": "old"}})
    r = c.post("/notion/edit", headers=K, json={"agent_token": tok("uid-a"), "action": "update_block", "page_id": "pg",
                                                "block_id": "b1", "text": "new"}).json()
    assert r["status"] == "ok" and r["before"] == {"text": "old"}
    assert seen["token"] == "ntn_A" and seen["block_id"] == "b1" and seen["text"] == "new" and seen["database_id"] is None
    r = c.post("/notion/edit", headers=K, json={"agent_token": tok("uid-a"), "action": "delete_blocks", "page_id": "pg",
                                                "block_ids": [f"b{i}" for i in range(21)]}).json()
    assert r["status"] == "invalid"


def test_pages_skips_database_rows(monkeypatch):
    calls = []

    def fake(token, method, path, body=None):
        calls.append((token, path))
        return {"results": [
            {"id": "p1", "url": "u1", "parent": {"type": "page_id"}, "properties": {"title": {"type": "title", "title": [{"plain_text": "공부"}]}}},
            {"id": "r1", "url": "u2", "parent": {"type": "data_source_id"}, "properties": {"이름": {"type": "title", "title": [{"plain_text": "행"}]}}}]}
    monkeypatch.setattr(nt, "request", fake)
    r = c.get("/notion/pages", headers=K, params={"agent_token": tok("uid-a"), "query": "공부"}).json()
    assert r["items"] == [{"page_id": "p1", "title": "공부", "url": "u1"}] and calls == [("ntn_A", "/search")]


def test_tools_in_dify_openapi_with_agent_token():
    spec = c.get("/openapi.json").json()
    ops = {op["operationId"]: (path, op) for path, item in spec["paths"].items() for op in item.values()}
    for name in ("notion_templates", "notion_pages", "notion_create", "notion_read", "notion_edit"):
        assert name in ops, name
    assert any(p["name"] == "agent_token" for p in ops["notion_read"][1]["parameters"])
