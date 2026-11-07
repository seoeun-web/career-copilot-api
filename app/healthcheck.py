"""공공 API 점검: 각 API를 실제로 호출해 정상 응답인지 확인. 키는 환경변수에서만 읽고 출력하지 않는다.

- GitHub Actions 일일 점검: python -m app.healthcheck
- 배포 서버(해외 리전)에서 점검: GET /health/upstream (X-API-Key 필요) → scripts/check_deployed.py

종료 코드: 0 정상, 1 실패 있음. 경고(국시원 기준일 6개월 초과)는 종료 코드를 바꾸지 않고 보고서에만 남긴다.
보고서는 healthcheck_report.md 에 쓴다 (실패·경고가 있으면 워크플로가 이 내용으로 이슈를 만든다).
"""
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from app import sources as src

STALE_DAYS = 183  # 약 6개월
SECRET_NAMES = ("DATA_GO_KR_SERVICE_KEY", "WORK24_TRAINING_AUTH_KEY", "SERVER_API_KEY")


def scrub(text: str) -> str:
    for v in filter(None, map(os.environ.get, SECRET_NAMES)):
        text = text.replace(v, "***")
    return text


def run_checks(today: date):
    results, warnings = [], []

    def check(name, fn):
        try:
            results.append((name, True, fn()))
        except Exception as e:  # ApiError 외 예외도 실패로 기록
            msg = e.korean() if isinstance(e, src.ApiError) else f"{type(e).__name__}: {e}"
            results.append((name, False, scrub(msg)))

    def need(cond, msg):
        if not cond:
            raise AssertionError(msg)

    def tech():
        rows = src.tech_rows(today.year, "1320")  # 정보처리기사
        need(rows, "정보처리기사 일정이 0건")
        return f"{len(rows)}건"

    def jmlist():
        n = len(src._parse_xml(src._get(src.JMLIST_URL, {}))["items"])
        need(n > 500, f"종목 {n}개 (평소 600개 이상)")
        return f"{n}개 종목"

    def pro():
        rows = src.pro_rows("05")
        need(rows, "seriesCd 05 일정이 0건")
        return f"{len(rows)}건"

    def kuksiwon():
        rows = src.kuksiwon_rows()
        need(rows, "0건")
        age = (today - date.fromisoformat(src.KUKSIWON_AS_OF)).days
        msg = f"{len(rows)}건, 기준일 {src.KUKSIWON_AS_OF} ({age}일 전)"
        # 공고문(3등급)이 있으면 둘 중 최신 기준일로 판단: 공공데이터가 오래돼도 공고문이 최신이면 경고하지 않는다
        ann = max((a["data_as_of"] for a in src.announcements() if a["institution"] == "kuksiwon"), default=None)
        if ann and ann > src.KUKSIWON_AS_OF:
            age = (today - date.fromisoformat(ann)).days
            msg += f" / 공고문 기준일 {ann} ({age}일 전)"
        if age > STALE_DAYS:
            warnings.append(f"국시원 최신 기준일이 {age}일 지남 (6개월 초과). 공공데이터포털에 새 데이터셋이 있으면 "
                            "app/sources.py의 KUKSIWON_URL·KUKSIWON_AS_OF를, 새 공고문이 있으면 data/announcements/를 갱신할 것")
        return msg

    dates = {"srchTraStDt": today.strftime("%Y%m%d"), "srchTraEndDt": (today + timedelta(days=30)).strftime("%Y%m%d")}
    first = {}

    def work24_list():
        typed, rows = src.training_list_page({**dates, "crseTracseSe": "C0061,C0054"}, 1)
        everything = src.training_list_page(dates, 1)[0]
        need(rows, "C0061,C0054 목록 0건")
        need(typed < everything, f"유형 필터가 무시됨 (유형 {typed}건 = 전체 {everything}건)")
        first.update(rows[0])
        return f"유형 {typed}건 / 전체 {everything}건"

    def work24_detail():
        need(first, "목록 실패로 건너뜀")
        d = src.training_detail(first["trprId"], first["trprDegr"], first["trainstCstId"])
        return f"훈련방법코드 {d['base'].get('traingMthCd')}"

    for name, fn in [("국가기술자격 시험일정 (qualExamSchd)", tech), ("국가자격 종목 목록 (jmList)", jmlist),
                     ("국가전문자격 시행일정 (seriesCd)", pro), ("국시원 시험일정 (odcloud)", kuksiwon),
                     ("고용24 훈련과정 목록 (310L01)", work24_list), ("고용24 훈련과정 상세 (310L02)", work24_detail)]:
        check(name, fn)
    return results, warnings


def report(results, warnings, now) -> str:
    lines = [f"실행: {now:%Y-%m-%d %H:%M} (Asia/Seoul)", "", "| API | 결과 | 내용 |", "|---|---|---|"]
    lines += [f"| {n} | {'✅' if ok else '❌'} | {msg} |" for n, ok, msg in results]
    if warnings:
        lines += ["", "**경고**"] + [f"- {w}" for w in warnings]
    return scrub("\n".join(lines))


if __name__ == "__main__":
    now = datetime.now(src.KST)
    results, warnings = run_checks(now.date())
    text = report(results, warnings, now)
    print(text)
    Path("healthcheck_report.md").write_text(text + "\n", encoding="utf-8")
    failed = any(not ok for _, ok, _ in results)
    if gh := os.environ.get("GITHUB_OUTPUT"):
        with open(gh, "a") as f:
            f.write(f"failed={str(failed).lower()}\nwarned={str(bool(warnings)).lower()}\n")
    sys.exit(1 if failed else 0)
