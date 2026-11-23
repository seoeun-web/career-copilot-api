"""노션 연동 (OWNER_EMAIL 계정 전용). 홈페이지 전용 노션 통합 토큰으로 읽기만 한다.
환경변수: NOTION_TOKEN, NOTES_ROOT_PAGE_ID(노트 루트 페이지), RECORDS_DB_ID(일정 DB). 일정 DB 속성: 제목·날짜·구분·메모·출처링크.
통합에 공유된 페이지만 읽힌다 (노트 루트, 일정 DB, 프로젝트 페이지를 노션에서 이 통합에 공유해야 함)."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import httpx

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
MAX_PAGES = 40
MAX_BLOCKS = 100


class NotionError(Exception):
    pass


def configured() -> bool:
    return bool(os.environ.get("NOTION_TOKEN"))


def _call(method: str, path: str, **kw) -> dict:
    token = os.environ.get("NOTION_TOKEN", "")
    if not token:
        raise NotionError("서버에 NOTION_TOKEN이 설정되지 않음")
    try:
        r = httpx.request(method, f"{API}/{path}", timeout=15, **kw,
                          headers={"Authorization": f"Bearer {token}", "Notion-Version": VERSION})
    except httpx.HTTPError as e:
        raise NotionError(f"노션 연결 실패 ({type(e).__name__})")
    if r.status_code >= 400:
        raise NotionError(f"노션 오류 HTTP {r.status_code}: {r.json().get('message', '')[:120] if r.content else ''}")
    return r.json()


def _plain(rich) -> str:
    return "".join(t.get("plain_text", "") for t in rich or [])


def _title(page: dict) -> str:
    for p in (page.get("properties") or {}).values():
        if p.get("type") == "title":
            return _plain(p["title"])
    return ""


def _page_text(page_id: str) -> str:
    d = _call("GET", f"blocks/{page_id}/children", params={"page_size": MAX_BLOCKS})
    out = []
    for b in d.get("results", []):
        rich = (b.get(b.get("type"), {}) or {}).get("rich_text")
        if rich:
            out.append(_plain(rich))
    return "\n".join(out)


def candidate_texts() -> list[str]:
    """통합에 공유된 페이지(노트·프로젝트) 제목+본문 첫 블록들, 일정 DB 행 제목·메모."""
    pages = _call("POST", "search", json={"filter": {"property": "object", "value": "page"}, "page_size": MAX_PAGES,
                                          "sort": {"direction": "descending", "timestamp": "last_edited_time"}}).get("results", [])
    with ThreadPoolExecutor(5) as ex:
        bodies = list(ex.map(lambda p: _page_text(p["id"]), pages))
    texts = [f"{_title(p)}\n{b}" for p, b in zip(pages, bodies)]
    db = os.environ.get("RECORDS_DB_ID")
    if db:
        for row in _call("POST", f"databases/{db}/query", json={"page_size": 100}).get("results", []):
            props = row.get("properties", {})
            texts.append(f"{_plain(props.get('제목', {}).get('title'))} {_plain(props.get('메모', {}).get('rich_text'))}")
    return texts


def summary(today: date, limit: int = 5) -> dict:
    """최근 수정된 노트 페이지와 일정 DB의 다가오는 일정."""
    pages = _call("POST", "search", json={"filter": {"property": "object", "value": "page"}, "page_size": 20,
                                          "sort": {"direction": "descending", "timestamp": "last_edited_time"}}).get("results", [])
    db = os.environ.get("RECORDS_DB_ID", "")
    notes = [{"title": _title(p) or "(제목 없음)", "url": p.get("url"), "last_edited": p.get("last_edited_time", "")[:10]}
             for p in pages if (p.get("parent") or {}).get("database_id", "").replace("-", "") != db.replace("-", "")][:limit]
    events = []
    if db:
        q = {"filter": {"property": "날짜", "date": {"on_or_after": today.isoformat()}},
             "sorts": [{"property": "날짜", "direction": "ascending"}], "page_size": 10}
        for row in _call("POST", f"databases/{db}/query", json=q).get("results", []):
            p = row.get("properties", {})
            d = (p.get("날짜") or {}).get("date") or {}
            events.append({"title": _plain((p.get("제목") or {}).get("title")), "start": d.get("start"), "end": d.get("end"),
                           "category": ((p.get("구분") or {}).get("select") or {}).get("name"), "url": row.get("url")})
    return {"notes": notes, "events": events}
