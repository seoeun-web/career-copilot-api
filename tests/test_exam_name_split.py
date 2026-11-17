"""getExamSchedule name에서 회차·연도 떼기 (app/schedule.py split_name). 네트워크 없음."""
import pytest

from app import schedule as S


@pytest.mark.parametrize("name, expected", [
    ("기능장 80회", ("기능장", None, 80)),
    ("기능장 10000회", ("기능장", None, 10000)),   # '회'가 붙은 숫자는 연도 후보가 아니다
    ("기능장 2026년", ("기능장", 2026, None)),
    ("기능장 2026년도 제80회", ("기능장", 2026, 80)),
    ("변리사 63회", ("변리사", None, 63)),
    ("정보처리기사 2회차", ("정보처리기사", None, 2)),
    ("청소년상담사 2급", ("청소년상담사 2급", None, None)),  # 급수 숫자는 건드리지 않는다
    ("2026회 기능장", ("기능장", None, 2026)),
    ("정보처리기사", ("정보처리기사", None, None)),
])
def test_split_name(name, expected):
    assert S.split_name(name) == expected
