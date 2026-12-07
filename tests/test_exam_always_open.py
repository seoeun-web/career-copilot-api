"""상시검정 종목: 날짜 일정 대신 always_open(시행기관·접수 링크·안내). 데이터는 data/always_open.json (공고에서 뽑음)."""
import pytest

from tests.test_upcoming import at, get  # noqa: F401  (at: fixture)


@pytest.mark.parametrize("name,matched,agency", [
    ("컴퓨터활용능력 1급", "컴퓨터활용능력", "대한상공회의소"),
    ("워드프로세서", "워드프로세서", "대한상공회의소"),
    ("한식조리기능사", "한식조리기능사", "한국산업인력공단"),
])
def test_always_open_items(at, name, matched, agency):
    d = get(at(2026, 12, 7), name=name)
    assert d["status"] == "always_open" and d["query"]["matched"] == [matched] and d["items"] == []
    ao = d["always_open"]
    assert ao["agency"].startswith(agency) and ao["apply_url"].startswith("https://")
    assert "원하는 날짜·시험장을 골라 접수" in ao["guide"] and ao["source_url"].startswith("https://")


def test_regular_exam_is_not_always_open(at):
    d = get(at(2026, 12, 7), name="정보처리기사")
    assert d["status"] == "ok" and d.get("always_open") is None and d["items"]


def test_regular_and_always_open_together(at):
    d = get(at(2026, 12, 7), name="방수기능사")
    assert d["always_open"]["also_regular"] is True and "상시검정도 시행" in d["reason"]


def test_data_extracted_from_notice():
    from app.main import always_open_data
    q = always_open_data()["qnet"]
    assert len(q["names"]) == 14 and q["also_regular"] == ["건축도장기능사", "방수기능사"]
