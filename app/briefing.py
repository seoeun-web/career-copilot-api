"""커리어 브리핑 (홈페이지): 분야·관심 항목·주간 브리핑·깊은 검색.

표는 ~/paperclip-agents/supabase/migrations/20261127002154_career_briefing.sql 에서 만들었다
(분야 순서 position은 이 저장소의 supabase/migrations/20261127000001_user_interests_position.sql).
모두 사용자 로그인 토큰으로 접근 → Supabase RLS 그대로 (users._req). 사용자가 쓰는 곳은 user_interests와 깊은 검색 RPC뿐이고,
브리핑·동의어 자동 생성은 주간 개인화(paperclip-agents/briefing/personalize.py)가 service_role로 쓴다.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from app import users
from app.sources import KST
from app.users import User, UserError

MAX_FIELDS, MIN_ITEMS, MAX_ITEMS, MAX_SYNONYMS, MAX_CHARS = 3, 2, 4, 6, 30  # DB 제약과 같은 값
DEEP_SEARCH_PER_WEEK = 2  # RPC request_deep_search와 같은 값 (사용자 전체, 한국 시간 월요일 00:00 기준)
_INTEREST_COLS = "field_id,position,items,synonyms,synonyms_auto,updated_at,fields(name)"
_DEEP_ERRORS = (  # RPC 예외 문구 → 화면 문구
    ("already requested", 409, "이 항목은 이미 깊은 검색을 요청했어요. 끝나면 결과가 여기 보여요"),
    ("weekly limit", 409, f"이번 주 깊은 검색 {DEEP_SEARCH_PER_WEEK}회를 모두 썼어요. 월요일에 다시 생겨요"),
    ("not one of your saved", 422, "저장한 관심 항목만 깊은 검색할 수 있어요"),
)


def _clean(text) -> str:
    return " ".join(text.split()) if isinstance(text, str) else ""


def fields(user: User) -> list[dict]:
    return users._req(user, "GET", "fields?active=is.true&select=id,name,slug&order=name") or []


def interests(user: User) -> list[dict]:
    """내 브리핑 분야들 (순서대로). field_name은 fields 표에서."""
    rows = users._req(user, "GET", f"user_interests?user_id=eq.{user.id}&select={_INTEREST_COLS}&order=position") or []
    return [{**{k: v for k, v in r.items() if k != "fields"}, "field_name": (r.get("fields") or {}).get("name")} for r in rows]


def clean_interest(items: list, synonyms: dict) -> tuple[list[str], dict]:
    """화면 입력 → (항목, 동의어). DB CHECK와 같은 규칙에 공백 정리·중복 제거를 더한다.
    동의어는 지금 항목에 있는 키만 남긴다 (항목을 빼면 그 동의어도 같은 저장에서 빠져야 CHECK를 통과)."""
    its = list(dict.fromkeys(i for i in map(_clean, items or []) if i))
    if not MIN_ITEMS <= len(its) <= MAX_ITEMS:
        raise UserError(422, f"관심 항목은 {MIN_ITEMS}~{MAX_ITEMS}개로 적어 주세요")
    if any(len(i) > MAX_CHARS for i in its):
        raise UserError(422, f"관심 항목은 {MAX_CHARS}자 이내로 적어 주세요")
    syn = {}
    for i in its:
        raw = (synonyms or {}).get(i)
        terms = list(dict.fromkeys(t for t in map(_clean, raw if isinstance(raw, list) else []) if t and t.casefold() != i.casefold()))
        if len(terms) > MAX_SYNONYMS:
            raise UserError(422, f"동의어는 항목마다 {MAX_SYNONYMS}개까지예요 ({i})")
        if any(len(t) > MAX_CHARS for t in terms):
            raise UserError(422, f"동의어는 {MAX_CHARS}자 이내로 적어 주세요 ({i})")
        if terms:
            syn[i] = terms
    return its, syn


def keep_auto(syn: dict, prev_auto: dict) -> dict:
    """자동 표시는 예전에도 자동이었고 지금도 남아 있는 말에만. 사용자가 고치거나 새로 넣은 말은 사용자 것."""
    auto = {i: [t for t in terms if t in (prev_auto.get(i) or [])] for i, terms in syn.items()}
    return {i: terms for i, terms in auto.items() if terms}


def save_interest(user: User, field_id: str, items: list, synonyms: dict) -> list[dict]:
    its, syn = clean_interest(items, synonyms)
    rows = interests(user)
    cur = next((r for r in rows if r["field_id"] == field_id), None)
    body = {"items": its, "synonyms": syn, "synonyms_auto": keep_auto(syn, (cur or {}).get("synonyms_auto") or {})}
    if cur:
        users._req(user, "PATCH", f"user_interests?user_id=eq.{user.id}&field_id=eq.{field_id}", json=body)
    else:
        free = [p for p in range(1, MAX_FIELDS + 1) if p not in {r["position"] for r in rows}]
        if not free:
            raise UserError(409, f"브리핑 분야는 {MAX_FIELDS}개까지 고를 수 있어요")
        users._req(user, "POST", "user_interests", json={**body, "user_id": user.id, "field_id": field_id, "position": free[0]})
    return interests(user)


def delete_interest(user: User, field_id: str) -> list[dict]:
    users._req(user, "DELETE", f"user_interests?user_id=eq.{user.id}&field_id=eq.{field_id}")
    return interests(user)


def reorder(user: User, field_ids: list[str]) -> list[dict]:
    """한 번의 upsert로 순서를 바꾼다 (한 줄씩 바꾸면 순서 번호 중복 제약에 걸림; 제약은 문장 끝에 검사)."""
    rows = interests(user)
    if sorted(field_ids) != sorted(r["field_id"] for r in rows):
        raise UserError(422, "지금 저장된 분야 목록과 맞지 않아요. 새로고침 후 다시 시도해 주세요")
    by_id = {r["field_id"]: r for r in rows}
    body = [{"user_id": user.id, "field_id": f, "items": by_id[f]["items"], "position": n} for n, f in enumerate(field_ids, 1)]
    users._req(user, "POST", "user_interests?on_conflict=user_id,field_id", json=body,
               prefer="resolution=merge-duplicates,return=minimal")
    return interests(user)


def briefing(user: User, field_id: str, base_date: str | None = None) -> dict:
    """분야 하나의 브리핑: 받은 주 목록(최근 순)과 고른 주(기본: 가장 최근)."""
    base = f"briefings?user_id=eq.{user.id}&field_id=eq.{field_id}"
    weeks = [w["base_date"] for w in users._req(user, "GET", f"{base}&select=base_date&order=base_date.desc&limit=52") or []]
    want = base_date or (weeks[0] if weeks else None)
    rows = users._req(user, "GET", f"{base}&base_date=eq.{want}&select=base_date,picks,item_counts,deep_search_recommended,notice") if want else []
    return {"weeks": weeks, "briefing": (rows or [None])[0]}


def week_start(now: datetime | None = None) -> datetime:
    """이번 주 월요일 00:00 (한국 시간). RPC와 같은 기준."""
    n = (now or datetime.now(KST)).astimezone(KST)
    return (n - timedelta(days=n.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)


def deep_search_status(user: User, now: datetime | None = None) -> dict:
    rows = users._req(user, "GET", f"deep_search_requests?user_id=eq.{user.id}&select=id,field_id,item,status,"
                                   "requested_at,finished_at,result,error&order=requested_at.desc&limit=20") or []
    start = week_start(now)
    used = sum(datetime.fromisoformat(r["requested_at"]) >= start for r in rows)  # 실패한 요청도 횟수에 들어감 (RPC와 같음)
    return {"items": rows, "remaining": max(0, DEEP_SEARCH_PER_WEEK - used), "week_start": start.isoformat()}


def request_deep_search(user: User, field_id: str, item: str) -> dict:
    try:
        users._req(user, "POST", "rpc/request_deep_search", json={"p_field_id": field_id, "p_item": _clean(item)})
    except UserError as e:
        for needle, status, msg in _DEEP_ERRORS:
            if needle in e.message:
                raise UserError(status, msg)
        raise
    return deep_search_status(user)
