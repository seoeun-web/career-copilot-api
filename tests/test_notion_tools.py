"""사용자별 노션 도구 (/notion/templates|pages|create|read|edit): agent_token으로 사용자 확인, 그 사용자의 토큰만 사용 (네트워크 없음)."""
import pytest
from fastapi.testclient import TestClient

from app import notion_connect as nc
from app import notion_templates as nt
from app import pending_actions as PA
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
    # 이 파일은 실제 쓰기(create·edit·move·note)가 맞는 값으로 불리는지만 본다. 확인 게이트(사람 확인이 필요한지
    # 판단)·미리보기 자체는 test_pending_actions.py가 따로 본다 — 여기서는 항상 "확인 필요 없음"으로 둔다.
    monkeypatch.setattr(PA, "needs_confirmation", lambda user, kind, action=None: False)


def tok(uid):
    return users.make_agent_token(users.User(uid, "", None))[0]


_real_needs_confirmation = PA.needs_confirmation  # env()가 덮기 전의 진짜 판단 로직 (아래 conditional 테스트가 되살려 씀)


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
    monkeypatch.setattr(nt, "preview_create", lambda *a, **k: {"template_id": "cert-prep", "template_name": "x",
                                                                "page_title": "x", "target_title": "x"})
    monkeypatch.setattr(nt, "create", lambda token, tid, inputs, parent: seen.append((token, tid, inputs, parent)) or
                        {"page_id": "pg", "page_url": "https://notion.so/pg", "databases": {}, "manual_steps": []})
    r = c.post("/notion/create", headers=K, json={"agent_token": tok("uid-b"), "template_id": "cert-prep",
                                                  "inputs": {"exam_name": "정보처리기사"}, "parent_page_id": "parent-1"}).json()
    assert r["status"] == "ok" and r["page_url"] == "https://notion.so/pg"
    assert seen == [("ntn_B", "cert-prep", {"exam_name": "정보처리기사"}, "parent-1")]
    from app import notion_todos as todo
    monkeypatch.setattr(todo, "_call", lambda token, m, path, body=None: {"results": [
        {"id": "home-pg", "created_time": "2025-03-01T00:00:00Z", "parent": {"type": "workspace"}, "properties": {}}]})
    c.post("/notion/create", headers=K, json={"agent_token": tok("uid-b"), "template_id": "cert-prep"})
    assert seen[-1][3] == "home-pg"  # 위치를 안 주면 연결된 홈페이지 아래 (최상위에 흩어지지 않게)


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
    monkeypatch.setattr(nt, "preview_edit", lambda *a, **k: {"action": "update_block", "block_id": "b1", "before": "old"})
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


def test_note_saves_verbatim_under_connected_home_by_default_with_that_users_token(monkeypatch):
    from app import notion_todos as todo
    calls = []
    monkeypatch.setattr(todo, "_call", lambda token, m, path, body=None: {"results": [
        {"id": "later-note", "created_time": "2026-11-23T00:00:00Z", "parent": {"type": "workspace"}, "properties": {}},
        {"id": "home-pg", "created_time": "2025-03-01T00:00:00Z", "parent": {"type": "workspace"}, "properties": {}}]})

    def fake_preview_note(token, title, content, parent_page_id=None):
        if not title.strip():
            raise nt.InputError("노트 제목이 필요합니다")
        return {"title": title, "content_preview": content[:200], "target_title": "x"}
    monkeypatch.setattr(nt, "preview_note", fake_preview_note)

    def req(token, method, path, body=None):
        calls.append((token, method, path, body))
        return {"id": "note-1", "url": "https://notion.so/note-1"} if method == "POST" and path == "/pages" else {}
    monkeypatch.setattr(nt, "request", req)
    content = "  첫 줄 그대로  \n\n" + "가" * 2500 + "\n" + "\n".join(f"줄{i}" for i in range(150))
    r = c.post("/notion/note", headers=K, json={"agent_token": tok("uid-a"), "title": " 내 제목 (원문) ", "content": content}).json()
    assert r["status"] == "ok" and r["page_url"] == "https://notion.so/note-1" and not r["in_workspace_root"]
    assert {t for t, *_ in calls} == {"ntn_A"}  # 그 사용자의 노션 토큰만
    assert [p for _, m, p, _ in calls if m == "POST"] == ["/pages"]  # 폴더를 찾거나 만들지 않는다
    note = calls[0][3]
    assert note["parent"] == {"type": "page_id", "page_id": "home-pg"}  # 위치를 안 주면 연결된 홈페이지(처음 페이지) 아래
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

    def fake_preview_move(token, target_page_id, page_ids=None, from_page_id=None, block_ids=None, after_block_id=None):
        # 실제 move()와 같은 검증만 흉내 낸다(네트워크 없이): b2는 하위 블록이 있어 못 옮긴다
        if block_ids and "b2" in block_ids:
            raise nt.InputError("이 블록은 옮길 수 없습니다: b2")
        return {"target_page_id": target_page_id, "target_title": "x",
                "pages": [{"page_id": p, "title": "x"} for p in (page_ids or [])],
                "blocks": [{"block_id": b, "preview": "x"} for b in (block_ids or [])]}
    monkeypatch.setattr(nt, "preview_move", fake_preview_move)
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
    monkeypatch.setattr(nt, "preview_note", lambda *a, **k: {"title": "x", "content_preview": "x", "target_title": "x"})
    monkeypatch.setattr(nt, "preview_move", lambda token, target_page_id, **k: {"target_page_id": target_page_id,
                                                                                "target_title": "x", "pages": [], "blocks": []})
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

# ---------- 노션 쓰기 전 사람 확인(HITL): 게이트가 "확인 필요"라고 하면 실제 쓰기는 절대 안 불린다 ----------

def test_always_confirm_kinds_never_reach_the_real_write(monkeypatch):
    monkeypatch.setattr(PA, "needs_confirmation", lambda user, kind, action=None: True)
    created = {}
    monkeypatch.setattr(PA, "create_pending", lambda user, kind, action, params, preview:
                        created.update(kind=kind, action=action, params=params) or {"id": "pend-1"})
    write_called = []
    monkeypatch.setattr(nt, "edit", lambda *a, **k: write_called.append("edit") or {})
    monkeypatch.setattr(nt, "move", lambda *a, **k: write_called.append("move") or {})
    monkeypatch.setattr(nt, "preview_edit", lambda *a, **k: {"action": a[0] if a else k.get("action"), "block_id": "b1", "before": "old"})
    monkeypatch.setattr(nt, "preview_move", lambda *a, **k: {"target_page_id": "dst", "target_title": "x", "pages": [], "blocks": []})

    r = c.post("/notion/edit", headers=K, json={"agent_token": tok("uid-a"), "action": "update_block", "page_id": "pg", "block_id": "b1", "text": "new"}).json()
    assert r == {"status": "pending_confirmation", "pending_id": "pend-1", "reason": r["reason"]}
    assert created["kind"] == "notion_edit" and created["action"] == "update_block" and created["params"]["text"] == "new"

    r = c.post("/notion/move", headers=K, json={"agent_token": tok("uid-a"), "target_page_id": "dst", "page_ids": ["n1"]}).json()
    assert r["status"] == "pending_confirmation" and created["kind"] == "notion_move" and created["action"] is None
    assert not write_called  # 확인 전엔 노션에 아무것도 쓰지 않는다


def test_conditional_create_executes_without_recent_web_tool_but_pends_after_it(monkeypatch):
    monkeypatch.setattr(PA, "needs_confirmation", _real_needs_confirmation)  # 실제 판단 로직을 쓴다
    monkeypatch.setattr(PA, "recently_used_web_tool", lambda user: False)
    monkeypatch.setattr(nt, "preview_create", lambda *a, **k: {"template_id": "cert-prep", "template_name": "x", "page_title": "x", "target_title": "x"})
    created = []
    monkeypatch.setattr(nt, "create", lambda *a, **k: created.append(1) or
                        {"page_id": "pg", "page_url": "u", "databases": {}, "manual_steps": []})
    r = c.post("/notion/create", headers=K, json={"agent_token": tok("uid-a"), "template_id": "cert-prep", "parent_page_id": "p"}).json()
    assert r["status"] == "ok" and created == [1]  # 웹 도구를 안 썼으니 바로 실행

    monkeypatch.setattr(PA, "recently_used_web_tool", lambda user: True)
    created.clear()
    pended = {}
    monkeypatch.setattr(PA, "create_pending", lambda user, kind, action, params, preview: pended.update(kind=kind) or {"id": "pend-2"})
    r = c.post("/notion/create", headers=K, json={"agent_token": tok("uid-a"), "template_id": "cert-prep", "parent_page_id": "p"}).json()
    assert r["status"] == "pending_confirmation" and not created  # 방금 웹 도구를 썼으니 확인부터


def test_schedule_save_duplicate_skips_confirmation_entirely(monkeypatch):
    """이미 있는 일정이면(duplicate) 확인도, 실제 쓰기도 없이 그 사실만 알린다."""
    from app import exams
    from app import main
    monkeypatch.setattr(main, "_agent_notion", lambda t: (users.User("uid-a", "", None), "ntn", None))
    monkeypatch.setattr(exams, "preview_add_record", lambda *a: {"duplicate": True, "url": "https://notion/old"})
    gate_called = []
    monkeypatch.setattr(PA, "needs_confirmation", lambda *a, **k: gate_called.append(1) or True)
    write_called = []
    monkeypatch.setattr(exams, "add_record", lambda *a: write_called.append(1))
    r = c.post("/notion/schedule", headers=K, json={"agent_token": "t", "title": "x", "start": "2026-12-01", "category": "할 일"}).json()
    assert r == {"status": "ok", "reason": "", "saved": False, "duplicate": True, "url": "https://notion/old"}
    assert not gate_called and not write_called


def test_agent_token_carries_no_email():
    """토큰은 Dify 로그에 남으므로 디코딩해도 사용자 번호와 만료 시각만 보여야 한다."""
    import base64, json
    t = users.make_agent_token(users.User("uid-a", "someone@example.invalid", None))[0]
    body = json.loads(base64.urlsafe_b64decode(t.split(".")[0] + "=="))
    assert set(body) == {"uid", "exp"} and "example" not in t
    assert users.verify_agent_token(t).id == "uid-a"


def test_read_includes_callout_inner_text_and_full_text(monkeypatch):
    def rt(text):
        return [{"plain_text": text}]
    long = "가" * 120
    children = {
        "pg": [{"id": "co", "type": "callout", "has_children": True, "callout": {"rich_text": rt("목표: 정처기 합격")}},
               {"id": "p1", "type": "paragraph", "has_children": False, "paragraph": {"rich_text": rt(long)}},
               {"id": "sub", "type": "child_page", "has_children": True, "child_page": {"title": "하위"}}],
        "co": [{"id": "c1", "type": "paragraph", "has_children": False, "paragraph": {"rich_text": rt("필기 3월, 실기 6월")}},
               {"id": "c2", "type": "bulleted_list_item", "has_children": True, "bulleted_list_item": {"rich_text": rt("과목")}}],
        "c2": [{"id": "c3", "type": "to_do", "has_children": False, "to_do": {"rich_text": rt("데이터베이스"), "checked": True}}],
    }
    seen = []

    def req(token, method, path, body=None):
        bid = path.split("/")[2]
        seen.append(bid)
        return {"results": children[bid], "has_more": False}
    monkeypatch.setattr(nt, "request", req)
    blocks = nt.read("tok", page_id="pg")["blocks"]
    co, p1, sub = blocks
    assert co["preview"] == "목표: 정처기 합격" and co["has_children"]
    assert co["inner"] == "필기 3월, 실기 6월\n- 과목\n  [x] 데이터베이스"  # 콜아웃 둘째 줄부터(안쪽 블록)와 그 안까지
    assert p1["text"] == long and p1["preview"].endswith("…")  # 80자 넘는 글은 전체도
    assert "inner" not in sub and "sub" not in seen  # 하위 페이지 내용은 따로 읽는다


def test_read_handles_other_block_types(monkeypatch):
    def rt(text):
        return [{"plain_text": text}]
    children = {
        "pg": [{"id": "eq", "type": "equation", "has_children": False, "equation": {"expression": "a^2+b^2"}},
               {"id": "cd", "type": "code", "has_children": False, "code": {"rich_text": rt("SELECT 1"), "language": "sql", "caption": []}},
               {"id": "im", "type": "image", "has_children": False, "image": {"type": "file", "file": {"url": "https://s3/tmp"}, "caption": rt("수상 사진")}},
               {"id": "fl", "type": "file", "has_children": False, "file": {"type": "file", "file": {"url": "https://s3/x"}, "name": "포트폴리오.pdf", "caption": []}},
               {"id": "bm", "type": "bookmark", "has_children": False, "bookmark": {"url": "https://github.com/x", "caption": rt("깃허브")}},
               {"id": "lp", "type": "link_to_page", "has_children": False, "link_to_page": {"type": "page_id", "page_id": "pg-2"}},
               {"id": "cl", "type": "column_list", "has_children": True, "column_list": {}},
               {"id": "tb", "type": "table", "has_children": True, "table": {"table_width": 2}},
               {"id": "sy", "type": "synced_block", "has_children": True, "synced_block": {"synced_from": {"block_id": "orig"}}},
               {"id": "sy2", "type": "synced_block", "has_children": True, "synced_block": {"synced_from": {"block_id": "hidden"}}},
               {"id": "un", "type": "unsupported", "has_children": False, "unsupported": {}}],
        "cl": [{"id": "c1", "type": "column", "has_children": True, "column": {}}],
        "c1": [{"id": "c1p", "type": "heading_3", "has_children": True, "heading_3": {"rich_text": rt("왼쪽 칸"), "is_toggleable": True}}],
        "c1p": [{"id": "deep", "type": "paragraph", "has_children": False, "paragraph": {"rich_text": rt("토글 제목 안 글")}}],
        "tb": [{"id": "r1", "type": "table_row", "has_children": False, "table_row": {"cells": [rt("자격증"), rt("컴활 1급")]}}],
        "orig": [{"id": "o1", "type": "paragraph", "has_children": False, "paragraph": {"rich_text": rt("동기화 원본 글")}}],
    }

    def req(token, method, path, body=None):
        bid = path.split("/")[2]
        if bid == "hidden":
            raise nt.NotionError(404, "object_not_found", "x")
        return {"results": children[bid], "has_more": False}
    monkeypatch.setattr(nt, "request", req)
    b = {x["block_id"]: x for x in nt.read("tok", page_id="pg")["blocks"]}
    assert b["eq"]["preview"] == "a^2+b^2"
    assert b["cd"]["preview"] == "[코드 sql] SELECT 1"
    assert b["im"]["preview"] == "[이미지] 수상 사진" and "s3" not in b["im"]["preview"]  # 만료되는 노션 파일 주소는 빼고
    assert b["fl"]["preview"] == "[파일] 포트폴리오.pdf"
    assert b["bm"]["preview"] == "깃허브 https://github.com/x"
    assert b["lp"]["preview"] == "[페이지 링크] pg-2"
    assert b["cl"]["inner"] == "  ### 왼쪽 칸\n    토글 제목 안 글"  # 컬럼 → 토글 제목 → 안쪽 글
    assert b["tb"]["inner"] == "자격증 | 컴활 1급"
    assert b["sy"]["inner"] == "동기화 원본 글"  # 붙여 넣은 동기화 블록은 원본에서
    assert b["sy2"]["inner"] is None and "404" in b["sy2"]["inner_error"]
    assert b["un"]["preview"] == "(노션 API로 읽을 수 없는 블록: unsupported)"


def _fake_blocks(monkeypatch, pages):
    """pages = {page_id: [block_id...]}. append는 position대로 실제로 끼워 넣어, 순서를 확인할 수 있게 한다."""
    calls, n = [], [0]

    def req(token, method, path, body=None):
        calls.append((method, path, body))
        parts = path.split("?")[0].split("/")
        if method == "GET" and parts[1] == "blocks" and len(parts) == 3:
            bid = parts[2]
            owner = next((p for p, ids in pages.items() if bid in ids), "elsewhere")
            return {"id": bid, "type": "heading_2", "parent": {"type": "page_id", "page_id": owner},
                    "heading_2": {"rich_text": [{"plain_text": f"제목 {bid}"}]}}
        if method == "GET" and parts[1] == "pages":
            return {"properties": {"t": {"type": "title", "title": [{"plain_text": "정보처리기사 준비"}]}}}
        if method == "PATCH" and path.endswith("/children"):
            page = parts[2]
            new = []
            for _ in body["children"]:
                n[0] += 1
                new.append(f"new{n[0]}")
            pos = body.get("position")
            at = (0 if pos and pos["type"] == "start" else
                  pages[page].index(pos["after_block"]["id"]) + 1 if pos else len(pages[page]))
            pages[page][at:at] = new
            return {"results": [{"id": i} for i in new]}
        if method == "DELETE":
            for ids in pages.values():
                if parts[2] in ids:
                    ids.remove(parts[2])
            return {}
        return {}
    monkeypatch.setattr(nt, "request", req)
    return calls


def test_insert_blocks_goes_right_after_the_chosen_block_and_keeps_order_past_100(monkeypatch):
    pages = {"pg": ["h-info", "old", "h-subj"]}
    calls = _fake_blocks(monkeypatch, pages)
    p = nt.preview_edit("t", "insert_blocks", page_id="pg", block_id="h-info", text="시험일: 공식 일정 확인\n**응시료**")
    assert p["after"] == "제목 h-info" and p["target_title"] == "정보처리기사 준비"
    r = nt.edit("t", "insert_blocks", page_id="pg", block_id="h-info", text="\n".join(f"줄{i}" for i in range(150)))
    assert pages["pg"][0] == "h-info" and pages["pg"][1:151] == [f"new{i}" for i in range(1, 151)]  # 제목 바로 아래, 순서 그대로
    assert pages["pg"][151:] == ["old", "h-subj"] and r["inserted"] == [f"new{i}" for i in range(1, 151)]
    second = [b for m, _, b in calls if m == "PATCH"][1]
    assert second["position"]["after_block"]["id"] == "new100"  # 두 번째 묶음은 첫 묶음 끝 뒤에
    nt.edit("t", "insert_blocks", page_id="pg", text="끝에")
    assert pages["pg"][-1] == "new151"
    with pytest.raises(nt.InputError):
        nt.edit("t", "insert_blocks", page_id="pg", block_id="not-on-page", text="x")  # 다른 페이지 블록 뒤에는 못 넣음
    with pytest.raises(nt.InputError):
        nt.preview_edit("t", "insert_blocks", page_id="pg", text="   ")


def test_insert_blocks_endpoint_is_conditional_like_add_row(monkeypatch):
    monkeypatch.setattr(PA, "recently_used_web_tool", lambda user: False)
    assert _real_needs_confirmation(users.User("uid-a", "", None), "notion_edit", "insert_blocks") is False
    monkeypatch.setattr(PA, "recently_used_web_tool", lambda user: True)
    assert _real_needs_confirmation(users.User("uid-a", "", None), "notion_edit", "insert_blocks") is True


def test_move_blocks_to_a_chosen_spot(monkeypatch):
    pages = {"src": ["b1"], "dst": ["h-info", "x"]}
    _fake_blocks(monkeypatch, pages)
    monkeypatch.setattr(nt, "_own_block", lambda token, page_id, bid: {
        "id": bid, "type": "paragraph", "has_children": False, "paragraph": {"rich_text": [{"text": {"content": "옮길 글"}}]}}
        if bid in pages[page_id] else (_ for _ in ()).throw(nt.InputError("not on page")))
    r = nt.move("t", "dst", from_page_id="src", block_ids=["b1"], after_block_id="h-info")
    assert pages == {"src": [], "dst": ["h-info", "new1", "x"]} and r["after_block_id"] == "h-info"


def test_insert_blocks_at_page_top(monkeypatch):
    pages = {"pg": ["h-info", "old"]}
    calls = _fake_blocks(monkeypatch, pages)
    assert nt.preview_edit("t", "insert_blocks", page_id="pg", block_id="START", text="x")["after"] == "(페이지 맨 위)"
    nt.edit("t", "insert_blocks", page_id="pg", block_id="start", text="\n".join(f"줄{i}" for i in range(120)))
    assert pages["pg"][:120] == [f"new{i}" for i in range(1, 121)] and pages["pg"][120:] == ["h-info", "old"]
    bodies = [b for m, _, b in calls if m == "PATCH"]
    assert bodies[0]["position"] == {"type": "start"} and bodies[1]["position"]["after_block"]["id"] == "new100"
