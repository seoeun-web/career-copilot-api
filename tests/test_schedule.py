import json
from datetime import date
from pathlib import Path

import xmltodict

from app import schedule as S

FIX = Path(__file__).parent / "fixtures"


def tech_1320():
    return json.loads((FIX / "qualExamSchd_2026_T_jmCd1320.json").read_text())["body"]["items"]


def pro(cd):
    items = xmltodict.parse((FIX / f"proQual_seriesCd_{cd}.xml").read_text())["response"]["body"]["items"]["item"]
    return items if isinstance(items, list) else [items]


def kuksiwon():
    return [r for p in range(1, 10) for r in json.loads((FIX / f"kuksiwon_20260602_p{p}.json").read_text())["data"]]


# ---- 자격명 정규화 ----
def test_normalize_grade_forms():
    assert S.normalize("청소년상담사 2급") == ("청소년상담사", "2")
    assert S.normalize("2급 청소년상담사") == ("청소년상담사", "2")
    assert S.normalize("청소년상담사Ⅱ급") == ("청소년상담사", "2")
    assert S.normalize("직업상담사2급") == ("직업상담사", "2")
    assert S.normalize(" 정보처리 기사 ") == ("정보처리기사", None)


def test_name_matches():
    assert S.name_matches("청소년상담사 2급", "2급 청소년상담사") == "exact"
    assert S.name_matches("청소년상담사 2급", "1급 청소년상담사") is None
    assert S.name_matches("청소년상담사", "3급 청소년상담사") == "exact"
    assert S.name_matches("정보처리", "정보처리기사") == "partial"
    assert S.name_matches("정보처리기사", "정보처리산업기사") is None


# ---- 국가기술자격: 정기/추가 접수 분리 ----
def test_tech_splits_regular_and_additional():
    items = S.from_tech(tech_1320(), "정보처리기사", "기사")
    r3 = [i for i in items if i["round"] == 3 and i["phase"] == "필기"]
    assert len(r3) == 1
    assert r3[0]["reg_regular"] == {"start": "2026-07-20", "end": "2026-07-23"}
    assert r3[0]["reg_additional"] == {"start": "2026-08-01", "end": "2026-08-02"}
    assert "선착순" in r3[0]["note"]
    prac = [i for i in items if i["round"] == 3 and i["phase"] == "실기"][0]
    assert prac["reg_additional"] is None and prac["exam"]["start"] == "2026-10-24"
    assert len(items) == 6  # 3회차 × 필기/실기


def test_tech_ambiguous_rows_not_merged():
    rows = tech_1320()[:2]
    rows[1] = {**rows[1], "docPassDt": "20991231"}
    items = S.from_tech(rows, "정보처리기사", "기사")
    assert all(i["reg_additional"] is None for i in items)
    assert any("구분하지 못함" in (i["note"] or "") for i in items)


# ---- 접수 상태 ----
def _r3():
    return [i for i in S.from_tech(tech_1320(), "정보처리기사", "기사") if i["round"] == 3 and i["phase"] == "필기"][0]


def test_status_transitions():
    i = _r3()
    assert S.compute_status(i, date(2026, 7, 1)) == "접수 예정"
    assert S.compute_status(i, date(2026, 7, 20)) == "접수 중"
    assert S.compute_status(i, date(2026, 7, 23)) == "접수 중"
    assert S.compute_status(i, date(2026, 7, 28)) == "접수 마감"
    assert S.compute_status(i, date(2026, 8, 1)) == "추가 접수 중"
    assert S.compute_status(i, date(2026, 8, 5)) == "접수 마감"
    assert S.compute_status(i, date(2026, 11, 6)) == "시험 종료"


def test_status_unknown_without_dates():
    assert S.compute_status({"reg_regular": None, "reg_additional": None, "exam": None}, date(2026, 1, 1)) is None


def test_finalize_sorts_upcoming_first():
    out = S.finalize(S.from_tech(tech_1320(), "정보처리기사", "기사"), date(2026, 8, 1))
    statuses = [i["status"] for i in out]
    # 진행 중(2회 실기 시험 기간) → 3회 필기(추가 접수 중) → 3회 실기, 지난 일정은 뒤로
    assert statuses.index("추가 접수 중") < statuses.index("시험 종료")
    assert all(s == "시험 종료" for s in statuses[statuses.index("시험 종료"):])


# ---- 국가전문자격 ----
def test_pro_parse_phases():
    items = S.from_pro(pro(67), "청소년상담사")
    assert [(i["year"], i["round"], i["phase"]) for i in items] == [(2026, 25, "필기"), (2026, 25, "면접")]
    assert items[0]["reg_regular"] == {"start": "2026-07-20", "end": "2026-07-24"}
    assert items[0]["pass_announce"] == {"start": "2026-10-21", "end": "2026-12-20"}


def test_pro_unparseable_description_passthrough():
    i = S.from_pro([{"description": "특별시험 안내"}], "X")[0]
    assert i["phase"] is None and i["phase_raw"] == "특별시험 안내" and i["year"] is None


# ---- 국시원 ----
def test_kuksiwon_name_split():
    assert S.kuksiwon_name("의사(실기)") == ("의사", "실기")
    assert S.kuksiwon_name("의사예비시험(1차시험-필기)") == ("의사예비시험", "1차시험-필기")
    assert S.kuksiwon_name("약사(6년제)") == ("약사(6년제)", None)


def test_kuksiwon_rows_convert():
    rows = [r for r in kuksiwon() if r["시험명"] == "2026년 제91회 의사국가시험 실기시험"]
    i = S.from_kuksiwon(rows)[0]
    assert (i["qualification"], i["phase"], i["round"]) == ("의사", "실기", 91)
    assert i["reg_regular"] == {"start": "2026-01-12", "end": "2026-01-16"}
    assert i["exam"] == {"start": "2026-03-04", "end": "2026-03-04"}
    assert S.compute_status(i, date(2026, 11, 6)) == "시험 종료"


def test_kuksiwon_missing_periods_stay_null():
    i = S.from_kuksiwon([{"직종": "작업치료사", "연도": 2017, "회차": 44, "시험일": "2017-02-04",
                          "온라인접수기간": None, "방문접수기간": None, "합격자발표예정일": "2017-02-21"}])[0]
    assert i["reg_regular"] is None and i["note"] is None
