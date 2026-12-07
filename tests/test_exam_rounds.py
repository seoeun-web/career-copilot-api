"""회차 지정(round/round_scope/phase)과 기준일(base_date), 공식·부분 확인·추정 상태.
2026 공공데이터는 정보처리기사 실제 응답(fixture). 다른 종목은 그 응답에서 그 종목이 시행하는 회차만 남겨 쓴다.
2027은 공공데이터에 없고 큐넷 2027 시행계획 공고(data/qnet_tech_plans/2027.json)만 있는 상황."""
import pytest

from app import main
from app import sources as src
from tests.test_upcoming import TECH_2026, at, get  # noqa: F401  (at: fixture)

ROUNDS_2026 = {"1320": {1, 2, 3}, "1125": {3}, "9520": {3}, "9535": {2}}  # 정보처리·정밀화학·사회조사1급·컨벤션1급


@pytest.fixture
def c(at, monkeypatch):
    monkeypatch.setattr(src, "tech_rows", lambda y, jm, gb="T": [
        r for r in TECH_2026 if int(r["implSeq"]) in ROUNDS_2026.get(jm, ())] if y == 2026 else [])
    return at(2026, 12, 7)


def rounds(d, basis=None):
    return sorted({(i["year"], i["round"]) for i in d["items"] if basis in (None, i["basis"])})


def test_round_only_picks_nearest_upcoming(c):
    d = get(c, name="정보처리기사", round=3)
    assert d["status"] == "ok" and rounds(d) == [(2027, 3)]
    assert {i["phase"] for i in d["items"]} == {"필기", "실기"}
    assert d["base_date"] == "2026-12-07" and d["items"][0]["source_url"].startswith("https://www.q-net.or.kr/")


def test_round_from_includes_later_rounds_same_year(c):
    d = get(c, name="정보처리기사", round=2, round_scope="from")
    assert rounds(d) == [(2027, 2), (2027, 3)]


def test_round_phase_filter(c):
    d = get(c, name="정보처리기사", round=3, phase="실기")
    assert rounds(d) == [(2027, 3)] and {i["phase"] for i in d["items"]} == {"실기"}


def test_round_previous_is_latest_ended(c):
    d = get(c, name="정보처리기사", round=3, round_scope="previous")
    assert d["status"] == "ok" and rounds(d) == [(2026, 3)]
    assert all(i["status"] == "시험 종료" and i["basis"] == "공식" for i in d["items"])


def test_round_not_held(c):
    d = get(c, name="정밀화학기사", round=1)
    assert d["status"] == "not_held" and d["held_rounds"] == [3] and d["items"] == []


def test_round_less_call_unchanged(c):
    d = get(c, name="정보처리기사")
    assert d["status"] == "ok" and rounds(d)[0] == (2027, 1) and d["next_round"]["round"] == 1


@pytest.mark.parametrize("name,held", [("정보처리기사", [1, 2, 3]), ("정밀화학기사", [3]),
                                       ("사회조사분석사 1급", [3]), ("컨벤션기획사 1급", [2])])
@pytest.mark.parametrize("base_date", [None, "2027-05-01"])
def test_only_held_rounds_with_and_without_base_date(c, name, held, base_date):
    d = get(c, name=name, **({"base_date": base_date} if base_date else {}))
    assert d["status"] == "ok" and d["base_date"] == (base_date or "2026-12-07")
    assert sorted({r for y, r in rounds(d) if y == 2027}) <= held  # 시행하지 않는 회차는 없다
    assert d["next_round"]["year"] == 2027 and d["next_round"]["round"] in held
    assert all(i["basis"] == "공식" for i in d["items"])
    if base_date:  # 2027-05-01이면 정보처리기사 1회는 이미 끝났다
        assert all(r["year"] == 2027 for r in d["ended_rounds"]) or name != "정보처리기사"


def test_base_date_overrides_year(c):
    d = get(c, name="정보처리기사", year=2026, base_date="2027-05-01")
    assert d["base_date"] == "2027-05-01" and d["query"]["year"] is None


def test_three_cases_official_partial_estimated(c, monkeypatch):
    # 1) 공식: 공공데이터 있음
    d = get(c, name="정보처리기사", year=2026)
    assert {i["basis"] for i in d["items"] if i["year"] == 2026} == {"공식"}
    # 2) 공고 날짜만 있고 종목 회차는 표에 없음 → 2026 시행 회차(3회)에만 붙인 부분 확인
    plan = main.tech_plan(2027)
    monkeypatch.setattr(main, "tech_plan", lambda y: dict(plan, held={}) if y == 2027 else None)
    d = get(c, name="정밀화학기사")
    assert d["status"] == "partially_confirmed" and rounds(d) == [(2027, 3)]
    assert d["items"][0]["basis"] == "부분 확인"
    # 3) 아무것도 없음 → 2026 기준 2027 추정
    monkeypatch.setattr(main, "tech_plan", lambda y: None)
    d = get(c, name="정밀화학기사")
    assert d["status"] == "estimated" and rounds(d, "추정") == [(2027, 3)]
    est = next(i for i in d["items"] if i["basis"] == "추정")
    assert est["based_on_year"] == 2026 and "작년 일정 기준 예상" in est["note"] and est["exam"]["start"].startswith("2027")
    # 회차를 지정해도 추정 규칙 적용
    d = get(c, name="정밀화학기사", round=3)
    assert d["status"] == "estimated" and rounds(d) == [(2027, 3)]


@pytest.mark.parametrize("name,held", [("정밀화학기사", [3]), ("정보처리기사", [1, 2, 3])])
def test_held_rounds_and_confirmed_note_without_round(c, name, held):
    d = get(c, name=name)
    assert d["held_rounds"] == held
    plan_items = [i for i in d["items"] if i["source_type"] == "tech_plan"]
    assert plan_items and all(i["note"].startswith(f"2027년 시행계획 공고 기준 이 종목은 {'·'.join(map(str, held))}회에만 시행")
                              and "시행회' 확인" not in i["note"] for i in plan_items)


def test_partially_confirmed_keeps_check_note(c, monkeypatch):
    plan = main.tech_plan(2027)
    monkeypatch.setattr(main, "tech_plan", lambda y: dict(plan, held={}) if y == 2027 else None)
    d = get(c, name="정밀화학기사")
    assert d["held_rounds"] is None and "시행회' 확인" in d["items"][0]["note"]
