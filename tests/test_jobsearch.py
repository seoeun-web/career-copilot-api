"""직업 검색 줄임말·관련도 거르기, NCS 직무 역량 질문 (네트워크 없음)."""
from app import jobsearch as J
from app import main as M
from tests.test_ncs import offline  # noqa: F401  NCS 가짜 응답

DICT = {  # 검색어 → 직업사전 결과 흉내
    "응용소프트웨어엔지니어링": [],
    "응용소프트웨어": [{"job": "응용소프트웨어개발자", "summary": "업무용 프로그램을 개발"}, {"job": "네트워크시스템개발자"}],
    "응용SW엔지니어링": [{"job": "네트워크시스템개발자"}, {"job": "정보보안전문가"}],
}


def test_expand_abbreviations():
    assert J.expand("응용SW엔지니어링") == "응용소프트웨어엔지니어링"
    assert J.expand("hw 설계") == "하드웨어 설계" and J.expand("S/W 개발") == "소프트웨어 개발"
    assert J.search_terms("응용SW엔지니어링")[:2] == ["응용소프트웨어엔지니어링", "응용소프트웨어"]


def test_similarity_separates_related_from_unrelated():
    q = "응용SW엔지니어링"
    assert J.similarity(q, "응용소프트웨어개발자") >= 0.9
    assert J.similarity(q, "소프트웨어개발자") >= J.MIN_SIMILARITY
    for bad in ("네트워크시스템개발자", "정보보안전문가", "웹개발자"):
        assert J.similarity(q, bad) < J.MIN_SIMILARITY, bad


def test_sw_query_finds_application_software_developer():
    r = M._job_search("응용SW엔지니어링", fetch=lambda t: DICT.get(t, []))
    assert r.status == "ok" and r.jobs[0].name == "응용소프트웨어개발자"
    assert "네트워크시스템개발자" in r.dropped and all(j.name != "네트워크시스템개발자" for j in r.jobs)


def test_only_unrelated_is_no_match_and_points_to_ncs():
    r = M._job_search("응용SW엔지니어링", fetch=lambda t: DICT["응용SW엔지니어링"])
    assert r.status == "no_match" and r.jobs == [] and set(r.dropped) == {"네트워크시스템개발자", "정보보안전문가"}
    assert r.next_action.startswith("getNcsInfo(name='응용SW엔지니어링')")


def test_competency_question_ncs_returns_units():
    """'응용SW엔지니어링 직무에 필요한 역량은?' → NCS 세분류로 찾아 능력단위 목록."""
    for name in ("응용SW엔지니어링", "응용 소프트웨어 엔지니어링"):
        r = M._ncs_info(name)
        assert r.status == "ok" and r.duties[0].duty_cd == "20010202", name
        assert [u.name for u in r.duties[0].units] == ["요구사항 확인", "데이터 입출력 구현"]
