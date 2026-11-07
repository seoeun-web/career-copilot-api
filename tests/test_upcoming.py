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
    # year를 넣으면 지금처럼 그 연도만: 2026년은 지난 66회
    assert [i["round"] for i in get(at(2026, 11, 20), name="간호사", year=2026)["items"]] == [66]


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
    d = get(at(2026, 12, 20), name="정보처리기사")
    assert d["status"] == "ok" and {(i["year"], i["round"]) for i in d["items"]} == {(2026, 3)}  # 가장 최근 지난 회차만
    assert "가장 최근 지난 회차" in d["reason"]
    # 1월이라 올해 회차가 하나도 없으면 작년까지 본다
    d = get(at(2027, 1, 5), name="정보처리기사")
    assert {(i["year"], i["round"]) for i in d["items"]} == {(2026, 3)}


def test_year_param_description_for_agent(at):
    p = at(2026, 11, 20).get("/openapi.json").json()["paths"]["/exam/schedule"]["get"]["parameters"]
    assert "연도를 모르면 비워 두면 다가오는 일정이 나옴" in next(x for x in p if x["name"] == "year")["description"]
