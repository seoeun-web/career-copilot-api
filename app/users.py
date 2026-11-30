"""사용자 데이터 (Supabase). 키는 모두 서버 환경변수에서만 읽는다.

호출자는 두 가지:
- 홈페이지(브라우저): Authorization: Bearer <Supabase 로그인 토큰>. 서버가 Supabase에 토큰을 확인하고,
  DB는 그 사용자 토큰 + anon 키로 접근한다 → Supabase RLS가 그대로 적용된다 (service_role 안 씀).
- Dify 에이전트: X-API-Key + X-Agent-Token(서버가 서명한 1시간짜리 토큰, 홈페이지가 받아 Dify 임베드에 넘김).
  Dify는 사용자 Supabase 토큰을 갖고 있지 않으므로 DB는 service_role + user_id 조건으로 접근한다 (RLS 우회).
  한계는 docs/service-design.md 참고.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from urllib.parse import quote

import httpx

TIMEOUT = 15
AGENT_TOKEN_TTL = 3600
_verified: dict[str, tuple[float, dict]] = {}  # 토큰 해시 → (만료, 사용자). 매 요청 Supabase 확인을 줄이는 60초 캐시


class UserError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _env(name: str) -> str:
    v = os.environ.get(name, "")
    if not v:
        raise UserError(503, f"서버에 {name}가 설정되지 않음")
    return v


def _url() -> str:
    return _env("SUPABASE_URL").rstrip("/")


def public_config() -> dict:
    """브라우저에 줘도 되는 값만: Supabase URL과 anon 키 (RLS로 보호되는 공개 키)."""
    return {"supabase_url": _url(), "supabase_anon_key": _env("SUPABASE_ANON_KEY")}


@dataclass
class User:
    id: str
    email: str
    token: str | None  # 홈페이지 로그인 토큰. 에이전트 경로면 None (service_role 사용)

    @property
    def is_owner(self) -> bool:
        """노션 연동은 OWNER_EMAIL 계정 전용."""
        owner = os.environ.get("OWNER_EMAIL", "").strip().lower()
        return bool(owner) and self.email.lower() == owner


def verify_token(token: str) -> User:
    """Supabase 로그인 토큰을 Supabase Auth에 확인한다 (서명·만료·로그아웃을 Supabase가 판단)."""
    key = hashlib.sha256(token.encode()).hexdigest()
    hit = _verified.get(key)
    if hit and hit[0] > time.time():
        return User(hit[1]["id"], hit[1].get("email") or "", token)
    try:
        r = httpx.get(f"{_url()}/auth/v1/user", timeout=TIMEOUT,
                      headers={"apikey": _env("SUPABASE_ANON_KEY"), "Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        raise UserError(503, "로그인 확인 서버(Supabase)에 연결하지 못함")
    if r.status_code != 200:
        raise UserError(401, "로그인이 만료되었거나 올바르지 않음. 다시 로그인하세요")
    u = r.json()
    _verified[key] = (time.time() + 60, u)
    return User(u["id"], u.get("email") or "", token)


# ---------- Dify용 서명 토큰 ----------
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def make_agent_token(user: User, now: float | None = None) -> tuple[str, int]:
    exp = int((now or time.time()) + AGENT_TOKEN_TTL)
    # 이메일은 넣지 않는다: 토큰이 Dify 로그(tool_call_input)에 남고, 가운데를 디코딩하면 누구나 읽을 수 있다
    body = _b64(json.dumps({"uid": user.id, "exp": exp}, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_env("AGENT_TOKEN_SECRET").encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}", exp


def verify_agent_token(token: str, now: float | None = None) -> User:
    try:
        body, sig = token.split(".")
        good = _b64(hmac.new(_env("AGENT_TOKEN_SECRET").encode(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            raise ValueError
        d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except UserError:
        raise
    except Exception:
        raise UserError(401, "X-Agent-Token이 올바르지 않음")
    if d["exp"] < (now or time.time()):
        raise UserError(401, "X-Agent-Token이 만료됨. 홈페이지 채팅을 새로 열면 새 토큰이 발급됨")
    return User(d["uid"], "", None)  # 예전 토큰(email 포함, 최대 1시간)도 통과하되 이메일은 쓰지 않음


# ---------- DB (PostgREST) ----------
def _headers(user: User) -> dict:
    if user.token:  # 사용자 토큰 → RLS 적용
        return {"apikey": _env("SUPABASE_ANON_KEY"), "Authorization": f"Bearer {user.token}"}
    key = _env("SUPABASE_SERVICE_ROLE_KEY")  # 에이전트 경로: RLS 우회, 아래 함수들이 user_id 조건을 반드시 붙인다
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _req(user: User, method: str, path: str, prefer: str = "return=representation", **kw) -> list | dict | None:
    try:
        r = httpx.request(method, f"{_url()}/rest/v1/{path}", timeout=TIMEOUT,
                          headers={**_headers(user), "Prefer": prefer}, **kw)
    except httpx.HTTPError:
        raise UserError(503, "데이터베이스(Supabase)에 연결하지 못함")
    if r.status_code >= 400:
        try:
            msg = r.json().get("message") or r.text
        except ValueError:
            msg = r.text
        raise UserError(400 if r.status_code < 500 else 503, f"저장 실패: {msg[:200]}")
    return r.json() if r.content else None


TABLES = {"keywords": ("user_keywords", ("keyword", "category")), "certificates": ("user_certificates", ("name",))}


def list_rows(user: User, kind: str) -> list[dict]:
    table, cols = TABLES[kind]
    return _req(user, "GET", f"{table}?user_id=eq.{user.id}&select={','.join(cols)}&order=created_at.asc") or []


def replace_rows(user: User, kind: str, rows: list[dict]) -> list[dict]:
    """목록 전체 바꾸기. 새 항목을 먼저 넣고 빠진 항목을 지워서, 중간에 실패해도 기존 데이터가 사라지지 않는다."""
    table, cols = TABLES[kind]
    key = lambda r: tuple(r[c] for c in cols)
    current = {key(r) for r in list_rows(user, kind)}
    wanted = {key(r): r for r in rows}
    add = [{**r, "user_id": user.id} for k, r in wanted.items() if k not in current]
    if add:
        _req(user, "POST", table, json=add)
    for k in current - set(wanted):
        cond = "&".join(f"{c}=eq.{quote(str(v), safe='')}" for c, v in zip(cols, k))
        _req(user, "DELETE", f"{table}?user_id=eq.{user.id}&{cond}")
    return list_rows(user, kind)


SETTINGS_COLS = ("region", "training_max_months", "training_offline_only", "news_days")


def get_settings(user: User) -> dict:
    rows = _req(user, "GET", f"user_settings?user_id=eq.{user.id}&select={','.join(SETTINGS_COLS)}") or []
    return rows[0] if rows else {"region": None, "training_max_months": None, "training_offline_only": False, "news_days": 30}


def update_settings(user: User, values: dict) -> dict:
    rows = _req(user, "PATCH", f"user_settings?user_id=eq.{user.id}", json=values) or []
    if not rows:  # 트리거 이전 가입자 등 행이 없으면 만든다
        _req(user, "POST", "user_settings", json={**values, "user_id": user.id})
    return get_settings(user)


def get_profile(user: User) -> dict:
    rows = _req(user, "GET", f"profiles?id=eq.{user.id}&select=display_name,privacy_agreed_at,created_at") or []
    return rows[0] if rows else {}


def delete_account(user: User) -> None:
    """회원 탈퇴: auth 사용자를 지우면 on delete cascade로 profiles·키워드·자격증·설정이 모두 지워진다 (service_role 필요)."""
    key = _env("SUPABASE_SERVICE_ROLE_KEY")
    try:
        r = httpx.delete(f"{_url()}/auth/v1/admin/users/{user.id}", timeout=TIMEOUT,
                         headers={"apikey": key, "Authorization": f"Bearer {key}"})
    except httpx.HTTPError:
        raise UserError(503, "Supabase에 연결하지 못해 탈퇴하지 못함")
    if r.status_code not in (200, 204):
        raise UserError(503, f"탈퇴 실패 (HTTP {r.status_code})")
    for k in [k for k, (_, u) in _verified.items() if u.get("id") == user.id]:
        _verified.pop(k, None)
