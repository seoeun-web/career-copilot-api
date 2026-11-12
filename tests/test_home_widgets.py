"""홈 화면 할 일(사용자 노션 DB)·최신 뉴스 (네트워크 없음)."""
import pytest
from fastapi.testclient import TestClient

from app import news as NEWS
from app import notion_connect as nc
from app import notion_templates as nt
from app import notion_todos as todo
from app import users
from app.main import app

A = users.User("uid-a", "a@example.invalid", "tok-a")
H = {"Authorization": "Bearer tok-a"}
c = TestClient(app)
DB, DS = "db-1", "ds-1"


class FakeNotion:
    def __init__(self):
        self.calls, self.rows = [], {}

    def __call__(self, token, method, path, body=None):
        assert token == "ntn_A"
        self.calls.append((method, path))
        if path == "/search":
            return {"results": [{"id": "row-x", "parent": {"type": "data_source_id"}, "properties": {}},
                                {"id": "page-1", "parent": {"type": "workspace"},
                                 "properties": {"title": {"type": "title", "title": [{"plain_text": "내 공부"}]}}}]}
        if path == "/databases":
            assert body["parent"]["page_id"] == "page-1"
            return {"id": DB, "data_sources": [{"id": DS}]}
        if path == f"/data_sources/{DS}":
            return {"properties": {"날짜": {"id": "d"}}}
        if path == "/views":
            return {"id": "v"}
        if path == "/pages" and method == "POST":
            rid = f"{len(self.rows) + 1:032x}"
            page = {"id": rid, "url": "u", "parent": {"type": "data_source_id", "data_source_id": DS},
                    "properties": {"할 일": {"title": [{"plain_text": body["properties"]["할 일"]["title"][0]["text"]["content"]}]},
                                   "날짜": {"date": body["properties"].get("날짜", {}).get("date")}, "완료": {"checkbox": False}}}
            self.rows[rid] = page
            return page
        if path == f"/data_sources/{DS}/query":
            return {"results": list(self.rows.values())}
        if path.startswith("/pages/") and method == "GET":
            rid = path.split("/")[2]
            if rid == "f" * 32:
                return {"id": rid, "parent": {"type": "data_source_id", "data_source_id": "someone-else"}}
            return self.rows[rid]
        if path.startswith("/pages/") and method == "PATCH":
            p = self.rows[path.split("/")[2]]
            p["properties"]["완료"]["checkbox"] = body["properties"]["완료"]["checkbox"]
            return p
        raise AssertionError((method, path))


@pytest.fixture
def notion(monkeypatch):
    stored = {}
    monkeypatch.setattr(users, "verify_token", lambda t: A if t == "tok-a" else (_ for _ in ()).throw(users.UserError(401, "x")))
    monkeypatch.setattr(nc, "token_for", lambda u: "ntn_A")

    def db(method, path, json=None, **kw):
        if method == "GET":
            return [stored] if stored else []
        stored.update(json)
        return [stored]
    monkeypatch.setattr(nc, "_db", db)
    f = FakeNotion()
    monkeypatch.setattr(nt, "request", f)
    return f, stored


def test_todo_db_created_once_then_reused(notion):
    f, stored = notion
    assert c.get("/home/todos", headers=H).json() == {"database": None, "items": []}
    r = c.post("/home/todos", headers=H, json={"title": "기출 1회", "date": "2026-11-20"}).json()
    assert r["created_in"] == "내 공부" and r["item"]["title"] == "기출 1회" and r["item"]["date"] == "2026-11-20"
    assert stored == {"todo_database_id": DB, "todo_data_source_id": DS}
    r = c.post("/home/todos", headers=H, json={"title": "기출 2회"}).json()
    assert "created_in" not in r and sum(1 for m, p in f.calls if p == "/databases") == 1
    items = c.get("/home/todos", headers=H).json()["items"]
    assert [i["title"] for i in items] == ["기출 1회", "기출 2회"]
    rid = items[0]["id"]
    assert c.patch(f"/home/todos/{rid}", headers=H, json={"done": True}).json()["item"]["done"] is True


def test_todo_rejects_other_db_and_bad_input(notion):
    c.post("/home/todos", headers=H, json={"title": "x"})
    assert c.patch(f"/home/todos/{'f' * 32}", headers=H, json={"done": True}).status_code == 404
    assert c.patch("/home/todos/../../users", headers=H, json={"done": True}).status_code == 404
    assert c.post("/home/todos", headers=H, json={"title": "x", "date": "11월 20일"}).status_code == 400
    assert c.post("/home/todos", headers=H, json={"title": ""}).status_code == 422


def test_todo_needs_login_and_notion(monkeypatch):
    assert c.get("/home/todos").status_code == 401
    monkeypatch.setattr(users, "verify_token", lambda t: A)
    monkeypatch.setattr(nc, "token_for", lambda u: (_ for _ in ()).throw(users.UserError(409, "노션이 연결되지 않음")))
    r = c.post("/home/todos", headers=H, json={"title": "x"})
    assert r.status_code == 409 and "노션" in r.json()["detail"]


def test_news_default_keyword_and_failure(monkeypatch):
    monkeypatch.setattr(users, "verify_token", lambda t: A)
    monkeypatch.setattr(users, "list_rows", lambda u, kind: [{"keyword": "데이터 분석", "category": "tech"}])
    seen = []
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: seen.append((kw, days)) or ([{"title": f"t{i}"} for i in range(20)], "now"))
    r = c.get("/home/news", headers=H).json()
    assert r["keyword"] == "데이터 분석" and len(r["items"]) == 12 and seen == [("데이터 분석", 7)]
    assert "categories" not in r  # 분류 탭 없이 한 목록
    monkeypatch.setattr(NEWS, "search_all", lambda *a: (_ for _ in ()).throw(RuntimeError("no keys")))
    r = c.get("/home/news", headers=H).json()
    assert r["items"] == [] and "불러오지 못했어요" in r["reason"]
    assert "/home/" not in c.get("/openapi.json").text


def test_search_all_merges_categories_without_duplicates(monkeypatch):
    def item(url, title, at):
        return {"title": title, "url": url, "press": "p", "published_at": at, "summary": "s", "category": "x"}
    per_cat = {
        "tech": [item("u1", "청년 AI 교육 확대 발표", "2026-11-12T09:00+09:00"), item("u2", "클라우드 보안 동향", "2026-11-10T09:00+09:00")],
        "policy": [item("u1", "청년 AI 교육 확대 발표", "2026-11-12T09:00+09:00"),           # 같은 링크
                   item("u3", "청년 AI 교육 확대 발표 ", "2026-11-11T09:00+09:00")],          # 거의 같은 제목
        "trend": [item("u4", "생성형 AI 채용 트렌드", "2026-11-12T12:00+09:00")],
    }
    monkeypatch.setattr(NEWS, "search", lambda kw, cat, days: (per_cat.get(cat, []), "now", True))
    items, _ = NEWS.search_all("AI", 7)
    assert [i["url"] for i in items] == ["u4", "u1", "u2"]  # 최신순, 중복 제외
    assert all("category" not in i for i in items)



def test_interests_add_dedupe_delete(monkeypatch):
    monkeypatch.setattr(users, "verify_token", lambda t: A)
    store = [{"keyword": "데이터 분석", "category": "tech"}]
    monkeypatch.setattr(users, "list_rows", lambda u, kind: list(store))
    def replace(u, kind, rows):
        store[:] = rows
        return list(store)
    monkeypatch.setattr(users, "replace_rows", replace)
    assert c.get("/home/interests", headers=H).json() == {"items": ["데이터 분석"]}
    r = c.post("/home/interests", headers=H, json={"keyword": "  클라우드   보안 ", "category": "nope"}).json()
    assert r["items"] == ["데이터 분석", "클라우드 보안"] and store[-1]["category"] == "tech"
    assert c.post("/home/interests", headers=H, json={"keyword": "클라우드 보안"}).json()["items"] == ["데이터 분석", "클라우드 보안"]
    assert len(store) == 2  # 같은 키워드는 다시 넣지 않는다
    assert c.post("/home/interests", headers=H, json={"keyword": "   "}).status_code == 422
    assert c.delete("/home/interests", headers=H, params={"keyword": "데이터 분석"}).json()["items"] == ["클라우드 보안"]
    assert c.get("/home/interests").status_code == 401


def test_todo_db_found_again_after_reconnect(notion):
    """다시 연결해 저장된 ID가 비어도, 허용된 페이지에 예전 할 일 DB가 있으면 찾아서 다시 읽는다 (새로 만들지 않음)."""
    f, stored = notion
    real = f.__call__

    def with_ds(token, method, path, body=None):
        if path == "/search" and (body or {}).get("filter", {}).get("value") == "data_source":
            return {"results": [{"object": "data_source", "id": DS, "parent": {"type": "database_id", "database_id": DB},
                                 "title": [{"plain_text": "할 일 · Career Copilot"}]}]}
        return real(token, method, path, body)
    import app.notion_templates as ntm
    ntm.request = with_ds
    try:
        r = c.get("/home/todos", headers=H).json()
        assert r["database"]["id"] == DB and stored["todo_data_source_id"] == DS
        assert ("POST", "/databases") not in f.calls
    finally:
        ntm.request = f


def test_news_pages_rotate(monkeypatch):
    """누를 때마다(page+1) 다음 12건, 끝나면 처음부터. 12건 이하면 순서만 바뀐다."""
    monkeypatch.setattr(users, "verify_token", lambda t: A)
    monkeypatch.setattr(users, "list_rows", lambda u, kind: [])
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: ([{"title": f"t{i}", "url": f"u{i}"} for i in range(30)], "now"))
    first = lambda p: c.get("/home/news", headers=H, params={"page": p}).json()["items"]
    assert [i["url"] for i in first(0)][:2] == ["u0", "u1"] and first(1)[0]["url"] == "u12" and first(2)[0]["url"] == "u24"
    assert len(first(2)) == 12 and first(2)[-1]["url"] == "u5"  # 끝을 넘으면 처음부터 채운다
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: ([{"title": f"t{i}", "url": f"u{i}"} for i in range(5)], "now"))
    assert first(0)[0]["url"] == "u0" and first(1)[0]["url"] == "u3" and len(first(1)) == 5
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: ([], "now"))
    assert first(3) == []


def test_google_results_on_demand_without_naver_duplicates(monkeypatch):
    import httpx
    from app import google_search as G
    from app import sources
    monkeypatch.setattr(users, "verify_token", lambda t: A)
    sources._cache.clear()
    r = c.get("/home/news/google", headers=H, params={"keyword": "AI"}).json()
    assert r["items"] == [] and "설정되지 않았어요" in r["reason"]  # 토큰이 없으면 안내만
    monkeypatch.setenv("APIFY_TOKEN", "apify_api_secret")
    calls = []

    class R:
        status_code = 201
        def json(self):
            return [{"query": "AI 뉴스", "results": [
                {"position": 1, "title": "청년 AI 교육 확대 발표", "url": "https://n.example/1", "description": "네이버에도 있는 기사"},
                {"position": 2, "title": "해외 AI 채용 동향", "url": "https://www.etnews.com/2", "description": "  구글에만   있는 기사 "},
                {"position": 3, "title": "링크 없음", "url": ""}]}]

    def fake_post(url, params=None, headers=None, json=None, timeout=None):
        calls.append((url, params, headers, json))
        return R()
    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: ([{"title": "청년 AI 교육 확대 발표", "url": "https://other/1"}], "now"))
    r = c.get("/home/news/google", headers=H, params={"keyword": "AI"}).json()
    assert [i["url"] for i in r["items"]] == ["https://www.etnews.com/2"]
    assert r["items"][0]["summary"] == "구글에만 있는 기사" and r["items"][0]["press"] == "전자신문" and r["items"][0]["source"] == "google"
    url, params, headers, body = calls[0]
    assert "apify_api_secret" not in url and "token" not in params and headers["Authorization"] == "Bearer apify_api_secret"
    assert body["keyword"] == "AI 뉴스" and body["tbs"] == "qdr:w"
    c.get("/home/news/google", headers=H, params={"keyword": "ai"})
    assert len(calls) == 1  # 같은 키워드는 하루 캐시: 무료 한도를 아낀다
    assert G._results([{"searchResults": '[{"title": "t", "url": "https://x"}]'}]) == [{"title": "t", "url": "https://x"}]
