"""기사 본문 읽기 (/news/read): 주소 거부(SSRF), robots.txt, 본문 추출, 실패 status. 네트워크 없음.
아래 HTML은 언론사 기사 페이지 구조만 흉내 낸 가짜 글이다 (실제 기사를 저장소에 두지 않음)."""
import pytest
from fastapi.testclient import TestClient

from app import article as A
from app import sources
from app.main import app

KEY = {"X-API-Key": "test-key"}
_real_get = A._get  # 크기 제한 테스트용 (fixture가 바꾸기 전 원본)
c = TestClient(app)
GOOD = "https://www.yna.co.kr/view/AKR20261112000100017"
PARA = "가상의 정책 발표에 관한 시험용 문단입니다. 실제 기사가 아니며 구조만 흉내 냈습니다. " * 3
PAGE = f"""<!doctype html><html><head><meta charset="utf-8">
<title>창 제목 | 연합뉴스</title>
<meta property="og:title" content="시험용 기사 제목: 청년 디지털 훈련 확대">
<meta property="og:site_name" content="연합뉴스">
<meta property="article:published_time" content="2026-11-12T09:00:00+09:00">
<script>var ad = "광고 스크립트";</script></head><body>
<header><nav><a href="/">홈</a> <a href="/politics">정치</a></nav></header>
<div class="ad-banner">광고</div>
<article><div id="articleWrap">
  <p>(서울=연합뉴스) 홍길동 기자 = {PARA}</p>
  <p>{PARA}</p>
  <figure><img src="x.jpg"><figcaption>사진 설명은 빼야 함</figcaption></figure>
  <p>{PARA}</p>
  <p>hong@example.invalid</p>
  <p>ⓒ 시험통신, 무단 전재 및 재배포 금지</p>
</div></article>
<aside><h3>관련 기사</h3><ul><li><a href="/1">다른 기사 1</a></li><li><a href="/2">다른 기사 2</a></li></ul></aside>
<footer>회사 소개</footer></body></html>""".encode()


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("SERVER_API_KEY", "test-key")
    monkeypatch.setattr(A, "_resolve", lambda host: ["8.8.8.8"])
    sources._cache.clear()
    calls = []

    def fake_get(url):
        calls.append(url)
        if url.endswith("/robots.txt"):
            return 200, {}, b"User-agent: *\nAllow: /\n"
        return 200, {"content-type": "text/html; charset=utf-8"}, PAGE
    monkeypatch.setattr(A, "_get", fake_get)
    return calls


def read(url):
    return c.post("/news/read", headers=KEY, json={"url": url}).json()


@pytest.mark.parametrize("url", [
    "https://n.news.naver.com/mnews/article/001/0012345678",  # 네이버 뉴스: robots.txt가 AI·RAG 금지
    "https://news.naver.com/main/read.naver?oid=001&aid=1",
    "https://evil.example.com/a",                              # 허용 목록 밖
    "https://yna.co.kr.evil.example.com/a",                     # 허용 도메인으로 끝나는 척
    "https://www.yna.co.kr@evil.example.com/a",                 # userinfo 속이기
    "http://localhost/admin", "http://127.0.0.1/", "http://10.0.0.5/", "http://[::1]/", "http://169.254.169.254/latest/meta-data",
    "https://www.yna.co.kr:8443/view/1",                        # 기본 포트 아님
    "file:///etc/passwd", "ftp://www.yna.co.kr/x", "javascript:alert(1)",
])
def test_blocked_addresses(url, env):
    r = read(url)
    assert r["status"] == "blocked" and r["text"] is None
    assert not [u for u in env if "robots" not in u]  # 거부된 주소로는 요청하지 않았다


def test_dns_to_private_ip_blocked(monkeypatch):
    monkeypatch.setattr(A, "_resolve", lambda host: ["10.1.2.3"])
    assert read(GOOD)["status"] == "blocked"


def test_redirect_outside_allowlist_blocked(monkeypatch):
    def fake_get(url):
        if url.endswith("/robots.txt"):
            return 404, {}, b""
        return 302, {"Location": "http://169.254.169.254/latest/meta-data"}, b""
    monkeypatch.setattr(A, "_get", fake_get)
    r = read(GOOD)
    assert r["status"] == "blocked" and "IP" in r["reason"]


def test_robots_disallowing_ai_bots_blocked(monkeypatch):
    def fake_get(url):
        if url.endswith("/robots.txt"):
            return 200, {}, b"User-agent: *\nAllow: /\n\nUser-agent: GPTBot\nDisallow: /\n"
        raise AssertionError("robots.txt가 막으면 본문을 요청하면 안 됨")
    monkeypatch.setattr(A, "_get", fake_get)
    r = read(GOOD)
    assert r["status"] == "blocked" and "robots.txt" in r["reason"]


def test_extracts_body_without_ads_bylines_related(env):
    r = read(GOOD)
    assert r["status"] == "ok", r
    assert r["title"] == "시험용 기사 제목: 청년 디지털 훈련 확대" and r["press"] == "연합뉴스"
    assert r["published_at"].startswith("2026-11-12")
    t = r["text"]
    assert "시험용 문단" in t and len(t) <= A.TEXT_MAX
    for junk in ("광고", "홍길동 기자", "hong@", "무단 전재", "관련 기사", "다른 기사", "사진 설명", "회사 소개", "정치"):
        assert junk not in t, junk
    n = len(env)
    assert read(GOOD)["status"] == "ok" and len(env) == n  # 1시간 메모리 캐시: 다시 요청하지 않음


def test_long_body_capped(monkeypatch):
    big = PAGE.replace(PARA.encode(), (PARA * 20).encode())
    monkeypatch.setattr(A, "_get", lambda url: (200, {}, b"") if url.endswith("robots.txt") else (200, {}, big))
    r = read(GOOD)
    assert r["status"] == "ok" and len(r["text"]) == A.TEXT_MAX and r["text"].endswith("…")


def test_failures_return_status(monkeypatch):
    def timeout(url):
        if url.endswith("/robots.txt"):
            return 404, {}, b""
        raise A.FetchError("8초 안에 응답하지 않았습니다")
    monkeypatch.setattr(A, "_get", timeout)
    assert read(GOOD)["status"] == "fetch_error"
    monkeypatch.setattr(A, "_get", lambda url: (404, {}, b"") if url.endswith("robots.txt") else (500, {}, b""))
    assert read(GOOD)["status"] == "fetch_error"  # 실패는 캐시하지 않아 다시 시도된다
    short = "<html><head><title>x</title></head><body><div><a href='/1'>목록</a> <p>짧음</p></div></body></html>".encode()
    monkeypatch.setattr(A, "_get", lambda url: (404, {}, b"") if url.endswith("robots.txt") else (200, {}, short))
    assert read(GOOD)["status"] == "not_article"


def test_size_limit(monkeypatch):
    class R:
        status_code, headers = 200, {}
        def iter_bytes(self):
            while True:
                yield b"x" * 100_000
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class C:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def stream(self, *a): return R()
    monkeypatch.setattr(A.httpx, "Client", C)
    with pytest.raises(A.FetchError, match="너무 큽니다"):
        _real_get("https://www.yna.co.kr/x")


def test_requires_key_and_in_dify_spec():
    assert c.post("/news/read", json={"url": GOOD}).status_code == 401
    op = c.get("/openapi.json").json()["paths"]["/news/read"]["post"]
    assert op["operationId"] == "read_article"
