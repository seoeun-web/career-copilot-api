"""로컬에서 관심 키워드 뉴스 검색 확인 (운영 배포 없이). 아침 리포트·홈 화면과 같은 app.news.search_all을 부른다.

사용 (job_api_test 폴더에서, .env에 NAVER_CLIENT_ID·NAVER_CLIENT_SECRET을 넣은 뒤):
  set -a; . ./.env; set +a
  .venv/bin/python scripts/check_news.py 데이터 분석        # 최근 1일 (아침 리포트와 같은 범위)
  .venv/bin/python scripts/check_news.py 데이터 분석 --days 7
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import news as NEWS  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("keyword", nargs="+", help="검색 키워드")
    ap.add_argument("--days", type=int, default=1, help="며칠 안의 기사 (기본 1)")
    a = ap.parse_args()
    if not (os.environ.get("NAVER_CLIENT_ID") and os.environ.get("NAVER_CLIENT_SECRET")):
        print("NAVER_CLIENT_ID / NAVER_CLIENT_SECRET이 비어 있어요. .env에 넣고 `set -a; . ./.env; set +a` 후 다시 실행하세요.",
              file=sys.stderr)
        return 2
    kw = " ".join(a.keyword)
    try:
        items, fetched_at = NEWS.search_all(kw, a.days)
    except Exception as e:  # 키가 틀렸거나 네이버 쪽 오류 — 메시지에 키 값은 들어가지 않는다
        print(f"검색 실패: {e}", file=sys.stderr)
        return 1
    print(f"'{kw}' 최근 {a.days}일: {len(items)}건 (조회 {fetched_at})")
    for n in items[:5]:
        print(f"- {n['title']}\n  {n['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
