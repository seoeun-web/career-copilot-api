"""외부 API 장애를 mock으로 일으켜 api_error 응답과 재시도를 확인한다."""
import httpx
import pytest
from fastapi.testclient import TestClient

from app import sources as src
from app.main import app

H = {"X-API-Key": "test-key"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SERVER_API_KEY", "test-key")
    src._cache.clear()
    yield TestClient(app)
    src._cache.clear()


def _mock(monkeypatch, handler):
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(url)
        return handler(url)
    monkeypatch.setattr(src.httpx, "get", fake_get)
    return calls


def test_timeout_is_retried_once_then_api_error(client, monkeypatch):
    def h(url):
        raise httpx.ReadTimeout("timeout")
    calls = _mock(monkeypatch, h)
    d = client.get("/exam/schedule", params={"name": "정보처리기사", "year": 2026}, headers=H).json()
    assert d["status"] == "api_error" and "타임아웃" in d["reason"]
    assert calls.count(src.TECH_URL) == 2  # 최초 + 재시도 1회
    assert d["items"] == []


def test_server_error_reported(client, monkeypatch):
    _mock(monkeypatch, lambda url: httpx.Response(503, text="down", request=httpx.Request("GET", url)))
    d = client.get("/exam/schedule", params={"name": "청소년상담사 2급", "year": 2026}, headers=H).json()
    assert d["status"] == "api_error" and "서버 오류" in d["reason"] and "HTTP 503" in d["reason"]


def test_auth_error_in_body_with_http_200(client, monkeypatch):
    xml = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
           "<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"
           "<returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
    _mock(monkeypatch, lambda url: httpx.Response(200, text=xml, request=httpx.Request("GET", url)))
    d = client.get("/exam/schedule", params={"name": "정보처리기사", "year": 2026}, headers=H).json()
    assert d["status"] == "api_error" and "인증 오류" in d["reason"]


def test_missing_server_key_header_rejected(client):
    assert client.get("/exam/schedule", params={"name": "간호사"}).status_code == 401
