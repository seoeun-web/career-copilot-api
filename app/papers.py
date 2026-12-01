"""관심 키워드로 최근 논문 찾기: OpenAlex works 검색 (무료, 키 없음). 홈페이지 '내 소식'의 논문·자료 칸.

받는 것: 제목, 학술지, 연도, 링크(DOI → 출판사 페이지 → OpenAlex 순), 초록 첫 문장(있을 때만). 값을 만들지 않는다.
"""
from __future__ import annotations

import re
import time
from datetime import date

import httpx

from app.sources import ApiError

URL = "https://api.openalex.org/works"
YEARS, PER_PAGE, CACHE_SEC, SUMMARY_MAX = 5, 6, 3600, 140
FIELDS = "id,title,doi,publication_year,primary_location,abstract_inverted_index"
_cache: dict[str, tuple[float, list[dict]]] = {}


def _abstract_first(inv: dict | None) -> str | None:
    """OpenAlex 초록(단어 → 위치 목록)을 다시 이어 첫 문장만. 없으면 None."""
    if not inv:
        return None
    words = sorted((pos, w) for w, ps in inv.items() for pos in ps)
    text = " ".join(w for _, w in words)
    first = re.split(r"(?<=[.!?。])\s", text, maxsplit=1)[0].strip()
    return first if len(first) <= SUMMARY_MAX else first[:SUMMARY_MAX - 1] + "…"


def item(w: dict) -> dict:
    pl = w.get("primary_location") or {}
    return {"title": " ".join((w.get("title") or "").split()),
            "venue": (pl.get("source") or {}).get("display_name"),
            "year": w.get("publication_year"),
            "url": w.get("doi") or pl.get("landing_page_url") or w.get("id"),
            "summary": _abstract_first(w.get("abstract_inverted_index"))}


def search(keyword: str, today: date | None = None) -> list[dict]:
    """최근 YEARS년 논문을 관련도순 PER_PAGE건. 같은 키워드는 1시간 캐시. 실패하면 ApiError."""
    key = keyword.casefold()
    hit = _cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    since = (today or date.today()).year - YEARS
    params = {"search": keyword, "per_page": PER_PAGE, "sort": "relevance_score:desc", "select": FIELDS,
              "filter": f"from_publication_date:{since}-01-01"}
    last = None
    for _ in range(2):  # 최초 1회 + 재시도 1회
        try:
            r = httpx.get(URL, params=params, timeout=10, headers={"User-Agent": "career-copilot"})
        except httpx.TimeoutException:
            last = ApiError("timeout", "OpenAlex가 10초 안에 응답하지 않음")
            continue
        except httpx.HTTPError as e:
            last = ApiError("server", f"연결 실패 ({type(e).__name__})")
            continue
        if r.status_code >= 500 or r.status_code == 429:
            last = ApiError("server", f"HTTP {r.status_code}")
            continue
        if r.status_code != 200:
            raise ApiError("bad_response", f"HTTP {r.status_code}")
        try:
            items = [item(w) for w in r.json().get("results") or [] if w.get("title")]
        except ValueError:
            raise ApiError("bad_response", "JSON 파싱 실패")
        _cache[key] = (time.time() + CACHE_SEC, items)
        return items
    raise last
