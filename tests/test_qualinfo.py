"""자격정보 도구 /exam/qualification (getQualificationInfo): 큐넷 자격정보 원문 → 급수별 응시자격 (네트워크 없음, 실제 응답 fixture)."""
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import qualinfo as Q
from app import sources as src
from app.main import app

H = {"X-API-Key": "test-key"}
FIX = Path(__file__).parent / "fixtures"
c = TestClient(app)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("SERVER_API_KEY", "test-key")
    src._cache.clear()
    quals = __import__("json").loads(src.QUAL_DEFAULT.read_text(encoding="utf-8"))
    monkeypatch.setattr(src, "qualifications", lambda: quals)  # 종목 목록은 저장소 기본값
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(params.get("jmCd"))
        f = FIX / f"qnet_qualinfo_{params['jmCd']}.xml"
        body = f.read_text(encoding="utf-8") if f.exists() else \
            '<?xml version="1.0"?><response><header><resultCode>00</resultCode><resultMsg>OK</resultMsg></header><body><items/></body></response>'
        return httpx.Response(200, text=body, request=httpx.Request("GET", url))
    monkeypatch.setattr(src.httpx, "get", fake_get)
    return calls


def get(**params):
    return c.get("/exam/qualification", headers=H, params=params).json()


def test_grade_split_and_usage_fields():
    r = get(name="청소년지도사 2급")
    assert r["status"] == "ok" and r["data_as_of"] is None and r["fetched_at"]
    assert r["source"].startswith("큐넷 자격정보") and "갱신일 미표시" in r["source"]
    assert "답을 미루지 말고" in r["notice"] and "한 번만" in r["notice"]
    assert "시행계획 공고" in r["next_action"] and "naver_search" in r["next_action"] and "우선 안내" in r["next_action"]
    it = r["items"][0]
    assert it["name"] == "2급 청소년지도사" and it["grade"] == "2급" and it["page_url"].endswith("jmCd=9751")
    g = it["sections"][0]["by_grade"]
    assert list(g) == ["1급", "2급", "3급", "notes"]
    assert g["1급"].startswith("2급 청소년지도사 자격 취득 후")  # 요건 문장의 '2급'을 급수 경계로 잡지 않음
    assert g["2급"].startswith("1. 대학졸업(예정)자") and g["2급"].rstrip().endswith("8년 이상인 사람")
    assert "<" not in str(g) and "&lt;" not in str(g) and "style" not in str(g)
    assert "2005년 12월 31일 이전에 대학 등을 졸업한 자" in g["notes"]


def test_counseling_grades_and_notes():
    g = get(name="청소년상담사 3급")["items"][0]["sections"][0]["by_grade"]
    assert g["3급"].startswith("1. 대학 및 「평생교육법」") and "심리학" in g["3급"]
    assert "청소년" not in g["2급"].split("\n")[0][:4]  # 쪼개진 칸 조각('청소년'·'상담사')은 빠짐
    assert "상담관련 학과 인정" in g["notes"]


def test_series_without_grade_returns_each_grade(env):
    """급수마다 원문이 달라서(1급·2급·3급 따로) 종목마다 조회한다."""
    r = get(name="청소년지도사")
    assert [(i["name"], i["grade"]) for i in r["items"]] == [("1급 청소년지도사", "1급"), ("2급 청소년지도사", "2급"), ("3급 청소년지도사", "3급")]
    assert env == ["9750", "9751", "9752"]
    assert "'청소년지도사 시행계획 공고 응시자격'" in r["next_action"]  # 여러 급수면 물은 이름으로 검색


def test_tech_qualification_without_grade_table(monkeypatch):
    r = get(name="정보처리기사", sections="취득방법")
    sec = r["items"][0]["sections"][0]
    assert sec["title"] == "취득방법" and "모든 학과 응시가능" in sec["text"] and "by_grade" not in sec
    # 종목 원문에 응시자격이 없으면 큐넷 등급별 응시자격으로 답한다 (예전엔 no_result)
    monkeypatch.setattr(Q, "_fetch_fragment", lambda c: None)
    Q._grade_cache.clear()
    r = get(name="정보처리기사")
    assert r["status"] == "fetch_failed" and r["grade_eligibility"]["grade"] == "기사" and "q-net.or.kr" in r["official_url"]


def test_not_qnet_is_no_result_with_search_next_action():
    for name in ("간호사", "토익"):
        r = get(name=name)
        assert r["status"] == "no_result" and "큐넷 종목" in r["reason"] and "naver_search" in r["next_action"]
        assert r["data_as_of"] is None
    assert get(name="  ")["status"] == "invalid_input"


def test_api_error(monkeypatch):
    monkeypatch.setattr(src, "qual_info_rows", lambda jm: (_ for _ in ()).throw(src.ApiError("timeout", "x")))
    r = get(name="청소년지도사 2급")
    assert r["status"] == "api_error" and "타임아웃" in r["reason"] and r["next_action"]


def test_source_order_is_pluggable(monkeypatch):
    """나중에 공고문·법령 출처를 앞에 넣으면 그 결과가 먼저 쓰인다."""
    monkeypatch.setitem(Q.SOURCES, "law", lambda qual, titles: {
        "source": "국가법령정보 (현행 시행령)", "data_as_of": "2027-01-01", "page_url": "https://www.law.go.kr/x",
        "notice": "n", "next_action": "a {name}", "sections": [{"title": "응시자격", "by_grade": None, "text": "법령 원문"}]})
    monkeypatch.setattr(Q, "SOURCE_ORDER", ("law", "qnet"))
    r = get(name="청소년지도사 2급")
    assert r["source"].startswith("국가법령정보") and r["data_as_of"] == "2027-01-01"
    assert r["items"][0]["sections"][0]["text"] == "법령 원문"


def test_grade3_footnotes_with_dashes_go_to_notes():
    g = get(name="청소년지도사 3급")["items"][0]["sections"][0]["by_grade"]
    assert g["3급"].rstrip().endswith("3년 이상인 사람") and g["notes"].startswith("- 청소년활동 등")
