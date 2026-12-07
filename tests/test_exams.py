"""등록한 시험 일정 (app/exams.py): 노션 '시험' DB 읽기, 공식 일정 비교, 이름당 하루 한 번 조회 (네트워크·DB 없음)."""
from datetime import date

import pytest

from app import exams as EX
from app import notion_connect as nc
from app.users import User

U = User("15b25ed1-8291-4963-8cbb-2da3e83c4e03", "", None)


@pytest.fixture(autouse=True)
def stored_ds(monkeypatch):
    """notion_connections.records_*·exams_* 대신 메모리: 기억한 일정 DB (data_source_id, database_id). 시험 DB도 따로 기억."""
    box = {"ds": None, "db": None}
    boxes = {"records": box, "exams": {"ds": None, "db": None}}
    def get(user, kind="records"): return boxes[kind]["ds"]
    def put(user, db, ds, kind="records"): boxes[kind].update(ds=ds, db=db)
    monkeypatch.setattr(EX, "_stored_ds", get)
    monkeypatch.setattr(EX, "_store_ds", put)
    return box


def _title(s): return [{"plain_text": s}]


def test_list_exams_reads_rows_and_adds_link_column(monkeypatch):
    calls = []
    props = {"시험": {"type": "title"}, "시험일": {"type": "date"}, "접수 기간": {"type": "date"}}

    def call(token, method, path, body=None):
        calls.append((method, path, body))
        if path == "/search":
            return {"results": [{"object": "data_source", "id": "ds1", "title": _title("시험"), "properties": props},
                                {"object": "data_source", "id": "ds2", "title": _title("시험"), "properties": {"이름": {"type": "title"}}},
                                {"object": "data_source", "id": "ds3", "title": _title("할 일 · Career Copilot")}]}
        if path == "/data_sources/ds1/query":
            return {"results": [
                {"id": "p1", "url": "https://notion/p1", "properties": {
                    "시험": {"title": _title(" 정보처리기사  ")}, "종류": {"select": {"name": "자격증"}},
                    "접수 기간": {"date": {"start": "2026-11-20", "end": "2026-11-23"}}, "시험일": {"date": {"start": "2026-12-06"}},
                    "결과 발표": {"date": None}, "링크": {"url": "https://www.q-net.or.kr"}}},
                {"id": "p2", "properties": {"시험": {"title": []}}}]}  # 제목 없는 줄은 뺀다
        return {}

    monkeypatch.setattr(EX.todo, "_call", call)
    items = EX.list_exams(U, "ntn")["items"]
    assert items == [{"id": "p1", "title": "정보처리기사", "kind": "자격증", "reg": {"start": "2026-11-20", "end": "2026-11-23"},
                      "exam": {"start": "2026-12-06", "end": "2026-12-06"}, "result": None, "link": "https://www.q-net.or.kr",
                      "url": "https://notion/p1"}]
    assert ("PATCH", "/data_sources/ds1", {"properties": {"링크": {"url": {}}}}) in calls  # 예전 DB에 링크 칸 추가
    assert not any(p.startswith("/data_sources/ds2") for _, p, _ in calls)  # 시험일 칸 없는 다른 '시험' DB는 무시


ITEM = {"qualification": "정보처리기사", "year": 2026, "round": 3, "phase": "실기",
        "reg_regular": {"start": "2026-09-22", "end": "2026-09-25"}, "reg_additional": None, "reg_period_unsplit": None,
        "exam": {"start": "2026-11-01", "end": "2026-11-21"}, "pass_announce": {"start": "2026-12-12", "end": "2026-12-12"}}


def test_diff_reports_date_changes_and_new_rounds_only():
    moved = {**ITEM, "exam": {"start": "2026-11-08", "end": "2026-11-21"}}
    new_round = {**ITEM, "round": 4, "exam": {"start": "2027-03-01", "end": "2027-03-01"}}
    assert EX.diff([ITEM], [ITEM]) == []
    assert EX.diff([ITEM], [moved]) == ["정보처리기사 2026년 3회 실기 시험일: 11/01~11/21 → 11/08~11/21"]
    assert EX.diff([ITEM], [ITEM, new_round]) == ["정보처리기사 2026년 4회 실기 새 일정 공지: 시험일 03/01"]
    assert EX.diff([ITEM, new_round], [ITEM]) == []  # 빠진 회차는 알리지 않음


class WatchDB:
    def __init__(self): self.rows = {}
    def __call__(self, method, path, json=None, **kw):
        from urllib.parse import unquote
        if method == "GET":
            name = unquote(path.split("name=eq.")[1].split("&")[0])
            return [dict(self.rows[name])] if name in self.rows else []
        if method == "POST":
            self.rows[json["name"]] = dict(json)
            return [json]


@pytest.fixture
def watch(monkeypatch):
    db = WatchDB()
    monkeypatch.setattr(nc, "_db", db)
    return db


def test_check_baseline_then_once_a_day(watch, monkeypatch):
    seen = []
    official = {"v": [ITEM]}
    monkeypatch.setattr(EX, "official", lambda name, today: seen.append(today) or official["v"])
    d1, d2 = date(2026, 11, 14), date(2026, 11, 15)
    assert EX.check(" 정보처리기사 ", d1) == []  # 첫 조회: 기준만 저장
    assert watch.rows["정보처리기사"]["snapshot"] == [ITEM]
    official["v"] = [{**ITEM, "pass_announce": {"start": "2026-12-19", "end": "2026-12-19"}}]
    assert EX.check("정보처리기사", d1) == [] and len(seen) == 1  # 같은 날은 다시 조회하지 않음
    changes = EX.check("정보처리기사", d2)
    assert changes == ["정보처리기사 2026년 3회 실기 합격 발표: 12/12 → 12/19"] and len(seen) == 2
    assert EX.check("정보처리기사", d2) == changes and len(seen) == 2  # 같은 날 다른 사용자도 같은 변경을 받음
    assert EX.check("정보처리기사", date(2026, 11, 16)) == []


def test_check_not_covered_and_api_error(watch, monkeypatch):
    monkeypatch.setattr(EX, "official", lambda name, today: None)
    assert EX.check("TOEIC", date(2026, 11, 14)) == [] and watch.rows["TOEIC"]["snapshot"] is None
    monkeypatch.setattr(EX, "official", lambda name, today: (_ for _ in ()).throw(RuntimeError("API 오류")))
    with pytest.raises(RuntimeError):
        EX.check("정보처리기사", date(2026, 11, 14))
    assert "정보처리기사" not in watch.rows  # 실패한 날은 확인한 것으로 남기지 않아 다음에 다시 조회


def test_official_uses_this_and_next_year(monkeypatch):
    from app import main
    from app.main import ExamItem, ExamResponse
    asked = []

    def fake(name, year):
        asked.append(year)
        if year == 2027:
            return ExamResponse(status="no_result", reason="x", query={}, fetched_at="t")
        return ExamResponse(status="ok", reason="x", query={}, fetched_at="t", items=[ExamItem(**{**ITEM, "status": "접수 마감"})])

    monkeypatch.setattr(main, "_exam_schedule_year", fake)
    assert EX.official("정보처리기사", date(2026, 11, 14)) == [ITEM] and asked == [2026, 2027]  # status 같은 매일 바뀌는 칸은 저장 안 함
    monkeypatch.setattr(main, "_exam_schedule_year", lambda n, y: ExamResponse(status="no_result", reason="x", query={}, fetched_at="t"))
    assert EX.official("TOEIC", date(2026, 11, 14)) is None


def test_list_records_finds_schedule_db_by_columns(monkeypatch):
    """에이전트가 쓰는 '일정' DB: 제목이 비어 있어도 칸 구성(제목·날짜·구분)으로 찾고, 시험 구분은 exam=True."""
    sched = {"제목": {"type": "title"}, "날짜": {"type": "date"}, "구분": {"type": "select"}, "메모": {"type": "rich_text"}}

    def call(token, method, path, body=None):
        if path == "/search":
            return {"results": [{"object": "data_source", "id": "dsR", "title": [], "properties": sched},
                                {"object": "data_source", "id": "dsT", "properties": {"할 일": {"type": "title"}, "날짜": {"type": "date"}}},
                                {"object": "data_source", "id": "dsX", "in_trash": True, "properties": sched}]}
        assert path == "/data_sources/dsR/query" and body["filter"]["date"] == {"is_not_empty": True}
        row = lambda i, t, s, e, c: {"id": i, "url": f"https://notion/{i}", "properties": {  # noqa: E731
            "제목": {"title": _title(t)}, "날짜": {"date": {"start": s, "end": e}}, "구분": {"select": {"name": c} if c else None}}}
        return {"results": [row("r1", "토익 접수", "2026-11-18", "2026-11-26", "시험 접수"), row("r2", "필기시험", "2027-01-09", None, "시험"),
                            row("r3", "기출 풀기", "2026-11-20", None, "학습"), row("r4", "구분 없음", "2026-11-21", None, None),
                            {"id": "r5", "properties": {"제목": {"title": _title("날짜 없음")}, "날짜": {"date": None}}}]}

    monkeypatch.setattr(EX.todo, "_call", call)
    got = [(x["id"], x["date"], x["category"], x["exam"]) for x in EX.list_records(U, "ntn")["items"]]
    assert got == [("r1", {"start": "2026-11-18", "end": "2026-11-26"}, "시험 접수", True),  # 날짜순
                   ("r3", {"start": "2026-11-20", "end": "2026-11-20"}, "학습", False),
                   ("r4", {"start": "2026-11-21", "end": "2026-11-21"}, None, False),
                   ("r2", {"start": "2027-01-09", "end": "2027-01-09"}, "시험", True)]


def test_add_record_creates_db_when_missing_then_writes(monkeypatch):
    calls = []

    def call(token, method, path, body=None):
        calls.append((method, path, body))
        if path == "/search" and body["filter"]["value"] == "data_source":
            return {"results": []}  # 일정 DB 없음
        if path == "/search":
            return {"results": [{"id": "pg", "parent": {"type": "workspace"}, "properties": {"t": {"type": "title", "title": _title("내 공간")}}}]}
        if path == "/databases":
            return {"id": "db", "data_sources": [{"id": "dsN"}]}
        if path == "/data_sources/dsN":
            return {"properties": {"날짜": {"id": "d1"}}}
        if path == "/pages":
            return {"id": "p", "url": "https://notion/p"}
        return {}

    monkeypatch.setattr(EX.todo, "_call", call)
    r = EX.add_record(U, "ntn", " 정보처리기사  필기 ", "2026-12-01", "2026-12-03", "시험 접수", source="https://www.q-net.or.kr")
    assert r == {"saved": True, "url": "https://notion/p", "category": "시험 접수", "calendar": "exam", "created_in": "내 공간"}
    made = next(b for m, p, b in calls if p == "/databases")
    assert [o["name"] for o in made["initial_data_source"]["properties"]["구분"]["select"]["options"]] == ["할 일", "시험 접수", "시험", "성적 발표"]
    assert any(p == "/views" for _, p, _ in calls)
    page = next(b for m, p, b in calls if p == "/pages")["properties"]
    assert page["제목"]["title"][0]["text"]["content"] == "정보처리기사 필기"
    assert page["날짜"]["date"] == {"start": "2026-12-01", "end": "2026-12-03"} and page["구분"]["select"]["name"] == "시험 접수"


def test_add_record_uses_existing_db_and_skips_duplicates(monkeypatch):
    sched = {"제목": {"type": "title"}, "날짜": {"type": "date"}, "구분": {"type": "select"}}
    dup = {"v": []}
    wrote = []

    def call(token, method, path, body=None):
        if path == "/search":
            return {"results": [{"object": "data_source", "id": "dsR", "properties": sched}]}
        if path == "/data_sources/dsR/query":
            return {"results": dup["v"]}
        if method == "GET" and path == "/data_sources/dsR":  # 기억한 DB가 아직 쓸 수 있는지
            return {"id": "dsR"}
        if path == "/pages":
            wrote.append(body)
            return {"url": "https://notion/new"}
        raise AssertionError(path)  # DB를 새로 만들지 않는다

    monkeypatch.setattr(EX.todo, "_call", call)
    assert EX.add_record(U, "ntn", "기출 풀기", "2026-11-20", None, "할 일")["calendar"] == "todo"
    assert wrote[0]["properties"]["날짜"]["date"] == {"start": "2026-11-20"}
    dup["v"] = [{"url": "https://notion/old"}]
    assert EX.add_record(U, "ntn", "기출 풀기", "2026-11-20", None, "할 일") == {"saved": False, "duplicate": True, "url": "https://notion/old"}
    assert len(wrote) == 1
    for bad in (("", "2026-11-20", None, "할 일"), ("x", "11월 20일", None, "할 일"), ("x", "2026-11-20", "2026-11-19", "할 일"),
                ("x", "2026-11-20", None, "기타")):
        with pytest.raises(EX.UserError):
            EX.add_record(U, "ntn", *bad)


def test_preview_add_record_matches_add_record_without_writing(monkeypatch):
    """preview_add_record()는 add_record()와 같은 검증·중복 확인을 하지만 /pages POST는 하지 않는다."""
    sched = {"제목": {"type": "title"}, "날짜": {"type": "date"}, "구분": {"type": "select"}}
    dup = {"v": []}

    def call(token, method, path, body=None):
        if path == "/search":
            return {"results": [{"object": "data_source", "id": "dsR", "properties": sched}]}
        if path == "/data_sources/dsR/query":
            return {"results": dup["v"]}
        if method == "GET" and path == "/data_sources/dsR":
            return {"id": "dsR"}
        raise AssertionError(path)  # /pages를 부르면(실제로 썼으면) 실패

    monkeypatch.setattr(EX.todo, "_call", call)
    r = EX.preview_add_record(U, "ntn", "기출 풀기", "2026-11-20", None, "할 일", memo="1회차")
    assert r == {"duplicate": False, "title": "기출 풀기", "start": "2026-11-20", "end": None, "category": "할 일",
                "memo": "1회차", "source": None, "fee": None}
    dup["v"] = [{"url": "https://notion/old"}]
    assert EX.preview_add_record(U, "ntn", "기출 풀기", "2026-11-20", None, "할 일") == {"duplicate": True, "url": "https://notion/old"}
    with pytest.raises(EX.UserError):
        EX.preview_add_record(U, "ntn", "", "2026-11-20", None, "할 일")


def test_preview_edit_record_shows_current_values_without_writing(monkeypatch):
    writes = []
    monkeypatch.setattr(EX.todo, "_call", _sched_call([], writes))  # _sched_call은 PATCH를 writes에 기록만 함
    r = EX.preview_edit_record(U, "ntn", "update", RID, memo="응시료 결제함", memo_mode="append", start="2026-11-21")
    assert r["current"]["title"] == "기출 풀기" and r["current"]["date"] == {"start": "2026-11-20", "end": "2026-11-22"}
    assert r["changes"]["memo"] == "1회차\n응시료 결제함" and r["changes"]["date"] == {"start": "2026-11-21"}  # 시작일만 주면 하루짜리로
    r = EX.preview_edit_record(U, "ntn", "delete", RID)
    assert r == {"action": "delete", "current": {"title": "기출 풀기", "date": {"start": "2026-11-20", "end": "2026-11-22"},
                                                 "category": None, "memo": "1회차", "source": None, "fee": None}}
    with pytest.raises(EX.UserError):
        EX.preview_edit_record(U, "ntn", "update", RID, category="기타")
    assert not writes  # 미리보기만 했지 실제로 바꾸지는 않았다


def test_schedule_edit_always_pends_for_update_and_delete(monkeypatch):
    """notion_schedule_edit은 update·delete 둘 다 항상 확인을 거친다 — 방금 웹 도구를 안 썼어도."""
    from fastapi.testclient import TestClient
    from app import main
    from app import pending_actions as PA
    monkeypatch.setenv("SERVER_API_KEY", "k")
    monkeypatch.setattr(main, "_agent_notion", lambda t: (U, "ntn", None))
    monkeypatch.setattr(EX, "preview_edit_record", lambda *a: {"action": a[0], "current": {"title": "x"}})
    pended = []
    monkeypatch.setattr(PA, "create_pending", lambda user, kind, action, params, preview:
                        pended.append((kind, action)) or {"id": "pend-9"})
    write_called = []
    monkeypatch.setattr(EX, "edit_record", lambda *a: write_called.append(1))
    c = TestClient(main.app)
    for action in ("update", "delete"):
        r = c.post("/notion/schedule/edit", headers={"X-API-Key": "k"},
                   json={"agent_token": "t", "action": action, "record_id": RID, "title": "새 제목"}).json()
        assert r["status"] == "pending_confirmation"
    assert pended == [("notion_schedule_edit", "update"), ("notion_schedule_edit", "delete")] and not write_called


def test_schedule_tool_route(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from app import users
    monkeypatch.setenv("SERVER_API_KEY", "k")
    monkeypatch.setattr(main, "_agent_notion", lambda t: (U, "ntn", None))
    monkeypatch.setattr(EX, "preview_add_record", lambda *a: (_ for _ in ()).throw(users.UserError(400, "구분은 …")))
    monkeypatch.setattr(EX, "add_record", lambda *a: (_ for _ in ()).throw(users.UserError(400, "구분은 …")))
    c = TestClient(main.app)
    body = {"agent_token": "t", "title": "x", "start": "2026-11-20", "category": "기타"}
    r = c.post("/notion/schedule", json=body, headers={"X-API-Key": "k"})
    assert r.status_code == 200 and r.json() == {"status": "invalid", "reason": "구분은 …"}
    assert "notion_schedule_save" in str(c.get("/openapi.json").json()["paths"]["/notion/schedule"])


SCHED = {"제목": {"type": "title"}, "날짜": {"type": "date"}, "구분": {"type": "select"}}
RID = "a" * 32


def _sched_call(pages, writes, parent="dsR"):
    def call(token, method, path, body=None):
        if path == "/search":
            return {"results": [{"object": "data_source", "id": "dsR", "properties": SCHED}]}
        if path == "/data_sources/dsR/query":
            return {"results": pages}
        if method == "GET" and path == "/data_sources/dsR":
            return {"id": "dsR"}
        if method == "GET" and path == f"/pages/{RID}":
            return {"id": RID, "parent": {"data_source_id": parent}, "properties": {
                "제목": {"title": _title("기출 풀기")}, "날짜": {"date": {"start": "2026-11-20", "end": "2026-11-22"}},
                "메모": {"rich_text": _title("1회차")}}}
        if method == "PATCH":
            writes.append(body)
            return {"url": "https://notion/r"}
        raise AssertionError(path)
    return call


def test_schedule_for_agent_sorted_with_dday(monkeypatch):
    row = lambda i, t, s: {"id": i, "url": "u", "properties": {"제목": {"title": _title(t)}, "날짜": {"date": {"start": s}},  # noqa: E731
                                                               "구분": {"select": {"name": "할 일"}}, "메모": {"rich_text": []}}}
    monkeypatch.setattr(EX.todo, "_call", _sched_call([row("b", "나중", "2026-11-20"), row("a", "지난", "2026-11-10")], []))
    r = EX.schedule_for_agent(U, "ntn", date(2026, 11, 16))
    assert r["기준일"] == "2026-11-16" and r["총건수"] == 2
    assert [(x["record_id"], x["weekday"], x["d_day"], x["memo"]) for x in r["items"]] == [("a", "화", "D+6", None), ("b", "금", "D-4", None)]
    assert r["database"] == "found" and "reason" not in r
    monkeypatch.setattr(EX, "_record_sources", lambda token: [])  # DB를 못 찾음 ≠ 비어 있음
    monkeypatch.setattr(EX, "_record_ds", lambda user, token, create=False: (None, None))
    r = EX.schedule_for_agent(U, "ntn", date(2026, 11, 16))
    assert r["database"] == "not_found" and r["총건수"] == 0 and "찾지 못했습니다" in r["reason"]
    monkeypatch.setattr(EX, "_record_ds", lambda user, token, create=False: ("dsR", None))
    monkeypatch.setattr(EX.todo, "_call", _sched_call([], []))
    r = EX.schedule_for_agent(U, "ntn", date(2026, 11, 16))
    assert r["database"] == "found" and r["총건수"] == 0 and "reason" not in r


def test_edit_record_update_delete_and_ownership(monkeypatch):
    writes = []
    monkeypatch.setattr(EX.todo, "_call", _sched_call([], writes))
    r = EX.edit_record(U, "ntn", "update", RID, memo="응시료 결제함", memo_mode="append", start="2026-11-21")
    assert r["updated"] == ["날짜", "메모"]
    props = writes[-1]["properties"]
    assert props["메모"]["rich_text"][0]["text"]["content"] == "1회차\n응시료 결제함"
    assert props["날짜"]["date"] == {"start": "2026-11-21"}  # 시작일만 말하면 하루짜리로
    assert EX.edit_record(U, "ntn", "delete", RID) == {"deleted": True, "title": "기출 풀기"} and writes[-1] == {"in_trash": True}
    for bad in ({"action": "move"}, {"action": "update"}, {"action": "update", "category": "기타"}, {"action": "update", "end": "2026-11-01"}):
        with pytest.raises(EX.UserError):
            EX.edit_record(U, "ntn", record_id=RID, **bad)
    n = len(writes)
    monkeypatch.setattr(EX.todo, "_call", _sched_call([], writes, parent="other-db"))  # 일정 DB가 아닌 페이지
    with pytest.raises(EX.UserError) as e:
        EX.edit_record(U, "ntn", "delete", RID)
    assert e.value.status == 404 and len(writes) == n
    with pytest.raises(EX.UserError):
        EX.edit_record(U, "ntn", "delete", "../pages")



def test_record_db_is_remembered_and_recovered(monkeypatch, stored_ds):
    """처음 찾은 DB를 기억하고, 그 뒤엔 다른 일정 DB가 보여도 기억한 것만. 지워지면 잊고 다시 찾는다."""
    state = {"search": [("dsA", "dbA"), ("dsB", "dbB")], "trashed": set(), "searches": 0}

    def call(token, method, path, body=None):
        if path == "/search":
            state["searches"] += 1
            return {"results": [{"object": "data_source", "id": ds, "parent": {"database_id": db}, "properties": SCHED}
                                for ds, db in state["search"]]}
        if method == "GET" and path.startswith("/data_sources/"):
            ds = path.rsplit("/", 1)[1]
            return {"id": ds, "in_trash": ds in state["trashed"]}
        if path.endswith("/query"):
            return {"results": []}
        raise AssertionError(path)

    monkeypatch.setattr(EX.todo, "_call", call)
    assert EX._record_ds(U, "ntn") == ("dsA", None) and stored_ds == {"ds": "dsA", "db": "dbA"}
    state["search"] = [("dsB", "dbB"), ("dsA", "dbA")]  # 검색 순서가 바뀌어도
    assert EX._record_ds(U, "ntn") == ("dsA", None) and state["searches"] == 1  # 기억한 것, 다시 검색 안 함
    state["trashed"].add("dsA")
    state["search"] = [("dsB", "dbB")]
    assert EX._record_ds(U, "ntn") == ("dsB", None) and stored_ds["ds"] == "dsB"  # 휴지통 → 다시 찾음
    state["search"] = []
    state["trashed"].add("dsB")
    assert EX._record_ds(U, "ntn") == (None, None) and stored_ds["ds"] is None  # 만들지는 않는다 (조회)
    assert EX.list_records(U, "ntn") == {"items": [], "databases": 0}


def test_add_record_writes_fee_column_adding_it_to_old_db(monkeypatch):
    props = {"제목": {"type": "title"}, "날짜": {"type": "date"}, "구분": {"type": "select"}}
    calls = []

    def call(token, method, path, body=None):
        calls.append((method, path, body))
        if path == "/search":
            return {"results": [{"object": "data_source", "id": "dsR", "properties": props}]}
        if path == "/data_sources/dsR/query":
            return {"results": []}
        if method == "GET" and path == "/data_sources/dsR":
            return {"id": "dsR", "properties": props}
        if method == "PATCH" and path == "/data_sources/dsR":
            props.update(body["properties"])
            return {}
        return {"url": "https://notion/new"}

    monkeypatch.setattr(EX.todo, "_call", call)
    EX.add_record(U, "ntn", "정보처리기사 필기 접수", "2027-01-10", None, "시험 접수", fee="응시료 19,400원 · 자격증 발급 3,100원")
    assert ("PATCH", "/data_sources/dsR", {"properties": {"응시료": {"rich_text": {}}}}) in calls  # 예전 DB엔 칸을 만든다
    page = next(b for m, p, b in calls if p == "/pages")["properties"]
    assert page["응시료"]["rich_text"][0]["text"]["content"] == "응시료 19,400원 · 자격증 발급 3,100원"
    props["응시료"] = {"type": "number"}  # 사용자가 숫자 칸으로 바꿔 둔 경우
    calls.clear()
    EX.add_record(U, "ntn", "정보처리기사 실기 접수", "2027-03-10", None, "시험 접수", fee="22,600원")
    assert next(b for m, p, b in calls if p == "/pages")["properties"]["응시료"] == {"number": 22600}
    assert not any(m == "PATCH" for m, *_ in calls)
