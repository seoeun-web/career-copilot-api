"""배포 준비: /health, 캐시 파일 없이 재시작, 헬스체크 스크립트 판정 (네트워크 없음)."""
import json
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app import sources as src
from app.main import app

from app import healthcheck as hc


def test_health_needs_no_key_and_calls_nothing(monkeypatch):
    monkeypatch.delenv("SERVER_API_KEY", raising=False)
    monkeypatch.setattr(src.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("외부 호출")))
    r = TestClient(app).get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert "/health" not in TestClient(app).get("/openapi.json").text  # Dify 도구 목록에는 안 나옴


def _jm_api(monkeypatch, name="정보처리기사"):
    xml = ("<response><header><resultCode>00</resultCode></header><body><items><item><jmcd>1320</jmcd>"
           f"<jmfldnm>{name}</jmfldnm></item></items></body></response>")
    monkeypatch.setattr(src, "_get", lambda url, p: type("R", (), {"text": xml})())


def _api_down(monkeypatch):
    def down(url, p):
        raise src.ApiError("timeout", "x")
    monkeypatch.setattr(src, "_get", down)


def test_qualifications_update_goes_to_tmp_not_repo(monkeypatch, tmp_path):
    default_before = src.QUAL_DEFAULT.read_bytes()
    monkeypatch.setattr(src, "QUAL_CACHE", tmp_path / "q.json")
    _jm_api(monkeypatch, "갱신된종목")
    src._cache.clear()
    try:
        assert src.qualifications()[0]["jmfldnm"] == "갱신된종목"
        assert json.loads((tmp_path / "q.json").read_text(encoding="utf-8"))[0]["jmfldnm"] == "갱신된종목"
        assert src.QUAL_DEFAULT.read_bytes() == default_before  # 저장소 파일은 건드리지 않음
        # 새 인스턴스(메모리 캐시 없음) + API 실패 → /tmp 갱신본 사용
        src._cache.clear(); _api_down(monkeypatch)
        assert src.qualifications()[0]["jmfldnm"] == "갱신된종목"
    finally:
        src._cache.clear()


def test_qualifications_cold_start_without_tmp_and_api(monkeypatch, tmp_path):
    """재시작으로 /tmp가 비고 API도 실패 → 저장소 기본값으로 동작."""
    monkeypatch.setattr(src, "QUAL_CACHE", tmp_path / "없음.json")
    _api_down(monkeypatch)
    src._cache.clear()
    try:
        assert len(src.qualifications()) == len(json.loads(src.QUAL_DEFAULT.read_text(encoding="utf-8"))) > 500
    finally:
        src._cache.clear()


def test_qualifications_tmp_not_writable_still_uses_api(monkeypatch, tmp_path):
    monkeypatch.setattr(src, "QUAL_CACHE", tmp_path / "없는폴더" / "q.json")
    _jm_api(monkeypatch)
    src._cache.clear()
    try:
        assert src.qualifications()[0]["jmfldnm"] == "정보처리기사"
    finally:
        src._cache.clear()


def _all_ok(monkeypatch):
    monkeypatch.setattr(src, "tech_rows", lambda *a: [{}])
    monkeypatch.setattr(src, "_get", lambda *a: None)
    monkeypatch.setattr(src, "_parse_xml", lambda r: {"items": [{}] * 613})
    monkeypatch.setattr(src, "pro_rows", lambda s: [{}])
    monkeypatch.setattr(src, "kuksiwon_rows", lambda: [{}])
    monkeypatch.setattr(src, "training_list_page", lambda p, n: (10, [{"trprId": "T", "trprDegr": "1", "trainstCstId": "1"}])
                        if "crseTracseSe" in p else (100, []))
    monkeypatch.setattr(src, "training_detail", lambda *a: {"base": {"traingMthCd": "M1001"}})


def test_healthcheck_warns_when_kuksiwon_older_than_6_months(monkeypatch):
    _all_ok(monkeypatch)
    res, warn = hc.run_checks(date.fromisoformat(src.KUKSIWON_AS_OF).replace(year=2027))
    assert all(ok for _, ok, _ in res) and "6개월 초과" in warn[0]
    assert hc.run_checks(date.fromisoformat(src.KUKSIWON_AS_OF))[1] == []


def test_healthcheck_uses_newer_announcement_date(monkeypatch):
    _all_ok(monkeypatch)
    later = date.fromisoformat(src.KUKSIWON_AS_OF).replace(year=2027)
    fresh = [{"institution": "kuksiwon", "data_as_of": (later - __import__("datetime").timedelta(days=30)).isoformat()}]
    monkeypatch.setattr(src, "announcements", lambda: fresh)
    res, warn = hc.run_checks(later)
    assert warn == [] and "공고문 기준일" in dict((n, m) for n, _, m in res)["국시원 시험일정 (odcloud)"]
    # 다른 기관 공고문이나 더 오래된 공고문은 판단에 쓰지 않는다
    monkeypatch.setattr(src, "announcements", lambda: [{"institution": "other", "data_as_of": later.isoformat()},
                                                       {"institution": "kuksiwon", "data_as_of": "2020-01-01"}])
    assert "6개월 초과" in hc.run_checks(later)[1][0]


def test_healthcheck_flags_ignored_filter_and_scrubs_keys(monkeypatch):
    _all_ok(monkeypatch)
    monkeypatch.setattr(src, "training_list_page", lambda p, n: (100, [{"trprId": "T", "trprDegr": "1", "trainstCstId": "1"}]))
    monkeypatch.setattr(src, "pro_rows", lambda s: (_ for _ in ()).throw(RuntimeError("url?serviceKey=SECRETVALUE123")))
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", "SECRETVALUE123")
    res, _ = hc.run_checks(date(2026, 11, 7))
    bad = {n: m for n, ok, m in res if not ok}
    assert any("무시" in m for m in bad.values()) and any("***" in m for m in bad.values())
    assert "SECRETVALUE123" not in hc.report(res, [], __import__("datetime").datetime(2026, 11, 7))


def test_upstream_check_needs_key_and_reports(monkeypatch):
    _all_ok(monkeypatch)
    monkeypatch.setenv("SERVER_API_KEY", "test-key")
    c = TestClient(app)
    assert c.get("/health/upstream").status_code == 401
    d = c.get("/health/upstream", headers={"X-API-Key": "test-key"}).json()
    assert d["ok"] is True and len(d["results"]) == 6
    assert "/health/upstream" not in c.get("/openapi.json").text
