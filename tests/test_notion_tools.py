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
    c.post("/notion/create", headers=K, json={"agent_token": tok("uid-b"), "template_id": "cert-prep"})
    assert seen[-1][3] is None  # 위치를 안 주면 None → 노션 최상위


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


def test_note_saves_verbatim_at_workspace_top_by_default_with_that_users_token(monkeypatch):
    calls = []

    def req(token, method, path, body=None):
        calls.append((token, method, path, body))
        return {"id": "note-1", "url": "https://notion.so/note-1"} if method == "POST" and path == "/pages" else {}
    monkeypatch.setattr(nt, "request", req)
    content = "  첫 줄 그대로  \n\n" + "가" * 2500 + "\n" + "\n".join(f"줄{i}" for i in range(150))
    r = c.post("/notion/note", headers=K, json={"agent_token": tok("uid-a"), "title": " 내 제목 (원문) ", "content": content}).json()
    assert r["status"] == "ok" and r["page_url"] == "https://notion.so/note-1" and r["in_workspace_root"]
    assert {t for t, *_ in calls} == {"ntn_A"}  # 그 사용자의 노션 토큰만
    assert [p for _, m, p, _ in calls if m == "POST"] == ["/pages"]  # 폴더를 찾거나 만들지 않는다
    note = calls[0][3]
    assert note["parent"] == {"type": "workspace", "workspace": True}  # 위치를 안 주면 노션 최상위
    assert note["properties"]["title"]["title"][0]["text"]["content"] == " 내 제목 (원문) "  # 제목 그대로
    appended = [b for _, m, p, b in calls if m == "PATCH"]
    blocks = note["children"] + [x for b in appended for x in b["children"]]
    text = "\n".join("".join(r["text"]["content"] for r in b["paragraph"]["rich_text"]) for b in blocks)
    assert text == content and len(note["children"]) == 100  # 본문 그대로, 100개씩 나눠 보냄
    calls.clear()
    r = c.post("/notion/note", headers=K, json={"agent_token": tok("uid-b"), "title": "셋째", "content": "", "parent_page_id": "p-9"}).json()
    assert calls[0][3]["parent"] == {"type": "page_id", "page_id": "p-9"} and not r["in_workspace_root"]  # 사용자가 고른 페이지 안
    assert c.post("/notion/note", headers=K, json={"agent_token": tok("uid-a"), "title": "   ", "content": "x"}).json()["status"] == "invalid"


def test_move_pages_and_blocks(monkeypatch):
    calls = []
    blocks = {"b1": {"id": "b1", "type": "paragraph", "parent": {"type": "page_id", "page_id": "src"},
                     "paragraph": {"rich_text": [{"type": "text", "text": {"content": "옮길 글"}}]}},
              "b2": {"id": "b2", "type": "toggle", "has_children": True, "parent": {"type": "page_id", "page_id": "src"}, "toggle": {}}}

    def req(token, method, path, body=None):
        calls.append((method, path, body))
        if path.endswith("/move"):
            return {"url": "https://notion.so/n1", "parent": {"type": "page_id", "page_id": body["parent"]["page_id"]}}
        if method == "GET":
            return blocks[path.rsplit("/", 1)[1]]
        return {}
    monkeypatch.setattr(nt, "request", req)
    r = c.post("/notion/move", headers=K, json={"agent_token": tok("uid-a"), "target_page_id": "dst", "page_ids": ["n1"]}).json()
    assert r["status"] == "ok" and r["moved_pages"] == [{"page_id": "n1", "page_url": "https://notion.so/n1"}]
    assert calls[0] == ("POST", "/pages/n1/move", {"parent": {"type": "page_id", "page_id": "dst"}})
    calls.clear()
    r = c.post("/notion/move", headers=K, json={"agent_token": tok("uid-a"), "target_page_id": "dst", "from_page_id": "src", "block_ids": ["b1"]}).json()
    assert r["status"] == "ok" and r["moved_blocks"] == ["b1"]
    assert [(m, p) for m, p, _ in calls] == [("GET", "/blocks/b1"), ("PATCH", "/blocks/dst/children"), ("DELETE", "/blocks/b1")]  # 복사 후에만 지움
    assert calls[1][2]["children"][0]["paragraph"]["rich_text"][0]["text"]["content"] == "옮길 글"
    calls.clear()
    r = c.post("/notion/move", headers=K, json={"agent_token": tok("uid-a"), "target_page_id": "dst", "from_page_id": "src", "block_ids": ["b1", "b2"]}).json()
    assert r["status"] == "invalid" and not any(m in ("PATCH", "DELETE") for m, *_ in calls)  # 하나라도 못 옮기면 아무것도 안 건드림


def test_home_means_first_created_top_level_page(monkeypatch):
    from app import notion_todos as todo
    calls = []
    pages = [{"id": "new-note", "created_time": "2026-11-23T00:00:00Z", "parent": {"type": "workspace"}, "properties": {}},
             {"id": "home-pg", "created_time": "2025-03-01T00:00:00Z", "parent": {"type": "workspace"}, "properties": {}},
             {"id": "child", "created_time": "2024-01-01T00:00:00Z", "parent": {"type": "page_id"}, "properties": {}}]
    monkeypatch.setattr(todo, "_call", lambda token, m, path, body=None: {"results": pages})

    def req(token, method, path, body=None):
        calls.append((method, path, body))
        return {"id": "n", "url": "u", "parent": {"type": "page_id", "page_id": "home-pg"}}
    monkeypatch.setattr(nt, "request", req)
    r = c.post("/notion/note", headers=K, json={"agent_token": tok("uid-a"), "title": "t", "content": "x", "parent_page_id": "home"}).json()
    assert r["status"] == "ok" and calls[0][2]["parent"] == {"type": "page_id", "page_id": "home-pg"}  # 나중에 만든 최상위 노트가 아니라 처음 페이지
    calls.clear()
    c.post("/notion/move", headers=K, json={"agent_token": tok("uid-a"), "target_page_id": "HOME", "page_ids": ["n1"]})
    assert calls[0][2] == {"parent": {"type": "page_id", "page_id": "home-pg"}}
    pages.clear()
    r = c.post("/notion/note", headers=K, json={"agent_token": tok("uid-a"), "title": "t", "content": "x", "parent_page_id": "home"}).json()
    assert r["status"] == "no_access" and "허용한 페이지가 없어요" in r["reason"]

def test_agent_token_carries_no_email():
    """토큰은 Dify 로그에 남으므로 디코딩해도 사용자 번호와 만료 시각만 보여야 한다."""
    import base64, json
    t = users.make_agent_token(users.User("uid-a", "someone@example.invalid", None))[0]
    body = json.loads(base64.urlsafe_b64decode(t.split(".")[0] + "=="))
    assert set(body) == {"uid", "exp"} and "example" not in t
    assert users.verify_agent_token(t).id == "uid-a"
