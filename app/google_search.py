"""구글 검색 뉴스 (Gemini API의 Google 검색 그라운딩, Interactions API). 홈 뉴스에서 네이버 기사를 다 본 다음 차례에 쓴다.

약관(Gemini API 추가 약관 "Grounding with Google Search")에 맞춰:
- 그라운딩 결과는 같이 온 Search Suggestions(구글 검색 추천)와 함께만 보여 준다 → suggestions_html을 화면에 그대로 넣는다.
- 결과를 고치거나 다른 내용을 섞지 않는다 → 네이버 목록과 합치거나 걸러내지 않고 따로 한 페이지로 보여 준다.
  "뉴스만"은 결과를 걸러서가 아니라 요청 문장에서 정한다.
- 캐시하지 않는다 (요청할 때마다 새로).
출처 인용(url_citation)이 없는 줄은 지어낸 것일 수 있어 보여 주지 않는다.
무료: Gemini 3 이상 모델 공용 월 5,000 검색. 키: GEMINI_API_KEY (헤더로만), 모델: GEMINI_MODEL.
"""
from __future__ import annotations

import os
import re

import httpx

from app.sources import ApiError

API = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"
DEFAULT_MODEL = "gemini-3.5-flash-lite"  # 구글 검색을 지원하는 가장 싼 모델 (토큰 비용은 무료 검색 횟수와 별도)
TIMEOUT = 60
PROMPT = ("'{kw}' 관련해 최근 7일 안에 나온 국내외 언론사 뉴스 기사를 구글 검색으로 찾아 최대 6개 알려줘. 외국 언론사 기사도 괜찮다. "
          "블로그·유튜브·카페·위키·커뮤니티·기업 홍보 페이지는 빼고 언론사 뉴스 기사만. 외국 기사도 제목·요약은 한국어로. "
          "한 줄에 기사 하나씩, 다른 말 없이 이 형식으로만 써: 제목 | 언론사 | YYYY-MM-DD | 한두 문장 요약")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def error_message(r: httpx.Response) -> str:
    """구글 오류 문구. 응답이 {"error": {...}} 또는 [{"error": {...}}] 둘 다 올 수 있다. 못 읽으면 ""."""
    try:
        d = r.json()
    except ValueError:
        return ""
    if isinstance(d, list):
        d = d[0] if d else {}
    err = d.get("error") if isinstance(d, dict) else None
    return str(err.get("message", "")) if isinstance(err, dict) else ""


def _parse(data: dict) -> tuple[list[dict], str]:
    """(기사 목록, 검색 추천 HTML). 줄마다 겹치는 url_citation의 첫 링크를 쓴다. 인용 없는 줄은 뺀다."""
    text, cites, suggestions = "", [], ""
    for step in data.get("steps") or []:
        if step.get("type") == "google_search_result":
            for res in step.get("result") or []:
                suggestions = suggestions or res.get("search_suggestions") or ""
        if step.get("type") == "model_output":
            for part in step.get("content") or []:
                if part.get("type") != "text":
                    continue
                base = len(text)
                text += part.get("text") or ""
                for a in part.get("annotations") or []:
                    if a.get("type") == "url_citation" and a.get("url"):
                        s = a.get("start_index", a.get("startIndex", 0)) or 0
                        e = a.get("end_index", a.get("endIndex", s)) or s
                        cites.append((base + s, base + e, a["url"]))
    items, pos = [], 0
    for line in text.split("\n"):
        start, end = pos, pos + len(line)
        pos = end + 1
        cols = [c.strip() for c in line.strip().lstrip("-*0123456789. ").split("|")]
        if len(cols) < 2 or not cols[0]:
            continue
        url = next((u for s, e, u in cites if s < end and e > start), None)
        if not url:
            continue
        date = cols[2] if len(cols) > 2 and _DATE.match(cols[2]) else None
        items.append({"title": cols[0], "url": url, "press": cols[1] or None, "published_at": date,
                      "summary": cols[3] if len(cols) > 3 else "", "source": "google"})
    return items, suggestions


def search(keyword: str, model: str | None = None) -> tuple[list[dict], str]:
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise ApiError("auth", "서버에 GEMINI_API_KEY가 설정되지 않음")
    try:
        r = httpx.post(API, timeout=TIMEOUT,
                       headers={"x-goog-api-key": key, "Content-Type": "application/json", "Api-Revision": API_REVISION},
                       json={"model": model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL,
                             "input": PROMPT.format(kw=keyword), "tools": [{"type": "google_search"}]})
    except httpx.TimeoutException:
        raise ApiError("timeout", f"구글 검색이 {TIMEOUT}초 안에 끝나지 않음")
    except httpx.HTTPError as e:
        raise ApiError("server", f"연결 실패 ({type(e).__name__})")
    if r.status_code != 200:
        why = error_message(r)  # 모델 이름·한도 등, 비밀값 없음
        raise ApiError("auth" if r.status_code in (401, 403) else "server", f"HTTP {r.status_code} {why[:150]}".strip())
    try:
        return _parse(r.json())
    except (ValueError, AttributeError, TypeError):
        raise ApiError("bad_response", "응답 형식을 읽지 못함")
