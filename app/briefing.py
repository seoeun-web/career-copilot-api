"""커리어 브리핑 (홈페이지): 분야·관심 항목·주간 브리핑·깊은 검색.

표는 ~/paperclip-agents/supabase/migrations/20261127002154_career_briefing.sql 에서 만들었다
(분야 순서 position은 이 저장소의 supabase/migrations/20261127000001_user_interests_position.sql).
모두 사용자 로그인 토큰으로 접근 → Supabase RLS 그대로 (users._req). 사용자가 쓰는 곳은 user_interests와 깊은 검색 RPC뿐이고,
브리핑·동의어 자동 생성은 주간 개인화(paperclip-agents/briefing/personalize.py)가 service_role로 쓴다.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta

import httpx

from app import users
from app.sources import KST
from app.users import User, UserError

MAX_FIELDS, MIN_ITEMS, MAX_ITEMS, MAX_SYNONYMS, MAX_CHARS = 3, 1, 4, 6, 30  # DB 제약과 같은 값
MIN_SYNONYMS = 3  # 저장할 때 이보다 적은 항목은 Dify로 채운다 (주간 개인화와 같은 기준)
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


def _ask_dify(user: User, query: str, timeout: float = 60) -> str | None:
    """Dify 에이전트에 한 번 묻고 답 문자열. Dify가 없거나 실패하면 None (부르는 쪽이 대신할 동작을 정한다)."""
    base, key = os.environ.get("DIFY_API_BASE", "").rstrip("/"), os.environ.get("DIFY_API_KEY", "")
    if not base or not key:
        return None
    try:
        r = httpx.post(f"{base}/chat-messages", timeout=timeout, headers={"Authorization": f"Bearer {key}"},
                       json={"query": query, "inputs": {"agent_token": users.make_agent_token(user)[0]},
                             "response_mode": "blocking", "user": user.id})
        r.raise_for_status()
        return r.json().get("answer", "")
    except Exception:
        return None


def _json_in(answer: str | None, open_: str, close: str):
    """답에서 처음 open_부터 마지막 close까지를 JSON으로. 없거나 깨졌으면 None."""
    try:
        return json.loads(answer[answer.index(open_): answer.rindex(close) + 1])
    except Exception:
        return None


def ask_synonyms(user: User, items: list[str]) -> dict:
    """항목마다 기사 제목·요약에 나올 동의어를 Dify 에이전트에 한 번에 묻는다. Dify가 없거나 답이 형식에 안 맞으면 {}
    (그러면 동의어 없이 저장되고, 주간 개인화가 다시 채운다)."""
    if not items:
        return {}
    query = ("도구를 쓰지 말고 답해. 아래 관심 키워드마다, 뉴스 기사·채용 공고의 제목이나 요약에 그 키워드를 가리킬 때 실제로 쓰이는 "
             "한국어·영어 표현이나 약어를 3~6개 만들어. 키워드 자체, 더 넓은 상위 분야의 말, 회사·제품·사람 이름, 다른 키워드와 겹치는 말은 빼. "
             "각 표현은 30자 이내. 다른 말 없이 JSON 객체 하나로만 답해: {\"키워드\": [\"표현\", ...]}\n\n"
             + json.dumps(items, ensure_ascii=False))
    got = _json_in(_ask_dify(user, query), "{", "}")
    return {i: got[i] for i in items if isinstance(got, dict) and isinstance(got.get(i), list)}


# ---------- 노션 기록 기반 추천 키워드 ----------
SUGGEST_MAX, SUGGEST_TTL = 6, 24 * 3600
_suggest_cache: dict[str, tuple[float, list[str]]] = {}  # 사용자별 하루 (서버가 다시 뜨면 비워짐)
SUGGEST_PROMPT = ("도구를 쓰지 말고 답해. 아래는 사용자의 노션 기록이다. 이 사용자의 진로 목표와 관련해 최신 뉴스와 연구 논문을 찾기 좋은 "
                  f"검색 키워드를 {SUGGEST_MAX}개 만들어. 각 키워드는 2~15자 한국어로, 기사·논문 제목에 실제로 나올 말"
                  "(직무명, 치료·상담 기법, 사례, 제도, 자격, 대학원 과정 등)로 쓴다. 너무 넓은 말(예: 심리, 상담, 취업, 진로)과 "
                  "개인 정보(이름, 학교명, 나이, 지역)는 쓰지 마. 다른 말 없이 JSON 문자열 배열 하나로만 답해.\n\n")


def suggest_keywords(user: User, mine: list[str]) -> dict:
    """노션 기록을 읽어 Dify로 진로 관련 검색 키워드를 만든다. 노션 미연결·기록 없음·Dify 실패면 빈 목록과 이유.
    이미 저장한 키워드(mine)는 뺀다."""
    from app import notion_connect as nc, notion_profile as npf
    now = time.time()
    hit = _suggest_cache.get(user.id)
    if hit and hit[0] > now:
        words = hit[1]
    else:
        try:
            token = nc.token_for(user)
        except UserError:
            return {"items": [], "reason": "노션이 연결되지 않았어요"}
        try:
            prof = npf.collect(token, "목표 직무 전공 관심 진로 경험")
        except Exception:
            return {"items": [], "reason": "노션 기록을 읽지 못했어요"}
        text = "\n\n".join(f"[{i.get('title')}]\n{i.get('content') or ''}" for i in prof.get("items") or [])[:4000]
        if not text.strip():
            return {"items": [], "reason": "노션에 읽을 기록이 없어요"}
        got = _json_in(_ask_dify(user, SUGGEST_PROMPT + text, timeout=45), "[", "]")
        if not isinstance(got, list):
            return {"items": [], "reason": "추천 키워드를 만들지 못했어요"}
        words = list(dict.fromkeys(w for w in map(_clean, got) if 2 <= len(w) <= MAX_CHARS))[:SUGGEST_MAX]
        _suggest_cache[user.id] = (now + SUGGEST_TTL, words)
    taken = {m.casefold() for m in mine}
    return {"items": [w for w in words if w.casefold() not in taken], "reason": None}


def fill_synonyms(user: User, items: list[str], syn: dict, auto: dict) -> None:
    """동의어가 MIN_SYNONYMS개보다 적은 항목에 만든 말을 뒤에 붙이고(최대 MAX_SYNONYMS개) 자동 표시. syn·auto를 고친다.
    항목 이름, 다른 항목이 이미 쓰는 말, 30자 넘는 말은 건너뛴다."""
    short = [i for i in items if len(syn.get(i) or []) < MIN_SYNONYMS]
    got = ask_synonyms(user, short) if short else {}
    taken = {t.casefold() for terms in syn.values() for t in terms} | {i.casefold() for i in items}
    for i in short:
        for t in map(_clean, got.get(i) or []):
            if t and len(t) <= MAX_CHARS and t.casefold() not in taken and len(syn.get(i) or []) < MAX_SYNONYMS:
                syn.setdefault(i, []).append(t)
                auto.setdefault(i, []).append(t)
                taken.add(t.casefold())


def save_interest(user: User, field_id: str, items: list, synonyms: dict) -> list[dict]:
    its, syn = clean_interest(items, synonyms)
    rows = interests(user)
    cur = next((r for r in rows if r["field_id"] == field_id), None)
    auto = keep_auto(syn, (cur or {}).get("synonyms_auto") or {})
    fill_synonyms(user, its, syn, auto)
    body = {"items": its, "synonyms": syn, "synonyms_auto": auto}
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
