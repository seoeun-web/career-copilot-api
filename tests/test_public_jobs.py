"""공공기관 채용공고(잡알리오·재정경제부 15125273): fixture 기반 로직 테스트 + mock 엔드포인트 테스트."""
import json
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as M
from app import public_jobs as PJ
from app import sources as src
from app.main import app

FIX = Path(__file__).parent / "fixtures"
H = {"X-API-Key": "test-key"}
TODAY = date(2026, 11, 14)  # fixture 공고들이 진행 중인 날


def list_fixture():
    return json.loads((FIX / "alio_public_jobs_list.json").read_text(encoding="utf-8"))


def detail_fixture():
    return json.loads((FIX / "alio_public_job_detail.json").read_text(encoding="utf-8"))


class _FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 11, 14, 10, 0, 0, tzinfo=tz)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SERVER_API_KEY", "test-key")
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", "TESTKEY")
    monkeypatch.setattr(M, "datetime", _FixedDateTime)
    src._cache.clear()
    yield TestClient(app)
    src._cache.clear()


def _row(sn, *, title="공고", inst="기관", start="20261113", end="20261130", ongoing="Y",
         rgn="서울", ncs="정보통신", hire="정규직", nope=1):
    return {"recrutPblntSn": sn, "instNm": inst, "recrutPbancTtl": title, "pbancBgngYmd": start,
            "pbancEndYmd": end, "recrutSeNm": "신입", "hireTypeNmLst": hire, "ncsCdNmLst": ncs,
            "workRgnNmLst": rgn, "acbgCondNmLst": "학력무관", "recrutNope": nope, "replmprYn": "N",
            "ongoingYn": ongoing, "srcUrl": f"https://example.com/{sn}", "files": [], "steps": []}


def _json_resp(req, payload, status=200):
    return httpx.Response(status, json=payload, request=req)


def _list_payload(rows, total=None):
    return {"resultCode": 200, "resultMsg": "성공했습니다.",
            "totalCount": len(rows) if total is None else total, "result": rows}


# ---------- 순수 로직: 응답 행 → 항목 ----------
def test_from_row_fixture_307032():
    r = list_fixture()["result"][0]
    i = PJ.from_row(r, TODAY)
    assert i["sn"] == 307032 and i["institution"] == "경북대학교병원"
    assert i["title"].startswith("2026년 의료요원")
    assert (i["start_date"], i["end_date"]) == ("2026-11-13", "2026-11-20")
    assert (i["status"], i["days_left"]) == ("접수 중", 6)
    assert i["recruitment_type"] == "신입" and i["employment_types"] == ["정규직"]
    assert i["job_fields"] == ["보건.의료"] and i["regions"] == ["대구"] and i["education"] == ["학력무관"]
    assert i["headcount"] == 8 and i["replacement"] is False and i["ongoing"] is True
    assert i["source_url"] == "https://www.knuh.kr/content/04information/02_01.asp"
    assert i["detail_url"] == "https://job.alio.go.kr/recruitview.do?idx=307032"


def test_from_row_splits_multi_value_fields():
    rows = {r["recrutPblntSn"]: r for r in list_fixture()["result"]}
    i = PJ.from_row(rows[307027], TODAY)
    assert i["job_fields"] == ["사업관리", "경영.회계.사무", "정보통신", "식품가공", "연구"]
    assert i["education"] == ["학력무관", "고졸", "대졸(2~3년)", "대졸(4년)", "석사", "박사"]
    assert i["employment_types"] == ["비정규직"] and i["headcount"] == 34
    i2 = PJ.from_row(rows[307031], TODAY)
    assert i2["job_fields"] == ["경영.회계.사무", "사회복지.종교"] and i2["regions"] == ["전남광주"]


@pytest.mark.parametrize("start,end,today,expected", [
    ("2026-11-15", "2026-11-30", TODAY, PJ.STATUS_UPCOMING),   # 내일 시작
    ("2026-11-14", "2026-11-14", TODAY, PJ.STATUS_OPEN),       # 오늘 시작·오늘 마감
    ("2026-11-01", "2026-11-13", TODAY, PJ.STATUS_CLOSED),     # 어제 마감
    ("2026-11-01", "2026-11-30", TODAY, PJ.STATUS_OPEN),
    (None, None, TODAY, None),
    (None, "2026-11-20", TODAY, PJ.STATUS_OPEN),
    ("2026-11-20", None, TODAY, PJ.STATUS_UPCOMING),
])
def test_status_of(start, end, today, expected):
    assert PJ.status_of(start, end, today) == expected


def test_days_left_negative_after_close():
    i = PJ.from_row(_row(1, start="20261101", end="20261110"), TODAY)
    assert i["status"] == PJ.STATUS_CLOSED and i["days_left"] == -4


@pytest.mark.parametrize("raw,expected", [("20261113", "2026-11-13"), ("2026-11-13", "2026-11-13"),
                                          (" 20261113 ", "2026-11-13"), ("", None), (None, None), ("0", None),
                                          ("20261340", None), ("2026/11/13", None)])
def test_ymd(raw, expected):
    assert PJ.ymd(raw) == expected


def test_src_url_keeps_only_http_and_yn():
    i = PJ.from_row(_row(1, start="0", end=""), TODAY) | {"source_url": None}
    assert i["start_date"] is None and i["end_date"] is None and i["status"] is None and i["days_left"] is None
    assert PJ._http_url(" www.kohom.or.kr ") is None and PJ._http_url("없음") is None and PJ._http_url(".") is None
    assert PJ._http_url(" https://a.example/x ") == "https://a.example/x"
    assert PJ._http_url("http://a.example") == "http://a.example"
    assert (PJ._yn("Y"), PJ._yn("y"), PJ._yn("N"), PJ._yn(""), PJ._yn(None)) == (True, True, False, None, None)


# ---------- 순수 로직: 필터 ----------
def test_keyword_matches_title_institution_and_ncs():
    items = [PJ.from_row(r, TODAY) for r in list_fixture()["result"]]
    by = lambda kw: [i["sn"] for i in PJ.filter_items(items, keyword=kw)]  # noqa: E731
    assert by("정보통신") == [307027]                 # NCS 직무분야명
    assert by("약사") == [307028]                     # 공고 제목
    assert by("경북대학교병원") == [307032, 307028, 307022]  # 기관명 (307028은 칠곡경북대학교병원 공고지만 instNm은 경북대학교병원)
    assert by("경북 대학교 병원") == [307032, 307028, 307022]  # 공백 무시
    assert by("없는키워드XYZ") == []
    assert [i["sn"] for i in PJ.filter_items(items, keyword="Chonnam")] == []  # 대소문자 무시(영문 없음)


def test_keyword_case_insensitive_english():
    item = PJ.from_row(_row(1, title="ICT Security Engineer"), TODAY)
    assert PJ.matches_keyword(item, "ict security") and PJ.matches_keyword(item, "SECURITY")


def test_region_matches_partial_name():
    items = [PJ.from_row(r, TODAY) for r in list_fixture()["result"]]
    by = lambda rg: [i["sn"] for i in PJ.filter_items(items, region=rg)]  # noqa: E731
    assert by("광주") == [307031, 307023]   # 전남광주도 일치
    assert by("서울") == [307027, 307026]
    assert by("제주") == []


def test_filter_items_combines_keyword_and_region():
    items = [PJ.from_row(r, TODAY) for r in list_fixture()["result"]]
    assert [i["sn"] for i in PJ.filter_items(items, keyword="정보통신", region="서울")] == [307027]
    assert PJ.filter_items(items, keyword="정보통신", region="대구") == []


# ---------- 순수 로직: 상세 ----------
def test_detail_fields_fixture_307032():
    d = PJ.detail_fields(detail_fixture()["result"])
    assert "의사 면허증" in d["qualification"] and "인사규정" in d["disqualification"]
    assert d["preference_condition"] == "없음" and d["preference_detail"] == "없음"
    assert "서류심사" in d["screening_method"] and d["no_attachment_reason"] is None
    assert len(d["files"]) == 3
    f = d["files"][0]
    assert (f["file_no"], f["sort_no"], f["file_type"]) == (3087369, 4, "A")
    assert f["file_name"] == "2026년 의료요원(진료교수(의사)) 28차 초빙(긴급) 공고문.pdf"
    assert f["url"] == "https://opendata.alio.go.kr/recruit/downloadAtchFile?recrutAtchFileNo=3087369"
    assert len(d["steps"]) == 4
    assert (d["steps"][0]["step_no"], d["steps"][0]["sort_no"], d["steps"][0]["title"]) == (1297352, 0, "진료교수")
    assert d["steps"][0]["competition_rate"] is None and d["steps"][1]["competition_rate"] == 0.0
    assert d["steps"][2]["title"] == "진료의사" and d["steps"][3]["max_step_no"] == 1297355
    assert d["steps"][0]["applicants"] is None and d["steps"][0]["reason_date"] is None


def test_detail_fields_unwraps_swagger_shape_and_strings():
    raw = {"aplyQlfcCn": " 자격 ", "prefCn": "", "recrutNope": "5", "decimalDay": "3",
           "files": [{"file": {"recrutAtchFileNo": "11", "sortNo": "1", "atchFileNm": "공고.hwp",
                               "atchFileType": "A", "url": "https://x/1"}}],
           "steps": [{"step": {"recrutStepSn": "21", "sortNo": "0", "recrutPbancTtl": "서류",
                               "recrutNope": "2", "aplyNope": "10", "cmpttRt": "5.0",
                               "rsnOcrnYmd": "20261120", "minStepSn": "21", "maxStepSn": "22"}}]}
    d = PJ.detail_fields(raw)
    assert d["qualification"] == "자격" and d["preference_detail"] is None
    assert d["files"][0]["file_no"] == 11 and d["files"][0]["sort_no"] == 1
    st = d["steps"][0]
    assert (st["step_no"], st["headcount"], st["applicants"], st["competition_rate"]) == (21, 2, 10, 5.0)
    assert st["reason_date"] == "2026-11-20" and (st["min_step_no"], st["max_step_no"]) == (21, 22)


# ---------- sources.py: 응답 코드·게이트웨이 오류·감싼 배열 ----------
def _resp(payload, text=False):
    req = httpx.Request("GET", src.PUBLIC_JOBS_LIST_URL)
    return httpx.Response(200, content=payload if text else json.dumps(payload).encode(), request=req)


def test_public_jobs_json_accepts_0_00_3_200():
    for code in (0, "00", 3, "200"):
        assert src._public_jobs_json(_resp({"resultCode": code, "result": []}))["resultCode"] == code


def test_public_jobs_json_auth_error_code_and_gateway_xml():
    with pytest.raises(src.ApiError) as e:
        src._public_jobs_json(_resp({"resultCode": 30, "resultMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}))
    assert e.value.kind == "auth"
    xml = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
           "<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"
           "<returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
    with pytest.raises(src.ApiError) as e2:
        src._public_jobs_json(_resp(xml.encode("utf-8"), text=True))
    assert e2.value.kind == "auth" and "30" in e2.value.detail


def test_public_jobs_json_non_json_and_server_code():
    with pytest.raises(src.ApiError) as e:
        src._public_jobs_json(_resp(b"<html>oops</html>", text=True))
    assert e.value.kind == "bad_response"
    with pytest.raises(src.ApiError) as e2:
        src._public_jobs_json(_resp({"resultCode": 6, "resultMsg": "서버 에러"}))
    assert e2.value.kind == "server"


def test_public_jobs_rows_unwraps_item():
    assert src._public_jobs_rows([{"item": {"recrutPblntSn": 1}}, {"recrutPblntSn": 2}, "x"]) == [
        {"recrutPblntSn": 1}, {"recrutPblntSn": 2}]
    assert src._public_jobs_rows("") == [] and src._public_jobs_rows(None) == []


# ---------- 엔드포인트: 목록 ----------
def _mock_api(monkeypatch, list_handler=None, detail_handler=None, calls=None):
    def fake_get(url, params=None, timeout=None):
        req = httpx.Request("GET", url, params=params or {})
        if calls is not None:
            calls.append((url, dict(params or {})))
        if url == src.PUBLIC_JOBS_LIST_URL:
            return list_handler(params, req) if list_handler else _json_resp(req, list_fixture())
        if url == src.PUBLIC_JOBS_DETAIL_URL:
            return detail_handler(params, req) if detail_handler else _json_resp(req, detail_fixture())
        raise AssertionError(url)
    monkeypatch.setattr(src.httpx, "get", fake_get)


def test_list_default_uses_ongoing_and_returns_fixture(client, monkeypatch):
    calls = []
    _mock_api(monkeypatch, calls=calls)
    d = client.get("/jobs/public", headers=H).json()
    assert d["status"] == "ok" and len(d["items"]) == 10 and d["truncated"] is False and d["total_count"] == 10
    assert d["data_as_of"] == "2026-11-14" and d["official_url"] == "https://job.alio.go.kr"
    assert "재정경제부" in d["source"] and "15125273" in d["source"]
    assert d["query"]["ongoing_only"] is True and d["query"]["keyword"] is None and d["query"]["limit"] == 20
    i = d["items"][0]
    assert (i["sn"], i["status"], i["days_left"], i["detail_url"]) == (
        307032, "접수 중", 6, "https://job.alio.go.kr/recruitview.do?idx=307032")
    assert "detail_url" in d["reason"] and "[공고명](detail_url)" in d["reason"]
    assert "오늘(KST) 기준" in d["reason"]
    url, params = calls[0]
    assert url == "https://apis.data.go.kr/1051000/recruitment/list"
    assert params["ongoingYn"] == "Y" and params["resultType"] == "json"
    assert params["pageNo"] == 1 and params["numOfRows"] == 100 and params["serviceKey"] == "TESTKEY"
    assert "pbancBgngYmd" not in params and "pbancEndYmd" not in params


def test_list_keyword_and_region_filter(client, monkeypatch):
    _mock_api(monkeypatch)
    d = client.get("/jobs/public", params={"keyword": "정보통신", "region": "서울"}, headers=H).json()
    assert d["status"] == "ok" and [i["sn"] for i in d["items"]] == [307027]
    assert d["truncated"] is False and "전체 10건 모두 확인" in d["reason"]
    assert "키워드 '정보통신'" in d["reason"] and "지역 '서울'" in d["reason"]
    d2 = client.get("/jobs/public", params={"region": "광주"}, headers=H).json()
    assert [i["sn"] for i in d2["items"]] == [307031, 307023]


def test_list_date_range_and_ongoing_false_params(client, monkeypatch):
    calls = []
    _mock_api(monkeypatch, calls=calls)
    d = client.get("/jobs/public", params={"start_from": "2026-11-01", "start_to": "2026-11-30",
                                           "ongoing_only": "false"}, headers=H).json()
    assert d["status"] == "ok"
    params = calls[0][1]
    assert params["pbancBgngYmd"] == "2026-11-01" and params["pbancEndYmd"] == "2026-11-30"
    assert "ongoingYn" not in params and d["query"]["ongoing_only"] is False
    assert "마감된 공고 포함 전체" in d["reason"] and "공고 시작일 2026-11-01~2026-11-30" in d["reason"]


@pytest.mark.parametrize("params,msg", [
    ({"limit": 0}, "limit"), ({"limit": 51}, "limit"),
    ({"start_from": "2026-11-30", "start_to": "2026-11-01"}, "늦습니다"),
    ({"start_from": "2026/11/01"}, "YYYY-MM-DD"),
])
def test_list_invalid_input(client, params, msg):
    d = client.get("/jobs/public", params=params, headers=H).json()
    assert d["status"] == "invalid_input" and msg in d["reason"] and d["items"] == []


def test_list_api_error_auth(client, monkeypatch):
    _mock_api(monkeypatch, list_handler=lambda p, req: _json_resp(
        req, {"resultCode": 30, "resultMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR"}))
    d = client.get("/jobs/public", headers=H).json()
    assert d["status"] == "api_error" and "인증 오류" in d["reason"] and d["items"] == []
    assert d["source"] is None and d["data_as_of"] is None


def test_list_gateway_xml_error(client, monkeypatch):
    xml = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
           "<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"
           "<returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>").encode()
    _mock_api(monkeypatch, list_handler=lambda p, req: httpx.Response(200, content=xml, request=req))
    d = client.get("/jobs/public", headers=H).json()
    assert d["status"] == "api_error" and "인증 오류" in d["reason"]


def test_list_timeout_is_api_error(client, monkeypatch):
    def boom(p, req):
        raise httpx.ReadTimeout("timeout")
    _mock_api(monkeypatch, list_handler=boom)
    d = client.get("/jobs/public", headers=H).json()
    assert d["status"] == "api_error" and "타임아웃" in d["reason"]


def test_list_total_zero_is_no_result(client, monkeypatch):
    _mock_api(monkeypatch, list_handler=lambda p, req: _json_resp(req, _list_payload([], total=0)))
    d = client.get("/jobs/public", params={"keyword": "없음"}, headers=H).json()
    assert d["status"] == "no_result" and d["total_count"] == 0 and d["items"] == []
    assert "API 전체 0건" in d["reason"]


def test_list_keyword_no_match_scans_all_pages(client, monkeypatch):
    pages = {1: [_row(n) for n in range(100, 0, -1)], 2: [_row(n) for n in range(150, 100, -1)]}
    seen = []

    def handler(p, req):
        seen.append(p["pageNo"])
        return _json_resp(req, _list_payload(pages[p["pageNo"]], total=150))
    _mock_api(monkeypatch, list_handler=handler)
    d = client.get("/jobs/public", params={"keyword": "없는키워드"}, headers=H).json()
    assert seen == [1, 2] and d["status"] == "no_result"
    assert "API 후보 150건 전체 150건 확인함 중 조건에 맞는 공고가 없습니다" in d["reason"]
    assert d["truncated"] is False


def test_list_keyword_finds_match_on_second_page(client, monkeypatch):
    p1 = [_row(n, title="일반 공고") for n in range(200, 100, -1)]
    p2 = [_row(99, title="데이터 분석 전문가 채용")] + [_row(n, title="일반 공고") for n in range(98, 49, -1)]

    def handler(p, req):
        return _json_resp(req, _list_payload(p1 if p["pageNo"] == 1 else p2, total=150))
    _mock_api(monkeypatch, list_handler=handler)
    d = client.get("/jobs/public", params={"keyword": "데이터 분석"}, headers=H).json()
    assert d["status"] == "ok" and [i["sn"] for i in d["items"]] == [99]
    assert "전체 150건 모두 확인해 조건에 맞는 1건 중 1건" in d["reason"] and d["truncated"] is False


def test_list_truncated_when_limit_reached_before_end(client, monkeypatch):
    rows = [_row(n, title="데이터 공고") for n in range(300, 200, -1)]  # 100건 모두 키워드 일치
    seen = []

    def handler(p, req):
        seen.append(p["pageNo"])
        return _json_resp(req, _list_payload(rows, total=300))
    _mock_api(monkeypatch, list_handler=handler)
    d = client.get("/jobs/public", params={"keyword": "데이터", "limit": 2}, headers=H).json()
    assert d["status"] == "ok" and len(d["items"]) == 2 and d["truncated"] is True
    assert seen == [1]  # limit을 채워 다음 페이지는 부르지 않음
    assert "전체 300건 중 100건만 확인해 조건에 맞는 100건 중 2건" in d["reason"]
    assert "truncated=true" in d["reason"]


def test_list_unfiltered_does_not_mark_truncated(client, monkeypatch):
    rows = [_row(n) for n in range(300, 200, -1)]
    _mock_api(monkeypatch, list_handler=lambda p, req: _json_resp(req, _list_payload(rows, total=547)))
    d = client.get("/jobs/public", params={"limit": 5}, headers=H).json()
    assert d["status"] == "ok" and len(d["items"]) == 5 and d["truncated"] is False and d["total_count"] == 547
    assert "전체 547건 중 API 순서(최신 공고 번호 순)로 5건" in d["reason"]


def test_list_page_cap_marks_truncated_and_no_result(client, monkeypatch):
    monkeypatch.setattr(M, "PJ_MAX_PAGES", 1)
    rows = [_row(n, title="일반 공고") for n in range(500, 400, -1)]
    seen = []

    def handler(p, req):
        seen.append(p["pageNo"])
        return _json_resp(req, _list_payload(rows, total=547))
    _mock_api(monkeypatch, list_handler=handler)
    d = client.get("/jobs/public", params={"keyword": "없는키워드"}, headers=H).json()
    assert seen == [1] and d["status"] == "no_result" and d["truncated"] is True
    assert "전체 547건 중 100건만 확인함" in d["reason"]


def test_list_unwraps_swagger_item_shape(client, monkeypatch):
    payload = _list_payload([{"item": _row(7)}])
    _mock_api(monkeypatch, list_handler=lambda p, req: _json_resp(req, payload))
    d = client.get("/jobs/public", headers=H).json()
    assert d["status"] == "ok" and [i["sn"] for i in d["items"]] == [7]


# ---------- 엔드포인트: 상세 ----------
def test_detail_fixture(client, monkeypatch):
    calls = []
    _mock_api(monkeypatch, calls=calls)
    d = client.get("/jobs/public/307032", headers=H).json()
    assert d["status"] == "ok" and d["query"] == {"sn": 307032}
    it = d["item"]
    assert (it["sn"], it["institution"], it["status"], it["days_left"]) == (307032, "경북대학교병원", "접수 중", 6)
    assert "의사 면허증" in it["qualification"] and it["preference_detail"] == "없음"
    assert len(it["files"]) == 3 and len(it["steps"]) == 4
    assert it["detail_url"] == "https://job.alio.go.kr/recruitview.do?idx=307032"
    assert "공고문 확인" in d["reason"] and "원문" in d["reason"]
    url, params = calls[0]
    assert url == "https://apis.data.go.kr/1051000/recruitment/detail"
    assert params["sn"] == 307032 and params["resultType"] == "json" and params["serviceKey"] == "TESTKEY"


def test_detail_not_found(client, monkeypatch):
    _mock_api(monkeypatch, detail_handler=lambda p, req: _json_resp(
        req, {"resultCode": 3, "resultMsg": "데이터 없음"}))
    d = client.get("/jobs/public/999999999", headers=H).json()
    assert d["status"] == "not_found" and d["item"] is None and "999999999" in d["reason"]


def test_detail_api_error(client, monkeypatch):
    _mock_api(monkeypatch, detail_handler=lambda p, req: httpx.Response(500, request=req))
    d = client.get("/jobs/public/307032", headers=H).json()
    assert d["status"] == "api_error" and "서버 오류" in d["reason"] and d["item"] is None


@pytest.mark.parametrize("sn", [0, -5])
def test_detail_invalid_sn(client, sn):
    d = client.get(f"/jobs/public/{sn}", headers=H).json()
    assert d["status"] == "invalid_input" and d["item"] is None


def test_detail_unwraps_swagger_shape(client, monkeypatch):
    body = detail_fixture()
    r = body["result"]
    wrapped = {**body, "result": {"item": {**r, "files": [{"file": f} for f in r["files"]],
                                           "steps": [{"step": s} for s in r["steps"]]}}}
    _mock_api(monkeypatch, detail_handler=lambda p, req: _json_resp(req, wrapped))
    d = client.get("/jobs/public/307032", headers=H).json()
    assert d["status"] == "ok" and len(d["item"]["files"]) == 3 and len(d["item"]["steps"]) == 4
    assert d["item"]["files"][0]["file_name"].endswith(".pdf")


# ---------- 인증·OpenAPI ----------
def test_endpoints_need_api_key(client):
    assert client.get("/jobs/public").status_code == 401
    assert client.get("/jobs/public/307032").status_code == 401


def test_openapi_lists_public_job_operations(client):
    spec = client.get("/openapi.json").json()
    assert spec["paths"]["/jobs/public"]["get"]["operationId"] == "searchPublicJobs"
    assert spec["paths"]["/jobs/public/{sn}"]["get"]["operationId"] == "getPublicJobDetail"
    params = {p["name"] for p in spec["paths"]["/jobs/public"]["get"]["parameters"]}
    assert {"keyword", "region", "start_from", "start_to", "ongoing_only", "limit"} <= params
