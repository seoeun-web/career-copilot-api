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


def test_deleting_auth_user_cascades_all_rows(users):
    a = users["a"]
    rest("POST", "user_certificates", a["h"], json={"name": "SQLD"})
    assert httpx.delete(f"{URL}/auth/v1/admin/users/{a['id']}", headers=ADMIN, timeout=30).status_code == 200
    for table, col in (("profiles", "id"), ("user_keywords", "user_id"), ("user_certificates", "user_id"), ("user_settings", "user_id")):
        assert rest("GET", f"{table}?{col}=eq.{a['id']}", ADMIN).json() == [], table
