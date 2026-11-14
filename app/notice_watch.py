"""시험 공지 감시 (2단계): 공식 API가 다루지 않는 시험은 노션 '링크' 페이지의 공지 목록(제목+링크)만 비교해
새로 올라온 글만 알린다 (본문이 조금 바뀌는 것은 무시). URL당 하루 한 번, exam_pages 표에 둔다.

처음 본 링크는 바로 읽어 보고, 공지 목록을 못 찾으면(자바스크립트로 그리는 페이지 등) '자동 감시 불가'와 이유를 저장한다.
사용자가 넣은 주소를 서버가 여는 것이라 http(s)만, 사설·루프백 주소로 가는 요청(리디렉션 포함)은 막는다.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from datetime import date
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit

import httpx

from app import notion_connect as nc

PAGES = "exam_pages"
MAX_BYTES = 1_500_000
MAX_SEEN = 300          # 기억해 두는 공지 수 (목록 페이지가 넘어가도 예전 글을 새 글로 오인하지 않게)
MIN_NOTICES = 3         # 이보다 적게 찾으면 공지 목록이 아니라고 본다
UA = "Mozilla/5.0 (compatible; CareerCopilotNoticeWatch/1.0)"
_NOTICE_HREF = re.compile(r"board|bbs|notice|view|article|news|seq=|idx=|no=|ntt|articleNo|boardNo|post", re.I)
_NOTICE_TEXT = re.compile(r"공지|안내|공고|시험|접수|일정|발표|변경|모집")
# 새 글 중 알릴 것: 시험 관련 낱말이 있고 채용 광고가 아닌 것 (첫 화면을 등록하면 채용 광고가 섞여 나온다)
_EXAM_WORDS = re.compile(r"시험|접수|일정|성적|발표|회차|변경|연기|취소|응시|고사장|수험|정기|추가|결과|공지")
_JOB_WORDS = re.compile(r"채용|인턴|신입|경력|사원|직원|구인")
_SKIP_TEXT = re.compile(r"^(이전|다음|처음|마지막|더보기|more|top|목록|\d+|[<>«»‹›]+)$", re.I)


class Unwatchable(Exception):
    """자동 감시 불가 (이유는 사용자에게 그대로 보여 준다)."""


# ---------- 안전하게 가져오기 ----------
def _check_host(url: str) -> None:
    # shortcut: 검사 뒤 DNS가 바뀌는 경우(DNS rebinding)는 막지 못함. 민감한 내부망이 생기면 연결 IP를 고정해서 요청하도록 바꿀 것
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise Unwatchable("http/https 주소가 아니에요")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise Unwatchable("주소(도메인)를 찾을 수 없어요")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise Unwatchable("내부망 주소는 열 수 없어요")


def fetch(url: str) -> tuple[str, str]:
    """(최종 주소, HTML). 리디렉션은 3번까지, 매번 주소를 다시 검사한다."""
    for _ in range(4):
        _check_host(url)
        try:
            with httpx.stream("GET", url, timeout=8, follow_redirects=False, headers={"User-Agent": UA}) as r:
                if r.is_redirect and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    raise Unwatchable(f"페이지를 열 수 없어요 (HTTP {r.status_code})")
                if "html" not in r.headers.get("content-type", "html"):
                    raise Unwatchable("웹페이지(HTML)가 아니에요")
                body = b""
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
                return url, body.decode(r.encoding or "utf-8", errors="replace")
        except httpx.HTTPError:
            raise Unwatchable("페이지에 연결하지 못했어요")
    raise Unwatchable("리디렉션이 너무 많아요")


# ---------- 공지 목록 찾기 ----------
class _Links(HTMLParser):
    """<a> 링크 (주소, 글자). chrome=False면 메뉴(nav·header·footer) 안 링크는 뺀다 — 공지 목록 후보만 남기려고."""
    def __init__(self, chrome: bool = False):
        super().__init__(convert_charrefs=True)
        self.links, self._href, self._text, self._skip = [], None, [], 0
        self._skip_tags = ("script", "style") if chrome else ("script", "style", "nav", "header", "footer")

    def handle_starttag(self, tag, attrs):
        if tag in self._skip_tags:
            self._skip += 1
        elif tag == "a" and not self._skip:
            self._href, self._text = dict(attrs).get("href"), []

    def handle_endtag(self, tag):
        if tag in self._skip_tags:
            self._skip = max(0, self._skip - 1)
        elif tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join("".join(self._text).split())))
            self._href = None

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)


def notices(base_url: str, html: str) -> list[dict]:
    """공지처럼 보이는 링크 (게시판 주소 모양이거나 공지·시험 관련 낱말이 있는 4~150자 제목)."""
    p = _Links()
    p.feed(html)
    out, keys = [], set()
    for href, text in p.links:
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")) or not 4 <= len(text) <= 150 or _SKIP_TEXT.match(text):
            continue
        if not (_NOTICE_HREF.search(href) or _NOTICE_TEXT.search(text)):
            continue
        url = urljoin(base_url, href)
        if (text, url) not in keys:
            keys.add((text, url))
            out.append({"title": text, "url": url})
    return out


def notice_board(base_url: str, html: str) -> str | None:
    """첫 화면을 등록했을 때: 메뉴의 '공지사항' 게시판 주소 (첫 화면의 채용 광고 등이 공지로 섞이지 않게)."""
    p = _Links(chrome=True)
    p.feed(html)
    for href, text in p.links:
        if href and not href.startswith(("#", "javascript:")) and re.fullmatch(r"(공지|공지사항|공지 사항|notice)", text, re.I):
            return urljoin(base_url, href)
    return None


FIRST_PAGE = "공지 게시판을 찾지 못했어요. 게시판 주소를 직접 넣어 주세요"
_FIRST_PAGE_PATH = re.compile(r"/?((index|main|default|home)(\.\w+)?)?/?", re.I)


def read(url: str) -> list[dict]:
    final, html = fetch(url)
    board = notice_board(final, html)
    if board and board.rstrip("/") != final.rstrip("/"):
        try:
            final, html = fetch(board)
        except Unwatchable:
            pass  # 게시판을 못 열면 등록한 페이지 그대로
    elif not urlsplit(final).query and _FIRST_PAGE_PATH.fullmatch(urlsplit(final).path):  # "/?board=1" 같은 게시판은 첫 화면이 아님
        raise Unwatchable(FIRST_PAGE)  # 첫 화면의 링크는 채용 광고 등이 섞여 공지로 볼 수 없다
    found = notices(final, html)
    if len(found) < MIN_NOTICES:
        raise Unwatchable("공지 목록을 찾지 못했어요 (자바스크립트로 그리는 페이지일 수 있어요)")
    return found


# ---------- 하루 한 번 비교 ----------
def _key(n: dict) -> str:
    return n["url"] if n["url"] else n["title"]


def _row(url: str) -> dict | None:
    rows = nc._db("GET", f"{PAGES}?url=eq.{quote(url, safe='')}&select=watchable,reason,seen,checked_on,new_items,new_on") or []
    return rows[0] if rows else None


def _save(url: str, **kw) -> None:
    nc._db("POST", f"{PAGES}?on_conflict=url", json={"url": url, **kw})


def status(url: str, today: date) -> dict:
    """등록 시점 판정: 처음 본 링크는 바로 읽어 '감시 가능/불가'를 저장한다. {watchable, reason}"""
    row = _row(url)
    if row is None:
        try:
            seen = [_key(n) for n in read(url)][:MAX_SEEN]
            _save(url, watchable=True, reason=None, seen=seen, checked_on=today.isoformat(), new_items=[], new_on=None)
            return {"watchable": True, "reason": None}
        except Unwatchable as e:
            _save(url, watchable=False, reason=str(e), seen=[], checked_on=today.isoformat(), new_items=[], new_on=None)
            return {"watchable": False, "reason": str(e)}
    return {"watchable": row["watchable"], "reason": row["reason"]}


def check(url: str, today: date) -> dict:
    """오늘 새로 올라온 공지. {watchable, reason, new: [{title, url}]}. URL당 하루 한 번만 읽는다.
    감시 불가로 판정된 링크도 하루 한 번 다시 시도해서, 사이트가 고쳐지면 감시를 시작한다."""
    t = today.isoformat()
    row = _row(url)
    if row is None:
        st = status(url, today)  # 첫 판정 = 기준 저장 (새 글 없음)
        return {**st, "new": []}
    if row["checked_on"] == t:
        return {"watchable": row["watchable"], "reason": row["reason"], "new": row["new_items"] if row.get("new_on") == t else []}
    try:
        found = read(url)
    except Unwatchable as e:
        _save(url, watchable=False, reason=str(e), seen=row.get("seen") or [], checked_on=t, new_items=[], new_on=row.get("new_on"))
        return {"watchable": False, "reason": str(e), "new": []}
    seen = row.get("seen") or []
    fresh = [n for n in found if _key(n) not in set(seen)] if row["watchable"] else []  # 불가였다가 처음 읽힌 날은 기준만
    merged = ([_key(n) for n in fresh] + seen if row["watchable"] else [_key(n) for n in found])[:MAX_SEEN]
    new = [n for n in fresh if _EXAM_WORDS.search(n["title"]) and not _JOB_WORDS.search(n["title"])]
    _save(url, watchable=True, reason=None, seen=merged, checked_on=t, new_items=new, new_on=t if new else row.get("new_on"))
    return {"watchable": True, "reason": None, "new": new}
