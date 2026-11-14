"""노션 '시험' 데이터베이스에 테스트용 시험 3개를 넣는다. 웹 '시험 등록'과 같은 코드(app.exams.add_exam)를 쓰므로
데이터베이스가 없으면 템플릿으로 만들고, 넣는 즉시 감시 방법(공식 API / 공지 목록 / 자동 감시 불가)을 판정한다.

  1. 정보처리기사        공식 API 대상 (큐넷) — 링크 없음
  2. HSK 5급             페이지 감시 대상 — 공지사항 게시판 링크
  3. 파싱 실패 예시 시험 공지 목록이 없는 공개 페이지 → 자동 감시 불가

사용 (job_api_test 폴더에서):
  set -a; . ./.env; set +a
  .venv/bin/python scripts/seed_test_exams.py --user-id <Supabase 사용자 UUID> --dry-run   # 무엇을 넣을지만 보기
  .venv/bin/python scripts/seed_test_exams.py --user-id <UUID>                             # 넣기
  .venv/bin/python scripts/seed_test_exams.py --user-id <UUID> --remove                    # 이 스크립트가 넣은 줄을 휴지통으로

필요한 환경변수: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, NOTION_TOKEN_KEY (그 사용자의 노션 연결 토큰을 읽는다).
사용자 UUID는 Supabase 대시보드 → Authentication → Users에서 확인.
"""
from __future__ import annotations

import argparse
import os
import sys
import uuid
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import exams as EX  # noqa: E402
from app import notion_connect as nc  # noqa: E402
from app import notion_todos as todo  # noqa: E402
from app.users import User, UserError  # noqa: E402

# (이름, 오늘부터 며칠 뒤 시험일, 링크). 링크는 누구나 볼 수 있는 공개 페이지만.
SEEDS = [
    ("정보처리기사", 30, None),
    ("HSK 5급", 45, "https://www.hsk.or.kr/?c1=400&c2=001&c3=001"),
    ("파싱 실패 예시 시험", 60, "https://www.iana.org/help/example-domains"),
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--user-id", required=True, help="Supabase 사용자 UUID")
    ap.add_argument("--dry-run", action="store_true", help="노션에 쓰지 않고 넣을 내용만 출력")
    ap.add_argument("--remove", action="store_true", help="이 스크립트가 넣은 줄(이름·링크가 같은 줄)을 휴지통으로")
    a = ap.parse_args()
    try:
        uuid.UUID(a.user_id)
    except ValueError:
        ap.error("--user-id는 UUID 형식이어야 해요")
    today = date.today()
    if a.dry_run:
        for name, days, link in SEEDS:
            print(f"- {name} | 시험일 {today + timedelta(days=days)} | 링크 {link or '없음'}")
        return 0
    user = User(a.user_id, "", None)
    try:
        token = nc.token_for(user)
        if a.remove:
            seeds = {(n, link) for n, _, link in SEEDS}
            rows = [r for r in EX.list_exams(user, token)["items"] if (r["title"], r["link"]) in seeds]
            for r in rows:
                todo._call(token, "PATCH", f"/pages/{r['id']}", {"in_trash": True})
                print(f"휴지통으로: {r['title']}")
            print(f"{len(rows)}줄 지움" if rows else "지울 테스트 줄이 없어요")
            return 0
        for name, days, link in SEEDS:
            r = EX.add_exam(user, token, name, (today + timedelta(days=days)).isoformat(), link)
            w = r["item"]["watch"]
            how = {"api": "공식 API", "page": "공지 목록 감시", "none": "링크 없음", "pending": "판정 대기"}.get(w["how"])
            print(f"넣음: {name} → {how or '자동 감시 불가: ' + w['reason']}"
                  + (f" (노션 '{r['created_in']}' 페이지에 시험 데이터베이스를 만듦)" if r.get("created_in") else ""))
    except UserError as e:
        print(f"실패: {e.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
