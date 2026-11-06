"""CLAUDE.md 규칙: 구분 불가 기간, 급수별 단계 필터, 출처 선택, 공고문."""
import json
from datetime import date
from pathlib import Path

import xmltodict

from app import schedule as S
from app import sources as src

FIX = Path(__file__).parent / "fixtures"


def schd(jm):
    return json.loads((FIX / f"qualExamSchd_2026_S_jmCd{jm}.json").read_text())["body"]["items"]


def pro(cd):
    items = xmltodict.parse((FIX / f"proQual_seriesCd_{cd}.xml").read_text())["response"]["body"]["items"]["item"]
    return items if isinstance(items, list) else [items]


def tech_1320():
    return json.loads((FIX / "qualExamSchd_2026_T_jmCd1320.json").read_text())["body"]["items"]


# ---- 구분 불가 기간 ----
def test_long_practical_period_is_unsplit():
    prac = [i for i in S.from_tech(tech_1320(), "정보처리기사", "기사") if i["round"] == 3 and i["phase"] == "실기"][0]
    assert prac["reg_regular"] is None
    assert prac["reg_period_unsplit"] == {"start": "2026-09-21", "end": "2026-10-19"}
    assert S.UNSPLIT_NOTE in prac["note"]
    assert S.compute_status(prac, date(2026, 9, 1)) == "접수 예정"
    assert S.compute_status(prac, date(2026, 10, 1)) == S.UNSPLIT_STATUS
    assert S.compute_status(prac, date(2026, 10, 20)) == "접수 마감"
    assert S.compute_status(prac, date(2026, 11, 20)) == "시험 종료"


def test_split_written_period_is_not_marked_unsplit():
    doc = [i for i in S.from_tech(tech_1320(), "정보처리기사", "기사") if i["round"] == 3 and i["phase"] == "필기"][0]
    assert doc["reg_regular"] == {"start": "2026-07-20", "end": "2026-07-23"} and doc["reg_period_unsplit"] is None


def test_unsplit_threshold_boundary():
    seven = {"reg_regular": {"start": "2026-01-01", "end": "2026-01-07"}, "note": None}
    eight = {"reg_regular": {"start": "2026-01-01", "end": "2026-01-08"}, "note": None}
    assert S.mark_unsplit(dict(seven), 7)["reg_regular"] is not None   # 7일(양 끝 포함) → 정기
    assert S.mark_unsplit(dict(eight), 7)["reg_regular"] is None        # 8일 → 구분 불가


# ---- 급수·분야별 단계 필터 (계열 66, 49) ----
def test_youth_instructor_grade1_has_no_interview():
    base = S.from_pro(pro("66"), "청소년지도사")
    g1 = S.filter_pro_by_phases(base, S.schd_phases(schd("9750")))
    g2 = S.filter_pro_by_phases(base, S.schd_phases(schd("9751")))
    assert [i["phase"] for i in g1] == ["필기"]
    assert sorted(i["phase"] for i in g2) == ["면접", "필기"]


def test_management_consultant_field_gets_only_second_stage():
    base = S.from_pro(pro("49"), "경영지도사")
    assert [i["phase"] for i in S.filter_pro_by_phases(base, S.schd_phases(schd("9701")))] == ["2차"]
    assert [i["phase"] for i in S.filter_pro_by_phases(base, S.schd_phases(schd("9705")))] == ["1차"]


def test_ambiguous_phase_match_returns_none():
    base = S.from_pro(pro("66"), "청소년지도사")
    assert S.filter_pro_by_phases(base, None) is None
    assert S.filter_pro_by_phases(base, {(34, "실기")}) is None            # API 3에 없는 단계
    assert S.schd_phases([{"description": "알 수 없는 형식"}]) is None


# ---- 출처 선택 ----
def _it(src_type, as_of, exam_day):
    return S._item(qualification="간호사", source_type=src_type, data_as_of=as_of,
                   exam={"start": exam_day, "end": exam_day})


def test_choose_source_prefers_upcoming_then_latest():
    items = [_it("kuksiwon", "2026-06-02", "2026-01-23"), _it("announcement:a.json", "2026-07-10", "2027-01-22")]
    kept, dropped = S.choose_sources(items, date(2026, 11, 6))
    assert [i["source_type"] for i in kept] == ["announcement:a.json"] and dropped
    # 둘 다 지난 일정뿐이면 기준일이 최신인 쪽
    items = [_it("kuksiwon", "2026-06-02", "2026-01-23"), _it("announcement:a.json", "2025-07-10", "2026-01-23")]
    kept, _ = S.choose_sources(items, date(2026, 11, 6))
    assert [i["source_type"] for i in kept] == ["kuksiwon"]
    # 최신 기준일이어도 다가오는 일정이 없으면 다가오는 일정이 있는 출처를 쓴다
    items = [_it("kuksiwon", "2026-06-02", "2026-12-01"), _it("announcement:a.json", "2026-07-10", "2026-01-23")]
    kept, _ = S.choose_sources(items, date(2026, 11, 6))
    assert [i["source_type"] for i in kept] == ["kuksiwon"]


# ---- 공고문 ----
def test_announcement_loader_and_convert(tmp_path, monkeypatch):
    good = {"institution": "kuksiwon", "institution_name": "한국보건의료인국가시험원", "year": 2027,
            "data_as_of": "2026-07-10", "official_url": "https://www.kuksiwon.or.kr",
            "items": [{"qualification": "간호사", "year": 2027, "round": 67, "phase": None,
                       "exam": {"start": "2027-01-22", "end": "2027-01-22"}, "note": "(예정)",
                       "source_file": "plan.pdf", "source_page": 3}]}
    (tmp_path / "kuksiwon_2027.json").write_text(json.dumps(good, ensure_ascii=False))
    (tmp_path / "broken.json").write_text("{")
    (tmp_path / "missing_keys.json").write_text("{}")
    monkeypatch.setattr(src, "ANNOUNCE_DIR", tmp_path)
    docs = src.announcements()
    assert [d["file"] for d in docs] == ["kuksiwon_2027.json"]
    i = S.from_announcement(docs[0])[0]
    assert (i["source_type"], i["data_as_of"], i["source_file"], i["source_page"]) == ("announcement", "2026-07-10", "plan.pdf", 3)
    assert i["note"] == "(예정)" and i["reg_regular"] is None
