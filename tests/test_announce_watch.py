"""국시원 시행계획 공고 자동 추출: 실제 게시판·공고문(HWP → 표) 원본 fixture 기반."""
import json
from pathlib import Path

import pytest

from app import announce_watch as w
from app import schedule as S
from app import sources as src

FX = Path(__file__).parent / "fixtures"


def tables(seq):
    return [(None, g) for g in json.loads((FX / f"kuksiwon_notice_{seq}_tables.json").read_text(encoding="utf-8"))]


def by(items, name, phase=None):
    return next(i for i in items if i["qualification"] == name and i["phase"] == phase)


def test_parse_list_and_attachments():
    ns = w.parse_list((FX / "kuksiwon_notice_list.html").read_text(encoding="utf-8"))
    assert len(ns) == 6 and ns[0] == {"seq": "4015", "title": "2027년도 요양보호사 자격시험 시행계획 공고", "posted": "2026-11-06"}
    main = w.pick_main(w.parse_attachments((FX / "kuksiwon_notice_3974_view.html").read_text(encoding="utf-8")))
    assert [m["file_seq"] for m in main] == ["6", "7"] and main[0]["name"].endswith(".hwp")  # 별첨 제외, HWP 먼저


def test_extract_pbt_rowspan_phases():
    items, orig = w.extract_items(tables("3977"), "plan.hwp", 2026)
    w.sanity_check(items, "2026-07-21")
    assert len(items) == len(orig) == 15
    i = by(items, "위생사")
    assert (i["round"], i["reg_regular"], i["exam"], i["pass_announce"]) == (
        48, {"start": "2026-08-25", "end": "2026-09-01"}, {"start": "2026-11-21", "end": "2026-11-21"},
        {"start": "2026-12-09", "end": "2026-12-09"})
    assert "예정" in i["note"] and i["source_file"] == "plan.hwp" and i["source_page"] is None
    # 병합 셀(rowspan)로 나뉜 실기/필기
    assert by(items, "2급 응급구조사", "실기")["exam"] == {"start": "2026-10-19", "end": "2026-10-23"}
    assert by(items, "2급 응급구조사", "필기")["exam"] == {"start": "2026-11-28", "end": "2026-11-28"}
    # 연도가 바뀌는 구간: '2027. 1. 22.'
    assert by(items, "간호사")["exam"]["start"] == "2027-01-22" and by(items, "간호사")["year"] == 2027
    assert by(items, "의지·보조기기사", "필기")["round"] == 27  # 가운뎃점은 odcloud처럼 '·'


def test_extract_cbt_labels_in_one_cell_and_grade_split():
    items, _ = w.extract_items(tables("3974"), "plan.hwp", 2026)
    w.sanity_check(items, "2026-07-13")
    assert by(items, "1급 응급구조사", "실기")["exam"] == {"start": "2026-10-12", "end": "2026-10-16"}
    assert by(items, "의사")["exam"] == {"start": "2027-01-07", "end": "2027-01-08"}  # '~ 8.(금)' 일만 있는 끝 날짜
    # '1 ‧2 급 언어재활사' → odcloud처럼 1급/2급 두 항목, 같은 일정
    a, b = by(items, "1급 언어재활사"), by(items, "2급 언어재활사")
    assert a["exam"] == b["exam"] and a["round"] == 15
    assert {"보건교육사 1급", "보건교육사 2급", "1급 장애인재활상담사", "2급 장애인재활상담사"} <= {i["qualification"] for i in items}


def test_extracted_names_match_odcloud_names():
    items, _ = w.extract_items(tables("3974") + tables("3977"), "x", 2026)
    odc = {S.kuksiwon_name(r["직종"])[0] for f in sorted(FX.glob("kuksiwon_20260602_p*.json"))
           for r in json.loads(f.read_text(encoding="utf-8"))["data"]}
    # 서버의 이름 매칭으로 odcloud 직종과 이어져야 출처 비교(choose_sources)가 된다. '약사' ↔ '약사(6년제)'는 partial
    missing = {i["qualification"] for i in items if not any(S.name_matches(i["qualification"], n) for n in odc)}
    assert not missing, missing


def test_saved_json_loads_through_server_loader(tmp_path, monkeypatch):
    items, _ = w.extract_items(tables("3977"), "plan.hwp", 2026)
    doc = {"institution": "kuksiwon", "institution_name": "한국보건의료인국가시험원", "year": 2026,
           "data_as_of": "2026-07-21", "official_url": w.BOARD + "view.do?seq=3977", "items": items}
    (tmp_path / "kuksiwon_2026_n3977.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(src, "ANNOUNCE_DIR", tmp_path)
    out = S.from_announcement(src.announcements()[0])
    assert len(out) == 15 and out[0]["source_type"] == "announcement" and out[0]["data_as_of"] == "2026-07-21"


@pytest.mark.parametrize("grid, why", [
    ([["시험일정", "공개일"], ["1월", "x"]], "찾지 못함"),                           # 요양보호사처럼 다른 형식
    ([["시험직종", "시험일"], ["간호사", "2027년 1월 중"]], "날짜 형식"),             # 날짜를 못 읽음
    ([["시험직종", "시험일"], ["", "2026. 1. 2."]], "빈 행"),
])
def test_unexpected_format_raises(grid, why):
    with pytest.raises(w.FormatError, match=why):
        w.extract_items([(1, grid)], "x", 2026)


def test_sanity_check_catches_misread_dates():
    items, _ = w.extract_items([(1, [["시험직종", "응시원서 접수기간", "시험일"],
                                     ["간호사", "2026. 12. 1. ~ 12. 8.", "2026. 11. 20."]])], "x", 2026)
    with pytest.raises(w.FormatError, match="접수 마감"):
        w.sanity_check(items, "2026-07-01")


def test_reports_link_original_and_show_rows_side_by_side():
    items, orig = w.extract_items(tables("3977"), "plan.hwp", 2026)
    notice = {"seq": "3977", "title": "T", "posted": "2026-07-21"}
    body = w.pr_body(notice, {"file_seq": "6", "name": "공고문.hwp"}, items, orig, [{"file_seq": "7", "name": "공고문.pdf"}])
    assert "down.do?brd_id=NOTICE&seq=3977&data_tp=A&file_seq=6" in body and "file_seq=7" in body
    assert "| 1 | 위생사(제48회) | 2026. 8. 25." in body and body.count("\n| ") == 15 + 1
    assert "processed/kuksiwon.json" in w.issue_body(notice, "이유", [])


# ---- 응시수수료·주의사항 ----
def test_fee_per_phase_and_shared_cell_note():
    items, _ = w.extract_items(tables("3977"), "plan.hwp", 2026)
    assert (by(items, "간호사")["fee"], by(items, "간호사")["fee_raw"]) == (90000, "90,000원")
    # 행이 따로인 단계는 각자 수수료, 한 칸을 같이 쓰는 단계는 같은 값 + note
    assert by(items, "의지·보조기기사", "필기")["fee"] == 110000 and by(items, "의지·보조기기사", "실기")["fee"] == 70000
    assert "공통" not in (by(items, "의지·보조기기사", "실기")["note"] or "")
    for ph in ("실기", "필기"):
        i = by(items, "2급 응급구조사", ph)
        assert i["fee"] == 140000 and "응시수수료는 실기·필기 공통" in i["note"] and "원서접수 기간은 실기·필기 공통" in i["note"]
    with pytest.raises(w.FormatError, match="수수료"):
        w.parse_fee("무료")


def test_pr_body_explains_auto_key_points():
    items, orig = w.extract_items(tables("3977"), "plan.hwp", 2026)
    att = [{"title": "별첨1 안내", "file_name": "별첨1.hwp", "url": "https://x/down.do?file_seq=2"}]
    body = w.pr_body({"seq": "3977", "title": "T", "posted": "2026-07-21"}, {"file_seq": "6", "name": "a.hwp"}, items, orig, [], att)
    assert "extracted_by: auto" in body and "추출된 문장 없음" in body and "[별첨1.hwp](https://x/down.do?file_seq=2)" in body
    assert "| 90000 |" in body  # 수수료 열
    attachments = w.attachments_of({"seq": "3974"}, w.parse_attachments((FX / "kuksiwon_notice_3974_view.html").read_text(encoding="utf-8")), {"6", "7"})
    assert [a["file_name"][:4] for a in attachments] == ["별첨 1", "별첨 2", "별첨 3"]
