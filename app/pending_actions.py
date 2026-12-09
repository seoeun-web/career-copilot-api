"""노션 쓰기 전 사람 확인(HITL). 에이전트는 바로 쓰지 않고 pending_actions(Supabase)에 남기고,
사람이 홈페이지에서 승인(approve)·거절(reject)해야 실제로 노션에 반영된다.

설계(발표 HITL 요건):
- 항상 확인: 삭제(delete_blocks·notion_move·notion_schedule_edit delete)와 기존 것 덮어쓰기(update_block·update_row·
  notion_schedule_edit update). 평소엔 바로 실행: 새로 만들기(notion_create·notion_note·add_row·notion_schedule_save).
  단, 같은 대화에서 방금 웹 도구(뉴스 검색·읽기)를 불렀다면 새로 만들기도 확인받는다 — 웹에서 가져온 내용을 근거로
  뭔가를 저장하려는 것일 수 있기 때문. "같은 대화 턴"은 도구 호출마다 별도 HTTP 요청이라 서버가 정확히 모른다.
  그래서 "최근 WEB_TOOL_WINDOW초 안에 이 사용자가 웹 도구를 불렀는가"로 가늠한다 (web_tool_calls 표, agent-path만 씀).
- 실행은 승인 때 로그인 세션으로 사용자의 진짜 노션 토큰을 다시 가져와서 한다 (agent_token을 저장해 재사용하지 않음).
- 두 번 눌러도 한 번만 실행: 승인·거절은 `status='pending'`·`expires_at>now()` 조건의 단일 UPDATE로만 바뀐다.
  PostgREST의 UPDATE 한 번은 원자적이라, 동시에 두 번 눌러도 조건을 만족하는 쪽은 하나뿐이다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

TTL_SECONDS = 600  # 확인 대기 10분
WEB_TOOL_WINDOW = 300  # 5분: "같은 대화 턴에 웹 도구를 불렀는가"의 근사 기준 (대화 턴 경계를 서버가 모르므로)

# (kind, action) → 항상 확인. action이 없는 kind(notion_move)는 None.
ALWAYS_CONFIRM = {
    ("notion_edit", "update_block"), ("notion_edit", "delete_blocks"), ("notion_edit", "update_row"),
    ("notion_move", None),
    ("notion_schedule_edit", "update"), ("notion_schedule_edit", "delete"),
}
# 평소엔 바로 실행, 최근 웹 도구를 불렀으면 확인 (새로 만들기 계열)
CONDITIONAL_CONFIRM = {
    ("notion_create", None), ("notion_note", None), ("notion_edit", "add_row"), ("notion_edit", "insert_blocks"), ("notion_schedule_save", None),
}
KINDS = {k for k, _ in ALWAYS_CONFIRM | CONDITIONAL_CONFIRM}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    # "+00:00"의 '+'는 URL 쿼리(expires_at=gt.…)에서 공백으로 읽히므로 Z로 쓴다
    return dt.isoformat().replace("+00:00", "Z")


# ---------- 최근 웹 도구 사용 ----------
def mark_web_tool_used(user) -> None:
    """searchNews·read_article 호출될 때마다 갱신 (agent_token으로 사용자가 확인된 호출만)."""
    from app import users as U
    U._req(user, "POST", "web_tool_calls?on_conflict=user_id", prefer="resolution=merge-duplicates,return=minimal",
          json={"user_id": user.id, "called_at": _iso(_now())})


def set_stream_web(user, on: bool) -> None:
    """/agent/chat/stream 이 이번 턴에 웹 도구 이벤트를 봤으면 켜고, 스트림이 끝나면 끈다.
    로그인 경로에서 불리지만 이 표는 서버만 쓰므로 service_role(token=None)로 쓴다. user_id 조건은 항상 붙인다."""
    from app import users as U
    svc = U.User(user.id, user.email, None)
    if on:
        U._req(svc, "POST", "web_tool_calls?on_conflict=user_id", prefer="resolution=merge-duplicates,return=minimal",
              json={"user_id": user.id, "called_at": _iso(_now()), "in_stream": True})
    else:
        U._req(svc, "PATCH", f"web_tool_calls?user_id=eq.{user.id}", prefer="return=minimal", json={"in_stream": False})


def recently_used_web_tool(user) -> bool:
    """"최근 WEB_TOOL_WINDOW초 안에 웹 도구 호출 기록" 또는 "지금 스트림에서 웹 도구를 봤다" 중 하나라도 있으면 True."""
    from app import users as U
    rows = U._req(user, "GET", f"web_tool_calls?user_id=eq.{user.id}&select=called_at,in_stream") or []
    if not rows:
        return False
    if rows[0].get("in_stream"):
        return True
    called = datetime.fromisoformat(rows[0]["called_at"].replace("Z", "+00:00"))
    return (_now() - called).total_seconds() < WEB_TOOL_WINDOW


# ---------- 확인이 필요한가 ----------
def needs_confirmation(user, kind: str, action: str | None = None) -> bool:
    key = (kind, action)
    if key in ALWAYS_CONFIRM:
        return True
    if key in CONDITIONAL_CONFIRM:
        return recently_used_web_tool(user)
    raise ValueError(f"확인 여부를 모르는 작업: {kind}/{action!r} (ALWAYS_CONFIRM·CONDITIONAL_CONFIRM에 추가할 것)")


# ---------- 만들기 (agent 경로: user.token=None → service_role) ----------
def create_pending(user, kind: str, action: str | None, params: dict, preview: dict) -> dict:
    from app import users as U
    row = U._req(user, "POST", "pending_actions", json={
        "user_id": user.id, "kind": kind, "action": action, "params": params, "preview": preview,
        "expires_at": _iso(_now() + timedelta(seconds=TTL_SECONDS))})
    return row[0]


def list_pending(user) -> list[dict]:
    """이 사용자의 지금 확인 대기(pending) 작업 (오래된 순). 로그인 경로(user.token 있음)에서,
    실시간 스트림(app/main.py의 _new_pending_updates)이 "더 생긴 게 있나" 확인할 때 쓴다."""
    from app import users as U
    return U._req(user, "GET", f"pending_actions?user_id=eq.{user.id}&status=eq.pending"
                  "&select=id,kind,action,preview&order=created_at.asc") or []


# ---------- 승인·거절 (로그인 경로: user.token 있음 → 본인 행만 RLS) ----------
def resolve(user, pending_id: str, approve: bool) -> dict:
    """{"status": "done"|"failed"|"rejected"|"not_found"|"already_resolved"|"expired", ...}."""
    from app import users as U
    new_status = "approved" if approve else "rejected"
    rows = U._req(user, "PATCH",
                  f"pending_actions?id=eq.{pending_id}&user_id=eq.{user.id}&status=eq.pending&expires_at=gt.{_iso(_now())}",
                  json={"status": new_status})
    if not rows:
        return _explain_miss(user, pending_id)
    row = rows[0]
    if not approve:
        return {"status": "rejected", "kind": row["kind"], "preview": row["preview"]}
    return _execute_and_record(user, pending_id, row)


def _explain_miss(user, pending_id: str) -> dict:
    """RLS가 본인 행만 보여주므로, 남의 id는 그냥 not_found로 보인다(존재 여부를 알려주지 않음)."""
    from app import users as U
    rows = U._req(user, "GET", f"pending_actions?id=eq.{pending_id}&user_id=eq.{user.id}&select=status")
    if not rows:
        return {"status": "not_found"}
    return {"status": "already_resolved"} if rows[0]["status"] != "pending" else {"status": "expired"}


def _execute_and_record(user, pending_id: str, row: dict) -> dict:
    from app import users as U
    from app import notion_connect as nc
    from app import notion_templates as nt
    try:
        token = nc.token_for(user)
        result = _execute(user, token, row["kind"], row.get("action"), row["params"])
        U._req(user, "PATCH", f"pending_actions?id=eq.{pending_id}", prefer="return=minimal",
              json={"executed_at": _iso(_now()), "result": {"ok": True, **result}})
        return {"status": "done", "kind": row["kind"], "preview": row["preview"], "result": result}
    except (U.UserError, nt.NotionError, nt.InputError) as e:
        msg = e.message if isinstance(e, (U.UserError, nt.NotionError)) else str(e)
        U._req(user, "PATCH", f"pending_actions?id=eq.{pending_id}", prefer="return=minimal",
              json={"executed_at": _iso(_now()), "result": {"ok": False, "message": msg}})
        return {"status": "failed", "kind": row["kind"], "preview": row["preview"], "message": msg}


def _execute(user, token: str, kind: str, action: str | None, params: dict) -> dict:
    """승인됐을 때 실제로 노션에 반영. params는 agent_token을 뺀, 만들어질 때 받은 호출 값 그대로
    (parent_page_id 등 'home' 같은 별칭은 만들어질 때 이미 실제 id로 바뀌어 저장돼 있다)."""
    from app import notion_templates as nt
    from app import exams
    if kind == "notion_create":
        return nt.create(token, params["template_id"], params.get("inputs") or {}, params.get("parent_page_id") or None)
    if kind == "notion_note":
        return nt.note(token, params["title"], params.get("content") or "", params.get("parent_page_id") or None)
    if kind == "notion_edit":
        return nt.edit(token, action, page_id=params.get("page_id") or None, database_id=params.get("database_id") or None,
                       block_id=params.get("block_id") or None, block_ids=params.get("block_ids") or None,
                       row_id=params.get("row_id") or None, text=params.get("text"), checked=params.get("checked"),
                       values=params.get("values") or None)
    if kind == "notion_move":
        return nt.move(token, params["target_page_id"], page_ids=params.get("page_ids") or None,
                       from_page_id=params.get("from_page_id") or None, block_ids=params.get("block_ids") or None,
                       after_block_id=params.get("after_block_id") or None)
    if kind == "notion_schedule_save":
        return exams.add_record(user, token, params["title"], params["start"], params.get("end"), params["category"],
                                params.get("memo"), params.get("source"), params.get("fee"))
    if kind == "notion_schedule_edit":
        return exams.edit_record(user, token, action, params["record_id"], params.get("title"), params.get("start"),
                                 params.get("end"), params.get("category"), params.get("memo"),
                                 params.get("memo_mode", "replace"), params.get("source"), params.get("fee"))
    raise ValueError(f"알 수 없는 kind: {kind}")


# ---------- 정리 (cron) ----------
CLEANUP_AFTER = timedelta(days=1)


def cleanup() -> None:
    """만료됐거나 처리된 지 하루 지난 행 삭제. 승인·거절은 만료(생성 10분) 전에만 되므로 "expires_at이 하루 넘게
    지났다"가 곧 "만료 또는 처리 후 하루 지남"이다. pg_cron이 1분마다 부르는 /cron/tick 에서 불린다."""
    from app import users as U
    svc = U.User("", "", None)
    U._req(svc, "DELETE", f"pending_actions?expires_at=lt.{_iso(_now() - CLEANUP_AFTER)}", prefer="return=minimal")


# ---------- 다음 대화에 결과 알리기 ----------
def unnotified_results(user, limit: int = 3) -> list[dict]:
    """승인·거절은 됐지만 아직 에이전트에게 알리지 않은 것 (오래된 순). mark_notified로 표시해야 다시 안 나온다."""
    from app import users as U
    return U._req(user, "GET",
                  f"pending_actions?user_id=eq.{user.id}&status=in.(approved,rejected)&notified_at=is.null"
                  f"&order=created_at.asc&limit={limit}&select=id,kind,action,status,result,preview") or []


def mark_notified(user, ids: list[str]) -> None:
    if not ids:
        return
    from app import users as U
    U._req(user, "PATCH", f"pending_actions?id=in.({','.join(ids)})", prefer="return=minimal",
          json={"notified_at": _iso(_now())})
