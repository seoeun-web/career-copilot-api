"""year를 비우면 '다가오는 일정'(오늘부터 config upcoming_months개월)을 연도와 상관없이, 없으면 가장 최근 지난 회차.
큐넷 다음 해 일정은 실제 2026 응답(fixture)의 연도를 1년 뒤로 옮겨 만든다 (실제 2027 일정은 2026-11-07 현재 미등록)."""
import json
from datetime import date, datetime
from pathlib import Path

import pytest
import xmltodict
from fastapi.testclient import TestClient

from app import main
from app import sources as src

FIX = Path(__file__).parent / "fixtures"
H = {"X-API-Key": "k"}
QUALS = json.loads((Path(__file__).parent.parent / "config" / "qualifications.json").read_text(encoding="utf-8"))


def shift(obj, n=1):
    """문자열 안의 2026 → 2027 (날짜·연도·설명 모두). 테스트용 '다음 해' 일정."""
    return json.loads(json.dumps(obj, ensure_ascii=False).replace("2026", str(2026 + n)))


TECH_2026 = json.loads((FIX / "qualExamSchd_2026_T_jmCd1320.json").read_text())["body"]["items"]
_pro = xmltodict.parse((FIX / "proQual_seriesCd_67.xml").read_text())["response"]["body"]["items"]["item"]
PRO_67 = _pro if isinstance(_pro, list) else [_pro]
KUKSIWON = [r for f in sorted(FIX.glob("kuksiwon_20260602_p*.json")) for r in json.loads(f.read_text())["data"]]


@pytest.fixture
def at(monkeypatch):
    """at(2026, 11, 20) → 서버의 '오늘'을 고정하고 외부 API는 fixture로."""
    monkeypatch.setenv("SERVER_API_KEY", "k")
    monkeypatch.setattr(src, "qualifications", lambda: QUALS)
    monkeypatch.setattr(src, "kuksiwon_rows", lambda: KUKSIWON)
    monkeypatch.setattr(src, "tech_rows", lambda y, jm, gb="T": {2026: TECH_2026, 2027: shift(TECH_2026)}.get(y, []))
    monkeypatch.setattr(src, "pro_rows", lambda cd: PRO_67 + shift(PRO_67))

    def set_today(y, m, d):
        class Fixed(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(y, m, d, 10, 0, tzinfo=tz)
        monkeypatch.setattr(main, "datetime", Fixed)
        return TestClient(main.app)
    return set_today


def get(c, **q):
    return c.get("/exam/schedule", params=q, headers=H).json()


def test_horizon_config():
    assert main.UPCOMING_MONTHS == 15
    assert main._horizon(date(2026, 11, 30)) == date(2028, 2, 29)  # 월말 보정 (2028 윤년)


def test_nurse_without_year_in_november_shows_next_january(at):
    d = get(at(2026, 11, 20), name="간호사")
    assert d["status"] == "ok" and d["query"]["year"] is None and d["query"]["range"] == {"start": "2026-11-20", "end": "2028-02-20"}
    assert [(i["round"], i["exam"]["start"], i["source_type"]) for i in d["items"]] == [(67, "2027-01-22", "announcement")]
    assert "다가오는(2026-11-20~2028-02-20)" in d["reason"]
    # year=2026: 그해 66회가 끝났으므로 다음 해 67회도 붙는다
    d = get(at(2026, 11, 20), name="간호사", year=2026)
    assert [i["round"] for i in d["items"]] == [66, 67] and d["query"]["next_year"]["status"] == "included"


def test_info_processing_engineer_at_year_end_includes_next_year_round1(at):
    d = get(at(2026, 12, 20), name="정보처리기사")
    rounds = {(i["year"], i["round"]) for i in d["items"]}
    assert (2027, 1) in rounds and all(y == 2027 for y, _ in rounds)  # 2026년 회차는 12-20에 모두 끝남
    assert all(i["exam"]["end"] >= "2026-12-20" for i in d["items"])


def test_youth_counselor_at_year_end_includes_next_year(at):
    d = get(at(2026, 12, 20), name="청소년상담사 2급")
    assert d["status"] == "ok" and {i["year"] for i in d["items"]} == {2027}
    assert {i["phase"] for i in d["items"]} == {"필기", "면접"}


def test_no_upcoming_shows_latest_past_round_with_reason(at, monkeypatch):
    monkeypatch.setattr(src, "tech_rows", lambda y, jm, gb="T": TECH_2026 if y == 2026 else [])
    monkeypatch.setattr(main, "tech_plan", lambda y: None)  # 시행계획 공고도 없는 상황
    d = get(at(2026, 12, 20), name="정보처리기사")
    # 가장 최근 지난 회차(2026 3회) + 공식 일정이 없어 2026년 기준 2027년 추정
    assert d["status"] == "estimated" and {(i["year"], i["round"]) for i in d["items"] if i["basis"] == "공식"} == {(2026, 3)}
    assert {(i["year"], i["round"]) for i in d["items"] if i["basis"] == "추정"} == {(2027, 1), (2027, 2), (2027, 3)}
    assert "가장 최근 지난 회차" in d["reason"] and d["next_round"] == {"year": 2027, "round": 1, "basis": "추정"}
    # 1월이라 올해 회차가 하나도 없으면 작년까지 본다
    d = get(at(2027, 1, 5), name="정보처리기사")
    assert {(i["year"], i["round"]) for i in d["items"] if i["basis"] == "공식"} == {(2026, 3)}


def test_year_param_description_for_agent(at):
    p = at(2026, 11, 20).get("/openapi.json").json()["paths"]["/exam/schedule"]["get"]["parameters"]
    assert "연도를 모르면 비워 두면 다가오는 일정이 나옴" in next(x for x in p if x["name"] == "year")["description"]


@pytest.mark.parametrize("name", ["정보처리기사", "정보처리산업기사", "전기기사"])
def test_year_2026_all_done_adds_2027_round1_from_qnet_plan(at, monkeypatch, name):
    """공공데이터에 2027년이 아직 없을 때: 큐넷 '2027년도 국가기술자격검정 시행계획 공고'(2026-11-30) 회차 일정을 붙인다."""
    monkeypatch.setattr(src, "tech_rows", lambda y, jm, gb="T": TECH_2026 if y == 2026 else [])
    d = get(at(2026, 12, 7), name=name, year=2026)
    assert d["status"] == "ok" and d["query"]["next_year"] == {"year": 2027, "status": "included", "count": 6}
    r1 = {i["phase"]: i for i in d["items"] if (i["year"], i["round"]) == (2027, 1)}
    assert r1["필기"]["reg_regular"] == {"start": "2027-01-18", "end": "2027-01-21"}
    assert r1["필기"]["exam"] == {"start": "2027-02-12", "end": "2027-03-02"} and r1["필기"]["pass_announce"]["start"] == "2027-03-10"
    assert r1["실기"]["reg_regular"] == {"start": "2027-03-22", "end": "2027-03-25"}
    assert r1["실기"]["pass_announce"] == {"start": "2027-06-04", "end": "2027-06-11"}
    assert r1["필기"]["source_type"] == "tech_plan" and r1["필기"]["data_as_of"] == "2026-11-30"
    assert "시행계획 공고 기준 이 종목은 1·2·3회에만 시행" in r1["필기"]["note"]  # 종목별 시행회 표로 확인
    assert "ARTL_SEQ=5283125" in d["official_url"] and "시행계획 공고" in d["source"]
    assert "2027년 일정 6건도 함께" in d["reason"]


def test_next_year_missing_is_stated(at, monkeypatch):
    monkeypatch.setattr(src, "tech_rows", lambda y, jm, gb="T": TECH_2026 if y == 2026 else [])
    monkeypatch.setattr(main, "tech_plan", lambda y: None)
    d = get(at(2026, 12, 7), name="정보처리기사", year=2026)
    assert d["status"] == "estimated" and d["query"]["next_year"] == {"year": 2027, "status": "not_available"}
    assert d["query"]["estimated_from"] == 2026
    assert "2027년 일정은 아직 공공데이터·공고 데이터에 없습니다" in d["reason"]


def test_api_data_wins_over_plan(at):
    d = get(at(2026, 12, 7), name="정보처리기사", year=2027)  # 공공데이터에 2027년이 있으면 그것만
    assert d["items"] and all(i["source_type"] == "tech" for i in d["items"])


def test_fee_search_only_when_asked(at):
    d = get(at(2026, 11, 20), name="정보처리기사")
    assert "next_action" not in d or "응시료" not in d["next_action"]
    d = get(at(2026, 11, 20), name="정보처리기사", ask_cost="true")
    assert "naver_search" in d["next_action"] and "자격증 발급 수수료" in d["next_action"]


def test_qnet_fee_points_to_the_fee_tab(at):
    # 큐넷 일정에는 응시료가 없다: 기본정보 탭(crf00503)이 아니라 '시험정보' 탭(crf00503s02)을 먼저 읽게 한다
    d = get(at(2026, 11, 20), name="정보처리기사", ask_cost="true")
    assert "https://www.q-net.or.kr/crf005.do?id=crf00503s02&jmCd=1320" in d["next_action"]
    assert "sections=['수수료']" in d["next_action"]
    d = get(at(2026, 11, 20), name="정보처리기사")
    assert "next_action" not in d or "crf00503s02" not in d["next_action"]  # 비용을 안 물으면 붙이지 않는다
