"""기사 본문 읽기 (에이전트 요약용). 본문은 응답으로만 넘기고 저장하지 않는다 (인스턴스 메모리 1시간 캐시만).

읽는 곳: 공개 웹 주소면 어디든 시도한다. 단 그 사이트 robots.txt가 우리 봇(UA)과 주요 AI 봇을 모두 허용할 때만 읽고,
막으면 blocked_by="robots"로 "AI 봇 접근을 막아 읽지 않았다"고 그대로 알린다.
네이버 뉴스(news.naver.com 등)는 robots.txt가 모든 봇과 AI·RAG 목적 접근을 금지하므로 항상 blocked.
SSRF 방지: http(s)·기본 포트만, IP 주소·localhost 거부, DNS 결과가 공인 IP가 아니면 거부, 실제 연결된 상대 IP도
공인 IP인지 다시 확인(검사 뒤 DNS가 바뀌는 틈), 리디렉션은 매 단계 같은 검사.
"""
from __future__ import annotations

import html
import ipaddress
import re
import socket
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from app import news as NEWS
from app.sources import cached

UA = "CareerCopilotBot/1.0 (+https://career-copilot-api.vercel.app/)"
AI_BOTS = ("GPTBot", "ClaudeBot", "Claude-SearchBot", "anthropic-ai", "Google-Extended", "PerplexityBot", "CCBot")
NAVER_NEWS = re.compile(r"(?:^|\.)news\.naver\.com$")
TIMEOUT = 8
MAX_BYTES = 2_000_000
MAX_REDIRECTS = 3
TEXT_MAX = 3000
MIN_TEXT = 200
CACHE_SECONDS = 3600


class Blocked(Exception):
    pass


class FetchError(Exception):
    pass


# ---------- 주소 검사 (SSRF) ----------
PUBLIC_DOMAINS = ("go.kr", "korea.kr")  # 정부 게시판: 본문이 form > table 안에 있다 (extract의 keep_tables)


def _resolve(host: str) -> list[str]:
    return [ai[4][0] for ai in socket.getaddrinfo(host, None)]


def check_url(url: str) -> str:
    """허용된 언론사 원문 주소면 정규화한 호스트를 돌려주고, 아니면 Blocked."""
    try:
        u = urlparse(url)
        port = u.port
    except ValueError:
        raise Blocked("주소 형식이 올바르지 않습니다")
    host = (u.hostname or "").lower().rstrip(".")
    if u.scheme not in ("http", "https") or not host or u.username or u.password:
        raise Blocked("http(s) 기사 주소만 읽을 수 있습니다")
    if port not in (None, 80, 443):
        raise Blocked("기본 포트가 아닌 주소는 읽지 않습니다")
    try:
        ipaddress.ip_address(host)
        raise Blocked("IP 주소로 된 주소는 읽지 않습니다")
    except ValueError:
        pass
    if host == "localhost" or host.endswith(".localhost") or "." not in host:
        raise Blocked("내부 주소는 읽지 않습니다")
    if NAVER_NEWS.search(host):
        raise Blocked("네이버 뉴스는 robots.txt로 자동 수집과 AI(RAG) 목적 접근을 금지합니다. 검색 결과의 언론사 원문 주소(url)로 다시 시도하세요")
    try:
        ips = _resolve(host)
    except OSError:
        raise FetchError("도메인을 찾지 못했습니다")
    # 검사 뒤 httpx가 DNS를 다시 조회하므로, 실제 연결된 상대 IP는 _get에서 한 번 더 확인한다
    if not ips or any(not ipaddress.ip_address(ip.split("%")[0]).is_global for ip in ips):
        raise Blocked("공인 IP가 아닌 곳을 가리키는 주소는 읽지 않습니다")
    return host


# ---------- 가져오기 ----------
def _get(url: str) -> tuple[int, dict, bytes]:
    """한 번 요청 (리디렉션은 따라가지 않음). MAX_BYTES 넘으면 FetchError."""
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": UA}) as c:
            with c.stream("GET", url) as r:
                stream = (getattr(r, "extensions", None) or {}).get("network_stream")
                peer = stream.get_extra_info("server_addr") if stream else None
                if peer and not ipaddress.ip_address(str(peer[0]).split("%")[0]).is_global:
                    raise Blocked("공인 IP가 아닌 곳에 연결돼 읽지 않았습니다")
                body = b""
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise FetchError("응답이 너무 큽니다")
                return r.status_code, dict(r.headers), body
    except httpx.TimeoutException:
        raise FetchError(f"{TIMEOUT}초 안에 응답하지 않았습니다")
    except httpx.HTTPError as e:
        raise FetchError(f"연결 실패 ({type(e).__name__})")


def fetch(url: str) -> tuple[str, dict, bytes]:
    """리디렉션을 직접 따라가며 매 단계 주소를 검사한다. (최종 주소, 헤더, 본문)."""
    for _ in range(MAX_REDIRECTS + 1):
        check_url(url)
        status, headers, body = _get(url)
        loc = {k.lower(): v for k, v in headers.items()}.get("location")
        if status in (301, 302, 303, 307, 308) and loc:
            url = urljoin(url, loc)
            continue
        if status != 200:
            raise FetchError(f"HTTP {status}")
        return url, headers, body
    raise FetchError("리디렉션이 너무 많습니다")


def robots_allows(url: str) -> bool | None:
    """우리 UA와 주요 AI 봇이 모두 허용돼야 True, 하나라도 막으면 False. robots.txt가 없으면(4xx) 허용,
    못 읽으면(5xx·연결 실패) None (허락을 확인하지 못했으니 읽지 않는다)."""
    u = urlparse(url)
    base = f"{u.scheme}://{u.netloc}"

    def load():
        rp = RobotFileParser()
        try:
            status, _, body = _get(base + "/robots.txt")
        except FetchError:
            return None
        if 400 <= status < 500:
            rp.allow_all = True
        elif status != 200:
            return None
        else:
            rp.parse(body.decode("utf-8", "replace").splitlines())
        return rp

    rp = cached(("robots", base), lambda: time.time() + CACHE_SECONDS, load)
    return None if rp is None else all(rp.can_fetch(a, url) for a in (UA, *AI_BOTS))


# ---------- 본문 추출 ----------
SKIP = {"script", "style", "noscript", "nav", "header", "footer", "aside", "form", "figure", "figcaption", "button",
        "iframe", "svg", "select", "ul", "ol", "table"}
BLOCKS = {"div", "article", "section", "main", "td"}
VOID = {"br", "img", "hr", "meta", "link", "input", "source", "wbr"}
JUNK = re.compile(r"(기자\s*$|기자\s*=|특파원|@[\w.-]+\.\w+|무단\s*전재|재배포\s*금지|ⓒ|©|Copyright|저작권자|관련\s*기사|"
                  r"^\s*[▶☞■◆▲△※]|구독|제보하기|좋아요|많이 본|추천 기사|AD\b|광고)", re.I)


class _Page(HTMLParser):
    """메타 태그와, 가장 글이 많은 블록(링크 글자는 빼고 센다)의 문단을 모은다."""

    def __init__(self, keep_tables: bool = False):
        super().__init__(convert_charrefs=True)
        self.skip_tags = SKIP - {"table", "form"} if keep_tables else SKIP  # 정부 게시판 보기 화면은 form > table > td 안에 본문
        self.meta, self.title = {}, ""
        self.stack: list[list] = []  # [tag, block_id or None]
        self.skip = 0
        self.in_title = self.in_a = False
        self.blocks: dict[int, dict] = {}
        self.next_id = 0

    def _block(self):
        for _, bid in reversed(self.stack):
            if bid is not None:
                return self.blocks[bid]
        return None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            k = (a.get("property") or a.get("name") or "").lower()
            if k and a.get("content"):
                self.meta.setdefault(k, a["content"])
            return
        if tag in VOID:
            if tag == "br" and (b := self._block()) is not None:
                b["parts"].append("\n")
            return
        if self.skip or tag in self.skip_tags:
            self.skip += 1
            self.stack.append([tag, None])
            return
        bid = None
        if tag in BLOCKS:
            bid = self.next_id
            self.next_id += 1
            self.blocks[bid] = {"parts": [], "text": 0, "link": 0}
        elif tag == "p" and (b := self._block()) is not None:
            b["parts"].append("\n")
        self.in_title |= tag == "title"
        self.in_a |= tag == "a"
        self.stack.append([tag, bid])

    def handle_endtag(self, tag):
        if tag in VOID or tag == "meta":
            return
        while self.stack:
            t, _ = self.stack.pop()
            if self.skip:
                self.skip -= 1
            if t == "title":
                self.in_title = False
            if t == "a":
                self.in_a = False
            if t == tag:
                break
        if tag == "p" and (b := self._block()) is not None:
            b["parts"].append("\n")

    def handle_data(self, data):
        if self.in_title and not self.title:
            self.title = data.strip()
        if self.skip:
            return
        b = self._block()
        if b is None:
            return
        n = len(data.strip())
        b["link" if self.in_a else "text"] += n
        if not self.in_a:
            b["parts"].append(data)


DATELINE = re.compile(r"^(?:[\(\[][^)\]]{1,30}[\)\]]\s*)?[가-힣]{2,5}\s*(?:기자|특파원)\s*=\s*")  # "(서울=연합뉴스) 홍길동 기자 = "


def _clean_lines(raw: str) -> str:
    lines = [DATELINE.sub("", re.sub(r"\s+", " ", ln).strip()) for ln in raw.split("\n")]
    keep = [ln for ln in lines if len(ln) >= 2 and not (JUNK.search(ln) and len(ln) < 80)]
    return "\n".join(keep)


def _public(host: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in PUBLIC_DOMAINS)


def extract(body: bytes, headers: dict, keep_tables: bool = False) -> dict:
    ctype = {k.lower(): v for k, v in headers.items()}.get("content-type", "")
    m = re.search(r"charset=([\w-]+)", ctype) or re.search(rb'<meta[^>]+charset=["\']?([\w-]+)', body[:4000], re.I)
    charset = (m.group(1).decode() if isinstance(m.group(1), bytes) else m.group(1)) if m else "utf-8"
    try:
        text = body.decode(charset, "replace")
    except LookupError:
        text = body.decode("utf-8", "replace")
    p = _Page(keep_tables)  # 정부 게시판은 본문이 표 칸(td) 안에 있다
    p.feed(text)
    best = max(p.blocks.values(), key=lambda b: b["text"] - 2 * b["link"], default=None)
    article = _clean_lines("".join(best["parts"])) if best else ""
    meta = p.meta
    return {
        "title": html.unescape(meta.get("og:title") or p.title or "").strip() or None,
        "press": meta.get("og:site_name") or None,
        "published_at": meta.get("article:published_time") or meta.get("og:article:published_time") or meta.get("pubdate") or None,
        "text": article,
    }


def read(url: str) -> dict:
    """{status, reason, url, title, press, published_at, text}. 성공·not_article만 1시간 메모리 캐시."""
    out = {"url": url, "title": None, "press": None, "published_at": None, "text": None}
    try:
        host = check_url(url)
    except Blocked as e:
        return {**out, "status": "blocked", "reason": str(e)}
    except FetchError as e:
        return {**out, "status": "fetch_error", "reason": str(e)}

    def load():
        try:
            allowed = robots_allows(url)
            if allowed is None:
                return {**out, "status": "fetch_error", "reason": f"{host}의 robots.txt를 확인하지 못해 읽지 않았습니다 (사이트 응답 오류). 잠시 뒤 다시 시도할 수 있다고 알릴 것"}
            if not allowed:
                return {**out, "status": "blocked", "blocked_by": "robots",
                        "reason": f"{host}는 robots.txt로 AI 봇의 접근을 막고 있어 본문을 읽지 않았습니다. "
                                  "사용자에게 '이 사이트는 AI 봇 접근을 막아 읽지 못했다'고 그대로 알리고 링크를 줄 것"}
            final, headers, body = fetch(url)
        except Blocked as e:
            return {**out, "status": "blocked", "reason": str(e)}
        except FetchError as e:
            return {**out, "status": "fetch_error", "reason": str(e)}
        info = extract(body, headers, keep_tables=_public(urlparse(final).hostname or ""))
        known = NEWS.press_name(final)  # config에 있는 언론사면 그 이름 (og:site_name은 "미래를 보는 창 - 전자신문"처럼 길 때가 있음)
        info["press"] = known if known != NEWS._host(final) else (info["press"] or known)
        if len(info["text"]) < MIN_TEXT:
            return {**out, **info, "url": final, "text": None, "status": "not_article", "reason": "기사 본문을 찾지 못했습니다 (목록·영상·로그인 페이지일 수 있음)"}
        t = info["text"]
        cut = len(t) > TEXT_MAX
        info["text"] = t[:TEXT_MAX - 1] + "…" if cut else t
        return {**out, **info, "url": final, "status": "ok",
                "reason": f"본문 {len(t)}자{' 중 앞 3000자' if cut else ''}. 요약에만 쓰고 원문을 길게 옮기지 말 것. 언론사와 링크를 함께 밝힐 것"}

    res = cached(("article", url), lambda: time.time() + CACHE_SECONDS, load)
    if res["status"] == "fetch_error":  # 일시적 실패는 캐시하지 않는다
        from app.sources import _cache
        _cache.pop(("article", url), None)
    return res
