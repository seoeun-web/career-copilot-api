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
from app.users import User

TITLE, KIND, REG, EXAM, RESULT, LINK = "시험", "종류", "접수 기간", "시험일", "결과 발표", "링크"
DB_TITLE = "시험"
WATCH = "exam_watch"
MAX_EXAMS = 10  # 아침 리포트에서 확인하는 시험 수 (공식 API 호출 시간 제한)
DATE_FIELDS = (("reg_regular", "정기 접수"), ("reg_additional", "추가 접수"), ("reg_period_unsplit", "접수 기간"),
               ("exam", "시험일"), ("pass_announce", "합격 발표"))


# ---------- 노션 '시험' 데이터베이스 ----------
def _sources(token: str) -> list[str]:
    """허용된 페이지 안의 '시험' 데이터베이스(시험=제목, 시험일=날짜)들. 링크 칸이 없으면 만든다."""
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
        out.append(d["id"])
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
    for ds in _sources(token):
        rows = todo._call(token, "POST", f"/data_sources/{ds}/query", {"page_size": 100})
        items += [r for r in map(_row, rows.get("results", [])) if r["title"]]
    return {"items": items}


# ---------- 노션 '일정' 데이터베이스 (에이전트 save_record가 쓰는 곳) ----------
# 제목이 비어 있을 수 있어 이름이 아니라 칸 구성(제목=title, 날짜=date, 구분=select)으로 찾는다.
# 구분이 시험 접수·시험·성적 발표면 캘린더에 시험 일정으로, 나머지(학습·기타 …)는 할 일로 보인다.
R_TITLE, R_DATE, R_CAT = "제목", "날짜", "구분"
EXAM_CATEGORIES = ("시험 접수", "시험", "성적 발표")


def _record_sources(token: str) -> list[str]:
    found = todo._call(token, "POST", "/search", {"page_size": 100, "filter": {"property": "object", "value": "data_source"}})
    out = []
    for d in found.get("results", []):
        if d.get("object") != "data_source" or d.get("in_trash"):
            continue
        props = d.get("properties") or todo._call(token, "GET", f"/data_sources/{d['id']}").get("properties", {})
        kinds = {k: (props.get(k) or {}).get("type") for k in (R_TITLE, R_DATE, R_CAT)}
        if kinds == {R_TITLE: "title", R_DATE: "date", R_CAT: "select"}:
            out.append(d["id"])
    return out


def list_records(user: User, token: str) -> dict:
    """캘린더용: 날짜가 있는 일정 행 (적힌 값 그대로). 일정 DB를 노션 연결 때 허용하지 않았으면 빈 목록."""
    items = []
    for ds in _record_sources(token):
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
                              "exam": cat in EXAM_CATEGORIES, "url": page.get("url")})
    return {"items": items}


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
    from app.main import _exam_schedule  # 순환 import 방지 (main이 이 모듈을 쓴다)
    out, covered = [], False
    for year in (today.year, today.year + 1):
        r = _exam_schedule(name, year)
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
    sources = _sources(token)
    created_in = None
    if sources:
        ds = sources[0]
    else:
        parent = todo._parent_page(token)
        made = nt.create(token, "exam-schedule", {}, parent["id"])  # 첫 시험 입력을 비우면 빈 줄은 만들지 않는다
        ds, created_in = made["databases"]["exams"]["data_source_id"], parent["title"]
    props = {TITLE: {"title": [{"type": "text", "text": {"content": title}}]}, "상태": {"select": {"name": "예정"}}}
    if exam_date:
        props[EXAM] = {"date": {"start": exam_date}}
    if link:
        props[LINK] = {"url": link}
    page = todo._call(token, "POST", "/pages", {"parent": {"type": "data_source_id", "data_source_id": ds}, "properties": props})
    item = with_watch([_row(page)], datetime.now(KST).date())[0]
    return {"item": item, **({"created_in": created_in} if created_in else {})}
