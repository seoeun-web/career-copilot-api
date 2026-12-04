"""노션 쓰기 전 사람 확인(HITL): app/pending_actions.py (가짜 Supabase REST, 네트워크 없음).

실제 Supabase RLS(남의 행은 안 보임·못 건드림)는 여기서 흉내 낼 수 없다 — 그건
tests/test_supabase_rls.py(SUPABASE_LIVE_TESTS=1, 실제 프로젝트)가 본다. 여기서는 서버 코드가
"status='pending' 조건의 단일 UPDATE로만 바뀐다"를 지키는지, 즉 두 번 승인해도 한 번만 실행되는지를 본다.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import pending_actions as PA
from app.users import User


class FakeSupabase:
    """pending_actions·web_tool_calls 표 하나씩. users._req가 쓰는 httpx.request만 흉내 낸다."""

    def __init__(self):
        self.tables: dict[str, dict[str, dict]] = {"pending_actions": {}, "web_tool_calls": {}}

    def __call__(self, method, url, headers=None, json=None, timeout=None):
        path = url.split("/rest/v1/", 1)[1]
        table_name, _, qs = path.partition("?")
        table = self.tables[table_name]
        params = self._parse(qs)
        if method == "POST":
            return self._post(table, params, json)
        if method == "GET":
            return self._get(table, params)
        if method == "PATCH":
            return self._patch(table, params, json)
        if method == "DELETE":
            for k in [k for k, r in table.items() if self._matches(r, params)]:
                del table[k]
            return R(204, None)
        raise AssertionError(method)

    @staticmethod
    def _parse(qs: str) -> dict:
        out = {}
        for part in qs.split("&"):
            if not part:
                continue
            k, _, v = part.partition("=")
            out[k] = v
        return out

    @staticmethod
    def _matches(row: dict, params: dict) -> bool:
        for k, v in params.items():
            if k in ("select", "order", "limit", "on_conflict"):
                continue
            op, _, val = v.partition(".")
            rv = row.get(k)
            if op == "eq" and str(rv) != val:
                return False
            if op == "gt" and not (rv is not None and str(rv) > val):
                return False
            if op == "lt" and not (rv is not None and str(rv) < val):
                return False
            if op == "is" and val == "null" and rv is not None:
                return False
            if op == "in" and str(rv) not in val.strip("()").split(","):
                return False
        return True

    def _post(self, table: dict, params: dict, body: dict):
        on_conflict = params.get("on_conflict")
        if on_conflict:
            keys = on_conflict.split(",")
            for row in table.values():
                if all(row.get(k) == body.get(k) for k in keys):
                    row.update(body)
                    return R(200, [row])
        row = {"id": str(uuid.uuid4()), "status": "pending", **body}  # 실제 SQL의 default 'pending' 흉내
        table[row["id"]] = row
        return R(201, [row])

    def _get(self, table: dict, params: dict):
        rows = [r for r in table.values() if self._matches(r, params)]
        if "order" in params:
            field, _, direction = params["order"].partition(".")
            rows.sort(key=lambda r: r.get(field) or "", reverse=direction == "desc")
        if "limit" in params:
            rows = rows[: int(params["limit"])]
        return R(200, rows)

    def _patch(self, table: dict, params: dict, body: dict):
        matched = [r for r in table.values() if self._matches(r, params)]
        for r in matched:
            r.update(body)
        return R(200, matched)


class R:
    def __init__(self, status_code, data):
        self.status_code = status_code
        self._data = data

    @property
    def content(self):
        return b"x"  # _req는 content가 있으면 .json()을 부른다

    def json(self):
        return self._data


@pytest.fixture(autouse=True)
def supabase(monkeypatch):
    fake = FakeSupabase()
    monkeypatch.setenv("SUPABASE_URL", "https://sb.example.invalid")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon-public")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-secret")
    monkeypatch.setattr(httpx, "request", fake)
    return fake


AGENT = User("uid-a", "", None)  # agent 경로: service_role
LOGIN = User("uid-a", "a@example.invalid", "login-tok-a")  # 로그인 경로: 사용자 토큰(RLS는 흉내 못 냄)


# ---------- 확인이 필요한가 ----------

def test_always_confirm_actions():
    for kind, action in [("notion_edit", "update_block"), ("notion_edit", "delete_blocks"), ("notion_edit", "update_row"),
                         ("notion_move", None), ("notion_schedule_edit", "update"), ("notion_schedule_edit", "delete")]:
        assert PA.needs_confirmation(AGENT, kind, action) is True  # 웹 도구를 쓴 적 없어도 항상


def test_conditional_confirm_actions_depend_on_recent_web_tool():
    for i, (kind, action) in enumerate([("notion_create", None), ("notion_note", None), ("notion_edit", "add_row"),
                                        ("notion_schedule_save", None)]):
        u = User(f"uid-cond-{i}", "", None)  # 쓰기 종류마다 다른 사용자: 서로 섞이지 않게
        assert PA.needs_confirmation(u, kind, action) is False  # 평소엔 바로
        PA.mark_web_tool_used(u)
        assert PA.needs_confirmation(u, kind, action) is True  # 방금 웹 도구를 썼으면 확인


def test_unknown_action_fails_closed():
    """분류를 깜빡한 새 작업은 "확인 필요 없음"으로 조용히 넘어가지 않고 크게 실패한다."""
    with pytest.raises(ValueError):
        PA.needs_confirmation(AGENT, "notion_edit", "뭔가_새로운_action")


def test_web_tool_mark_expires_after_the_window(monkeypatch):
    monkeypatch.setattr(PA, "WEB_TOOL_WINDOW", 1)
    PA.mark_web_tool_used(AGENT)
    assert PA.recently_used_web_tool(AGENT) is True
    monkeypatch.setattr(PA, "_now", lambda: datetime.now(timezone.utc) + timedelta(seconds=2))
    assert PA.recently_used_web_tool(AGENT) is False


# ---------- 만들기·승인·거절 ----------

def test_create_pending_then_approve_executes_once(monkeypatch):
    monkeypatch.setattr(PA, "_execute", lambda user, token, kind, action, params: {"page_url": "https://notion.so/x"})
    from app import notion_connect as nc
    monkeypatch.setattr(nc, "token_for", lambda user: "ntn-token")

    row = PA.create_pending(AGENT, "notion_create", None, {"template_id": "cert-prep"}, {"page_title": "x"})
    assert row["status"] == "pending"

    r1 = PA.resolve(LOGIN, row["id"], approve=True)
    assert r1 == {"status": "done", "kind": "notion_create", "preview": {"page_title": "x"},
                 "result": {"page_url": "https://notion.so/x"}}

    r2 = PA.resolve(LOGIN, row["id"], approve=True)  # 두 번째 승인: 이미 처리됨
    assert r2 == {"status": "already_resolved"}


def test_double_click_only_executes_once_even_without_a_second_http_round_trip(monkeypatch):
    """승인 버튼을 두 번(거의 동시에) 눌러도, 두 번째 요청이 보는 status는 이미 'approved'다
    (단일 UPDATE가 조건을 안 만족해 0행 → _execute가 한 번만 불림)."""
    calls = []
    monkeypatch.setattr(PA, "_execute", lambda *a: calls.append(1) or {"ok": True})
    from app import notion_connect as nc
    monkeypatch.setattr(nc, "token_for", lambda user: "ntn-token")
    row = PA.create_pending(AGENT, "notion_schedule_save", None, {"title": "x"}, {"title": "x"})
    results = [PA.resolve(LOGIN, row["id"], approve=True) for _ in range(2)]
    assert [r["status"] for r in results] == ["done", "already_resolved"] and len(calls) == 1


def test_reject_never_executes(monkeypatch):
    calls = []
    monkeypatch.setattr(PA, "_execute", lambda *a: calls.append(1))
    row = PA.create_pending(AGENT, "notion_move", None, {}, {})
    r = PA.resolve(LOGIN, row["id"], approve=False)
    assert r["status"] == "rejected" and not calls


def test_expired_cannot_be_approved(monkeypatch):
    row = PA.create_pending(AGENT, "notion_move", None, {}, {})
    monkeypatch.setattr(PA, "_now", lambda: datetime.now(timezone.utc) + timedelta(seconds=PA.TTL_SECONDS + 1))
    assert PA.resolve(LOGIN, row["id"], approve=True) == {"status": "expired"}


def test_not_found_for_missing_or_other_users_id():
    assert PA.resolve(LOGIN, str(uuid.uuid4()), approve=True) == {"status": "not_found"}


def test_execution_failure_is_recorded_but_still_marked_resolved(monkeypatch, supabase):
    from app.users import UserError
    from app import notion_connect as nc
    monkeypatch.setattr(nc, "token_for", lambda user: "ntn-token")
    monkeypatch.setattr(PA, "_execute", lambda *a: (_ for _ in ()).throw(UserError(502, "노션이 응답하지 않음")))
    row = PA.create_pending(AGENT, "notion_move", None, {}, {})
    r = PA.resolve(LOGIN, row["id"], approve=True)
    assert r == {"status": "failed", "kind": "notion_move", "preview": {}, "message": "노션이 응답하지 않음"}
    stored = supabase.tables["pending_actions"][row["id"]]
    assert stored["executed_at"] and stored["result"] == {"ok": False, "message": "노션이 응답하지 않음"}
    assert PA.resolve(LOGIN, row["id"], approve=True) == {"status": "already_resolved"}  # 실패해도 다시 승인은 못 함


# ---------- 다음 대화에 결과 알리기 ----------

def test_unnotified_results_shown_once(monkeypatch):
    monkeypatch.setattr(PA, "_execute", lambda *a: {"ok": True})
    from app import notion_connect as nc
    monkeypatch.setattr(nc, "token_for", lambda user: "ntn-token")
    row = PA.create_pending(AGENT, "notion_move", None, {}, {"target_title": "x"})
    PA.resolve(LOGIN, row["id"], approve=True)

    rows = PA.unnotified_results(LOGIN)
    assert len(rows) == 1 and rows[0]["id"] == row["id"] and rows[0]["result"]["ok"] is True
    PA.mark_notified(LOGIN, [r["id"] for r in rows])
    assert PA.unnotified_results(LOGIN) == []  # 한 번 알리면 다시 안 나온다


def test_stream_web_flag_counts_even_after_the_window(monkeypatch):
    """"최근 5분 기록"이 지났어도 스트림이 이번 턴에 웹 도구를 봤다고 표시해 두면 확인이 필요하다. 끄면 다시 평소대로."""
    u = User("uid-stream", "s@example.invalid", "login-tok")
    monkeypatch.setattr(PA, "WEB_TOOL_WINDOW", 1)
    PA.set_stream_web(u, True)
    monkeypatch.setattr(PA, "_now", lambda: datetime.now(timezone.utc) + timedelta(seconds=2))
    assert PA.needs_confirmation(u, "notion_create") is True
    PA.set_stream_web(u, False)
    assert PA.needs_confirmation(u, "notion_create") is False


def test_iso_has_no_plus_sign_for_url_queries():
    assert "+" not in PA._iso(PA._now()) and PA._iso(PA._now()).endswith("Z")


def test_cleanup_deletes_rows_expired_or_resolved_more_than_a_day_ago(supabase):
    now = datetime.now(timezone.utc)
    t = supabase.tables["pending_actions"]
    t["old"] = {"id": "old", "status": "approved", "expires_at": PA._iso(now - timedelta(days=1, minutes=1))}
    t["old-pending"] = {"id": "old-pending", "status": "pending", "expires_at": PA._iso(now - timedelta(days=2))}
    t["recent"] = {"id": "recent", "status": "rejected", "expires_at": PA._iso(now - timedelta(hours=23))}
    t["live"] = {"id": "live", "status": "pending", "expires_at": PA._iso(now + timedelta(minutes=5))}
    PA.cleanup()
    assert set(t) == {"recent", "live"}
