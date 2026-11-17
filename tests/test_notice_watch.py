"""시험 공지 감시 2단계 (app/notice_watch.py): 공지 목록 찾기, 내부망 차단, 새 글만 알림, 감시 불가 표시 (네트워크·DB 없음)."""
from datetime import date

import pytest

from app import exams as EX
from app import notice_watch as NW
from app import notion_connect as nc

BOARD = """<html><head><script>var a='<a href="/x">스크립트 링크</a>';</script></head><body>
<nav><a href="/notice/list">공지사항 메뉴</a></nav>
<table><tr><td><a href="/board/view?no=103">제 584회 시험 일정 변경 안내</a></td></tr>
<tr><td><a href="/board/view?no=102">추가 접수 안내</a></td></tr>
<tr><td><a href="view.do?seq=101">성적 발표 일정 공고</a></td></tr>
<tr><td><a href="#">1</a> <a href="javascript:go(2)">2</a> <a href="/board/list?page=2">다음</a></td></tr></table>
<a href="/company">회사소개</a></body></html>"""


def test_notices_extracts_board_links_only():
    found = NW.notices("https://exam.example.org/board/list", BOARD)
    assert found == [{"title": "제 584회 시험 일정 변경 안내", "url": "https://exam.example.org/board/view?no=103"},
                     {"title": "추가 접수 안내", "url": "https://exam.example.org/board/view?no=102"},
                     {"title": "성적 발표 일정 공고", "url": "https://exam.example.org/board/view.do?seq=101"}]


def test_read_marks_js_page_unwatchable(monkeypatch):
    monkeypatch.setattr(NW, "fetch", lambda url: (url, "<html><body><div id='app'></div><script src='/app.js'></script></body></html>"))
    with pytest.raises(NW.Unwatchable, match="자바스크립트"):
        NW.read("https://spa.example.org/notice")  # 첫 화면이 아닌 주소 (첫 화면은 FIRST_PAGE 이유가 먼저)


@pytest.mark.parametrize("url, why", [("ftp://x.example.org/", "http/https"), ("http://127.0.0.1:8000/", "내부망"),
                                      ("http://localhost/", "내부망"), ("http://169.254.169.254/latest/meta-data", "내부망"),
                                      ("http://10.0.0.5/", "내부망")])
def test_fetch_blocks_internal_addresses(url, why):
    with pytest.raises(NW.Unwatchable, match=why):
        NW._check_host(url)


def test_fetch_rechecks_redirect_target(monkeypatch):
    class Resp:
        status_code, is_redirect, headers, encoding = 302, True, {"location": "http://127.0.0.1/admin"}, None
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(NW, "_check_host", lambda url: (_ for _ in ()).throw(NW.Unwatchable("내부망 주소는 열 수 없어요")) if "127.0.0.1" in url else None)
    monkeypatch.setattr(NW.httpx, "stream", lambda *a, **k: Resp())
    with pytest.raises(NW.Unwatchable, match="내부망"):
        NW.fetch("https://exam.example.org/")


class PagesDB:
    def __init__(self): self.rows = {}
    def __call__(self, method, path, json=None, **kw):
        from urllib.parse import unquote
        if method == "GET":
            key = unquote(path.split("=eq.")[1].split("&")[0])
            table = path.split("?")[0]
            return [dict(self.rows[(table, key)])] if (table, key) in self.rows else []
        if method == "POST":
            table = path.split("?")[0]
            self.rows[(table, json.get("url") or json.get("name"))] = dict(json)
            return [json]


@pytest.fixture
def db(monkeypatch):
    d = PagesDB()
    monkeypatch.setattr(nc, "_db", d)
    return d


def test_check_baseline_new_items_once_a_day(db, monkeypatch):
    page = {"items": [{"title": f"공지 {i}", "url": f"https://e.org/v?no={i}"} for i in (3, 2, 1)]}
    reads = []
    monkeypatch.setattr(NW, "read", lambda url: reads.append(url) or list(page["items"]))
    u = "https://e.org/notice"
    assert NW.check(u, date(2026, 11, 14)) == {"watchable": True, "reason": None, "new": []}  # 첫날: 기준만
    page["items"] = [{"title": "공지 4", "url": "https://e.org/v?no=4"}, {"title": "OO전자 신입사원 채용 공고", "url": "https://e.org/job/1"},
                     {"title": "회사소개", "url": "https://e.org/about"}] + page["items"][:2]  # 새 글 1 + 채용 광고·메뉴, 오래된 글 1개는 밀림
    assert NW.check(u, date(2026, 11, 14))["new"] == [] and len(reads) == 1  # 같은 날은 다시 읽지 않음
    r = NW.check(u, date(2026, 11, 15))
    assert r["new"] == [{"title": "공지 4", "url": "https://e.org/v?no=4"}]
    assert NW.check(u, date(2026, 11, 15))["new"] == r["new"] and len(reads) == 2
    assert NW.check(u, date(2026, 11, 16))["new"] == []  # 목록에서 밀린 '공지 1'을 새 글로 보지 않음
    assert "https://e.org/job/1" in db.rows[("exam_pages", u)]["seen"]  # 알리지 않은 글도 기억 (다음 날 다시 걸러낼 필요 없음)


def test_unwatchable_is_marked_and_retried(db, monkeypatch):
    monkeypatch.setattr(NW, "read", lambda url: (_ for _ in ()).throw(NW.Unwatchable("공지 목록을 찾지 못했어요")))
    u = "https://spa.example.org/"
    assert NW.status(u, date(2026, 11, 14)) == {"watchable": False, "reason": "공지 목록을 찾지 못했어요"}
    monkeypatch.setattr(NW, "read", lambda url: [{"title": "공지 1", "url": "https://spa.example.org/n/1"}] * 3)
    r = NW.check(u, date(2026, 11, 15))
    assert r == {"watchable": True, "reason": None, "new": []}  # 고쳐진 첫날은 기준만 (예전 글을 새 글로 보내지 않음)


def test_with_watch_labels(db, monkeypatch):
    db.rows[("exam_watch", "정보처리기사")] = {"name": "정보처리기사", "snapshot": [{"x": 1}]}
    monkeypatch.setattr(NW, "read", lambda url: (_ for _ in ()).throw(NW.Unwatchable("공지 목록을 찾지 못했어요")) if "spa" in url
                        else [{"title": f"공지 {i}", "url": f"https://e.org/{i}"} for i in range(3)])
    items = [{"title": "정보처리기사", "link": "https://q-net.example.org"}, {"title": "TOEIC", "link": "https://e.org/notice"},
             {"title": "학교 시험", "link": None}, {"title": "OPIc", "link": "https://spa.example.org"}]
    out = {x["title"]: x["watch"] for x in EX.with_watch(items, date(2026, 11, 14))}
    assert out == {"정보처리기사": {"how": "api"}, "TOEIC": {"how": "page"}, "학교 시험": {"how": "none"},
                   "OPIc": {"how": "unwatchable", "reason": "공지 목록을 찾지 못했어요"}}


@pytest.mark.parametrize("final", ["https://exam.example.org/", "https://exam.example.org", "https://exam.example.org/index.do",
                                   "https://exam.example.org/main.jsp"])
def test_first_page_without_board_is_unwatchable(monkeypatch, final):
    monkeypatch.setattr(NW, "fetch", lambda url: (final, BOARD))  # 링크는 많지만 메뉴에 '공지사항'이 없는 첫 화면
    with pytest.raises(NW.Unwatchable, match="공지 게시판을 찾지 못했어요. 게시판 주소를 직접 넣어 주세요"):
        NW.read(final)


def test_board_page_and_first_page_with_board_menu(monkeypatch):
    monkeypatch.setattr(NW, "fetch", lambda url: (url, BOARD))
    assert len(NW.read("https://exam.example.org/board/list")) == 3  # 게시판 주소는 그대로 읽는다
    assert len(NW.read("https://exam.example.org/?c1=400&c2=001")) == 3  # 쿼리로 고르는 게시판도 첫 화면이 아님
    home = '<nav><a href="/bbs/notice">공지사항</a></nav>'
    monkeypatch.setattr(NW, "fetch", lambda url: (url, home if url.endswith(".org/") else BOARD))
    assert len(NW.read("https://exam.example.org/")) == 3  # 첫 화면이면 메뉴의 공지사항 게시판으로


def test_add_exam(db, monkeypatch):
    from app import notion_templates as nt
    from app.users import UserError
    posted, created, box = [], [], {}
    user = EX.User("u1", "", None)
    monkeypatch.setattr(EX, "_stored_ds", lambda user, kind: box.get(kind))
    monkeypatch.setattr(EX, "_store_ds", lambda user, db, ds, kind: box.update({kind: ds}))
    monkeypatch.setattr(EX, "_sources", lambda token: [])
    monkeypatch.setattr(EX.todo, "_parent_page", lambda token: {"id": "parent", "title": "내 공간"})
    monkeypatch.setattr(nt, "create", lambda token, tid, inputs, parent: created.append((tid, inputs, parent)) or
                        {"databases": {"exams": {"data_source_id": "ds-new", "database_id": "db-new"}}})

    def call(token, method, path, body=None):
        if method == "GET":  # 기억한 DB가 아직 쓸 수 있는지
            return {"id": path.rsplit("/", 1)[1]}
        posted.append(body)
        return {"id": "p1", "url": "https://notion/p1", "properties": {k: v for k, v in body["properties"].items()}}

    monkeypatch.setattr(EX.todo, "_call", call)
    monkeypatch.setattr(NW, "read", lambda url: (_ for _ in ()).throw(NW.Unwatchable(NW.FIRST_PAGE)))
    r = EX.add_exam(user, "ntn", " TOEIC ", "2026-12-13", "https://exam.example.org/")
    assert created == [("exam-schedule", {}, "parent")] and r["created_in"] == "내 공간"
    assert posted[0]["parent"] == {"type": "data_source_id", "data_source_id": "ds-new"}
    assert posted[0]["properties"]["링크"] == {"url": "https://exam.example.org/"}
    assert r["item"]["title"] == "TOEIC" and r["item"]["exam"] == {"start": "2026-12-13", "end": "2026-12-13"}
    assert r["item"]["watch"] == {"how": "unwatchable", "reason": NW.FIRST_PAGE}
    # 노션 검색이 새 DB를 아직 못 보여 줘도(_sources 빈 목록) 기억한 DB에 쓴다: 두 번째 등록에서 DB를 또 만들지 않는다
    r = EX.add_exam(user, "ntn", "학교 시험", None, None)
    assert len(created) == 1 and "created_in" not in r and posted[-1]["parent"]["data_source_id"] == "ds-new"
    assert r["item"]["watch"] == {"how": "none"}
    box.clear()  # 기억이 없으면 검색에서 찾은 DB
    monkeypatch.setattr(EX, "_sources", lambda token: [("ds-old", "db-old")])
    r = EX.add_exam(user, "ntn", "학교 시험", None, None)
    assert "created_in" not in r and posted[-1]["parent"]["data_source_id"] == "ds-old" and box["exams"] == "ds-old"
    for bad in (("", None, None), ("x", "2026/12/13", None), ("x", None, "ftp://e.org"), ("x", None, "javascript:alert(1)")):
        with pytest.raises(UserError):
            EX.add_exam(user, "ntn", *bad)
