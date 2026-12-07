"""훈련과정: fixture 기반 계산 테스트 + mock으로 상세 실패/목록 오류/대면 필터 확인."""
import json
import logging
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
import xmltodict
from fastapi.testclient import TestClient

from app import sources as src
from app import training as T
from app.main import METHODS, REGIONS, app

FIX = Path(__file__).parent / "fixtures"
H = {"X-API-Key": "test-key"}


def list_rows(name="work24_probe_combined.xml"):
    return src._as_list(xmltodict.parse((FIX / name).read_text())["HRDNet"]["srchList"]["scn_list"])


def detail_fixture():
    root = xmltodict.parse((FIX / "work24_detail_AIG20260000544251_6.xml").read_text())["HRDNet"]
    return {"base": root["inst_base_info"], "detail": root["inst_detail_info"]}


# ---- 지역 ----
@pytest.mark.parametrize("name,code", [("서울", "11"), ("서울특별시", "11"), ("광주", "12"), ("전라남도", "12"),
                                       ("전남광주통합특별시", "12"), ("강원특별자치도", "51"), ("전북특별자치도", "52"),
                                       (" 경 기 ", "41")])
def test_region_aliases(name, code):
    assert T.region_code(name, REGIONS)["code"] == code


def test_region_unknown_and_gwangju_note():
    assert T.region_code("강남구", REGIONS) is None
    assert "함께 조회" in T.region_code("광주", REGIONS)["note"]


# ---- 목록 행 계산 ----
def test_seats_and_duration_from_fixture():
    items = [T.from_list_row(r) for r in list_rows()]
    for i, r in zip(items, list_rows()):
        assert i["seats_left_estimate"] == int(r["yardMan"]) - int(r["regCourseMan"])
        assert i["confirmed_count"] == int(r["regCourseMan"]) and T.SEATS_NOTE in i["note"]
        assert i["duration_days"] == (date.fromisoformat(r["traEndDate"]) - date.fromisoformat(r["traStartDate"])).days + 1
    assert items[0]["delivery"] == T.UNKNOWN  # 상세 전에는 확인 불가


def test_filters_report_stages():
    rows = [
        {"traStartDate": "2026-11-05", "traEndDate": "2026-12-05", "yardMan": "20", "regCourseMan": "0"},   # 지난 개강
        {"traStartDate": "2026-11-10", "traEndDate": "2027-03-10", "yardMan": "20", "regCourseMan": "0"},   # 4개월
        {"traStartDate": "2026-11-10", "traEndDate": "2026-12-01", "yardMan": "20", "regCourseMan": "20"},  # 만석
        {"traStartDate": "2026-11-10", "traEndDate": "2026-12-01", "yardMan": "20", "regCourseMan": "19"},  # 통과
    ]
    kept, stages = T.apply_filters([T.from_list_row(r) for r in rows], today=date(2026, 11, 6), start_from=None,
                                   start_to=None, max_months=3, only_open=True, only_seats_left=True)
    assert len(kept) == 1 and kept[0]["seats_left_estimate"] == 1
    assert [n for _, n in stages] == [4, 3, 2, 1]


# ---- 상세 병합 ----
def test_merge_detail_fixture_m1001_is_offline():
    i = T.merge_detail(T.from_list_row(list_rows()[0]), detail_fixture(), METHODS)
    assert (i["delivery"], i["training_method_code"]) == ("대면", "M1001")
    assert (i["self_pay"], i["total_hours"], i["total_days"]) == (186190, 78, 26)
    assert i["homepage"] == "guwol.greenart.co.kr"  # 원본 그대로
    assert i["address_detail"].startswith("인천광역시 남동구")


def test_merge_detail_unknown_code_logged(caplog):
    d = detail_fixture()
    d["base"] = {**d["base"], "traingMthCd": "M2010"}
    with caplog.at_level(logging.WARNING, logger="training"):
        i = T.merge_detail(T.from_list_row(list_rows()[0]), d, METHODS)
    assert i["delivery"] == T.UNKNOWN and "M2010" in i["note"]
    assert "M2010" in caplog.text and "@" not in caplog.text  # 연락처는 로그에 남기지 않음
    assert T.SEATS_NOTE in i["note"]  # 기존 안내를 덮어쓰지 않고 이어 붙임


def test_merge_detail_observed_code_note():
    d = detail_fixture()
    d["base"] = {**d["base"], "traingMthCd": "M2005"}
    i = T.merge_detail(T.from_list_row(list_rows()[0]), d, METHODS)
    assert i["delivery"] == "원격" and "관찰 기반" in i["note"]


def test_sort_order():
    mk = lambda d, s: {"delivery": d, "start_date": s, "seats_left_estimate": 1}
    out = T.sort_items([mk("원격", "2026-11-07"), mk("확인 불가", "2026-11-07"), mk("혼합", "2026-11-08"),
                        mk("대면", "2026-11-09"), mk("대면", "2026-11-08")], ["대면", "혼합", "확인 불가", "원격"])
    assert [(i["delivery"], i["start_date"]) for i in out] == [
        ("대면", "2026-11-08"), ("대면", "2026-11-09"), ("혼합", "2026-11-08"), ("확인 불가", "2026-11-07"), ("원격", "2026-11-07")]


# ---- 엔드포인트 (mock) ----
@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SERVER_API_KEY", "test-key")
    src._cache.clear()
    yield TestClient(app)
    src._cache.clear()


def _list_xml(n):
    start = (date.today() + timedelta(days=5)).isoformat()
    end = (date.today() + timedelta(days=35)).isoformat()
    rows = "".join(
        f"<scn_list><address>서울 강남구</address><title>과정{i}</title><subTitle>기관</subTitle>"
        f"<traStartDate>{start}</traStartDate><traEndDate>{end}</traEndDate><yardMan>20</yardMan>"
        f"<regCourseMan>1</regCourseMan><trainTarget>국민내일배움카드(일반)</trainTarget><trprId>T{i}</trprId>"
        f"<trprDegr>1</trprDegr><trainstCstId>500</trainstCstId><titleLink>https://example.com/{i}</titleLink></scn_list>"
        for i in range(n))
    return f"<HRDNet><pageNum>1</pageNum><pageSize>100</pageSize><scn_cnt>{n}</scn_cnt><srchList>{rows}</srchList></HRDNet>"


def _detail_xml(code):
    return (f"<HRDNet><inst_base_info><trprId>T</trprId><traingMthCd>{code}</traingMthCd><trtm>10</trtm></inst_base_info>"
            "<inst_detail_info><tgcrGnrlTrneOwepAllt>1000</tgcrGnrlTrneOwepAllt></inst_detail_info></HRDNet>")


UNFILTERED = "<HRDNet><scn_cnt>999999</scn_cnt><srchList/></HRDNet>"  # 유형 필터 없는 전체 건수 (안전장치 비교용)


def _list_resp(params, req, text):
    return httpx.Response(200, text=text if "crseTracseSe" in params else UNFILTERED, request=req)


def _mock(monkeypatch, detail_handler, list_text=None):
    def fake_get(url, params=None, timeout=None):
        req = httpx.Request("GET", url)
        if url == src.WORK24_LIST_URL:
            text = list_text(params) if callable(list_text) else list_text
            return _list_resp(params, req, text or _list_xml(3))
        return detail_handler(params, req)
    monkeypatch.setattr(src.httpx, "get", fake_get)


def test_detail_timeout_keeps_course_as_unknown(client, monkeypatch):
    def h(params, req):
        if params["srchTrprId"] == "T1":
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, text=_detail_xml("M1001"), request=req)
    _mock(monkeypatch, h)
    d = client.get("/training/search", params={"region": "서울"}, headers=H).json()
    assert d["status"] == "ok" and len(d["items"]) == 3
    unknown = [i for i in d["items"] if i["delivery"] == "확인 불가"]
    assert len(unknown) == 1 and "타임아웃" in unknown[0]["note"]
    assert d["items"][-1]["delivery"] == "확인 불가"  # 대면 뒤로 정렬
    assert "상세 조회 실패 1건" in d["reason"]
    assert all(i["detail_url"].startswith("https://") for i in d["items"])
    assert "[과정명](detail_url) 링크로 붙일 것" in d["reason"]  # 답변에 고용24 과정 링크를 붙이라는 안내


def test_offline_only_drops_remote_and_mixed(client, monkeypatch):
    codes = {"T0": "M1005", "T1": "M1010", "T2": "M1001"}
    _mock(monkeypatch, lambda p, req: httpx.Response(200, text=_detail_xml(codes[p["srchTrprId"]]), request=req))
    d = client.get("/training/search", params={"offline_only": "true"}, headers=H).json()
    assert [i["delivery"] for i in d["items"]] == ["대면"]
    assert "원격 1건, 혼합 1건 제외" in d["reason"]


def test_list_auth_error_is_api_error(client, monkeypatch):
    _mock(monkeypatch, None, list_text="<GO24><error>신청하신 OpenApi 서비스가 존재하지 않습니다</error></GO24>")
    d = client.get("/training/search", headers=H).json()
    assert d["status"] == "api_error" and "인증 오류" in d["reason"]


def test_no_result_names_the_blocking_filter(client, monkeypatch):
    full = _list_xml(2).replace("<regCourseMan>1</regCourseMan>", "<regCourseMan>20</regCourseMan>")
    _mock(monkeypatch, None, list_text=full)
    d = client.get("/training/search", headers=H).json()
    assert d["status"] == "no_result" and "'잔여석 있음' 조건에서 모두 제외" in d["reason"]


def test_invalid_region(client):
    d = client.get("/training/search", params={"region": "강남구"}, headers=H).json()
    assert d["status"] == "invalid_input" and "전남광주" in d["reason"]


def test_default_types_sent_as_comma_list(client, monkeypatch):
    sent = []

    def fake_get(url, params=None, timeout=None):
        sent.append(params)
        req = httpx.Request("GET", url)
        if url == src.WORK24_LIST_URL:
            return _list_resp(params, req, _list_xml(1))
        return httpx.Response(200, text=_detail_xml("M1001"), request=req)
    monkeypatch.setattr(src.httpx, "get", fake_get)
    client.get("/training/search", headers=H)
    assert sent[0]["crseTracseSe"] == "C0061,C0054"


def test_truncated_when_scope_too_wide(client, monkeypatch):
    many = _list_xml(100).replace("<scn_cnt>100</scn_cnt>", "<scn_cnt>5000</scn_cnt>")
    _mock(monkeypatch, lambda p, req: httpx.Response(200, text=_detail_xml("M1001"), request=req), list_text=many)
    d = client.get("/training/search", headers=H).json()
    assert d["status"] == "ok" and d["truncated"] is True
    assert "검색 범위가 넓어 개강일이 이른 100건만 확인함" in d["reason"]


def test_not_truncated_when_all_scanned(client, monkeypatch):
    _mock(monkeypatch, lambda p, req: httpx.Response(200, text=_detail_xml("M1001"), request=req))
    assert client.get("/training/search", headers=H).json()["truncated"] is False


def test_course_starting_today_is_not_open():
    today = date(2026, 11, 6)
    rows = [{"traStartDate": "2026-11-06", "traEndDate": "2026-12-06", "yardMan": "20", "regCourseMan": "0"},
            {"traStartDate": "2026-11-07", "traEndDate": "2026-12-06", "yardMan": "20", "regCourseMan": "0"}]
    kept, _ = T.apply_filters([T.from_list_row(r) for r in rows], today=today, start_from=None, start_to=None,
                              max_months=None, only_open=True, only_seats_left=False)
    assert [i["start_date"] for i in kept] == ["2026-11-07"]


# ---- 훈련유형 허용 목록 / 필터 무시 안전장치 ----
def test_unknown_type_in_request_rejected(client):
    d = client.get("/training/search", params={"training_types": "C0061,C0999"}, headers=H).json()
    assert d["status"] == "invalid_input" and "C0999" in d["reason"] and "C0104" in d["reason"]


def test_request_types_sent(client, monkeypatch):
    sent = []
    _mock(monkeypatch, lambda p, req: httpx.Response(200, text=_detail_xml("M1001"), request=req),
          list_text=lambda p: sent.append(p.get("crseTracseSe")) or _list_xml(1))
    assert client.get("/training/search", params={"training_types": "C0104, C0105"}, headers=H).json()["status"] == "ok"
    assert set(sent) - {None} == {"C0104,C0105"}


def test_unknown_type_in_config_rejected(client, monkeypatch):
    import app.main as M
    monkeypatch.setitem(M.TRAINING_TYPES, "default", ["C0061", "C0200"])
    d = client.get("/training/search", headers=H).json()
    assert d["status"] == "invalid_input" and "config" in d["reason"] and "C0200" in d["reason"]


def test_ignored_type_filter_is_api_error(client, monkeypatch, caplog):
    def fake_get(url, params=None, timeout=None):  # 유형을 넣어도 안 넣어도 같은 건수 = 필터 무시
        return httpx.Response(200, text=_list_xml(3).replace("<scn_cnt>3</scn_cnt>", "<scn_cnt>111845</scn_cnt>"),
                              request=httpx.Request("GET", url))
    monkeypatch.setattr(src.httpx, "get", fake_get)
    with caplog.at_level(logging.ERROR, logger="training"):
        d = client.get("/training/search", headers=H).json()
    assert d["status"] == "api_error" and "무시" in d["reason"] and d["items"] == []
    assert "filter ignored" in caplog.text and "C0061,C0054" in caplog.text


# ---- 중복 제거 (C0054+C0104 실제 응답, 서울·'웹', 2026-11-07 조회) ----
def _keys(name):
    return [(r["trprId"], r["trprDegr"]) for r in list_rows(name)]


def test_c0054_c0104_real_overlap_is_zero():
    a, b = _keys("work24_dedupe_C0054_p1.xml"), _keys("work24_dedupe_C0104_p1.xml")
    both = _keys("work24_dedupe_C0054+C0104_p1.xml") + _keys("work24_dedupe_C0054+C0104_p2.xml")
    assert (len(a), len(b), len(both)) == (51, 57, 108)
    assert set(a) & set(b) == set() and len(set(both)) == len(both)  # 실제 중복 0건
    assert set(both) == set(a) | set(b)  # 쉼표 결합 = 두 유형 합집합


def test_endpoint_counts_real_combined_pages(client, monkeypatch):
    import app.main as M
    monkeypatch.setitem(M.RULES, "training_detail_max", 1000)  # 첫 페이지에서 멈추지 않고 두 페이지 모두 읽게
    pages = {1: "work24_dedupe_C0054+C0104_p1.xml", 2: "work24_dedupe_C0054+C0104_p2.xml"}
    _mock(monkeypatch, lambda p, req: httpx.Response(200, text=_detail_xml("M1001"), request=req),
          list_text=lambda p: (FIX / pages[p["pageNum"]]).read_text())
    d = client.get("/training/search", params={"training_types": "C0054,C0104", "only_seats_left": "false",
                                               "only_open": "false", "start_from": "2026-11-01", "start_to": "2027-03-01"},
                   headers=H).json()
    assert "목록 조회 108건" in d["reason"]


def test_endpoint_drops_duplicate_rows_across_pages(client, monkeypatch):
    p1 = _list_xml(100).replace("<scn_cnt>100</scn_cnt>", "<scn_cnt>150</scn_cnt>") \
        .replace("<regCourseMan>1</regCourseMan>", "<regCourseMan>20</regCourseMan>")  # 만석이라 다음 페이지로 넘어감
    p2 = _list_xml(130).replace("<scn_cnt>130</scn_cnt>", "<scn_cnt>150</scn_cnt>")
    p2 = p2[:p2.index("<scn_list>")] + p2[p2.index("<scn_list><address>서울 강남구</address><title>과정80<"):]  # T80~T129, 20건 중복
    _mock(monkeypatch, lambda p, req: httpx.Response(200, text=_detail_xml("M1001"), request=req),
          list_text=lambda p: p1 if p["pageNum"] == 1 else p2)
    d = client.get("/training/search", headers=H).json()
    assert "목록 조회 130건" in d["reason"]  # 100 + 50 - 중복 20
