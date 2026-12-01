"""관심 키워드로 최근 논문 찾기: OpenAlex works 검색 (무료, 키 없음). 홈페이지 '내 소식'의 논문·자료 칸.

받는 것: 제목, 학술지, 연도, 링크, OpenAlex 상세 페이지(항상 열림), 초록 첫 문장(있을 때만). 값을 만들지 않는다.
링크는 DOI → 논문 사이트 주소 순. DOI는 doi.org에 실제로 등록됐는지 확인하고, 없으면 다음 주소를 쓴다
(2026-12-01 확인: 등록 안 된 DOI, 개발용 주소 devkiss.kstudy.com이 404였다).
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import httpx

from app.sources import ApiError

URL = "https://api.openalex.org/works"
YEARS, PER_PAGE, CACHE_SEC, SUMMARY_MAX = 5, 6, 3600, 140
FIELDS = "id,title,doi,publication_year,primary_location,locations,abstract_inverted_index"
DOI_CHECK = "https://doi.org/api/handles/{doi}"
# OpenAlex가 주는 주소 중 그대로는 안 열리는 것 → 열리는 주소 (같은 논문 번호)
HOST_FIX = ((re.compile(r"^https?://devkiss\.kstudy\.com/", re.I), "https://kiss.kstudy.com/"),
            (re.compile(r"^http://koreascience\.or\.kr(:80)?/", re.I), "https://koreascience.or.kr/"))
_cache: dict[str, tuple[float, list[dict]]] = {}


def _abstract_first(inv: dict | None) -> str | None:
    """OpenAlex 초록(단어 → 위치 목록)을 다시 이어 첫 문장만. 없으면 None."""
    if not inv:
        return None
    words = sorted((pos, w) for w, ps in inv.items() for pos in ps)
    text = " ".join(w for _, w in words)
    first = re.split(r"(?<=[.!?。])\s", text, maxsplit=1)[0].strip()
    return first if len(first) <= SUMMARY_MAX else first[:SUMMARY_MAX - 1] + "…"


def fix_url(url: str | None) -> str | None:
    for pat, repl in HOST_FIX:
        if url and pat.match(url):
            return pat.sub(repl, url, count=1)
    return url


def item(w: dict) -> dict:
    """links: 연결 후보(앞이 우선). url은 그 첫째, DOI 확인 뒤 바뀔 수 있다."""
    pl = w.get("primary_location") or {}
    pages = [pl.get("landing_page_url")] + [loc.get("landing_page_url") for loc in w.get("locations") or []]
    links = list(dict.fromkeys(u for u in map(fix_url, [w.get("doi")] + pages) if u and u.startswith("http")))
    return {"title": " ".join((w.get("title") or "").split()),
            "venue": (pl.get("source") or {}).get("display_name"),
            "year": w.get("publication_year"),
            "url": links[0] if links else w.get("id"),
            "openalex_url": w.get("id"),
            "summary": _abstract_first(w.get("abstract_inverted_index")),
            "links": links}


def doi_registered(url: str) -> bool:
    """doi.org에 등록된 DOI인지. 확인이 안 되면(오류·시간 초과) 등록된 것으로 본다 (멀쩡한 링크를 버리지 않게)."""
    try:
        r = httpx.get(DOI_CHECK.format(doi=url.split("doi.org/", 1)[1]), timeout=4)
        return not (r.status_code == 404 or r.json().get("responseCode") == 100)
    except Exception:
        return True


def _settle_links(items: list[dict]) -> None:
    """DOI가 등록되지 않았으면 다음 후보(없으면 OpenAlex 상세)로. 후보 목록은 응답에서 뺀다."""
    dois = [i for i in items if "doi.org/" in (i["url"] or "")]
    with ThreadPoolExecutor(max_workers=6) as pool:
        ok = dict(zip((id(i) for i in dois), pool.map(lambda i: doi_registered(i["url"]), dois)))
    for i in items:
        if not ok.get(id(i), True):
            i["url"] = next((u for u in i["links"] if "doi.org/" not in u), i["openalex_url"])
        del i["links"]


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
        _settle_links(items)
        _cache[key] = (time.time() + CACHE_SEC, items)
        return items
    raise last
