"""커리어 브리핑 홈 API (app/briefing.py): users._req 자리에 PostgREST를 흉내 내는 가짜 DB (네트워크 없음).
실제 RLS·제약은 tests/test_supabase_rls.py (SUPABASE_LIVE_TESTS=1)에서 확인한다."""
from datetime import datetime
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app import briefing as B
from app import news as NEWS
from app import users
from app.main import app
from app.sources import KST

A = users.User("uid-a", "a@example.invalid", "tok-a")
H = {"Authorization": "Bearer tok-a"}
c = TestClient(app)
F1, F2, F3, F4 = (f"00000000-0000-0000-0000-00000000000{i}" for i in range(1, 5))
NAMES = {F1: "AI·개발", F2: "간호", F3: "공무원", F4: "디자인"}


class FakeDB:
    """user_interests 행과 position 제약(1~3, 사용자 안에서 중복 금지 — 문장 끝 검사)을 흉내 낸다."""

    def __init__(self):
        self.rows, self.calls, self.briefings, self.deep, self.rpc_error = [], [], [], [], None

    def __call__(self, user, method, path, prefer="return=representation", json=None):
        assert user is A
        u = urlparse(path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        self.calls.append((method, u.path, q.get("on_conflict"), prefer))
        eq = lambda k: (q.get(k) or "")[3:] if (q.get(k) or "").startswith("eq.") else None
        if u.path == "fields":
            return [{"id": f, "name": n, "slug": f[-1]} for f, n in NAMES.items()]
        if u.path == "user_interests":
            mine = [r for r in self.rows if r["user_id"] == eq("user_id")] if eq("user_id") else self.rows
            if method == "GET":
                return [{**{k: r[k] for k in ("field_id", "position", "items", "synonyms", "synonyms_auto")},
                         "updated_at": "t", "fields": {"name": NAMES[r["field_id"]]}} for r in sorted(mine, key=lambda r: r["position"])]
            if method == "PATCH":
                for r in mine:
                    if r["field_id"] == eq("field_id"):
                        r.update(json)
                return []
            if method == "DELETE":
                self.rows = [r for r in self.rows if not (r["user_id"] == eq("user_id") and r["field_id"] == eq("field_id"))]
                return None
            if method == "POST":
                new = [dict(r) for r in self.rows]
                for row in json if isinstance(json, list) else [json]:
                    old = next((r for r in new if (r["user_id"], r["field_id"]) == (row["user_id"], row["field_id"])), None)
                    if old and q.get("on_conflict") == "user_id,field_id":
                        old.update(row)
                    elif old:
                        raise users.UserError(400, "저장 실패: duplicate key value violates unique constraint user_interests_pkey")
                    else:
                        new.append({"synonyms": {}, "synonyms_auto": {}, "position": 1, **row})
                positions = [(r["user_id"], r["position"]) for r in new]
                if any(not 1 <= p <= 3 for _, p in positions) or len(set(positions)) != len(positions):
                    raise users.UserError(400, "저장 실패: violates user_interests position constraint")
                self.rows = new
                return None
        if u.path == "briefings":
            mine = [b for b in self.briefings if b["field_id"] == eq("field_id")]
            if eq("base_date"):
                return [b for b in mine if b["base_date"] == eq("base_date")]
            return [{"base_date": b["base_date"]} for b in sorted(mine, key=lambda b: b["base_date"], reverse=True)]
        if u.path == "deep_search_requests":
            return list(self.deep)
        if u.path == "rpc/request_deep_search":
            if self.rpc_error:
                raise users.UserError(400, f"저장 실패: {self.rpc_error}")
            self.deep.insert(0, {"item": json["p_item"], "status": "pending", "requested_at": datetime.now(KST).isoformat()})
            return {"id": "r1"}
        raise AssertionError(path)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(users, "verify_token", lambda t: A)
    d = FakeDB()
    monkeypatch.setattr(users, "_req", d)
    return d


def put(field, items, synonyms=None):
    return c.put(f"/home/briefing/interests/{field}", headers=H, json={"items": items, "synonyms": synonyms or {}})


def test_login_required():
    for m, p in (("GET", "/home/briefing/fields"), ("GET", "/home/briefing/interests"), ("PUT", "/home/briefing/order"),
                 ("GET", f"/home/briefing?field_id={F1}"), ("POST", "/home/briefing/deep-search")):
        assert c.request(m, p).status_code == 401
    assert "/home/briefing" not in c.get("/openapi.json").text


def test_fields_and_max_three_fields_in_free_positions(db):
    assert [f["name"] for f in c.get("/home/briefing/fields", headers=H).json()["items"]][0] == "AI·개발"
    for f in (F1, F2, F3):
        assert put(f, ["가", "나"]).status_code == 200
    r = put(F4, ["가", "나"])
    assert r.status_code == 409 and "3개까지" in r.json()["detail"]
    assert c.delete(f"/home/briefing/interests/{F2}", headers=H).status_code == 200
    items = put(F4, ["가", "나"]).json()["items"]  # 빈 2번 자리로
    assert [(i["field_id"], i["position"], i["field_name"]) for i in items] == [(F1, 1, "AI·개발"), (F4, 2, "디자인"), (F3, 3, "공무원")]


def test_clean_items_and_synonyms(db):
    r = put(F1, ["  신입   개발자 채용 ", "코딩테스트", "코딩테스트"],
            {"신입 개발자 채용": [" 신입 채용 ", "신입 채용", "신입 개발자 채용", ""], "빠진 항목": ["x"]}).json()["items"][0]
    assert r["items"] == ["신입 개발자 채용", "코딩테스트"]
    assert r["synonyms"] == {"신입 개발자 채용": ["신입 채용"]}  # 공백 정리·중복·항목 이름·빈 말·없는 항목 키 제거
    for items, syn, word in ((["가", "나", "다", "라", "마"], {}, "1~4개"), (["가", "x" * 31], {}, "30자"),
                             (["가", "나"], {"가": [str(i) for i in range(7)]}, "6개"), (["가", "나"], {"가": ["y" * 31]}, "30자")):
        res = put(F1, items, syn)
        assert res.status_code == 422 and word in res.json()["detail"], (items, res.json())
    assert c.put("/home/briefing/interests/not-a-uuid", headers=H, json={"items": ["가", "나"]}).status_code == 422


def test_auto_marks_survive_only_untouched_terms(db):
    put(F1, ["AI 서비스 기획", "코딩테스트"])
    db.rows[0]["synonyms"] = {"AI 서비스 기획": ["서비스 기획", "프로덕트 기획", "제품 기획"]}  # 주간 개인화가 채운 상태
    db.rows[0]["synonyms_auto"] = {"AI 서비스 기획": ["서비스 기획", "프로덕트 기획", "제품 기획"]}
    r = put(F1, ["AI 서비스 기획", "코딩테스트"],
            {"AI 서비스 기획": ["서비스 기획", "프로덕트 매니저", "PM"], "코딩테스트": ["코테"]}).json()["items"][0]
    # 남긴 자동 말만 자동, 고친 말(프로덕트 기획 → 프로덕트 매니저)·새 말은 사용자 것, 지운 말(제품 기획)은 사라짐
    assert r["synonyms_auto"] == {"AI 서비스 기획": ["서비스 기획"]}
    r = put(F1, ["코딩테스트", "알고리즘"], {"코딩테스트": ["코테"]}).json()["items"][0]  # 항목을 빼면 동의어·자동 표시도 함께
    assert r["synonyms"] == {"코딩테스트": ["코테"]} and r["synonyms_auto"] == {}


def test_save_fills_short_synonyms_with_auto_marks(db, monkeypatch):
    """키워드 하나만 저장해도 되고, 동의어가 3개 미만인 항목만 만든 말로 채워 자동 표시 (항목 이름·겹치는 말·30자 초과는 건너뜀)."""
    asked = []
    monkeypatch.setattr(B, "ask_synonyms", lambda u, items: asked.append(items) or {
        "간호사 채용": ["간호직 채용", "간호사 모집", "간호사 채용", "코테", "z" * 31, "병원 채용", "신규 간호사", "간호 인력", "x", "y"]})
    r = put(F1, ["간호사 채용"]).json()["items"][0]
    assert asked == [["간호사 채용"]]
    assert r["synonyms"]["간호사 채용"] == ["간호직 채용", "간호사 모집", "코테", "병원 채용", "신규 간호사", "간호 인력"]
    assert r["synonyms_auto"] == r["synonyms"]
    r = put(F1, ["간호사 채용", "코딩테스트"], {"간호사 채용": r["synonyms"]["간호사 채용"]}).json()["items"][0]
    assert asked[-1] == ["코딩테스트"]  # 이미 채운 항목은 다시 묻지 않음
    assert "코테" not in (r["synonyms"].get("코딩테스트") or [])  # 다른 항목이 쓰는 말
    assert r["synonyms_auto"]["간호사 채용"] == r["synonyms"]["간호사 채용"]  # 남긴 자동 말은 자동 그대로


def test_ask_synonyms_without_dify_is_empty(monkeypatch):
    monkeypatch.delenv("DIFY_API_BASE", raising=False)
    assert B.ask_synonyms(A, ["간호사 채용"]) == {}


def test_reorder_in_one_upsert(db):
    for f in (F1, F2, F3):
        put(f, ["가", "나"])
    r = c.put("/home/briefing/order", headers=H, json={"field_ids": [F3, F1, F2]}).json()["items"]
    assert [i["field_id"] for i in r] == [F3, F1, F2]
    ups = [x for x in db.calls if x[2] == "user_id,field_id"]
    assert len(ups) == 1 and "merge-duplicates" in ups[0][3]  # 한 줄씩이면 순서 번호 중복 제약에 걸림
    r = c.put("/home/briefing/order", headers=H, json={"field_ids": [F1, F2]})
    assert r.status_code == 422 and "맞지 않아요" in r.json()["detail"]


def test_briefing_latest_and_chosen_week(db):
    db.briefings = [{"field_id": F1, "base_date": d, "picks": [{"url": d}], "item_counts": {}, "deep_search_recommended": False,
                     "notice": None} for d in ("2026-11-17", "2026-11-24")]
    r = c.get("/home/briefing", headers=H, params={"field_id": F1}).json()
    assert r["weeks"] == ["2026-11-24", "2026-11-17"] and r["briefing"]["picks"] == [{"url": "2026-11-24"}]
    r = c.get("/home/briefing", headers=H, params={"field_id": F1, "base_date": "2026-11-17"}).json()
    assert r["briefing"]["picks"] == [{"url": "2026-11-17"}]
    assert c.get("/home/briefing", headers=H, params={"field_id": F2}).json() == {"weeks": [], "briefing": None}
    assert c.get("/home/briefing", headers=H, params={"field_id": F1, "base_date": "11/17"}).status_code == 422


def test_deep_search_week_count_and_error_messages(db):
    mon = datetime(2026, 11, 23, tzinfo=KST)
    assert B.week_start(datetime(2026, 11, 29, 23, 59, tzinfo=KST)) == mon
    assert B.week_start(datetime(2026, 11, 22, 23, 0, tzinfo=KST)) == datetime(2026, 11, 16, tzinfo=KST)
    db.deep = [{"item": "x", "status": "failed", "requested_at": "2026-11-23T00:30:00+09:00"},  # 이번 주(실패도 셈)
               {"item": "y", "status": "done", "requested_at": "2026-11-22T14:59:59+00:00"}]   # 한국 시간 월 00:00 직전
    assert B.deep_search_status(A, now=datetime(2026, 11, 27, tzinfo=KST))["remaining"] == 1
    db.deep = []
    r = c.post("/home/briefing/deep-search", headers=H, json={"field_id": F1, "item": " 코딩테스트 "})
    assert r.status_code == 200 and r.json()["items"][0]["item"] == "코딩테스트" and r.json()["remaining"] == 1
    for err, status, word in (("already requested", 409, "이미"), ("weekly limit reached (2 per week)", 409, "모두 썼어요"),
                              ("item is not one of your saved interest items", 422, "저장한 관심 항목"), ("boom", 400, "boom")):
        db.rpc_error = err
        res = c.post("/home/briefing/deep-search", headers=H, json={"field_id": F1, "item": "x"})
        assert res.status_code == status and word in res.json()["detail"], (err, res.json())


def test_news_default_keyword_is_first_briefing_item(db, monkeypatch):
    seen = []
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: seen.append(kw) or ([], "now"))
    monkeypatch.setattr(users, "list_rows", lambda u, kind: [{"keyword": "예전 키워드", "category": "tech"}])
    c.get("/home/news", headers=H)
    put(F2, ["간호사 국가고시", "병원 채용"])
    put(F1, ["신입 개발자 채용", "코딩테스트"])
    c.put("/home/briefing/order", headers=H, json={"field_ids": [F1, F2]})
    c.get("/home/news", headers=H)
    c.get("/home/news", headers=H, params={"keyword": "병원 채용"})
    assert seen == ["예전 키워드", "신입 개발자 채용", "병원 채용"]


def test_suggest_keywords_from_notion(db, monkeypatch):
    """노션 기록 → Dify 추천 키워드: 넓은 말·중복·길이 정리는 모델 몫이고 서버는 길이·중복·이미 저장한 키워드를 거른다. 하루 캐시."""
    from app import notion_connect as nc, notion_profile as npf
    B._suggest_cache.clear()
    asked = []
    monkeypatch.setattr(nc, "token_for", lambda u: "ntok")
    monkeypatch.setattr(npf, "collect", lambda tok, focus: {"items": [{"title": "자기 소개", "content": "목표 직무: 청소년상담사\n심리학과"}]})
    monkeypatch.setattr(B, "_ask_dify", lambda u, q, timeout=60: ("노션 기록" in q and asked.append(q)) or
                        '추천: ["인지행동치료", "놀이치료 사례", "인지행동치료", "x", "청소년 상담 효과", "' + "가" * 31 + '"]')
    put(F1, ["놀이치료 사례"])
    r = c.get("/home/briefing/suggest", headers=H).json()
    assert r["items"] == ["인지행동치료", "청소년 상담 효과"]  # 이미 저장한 키워드·한 글자·31자·중복은 뺌
    assert "목표 직무: 청소년상담사" in asked[0] and "개인 정보" in asked[0]
    c.get("/home/briefing/suggest", headers=H)
    assert len(asked) == 1  # 하루 캐시


def test_suggest_keywords_without_notion_or_dify(db, monkeypatch):
    from app import notion_connect as nc, notion_profile as npf
    B._suggest_cache.clear()
    monkeypatch.setattr(nc, "token_for", lambda u: (_ for _ in ()).throw(users.UserError(409, "x")))
    assert c.get("/home/briefing/suggest", headers=H).json() == {"items": [], "reason": "노션이 연결되지 않았어요"}
    monkeypatch.setattr(nc, "token_for", lambda u: "ntok")
    monkeypatch.setattr(npf, "collect", lambda tok, focus: {"items": [{"title": "t", "content": "목표 직무: x"}]})
    monkeypatch.setattr(B, "_ask_dify", lambda u, q, timeout=60: None)
    assert c.get("/home/briefing/suggest", headers=H).json()["items"] == []
    assert B._suggest_cache == {}  # 실패는 캐시하지 않음 (다음에 다시 시도)
