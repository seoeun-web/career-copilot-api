"""구글 검색 결과 (Apify 액터 scraperlink/google-search-results-serp-scraper). 홈 뉴스의 '구글에서 더 찾기'용.

무료 한도가 한 달 100회(서비스 전체)라 버튼을 누를 때만 부르고, 키워드별로 하루 동안 메모리에 캐시한다.
구글 검색 화면을 대신 가져오는 방식이라 구글 약관상 회색 지대: 수업 시연용 (docs/service-design.md).
키: APIFY_TOKEN (서버에서만, URL이 아니라 Authorization 헤더로 보내 로그에 남지 않게).
"""
from __future__ import annotations

import json
import os
import time

import httpx

from app import news as NEWS
from app.sources import ApiError, cached

ACTOR_URL = "https://api.apify.com/v2/acts/scraperlink~google-search-results-serp-scraper/run-sync-get-dataset-items"
CACHE_SECONDS = 24 * 3600
TIMEOUT = 60


def _results(items) -> list[dict]:
    """액터 출력 모양이 문서마다 달라(README: {query, results:[...]}, 스키마: searchResults 문자열) 둘 다 받는다."""
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        rows = it.get("results")
        if rows is None and isinstance(it.get("searchResults"), str):
            try:
                rows = json.loads(it["searchResults"])
            except ValueError:
                rows = []
        if rows is None and it.get("url"):
            rows = [it]
        out += [r for r in rows or [] if isinstance(r, dict)]
    return out


def search(keyword: str) -> list[dict]:
    """[{title, url, press, published_at(None), summary, source: "google"}]. 최근 1주, 한국어."""
    token = os.environ.get("APIFY_TOKEN", "")
    if not token:
        raise ApiError("auth", "서버에 APIFY_TOKEN이 설정되지 않음")

    def fetch():
        try:
            r = httpx.post(ACTOR_URL, params={"timeout": TIMEOUT}, timeout=TIMEOUT + 10,
                           headers={"Authorization": f"Bearer {token}"},
                           json={"keyword": f"{keyword} 뉴스", "limit": "10", "gl": "KR", "hl": "ko", "lr": "lang_ko", "tbs": "qdr:w"})
        except httpx.TimeoutException:
            raise ApiError("timeout", f"구글 검색이 {TIMEOUT}초 안에 끝나지 않음")
        except httpx.HTTPError as e:
            raise ApiError("server", f"연결 실패 ({type(e).__name__})")
        if r.status_code in (401, 403):
            raise ApiError("auth", f"HTTP {r.status_code}")
        if r.status_code == 402:
            raise ApiError("auth", "이번 달 무료 검색 횟수(100회)를 다 썼음")
        if r.status_code not in (200, 201):
            try:  # Apify·액터의 오류 문구 (입력 오류 이유 등, 비밀값 없음)
                why = (r.json().get("error") or {}).get("message", "") if isinstance(r.json(), dict) else ""
            except ValueError:
                why = ""
            raise ApiError("server", f"HTTP {r.status_code} {why[:150]}".strip())
        out = []
        for x in _results(r.json()):
            url = x.get("url") or x.get("link") or ""
            if not url.startswith("http"):
                continue
            desc = " ".join((x.get("description") or x.get("snippet") or "").split())
            out.append({"title": " ".join((x.get("title") or "").split()) or url, "url": url, "press": NEWS.press_name(url),
                        "published_at": None, "summary": desc[:NEWS.SUMMARY_MAX], "source": "google"})
        return out

    return cached(("google", keyword.lower()), lambda: time.time() + CACHE_SECONDS, fetch)
