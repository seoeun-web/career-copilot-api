"""관심 키워드 뉴스: 실제 네이버(NCP) 뉴스 응답 fixture로 필터·중복 제거·정렬·캐시·오류를 확인."""
import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import news as N
from app import sources as src
from app.main import app

FIX = Path(__file__).parent / "fixtures"
TECH = json.loads((FIX / "naver_news_ai_tech.json").read_text(encoding="utf-8"))["items"]
POLICY = json.loads((FIX / "naver_news_ai_policy.json").read_text(encoding="utf-8"))["items"]
NOW = datetime(2026, 11, 7, 18, 0, tzinfo=src.KST)
H = {"X-API-Key": "k"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SERVER_API_KEY", "k")
    src._cache.clear()
    yield TestClient(app)
    src._cache.clear()


def test_normalize_filters_dedupes_and_sorts():
    items = N.normalize(TECH + TECH, "인공지능", 30, NOW, "tech")  # 같은 응답 두 번 → 중복 제거 확인
    assert items and len({i["url"] for i in items}) == len(items)
    assert all("entertain." not in i["url"] and "entertain." not in (i["naver_url"] or "") for i in items)
    assert all("인공지능" in i["title"].replace(" ", "") for i in items)
    assert all(any(w in (i["title"] + i["summary"]).replace(" ", "") for w in ("기술", "개발")) for i in items)  # 분류 단어
    assert [i["published_at"] for i in items] == sorted((i["published_at"] for i in items), reverse=True)
    assert all(len(i["summary"]) <= N.SUMMARY_MAX and "<b>" not in i["title"] for i in items)
    assert set(items[0]) == {"title", "url", "naver_url", "press", "published_at", "summary", "category"}  # 본문 필드 없음


def test_near_duplicate_titles_and_window():
    a = {"title": "AI <b>인공지능</b> 인재 양성 본격화", "originallink": "https://a.com/1", "link": "https://a.com/1",
         "description": "인공지능 기술", "pubDate": "Sat, 07 Nov 2026 10:00:00 +0900"}
    b = dict(a, title="AI 인공지능 인재 양성 본격화!", originallink="https://b.com/2", link="https://b.com/2")
    old = dict(a, originallink="https://c.com/3", link="https://c.com/3", title="옛 인공지능 기사", pubDate="Mon, 01 Sep 2026 10:00:00 +0900")
    ent = dict(a, title="인공지능 기술 듀엣 무대", originallink="https://d.com/4", link="https://m.entertain.naver.com/article/1")
    assert [i["url"] for i in N.normalize([a, b, old, ent], "인공지능", 30, NOW, "tech")] == ["https://a.com/1"]


def test_keyword_must_appear_as_phrase():
    base = {"originallink": "https://a.com/1", "link": "https://a.com/1", "pubDate": "Sat, 07 Nov 2026 10:00:00 +0900"}
    scattered = dict(base, title="데이터센터 규제 강화", description="시장 데이터 분석 기술 보고서")  # 키워드가 요약에만
    phrase = dict(base, originallink="https://b.com/2", link="https://b.com/2", title="데이터분석 기술 교육", description="")
    assert [i["url"] for i in N.normalize([scattered, phrase], "데이터 분석", 30, NOW, "tech")] == ["https://b.com/2"]


def test_press_name_from_domain():
    assert N.press_name("https://www.yna.co.kr/view/AKR1") == "연합뉴스"
    assert N.press_name("https://news.example-local.kr/a") == "news.example-local.kr"


def test_endpoint_ok_cache_and_limits(client, monkeypatch):
    calls = []
    monkeypatch.setattr(N, "_fetch", lambda q: calls.append(q) or (TECH if "기술" in q or "개발" in q else POLICY))
    monkeypatch.setattr(N, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: NOW)}))
    d = client.get("/news/search", params={"keyword": "인공지능", "category": "tech", "limit": 5}, headers=H).json()
    assert d["status"] == "ok" and len(d["items"]) == 5 and d["cached"] is False
    assert calls == ["인공지능 기술", "인공지능 개발"] and d["query"]["search_terms"] == calls
    d2 = client.get("/news/search", params={"keyword": "인공지능", "category": "tech", "limit": 5}, headers=H).json()
    assert d2["cached"] is True and len(calls) == 2 and d2["items"] == d["items"]  # 1시간 캐시
    p = client.get("/news/search", params={"keyword": "인공지능", "category": "policy"}, headers=H).json()
    assert p["status"] == "ok" and all(i["category"] == "policy" for i in p["items"])


def test_endpoint_errors(client, monkeypatch):
    assert client.get("/news/search", params={"keyword": "AI"}).status_code == 401
    bad = client.get("/news/search", params={"keyword": "AI", "category": "sports"}, headers=H).json()
    assert bad["status"] == "invalid_input" and "tech" in bad["reason"]
    monkeypatch.delenv("NAVER_CLIENT_ID", raising=False)
    e = client.get("/news/search", params={"keyword": "AI"}, headers=H).json()
    assert e["status"] == "api_error" and "NAVER_CLIENT_ID" in e["reason"]
    monkeypatch.setattr(N, "_fetch", lambda q: [])
    n = client.get("/news/search", params={"keyword": "없는키워드"}, headers=H).json()
    assert n["status"] == "no_result" and "days" in n["reason"]


def test_categories_are_config_driven():
    assert {k: v["label"] for k, v in N.CATEGORIES.items()} == {"tech": "기술", "policy": "정책", "trend": "최근 트렌드"}
    assert all(v["query_terms"] for v in N.CATEGORIES.values())
