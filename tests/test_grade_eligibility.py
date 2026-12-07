"""등급별 응시자격 (큐넷 응시자격별 안내 본문 조각): 저장한 원문으로, 네트워크 없이."""
from pathlib import Path

import pytest

from app import main as M
from app import qualinfo as Q

FIX = Path(__file__).parent / "fixtures"


def frag(code: str) -> str:
    return (FIX / f"qnet_grade_{code}.html").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    Q._grade_cache.clear()
    monkeypatch.setattr(Q, "_fetch_fragment", frag)


def test_grade_of_checks_sanup_before_gisa():
    assert Q.grade_of("정보처리산업기사") == "산업기사" and Q.grade_of("정보처리기사") == "기사"
    assert Q.grade_of("기사") == "기사" and Q.grade_of("산업 기사") == "산업기사"
    assert Q.grade_of("전기기능사") == "기능사" and Q.grade_of("전기기능장") == "기능장" and Q.grade_of("건축기술사") == "기술사"
    assert Q.grade_of("청소년지도사 2급") is None and Q.grade_of("직업상담사2급") is None


def test_gisa_and_sanup_return_different_full_lists():
    got = {n: M._qualification_info(n, "응시자격") for n in ("정보처리기사", "정보처리산업기사", "기사", "산업기사", "전기산업기사")}
    for r in got.values():
        assert r.status == "ok" and r.grade_eligibility.official and r.grade_eligibility.source.startswith("https://www.q-net.or.kr/")
    gisa = got["정보처리기사"].grade_eligibility
    sanup = got["정보처리산업기사"].grade_eligibility
    assert gisa.grade == "기사" and sanup.grade == "산업기사"
    assert gisa.items == got["기사"].grade_eligibility.items
    assert sanup.items == got["산업기사"].grade_eligibility.items == got["전기산업기사"].grade_eligibility.items
    assert gisa.items != sanup.items
    assert "관련학과의 대학졸업자등 또는 그 졸업예정자" in gisa.items  # 앞쪽 항목이 잘리지 않음
    assert len(gisa.items) == 10 and gisa.items[-1].startswith("외국에서")  # 끝 항목까지
    assert any("졸업예정자" in n for n in gisa.other_notes)  # 기타사항은 별도 필드
    assert not any("졸업자등”이란" in i for i in gisa.items)
    assert got["기사"].items == []  # 등급 이름 그 자체: no_result가 아님


def test_other_grades():
    assert M._qualification_info("전기기능사", "응시자격").grade_eligibility.items == ["응시자격 제한 없음"]
    assert M._qualification_info("기능장", "응시자격").grade_eligibility.grade == "기능장"
    assert len(M._qualification_info("기술사", "응시자격").grade_eligibility.items) >= 5


def test_changed_page_is_fetch_failed_not_empty(monkeypatch):
    monkeypatch.setattr(Q, "_fetch_fragment", lambda c: "<html>점검 중</html>")
    r = M._qualification_info("정보처리기사", "응시자격")
    assert r.status == "fetch_failed" and r.grade_eligibility.items == [] and "q-net.or.kr" in r.official_url


def test_failure_not_cached():
    Q._grade_cache.clear()
    assert Q.grade_eligibility("기사", fetch=lambda c: None)["status"] == "fetch_failed"
    assert Q.grade_eligibility("기사", fetch=frag)["status"] == "ok"  # 실패는 캐시하지 않아 바로 다시 읽음
    assert Q.grade_eligibility("기사", fetch=lambda c: None)["status"] == "ok"  # 성공은 캐시


def test_unchanged_for_non_eligibility_and_professional():
    assert M._qualification_info("기사", "출제경향").status != "ok" or M._qualification_info("기사", "출제경향").grade_eligibility is None


def test_service_field_rows_by_name():
    for n in ("직업상담사 2급", "사회조사분석사 2급"):
        r = M._qualification_info(n, "응시자격")
        assert r.status == "ok" and r.grade_eligibility.grade == "서비스분야", (n, r.reason)
        assert r.grade_eligibility.items == ["제한없음"]
    one = M._qualification_info("직업상담사 1급", "응시자격").grade_eligibility.items
    assert len(one) == 2  # 1급은 다른 행: 2급 결과가 섞이지 않음


def test_service_field_ambiguous_lists_candidates_with_eligibility():
    r = M._qualification_info("직업상담사", "응시자격")  # 1급·2급 둘 다 후보: 고르지 않고 둘 다 돌려줌
    assert r.status == "ambiguous" and "crf00603" in r.official_url and r.next_action
    got = {i.name: i.grade_eligibility for i in r.items}
    assert set(got) == {"직업상담사1급", "직업상담사2급"}, got
    assert got["직업상담사2급"].items == ["제한없음"] and len(got["직업상담사1급"].items) == 2


def test_ambiguous_over_three_has_no_detail(monkeypatch):
    quals = [{"jmfldnm": f"가상{i}", "jmcd": str(i), "qualgbnm": "국가기술자격"} for i in range(4)]
    r = M._ambiguous_response(quals, {}, "now")
    assert r.status == "ambiguous" and len(r.items) == 4 and all(i.grade_eligibility is None for i in r.items)


def test_service_field_not_found_is_fetch_failed():
    assert Q.parse_service_fragment(frag("32"), "컴퓨터활용능력1급") is None  # 표에 없는 종목
    assert Q.grade_eligibility("서비스분야", "컴퓨터활용능력1급")["status"] == "fetch_failed"


def test_computer_literacy_is_not_misrouted():
    r = M._qualification_info("컴퓨터활용능력 1급", "응시자격")  # 큐넷 종목 목록에 없음(대한상의 시행)
    assert r.status == "no_result" and r.grade_eligibility is None and "naver_search" in r.next_action


def test_professional_qualification_keeps_api_path():
    r = M._qualification_info("청소년지도사 2급", "응시자격")
    assert r.grade_eligibility is None  # 국가전문자격은 기존 종목 원문 경로
