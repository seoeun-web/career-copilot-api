"""노션 기록 모으기 (app/notion_profile.py, /notion/context): 제목과 상관없이 넓게 찾고 본문을 하위 블록까지 읽는다 (네트워크 없음)."""
import pytest

from app import notion_profile as npf
from app import notion_templates as nt


def _page(pid, title, edited, parent="workspace", parent_id=None, by="person-1"):
    par = {"type": parent, **({parent: parent_id} if parent_id else {})}
    return {"id": pid, "url": f"https://notion.so/{pid}", "last_edited_time": edited, "parent": par,
            "created_by": {"object": "user", "id": by},
            "properties": {"title": {"type": "title", "title": [{"plain_text": title}]}}}


def _txt(bid, kind, text, children=False):
    return {"id": bid, "type": kind, "has_children": children, kind: {"rich_text": [{"plain_text": text}]}}


PAGES = [_page("p-other", "장보기 목록", "2026-11-30T00:00:00Z"),
         _page("p-prof", "My Profile", "2026-10-01T00:00:00Z"),
         _page("p-intro", "자기 소개", "2026-09-01T00:00:00Z", parent="page_id", parent_id="p-prof"),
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
        if path == "/blocks/col-1":  # 컬럼 안 페이지의 상위 블록 → My Profile
            return {"parent": {"type": "page_id", "page_id": "p-prof"}}
        if path.startswith("/pages/"):
            pid = path.split("/")[2]
            found = next((p for p in PAGES if p["id"] == pid), None)
            if not found:
                raise nt.NotionError(404, "object_not_found", "x")
            return found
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


def test_record_page_scopes_to_subtree(calls):
    PAGES.append(_page("p-col", "활동 상세", "2026-11-29T00:00:00Z", parent="block_id", parent_id="col-1"))
    try:
        r = npf.collect("ntn_A", root_id="pprof")  # 하이픈 없는 id도 같은 페이지
        # 지정한 My Profile이 맨 앞, 그 하위(자기 소개, 컬럼 안 활동 상세)만. 장보기 목록은 빠진다
        assert [i["title"] for i in r["items"]] == ["My Profile", "자기 소개", "활동 상세"]
        assert r["record_page_set"] and "「My Profile」" in r["reason"]
    finally:
        PAGES.pop()


def test_missing_record_page_falls_back(calls):
    r = npf.collect("ntn_A", root_id="gone")
    assert r["read"] == 3 and not r["record_page_set"] and "다시 지정" in r["reason"]


def test_agent_made_pages_excluded_without_record_page(calls):
    PAGES.append(_page("p-note", "SQL JOIN 정리", "2026-11-30T00:00:00Z", by="bot-9"))
    try:
        r = npf.collect("ntn_A", bot_id="bot-9")
        assert "SQL JOIN 정리" not in [i["title"] for i in r["items"]]
        assert "에이전트가 만든 페이지 1개" in r["reason"] and "notion_profile_page_set" in r["reason"]
        # 지정한 기록 페이지 아래에 있으면 사용자가 둔 것이라 그대로 읽는다
        PAGES[-1]["parent"] = {"type": "page_id", "page_id": "p-prof"}
        r = npf.collect("ntn_A", root_id="p-prof", bot_id="bot-9")
        assert "SQL JOIN 정리" in [i["title"] for i in r["items"]]
    finally:
        PAGES.pop()


def test_page_info(calls):
    assert npf.page_info("ntn_A", "p-prof")["page"]["title"] == "My Profile"
    PAGES.append(_page("r-2", "행", "2026-01-01T00:00:00Z", parent="data_source_id", parent_id="ds"))
    try:
        with pytest.raises(nt.InputError):
            npf.page_info("ntn_A", "r-2")
    finally:
        PAGES.pop()


# ---- 서버 도구 (/notion/context, /notion/pages 안내 문구) ----
def _client(monkeypatch):
    from fastapi.testclient import TestClient
    from app import notion_connect as nc
    from app import users
    from app.main import app
    monkeypatch.setenv("SERVER_API_KEY", "server-key")
    monkeypatch.setenv("AGENT_TOKEN_SECRET", "s" * 40)
    monkeypatch.setattr(nc, "token_for", lambda user: {"uid-a": "ntn_A"}[user.id])
    monkeypatch.setattr(nc, "profile_settings", lambda user: {})
    return TestClient(app), users.make_agent_token(users.User("uid-a", "", None))[0]


def test_context_endpoint(calls, monkeypatch):
    c, tok = _client(monkeypatch)
    K = {"X-API-Key": "server-key"}
    r = c.get("/notion/context", headers=K, params={"agent_token": tok, "page_ids": "p-intro, p-prof"}).json()
    assert r["status"] == "ok" and r["read"] == 2 and r["reason"].startswith("기록 후보 페이지 3개 중 2개")
    r = c.get("/notion/context", headers=K, params={"agent_token": tok, "page_ids": "nope"}).json()
    assert r["status"] == "invalid"
    spec = c.get("/openapi.json").json()
    ops = {op["operationId"] for item in spec["paths"].values() for op in item.values()}
    assert {"notion_user_context", "notion_profile_page_get", "notion_profile_page_set"} <= ops


def test_pages_empty_query_reason_explains_title_match(monkeypatch):
    c, tok = _client(monkeypatch)
    monkeypatch.setattr(nt, "request", lambda *a, **k: {"results": []})
    K = {"X-API-Key": "server-key"}
    r = c.get("/notion/pages", headers=K, params={"agent_token": tok, "query": "프로필"}).json()
    assert "제목 글자만" in r["reason"] and "notion_user_context" in r["reason"] and "하나도 허용하지" not in r["reason"]
    r = c.get("/notion/pages", headers=K, params={"agent_token": tok}).json()
    assert "하나도 허용하지" in r["reason"]


def test_profile_page_tools(calls, monkeypatch):
    from app import notion_connect as nc
    c, tok = _client(monkeypatch)
    saved = {"pid": None}
    monkeypatch.setattr(nc, "profile_settings", lambda user: {"profile_page_id": saved["pid"], "bot_id": "bot-9"})
    monkeypatch.setattr(nc, "set_profile_page", lambda user, pid: saved.__setitem__("pid", pid))
    K = {"X-API-Key": "server-key"}
    r = c.get("/notion/profile-page", headers=K, params={"agent_token": tok}).json()
    assert r["status"] == "ok" and r["page"] is None
    r = c.post("/notion/profile-page", headers=K, json={"agent_token": tok, "page_id": "p-prof"}).json()
    assert r["status"] == "ok" and r["page"]["title"] == "My Profile" and saved["pid"] == "p-prof"
    r = c.get("/notion/context", headers=K, params={"agent_token": tok}).json()
    assert [i["title"] for i in r["items"]] == ["My Profile", "자기 소개"] and r["record_page_set"]
    r = c.get("/notion/profile-page", headers=K, params={"agent_token": tok}).json()
    assert r["page"]["title"] == "My Profile"
    r = c.post("/notion/profile-page", headers=K, json={"agent_token": tok, "page_id": "nope"}).json()
    assert r["status"] == "no_access" and saved["pid"] == "p-prof"  # 못 여는 페이지는 저장하지 않음
    r = c.post("/notion/profile-page", headers=K, json={"agent_token": tok, "page_id": ""}).json()
    assert r["status"] == "ok" and saved["pid"] is None


def test_context_survives_missing_column(calls, monkeypatch):
    """마이그레이션 전(열 없음)이나 DB 오류여도 기록 읽기는 된다."""
    from app import notion_connect as nc
    from app import users
    c, tok = _client(monkeypatch)

    def boom(user):
        raise users.UserError(503, "노션 연결 정보 저장소 오류 (HTTP 400)")
    monkeypatch.setattr(nc, "profile_settings", boom)
    r = c.get("/notion/context", headers={"X-API-Key": "server-key"}, params={"agent_token": tok}).json()
    assert r["status"] == "ok" and r["read"] == 3


EXTRA_PAGES = [_page("p-a", "이력 정리", "2026-11-01T00:00:00Z"), _page("p-b", "자기소개서 초안", "2026-08-01T00:00:00Z"),
               _page("p-tpl", "Getting Started", "2026-12-01T00:00:00Z"),
               _page("p-smp", "포트폴리오", "2026-12-02T00:00:00Z")]
EXTRA_BLOCKS = {
    "p-a": [_txt("a1", "paragraph", "목표 직무: 데이터 분석가"), _txt("a2", "paragraph", "전공: 통계학과"),
            _txt("a3", "paragraph", "학년: 3학년")],
    "p-b": [_txt("b1", "bulleted_list_item", "희망 직무 : 서비스 기획"), _txt("b2", "paragraph", "전공: 통계학"),
            _txt("b3", "paragraph", "학년: 4")],
    "p-tpl": [_txt("t1", "paragraph", "목표 직무: 마케터")],
    "p-smp": [_txt("s1", "callout", "[예시] 이 페이지는 샘플 데이터입니다"), _txt("s2", "paragraph", "전공: 경영학")],
}


@pytest.fixture
def extra(calls, monkeypatch):
    monkeypatch.setitem(globals(), "PAGES", PAGES + EXTRA_PAGES)  # calls의 가짜 노션이 읽는 이 모듈의 전역
    monkeypatch.setitem(globals(), "BLOCKS", {**BLOCKS, **EXTRA_BLOCKS})
    return calls


def test_conflicts_between_pages(extra):
    r = npf.collect("ntn_A")
    c = {x["field"]: x["values"] for x in r["conflicts"]}
    assert {v["value"] for v in c["목표 직무"]} == {"데이터 분석가", "서비스 기획"}  # 샘플·템플릿의 '마케터'는 빼고
    assert {v["value"] for v in c["학년"]} == {"3학년", "4"}
    assert "전공" not in c  # 통계학과 = 통계학
    assert c["목표 직무"][0]["pages"] in (["이력 정리"], ["자기소개서 초안"]) and "conflicts" in r["reason"]


def test_samples_go_to_skipped(extra):
    r = npf.collect("ntn_A")
    read = [i["title"] for i in r["items"]]
    assert "Getting Started" not in read and "포트폴리오" not in read
    why = {s["title"]: s.get("skip_reason") for s in r["skipped"]}
    assert "제목" in why["Getting Started"] and "본문" in why["포트폴리오"]
    assert "My Profile" in read  # '예시 자격 3급'처럼 본문에 낱말만 있으면 샘플이 아님


def test_sample_title_ranked_last(extra, monkeypatch):
    monkeypatch.setattr(npf, "MAX_PAGES", 5)
    r = npf.collect("ntn_A")  # 최근 수정이 가장 늦어도 템플릿 제목은 맨 뒤라 읽지 않는다
    assert r["skipped"][-1]["title"] == "Getting Started" and "skip_reason" not in r["skipped"][-1]


def test_sample_requested_by_page_ids_is_flagged_not_dropped(extra):
    r = npf.collect("ntn_A", page_ids=["p-smp"])
    assert r["items"][0]["page_id"] == "p-smp" and r["items"][0]["sample"] and "sample로 표시" in r["reason"]


def test_no_conflicts_field_empty(calls):
    assert npf.collect("ntn_A")["conflicts"] == []
