"""NCS 조회: 네트워크 없이 오퍼레이션 응답을 흉내 낸다."""
import pytest

from app import main as M
from app import ncs as N
from app import sources as src

CD = [{"ncsLclasCd": "20", "ncsLclasCdNm": "정보통신", "ncsMclasCd": "01", "ncsMclasCdNm": "정보기술", "ncsSclasCd": "02",
       "ncsSclasCdNm": "정보기술개발", "ncsSubdCd": s, "ncsSubdCdNm": n}
      for s, n in [("01", "SW아키텍처"), ("02", "응용SW엔지니어링"), ("03", "임베디드SW엔지니어링"), ("04", "DB엔지니어링"), ("05", "NW엔지니어링")]]
CD += [{"ncsLclasCd": "02", "ncsLclasCdNm": "경영·회계·사무", "ncsMclasCd": "03", "ncsMclasCdNm": "재무·회계", "ncsSclasCd": "02",
        "ncsSclasCdNm": "회계", "ncsSubdCd": "01", "ncsSubdCdNm": "회계·감사"}]
CALLS = []


def fake(op, **p):
    CALLS.append(op)
    if op == "ncsCdInfo":
        return CD
    if op == "ncsDutyInfo":
        return [{"dutyNm": "응용SW엔지니어링", "dutyDef": "소프트웨어를 설계·구현하는 일"}] if p["dutyCd"] == "20010202" else []
    if op == "ncsCompeUnitInfo":
        return [{"compUnitCd": "05", "compUnitName": "05.데이터 입출력 구현", "compUnitLevel": 5, "compUnitDef": "b"},
                {"compUnitCd": "01", "compUnitName": "01.요구사항 확인", "compUnitLevel": 5, "compUnitDef": "a"}]
    if op == "ncsCompeUnitFactrInfo":
        return [{"compUnitCd": "01", "compUnitFactrNo": 2, "compUnitFactrName": "2.요구사항 확인하기"},
                {"compUnitCd": "01", "compUnitFactrNo": 1, "compUnitFactrName": "1.현행 시스템 분석하기"}]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    N._cache.clear(); CALLS.clear()
    monkeypatch.setattr(N, "_call", fake)


def test_exact_name_returns_definition_and_sorted_units():
    r = M._ncs_info("응용 SW엔지니어링")
    assert r.status == "ok" and len(r.duties) == 1
    d = r.duties[0]
    assert d.duty_cd == "20010202" and d.definition and d.path.endswith("응용SW엔지니어링")
    assert [u.name for u in d.units] == ["요구사항 확인", "데이터 입출력 구현"] and d.units[0].elements is None
    assert r.source and "ncs.go.kr" in r.official_url


def test_elements_in_order():
    d = M._ncs_info("응용SW엔지니어링", with_elements=True).duties[0]
    assert d.units[0].elements == ["현행 시스템 분석하기", "요구사항 확인하기"] and d.units[1].elements == []


def test_partial_name_many_is_ambiguous_without_detail_calls():
    r = M._ncs_info("엔지니어링")  # 4개
    assert r.status == "ambiguous" and len(r.candidates) == 4 and not r.duties and "duty_cd" in r.next_action
    assert "ncsDutyInfo" not in CALLS


def test_partial_and_path_match():
    assert M._ncs_info("회계").status == "no_result"  # 분류엔 있으나 직무정보가 비면 no_result (가짜 응답에 회계·감사 상세 없음)
    assert N.find_duties("회계")[0]["name"] == "회계·감사"
    assert {d["name"] for d in N.find_duties("정보기술개발")} >= {"SW아키텍처"}  # 분류 경로로도 찾음


def test_inputs_and_no_result():
    assert M._ncs_info("").status == "invalid_input"
    assert M._ncs_info("", duty_cd="12ab").status == "invalid_input"
    r = M._ncs_info("없는직무")
    assert r.status == "no_result" and r.next_action
    assert M._ncs_info("", duty_cd="20010202").duties[0].name == "응용SW엔지니어링"


def test_classification_cached():
    N.find_duties("회계"); N.find_duties("응용SW엔지니어링")
    assert CALLS.count("ncsCdInfo") == 1


def test_api_error(monkeypatch):
    monkeypatch.setattr(N, "_call", lambda op, **p: (_ for _ in ()).throw(src.ApiError("timeout", "x")))
    r = M._ncs_info("응용SW엔지니어링")
    assert r.status == "api_error" and r.next_action


def test_in_openapi():
    from fastapi.testclient import TestClient
    spec = TestClient(M.app).get("/openapi.json").json()
    assert spec["paths"]["/ncs"]["get"]["operationId"] == "getNcsInfo"
