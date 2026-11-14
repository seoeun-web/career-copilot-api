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
        NW.read("https://spa.example.org/")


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
