"""홈 화면 "할 일": 사용자 노션의 할 일 데이터베이스(날짜 → 노션 캘린더)에 쓰고 읽는다.

처음 할 일을 추가할 때, 사용자가 노션 연결 때 허용한 페이지 안에 "할 일 · Career Copilot" 데이터베이스
(할 일·날짜·완료 + 캘린더 보기)를 만들고 그 ID를 notion_connections에 기억한다.
노션 API 2026-03-11 (보기·data source). 모든 호출은 그 사용자의 토큰으로만.
"""
from __future__ import annotations

import re

from app import notion_connect as nc
from app import notion_templates as nt
from app.users import User, UserError

TITLE, DATE, DONE = "할 일", "날짜", "완료"
DB_TITLE = "할 일 · Career Copilot"
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _call(token: str, method: str, path: str, body: dict | None = None) -> dict:
    try:
        return nt.request(token, method, path, body)
    except nt.NotionError as e:
        raw = f"(노션 {e.status} {e.code}: {e.message})"
        if e.status in (401, 403, 404):
            raise UserError(404, f"노션에서 할 일 데이터베이스나 페이지에 접근할 수 없어요 {raw}") from e
        raise UserError(502, f"노션 오류 {raw}") from e


def _stored(user: User) -> dict:
    rows = nc._db("GET", f"{nc.TABLE}?user_id=eq.{user.id}&select=todo_database_id,todo_data_source_id") or []
    return rows[0] if rows else {}


def _store(user: User, db_id: str | None, ds_id: str | None) -> None:
    nc._db("PATCH", f"{nc.TABLE}?user_id=eq.{user.id}", json={"todo_database_id": db_id, "todo_data_source_id": ds_id})


def _find_db(user: User, token: str) -> dict:
    """저장된 ID가 없을 때(처음·노션 다시 연결 후): 허용된 페이지에서 예전에 만든 할 일 데이터베이스를 찾아 다시 쓴다."""
    found = _call(token, "POST", "/search", {"query": DB_TITLE, "page_size": 20, "filter": {"property": "object", "value": "data_source"}})
    for d in found.get("results", []):
        db_id = (d.get("parent") or {}).get("database_id")
        if d.get("object") == "data_source" and db_id and not d.get("in_trash") and nt._plain(d.get("title")) == DB_TITLE:
            _store(user, db_id, d["id"])
            return {"todo_database_id": db_id, "todo_data_source_id": d["id"]}
    return {}


def _db_url(db_id: str) -> str:
    return f"https://www.notion.so/{db_id.replace('-', '')}"


def _parent_page(token: str) -> dict:
    """사용자의 '홈페이지': 허용된 최상위 페이지 중 가장 먼저 만든 것(나중에 최상위에 저장한 노트가 아니라), 없으면 아무 페이지.
    shortcut: 검색 결과 50개 안에서만 고른다, 허용 페이지가 아주 많으면 페이지를 넘겨 찾을 것."""
    found = _call(token, "POST", "/search", {"page_size": 50, "filter": {"property": "object", "value": "page"}})
    pages = [p for p in found.get("results", []) if (p.get("parent") or {}).get("type") in ("workspace", "page_id")]
    if not pages:
        raise UserError(409, "노션 연결 때 허용한 페이지가 없어요. 설정에서 노션을 다시 연결하고 페이지를 하나 이상 골라 주세요")
    top = [p for p in pages if p["parent"]["type"] == "workspace"]
    p = min(top, key=lambda x: x.get("created_time") or "") if top else pages[0]
    title = next((nt._plain(v.get("title")) for v in (p.get("properties") or {}).values() if v.get("type") == "title"), "")
    return {"id": p["id"], "title": title or "(제목 없음)"}


def _create_db(user: User, token: str) -> dict:
    parent = _parent_page(token)
    db = _call(token, "POST", "/databases", {
        "parent": {"type": "page_id", "page_id": parent["id"]}, "is_inline": True,
        "title": [{"type": "text", "text": {"content": DB_TITLE}}],
        "initial_data_source": {"properties": {TITLE: {"title": {}}, DATE: {"date": {}}, DONE: {"checkbox": {}}}}})
    ds = db["data_sources"][0]["id"]
    try:  # 캘린더 보기 (안 되면 표 보기만 있어도 노션 캘린더 앱에서는 날짜로 보인다)
        props = _call(token, "GET", f"/data_sources/{ds}")["properties"]
        _call(token, "POST", "/views", {"database_id": db["id"], "data_source_id": ds, "name": "캘린더", "type": "calendar",
                                        "configuration": {"type": "calendar", "date_property_id": props[DATE]["id"]}})
    except (UserError, KeyError):
        pass
    _store(user, db["id"], ds)
    return {"database_id": db["id"], "data_source_id": ds, "parent_title": parent["title"]}


def _item(page: dict) -> dict:
    p = page.get("properties") or {}
    d = (p.get(DATE) or {}).get("date") or {}
    return {"id": page["id"], "title": nt._plain((p.get(TITLE) or {}).get("title")), "date": d.get("start"),
            "done": bool((p.get(DONE) or {}).get("checkbox")), "url": page.get("url")}


def list_todos(user: User, token: str) -> dict:
    s = _stored(user)
    if not s.get("todo_data_source_id"):
        s = _find_db(user, token)
    if not s:
        return {"database": None, "items": []}
    try:
        rows = _call(token, "POST", f"/data_sources/{s['todo_data_source_id']}/query",
                     {"page_size": 100, "sorts": [{"property": DATE, "direction": "ascending"}]})
    except UserError as e:
        if e.status == 404:  # 사용자가 노션에서 데이터베이스를 지웠거나 권한을 뺐다 → 다음 추가 때 새로 만든다
            _store(user, None, None)
            return {"database": None, "items": [], "reason": "노션의 할 일 데이터베이스를 찾을 수 없어 다음 추가 때 새로 만들어요"}
        raise
    return {"database": {"id": s["todo_database_id"], "url": _db_url(s["todo_database_id"])},
            "items": [_item(r) for r in rows.get("results", [])]}


def add_todo(user: User, token: str, title: str, date: str | None) -> dict:
    title = " ".join((title or "").split())
    if not 1 <= len(title) <= 200:
        raise UserError(400, "할 일은 1~200자로 적어 주세요")
    if date and not _DATE.match(date):
        raise UserError(400, "날짜는 YYYY-MM-DD 형식이어야 해요")
    s = _stored(user)
    created = None
    if not s.get("todo_data_source_id"):
        s = _find_db(user, token)
    if not s:
        created = _create_db(user, token)
        s = {"todo_database_id": created["database_id"], "todo_data_source_id": created["data_source_id"]}
    props = {TITLE: {"title": [{"type": "text", "text": {"content": title}}]}, DONE: {"checkbox": False}}
    if date:
        props[DATE] = {"date": {"start": date}}
    page = _call(token, "POST", "/pages", {"parent": {"type": "data_source_id", "data_source_id": s["todo_data_source_id"]},
                                           "properties": props})
    out = {"item": _item(page), "database": {"id": s["todo_database_id"], "url": _db_url(s["todo_database_id"])}}
    if created:
        out["created_in"] = created["parent_title"]
    return out


def set_done(user: User, token: str, row_id: str, done: bool) -> dict:
    s = _stored(user)
    if not s.get("todo_data_source_id") or not re.fullmatch(r"[0-9a-fA-F-]{32,36}", row_id or ""):
        raise UserError(404, "할 일을 찾을 수 없어요")
    page = _call(token, "GET", f"/pages/{row_id}")
    parent = page.get("parent") or {}
    mine = {nc_id.replace("-", "") for nc_id in (s["todo_data_source_id"], s["todo_database_id"]) if nc_id}
    if not {(parent.get("data_source_id") or "").replace("-", ""), (parent.get("database_id") or "").replace("-", "")} & mine:
        raise UserError(404, "할 일을 찾을 수 없어요")  # 다른 데이터베이스의 페이지는 건드리지 않는다
    page = _call(token, "PATCH", f"/pages/{row_id}", {"properties": {DONE: {"checkbox": bool(done)}}})
    return {"item": _item(page)}
