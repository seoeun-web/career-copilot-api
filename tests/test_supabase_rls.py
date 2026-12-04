"""Supabase RLS 실제 검증: 사용자 A의 로그인 토큰으로 사용자 B의 데이터를 읽기·쓰기·삭제할 수 없는지 실제 프로젝트에서 확인.

실제 프로젝트에 테스트 사용자 2명(rls-test-*@example.invalid)을 만들고 끝나면 지운다. 확인 메일은 보내지 않는다(email_confirm=true).
평소에는 건너뛴다. 실행: SUPABASE_LIVE_TESTS=1 .venv/bin/python -m pytest tests/test_supabase_rls.py
필요: .env의 SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY, 그리고 supabase/migrations/ 적용.
"""
import os
import re
import secrets
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent


def _env():
    vals = dict(os.environ)
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*(SUPABASE_[A-Z_]+)\s*=\s*(.*)", line)
            if m:
                vals.setdefault(m.group(1), m.group(2).strip().strip("\"'"))
    return vals


E = _env()
pytestmark = pytest.mark.skipif(
    os.environ.get("SUPABASE_LIVE_TESTS") != "1" or not all(E.get(k) for k in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY")),
    reason="실제 Supabase 테스트는 SUPABASE_LIVE_TESTS=1 과 Supabase 키가 있을 때만")
URL = (E.get("SUPABASE_URL") or "").rstrip("/")
ANON, SERVICE = E.get("SUPABASE_ANON_KEY", ""), E.get("SUPABASE_SERVICE_ROLE_KEY", "")
ADMIN = {"apikey": SERVICE, "Authorization": f"Bearer {SERVICE}"}


def _user_headers(token):
    return {"apikey": ANON, "Authorization": f"Bearer {token}", "Prefer": "return=representation"}


@pytest.fixture(scope="module")
def users():
    made, us = [], {}
    try:
        for name in ("a", "b"):
            email, pw = f"rls-test-{name}-{secrets.token_hex(4)}@example.invalid", secrets.token_urlsafe(16)
            r = httpx.post(f"{URL}/auth/v1/admin/users", headers=ADMIN, timeout=30,
                           json={"email": email, "password": pw, "email_confirm": True, "user_metadata": {"privacy_agreed": True}})
            assert r.status_code in (200, 201), r.text[:200]
            uid = r.json()["id"]
            made.append(uid)
            t = httpx.post(f"{URL}/auth/v1/token?grant_type=password", headers={"apikey": ANON}, timeout=30,
                           json={"email": email, "password": pw})
            assert t.status_code == 200, t.text[:200]
            us[name] = {"id": uid, "h": _user_headers(t.json()["access_token"])}
        yield us
    finally:
        for uid in made:
            httpx.delete(f"{URL}/auth/v1/admin/users/{uid}", headers=ADMIN, timeout=30)


def rest(method, path, headers, **kw):
    return httpx.request(method, f"{URL}/rest/v1/{path}", headers=headers, timeout=30, **kw)


def test_signup_trigger_creates_profile_and_settings(users):
    a = users["a"]
    p = rest("GET", f"profiles?id=eq.{a['id']}&select=id,privacy_agreed_at", a["h"]).json()
    assert len(p) == 1 and p[0]["privacy_agreed_at"]  # 동의 체크 → 시각 기록
    s = rest("GET", "user_settings?select=user_id,news_days", a["h"]).json()
    assert s == [{"user_id": a["id"], "news_days": 30}]


def test_rls_blocks_other_users_rows(users):
    a, b = users["a"], users["b"]
    for table, row in (("user_keywords", {"keyword": "인공지능", "category": "tech"}), ("user_certificates", {"name": "정보처리기사"})):
        rb = rest("POST", table, b["h"], json=row)
        assert rb.status_code == 201, rb.text[:200]
        b_row = rb.json()[0]
        assert b_row["user_id"] == b["id"]  # user_id 기본값 = auth.uid()

        # A: 자기 목록에 B 행이 안 보임, B 행을 id로 찍어도 안 보임
        assert all(r["user_id"] == a["id"] for r in rest("GET", f"{table}?select=*", a["h"]).json())
        assert rest("GET", f"{table}?id=eq.{b_row['id']}", a["h"]).json() == []
        # A: B 행 수정·삭제 → 0행
        assert rest("PATCH", f"{table}?id=eq.{b_row['id']}", a["h"], json={"created_at": "2000-01-01T00:00:00Z"}).json() == []
        assert rest("DELETE", f"{table}?id=eq.{b_row['id']}", a["h"]).json() == []
        # A: B 명의로 삽입 → RLS 위반
        bad = rest("POST", table, a["h"], json={**row, "user_id": b["id"]})
        assert bad.status_code in (401, 403) and "row-level security" in bad.text
        # B 행은 그대로
        assert len(rest("GET", f"{table}?id=eq.{b_row['id']}", b["h"]).json()) == 1

    for table, col in (("profiles", "id"), ("user_settings", "user_id")):
        assert rest("GET", f"{table}?{col}=eq.{b['id']}", a["h"]).json() == []
        assert rest("PATCH", f"{table}?{col}=eq.{b['id']}", a["h"], json={"display_name": "x"} if table == "profiles" else {"news_days": 7}).json() == []


def test_anon_has_no_access(users):
    for table in ("profiles", "user_keywords", "user_certificates", "user_settings"):
        r = rest("GET", f"{table}?select=*", {"apikey": ANON})
        assert r.status_code in (401, 403) or r.json() == [], (table, r.status_code)


def test_row_limit_and_check_constraints(users):
    a = users["a"]
    bad_cat = rest("POST", "user_keywords", a["h"], json={"keyword": "x", "category": "기술"})
    assert bad_cat.status_code == 400  # category는 영문 key만
    rest("DELETE", "user_keywords?id=gt.0", a["h"])
    ok = rest("POST", "user_keywords", a["h"], json=[{"keyword": f"키워드{i}", "category": "tech"} for i in range(20)])
    assert ok.status_code == 201
    over = rest("POST", "user_keywords", a["h"], json={"keyword": "21번째", "category": "tech"})
    assert over.status_code == 400 and "최대 20" in over.text


def test_briefing_through_app_code(users, monkeypatch):
    """app/briefing.py를 실제 로그인 토큰으로 그대로 실행: 관심사 저장·자동 표시·순서·상한, 브리핑 본인 읽기, 깊은 검색 RPC, 쓰기 막힘.
    (브리핑 표: ~/paperclip-agents 마이그레이션 + 이 저장소 20261127000001_user_interests_position.sql 적용 필요)"""
    from app import briefing as B
    from app import users as U
    monkeypatch.setenv("SUPABASE_URL", URL)  # 앱 코드는 os.environ에서 읽는다 (이 파일은 .env를 직접 읽음)
    monkeypatch.setenv("SUPABASE_ANON_KEY", ANON)
    a, b = users["a"], users["b"]
    ua, ub =(U.User(x["id"], "", x["h"]["Authorization"][7:]) for x in (a, b))
    fid = next(f["id"] for f in B.fields(ua) if f["name"] == "AI·개발")
    items = ["시험 항목 하나", "시험 항목 둘", "시험 항목 셋"]
    rows = B.save_interest(ua, fid, items, {items[0]: ["시험 말"]})
    assert [(r["field_id"], r["position"], r["field_name"]) for r in rows] == [(fid, 1, "AI·개발")]
    # 주간 개인화(service role)가 자동 동의어를 채운 뒤 사용자가 저장 → 남긴 자동 말만 자동
    rest("PATCH", f"user_interests?user_id=eq.{a['id']}", ADMIN,
         json={"synonyms": {items[0]: ["시험 말", "자동 말", "지울 말"]}, "synonyms_auto": {items[0]: ["자동 말", "지울 말"]}})
    r = B.save_interest(ua, fid, items, {items[0]: ["시험 말", "자동 말", "새 말"]})[0]
    assert r["synonyms_auto"] == {items[0]: ["자동 말"]} and r["synonyms"][items[0]] == ["시험 말", "자동 말", "새 말"]
    assert B.reorder(ua, [fid])[0]["position"] == 1  # 한 번의 upsert가 insert·update 정책을 함께 통과
    assert B.interests(ub) == []
    assert rest("PATCH", f"user_interests?user_id=eq.{a['id']}", a["h"], json={"position": 4}).status_code == 400  # 1~3만
    bad = rest("POST", "user_interests", a["h"], json={"user_id": b["id"], "field_id": fid, "items": ["가", "나"]})
    assert bad.status_code in (401, 403) and "row-level security" in bad.text

    # 브리핑: 서버(service role)가 쓰고 본인만 읽는다. 사용자 쓰기는 권한 자체가 없다
    pool = rest("GET", f"pools?select=id,base_date&field_id=eq.{fid}&order=base_date.desc&limit=1", ADMIN).json()[0]
    ins = rest("POST", "briefings", ADMIN, json={"user_id": a["id"], "field_id": fid, "pool_id": pool["id"],
                                                 "base_date": pool["base_date"], "picks": [], "notice": "관심사 설정 확인 필요"})
    assert ins.status_code == 201, ins.text[:200]
    got = B.briefing(ua, fid)
    assert got["weeks"] == [pool["base_date"]] and got["briefing"]["notice"] == "관심사 설정 확인 필요"
    assert B.briefing(ub, fid) == {"weeks": [], "briefing": None}
    for table in ("briefings", "pools", "fields", "deep_search_requests"):
        assert rest("POST", table, a["h"], json={}).status_code in (401, 403), table

    # 깊은 검색 RPC: 저장한 항목만, 같은 항목 대기 중이면 거절, 주 2회
    s = B.request_deep_search(ua, fid, items[0])
    assert s["items"][0]["status"] == "pending" and s["remaining"] == 1
    for item, status in ((items[0], 409), ("저장 안 한 항목", 422)):
        with pytest.raises(U.UserError) as e:
            B.request_deep_search(ua, fid, item)
        assert e.value.status == status, e.value.message
    assert B.request_deep_search(ua, fid, items[1])["remaining"] == 0
    with pytest.raises(U.UserError) as e:
        B.request_deep_search(ua, fid, items[2])
    assert e.value.status == 409 and "모두 썼어요" in e.value.message
    assert B.deep_search_status(ub)["items"] == []


def test_pending_actions_rls_blocks_other_users(users):
    """노션 쓰기 확인(HITL): 본인 확인 대기만 보고 바꿀 수 있다. 실행은 서버(service_role)만 한다."""
    a, b = users["a"], users["b"]
    row = {"kind": "notion_move", "params": {}, "preview": {}, "expires_at": "2099-01-01T00:00:00Z"}
    rb = rest("POST", "pending_actions", {**ADMIN, "Prefer": "return=representation"}, json={**row, "user_id": b["id"]})
    assert rb.status_code == 201, rb.text[:200]
    pid = rb.json()[0]["id"]

    assert rest("GET", f"pending_actions?id=eq.{pid}", a["h"]).json() == []  # A 눈에는 안 보임
    assert rest("PATCH", f"pending_actions?id=eq.{pid}", a["h"], json={"status": "approved"}).json() == []  # A가 못 바꿈
    assert rest("GET", f"pending_actions?id=eq.{pid}", b["h"]).json()[0]["status"] == "pending"  # B는 그대로 봄

    # 본인 것은 상태를 바꿀 수 있다 (서버 코드가 status=eq.pending 조건으로 원자적으로 한다 — 여기선 RLS만 본다)
    ok = rest("PATCH", f"pending_actions?id=eq.{pid}&status=eq.pending", b["h"], json={"status": "rejected"})
    assert ok.status_code == 200 and ok.json()[0]["status"] == "rejected"

    # service_role이 아니면 애초에 만들 수 없다(쓰기 권한이 없음 — insert 정책 자체가 없다)
    insert = rest("POST", "pending_actions", a["h"], json={**row, "user_id": a["id"]})
    assert insert.status_code in (401, 403)

    bad = rest("POST", "web_tool_calls", a["h"], json={"user_id": a["id"], "called_at": "2099-01-01T00:00:00Z"})
    assert bad.status_code in (401, 403)  # 서버(service_role)만 쓰는 표: 로그인 사용자는 접근 자체가 안 된다
    assert rest("GET", "web_tool_calls?select=*", a["h"]).status_code in (401, 403) or rest("GET", "web_tool_calls?select=*", a["h"]).json() == []


def test_anon_has_no_access_to_pending_actions(users):
    r = rest("GET", "pending_actions?select=*", {"apikey": ANON})
    assert r.status_code in (401, 403) or r.json() == []


def test_deleting_auth_user_cascades_all_rows(users):
    a = users["a"]
    rest("POST", "user_certificates", a["h"], json={"name": "SQLD"})
    rest("POST", "pending_actions", ADMIN, json={"user_id": a["id"], "kind": "notion_move", "params": {}, "preview": {},
                                                 "expires_at": "2099-01-01T00:00:00Z"})
    assert httpx.delete(f"{URL}/auth/v1/admin/users/{a['id']}", headers=ADMIN, timeout=30).status_code == 200
    for table, col in (("profiles", "id"), ("user_keywords", "user_id"), ("user_certificates", "user_id"), ("user_settings", "user_id"),
                       ("user_interests", "user_id"), ("briefings", "user_id"), ("deep_search_requests", "user_id"),
                       ("pending_actions", "user_id")):
        assert rest("GET", f"{table}?{col}=eq.{a['id']}", ADMIN).json() == [], table
