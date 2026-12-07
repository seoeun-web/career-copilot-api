"""등록한 시험 일정: 사용자 노션의 '시험' 데이터베이스(템플릿 exam-schedule)를 읽고, 공식 일정 변경을 하루 한 번 비교한다.

- 캘린더: 접수 기간·시험일·결과 발표를 노션에 적힌 값 그대로 돌려준다 (GET /home/exams).
- 변경 감지 1단계(공식 API): 시험 이름으로 /exam/schedule과 같은 조회(올해·내년)를 하고 전날 스냅숏과 비교한다.
  공식 일정은 누구에게나 같으므로 시험 이름당 하루 한 번만 조회하고 exam_watch 표에 둔다.
  공식 API가 다루지 않는 시험(어학 등)은 snapshot=null로 표시해 둔다 (2단계: 등록 링크의 공지 목록 감시).
"""
from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import quote, urlsplit

from app import notion_connect as nc
from app import notion_templates as nt
from app import notion_todos as todo
from app.sources import KST
from app.users import User, UserError

TITLE, KIND, REG, EXAM, RESULT, LINK = "시험", "종류", "접수 기간", "시험일", "결과 발표", "링크"
DB_TITLE = "시험"
WATCH = "exam_watch"
MAX_EXAMS = 10  # 아침 리포트에서 확인하는 시험 수 (공식 API 호출 시간 제한)
DATE_FIELDS = (("reg_regular", "정기 접수"), ("reg_additional", "추가 접수"), ("reg_period_unsplit", "접수 기간"),
               ("exam", "시험일"), ("pass_announce", "합격 발표"))


# ---------- 노션 '시험' 데이터베이스 ----------
def _sources(token: str) -> list[tuple[str, str | None]]:
    """[(data_source_id, database_id)] — 허용된 페이지 안의 '시험' 데이터베이스(시험=제목, 시험일=날짜)들. 링크 칸이 없으면 만든다."""
    found = todo._call(token, "POST", "/search", {"query": DB_TITLE, "page_size": 20,
                                                   "filter": {"property": "object", "value": "data_source"}})
    out = []
    for d in found.get("results", []):
        if d.get("object") != "data_source" or d.get("in_trash") or nt._plain(d.get("title")) != DB_TITLE:
            continue
        props = d.get("properties") or todo._call(token, "GET", f"/data_sources/{d['id']}").get("properties", {})
        if (props.get(TITLE) or {}).get("type") != "title" or (props.get(EXAM) or {}).get("type") != "date":
            continue
        if LINK not in props:
            try:  # 예전 템플릿으로 만든 데이터베이스: 공지 감시용 링크 칸 추가 (실패해도 읽기는 계속)
                todo._call(token, "PATCH", f"/data_sources/{d['id']}", {"properties": {LINK: {"url": {}}}})
            except Exception:
                pass
        out.append((d["id"], (d.get("parent") or {}).get("database_id")))
    return out


def _period(prop: dict | None) -> dict | None:
    d = (prop or {}).get("date") or {}
    if not d.get("start"):
        return None
    return {"start": d["start"][:10], "end": (d.get("end") or d["start"])[:10]}


def _row(page: dict) -> dict:
    p = page.get("properties") or {}
    return {"id": page["id"], "title": " ".join(nt._plain((p.get(TITLE) or {}).get("title")).split()),
            "kind": ((p.get(KIND) or {}).get("select") or {}).get("name"),
            "reg": _period(p.get(REG)), "exam": _period(p.get(EXAM)), "result": _period(p.get(RESULT)),
            "link": (p.get(LINK) or {}).get("url"), "url": page.get("url")}


def list_exams(user: User, token: str) -> dict:
    items = []
    ds, _ = _exam_ds(user, token)
    for ds in [ds] if ds else []:
        rows = todo._call(token, "POST", f"/data_sources/{ds}/query", {"page_size": 100})
        items += [r for r in map(_row, rows.get("results", [])) if r["title"]]
    return {"items": items}


# ---------- 노션 '일정' 데이터베이스 (사용자마다, 에이전트가 저장) ----------
# 제목이 비어 있을 수 있어 이름이 아니라 칸 구성(제목=title, 날짜=date, 구분=select)으로 찾는다.
# 구분이 시험 접수·시험·성적 발표면 캘린더에 시험 일정으로, 나머지(할 일·학습·기타 …)는 할 일로 보인다.
R_TITLE, R_DATE, R_CAT, R_MEMO, R_SOURCE, R_FEE = "제목", "날짜", "구분", "메모", "출처링크", "응시료"
EXAM_CATEGORIES = ("시험 접수", "시험", "성적 발표")
RECORD_CATEGORIES = ("할 일",) + EXAM_CATEGORIES  # 에이전트가 저장할 때 고르는 구분
RECORD_DB_TITLE = "일정 · Career Copilot"
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _record_sources(token: str) -> list[tuple[str, str | None]]:
    """[(data_source_id, database_id)] — 칸 구성이 일정 DB인 것, 검색 순서대로."""
    found = todo._call(token, "POST", "/search", {"page_size": 100, "filter": {"property": "object", "value": "data_source"}})
    out = []
    for d in found.get("results", []):
        if d.get("object") != "data_source" or d.get("in_trash"):
            continue
        props = d.get("properties") or todo._call(token, "GET", f"/data_sources/{d['id']}").get("properties", {})
        kinds = {k: (props.get(k) or {}).get("type") for k in (R_TITLE, R_DATE, R_CAT)}
        if kinds == {R_TITLE: "title", R_DATE: "date", R_CAT: "select"}:
            out.append((d["id"], (d.get("parent") or {}).get("database_id")))
    return out


def _stored_ds(user: User, kind: str = "records") -> str | None:
    col = f"{kind}_data_source_id"
    rows = nc._db("GET", f"{nc.TABLE}?user_id=eq.{user.id}&select={col}") or []
    return rows[0].get(col) if rows else None


def _store_ds(user: User, db_id: str | None, ds_id: str | None, kind: str = "records") -> None:
    nc._db("PATCH", f"{nc.TABLE}?user_id=eq.{user.id}", json={f"{kind}_database_id": db_id, f"{kind}_data_source_id": ds_id})


def _remembered_ds(user: User, token: str, kind: str, find, make=None) -> tuple[str | None, str | None]:
    """(이 사용자의 DB data_source_id, 새로 만들었으면 만든 위치). 처음 찾았거나 만든 DB를 기억해 그것만 쓴다.
    노션 검색은 새 DB를 몇 분 늦게 보여 주므로 기억하지 않으면 방금 만든 DB를 못 찾고 또 만든다.
    기억한 DB가 지워졌거나 휴지통에 있거나 접근이 막혔으면 잊고 다시 찾는다. 못 찾으면 make가 있을 때만 만든다."""
    ds = _stored_ds(user, kind)
    if ds:
        try:
            d = todo._call(token, "GET", f"/data_sources/{ds}")
            if not d.get("in_trash") and not d.get("archived"):
                return ds, None
        except UserError as e:
            if e.status != 404:
                raise
        _store_ds(user, None, None, kind)
    found = find(token)
    if found:
        ds, db = found[0]
        _store_ds(user, db, ds, kind)
        return ds, None
    if make is None:
        return None, None
    ds, db, created_in = make(token)
    _store_ds(user, db, ds, kind)
    return ds, created_in


def _record_ds(user: User, token: str, create: bool = False) -> tuple[str | None, str | None]:
    return _remembered_ds(user, token, "records", _record_sources, _create_record_db if create else None)


def _create_exam_db(token: str) -> tuple[str, str, str]:
    parent = todo._parent_page(token)
    made = nt.create(token, "exam-schedule", {}, parent["id"])["databases"]["exams"]  # 첫 시험 입력을 비우면 빈 줄은 만들지 않는다
    return made["data_source_id"], made["database_id"], parent["title"]


def _exam_ds(user: User, token: str, create: bool = False) -> tuple[str | None, str | None]:
    return _remembered_ds(user, token, "exams", _sources, _create_exam_db if create else None)


def list_records(user: User, token: str) -> dict:
    """캘린더용: 날짜가 있는 일정 행 (적힌 값 그대로). 일정 DB를 노션 연결 때 허용하지 않았으면 빈 목록."""
    ds, _ = _record_ds(user, token)
    items, sources = [], [ds] if ds else []
    for ds in sources:
        rows = todo._call(token, "POST", f"/data_sources/{ds}/query",
                          {"page_size": 100, "filter": {"property": R_DATE, "date": {"is_not_empty": True}},
                           "sorts": [{"property": R_DATE, "direction": "ascending"}]})
        for page in rows.get("results", []):
            p = page.get("properties") or {}
            when = _period(p.get(R_DATE))
            title = " ".join(nt._plain((p.get(R_TITLE) or {}).get("title")).split())
            if when and title:
                cat = ((p.get(R_CAT) or {}).get("select") or {}).get("name")
                items.append({"id": page["id"], "title": title, "date": when, "category": cat,
                              "exam": cat in EXAM_CATEGORIES, "url": page.get("url"),
                              "memo": nt._plain((p.get(R_MEMO) or {}).get("rich_text")) or None,
                              "source": (p.get(R_SOURCE) or {}).get("url"), "fee": _fee_value(p.get(R_FEE))})
    items.sort(key=lambda x: x["date"]["start"])  # 일정 DB가 여러 개여도 날짜순
    return {"items": items, "databases": len(sources)}


WEEKDAY_KO = "월화수목금토일"


def schedule_for_agent(user: User, token: str, today: date) -> dict:
    """에이전트용 일정 목록: 날짜 오름차순, 요일·D-day는 서버가 계산 (LLM이 계산하지 않게)."""
    out, r = [], list_records(user, token)
    for it in r["items"]:
        d = date.fromisoformat(it["date"]["start"])
        n = (d - today).days
        out.append({"record_id": it["id"], "title": it["title"], "date": it["date"], "weekday": WEEKDAY_KO[d.weekday()],
                    "d_day": "D-day" if n == 0 else (f"D-{n}" if n > 0 else f"D+{-n}"), "category": it["category"],
                    "memo": it["memo"], "fee": it["fee"], "source": it["source"], "url": it["url"]})
    res = {"기준일": today.isoformat(), "총건수": len(out), "items": out, "database": "found" if r["databases"] else "not_found"}
    if not r["databases"]:  # '일정 없음'과 구분: DB 자체를 못 찾음
        res["reason"] = ("연결한 노션에서 일정 데이터베이스를 찾지 못했습니다. 노션 연결 때 일정 DB가 있는 페이지를 허용하지 않았거나, "
                         "아직 일정을 저장한 적이 없습니다 (처음 저장할 때 새로 만듭니다).")
    return res


def _fee_value(prop: dict | None) -> str | None:
    if not prop:
        return None
    if prop.get("type") == "number":
        return None if prop.get("number") is None else f"{prop['number']:,}원"
    return nt._plain(prop.get("rich_text")) or None


def _fee_prop(token: str, ds: str, fee: str) -> dict:
    """'응시료' 칸 값. 예전 DB라 칸이 없으면 글 칸으로 만들고, 사용자가 숫자 칸으로 만들어 뒀으면 첫 금액만 숫자로 넣는다."""
    if len(fee) > 2000:
        raise UserError(400, "응시료는 2000자 이내여야 합니다")
    kind = ((todo._call(token, "GET", f"/data_sources/{ds}").get("properties") or {}).get(R_FEE) or {}).get("type")
    if kind is None:
        todo._call(token, "PATCH", f"/data_sources/{ds}", {"properties": {R_FEE: {"rich_text": {}}}})
        kind = "rich_text"
    if kind == "number":
        n = re.search(r"\d[\d,]*", fee)
        return {"number": int(n.group().replace(",", "")) if n else None}
    if kind != "rich_text":
        raise UserError(400, f"노션 '{R_FEE}' 칸이 글·숫자 칸이 아니라 저장할 수 없습니다")
    return {"rich_text": nt._rt(fee)}


def _own_record(user: User, token: str, record_id: str) -> dict:
    """record_id가 이 사용자가 쓰는(기억한) 일정 DB의 행일 때만 그 페이지 (다른 DB·남의 페이지는 404)."""
    if not re.fullmatch(r"[0-9a-fA-F-]{32,36}", record_id or ""):
        raise UserError(404, "일정을 찾을 수 없습니다")
    page = todo._call(token, "GET", f"/pages/{record_id}")
    parent = (page.get("parent") or {}).get("data_source_id", "").replace("-", "")
    ds, _ = _record_ds(user, token)
    if page.get("in_trash") or not ds or parent != ds.replace("-", ""):
        raise UserError(404, "일정을 찾을 수 없습니다")
    return page


def edit_record(user: User, token: str, action: str, record_id: str, title: str | None = None, start: str | None = None,
                end: str | None = None, category: str | None = None, memo: str | None = None, memo_mode: str = "replace",
                source: str | None = None, fee: str | None = None) -> dict:
    """action=update: 준 칸만 바꾼다 (memo_mode=append면 기존 메모 뒤에 붙임). action=delete: 노션 휴지통으로 (30일 복구 가능)."""
    if action not in ("update", "delete"):
        raise UserError(400, "action은 update 또는 delete여야 합니다")
    page = _own_record(user, token, record_id)
    old = page.get("properties") or {}
    if action == "delete":
        todo._call(token, "PATCH", f"/pages/{record_id}", {"in_trash": True})
        return {"deleted": True, "title": nt._plain((old.get(R_TITLE) or {}).get("title"))}
    props = {}
    if title is not None:
        title = " ".join(title.split())
        if not 1 <= len(title) <= 200:
            raise UserError(400, "제목은 1~200자여야 합니다")
        props[R_TITLE] = {"title": [{"type": "text", "text": {"content": title}}]}
    if start is not None or end is not None:
        cur = _period(old.get(R_DATE)) or {}
        s, e = start or cur.get("start"), end if end is not None else (cur.get("end") if not start else None)
        if not _DATE_ONLY.match(s or "") or (e and (not _DATE_ONLY.match(e) or e < s)):
            raise UserError(400, "날짜는 YYYY-MM-DD이고, 끝 날짜는 시작 날짜보다 앞설 수 없습니다")
        props[R_DATE] = {"date": {"start": s, **({"end": e} if e and e != s else {})}}
    if category is not None:
        if category not in RECORD_CATEGORIES:
            raise UserError(400, f"구분은 {', '.join(RECORD_CATEGORIES)} 중 하나여야 합니다")
        props[R_CAT] = {"select": {"name": category}}
    if memo is not None:
        memo = memo.strip()
        if memo_mode == "append":
            prev = nt._plain((old.get(R_MEMO) or {}).get("rich_text"))
            memo = f"{prev}\n{memo}".strip() if prev else memo
        if len(memo) > 2000:
            raise UserError(400, "메모는 2000자 이내여야 합니다")
        props[R_MEMO] = {"rich_text": nt._rt(memo)}
    if source is not None:
        source = source.strip()
        if source and urlsplit(source).scheme not in ("http", "https"):
            raise UserError(400, "출처링크는 http(s) 주소여야 합니다")
        props[R_SOURCE] = {"url": source or None}
    if fee is not None:
        props[R_FEE] = _fee_prop(token, page["parent"]["data_source_id"], fee.strip())
    if not props:
        raise UserError(400, "바꿀 값이 없습니다")
    page = todo._call(token, "PATCH", f"/pages/{record_id}", {"properties": props})
    return {"updated": sorted(props), "url": page.get("url")}


def _create_record_db(token: str) -> tuple[str, str, str]:
    """(data_source_id, database_id, 만든 위치 페이지 제목). 허용된 최상위 페이지 안에 인라인 DB + 캘린더 보기."""
    parent = todo._parent_page(token)
    colors = {"할 일": "blue", "시험 접수": "orange", "시험": "red", "성적 발표": "green"}
    db = todo._call(token, "POST", "/databases", {
        "parent": {"type": "page_id", "page_id": parent["id"]}, "is_inline": True,
        "title": [{"type": "text", "text": {"content": RECORD_DB_TITLE}}],
        "initial_data_source": {"properties": {
            R_TITLE: {"title": {}}, R_DATE: {"date": {}},
            R_CAT: {"select": {"options": [{"name": c, "color": colors[c]} for c in RECORD_CATEGORIES]}},
            R_MEMO: {"rich_text": {}}, R_SOURCE: {"url": {}}, R_FEE: {"rich_text": {}}}}})
    ds = db["data_sources"][0]["id"]
    try:  # 캘린더 보기 (안 되면 표 보기만 있어도 노션 캘린더 앱에서는 날짜로 보인다)
        props = todo._call(token, "GET", f"/data_sources/{ds}")["properties"]
        todo._call(token, "POST", "/views", {"database_id": db["id"], "data_source_id": ds, "name": "캘린더", "type": "calendar",
                                             "configuration": {"type": "calendar", "date_property_id": props[R_DATE]["id"]}})
    except (UserError, KeyError):
        pass
    return ds, db["id"], parent["title"]


def preview_add_record(user: User, token: str, title: str, start: str, end: str | None, category: str,
                       memo: str | None = None, source: str | None = None, fee: str | None = None) -> dict:
    """add_record()와 같은 검증·중복 확인만 하고 아무것도 쓰지 않는다. 일정 DB가 없으면 add_record와 똑같이
    만든다(빈 데이터베이스라 미리 만들어도 되돌릴 내용이 없다). duplicate=true면 호출한 쪽이 확인 없이 그대로 둘 것."""
    title, memo, source = " ".join((title or "").split()), (memo or "").strip(), (source or "").strip()
    if not 1 <= len(title) <= 200:
        raise UserError(400, "제목은 1~200자여야 합니다")
    if not _DATE_ONLY.match(start or "") or (end and (not _DATE_ONLY.match(end) or end < start)):
        raise UserError(400, "날짜는 YYYY-MM-DD이고, 끝 날짜는 시작 날짜보다 앞설 수 없습니다")
    if category not in RECORD_CATEGORIES:
        raise UserError(400, f"구분은 {', '.join(RECORD_CATEGORIES)} 중 하나여야 합니다")
    if len(memo) > 2000 or (source and urlsplit(source).scheme not in ("http", "https")):
        raise UserError(400, "메모는 2000자 이내, 출처링크는 http(s) 주소여야 합니다")
    ds, created_in = _record_ds(user, token, create=True)
    if not created_in:
        same = todo._call(token, "POST", f"/data_sources/{ds}/query", {"page_size": 10, "filter": {"and": [
            {"property": R_TITLE, "title": {"equals": title}}, {"property": R_DATE, "date": {"equals": start}}]}})
        if same.get("results"):
            return {"duplicate": True, "url": same["results"][0].get("url")}
    return {"duplicate": False, "title": title, "start": start, "end": end, "category": category,
            "memo": memo or None, "source": source or None, "fee": (fee or "").strip() or None,
            **({"created_in": created_in} if created_in else {})}


def preview_edit_record(user: User, token: str, action: str, record_id: str, title: str | None = None, start: str | None = None,
                        end: str | None = None, category: str | None = None, memo: str | None = None, memo_mode: str = "replace",
                        source: str | None = None, fee: str | None = None) -> dict:
    """edit_record()와 같은 검증·대상 확인만 하고 아무것도 바꾸지 않는다. 사람 확인 카드에 쓸 지금 값과 바뀔 값을 돌려준다."""
    if action not in ("update", "delete"):
        raise UserError(400, "action은 update 또는 delete여야 합니다")
    page = _own_record(user, token, record_id)
    old = page.get("properties") or {}
    current = {"title": nt._plain((old.get(R_TITLE) or {}).get("title")), "date": _period(old.get(R_DATE)),
              "category": ((old.get(R_CAT) or {}).get("select") or {}).get("name"),
              "memo": nt._plain((old.get(R_MEMO) or {}).get("rich_text")) or None,
              "source": (old.get(R_SOURCE) or {}).get("url"), "fee": _fee_value(old.get(R_FEE))}
    if action == "delete":
        return {"action": "delete", "current": current}
    changes: dict = {}
    if title is not None:
        t = " ".join(title.split())
        if not 1 <= len(t) <= 200:
            raise UserError(400, "제목은 1~200자여야 합니다")
        changes["title"] = t
    if start is not None or end is not None:
        cur = current["date"] or {}
        s, e = start or cur.get("start"), end if end is not None else (cur.get("end") if not start else None)
        if not _DATE_ONLY.match(s or "") or (e and (not _DATE_ONLY.match(e) or e < s)):
            raise UserError(400, "날짜는 YYYY-MM-DD이고, 끝 날짜는 시작 날짜보다 앞설 수 없습니다")
        changes["date"] = {"start": s, **({"end": e} if e and e != s else {})}
    if category is not None:
        if category not in RECORD_CATEGORIES:
            raise UserError(400, f"구분은 {', '.join(RECORD_CATEGORIES)} 중 하나여야 합니다")
        changes["category"] = category
    if memo is not None:
        m = memo.strip()
        if memo_mode == "append":
            prev = current["memo"] or ""
            m = f"{prev}\n{m}".strip() if prev else m
        if len(m) > 2000:
            raise UserError(400, "메모는 2000자 이내여야 합니다")
        changes["memo"] = m
    if source is not None:
        s = source.strip()
        if s and urlsplit(s).scheme not in ("http", "https"):
            raise UserError(400, "출처링크는 http(s) 주소여야 합니다")
        changes["source"] = s or None
    if fee is not None:
        changes["fee"] = fee.strip() or None
    if not changes:
        raise UserError(400, "바꿀 값이 없습니다")
    return {"action": "update", "current": current, "changes": changes}


def add_record(user: User, token: str, title: str, start: str, end: str | None, category: str,
               memo: str | None = None, source: str | None = None, fee: str | None = None) -> dict:
    """사용자 노션 '일정' DB에 한 줄. DB가 없으면 만든다. 같은 제목·시작일이 이미 있으면 다시 쓰지 않는다."""
    title, memo, source = " ".join((title or "").split()), (memo or "").strip(), (source or "").strip()
    if not 1 <= len(title) <= 200:
        raise UserError(400, "제목은 1~200자여야 합니다")
    if not _DATE_ONLY.match(start or "") or (end and (not _DATE_ONLY.match(end) or end < start)):
        raise UserError(400, "날짜는 YYYY-MM-DD이고, 끝 날짜는 시작 날짜보다 앞설 수 없습니다")
    if category not in RECORD_CATEGORIES:
        raise UserError(400, f"구분은 {', '.join(RECORD_CATEGORIES)} 중 하나여야 합니다")
    if len(memo) > 2000 or (source and urlsplit(source).scheme not in ("http", "https")):
        raise UserError(400, "메모는 2000자 이내, 출처링크는 http(s) 주소여야 합니다")
    ds, created_in = _record_ds(user, token, create=True)
    if not created_in:
        same = todo._call(token, "POST", f"/data_sources/{ds}/query", {"page_size": 10, "filter": {"and": [
            {"property": R_TITLE, "title": {"equals": title}}, {"property": R_DATE, "date": {"equals": start}}]}})
        if same.get("results"):
            return {"saved": False, "duplicate": True, "url": same["results"][0].get("url")}
    props = {R_TITLE: {"title": [{"type": "text", "text": {"content": title}}]},
             R_DATE: {"date": {"start": start, **({"end": end} if end and end != start else {})}},
             R_CAT: {"select": {"name": category}}}  # 예전 DB에 없는 구분(할 일·시험)은 노션이 선택지를 만든다
    if memo:
        props[R_MEMO] = {"rich_text": nt._rt(memo)}
    if source:
        props[R_SOURCE] = {"url": source}
    if (fee or "").strip():
        props[R_FEE] = _fee_prop(token, ds, fee.strip())
    page = todo._call(token, "POST", "/pages", {"parent": {"type": "data_source_id", "data_source_id": ds}, "properties": props})
    return {"saved": True, "url": page.get("url"), "category": category, "calendar": "exam" if category in EXAM_CATEGORIES else "todo",
            **({"created_in": created_in} if created_in else {})}


# ---------- 공식 일정 변경 (1단계) ----------
def _key(it: dict) -> str:
    return f"{it.get('qualification')}|{it.get('year')}|{it.get('round')}|{it.get('phase')}"


def _label(it: dict) -> str:
    return " ".join(str(x) for x in (it.get("qualification"), f"{it['year']}년" if it.get("year") else None,
                                     f"{it['round']}회" if it.get("round") else None, it.get("phase")) if x)


def _p(per: dict | None) -> str:
    if not per:
        return "없음"
    s, e = per["start"][5:].replace("-", "/"), per["end"][5:].replace("-", "/")
    return s if s == e else f"{s}~{e}"


def official(name: str, today: date) -> list[dict] | None:
    """올해·내년 공식 일정 (날짜 칸만). 공식 API가 다루지 않는 시험이면 None, 조회 실패면 예외."""
    from app.main import _exam_schedule_year  # 순환 import 방지. 다음 해 자동 붙이기 없이 연도별로 (내년은 따로 조회)
    out, covered = [], False
    for year in (today.year, today.year + 1):
        r = _exam_schedule_year(name, year)
        if r.status == "api_error":
            raise RuntimeError(r.reason)
        if r.status == "ok":
            covered = True
            for it in r.items:
                d = it.model_dump()
                out.append({k: d.get(k) for k in ("qualification", "year", "round", "phase", *(f for f, _ in DATE_FIELDS))})
    return out if covered else None


def diff(old: list[dict], new: list[dict]) -> list[str]:
    """날짜가 바뀐 회차와 새로 공지된 회차. 사라진 회차는 알리지 않는다 (지난 해 회차가 빠지는 것 등)."""
    before = {_key(i): i for i in old}
    out = []
    for it in new:
        prev = before.get(_key(it))
        if prev is None:
            out.append(f"{_label(it)} 새 일정 공지: 시험일 {_p(it.get('exam'))}")
            continue
        out += [f"{_label(it)} {name}: {_p(prev.get(f))} → {_p(it.get(f))}" for f, name in DATE_FIELDS if prev.get(f) != it.get(f)]
    return out


def check(name: str, today: date) -> list[str]:
    """오늘 찾은 이 시험의 공식 일정 변경. 이름당 하루 한 번만 조회한다. 첫 조회는 기준만 저장(변경 없음)."""
    name = " ".join(name.split())[:100]
    rows = nc._db("GET", f"{WATCH}?name=eq.{quote(name, safe='')}&select=snapshot,checked_on,changes,changed_on") or []
    row = rows[0] if rows else None
    t = today.isoformat()
    if row and row["checked_on"] == t:
        return row["changes"] if row.get("changed_on") == t else []
    new = official(name, today)  # 실패하면 예외: 오늘 확인한 것으로 표시하지 않아 다음 리포트 때 다시 조회
    changes = diff(row["snapshot"], new) if row and row.get("snapshot") is not None and new is not None else []
    nc._db("POST", f"{WATCH}?on_conflict=name", json={
        "name": name, "snapshot": new, "checked_on": t, "changes": changes,
        "changed_on": t if changes else (row or {}).get("changed_on")})
    return changes


def covered(name: str) -> bool:
    """공식 API로 감시 중인 시험인가 (check()가 저장한 스냅숏이 있으면)."""
    name = " ".join(name.split())[:100]
    rows = nc._db("GET", f"{WATCH}?name=eq.{quote(name, safe='')}&select=snapshot") or []
    return bool(rows) and rows[0]["snapshot"] is not None


MAX_NEW_PAGES = 3  # 화면 한 번 열 때 처음 판정하는 링크 수 (페이지를 직접 읽느라 느려지지 않게)


def with_watch(items: list[dict], today: date) -> list[dict]:
    """캘린더 응답에 감시 방법을 붙인다: api(공식 일정) / page(공지 목록) / unwatchable(+이유) / none(링크 없음).
    처음 보는 링크는 여기서 바로 읽어 판정한다 (등록 시점 표시)."""
    from app import notice_watch as NW
    budget = MAX_NEW_PAGES
    for x in items:
        if covered(x["title"]):
            x["watch"] = {"how": "api"}
        elif not x.get("link"):
            x["watch"] = {"how": "none"}
        else:
            known = NW._row(x["link"])
            if known is None and budget <= 0:
                x["watch"] = {"how": "pending"}
                continue
            budget -= known is None
            st = {"watchable": known["watchable"], "reason": known["reason"]} if known else NW.status(x["link"], today)
            x["watch"] = {"how": "page"} if st["watchable"] else {"how": "unwatchable", "reason": st["reason"]}
    return items


_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def add_exam(user: User, token: str, title: str, exam_date: str | None, link: str | None) -> dict:
    """웹에서 시험 등록: 노션 '시험' 데이터베이스에 한 줄. 데이터베이스가 없으면 템플릿으로 만든다.
    링크가 있으면 바로 감시 방법을 판정해 같이 돌려준다 (자동 감시 불가면 이유와 함께)."""
    from app.users import UserError
    title = " ".join((title or "").split())
    link = (link or "").strip() or None
    if not 1 <= len(title) <= 100:
        raise UserError(400, "시험 이름은 1~100자로 적어 주세요")
    if exam_date and not _DATE.match(exam_date):
        raise UserError(400, "시험일은 YYYY-MM-DD 형식이어야 해요")
    if link and (urlsplit(link).scheme not in ("http", "https") or not urlsplit(link).hostname or len(link) > 2000):
        raise UserError(400, "링크는 http:// 또는 https:// 로 시작하는 주소여야 해요")
    ds, created_in = _exam_ds(user, token, create=True)
    props = {TITLE: {"title": [{"type": "text", "text": {"content": title}}]}, "상태": {"select": {"name": "예정"}}}
    if exam_date:
        props[EXAM] = {"date": {"start": exam_date}}
    if link:
        props[LINK] = {"url": link}
    page = todo._call(token, "POST", "/pages", {"parent": {"type": "data_source_id", "data_source_id": ds}, "properties": props})
    item = with_watch([_row(page)], datetime.now(KST).date())[0]
    return {"item": item, **({"created_in": created_in} if created_in else {})}
