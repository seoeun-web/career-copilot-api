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


def test_qualifications_survive_read_only_disk(monkeypatch, tmp_path):
    """재시작 직후(메모리 캐시 비어 있음) + 디스크 쓰기 불가여도 API 결과로 동작."""
    xml = ("<response><header><resultCode>00</resultCode></header><body><items><item><jmcd>1320</jmcd>"
           "<jmfldnm>정보처리기사</jmfldnm></item></items></body></response>")
    monkeypatch.setattr(src, "_get", lambda url, p: type("R", (), {"text": xml})())
    ro = tmp_path / "ro" / "qualifications.json"  # 상위 폴더가 없어 쓰기 실패(OSError)
    monkeypatch.setattr(src, "QUAL_FILE", ro)
    src._cache.clear()
    try:
        assert src.qualifications()[0]["jmfldnm"] == "정보처리기사"
    finally:
        src._cache.clear()


def test_qualifications_fallback_to_bundled_file_when_api_down(monkeypatch):
    def down(url, p):
        raise src.ApiError("timeout", "x")
    monkeypatch.setattr(src, "_get", down)
    src._cache.clear()
    try:
        assert len(src.qualifications()) == len(json.loads(src.QUAL_FILE.read_text(encoding="utf-8"))) > 500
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
