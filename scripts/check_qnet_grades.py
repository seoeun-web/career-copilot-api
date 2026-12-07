#!/usr/bin/env python3
"""실제 큐넷을 불러 등급별 응시자격 조각이 아직 읽히는지 확인한다 (테스트와 따로, 손으로 실행).

    .venv/bin/python scripts/check_qnet_grades.py
제목("○○ 응시자격")이나 항목 목록이 없으면 FAIL로 표시하고 종료 코드 1.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import qualinfo as Q  # noqa: E402

CASES = [("기술사", None), ("기능장", None), ("기사", None), ("산업기사", None), ("기능사", None)]
CASES += [("서비스분야", n) for n in ("직업상담사2급", "사회조사분석사2급")] if "서비스분야" in Q.GRADE_CODES else []

bad = 0
for grade, name in CASES:
    r = Q.grade_eligibility(grade, name)
    ok = r["status"] == "ok" and r["items"]
    bad += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name or grade}: {r['status']} 항목 {len(r.get('items') or [])} 기타 {len(r.get('other_notes') or [])} {r.get('reason') or ''}")
sys.exit(1 if bad else 0)
