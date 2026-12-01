"""사용자별 노션 연결 (Notion 공개 통합 OAuth). 홈페이지 로그인 사용자 각자가 자기 노션을 연결한다.

흐름: 홈페이지가 로그인 토큰으로 GET /notion/connect → authorize_url로 이동 → 노션에서 허용 →
노션이 GET /notion/callback?code&state 로 돌려보냄 → 서버가 code를 토큰으로 바꿔 암호화 저장 → HOME_URL로 이동.

환경변수: NOTION_OAUTH_CLIENT_ID, NOTION_OAUTH_CLIENT_SECRET, NOTION_OAUTH_REDIRECT_URI(노션에 등록한 콜백 주소와 똑같이),
NOTION_TOKEN_KEY(Fernet 키: python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"),
AGENT_TOKEN_SECRET(state 서명), HOME_URL(연결 후 돌아갈 홈페이지), SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken

from app.users import TIMEOUT, User, UserError, _env, _url

NOTION_OAUTH = "https://api.notion.com/v1/oauth"
STATE_TTL = 600
TABLE = "notion_connections"


# ---------- state (CSRF 방지 + 누구의 연결인지) ----------
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _state_key() -> bytes:
    # 에이전트 토큰과 같은 비밀값에서 용도별 키를 따로 만든다 → state를 X-Agent-Token으로 쓰는 것을 막는다
    return hmac.new(_env("AGENT_TOKEN_SECRET").encode(), b"notion-oauth-state", hashlib.sha256).digest()


def make_state(user: User, now: float | None = None) -> str:
    body = _b64(json.dumps({"uid": user.id, "exp": int((now or time.time()) + STATE_TTL),
                            "n": secrets.token_urlsafe(8)}, separators=(",", ":")).encode())
    return f"{body}.{_b64(hmac.new(_state_key(), body.encode(), hashlib.sha256).digest())}"


def verify_state(state: str, now: float | None = None) -> str:
    """state → user_id. 서명이 틀리거나 10분이 지났으면 UserError."""
    try:
        body, sig = state.split(".")
        if not hmac.compare_digest(sig, _b64(hmac.new(_state_key(), body.encode(), hashlib.sha256).digest())):
            raise ValueError
        d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except UserError:
        raise
    except Exception:
        raise UserError(400, "노션 연결 요청이 올바르지 않음. 홈페이지에서 다시 연결하세요")
    if d["exp"] < (now or time.time()):
        raise UserError(400, "노션 연결 시간이 지났음(10분). 홈페이지에서 다시 연결하세요")
    return d["uid"]


def authorize_url(user: User) -> str:
    return f"{NOTION_OAUTH}/authorize?" + urlencode({
        "client_id": _env("NOTION_OAUTH_CLIENT_ID"), "response_type": "code", "owner": "user",
        "redirect_uri": _env("NOTION_OAUTH_REDIRECT_URI"), "state": make_state(user)})


# ---------- 저장 (service_role, 항상 user_id 조건) ----------
def _fernet() -> Fernet:
    try:
        return Fernet(_env("NOTION_TOKEN_KEY").encode())
    except ValueError:
        raise UserError(503, "서버의 NOTION_TOKEN_KEY 형식이 올바르지 않음")


def _db(method: str, path: str, **kw) -> list | None:
    key = _env("SUPABASE_SERVICE_ROLE_KEY")
    try:
        r = httpx.request(method, f"{_url()}/rest/v1/{path}", timeout=TIMEOUT, **kw,
                          headers={"apikey": key, "Authorization": f"Bearer {key}",
                                   "Prefer": "return=representation,resolution=merge-duplicates"})
    except httpx.HTTPError:
        raise UserError(503, "데이터베이스(Supabase)에 연결하지 못함")
    if r.status_code >= 400:
        raise UserError(503, f"노션 연결 정보 저장소 오류 (HTTP {r.status_code})")
    return r.json() if r.content else None


def exchange_code(code: str, state: str) -> str:
    """callback: state 확인 → code를 토큰으로 교환 → 암호화 저장. 연결된 user_id를 돌려준다."""
    uid = verify_state(state)
    try:
        r = httpx.post(f"{NOTION_OAUTH}/token", timeout=TIMEOUT,
                       auth=(_env("NOTION_OAUTH_CLIENT_ID"), _env("NOTION_OAUTH_CLIENT_SECRET")),
                       json={"grant_type": "authorization_code", "code": code,
                             "redirect_uri": _env("NOTION_OAUTH_REDIRECT_URI")})
    except httpx.HTTPError:
        raise UserError(503, "노션에 연결하지 못함")
    if r.status_code != 200:
        raise UserError(400, "노션이 연결을 거절함. 다시 시도하세요")
    t = r.json()
    f = _fernet()
    _db("POST", f"{TABLE}?on_conflict=user_id", json={
        "user_id": uid, "workspace_id": t["workspace_id"], "workspace_name": t.get("workspace_name"),
        "bot_id": t["bot_id"], "access_token_enc": f.encrypt(t["access_token"].encode()).decode(),
        "refresh_token_enc": f.encrypt(t["refresh_token"].encode()).decode() if t.get("refresh_token") else None,
        # 다시 연결하면 워크스페이스·허용 페이지가 바뀔 수 있다: 예전 할 일·일정·시험 DB와 기록 페이지는 잊고 새 연결에서 다시 찾는다
        "todo_database_id": None, "todo_data_source_id": None, "records_database_id": None, "records_data_source_id": None,
        "exams_database_id": None, "exams_data_source_id": None, "profile_page_id": None})
    return uid


def status(user: User) -> dict:
    rows = _db("GET", f"{TABLE}?user_id=eq.{user.id}&select=workspace_name,updated_at") or []
    if not rows:
        return {"connected": False}
    return {"connected": True, "workspace_name": rows[0]["workspace_name"], "connected_at": rows[0]["updated_at"]}


def disconnect(user: User) -> None:
    """연결 정보 삭제. 노션 쪽 권한은 사용자가 노션 설정 → 연결에서 직접 해제할 수 있다."""
    _db("DELETE", f"{TABLE}?user_id=eq.{user.id}")


def token_for(user: User) -> str:
    """이 사용자의 노션 토큰 (3단계 /notion/* API가 쓴다). 연결 전이면 409."""
    rows = _db("GET", f"{TABLE}?user_id=eq.{user.id}&select=access_token_enc") or []
    if not rows:
        raise UserError(409, "노션이 연결되지 않음. 홈페이지에서 '노션 연결'을 먼저 하세요")
    try:
        return _fernet().decrypt(rows[0]["access_token_enc"].encode()).decode()
    except InvalidToken:
        raise UserError(409, "저장된 노션 연결을 읽을 수 없음(키가 바뀜). 노션을 다시 연결하세요")


# ---------- 기록 페이지 (notion_user_context가 읽는 범위) ----------
def profile_settings(user: User) -> dict:
    """{profile_page_id, bot_id}. 연결 전이면 빈 dict. bot_id는 에이전트가 만든 페이지를 기록에서 빼는 데 쓴다."""
    rows = _db("GET", f"{TABLE}?user_id=eq.{user.id}&select=profile_page_id,bot_id") or []
    return rows[0] if rows else {}


def set_profile_page(user: User, page_id: str | None) -> None:
    """기록 페이지 지정(None이면 해제). 페이지 접근 확인은 호출하는 쪽에서 먼저 한다."""
    if not _db("PATCH", f"{TABLE}?user_id=eq.{user.id}", json={"profile_page_id": page_id}):
        raise UserError(409, "노션이 연결되지 않음. 홈페이지에서 '노션 연결'을 먼저 하세요")
