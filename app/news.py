"""관심 키워드 뉴스: 네이버 뉴스 검색(NCP API HUB). 제목·링크·언론사·날짜·짧은 요약만 다루고 본문은 저장하지 않는다.

키: NAVER_CLIENT_ID / NAVER_CLIENT_SECRET (NCP Application 키, 서버에서만). 분류는 config/news_categories.json.
"""
from __future__ import annotations

import difflib
import email.utils
import html
import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.sources import KST, ApiError, cached

NEWS_URL = "https://naverapihub.apigw.ntruss.com/search/v1/news"
CONFIG = json.loads((Path(__file__).resolve().parent.parent / "config" / "news_categories.json").read_text(encoding="utf-8"))
CATEGORIES: dict = CONFIG["categories"]
SUMMARY_MAX = 300  # 네이버 요약문은 대개 이보다 짧아 그대로 나간다
SIMILAR = 0.85
EXCLUDED_HOST = re.compile(r"(?:^|\.)(entertain|sports)\.")  # 네이버 연예·스포츠 모음 (언론사 아님)
TAG = re.compile(r"<[^>]+>")
SEEN_HOSTS: set[str] = set()  # 검색 결과에 나온 원문 도메인 (기사 읽기 허용 목록, 인스턴스 메모리)


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG.sub("", s or ""))).strip()


def _host(url: str) -> str:
    h = (urlparse(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def press_name(url: str) -> str:
    """언론사 이름. 네이버 응답에 언론사 필드가 없어 원문 주소의 도메인으로 정한다 (config에 없으면 도메인 그대로)."""
    h = _host(url)
    for dom, name in CONFIG["press_names"].items():
        if h == dom or h.endswith("." + dom):
            return name
    return h


def _fetch(query: str) -> list[dict]:
    cid, secret = os.environ.get("NAVER_CLIENT_ID", ""), os.environ.get("NAVER_CLIENT_SECRET", "")
    if not cid or not secret:
        raise ApiError("auth", "서버에 NAVER_CLIENT_ID/NAVER_CLIENT_SECRET가 설정되지 않음")
    last = None
    for _ in range(2):
        try:
            r = httpx.get(NEWS_URL, params={"query": query, "display": 50, "sort": "sim"}, timeout=10,
                          headers={"X-NCP-APIGW-API-KEY-ID": cid, "X-NCP-APIGW-API-KEY": secret})
        except httpx.TimeoutException:
            last = ApiError("timeout", "네이버 뉴스 검색이 10초 안에 응답하지 않음")
            continue
        except httpx.HTTPError as e:
            last = ApiError("server", f"연결 실패 ({type(e).__name__})")
            continue
        if r.status_code in (401, 403):
            raise ApiError("auth", f"HTTP {r.status_code}")
        if r.status_code >= 500:
            last = ApiError("server", f"HTTP {r.status_code}")
            continue
        if r.status_code != 200:
            raise ApiError("bad_response", f"HTTP {r.status_code}")
        try:
            return r.json().get("items") or []
        except ValueError:
            raise ApiError("bad_response", "JSON 파싱 실패")
    raise last


def _compact(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def normalize(raw: list[dict], keyword: str, days: int, now: datetime, category: str) -> list[dict]:
    """기간·연예/스포츠로 거르고, 제목에 키워드(띄어쓰기 무시, 붙은 형태), 제목+요약에 분류 단어 중 하나가 있어야 남긴다.
    (요약은 여러 소식을 묶은 기사에서 키워드가 스쳐 지나가는 경우가 많아 키워드는 제목으로만 판단)
    원문 링크와 비슷한 제목(≥0.85)으로 중복 제거, 최신순."""
    kw = _compact(keyword)
    terms = [_compact(t) for t in CATEGORIES[category]["query_terms"]]
    since = now - timedelta(days=days)
    out, seen_links, titles = [], set(), []
    for it in raw:
        try:
            pub = email.utils.parsedate_to_datetime(it.get("pubDate", "")).astimezone(KST)
        except (TypeError, ValueError):
            continue
        if pub < since or pub > now + timedelta(hours=1):
            continue
        link = it.get("originallink") or it.get("link") or ""
        if not link.startswith("http") or EXCLUDED_HOST.search(_host(it.get("link") or "")) or EXCLUDED_HOST.search(_host(link)):
            continue
        title, summary = _clean(it.get("title")), _clean(it.get("description"))
        if kw not in _compact(title) or not any(t in _compact(f"{title} {summary}") for t in terms):
            continue
        if link in seen_links or any(difflib.SequenceMatcher(None, re.sub(r"\s+", "", title.lower()), t).ratio() >= SIMILAR for t in titles):
            continue
        seen_links.add(link)
        SEEN_HOSTS.add(_host(link))
        titles.append(re.sub(r"\s+", "", title.lower()))
        out.append({"title": title, "url": link, "naver_url": it.get("link") if it.get("link") != link else None,
                    "press": press_name(link), "published_at": pub.isoformat(timespec="minutes"),
                    "summary": summary if len(summary) <= SUMMARY_MAX else summary[:SUMMARY_MAX - 1] + "…",
                    "category": category})
    return sorted(out, key=lambda x: x["published_at"], reverse=True)


def _similar(a: str, b: str) -> bool:
    return difflib.SequenceMatcher(None, re.sub(r"\s+", "", a.lower()), re.sub(r"\s+", "", b.lower())).ratio() >= SIMILAR


def search_all(keyword: str, days: int) -> tuple[list[dict], str]:
    """모든 분류를 합친 한 목록 (홈 화면용). 분류마다 1시간 캐시된 결과를 모아 같은 링크·비슷한 제목(≥0.85)은 하나만, 최신순."""
    merged, fetched_at = [], ""
    for cat in CATEGORIES:
        items, fetched_at, _ = search(keyword, cat, days)
        merged += items
    out = []
    for it in sorted(merged, key=lambda x: x["published_at"], reverse=True):
        if any(it["url"] == o["url"] or _similar(it["title"], o["title"]) for o in out):
            continue
        out.append({k: v for k, v in it.items() if k != "category"})
    return out, fetched_at


def search(keyword: str, category: str, days: int, now: datetime | None = None) -> tuple[list[dict], str, bool]:
    """(기사 목록, 조회 시각, 캐시 여부). 네이버에서 관련도순 50건씩 받아 거른 뒤 최신순. 키워드·분류·기간별 1시간 캐시 (인스턴스 메모리라 Vercel에서는 인스턴스마다 따로)."""
    hit = {"cached": True}

    def fetch():
        hit["cached"] = False
        t = now or datetime.now(KST)
        raw = [it for term in CATEGORIES[category]["query_terms"] for it in _fetch(f"{keyword} {term}")]
        return normalize(raw, keyword, days, t, category), t.isoformat(timespec="seconds")

    items, fetched_at = cached(("news", keyword.lower(), category, days), lambda: time.time() + CONFIG["cache_seconds"], fetch)
    return items, fetched_at, hit["cached"]
