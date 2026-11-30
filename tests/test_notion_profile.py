"""노션 기록 모으기 (app/notion_profile.py, /notion/context): 제목과 상관없이 넓게 찾고 본문을 하위 블록까지 읽는다 (네트워크 없음)."""
import pytest

from app import notion_profile as npf
from app import notion_templates as nt


def _page(pid, title, edited, parent="page_id"):
    return {"id": pid, "url": f"https://notion.so/{pid}", "last_edited_time": edited, "parent": {"type": parent},
            "properties": {"title": {"type": "title", "title": [{"plain_text": title}]}}}


def _txt(bid, kind, text, children=False):
    return {"id": bid, "type": kind, "has_children": children, kind: {"rich_text": [{"plain_text": text}]}}


PAGES = [_page("p-other", "장보기 목록", "2026-11-30T00:00:00Z"),
         _page("p-prof", "My Profile", "2026-10-01T00:00:00Z"),
         _page("p-intro", "자기 소개", "2026-09-01T00:00:00Z"),
         _page("r-1", "일정 행", "2026-11-30T00:00:00Z", parent="data_source_id")]
BLOCKS = {
    "p-prof": [_txt("h", "heading_2", "활동"), _txt("t1", "toggle", "봉사", children=True),
               {"id": "tb", "type": "table", "has_children": True, "table": {}},
               {"id": "db1", "type": "child_database", "has_children": False, "child_database": {"title": "경험"}},
               {"id": "cp", "type": "child_page", "has_children": True, "child_page": {"title": "상세"}}],
    "t1": [_txt("x", "paragraph", "학습 멘토링 봉사 " + "가" * 100)],  # 80자를 넘는 토글 안 글
    "tb": [{"id": "r", "type": "table_row", "table_row": {"cells": [[{"plain_text": "자격증"}], [{"plain_text": "예시 자격 3급"}]]}}],
    "p-intro": [_txt("a", "paragraph", "소개 글"), _txt("b", "to_do", "포트폴리오 정리")],
}


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def req(token, method, path, body=None):
        seen.append((token, method, path.split("?")[0]))
        if path == "/search":
            return {"results": PAGES}
        if path == "/databases/db1":
            return {"data_sources": [{"id": "ds1"}]}
        if path == "/data_sources/ds1/query":
            return {"results": [{"properties": {
                "이름": {"type": "title", "title": [{"plain_text": "청소년 프로그램 보조"}]},
                "기간": {"type": "date", "date": {"start": "2025-03-01", "end": "2025-12-20"}},
                "연결": {"type": "relation", "relation": [{"id": "zz"}]}}}], "has_more": True}
        if path.startswith("/blocks/") and path.split("?")[0].endswith("/children"):
            bid = path.split("/")[2]
            if bid == "boom":
                raise nt.NotionError(404, "object_not_found", "x")
            return {"results": BLOCKS.get(bid, [])}
        raise AssertionError(path)
    monkeypatch.setattr(nt, "request", req)
    return seen


def test_reads_pages_regardless_of_title_language(calls):
    r = npf.collect("ntn_A")
    # '자기 소개'(자기소개·소개 2점) → 'My Profile'(1점) → 나머지는 최근 수정 순. 데이터베이스 행은 뺀다
    assert [i["title"] for i in r["items"]] == ["자기 소개", "My Profile", "장보기 목록"]
    assert r["total_allowed"] == 3 and r["read"] == 3 and r["skipped"] == []
    prof = r["items"][1]["content"]
    assert "## 활동" in prof and "학습 멘토링 봉사 " + "가" * 100 in prof  # 토글 안, 80자 넘게 그대로
    assert "자격증 | 예시 자격 3급" in prof  # 표
    assert "이름: 청소년 프로그램 보조 / 기간: 2025-03-01~2025-12-20" in prof and "zz" not in prof  # DB 행, relation 제외
    assert "앞 30개만" in prof and "[하위 페이지] 상세" in prof
    assert not any(p == "/blocks/cp/children" for *_, p in calls)  # 하위 페이지는 따로 목록에 나오므로 파고들지 않음
    assert "[ ] 포트폴리오 정리" in r["items"][0]["content"]
    assert {t for t, *_ in calls} == {"ntn_A"}


def test_focus_puts_matching_titles_first(calls):
    assert npf.collect("ntn_A", focus="장보기 목록")["items"][0]["title"] == "장보기 목록"


def test_limits_and_skipped(calls, monkeypatch):
    monkeypatch.setattr(npf, "MAX_PAGES", 1)
    r = npf.collect("ntn_A")
    assert r["read"] == 1 and [s["title"] for s in r["skipped"]] == ["My Profile", "장보기 목록"]
    assert "기록 없음" in r["reason"]
    monkeypatch.setattr(npf, "MAX_PAGES", 8)
    monkeypatch.setattr(npf, "TOTAL_CHARS", 10)
    r = npf.collect("ntn_A")
    assert sum(len(i["content"]) for i in r["items"]) <= 10 and r["items"][0]["truncated"]


def test_page_ids_and_errors(calls, monkeypatch):
    r = npf.collect("ntn_A", page_ids=["pprof"])  # 하이픈·대소문자 무시
    assert [i["page_id"] for i in r["items"]] == ["p-prof"]
    with pytest.raises(nt.InputError):
        npf.collect("ntn_A", page_ids=["nope"])
    PAGES.append(_page("boom", "프로필 2", "2026-01-01T00:00:00Z"))
    try:
        r = npf.collect("ntn_A")
        bad = next(i for i in r["items"] if i["page_id"] == "boom")
        assert bad["error"].startswith("읽지 못함") and len(r["items"]) == 4
    finally:
        PAGES.pop()


def test_no_allowed_pages(monkeypatch):
    monkeypatch.setattr(nt, "request", lambda *a, **k: {"results": []})
    r = npf.collect("ntn_A")
    assert r["read"] == 0 and "허용된 페이지가 없습니다" in r["reason"]


# ---- 서버 도구 (/notion/context, /notion/pages 안내 문구) ----
def _client(monkeypatch):
    from fastapi.testclient import TestClient
    from app import notion_connect as nc
    from app import users
    from app.main import app
    monkeypatch.setenv("SERVER_API_KEY", "server-key")
    monkeypatch.setenv("AGENT_TOKEN_SECRET", "s" * 40)
    monkeypatch.setattr(nc, "token_for", lambda user: {"uid-a": "ntn_A"}[user.id])
    return TestClient(app), users.make_agent_token(users.User("uid-a", "", None))[0]


def test_context_endpoint(calls, monkeypatch):
    c, tok = _client(monkeypatch)
    K = {"X-API-Key": "server-key"}
    r = c.get("/notion/context", headers=K, params={"agent_token": tok, "page_ids": "p-intro, p-prof"}).json()
    assert r["status"] == "ok" and r["read"] == 2 and r["reason"].startswith("허용된 페이지 3개 중 2개")
    r = c.get("/notion/context", headers=K, params={"agent_token": tok, "page_ids": "nope"}).json()
    assert r["status"] == "invalid"
    spec = c.get("/openapi.json").json()
    ops = {op["operationId"] for item in spec["paths"].values() for op in item.values()}
    assert "notion_user_context" in ops


def test_pages_empty_query_reason_explains_title_match(monkeypatch):
    c, tok = _client(monkeypatch)
    monkeypatch.setattr(nt, "request", lambda *a, **k: {"results": []})
    K = {"X-API-Key": "server-key"}
    r = c.get("/notion/pages", headers=K, params={"agent_token": tok, "query": "프로필"}).json()
    assert "제목 글자만" in r["reason"] and "notion_user_context" in r["reason"] and "하나도 허용하지" not in r["reason"]
    r = c.get("/notion/pages", headers=K, params={"agent_token": tok}).json()
    assert "하나도 허용하지" in r["reason"]
