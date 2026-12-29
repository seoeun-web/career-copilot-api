"""공공 API 중계 서버 (Dify 커스텀 도구용)."""
from __future__ import annotations

import calendar
import json
import os
import logging
import re
import secrets
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Security
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

from app import schedule as S
from app import news as NEWS
from app import sources as src
from app import public_jobs as PJ

log = logging.getLogger("training")

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def _json(name):
    return {k: v for k, v in json.loads((ROOT / "config" / name).read_text(encoding="utf-8")).items()
            if not k.startswith("_")}


_load_dotenv()
CATEGORIES = _json("exam_categories.json")
RULES = _json("rules.json")
NOTICE_BOARDS = _json("notice_boards.json")  # seriesCd → 자격 계열명 (큐넷 국가전문자격 공지 게시판)
NOTICE_BOARD_URL = json.loads((ROOT / "config" / "notice_boards.json").read_text(encoding="utf-8"))["_url"]
S.UNSPLIT_MAX_DAYS = int(RULES["unsplit_max_days"])
GRADE_SPECIFIC_SERIES = set(RULES["pro_grade_specific_series"])
UPCOMING_MONTHS = int(RULES["upcoming_months"])  # year 생략 시 '다가오는 일정' 범위
SERIES_NOTE = "계열(seriesCd) 단위 일정이라 급수·분야별 차이는 반영되지 않음"
MAX_QUALS = 5
SOURCES = {  # source_type → (출처 이름, 공식 사이트, 등급)
    "tech": ("한국산업인력공단 국가자격 시험일정 조회 서비스 (공공데이터포털)", "https://www.q-net.or.kr", 1),
    "pro": ("한국산업인력공단 국가전문자격 시험 시행일정 조회 서비스", "https://www.q-net.or.kr", 1),
    "kuksiwon": ("한국보건의료인국가시험원 시험일정 정보 (공공데이터포털)", "https://www.kuksiwon.or.kr", 2),
    "tech_plan": ("한국산업인력공단 국가기술자격검정 시행계획 공고 (큐넷 공지)", "https://www.q-net.or.kr", 1),
}


QNET_JM_PAGE = "https://www.q-net.or.kr/crf005.do?id=crf00503&jmCd={jm}"  # 큐넷 종목별 상세(시험일정)
QNET_FEE_PAGE = "https://www.q-net.or.kr/crf005.do?id=crf00503s02&jmCd={jm}"  # 같은 종목의 '시험정보' 탭: 수수료(응시료)가 여기 있다


def tech_plan(year: int) -> dict | None:
    """data/qnet_tech_plans/<연도>.json: 큐넷 시행계획 공고 PDF를 옮긴 회차별 정기검정 일정."""
    f = ROOT / "data" / "qnet_tech_plans" / f"{year}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None

app = FastAPI(
    title="커리어 코칭 공공 API 중계 서버",
    version="0.2.0",
    description="대학생 커리어 코칭 에이전트용 도구. 공공 API 결과를 서버에서 필터링·날짜 계산까지 끝낸 JSON으로 돌려준다. "
                "날짜·상태 판단은 이 서버의 결과를 그대로 사용하고, 값이 null이면 '공식 사이트에서 확인 필요'로 안내할 것.",
    servers=[{"url": os.environ["PUBLIC_BASE_URL"]}] if os.environ.get("PUBLIC_BASE_URL") else None,
)

@app.get("/health", include_in_schema=False)
def health():
    """배포 서비스의 헬스체크용. 키 없이 접근 가능하고 외부 API는 호출하지 않는다."""
    return {"status": "ok"}



_api_key = APIKeyHeader(name="X-API-Key", auto_error=False, description="서버 접근 키 (.env의 SERVER_API_KEY)")


@app.middleware("http")
async def _dify_text_once(request, call_next):
    """Dify API 도구는 application/json 응답을 JSON 메시지와 텍스트 메시지로 두 번 넘겨 모델이 같은 응답을 두 번 본다
    (core/tools/custom_tool/tool.py). X-API-Key로 부르는 도구 호출은 같은 JSON 본문을 text/plain으로 보내 한 번만 전달되게 한다."""
    resp = await call_next(request)
    if request.headers.get("x-api-key") and resp.headers.get("content-type", "").startswith("application/json"):
        resp.headers["content-type"] = "text/plain; charset=utf-8"
    return resp


def require_key(key: str | None = Security(_api_key)):
    expected = os.environ.get("SERVER_API_KEY")
    if not expected:
        raise HTTPException(503, "서버에 SERVER_API_KEY가 설정되지 않음")
    if not key or not secrets.compare_digest(key, expected):
        raise HTTPException(401, "X-API-Key가 없거나 올바르지 않음")



@app.get("/health/upstream", include_in_schema=False, dependencies=[Depends(require_key)])
def health_upstream():
    """배포된 서버(해외 리전 등)에서 각 공공 API가 실제로 응답하는지 점검. 키 필요, 외부 API 호출함."""
    from app import healthcheck as hc
    results, warnings = hc.run_checks(datetime.now(src.KST).date())
    return {"ok": all(ok for _, ok, _ in results), "warnings": warnings,
            "results": [{"api": n, "ok": ok, "detail": m} for n, ok, m in results]}


@app.get("/health/keys", include_in_schema=False, dependencies=[Depends(require_key)])
def health_keys():
    """배포 서버의 외부 키가 실제로 통하는지 (값은 돌려주지 않음).
    Vercel의 민감 변수는 env pull로 실제 값을 볼 수 없어서, 확인은 서버 안에서만 할 수 있다."""
    try:
        NEWS._fetch("취업")
        return {"naver": "ok"}
    except src.ApiError as e:
        return {"naver": e.korean()}


class Period(BaseModel):
    start: str | None = Field(None, description="시작일 YYYY-MM-DD")
    end: str | None = Field(None, description="종료일 YYYY-MM-DD")


class KeyPoint(BaseModel):
    text: str = Field(description="공고문에 적힌 주의사항 (원문 표현 그대로)")
    source: str = Field(description="출처: 공고 번호와 원문 위치")


class Attachment(BaseModel):
    title: str = Field(description="별첨 제목")
    file_name: str = Field(description="원본 파일명")
    url: str = Field(description="원본 다운로드 주소")


class Contact(BaseModel):
    name: str = Field(description="기관·협회 이름")
    purpose: str | None = Field(None, description="무엇에 대한 문의처인지 (원문 표현 그대로). 원문에 없으면 null")
    phone: str = Field(description="공개 대표 전화번호")
    source: str = Field(description="출처: 공고 번호와 원문 위치")


class Notices(BaseModel):
    key_points: list[KeyPoint] = Field([], description="시험 당일 핵심 주의사항 (입실 시간, 신분증, 준비물 등). 비어 있으면 아직 정리 안 됨")
    attachments: list[Attachment] = Field([], description="관련 별첨 (실기 유의사항, 편의제공 지침 등)")
    contacts: list[Contact] = Field([], description="공고문에 실린 기관·협회의 공개 문의처")


class ExamItem(BaseModel):
    qualification: str | None = Field(None, description="자격명")
    source_type: str | None = Field(None, description="tech=국가기술자격, pro=국가전문자격, kuksiwon=국시원, announcement=연간 공고문")
    year: int | None = Field(None, description="시행 연도")
    round: int | None = Field(None, description="회차")
    phase: str | None = Field(None, description="필기/실기/면접/1차/2차 등 시험 단계. 알 수 없으면 null")
    phase_raw: str | None = Field(None, description="원본 설명 문자열 (단계 파싱 실패 시 이 값을 참고)")
    reg_regular: Period | None = Field(None, description="정기 원서접수 기간. 정기/추가를 구분할 수 없으면 null")
    reg_additional: Period | None = Field(None, description="추가(빈자리) 접수 기간. 없으면 null")
    reg_period_unsplit: Period | None = Field(
        None, description="정기+추가 접수가 합쳐져 나눌 수 없는 접수기간. 이 값이 있으면 '시작일에 접수 권장'으로 안내")
    exam: Period | None = Field(None, description="시험 기간 (하루면 start=end)")
    pass_announce: Period | None = Field(None, description="합격자 발표일 (기간이면 start~end)")
    status: str | None = Field(None, description="접수 예정 / 접수 중 / 추가 접수 중 / 접수 기간(추가 접수 포함 가능) / 접수 마감 / 시험 종료. 판단 불가면 null")
    note: str | None = Field(None, description="주의사항")
    data_as_of: str | None = Field(None, description="데이터 기준일 (실시간 API는 조회일, 공고문은 공고일)")
    source_file: str | None = Field(None, description="공고문 원본 파일명 (공고문 출처일 때)")
    source_page: int | None = Field(None, description="공고문 원본 페이지 (공고문 출처일 때)")
    fee: int | None = Field(None, description="응시수수료 (원). 공고문 출처에만 있고 없으면 null (그때는 next_action대로 웹 검색)")
    fee_raw: str | None = Field(None, description="응시수수료 원문 표기")
    notices: Notices | None = Field(None, description="시험 주의사항·별첨·문의처. 공고문 출처에만 있음. include_details=true일 때만 포함")
    basis: str | None = Field(None, description="근거: 공식 | 부분 확인(공고 날짜, 종목 회차는 최근 연도 기준) | 추정(작년 일정 기준 예상)")
    based_on_year: int | None = Field(None, description="basis=추정일 때 날짜를 가져온 연도")
    source_url: str | None = Field(None, description="이 항목의 출처 링크")


class RoundSummary(BaseModel):
    year: int | None = None
    round: int | None = None
    basis: str | None = None


class AlwaysOpen(BaseModel):
    agency: str = Field(description="시행기관")
    apply_url: str = Field(description="공식 접수 링크")
    guide: str = Field(description="접수 안내")
    also_regular: bool = Field(False, description="정기검정도 함께 시행하는 종목이면 true (items에 정기 일정)")
    source: str
    source_url: str
    note: str | None = None


class ExamResponse(BaseModel):
    status: str = Field(description="ok | estimated(공식 일정 전, 작년 기준 예상) | partially_confirmed(공고 날짜, 종목 회차는 최근 연도 기준) | "
                        "not_held(지정 회차 미시행, held_rounds 참고) | always_open(상시검정 종목: 날짜 일정 없이 always_open 안내) | no_result | api_error | invalid_input")
    reason: str = Field(description="무엇을 어떤 조건으로 찾았는지, 실패했다면 왜인지 (한국어)")
    query: dict[str, Any] = Field(description="실제 적용된 조건")
    source: str | None = Field(None, description="데이터 출처 이름")
    data_as_of: str | None = Field(None, description="출처별 데이터 기준일")
    official_url: str | None = Field(None, description="사용자가 직접 확인할 수 있는 공식 사이트")
    fetched_at: str = Field(description="조회 시각 (Asia/Seoul, ISO 8601)")
    items: list[ExamItem] = []
    base_date: str | None = Field(None, description="기준일 (YYYY-MM-DD). 상태·다음 회차는 이 날짜 기준")
    ended_rounds: list[RoundSummary] = Field([], description="기준일에 이미 끝난 회차, 최근 순")
    next_round: RoundSummary | None = Field(None, description="기준일 이후 가장 가까운 회차")
    always_open: AlwaysOpen | None = Field(None, description="상시검정 종목이면 시행기관·접수 링크·안내")
    held_rounds: list[int] | None = Field(None, description="시행계획 공고 종목별 시행회 표로 확인한 그 종목의 시행 회차. 표에서 못 찾으면 null")
    notice_board_url: str | None = Field(None, description=(
        "큐넷이 주관하는 국가전문자격(청소년지도사·청소년상담사 등)이면 그 자격의 큐넷 공지사항 목록 주소. "
        "제도 변경·시행계획 공고를 찾을 때 fetch_page로 열면 notices(공지 목록)가 오고, 관련 공지의 url을 다시 열면 본문이 온다. "
        "해당 없으면 이 필드가 없다"))
    next_action: str | None = Field(None, description="빠진 정보(응시료, 다음 회차)가 있을 때 에이전트가 할 다음 행동. 빠진 것이 없으면 이 필드가 없다")


def _meta(key: str, docs: dict) -> tuple[str, str, str | None]:
    """출처 키 → (이름, 공식 URL, 기준일). 공고문은 'announcement:<파일명>' 형태."""
    if key.startswith("announcement:"):
        d = docs[key.split(":", 1)[1]]
        return f"{d['institution_name']} {d['year']}년 시행계획 공고 (공고문 정리본)", d["official_url"], d["data_as_of"]
    if key.startswith("tech_plan:"):
        plan = tech_plan(int(key.split(":", 1)[1])) or {}
        return f"큐넷 {plan.get('title', '국가기술자격검정 시행계획 공고')}", plan.get("official_url", SOURCES["tech_plan"][1]), plan.get("announced")
    name, url, _ = SOURCES[key]
    as_of = src.KUKSIWON_AS_OF if key == "kuksiwon" else datetime.now(src.KST).date().isoformat()
    return name, url, as_of


def _resp(status, reason, query, used=(), items=(), docs=None):
    metas = [_meta(u, docs or {}) for u in dict.fromkeys(used)]
    return ExamResponse(
        status=status, reason=reason, query=query,
        source=" / ".join(m[0] for m in metas) or None,
        data_as_of=" / ".join(f"{m[0].split(' (')[0]}: {m[2]}" for m in metas if m[2]) or None,
        official_url=" / ".join(dict.fromkeys(m[1] for m in metas)) or None,
        fetched_at=datetime.now(src.KST).isoformat(timespec="seconds"), items=list(items))


def find_candidates(name: str, kuksiwon_names: set[str], announce_names: set[str]) -> list[dict]:
    """[{name, source, qual?}] — exact 일치가 있으면 exact만, 없으면 부분 일치."""
    found = []
    for q in src.qualifications():
        m = S.name_matches(name, q["jmfldnm"] or "")
        if m:
            found.append({"name": q["jmfldnm"], "source": "tech" if q["qualgbcd"] == "T" else "pro", "qual": q, "m": m})
    for src_name, names in (("kuksiwon", kuksiwon_names), ("announcement", announce_names)):
        for n in names:
            m = S.name_matches(name, n)
            if m:
                found.append({"name": n, "source": src_name, "m": m})
    exact = [f for f in found if f["m"] == "exact"]
    return exact or found


def _pro_items(cands: list[dict], years: list[int]) -> list[dict]:
    """같은 계열 후보들을 묶어 API 3을 한 번 호출. 급수별 일정이 다른 계열에서 종목이 하나로 특정되면
    qualExamSchd(jmCd)로 그 종목에 있는 (회차, 단계)만 남기고, 애매하면 계열 전체 + 안내. 연도별로 따로 판단한다."""
    out = []
    by_series: dict[str, list[dict]] = {}
    for c in cands:
        by_series.setdefault(c["qual"]["seriescd"], []).append(c["qual"])
    for series_cd, quals in by_series.items():
        rows = S.from_pro(src.pro_rows(series_cd), quals[0]["seriesnm"])
        for year in years:
            out += _pro_year([i for i in rows if i["year"] == year or (i["year"] is None and year == years[0])],
                             series_cd, quals, year)
    return out


def _pro_year(base: list[dict], series_cd: str, quals: list[dict], year: int) -> list[dict]:
    out = []
    if base:
        kept = None
        if series_cd in GRADE_SPECIFIC_SERIES and len(quals) == 1:
            try:
                kept = S.filter_pro_by_phases(base, S.schd_phases(src.tech_rows(year, quals[0]["jmcd"], "S")))
            except src.ApiError:
                kept = None
        if kept is not None:
            for i in kept:
                i["qualification"] = quals[0]["jmfldnm"]
            out += kept
        else:
            for i in base:
                i["note"] = "; ".join(x for x in (i["note"], SERIES_NOTE) if x)
            out += base
    return out


def _horizon(today: date) -> date:
    """오늘부터 UPCOMING_MONTHS개월 뒤 (월말 보정)."""
    m = today.month - 1 + UPCOMING_MONTHS
    y, mo = today.year + m // 12, m % 12 + 1
    return date(y, mo, min(today.day, calendar.monthrange(y, mo)[1]))


def _is_upcoming(i: dict, today: str, horizon: str) -> bool:
    """접수 예정·접수 중·시험 예정: 시험(없으면 접수) 끝이 오늘 이후이고, 시작이 범위 안."""
    exam, reg = i["exam"] or {}, i["reg_regular"] or i["reg_period_unsplit"] or {}
    end = exam.get("end") or exam.get("start") or reg.get("end")
    start = reg.get("start") or exam.get("start")
    return bool(end and end >= today and (not start or start <= horizon))


def _latest_past(items: list[dict]) -> list[dict]:
    """자격별로 가장 최근에 지난 회차(같은 연도·회차의 단계 전부). finalize 뒤라 지난 일정은 최근 순."""
    latest = {}
    for i in items:
        latest.setdefault(i["qualification"], (i["year"], i["round"]))
    return [i for i in items if latest[i["qualification"]] == (i["year"], i["round"])]


@app.get(
    "/exam/schedule",
    response_model=ExamResponse,
    operation_id="getExamSchedule",
    summary="국가자격 시험일정 조회 (원서접수·시험일·합격자 발표, 접수 상태 포함)",
    description=(
        "자격증 시험 일정을 물을 때 사용한다. 국가기술자격(정보처리기사 등, 필기/실기), 국가전문자격(청소년상담사 등, 1차/2차·필기/면접), "
        "보건의료 국가시험(간호사·의사 등 국시원)을 지원한다. 회차별 정기 접수기간과 추가(빈자리) 접수기간, 시험일, 합격자 발표일, "
        "오늘 기준 상태(접수 예정/접수 중/추가 접수 중/접수 마감/시험 종료)를 서버가 계산해 준다. 오늘 이후 일정이 먼저 정렬된다. "
        "reg_period_unsplit이 있으면 정기·추가 접수가 합쳐진 기간이므로 '시작일에 접수'를 권장할 것. "
        "국시원 데이터는 공공데이터 기준일 이후 회차가 없을 수 있으므로 data_as_of와 reason을 반드시 사용자에게 함께 안내할 것."
    ),
    dependencies=[Depends(require_key)],
)
def exam_schedule(
    name: str = Query(..., description="자격명. 예: 정보처리기사, 청소년상담사 2급, 간호사. 띄어쓰기·급수 표기(2급/Ⅱ급)는 자동 정규화되고 부분 일치도 찾는다. "
                      "특정 회차를 물으면 자격명 뒤에 붙인다(예: '전기기능장 80회', '변리사 63회') → 그 회차만 돌려주고, 없으면 조회된 회차 목록을 알려 준다."),
    year: int | None = Query(None, description=(
        f"시행 연도 (YYYY, 2000~올해+2). 연도를 모르면 비워 두면 다가오는 일정이 나옴 (오늘부터 {UPCOMING_MONTHS}개월 안의 접수 예정·접수 중·"
        "시험 예정 회차를 연도와 상관없이, 없으면 가장 최근 지난 회차). 넣으면 그 연도 일정만. "
        "회차(80회 등)는 year에 넣지 말고 name에 '80회'로 붙일 것.")),
    round: int | None = Query(None, ge=1, description="회차 번호. 연도 없이 주면 기준일 이후 가장 가까운 그 회차. 종목이 그 회차를 시행하지 않으면 status=not_held + held_rounds"),
    round_scope: Literal["only", "from", "previous"] = Query("only", description="only=그 회차만, from=그 회차부터 그해 끝까지, previous=가장 최근에 끝난 그 회차"),
    phase: Literal["필기", "실기"] | None = Query(None, description="필기 또는 실기만. 비우면 둘 다"),
    base_date: date | None = Query(None, description="기준일 YYYY-MM-DD (기본 오늘, 한국 시간). year보다 우선해 상태·다음 회차를 이 날짜로 계산"),
    ask_cost: bool = Query(False, description="사용자가 응시료·비용을 물었을 때만 true. true면 빠진 비용을 웹 검색하라는 next_action이 붙는다"),
    include_details: bool = Query(False, description="시험 당일 주의사항, 문의처를 물을 때 true. "
                                  "true면 각 항목에 notices(주의사항·별첨·문의처)를 넣는다. fee(응시수수료)·fee_raw는 항상 들어 있다."),
):
    resp = _exam_schedule(name, year, base_date, round, round_scope, phase)
    resp.notice_board_url = notice_board_url(resp.query.get("matched") or [])
    if resp.items and ask_cost:  # 비용을 물었을 때만: 빠진 응시료와 그 밖의 필수 비용은 웹 검색으로 (일정 질문엔 검색 반복을 쓰지 않음)
        site = "국시원" if "국시원" in (resp.source or "") else "큐넷"
        names = ", ".join(resp.query.get("matched") or [name])
        missing_fee = all(i.fee is None for i in resp.items)
        fee_pages = _qnet_fee_pages(resp.query.get("matched") or [name]) if missing_fee and site == "큐넷" else []
        resp.next_action = " ".join(filter(None, [
            ("응시료는 큐넷 종목 페이지의 '시험정보' 탭에 있다: fetch_page로 "
             + ", ".join(f"url={u}" for u in fee_pages)
             + " 를 sections=['수수료']로 먼저 읽을 것 (기본정보 탭 crf00503에는 수수료가 없다). "
             "거기서 찾은 필기·실기 수수료를 쓰고, 아래 웹 검색은 그 밖의 비용을 찾는 데 쓸 것.") if fee_pages else None,
            f"웹 검색 도구(naver_search, kind=web)를 한 번 호출해 queries에 "
            + (f"'{names} 응시료 {site}', " if missing_fee else "")
            + f"'{names} 자격증 발급 수수료', '{names} 필수 교육 비용'을 넣고, "
            + ("응시료와 " if missing_fee else "")
            + "응시료 외 비용(자격증 발급·출력·배송, 응시 전 필수 교육, 실기 재료비 등)을 일정과 함께 알릴 것. "
            f"공식 출처({site}, 시행기관 공고)를 우선하고 링크와 공고 연도를 붙일 것. 찾지 못한 비용은 '확인 안 됨'이라고 할 것.",
            resp.next_action]))
    body = resp.model_dump(exclude=None if include_details else {"items": {"__all__": DETAIL_FIELDS}})
    for k in ("next_action", "notice_board_url"):
        if body[k] is None:
            del body[k]
    return JSONResponse(body)


DETAIL_FIELDS = {"notices"}


def notice_board_url(matched: list[str]) -> str | None:
    """찾은 자격명 중 큐넷 국가전문자격 계열(config/notice_boards.json)에 속한 것의 공지 목록 주소. 여러 계열이면 ' / '로 잇는다."""
    names = set(matched)
    series = [q["seriescd"] for q in src.qualifications() if q["jmfldnm"] in names and q["seriescd"] in NOTICE_BOARDS]
    return " / ".join(NOTICE_BOARD_URL.format(gid=g) for g in dict.fromkeys(series)) or None


# ======================= 자격정보: 응시자격·시험과목 원문 (app/qualinfo.py) =======================
class QualSection(BaseModel):
    title: str = Field(description="항목 이름 (응시자격, 시험과목 및 배점, 취득방법, 출제경향 등)")
    by_grade: dict[str, str] | None = Field(None, description="응시자격을 급수별로 나눈 원문 {'1급': ..., '2급': ..., 'notes': 공통 참고(결격사유·학과 인정 범위 등)}")
    text: str | None = Field(None, description="급수별로 나누지 못했거나 응시자격이 아닌 항목의 원문 (HTML 제거, 표현은 원문 그대로)")


class QualItem(BaseModel):
    name: str = Field(description="종목명")
    jm_cd: str
    qual_type: str = Field(description="국가기술자격 | 국가전문자격")
    grade: str | None = Field(None, description="이 종목의 급수 (예: '2급'). by_grade에서 이 급수를 먼저 볼 것")
    page_url: str = Field(description="큐넷 종목 상세 페이지 (사용자에게 줄 링크)")
    sections: list[QualSection] = []
    grade_eligibility: "GradeEligibility | None" = Field(None, description="status=ambiguous일 때 이 후보의 응시자격 (후보 3개 이하만)")


class GradeEligibility(BaseModel):
    status: str = Field(description="ok | fetch_failed (원문을 읽지 못함: 지어내지 말고 page_url을 안내)")
    grade: str = Field(description="기술사 | 기능장 | 기사 | 산업기사 | 기능사 | 서비스분야")
    intro: str | None = Field(None, description="항목 앞 문장 (예: 다음 각 호의 어느 하나에 해당하는 사람)")
    items: list[str] = Field([], description="응시자격 항목 전체 (원문 그대로, 잘리지 않음). 하나만 해당하면 응시 가능")
    other_notes: list[str] = Field([], description="기타사항: '졸업자등'·'졸업예정자'의 정의")
    source: str = Field(description="실제로 읽은 큐넷 주소")
    page_url: str = Field(description="사용자에게 줄 큐넷 응시자격 안내 페이지")
    fetched_at: str
    official: bool = True
    reason: str | None = None


QualItem.model_rebuild()


class QualInfoResponse(BaseModel):
    status: str = Field(description="ok | no_result | api_error | invalid_input | fetch_failed | not_supported | "
                              "ambiguous (이름이 여러 종목에 걸림: items의 후보를 보고 모두 알려 주거나 어느 쪽인지 물을 것)")
    reason: str
    query: dict[str, Any]
    source: str | None = None
    data_as_of: str | None = Field(None, description="원문 갱신일. 큐넷 자격정보는 갱신일을 주지 않아 null")
    official_url: str | None = None
    fetched_at: str
    notice: str | None = Field(None, description="이 원문을 답변에 쓰는 방법 (반드시 따를 것)")
    items: list[QualItem] = []
    grade_eligibility: GradeEligibility | None = Field(
        None, description="국가기술자격 응시자격(등급별, 서비스분야는 종목별) 큐넷 원문. 응시자격 질문은 이것을 근거로 답할 것")
    next_action: str | None = Field(None, description="에이전트가 이어서 할 일")


MAX_QUAL_ITEMS = 3


@app.get(
    "/exam/qualification",
    response_model=QualInfoResponse,
    operation_id="getQualificationInfo",
    summary="자격증 응시자격·시험과목 원문 조회 (큐넷 국가기술·국가전문자격)",
    description=(
        "자격증의 응시자격(학력·전공·경력 요건, 결격사유, 관련 학과 인정 범위)이나 시험과목을 물을 때, 응시 가능 여부를 판단할 때, "
        "자격증을 추천할 때 사용한다. 큐넷 종목(정보처리기사, 청소년지도사 2급, 청소년상담사 3급 등)의 원문을 급수별로 돌려준다. "
        "notice와 next_action을 반드시 따를 것. 국시원 직종(간호사 등)·민간자격(TOEIC 등)은 no_result이므로 next_action대로 검색할 것."
    ),
    dependencies=[Depends(require_key)],
)
def qualification_info(
    name: str = Query(..., description="자격명. 예: 청소년지도사 2급, 정보처리기사. 급수를 빼면 그 계열의 급수별 종목을 최대 3개까지 돌려준다."),
    sections: str = Query("응시자격", description="쉼표로 구분한 항목: 응시자격(기본), 시험과목 및 배점, 취득방법, 출제경향, 출제기준. '전체'면 모두"),
):
    body = _qualification_info(name, sections).model_dump(exclude_none=True)
    body.setdefault("data_as_of", None)  # 갱신일이 없다는 사실 자체를 알린다 (빠뜨리지 않음)
    return JSONResponse(body)


class NcsUnit(BaseModel):
    code: str = Field(description="능력단위코드")
    name: str
    level: int | None = Field(None, description="NCS 수준 (1~8)")
    definition: str | None = None
    elements: list[str] | None = Field(None, description="능력단위요소 (with_elements=true일 때)")


class NcsDuty(BaseModel):
    duty_cd: str = Field(description="NCS 직무코드(대·중·소·세분류 8자리)")
    name: str
    path: str | None = Field(None, description="대분류 > 중분류 > 소분류 > 세분류")
    definition: str | None = Field(None, description="직무 정의")
    units: list[NcsUnit] = []


class NcsResponse(BaseModel):
    status: str = Field(description="ok | ambiguous(후보가 여럿: 이름을 보여 주고 고르게 할 것) | no_result | api_error | invalid_input")
    query: dict
    duties: list[NcsDuty] = []
    candidates: list[NcsDuty] = Field([], description="status=ambiguous일 때 후보 직무 (상세 없음)")
    reason: str | None = None
    source: str | None = None
    official_url: str | None = None
    fetched_at: str
    next_action: str | None = None


NCS_DETAIL_MAX = 3
NCS_CANDIDATES_MAX = 30


@app.get(
    "/ncs",
    response_model=NcsResponse,
    response_model_exclude_none=True,
    operation_id="getNcsInfo",
    summary="NCS 국가직무능력표준 조회 (직무 정의·능력단위·능력단위요소)",
    description=(
        "NCS, 국가직무능력표준, 직무 정의, 능력단위, 직무기술서, 공기업·공공기관 NCS 채용에서 직무에 필요한 능력을 물을 때 사용한다. "
        "직무명(예: 응용SW엔지니어링, 프로젝트관리, 회계·감사) 또는 8자리 직무코드로 공식 원문을 돌려준다. "
        "ncs.go.kr 페이지를 fetch_page로 열지 말고 이 도구를 먼저 쓸 것. status=ambiguous면 후보 이름을 보여 주고 다시 부를 것."
    ),
    dependencies=[Depends(require_key)],
)
def ncs_info(
    name: str = Query("", description="직무명(NCS 세분류 이름) 또는 그 일부. 예: 응용SW엔지니어링, 프로젝트관리"),
    duty_cd: str = Query("", description="8자리 NCS 직무코드. 주면 name보다 우선"),
    with_elements: bool = Query(False, description="능력단위요소까지 (직무 1개일 때만)"),
):
    return _ncs_info(name, duty_cd, with_elements)


class JobCandidate(BaseModel):
    name: str
    similarity: float = Field(description="검색어와 이름의 유사도 0~1")
    summary: str | None = None
    job_seq: str | int | None = Field(None, description="커리어넷 직업사전 번호")


class JobSearchResponse(BaseModel):
    status: str = Field(description="ok | no_match(관련 있는 직업 없음: next_action대로 NCS·웹 검색) | api_error | invalid_input")
    query: dict
    jobs: list[JobCandidate] = []
    dropped: list[str] = Field([], description="검색은 됐지만 검색어와 관련이 낮아 뺀 직업명 (사용자에게 제시하지 말 것)")
    reason: str | None = None
    source: str | None = None
    fetched_at: str
    next_action: str | None = None


@app.get(
    "/job/search",
    response_model=JobSearchResponse,
    response_model_exclude_none=True,
    operation_id="searchJobs",
    summary="직업 검색 (커리어넷 직업사전, 줄임말 정리·관련 없는 후보 제외)",
    description=(
        "직업명으로 직업사전을 찾는다. SW·HW 같은 줄임말을 풀어 검색하고, 검색어와 관련이 낮은 직업은 jobs에서 뺀다. "
        "status=no_match면 엉뚱한 직업을 제시하지 말고 next_action을 따를 것. "
        "'○○ 직무에 필요한 역량'처럼 NCS 직무명이면 getNcsInfo를 먼저 쓸 것."
    ),
    dependencies=[Depends(require_key)],
)
def job_search(q: str = Query(..., description="직업명 또는 직무명. 예: 소프트웨어 개발자, 응용SW엔지니어링")):
    return _job_search(q)


def _job_search(q: str, fetch=None) -> JobSearchResponse:
    from app import jobsearch as J
    now = datetime.now(src.KST).isoformat(timespec="seconds")
    query = {"q": q, "searched": J.search_terms(q)}
    if not q.strip():
        return JobSearchResponse(status="invalid_input", query=query, fetched_at=now, reason="q가 비어 있습니다.")
    fallback = (f"getNcsInfo(name='{q.strip()}')로 NCS 직무를 먼저 찾고, 없으면 naver_search(kind=web)로 '{J.expand(q)} 직무 역량'을 검색할 것. "
                "검색되지 않은 직업명을 지어내거나 관련 낮은 직업을 대신 제시하지 말 것.")
    try:
        keep, drop = J.search(q, fetch)
    except src.ApiError as e:
        return JobSearchResponse(status="api_error", query=query, fetched_at=now, reason=f"커리어넷 API {e.korean()}", next_action=fallback)
    names = [d["name"] for d in drop][:20]
    if not keep:
        return JobSearchResponse(status="no_match", query=query, fetched_at=now, dropped=names, source=J.SOURCE, next_action=fallback,
                                 reason=f"'{q}'과 관련 있는 직업을 직업사전에서 찾지 못했습니다" + (f" (관련 낮아 뺀 후보 {len(drop)}개)" if drop else "") + ".")
    return JobSearchResponse(status="ok", query=query, fetched_at=now, jobs=[JobCandidate(**k) for k in keep[:10]], dropped=names,
                             source=J.SOURCE, reason=f"관련 직업 {len(keep)}개 (유사도 {J.MIN_SIMILARITY} 이상).")


def _ncs_info(name: str, duty_cd: str = "", with_elements: bool = False) -> NcsResponse:
    from app import ncs as N
    now = datetime.now(src.KST).isoformat(timespec="seconds")
    query = {"name": name, "duty_cd": duty_cd, "with_elements": with_elements}
    search_next = f"웹 검색 도구로 'NCS {name or duty_cd} 직무기술서'를 찾되, 공식 출처(ncs.go.kr·채용 기관 공고)만 근거로 쓸 것."
    duty_cd = duty_cd.strip()
    if duty_cd and not re.fullmatch(r"\d{8}", duty_cd):
        return NcsResponse(status="invalid_input", query=query, fetched_at=now, reason="duty_cd는 8자리 숫자입니다.")
    if not duty_cd and not N._norm(name):
        return NcsResponse(status="invalid_input", query=query, fetched_at=now, reason="name 또는 duty_cd가 필요합니다.")
    try:
        found = [{"duty_cd": duty_cd, "name": "", "path": None}] if duty_cd else N.find_duties(name)
        if not found:
            return NcsResponse(status="no_result", query=query, fetched_at=now, next_action=search_next, source=N.SOURCE,
                               reason=f"'{name}'과 맞는 NCS 직무(세분류)가 없습니다. 더 짧은 직무명이나 분류명으로 다시 부를 수 있습니다.")
        if len(found) > NCS_DETAIL_MAX:
            return NcsResponse(status="ambiguous", query=query, fetched_at=now, source=N.SOURCE, official_url=N.PAGE,
                               candidates=[NcsDuty(**f) for f in found[:NCS_CANDIDATES_MAX]],
                               reason=f"'{name}'에 맞는 직무가 {len(found)}개입니다" + (f" (앞 {NCS_CANDIDATES_MAX}개만)" if len(found) > NCS_CANDIDATES_MAX else "") + ".",
                               next_action="후보 이름을 보여 주고 사용자가 고르면 그 duty_cd로 다시 부를 것.")
        duties = []
        for f in found:
            d = N.duty_detail(f["duty_cd"], with_elements and len(found) == 1)
            if d:
                duties.append(NcsDuty(**{**d, "path": f["path"]}))
    except src.ApiError as e:
        return NcsResponse(status="api_error", query=query, fetched_at=now, reason=f"NCS API {e.korean()}", next_action=search_next)
    if not duties:
        return NcsResponse(status="no_result", query=query, fetched_at=now, next_action=search_next, source=N.SOURCE,
                           reason=f"직무코드 {duty_cd or ', '.join(f['duty_cd'] for f in found)}의 정보가 없습니다.")
    return NcsResponse(status="ok", query=query, fetched_at=now, duties=duties, source=N.SOURCE, official_url=N.PAGE,
                       reason=f"{', '.join(d.name for d in duties)}: 능력단위 {sum(len(d.units) for d in duties)}개.")


def _qnet_fee_pages(names: list[str]) -> list[str]:
    """큐넷 국가기술·전문자격 종목의 수수료 탭 주소 (종목 코드를 찾은 것만, 최대 MAX_QUALS개)."""
    pages = []
    for n in names:
        try:
            cands = [c for c in find_candidates(n, set(), set()) if c.get("qual") and c["name"] == n]
        except Exception:  # 종목 목록을 못 읽어도 일정 응답은 그대로 돌려준다
            cands = []
        for c in cands:
            url = QNET_FEE_PAGE.format(jm=c["qual"]["jmcd"])
            if url not in pages:
                pages.append(url)
    return pages[:MAX_QUALS]


def _qualification_info(name: str, sections: str) -> QualInfoResponse:
    from app import qualinfo as Q
    titles = () if sections.strip() == "전체" else tuple(dict.fromkeys(t.strip() for t in sections.split(",") if t.strip())) or Q.DEFAULT_SECTIONS
    query = {"name": name, "sections": list(titles) or ["전체"]}
    now = datetime.now(src.KST).isoformat(timespec="seconds")
    search_next = (f"웹 검색 도구(naver_search, kind=web)로 '{name} 응시자격'과 '{name} 시행기관 응시자격 공고'를 검색해 "
                   "공식 출처(시행기관·정부 부처·법령)를 우선해 답할 것. 링크는 검색 결과의 실제 주소만 쓸 것.")
    if not S.normalize(name)[0]:
        return QualInfoResponse(status="invalid_input", reason="자격명(name)이 비어 있습니다.", query=query, fetched_at=now)
    grade = Q.grade_of(name) if "응시자격" in titles else None
    if grade and re.sub(r"\s+", "", name) == grade:  # '기사'·'산업기사' 등급 이름 그 자체: 종목을 찾지 않고 그 등급의 응시자격
        query["grade"] = grade
        return _grade_response(grade, None, query, now)
    cands = [c for c in find_candidates(name, set(), set()) if c.get("qual")]
    query["matched"] = sorted({c["name"] for c in cands})
    if grade and any(c["qual"]["qualgbnm"] == "국가기술자격" for c in cands):
        # 국가기술자격 응시자격은 등급별 큐넷 원문 (종목 데이터에는 응시자격 항목이 없다)
        query["grade"] = grade
        return _grade_response(grade, [c["qual"] for c in cands][:MAX_QUAL_ITEMS], query, now)
    tech = [c["qual"] for c in cands if c["qual"]["qualgbnm"] == "국가기술자격"]
    if "응시자격" in titles and tech:
        # 등급 접미사가 없는 국가기술자격(직업상담사 2급 등)은 서비스분야 표에서 그 종목 행만. 후보가 여럿이면 표에서 못 골라 fetch_failed
        query["grade"] = "서비스분야"
        if len(tech) > 1:
            return _ambiguous_response(tech, query, now)
        return _grade_response("서비스분야", tech, query, now, name=tech[0]["jmfldnm"])
    if not cands:
        return QualInfoResponse(status="no_result", query=query, fetched_at=now, next_action=search_next,
                                reason=f"'{name}'을 큐넷 종목(국가기술자격·국가전문자격)에서 찾지 못했습니다. "
                                       "국시원 직종(간호사 등)·민간자격은 이 도구에 없습니다.")
    if len(query["matched"]) > MAX_QUALS:
        return QualInfoResponse(status="no_result", query=query, fetched_at=now,
                                reason=f"'{name}'과 부분 일치하는 자격이 {len(query['matched'])}개라 범위를 좁혀야 합니다. "
                                       f"후보 예: {', '.join(query['matched'][:10])}")
    items, found, missing = [], None, []
    for q in [c["qual"] for c in cands][:MAX_QUAL_ITEMS]:  # 같은 계열이어도 급수마다 원문이 다르다 (종목마다 조회)
        try:
            got = Q.lookup(q, titles)
        except src.ApiError as e:
            return QualInfoResponse(status="api_error", reason=f"큐넷 자격정보 API {e.korean()}", query=query, fetched_at=now,
                                    official_url="https://www.q-net.or.kr", next_action=search_next)
        if not got:
            missing.append(f"{q['jmfldnm']}(있는 항목: {', '.join(Q.available(q)) or '없음'})")
            continue
        found = found or got
        m = re.match(r"^([1-3])급", q["jmfldnm"])
        items.append(QualItem(name=q["jmfldnm"], jm_cd=q["jmcd"], qual_type=q["qualgbnm"],
                              grade=m.group(0) if m else None, page_url=got["page_url"],
                              sections=[QualSection(**sec) for sec in got["sections"]]))
    if not items and "응시자격" in titles and all(c["qual"]["qualgbnm"] == "국가전문자격" for c in cands):
        return QualInfoResponse(status="not_supported", query=query, fetched_at=now, next_action=search_next,
                                reason="국가전문자격 응시자격은 이 도구의 등급별 원문 조회 대상이 아닙니다 (큐넷 종목 원문에도 없음).")
    if not items:
        return QualInfoResponse(status="no_result", query=query, fetched_at=now, next_action=search_next,
                                reason=f"요청한 항목({', '.join(titles) or '전체'})이 원문에 없습니다: {'; '.join(missing)}")
    names = ", ".join(i.name for i in items)
    return QualInfoResponse(
        status="ok", query=query, fetched_at=now, items=items,
        reason=f"{names}의 {', '.join(titles) or '전체'} 원문 {len(items)}건." + (f" 없음: {'; '.join(missing)}" if missing else ""),
        source=found["source"], data_as_of=found["data_as_of"], official_url=items[0].page_url,
        notice=found["notice"], next_action=found["next_action"].format(name=items[0].name if len(items) == 1 else name.strip()))


AMBIGUOUS_DETAIL_MAX = 3


def _ambiguous_response(quals: list[dict], query: dict, now: str) -> QualInfoResponse:
    """'직업상담사'처럼 여러 종목(1급·2급)에 걸리면 후보 목록. 3개 이하면 후보마다 서비스분야 표의 그 행도 넣는다."""
    from app import qualinfo as Q
    detail = len(quals) <= AMBIGUOUS_DETAIL_MAX
    items = [QualItem(name=q["jmfldnm"], jm_cd=q["jmcd"], qual_type=q["qualgbnm"], grade="서비스분야",
                      page_url=Q.QNET_PAGE.format(jm_cd=q["jmcd"]),
                      grade_eligibility=GradeEligibility(**Q.grade_eligibility("서비스분야", q["jmfldnm"])) if detail else None)
             for q in quals]
    names = ", ".join(i.name for i in items)
    return QualInfoResponse(
        status="ambiguous", query=query, fetched_at=now, items=items, source="큐넷 응시자격별 안내 (한국산업인력공단)",
        official_url=Q.GRADE_PAGE.format(code=Q.GRADE_CODES["서비스분야"][0], tab=Q.GRADE_CODES["서비스분야"][1]),
        reason=f"이름이 {len(items)}개 종목에 걸립니다: {names}.",
        next_action=("후보마다 items[].grade_eligibility의 응시자격을 함께 알려 주거나, 어느 종목인지 사용자에게 물을 것. "
                     "응시자격을 지어내지 말 것." if detail else f"후보가 많아 응시자격은 넣지 않았습니다. 어느 종목인지 사용자에게 물을 것 ({names})."),
        notice=GRADE_NOTICE)


GRADE_NOTICE = ("응시자격은 이 grade_eligibility 원문(큐넷 응시자격별 안내)을 근거로 답할 것. items 중 하나만 해당하면 응시할 수 있고, "
                "'졸업자등'·'졸업예정자'의 뜻은 other_notes를 따를 것. 출처는 page_url을 한 번 밝힐 것. 종목에 따라 다른 조건이 있으면 최신 시행계획 공고를 확인하게 할 것.")


def _grade_response(grade: str, quals: list[dict] | None, query: dict, now: str, name: str | None = None) -> QualInfoResponse:
    from app import qualinfo as Q
    ge = GradeEligibility(**Q.grade_eligibility(grade, name))
    items = [QualItem(name=q["jmfldnm"], jm_cd=q["jmcd"], qual_type=q["qualgbnm"], grade=grade,
                      page_url=Q.QNET_PAGE.format(jm_cd=q["jmcd"])) for q in quals or []]
    if ge.status != "ok":
        return QualInfoResponse(status="fetch_failed", query=query, fetched_at=now, items=items, grade_eligibility=ge,
                                official_url=ge.page_url, reason=f"큐넷 {name or grade} 응시자격 원문을 읽지 못했습니다." + (" (서비스분야 표에서 그 종목 한 행을 찾지 못함)" if name else ""),
                                next_action=f"응시자격을 지어내지 말고 큐넷 응시자격 안내({ge.page_url})를 확인하라고 안내할 것.")
    names = ", ".join(i.name for i in items) or grade
    return QualInfoResponse(status="ok", query=query, fetched_at=now, items=items, grade_eligibility=ge,
                            reason=f"{names}: {grade} 응시자격 원문 {len(ge.items)}항목 (큐넷 응시자격별 안내).",
                            source="큐넷 응시자격별 안내 (한국산업인력공단)", official_url=ge.page_url, notice=GRADE_NOTICE)


ALWAYS_GUIDE = "상시검정 종목이라 정해진 회차 일정이 없음. 공식 접수 페이지에서 원하는 날짜·시험장을 골라 접수"


def always_open_data() -> dict:
    """data/always_open.json: 시행계획 공고·대한상공회의소 시행일정에서 뽑은 상시검정 종목 (scripts/extract_always_open.py)."""
    return json.loads((ROOT / "data" / "always_open.json").read_text(encoding="utf-8"))


def _always_open(name: str) -> tuple[str, AlwaysOpen] | None:
    """자격명이 상시검정 종목이면 (종목명, 안내). 급수 표기·띄어쓰기는 무시 ('컴퓨터활용능력 1급' → 컴퓨터활용능력)."""
    key = S.normalize(S.split_name(name)[0])[0]
    for d in always_open_data().values():
        for n in d["names"]:
            if S.normalize(n)[0] == key:
                return n, AlwaysOpen(agency=d["agency"], apply_url=d["apply_url"], guide=ALWAYS_GUIDE,
                                     also_regular=n in d.get("also_regular", []), source=d["source"],
                                     source_url=d["source_url"], note=d.get("note"))
    return None


ESTIMATE_NOTE = "작년 일정 기준 예상, 공식 공고 전이라 확정 아님"
ENDED = ("시험 종료", None)


def _exam_schedule(name: str, year: int | None, base_date: date | None = None, rnd: int | None = None,
                   scope: str = "only", phase: str | None = None) -> ExamResponse:
    """base_date(기본 오늘) 기준. rnd가 있으면 그 회차를, 없으면 기존처럼 연도/다가오는 일정을 돌려준다.
    공식 일정이 없으면 최신 연도 일정을 1년 뒤로 옮겨 추정(status=estimated)으로 붙인다."""
    today = base_date or datetime.now(src.KST).date()
    if (ao := _always_open(name)) and not ao[1].also_regular:  # 상시 전용 종목: 날짜 일정 대신 접수 안내
        n, info = ao
        resp = _resp("always_open", f"{n}은(는) 상시검정 종목입니다({info.agency}). {ALWAYS_GUIDE}. 출처: {info.source}.",
                     {"name": name, "matched": [n]})
        resp.source, resp.official_url, resp.always_open, resp.base_date = info.source, info.source_url, info, today.isoformat()
        return resp
    if base_date is not None:
        year = None  # 기준일이 연도보다 우선
    if rnd is None:
        resp = _by_year(name, year, today)
        if resp.status == "ok" and not _upcoming(resp.items) and (year is None or "next_year" in resp.query):
            _add_estimate(resp, name, today)
    else:
        resp = _by_round(name, year, today, rnd, scope)
    if phase and resp.items:
        resp.items = [i for i in resp.items if i.phase == phase]
        resp.query["phase"] = phase
        if not resp.items and resp.status != "not_held":
            resp.status, resp.reason = "no_result", resp.reason + f" 그중 {phase} 일정은 없습니다."
    resp.base_date = today.isoformat()
    if ao:  # 정기·상시 병행 종목: 정기 일정 + 상시 안내
        resp.always_open = ao[1]
        resp.reason += f" 이 종목은 정기검정과 함께 상시검정도 시행합니다({ao[1].agency}, {ao[1].source})."
    if resp.held_rounds is None:
        resp.held_rounds = _held(resp, today)
    _summarize(resp)
    return resp


def _held(resp: ExamResponse, today: date) -> list[int] | None:
    """시행계획 공고 '종목별 시행회' 표에서 찾은 그 종목의 시행 회차 (종목이 하나일 때만, 못 찾으면 None)."""
    names = {i.qualification for i in resp.items} or set(resp.query.get("matched") or [])
    if len(names) != 1:
        return None
    for y in (today.year + 1, today.year, today.year - 1):
        held = ((tech_plan(y) or {}).get("held") or {}).get(next(iter(names)))
        if held is not None:
            return held
    return None


def _upcoming(items) -> list:
    return [i for i in items if i.status not in ENDED]


def _rounds(items) -> list[tuple]:
    return list(dict.fromkeys((i.year, i.round) for i in items))


def _summarize(resp: ExamResponse) -> None:
    """회차별 요약: 모든 단계가 시험 종료면 지난 회차, 아니면 가장 가까운 것이 다음 회차. 상태도 근거에 맞춘다."""
    for i in resp.items:  # 공공데이터·공고문 항목은 공식, 링크가 없으면 응답의 공식 사이트
        i.basis = i.basis or "공식"
        i.source_url = i.source_url or (resp.official_url or "").split(" / ")[0] or None
    basis = {(i.year, i.round): i.basis for i in resp.items}
    ended = [k for k in _rounds(resp.items) if all(i.status in ENDED for i in resp.items if (i.year, i.round) == k)]
    resp.ended_rounds = [RoundSummary(year=y, round=r, basis=basis[(y, r)]) for y, r in sorted(ended, reverse=True)]
    nxt = sorted(k for k in _rounds(_upcoming(resp.items)))
    resp.next_round = RoundSummary(year=nxt[0][0], round=nxt[0][1], basis=basis[nxt[0]]) if nxt else None
    if resp.status == "ok" and resp.next_round:
        resp.status = {"추정": "estimated", "부분 확인": "partially_confirmed"}.get(resp.next_round.basis, "ok")


def _estimate(name: str, today: date) -> tuple[list[dict], int] | None:
    """가장 최근 연도(공식·공고)의 국가기술자격 일정을 1년 뒤로 옮긴 추정 항목. 추정할 게 없으면 None."""
    for y in (today.year + 1, today.year, today.year - 1):
        r = _exam_schedule_year(name, y, today)
        base = [i.model_dump() for i in r.items if i.source_type in ("tech", "tech_plan")]
        if r.status == "ok" and base:
            if y + 1 > today.year + 2:
                return None
            if _exam_schedule_year(name, y + 1, today).items:  # 다음 해 일정이 이미 있으면 추정하지 않는다
                return None
            out = []
            for i in base:  # shortcut: 2월 29일은 그대로 옮기면 없는 날짜, 기술자격 시험일에 없어 무시
                j = json.loads(re.sub(r'"(\d{4})-(\d\d-\d\d)"', lambda m: f'"{int(m[1]) + 1}-{m[2]}"',
                                      json.dumps(i, ensure_ascii=False)))
                j.update(year=y + 1, basis="추정", based_on_year=y, data_as_of=i["data_as_of"],
                         note=ESTIMATE_NOTE, notices=None)
                j["status"] = S.compute_status(j, today)
                out.append(j)
            return out, y
    return None


def _add_estimate(resp: ExamResponse, name: str, today: date) -> bool:
    got = _estimate(name, today)
    if not got:
        return False
    est, y = got
    resp.items = [ExamItem(**i) for i in est] + resp.items
    resp.query["estimated_from"] = y
    resp.reason += f" 공식 일정이 아직 없어 {y}년 일정 기준으로 {y + 1}년 일정을 추정해 붙였습니다({ESTIMATE_NOTE})."
    resp.next_action = None
    return True


def _by_round(name: str, year: int | None, today: date, rnd: int, scope: str) -> ExamResponse:
    """rnd회: only=가장 가까운 다가오는 회(연도 지정 시 그해), from=그 회부터 그해 끝까지, previous=가장 최근 끝난 회."""
    years = [year] if year is not None else [today.year - 1, today.year, today.year + 1]
    pool, base = [], None
    for y in years:
        r = _exam_schedule_year(name, y, today)
        if r.status == "ok":
            pool += r.items
            base = base or r
        elif r.status in ("invalid_input", "api_error") or (r.status == "no_result" and "matched" not in r.query):
            return r
    if base is None:
        return _exam_schedule_year(name, year, today)
    if year is None and not _upcoming(pool) and (est := _estimate(name, today)):
        pool = [ExamItem(**i) for i in est[0]] + pool
    query = dict(base.query, year=year, round=rnd, round_scope=scope)
    names = ", ".join(query.get("matched") or [name])
    latest = max(i.year for i in pool if i.basis != "추정") if any(i.basis != "추정" for i in pool) else None
    held = sorted({i.round for i in pool if i.year == latest and i.round is not None})
    keys = sorted({k for k in _rounds(pool) if k[1] == rnd})
    if not keys:
        resp = _resp("not_held", f"{names}은(는) {rnd}회를 시행하지 않습니다. 시행 회차: "
                     f"{', '.join(f'{r}회' for r in held) or '없음'} ({latest}년 기준).", query)
        resp.held_rounds = held
        resp.source, resp.official_url, resp.data_as_of = base.source, base.official_url, base.data_as_of
        return resp
    ended = [k for k in keys if all(i.status in ENDED for i in pool if (i.year, i.round) == k)]
    if scope == "previous":
        pick = ended[-1] if ended else None
    else:
        pick = next((k for k in keys if k not in ended), keys[-1])
    if pick is None:
        resp = _resp("no_result", f"{names}의 {rnd}회 중 {today.isoformat()} 기준으로 끝난 회차가 데이터에 없습니다.", query)
        resp.source, resp.official_url = base.source, base.official_url
        return resp
    if scope == "from":
        items = [i for i in pool if i.year == pick[0] and (i.round or 0) >= rnd]
    else:
        items = [i for i in pool if (i.year, i.round) == pick]
    what = {"only": f"{pick[0]}년 {rnd}회", "from": f"{pick[0]}년 {rnd}회부터", "previous": f"가장 최근에 끝난 {rnd}회({pick[0]}년)"}[scope]
    reason = f"{names}의 {what} 일정 {len(items)}건. 상태는 {today.isoformat()} 기준."
    if any(i.basis == "추정" for i in items):
        reason += f" 추정 항목은 {ESTIMATE_NOTE}."
    resp = _resp("ok", reason, query, items=items)
    resp.source, resp.official_url, resp.data_as_of = base.source, base.official_url, base.data_as_of
    return resp


def _by_year(name: str, year: int | None, today: date) -> ExamResponse:
    """연도를 지정했는데 그해 일정이 모두 끝났으면(진행 중·예정 0건) 다음 해 일정도 찾아 붙인다."""
    resp = _exam_schedule_year(name, year, today)
    if year is None or resp.status != "ok" or "round" in resp.query:
        return resp
    if any(i.status not in ("시험 종료", None) for i in resp.items):
        return resp
    nxt_year = year + 1
    nxt = _exam_schedule_year(name, nxt_year, today) if nxt_year <= today.year + 2 else None
    if nxt is not None and nxt.status == "ok":
        resp.items += nxt.items
        resp.query["next_year"] = {"year": nxt_year, "status": "included", "count": len(nxt.items)}
        resp.reason += f" {year}년 일정이 모두 끝나 {nxt_year}년 일정 {len(nxt.items)}건도 함께 붙였습니다 ({nxt_year}년 출처: {nxt.source})."
        for k in ("source", "official_url", "data_as_of"):
            vals = [v for v in (getattr(resp, k), getattr(nxt, k)) if v]
            setattr(resp, k, " / ".join(dict.fromkeys(" / ".join(vals).split(" / "))) or None)
    else:
        resp.query["next_year"] = {"year": nxt_year, "status": "not_available"}
        resp.reason += (f" {year}년 일정이 모두 끝났고, {nxt_year}년 일정은 아직 공공데이터·공고 데이터에 없습니다"
                        f"{f' ({nxt.reason})' if nxt is not None and nxt.status != 'no_result' else ''}.")
    return resp


def _exam_schedule_year(name: str, year: int | None, today: date | None = None) -> ExamResponse:
    today = today or datetime.now(src.KST).date()
    horizon = _horizon(today)
    full_name = name
    name, name_year, rnd = S.split_name(name)  # '기능장 80회' → 회차 80, '기능장 2026년' → 연도 2026
    if year is None:
        year = name_year
    query = {"name": full_name, "year": year, "today": today.isoformat()}
    if rnd is not None:
        query["round"] = rnd
    if year is None:
        query["range"] = {"start": today.isoformat(), "end": horizon.isoformat()}
    if not S.normalize(name)[0]:
        return _resp("invalid_input", "자격명(name)이 비어 있습니다.", query)
    if year is not None and not 2000 <= year <= today.year + 2:
        return _resp("invalid_input", f"year는 2000~{today.year + 2} 사이여야 합니다.", query)
    years = [year] if year is not None else list(range(today.year, horizon.year + 1))
    scope = (f"{year}년" if year is not None
             else f"{years[0]}~{years[-1]}년" if rnd is not None  # 회차 지정 시엔 지난 회차도 남긴다
             else f"다가오는({today.isoformat()}~{horizon.isoformat()})")

    docs = {d["file"]: d for d in src.announcements()}
    announce_items = {f: S.from_announcement(d) for f, d in docs.items()}
    announce_names = {i["qualification"] for its in announce_items.values() for i in its if i["qualification"]}

    errors, used, items = [], [], []
    kuksiwon_data = None
    kk_names = set(n for n, s in CATEGORIES.items() if s == "kuksiwon")
    cands = find_candidates(name, kk_names, announce_names)
    if not cands:  # 매핑에 없으면 국시원 실데이터의 직종명까지 확인 (기술/전문자격은 종목 목록 전체가 이미 검색됨)
        try:
            kuksiwon_data = src.kuksiwon_rows()
            cands = find_candidates(name, {S.kuksiwon_name(r.get("직종"))[0] for r in kuksiwon_data}, announce_names)
        except src.ApiError as e:
            errors.append(("kuksiwon", e))
    query["matched"] = sorted({c["name"] for c in cands})
    if len(query["matched"]) > MAX_QUALS:
        return _resp("no_result", f"'{name}'과 부분 일치하는 자격이 {len(query['matched'])}개라 범위를 좁혀야 합니다. "
                     f"후보 예: {', '.join(query['matched'][:10])}", query)
    if not cands:
        if errors:
            return _resp("api_error", f"'{name}' 검색 중 국시원 API {errors[0][1].korean()}", query, ["kuksiwon"])
        return _resp("no_result", f"'{name}'과 일치하는 자격을 국가기술자격·국가전문자격 종목 목록과 국시원 직종에서 찾지 못했습니다. "
                     "공식 자격명(예: '정보처리기사', '청소년상담사 2급')으로 다시 검색해 보세요.", query)

    def collect(years: list[int]) -> list[dict]:
        nonlocal kuksiwon_data
        out = []
        for kind in ("tech", "pro", "kuksiwon", "announcement"):
            group = [c for c in cands if c["source"] == kind]
            if not group:
                continue
            try:
                if kind == "tech":
                    for c in group:
                        q = c["qual"]
                        for y in years:
                            got = S.from_tech(src.tech_rows(y, q["jmcd"]), q["jmfldnm"], q["seriesnm"])
                            for i in got:
                                i.update(basis="공식", source_url=QNET_JM_PAGE.format(jm=q["jmcd"]))
                            if not got and (plan := tech_plan(y)):
                                # 그해 공공데이터가 없으면 시행계획 공고로. 종목 회차를 공고에서 못 찾으면 작년 시행 회차에만 붙인다
                                last = {i["round"] for i in S.from_tech(src.tech_rows(y - 1, q["jmcd"]), q["jmfldnm"], q["seriesnm"])} - {None}
                                got = S.from_tech_plan(plan, q["jmfldnm"], q["seriesnm"], sorted(last) or None)
                            out += got
                elif kind == "pro":
                    out += _pro_items(group, years)
                elif kind == "kuksiwon":
                    kuksiwon_data = kuksiwon_data or src.kuksiwon_rows()
                    wanted = {c["name"] for c in group}
                    rows = [r for r in kuksiwon_data if S.kuksiwon_name(r.get("직종"))[0] in wanted and S._int(r.get("연도")) in years]
                    for i in S.from_kuksiwon(rows):
                        i["data_as_of"] = src.KUKSIWON_AS_OF
                        out.append(i)
                else:
                    wanted = {c["name"] for c in group}
                    for f, its in announce_items.items():
                        got = [dict(i) for i in its if i["qualification"] in wanted and i["year"] in (*years, None)]
                        for i in got:
                            i["source_type"] = f"announcement:{f}"
                        out += got
            except src.ApiError as e:
                errors.append((kind, e))
        return out

    items = collect(years)
    if year is None and not items:  # 연초처럼 올해 지난 회차도 아직 없으면 작년까지 봐서 '가장 최근 지난 회차'를 찾는다
        items = collect([today.year - 1])
    for i in items:
        if i["source_type"] in ("tech", "pro") and not i["data_as_of"]:
            i["data_as_of"] = today.isoformat()

    items, dropped = S.choose_sources(items, today)
    used = list(dict.fromkeys(i["source_type"] for i in items)) or [c["source"] for c in cands if c["source"] in SOURCES]
    used = [f"tech_plan:{next(i['year'] for i in items if i['source_type'] == 'tech_plan')}" if u == "tech_plan" else u for u in used]
    for i in items:
        if i["source_type"].startswith("announcement:"):
            i["source_type"] = "announcement"
    used_keys = used
    items = S.finalize(items, today)
    if rnd is not None and items:
        found = sorted({i["round"] for i in items if i["round"] is not None})
        items = [i for i in items if i["round"] == rnd]
        if not items:
            return _resp("no_result", f"{', '.join(query['matched'])}의 {scope} 일정에서 요청한 {rnd}회 일정 없음. "
                         f"조회된 회차: {', '.join(f'{r}회' for r in found) or '없음'}.", query, used_keys, docs=docs)
    past_only = False
    if year is None and rnd is None and items:
        up = [i for i in items if _is_upcoming(i, today.isoformat(), horizon.isoformat())]
        past_only = not up
        items = up or _latest_past(items)
    names = ", ".join(query["matched"])
    err_txt = "; ".join(f"{SOURCES[s][0] if s in SOURCES else '공고문'} {e.korean()}" for s, e in errors)
    if not items and errors and len(errors) >= len({c["source"] for c in cands}):
        return _resp("api_error", f"{names} {scope} 일정 조회 실패 — {err_txt}", query, [s for s, _ in errors], docs=docs)
    if not items:
        reason = f"{names}의 {scope} 일정이 데이터에 없습니다."
        if "kuksiwon" in used_keys:
            reason += f" 국시원 공공데이터는 {src.KUKSIWON_AS_OF} 기준이라 그 이후 공고된 회차는 없을 수 있습니다. 국시원 누리집에서 시행계획 공고를 확인하세요."
        elif year is not None:
            reason += " 다른 연도(year)로 조회하거나 year를 비워 다가오는 일정을 조회해 보세요."
        if errors:
            reason += f" (일부 조회 실패: {err_txt})"
        return _resp("no_result", reason, query, used_keys, docs=docs)

    upcoming = sum(1 for i in items if i["status"] not in ("시험 종료", None))
    if past_only:
        reason = (f"{names}의 다가오는 일정({today.isoformat()}~{horizon.isoformat()})이 데이터에 없어 가장 최근 지난 회차 "
                  f"{len(items)}건을 표시합니다. 다음 회차 일정은 아직 공고·등록되지 않았을 수 있습니다.")
    else:
        reason = f"{names}의 {scope} 일정 {len(items)}건 (진행 중·예정 {upcoming}건)."
    reason += f" 상태는 {today.isoformat()} 기준 정기 접수기간으로 계산."
    if "kuksiwon" in used_keys:
        reason += f" 국시원 데이터는 {src.KUKSIWON_AS_OF} 기준입니다."
        if not upcoming:
            reason += " 다음 회차는 기준일 이후 공고되어 아직 데이터에 없을 수 있으니 국시원 누리집의 시행계획 공고를 확인하세요."
    if any(i["reg_period_unsplit"] for i in items):
        reason += " 일부 접수기간은 정기·추가 접수가 합쳐져 있어 reg_period_unsplit으로 표시했습니다."
    if dropped:
        reason += " 출처 선택: " + "; ".join(dropped)
    if errors:
        reason += f" 일부 조회 실패: {err_txt}"
    resp = _resp("ok", reason, query, used_keys, items, docs=docs)
    if past_only:
        resp.next_action = (f"다가오는 일정이 없어 지난 회차를 보여 줌. 웹 검색 도구(naver_search, kind=web)로 '{names} 다음 회차 시험 일정 공고'를 "
                            "검색해 다음 회차 공고 여부를 확인하고, 공식 출처(큐넷·시행기관 공고) 기준으로 답할 것. 찾지 못하면 아직 공고 전일 수 있다고 안내할 것.")
    return resp


# ======================= /training/search =======================
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from datetime import date, timedelta  # noqa: E402

from app import training as T  # noqa: E402

REGIONS = json.loads((ROOT / "config" / "regions.json").read_text(encoding="utf-8"))["regions"]
_methods_cfg = json.loads((ROOT / "config" / "training_methods.json").read_text(encoding="utf-8"))
METHODS, DELIVERY_ORDER = _methods_cfg["methods"], _methods_cfg["delivery_order"]
TRAINING_SOURCE = ("고용24 국민내일배움카드 훈련과정 목록·상세 API", "https://www.work24.go.kr")
TRAINING_TYPES = json.loads((ROOT / "config" / "training_types.json").read_text(encoding="utf-8"))


class NewsItem(BaseModel):
    title: str = Field(description="기사 제목")
    url: str = Field(description="기사 원문 링크 (언론사)")
    naver_url: str | None = Field(None, description="네이버 뉴스 링크 (원문과 다를 때)")
    press: str = Field(description="언론사 (원문 도메인 기준. 이름을 모르면 도메인)")
    published_at: str = Field(description="발행 시각 (Asia/Seoul, ISO 8601)")
    summary: str = Field(description="짧은 요약 (네이버 검색 결과 발췌, 120자 이내). 본문 아님")
    category: str = Field(description="분류 key (config/news_categories.json)")


class NewsResponse(BaseModel):
    status: str = Field(description="ok | no_result | api_error | invalid_input")
    reason: str = Field(description="무엇을 어떤 조건으로 찾았는지, 실패했다면 왜인지 (한국어)")
    query: dict[str, Any] = Field(description="실제 적용된 조건")
    source: str | None = None
    data_as_of: str | None = Field(None, description="데이터 기준 시각 (조회 시각. 캐시면 캐시를 만든 시각)")
    official_url: str | None = None
    fetched_at: str
    cached: bool = Field(False, description="true면 1시간 캐시에서 나온 결과")
    items: list[NewsItem] = []


NEWS_SOURCE = ("네이버 뉴스 검색", "https://news.naver.com")


def _nresp(status, reason, query, items=(), as_of=None, cached=False):
    return NewsResponse(status=status, reason=reason, query=query, source=NEWS_SOURCE[0], data_as_of=as_of,
                        official_url=NEWS_SOURCE[1], fetched_at=datetime.now(src.KST).isoformat(timespec="seconds"),
                        cached=cached, items=list(items))


@app.get(
    "/news/search",
    response_model=NewsResponse,
    operation_id="searchNews",
    summary="관심 키워드 뉴스 검색 (분류별: 기술·정책·최근 트렌드)",
    description=(
        "관심 분야의 최근 뉴스를 물을 때 사용한다. keyword와 분류(category)로 네이버 뉴스를 찾아 제목·링크·언론사·발행 시각·짧은 요약만 "
        "최신순으로 준다(본문 없음). 같은 기사와 거의 같은 제목은 하나만 남기고, 연예·스포츠 모음과 키워드가 없는 기사는 뺀다. "
        "키워드·분류·기간별로 1시간 캐시한다. 기사 내용을 평가하거나 예측하지 말고 제목·언론사·링크를 그대로 전달할 것."
    ),
    dependencies=[Depends(require_key)],
)
def news_search(
    keyword: str = Query(..., description="관심 키워드. 예: 인공지능, 데이터 분석, 청년 일자리"),
    category: str = Query("tech", description="분류 key: " + ", ".join(f"{k}={v['label']}" for k, v in NEWS.CATEGORIES.items())),
    days: int = Query(NEWS.CONFIG["default_days"], description=f"최근 며칠 기사 (1~{NEWS.CONFIG['max_days']})"),
    limit: int = Query(NEWS.CONFIG["default_limit"], description=f"최대 기사 수 (1~{NEWS.CONFIG['max_limit']})"),
    agent_token: str = Query("", description="사용자 확인용 토큰 (있으면). Dify에서 시작 변수 agent_token으로 고정. "
                             "이 도구를 쓴 뒤 노션에 새로 저장하는 작업은 사람 확인을 한 번 더 받는다"),
):
    _mark_web_tool(agent_token, "searchNews")
    kw = " ".join((keyword or "").split())
    query = {"keyword": kw, "category": category, "days": days, "limit": limit}
    if not kw or len(kw) > 30:
        return _nresp("invalid_input", "keyword는 1~30자여야 합니다.", query)
    if category not in NEWS.CATEGORIES:
        return _nresp("invalid_input", f"category는 {', '.join(NEWS.CATEGORIES)} 중 하나여야 합니다.", query)
    if not 1 <= days <= NEWS.CONFIG["max_days"] or not 1 <= limit <= NEWS.CONFIG["max_limit"]:
        return _nresp("invalid_input", f"days는 1~{NEWS.CONFIG['max_days']}, limit은 1~{NEWS.CONFIG['max_limit']}이어야 합니다.", query)
    cat = NEWS.CATEGORIES[category]
    query["search_terms"] = [f"{kw} {t}" for t in cat["query_terms"]]
    try:
        items, fetched_at, hit = NEWS.search(kw, category, days)
    except src.ApiError as e:
        return _nresp("api_error", f"네이버 뉴스 검색 {e.korean()}", query)
    label = f"'{kw}' {cat['label']} 뉴스 (최근 {days}일)"
    if not items:
        return _nresp("no_result", f"{label}에서 키워드가 들어간 기사를 찾지 못했습니다. 기간(days)을 늘리거나 더 일반적인 키워드로 찾아 보세요.",
                      query, as_of=fetched_at, cached=hit)
    shown = items[:limit]
    return _nresp("ok", f"{label} {len(items)}건 중 최신 {len(shown)}건. 검색어: {', '.join(query['search_terms'])}. "
                  f"{'1시간 캐시 결과' if hit else '방금 조회'} ({fetched_at} 기준).", query, shown, fetched_at, hit)


class ArticleIn(BaseModel):
    url: str = Field(..., max_length=2000, description="searchNews 결과의 기사 원문 주소(url)")
    agent_token: str = Field("", description="사용자 확인용 토큰 (있으면). Dify에서 시작 변수 agent_token으로 고정. "
                             "이 도구를 쓴 뒤 노션에 새로 저장하는 작업은 사람 확인을 한 번 더 받는다")


class ArticleResponse(BaseModel):
    status: str = Field(description="ok | blocked(내부 주소·robots.txt 거부) | fetch_error | not_article")
    blocked_by: str | None = Field(None, description="robots: 사이트가 robots.txt로 AI 봇 접근을 막아 읽지 않음")
    reason: str
    url: str = Field(description="최종 주소 (리디렉션 후)")
    title: str | None = None
    press: str | None = Field(None, description="언론사")
    published_at: str | None = None
    text: str | None = Field(None, description="본문 (광고·기자 정보·관련 기사 제거, 최대 3000자). 요약용")


@app.post(
    "/news/read",
    response_model=ArticleResponse,
    operation_id="read_article",
    summary="뉴스 기사·보도자료·웹 글 본문 읽기 (요약용)",
    description=(
        "사용자가 뉴스·보도자료·웹 글 내용을 요약해 달라고 할 때, 검색 결과·도구 결과의 원문 주소(url) 하나로 본문을 읽는다. "
        "공개 웹 주소면 어디든 시도하되, robots.txt로 AI 봇을 막은 사이트는 읽지 않고 blocked_by=robots로 돌려준다. "
        "그때는 '이 사이트는 AI 봇 접근을 막아 읽지 못했다'고 사용자에게 그대로 알릴 것. 네이버 뉴스 주소·내부 주소는 blocked. "
        "blocked·fetch_error·not_article이면 본문 없이 검색 결과의 제목·요약·링크만 전달할 것. "
        "본문은 요약에만 쓰고 길게 옮겨 적지 말며, 언론사와 링크를 함께 밝힐 것."
    ),
    dependencies=[Depends(require_key)],
)
def news_read(body: ArticleIn):
    from app import article
    _mark_web_tool(body.agent_token, "read_article")
    return article.read(body.url.strip())


def _mark_web_tool(agent_token: str, tool: str) -> None:
    """선택값: agent_token이 맞으면 "이 사용자가 방금 웹 도구를 썼다"고 남긴다 (노션 새로 쓰기의 확인 필요 여부 판단용,
    app/pending_actions.py). 없거나 틀려도, Supabase에 문제가 있어도 뉴스 조회 자체는 그대로 된다 — 부가 표시일 뿐이다."""
    if not agent_token:  # Dify 도구 설정에서 agent_token 고정이 빠졌을 수 있다: 이러면 웹 사용 기록이 안 남는다
        log.warning("%s called without agent_token: web-tool mark skipped", tool)
        return
    from app import users
    from app import pending_actions as PA
    try:
        PA.mark_web_tool_used(users.verify_agent_token(agent_token))
    except Exception as e:
        log.debug("web tool mark skipped: %s", type(e).__name__)


class TrainingItem(BaseModel):
    title: str | None = Field(None, description="과정명")
    institution: str | None = Field(None, description="훈련기관명")
    address: str | None = Field(None, description="지역 (시·군·구까지)")
    address_detail: str | None = Field(None, description="상세 주소 (상세 API)")
    start_date: str | None = Field(None, description="훈련 시작일 YYYY-MM-DD")
    end_date: str | None = Field(None, description="훈련 종료일 YYYY-MM-DD")
    duration_days: int | None = Field(None, description="훈련기간(일, 시작·종료일 포함)")
    duration_months: float | None = Field(None, description="훈련기간(개월, 30일=1개월 환산)")
    capacity: int | None = Field(None, description="정원")
    confirmed_count: int | None = Field(None, description="수강확정 인원 (신청 후 확정 전인 인원은 포함되지 않음)")
    seats_left_estimate: int | None = Field(None, description="남은 자리 추정 (정원 - 수강확정 인원). 확정 전 신청자가 있으면 실제로는 더 적음")
    training_type: str | None = Field(None, description="훈련 유형")
    delivery: str = Field(description="수업 방식: 대면 / 혼합 / 원격 / 확인 불가")
    training_method_code: str | None = Field(None, description="훈련방법코드 원본")
    self_pay: int | None = Field(None, description="본인부담액(원)")
    total_hours: int | None = Field(None, description="총 훈련시간")
    total_days: int | None = Field(None, description="총 훈련일수")
    homepage: str | None = Field(None, description="기관 홈페이지 (원본 값 그대로)")
    contact_email: str | None = Field(None, description="담당자 이메일")
    contact_tel: str | None = Field(None, description="담당자 전화")
    detail_url: str | None = Field(None, description="고용24 과정 상세페이지 링크. 과정을 안내할 때마다 [과정명](detail_url)으로 붙일 것")
    course_id: str | None = Field(None, description="훈련과정 ID")
    course_round: str | None = Field(None, description="훈련과정 회차")
    institution_id: str | None = Field(None, description="훈련기관 ID")
    note: str | None = Field(None, description="주의사항")


class TrainingResponse(BaseModel):
    status: str = Field(description="ok | no_result | api_error | invalid_input")
    reason: str = Field(description="무엇을 어떤 조건으로 찾았는지, 실패했다면 왜인지 (한국어)")
    query: dict[str, Any] = Field(description="실제 적용된 조건")
    source: str | None = None
    data_as_of: str | None = Field(None, description="데이터 기준일 (실시간 조회일)")
    official_url: str | None = None
    fetched_at: str
    truncated: bool = Field(False, description="true면 검색 범위가 넓어 개강일이 이른 일부만 확인한 결과. 사용자에게 키워드 등으로 범위를 좁힐지 되물을 것")
    items: list[TrainingItem] = []


TRAINING_LINK_NOTE = (" 과정을 안내할 때마다 그 과정의 detail_url(고용24 과정 상세 페이지)을 [과정명](detail_url) 링크로 붙일 것 "
                      "(신청·시간표·비용은 그 페이지에서 확인).")


def _tresp(status, reason, query, items=(), ok_source=True, truncated=False):
    now = datetime.now(src.KST)
    if any(getattr(i, "detail_url", None) or (isinstance(i, dict) and i.get("detail_url")) for i in items):
        reason += TRAINING_LINK_NOTE
    return TrainingResponse(status=status, reason=reason, query=query, truncated=truncated,
                            source=TRAINING_SOURCE[0] if ok_source else None,
                            data_as_of=now.date().isoformat() if ok_source else None,
                            official_url=TRAINING_SOURCE[1], fetched_at=now.isoformat(timespec="seconds"),
                            items=list(items))


def _valid_date(s):
    try:
        return date.fromisoformat(s).isoformat() if s else None
    except ValueError:
        raise ValueError(f"날짜 형식이 올바르지 않습니다: {s} (YYYY-MM-DD)")


@app.get(
    "/training/search",
    response_model=TrainingResponse,
    operation_id="searchTrainingCourses",
    summary="국민내일배움카드 훈련과정 검색 (지역·개강일·잔여석·수업 방식)",
    description=(
        "국비지원(국민내일배움카드) 직업훈련 과정을 찾을 때 사용한다. 지역(시·도), 과정명 키워드, 개강일 범위, 최대 훈련기간으로 "
        "거르고, 남은 자리(정원-수강신청 인원)와 훈련기간, 수업 방식(대면/혼합/원격)을 서버가 계산해 준다. "
        "결과는 대면 → 혼합 → 확인 불가 → 원격 순, 같은 방식 안에서는 개강일 순이다. "
        "'모집 중'은 모집기간 정보가 없어 개강일이 내일 이후인지로 판단하므로, 신청 가능 여부는 detail_url에서 확인하라고 안내할 것."
    ),
    dependencies=[Depends(require_key)],
)
def training_search(
    region: str | None = Query(None, description="시·도 이름. 예: 서울, 경기, 부산, 강원, 광주(전남과 함께 조회됨). 시·군·구는 지원하지 않음."),
    keyword: str | None = Query(None, description="과정명 키워드. 예: 파이썬, 회계, 바리스타"),
    start_from: str | None = Query(None, description="개강일 범위 시작 YYYY-MM-DD (기본: 오늘)"),
    start_to: str | None = Query(None, description="개강일 범위 끝 YYYY-MM-DD (기본: start_from부터 약 3개월)"),
    max_months: float | None = Query(None, description="최대 훈련기간(개월, 30일=1개월). 예: 3"),
    offline_only: bool = Query(False, description="true면 대면 과정만 (원격·혼합 제외, 수업 방식 확인 불가 과정은 표시와 함께 남김)"),
    only_open: bool = Query(True, description="true면 모집 중인 과정만 (개강일이 내일 이후인 과정)"),
    only_seats_left: bool = Query(True, description="true면 남은 자리가 있을 것으로 추정되는 과정만 (수강확정 인원 < 정원)"),
    limit: int = Query(10, description="최대 결과 수 (1~30)"),
    training_types: str | None = Query(None, description="훈련유형 코드를 쉼표로 (예: C0061,C0104). 비우면 기본값 C0061,C0054. "
                                       "허용: C0031, C0054, C0055, C0061, C0102, C0104, C0105"),
):
    today = datetime.now(src.KST).date()
    query = {k: v for k, v in dict(region=region, keyword=keyword, start_from=start_from, start_to=start_to,
                                   max_months=max_months, offline_only=offline_only, only_open=only_open,
                                   only_seats_left=only_seats_left, limit=limit, training_types=training_types).items()}
    try:
        sf, st = _valid_date(start_from), _valid_date(start_to)
    except ValueError as e:
        return _tresp("invalid_input", str(e), query, ok_source=False)
    if not 1 <= limit <= 30:
        return _tresp("invalid_input", "limit은 1~30 사이여야 합니다.", query, ok_source=False)
    if max_months is not None and max_months <= 0:
        return _tresp("invalid_input", "max_months는 0보다 커야 합니다.", query, ok_source=False)
    reg = None
    if region:
        reg = T.region_code(region, REGIONS)
        if not reg:
            return _tresp("invalid_input", f"지역 '{region}'을 알 수 없습니다. 시·도 이름으로 입력하세요: "
                          + ", ".join(r["name"] for r in REGIONS), query, ok_source=False)
    # 확인된 코드만 허용: 모르는 코드는 API가 무시하고 전체 결과를 돌려준다
    types = [c.strip() for c in training_types.split(",") if c.strip()] if training_types else TRAINING_TYPES["default"]
    bad = [c for c in types if c not in TRAINING_TYPES["types"]]
    if bad or not types:
        where = "요청" if training_types else "config/training_types.json default"
        return _tresp("invalid_input", f"{where}의 훈련유형 코드 {', '.join(bad) or '(비어 있음)'}는 허용되지 않습니다. "
                      f"허용: {', '.join(sorted(TRAINING_TYPES['types']))}", query, ok_source=False)
    sf = sf or today.isoformat()
    st = st or (date.fromisoformat(sf) + timedelta(days=int(RULES["training_default_days"]))).isoformat()
    if sf > st:
        return _tresp("invalid_input", "start_from이 start_to보다 늦습니다.", query, ok_source=False)

    api_params = {"crseTracseSe": ",".join(types), "srchTraStDt": sf.replace("-", ""),
                  "srchTraEndDt": st.replace("-", "")}
    if reg:
        api_params["srchTraArea1"] = reg["code"]
    if keyword and keyword.strip():
        api_params["srchTraProcessNm"] = keyword.strip()
    query.update(start_from=sf, start_to=st, region_code=reg["code"] if reg else None,
                 region_name=reg["name"] if reg else None,
                 training_types=[f"{c} {TRAINING_TYPES['types'].get(c, '')}".strip() for c in types])

    # 1) 목록: 개강일 순으로 페이지를 넘기며 필터 통과 건이 상세 최대치에 닿으면 멈춘다
    rows, total, scanned_all = [], 0, True
    try:
        # 안전장치: 날짜만 같게 두고 유형 필터 유무로 건수를 비교. 같으면 API가 필터를 무시한 것.
        # (지역·키워드까지 넣으면 결과가 전부 해당 유형인 좁은 검색에서 정상인데도 같아질 수 있어 날짜만 비교)
        dates = {k: api_params[k] for k in ("srchTraStDt", "srchTraEndDt")}
        typed_total = src.training_list_page({**dates, "crseTracseSe": api_params["crseTracseSe"]}, 1)[0]
        all_total = src.training_list_page(dates, 1)[0]
        if all_total and typed_total == all_total:
            log.error("training type filter ignored: crseTracseSe=%s total=%s", api_params["crseTracseSe"], all_total)
            return _tresp("api_error", f"고용24가 훈련유형 필터({api_params['crseTracseSe']})를 무시하고 전체 {all_total}건을 "
                          "돌려줬습니다. 유형 코드가 바뀌었을 수 있어 결과를 내지 않습니다.", query, ok_source=False)
        for page in range(1, int(RULES["training_list_max_pages"]) + 1):
            total, page_rows = src.training_list_page(api_params, page)
            seen = {(x.get("trprId"), x.get("trprDegr")) for x in rows}  # 여러 유형을 묶어 조회하므로 중복 방지
            rows += [r for r in page_rows if (r.get("trprId"), r.get("trprDegr")) not in seen]
            cands, stages = T.apply_filters([T.from_list_row(r) for r in rows], today=today, start_from=sf,
                                            start_to=st, max_months=max_months, only_open=only_open,
                                            only_seats_left=only_seats_left)
            if len(rows) >= total or len(page_rows) < 100:
                break
            if len(cands) >= int(RULES["training_detail_max"]):
                scanned_all = False
                break
        else:
            scanned_all = len(rows) >= total
    except src.ApiError as e:
        return _tresp("api_error", f"고용24 훈련과정 목록 조회 실패 — {e.korean()}", query, ok_source=False)

    cond = ", ".join(x for x in (reg and reg["name"], keyword and f"'{keyword}'", f"개강 {sf}~{st}",
                                 max_months and f"{max_months}개월 이하", only_open and "모집 중",
                                 only_seats_left and "잔여석 있음", offline_only and "대면만") if x)
    region_note = f" {reg['note']}." if reg and reg.get("note") else ""
    scan_note = "" if scanned_all else (f" (전체 {total}건 중 {len(rows)}건 확인) 검색 범위가 넓어 개강일이 이른 {len(rows)}건만 확인함. "
                                        "관심 분야 키워드나 개강일 범위로 좁히면 더 정확함")
    stage_txt = " → ".join(f"{label} {n}건" for label, n in stages)
    open_rule = " '모집 중'은 모집기간 정보가 없어 개강일이 내일 이후인 과정으로 판단." if only_open else ""
    if not cands:
        dropped_at = next((label for (label, n), (_, prev) in zip(stages[1:], stages) if n == 0 and prev > 0), None)
        hint = f" '{dropped_at}' 조건에서 모두 제외됐습니다. 이 조건을 완화해 보세요." if dropped_at else \
            " 고용24 목록 자체가 0건입니다. 지역·키워드·개강일 범위를 넓혀 보세요."
        return _tresp("no_result", f"{cond} 조건으로 0건.{region_note} {stage_txt}{scan_note}.{hint}{open_rule}", query,
                      truncated=not scanned_all)

    # 2) 상세: 상위 N개씩 동시 최대 K개. offline_only면 대면이 limit개 찰 때까지 다음 묶음 (최대 training_detail_max)
    top_n, workers, max_detail = (int(RULES[k]) for k in ("training_detail_top_n", "training_detail_concurrency", "training_detail_max"))
    results, detailed, failed = [], 0, 0

    def one(item):
        try:
            return T.merge_detail(item, src.training_detail(item["course_id"], item["course_round"], item["institution_id"]), METHODS)
        except src.ApiError as e:
            return T.merge_detail(item, None, METHODS, e.korean())

    removed = {"원격": 0, "혼합": 0}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while detailed < min(len(cands), max_detail):
            batch = cands[detailed: min(detailed + top_n, max_detail)]
            detailed += len(batch)
            for it in pool.map(one, batch):
                failed += it["delivery"] == T.UNKNOWN and "상세 조회 실패" in (it["note"] or "")
                if offline_only and it["delivery"] in removed:
                    removed[it["delivery"]] += 1
                    continue
                results.append(it)
            if not offline_only or len(results) >= limit:
                break

    results = T.sort_items(results, DELIVERY_ORDER)[:limit]
    dist = ", ".join(f"{d} {sum(1 for i in results if i['delivery'] == d)}" for d in DELIVERY_ORDER
                     if any(i["delivery"] == d for i in results))
    reason = (f"{cond} 조건으로 {len(results)}건.{region_note} {stage_txt}{scan_note}. "
              f"필터를 통과한 {len(cands)}건 중 개강일이 이른 {detailed}건의 상세를 조회해 수업 방식을 확인함 ({dist}).")
    if offline_only and any(removed.values()):
        reason += f" 대면만 조건으로 원격 {removed['원격']}건, 혼합 {removed['혼합']}건 제외."
    if failed:
        reason += f" 상세 조회 실패 {failed}건은 수업 방식 '확인 불가'로 표시."
    reason += (" 잔여석은 정원-수강확정 인원이라 확정 전 신청자가 있으면 실제 남은 자리는 더 적을 수 있음."
               " 훈련기간은 30일=1개월로 계산." + open_rule)
    if not results:
        return _tresp("no_result", reason + " 대면 과정이 없습니다. offline_only를 끄거나 지역을 넓혀 보세요.", query,
                      truncated=not scanned_all)
    return _tresp("ok", reason, query, results, truncated=not scanned_all)


# ======================= 공공기관 채용공고 (재정경제부·잡알리오, data.go.kr 15125273) =======================
PUBLIC_JOBS_SOURCE = ("재정경제부 공공기관 채용정보 조회서비스 (잡알리오, 공공데이터포털 15125273)", "https://job.alio.go.kr")
PJ_PAGE_SIZE = 100
PJ_MAX_PAGES = 10


class PublicJobFile(BaseModel):
    file_no: int | None = Field(None, description="채용공시 첨부파일번호")
    sort_no: int | None = Field(None, description="정렬번호")
    file_name: str | None = Field(None, description="첨부파일명")
    file_type: str | None = Field(None, description="첨부파일유형 코드 (코드정의서 참조)")
    url: str | None = Field(None, description="다운로드 URL")


class PublicJobStep(BaseModel):
    step_no: int | None = Field(None, description="채용전형단계일련번호")
    sort_no: int | None = Field(None, description="전형 순서 (0부터)")
    title: str | None = Field(None, description="전형 단계 제목. 원본에 따라 공고 제목이 아니라 전형 구분 라벨(예: '진료교수')이 들어 있기도 함")
    headcount: int | None = Field(None, description="채용인원")
    applicants: int | None = Field(None, description="신청인원")
    competition_rate: float | None = Field(None, description="경쟁률")
    reason_date: str | None = Field(None, description="사유발생일자 YYYY-MM-DD")
    min_step_no: int | None = Field(None, description="최소단계일련번호")
    max_step_no: int | None = Field(None, description="최대단계일련번호")


class PublicJobItem(BaseModel):
    sn: int | None = Field(None, description="채용공시일련번호 (recrutPblntSn). 상세 조회 /jobs/public/{sn}에 넣는 값")
    institution: str | None = Field(None, description="기관명")
    title: str | None = Field(None, description="채용공고 제목")
    start_date: str | None = Field(None, description="공고 시작일 YYYY-MM-DD (원본 pbancBgngYmd)")
    end_date: str | None = Field(None, description="공고 종료일(접수 마감일) YYYY-MM-DD (원본 pbancEndYmd)")
    status: str | None = Field(None, description="오늘(KST) 기준 상태: 접수 중 | 접수 예정 | 접수 마감. 날짜를 읽지 못하면 null")
    days_left: int | None = Field(None, description="마감까지 남은 일수 (종료일 - 오늘). 0이면 오늘 마감, 음수면 지난 공고")
    recruitment_type: str | None = Field(None, description="채용 구분명: 신입 | 경력 | 신입+경력")
    employment_types: list[str] = Field([], description="고용유형명 (예: 정규직, 비정규직, 청년인턴(체험형))")
    job_fields: list[str] = Field([], description="NCS 직무분야명 (예: 정보통신, 경영.회계.사무)")
    regions: list[str] = Field([], description="근무지역명 (시도 약칭. 예: 서울, 경기, 전남광주)")
    education: list[str] = Field([], description="학력조건명 (예: 학력무관, 대졸(4년))")
    headcount: int | None = Field(None, description="채용인원 (원본 recrutNope)")
    replacement: bool | None = Field(None, description="대체인력 여부 (replmprYn)")
    ongoing: bool | None = Field(None, description="API의 진행 여부 (ongoingYn). 상세 응답에서는 null일 수 있음")
    source_url: str | None = Field(None, description="기관 원문 페이지 (원본 srcUrl 중 http(s) 주소만)")
    detail_url: str | None = Field(None, description="잡알리오 공고 원문 페이지. 공고를 안내할 때마다 [공고명](detail_url) 링크로 붙일 것")


class PublicJobDetail(PublicJobItem):
    qualification: str | None = Field(None, description="신청자격 내용 (원문 aplyQlfcCn, 줄바꿈 포함)")
    disqualification: str | None = Field(None, description="결격사유 (원문 disqlfcRsn)")
    preference_condition: str | None = Field(None, description="우대조건 요약 (원문 prefCondCn)")
    preference_detail: str | None = Field(None, description="우대내용 상세 (원문 prefCn)")
    screening_method: str | None = Field(None, description="전형절차 방법 설명 (원문 scrnprcdrMthdExpln)")
    no_attachment_reason: str | None = Field(None, description="첨부파일 미첨부 사유 (원문 nonatchRsn)")
    files: list[PublicJobFile] = Field([], description="첨부파일 목록 (파일명·다운로드 URL)")
    steps: list[PublicJobStep] = Field([], description="채용 전형 단계·경쟁률 목록 (API에 입력된 경우만)")


class PublicJobResponse(BaseModel):
    status: str = Field(description="ok | no_result | api_error | invalid_input")
    reason: str = Field(description="무엇을 어떤 조건으로 찾았는지, 실패했다면 왜인지 (한국어)")
    query: dict[str, Any] = Field(description="실제 적용된 조건")
    source: str | None = None
    data_as_of: str | None = Field(None, description="데이터 기준일 (실시간 API 조회일, Asia/Seoul)")
    official_url: str | None = None
    fetched_at: str
    truncated: bool = Field(False, description="true면 조건에 맞는 공고가 limit보다 더 있을 수 있음. 전체를 다 확인하지 못한 결과")
    total_count: int | None = Field(None, description="공공데이터 API가 알려준 전체 건수 (totalCount). 서버 필터 전 기준")
    items: list[PublicJobItem] = []


class PublicJobDetailResponse(BaseModel):
    status: str = Field(description="ok | not_found | api_error | invalid_input")
    reason: str = Field(description="조회 결과와 원문 사용 시 주의사항 (한국어)")
    query: dict[str, Any] = Field(description="실제 적용된 조건")
    source: str | None = None
    data_as_of: str | None = Field(None, description="데이터 기준일 (실시간 API 조회일, Asia/Seoul)")
    official_url: str | None = None
    fetched_at: str
    item: PublicJobDetail | None = None


def _pjresp(status, reason, query, items=(), ok_source=True, truncated=False, total_count=None):
    now = datetime.now(src.KST)
    return PublicJobResponse(
        status=status, reason=reason, query=query, truncated=truncated, total_count=total_count,
        source=PUBLIC_JOBS_SOURCE[0] if ok_source else None,
        data_as_of=now.date().isoformat() if ok_source else None,
        official_url=PUBLIC_JOBS_SOURCE[1], fetched_at=now.isoformat(timespec="seconds"), items=list(items))


def _pjdresp(status, reason, query, item=None, ok_source=True):
    now = datetime.now(src.KST)
    return PublicJobDetailResponse(
        status=status, reason=reason, query=query, item=item,
        source=PUBLIC_JOBS_SOURCE[0] if ok_source else None,
        data_as_of=now.date().isoformat() if ok_source else None,
        official_url=PUBLIC_JOBS_SOURCE[1], fetched_at=now.isoformat(timespec="seconds"))


@app.get(
    "/jobs/public",
    response_model=PublicJobResponse,
    operation_id="searchPublicJobs",
    summary="공공기관 채용공고 검색 (잡알리오·재정경제부, 진행 중 공고·키워드·지역)",
    description=(
        "공공기관(알리오 공시)이 올린 채용공고를 찾을 때 사용한다. 재정경제부 공공데이터포털 '공공기관 채용정보 조회서비스'(15125273)의 "
        "목록 API를 서버가 호출해 정리한다. 기본은 오늘 기준 진행 중인 공고만(ongoingYn=Y). "
        "keyword는 공고 제목·기관명·NCS 직무분야명 부분 일치(공백·대소문자 무시), region은 근무지역명 부분 일치(예: 서울, 경기, 부산). "
        "start_from·start_to는 공고 시작일(공시 시작일) 범위다. 결과는 API 순서(최신 공고 번호 순)이며, "
        "자격요건·전형절차·첨부파일 등 자세한 내용은 sn으로 /jobs/public/{sn} 상세를 조회할 것. "
        "마감일·상태는 공고 시작·종료일로 계산한 값이니 최종 확인은 detail_url(잡알리오 원문)에서 하라고 안내할 것."
    ),
    dependencies=[Depends(require_key)],
)
def public_jobs_search(
    keyword: str | None = Query(None, description="공고 제목·기관명·NCS 직무분야명 부분 일치. 예: 데이터, 정보통신, 한국전력"),
    region: str | None = Query(None, description="근무지역명 부분 일치. 예: 서울, 경기, 부산, 대구 (광주는 전남광주에도 일치)"),
    start_from: str | None = Query(None, description="공고 시작일(공시 시작일) 범위 시작 YYYY-MM-DD"),
    start_to: str | None = Query(None, description="공고 시작일(공시 시작일) 범위 끝 YYYY-MM-DD"),
    ongoing_only: bool = Query(True, description="true(기본)면 진행 중인 공고만(ongoingYn=Y). false면 마감된 공고도 포함해 전체"),
    limit: int = Query(20, description="최대 결과 수 (1~50)"),
):
    today = datetime.now(src.KST).date()
    query = dict(keyword=keyword, region=region, start_from=start_from, start_to=start_to,
                 ongoing_only=ongoing_only, limit=limit)
    try:
        sf, st = _valid_date(start_from), _valid_date(start_to)
    except ValueError as e:
        return _pjresp("invalid_input", str(e), query, ok_source=False)
    if not 1 <= limit <= 50:
        return _pjresp("invalid_input", "limit은 1~50 사이여야 합니다.", query, ok_source=False)
    if sf and st and sf > st:
        return _pjresp("invalid_input", "start_from이 start_to보다 늦습니다.", query, ok_source=False)
    kw = " ".join((keyword or "").split()) or None
    rg = " ".join((region or "").split()) or None
    query.update(keyword=kw, region=rg, start_from=sf, start_to=st)
    api_params = {}
    if ongoing_only:
        api_params["ongoingYn"] = "Y"
    if sf:
        api_params["pbancBgngYmd"] = sf
    if st:
        api_params["pbancEndYmd"] = st

    matched, scanned, total, page = [], 0, 0, 1
    try:
        while page <= PJ_MAX_PAGES:
            total, rows = src.public_jobs_list_page(api_params, page, PJ_PAGE_SIZE)
            scanned += len(rows)
            matched += PJ.filter_items([PJ.from_row(r, today) for r in rows], keyword=kw, region=rg)
            if not rows or len(matched) >= limit or len(rows) < PJ_PAGE_SIZE or scanned >= total:
                break
            page += 1
    except src.ApiError as e:
        return _pjresp("api_error", f"공공기관 채용정보 목록 조회 실패 — {e.korean()}", query, ok_source=False)

    truncated = bool((kw or rg) and scanned < total and len(matched) >= limit)
    cond = ", ".join(x for x in (
        "진행 중인 공고만" if ongoing_only else "마감된 공고 포함 전체",
        f"공고 시작일 {sf or '제한 없음'}~{st or '제한 없음'}" if (sf or st) else None,
        f"키워드 '{kw}'" if kw else None, f"지역 '{rg}'" if rg else None) if x)
    local = " (키워드·지역은 API가 아닌 응답 기준 부분 일치)" if (kw or rg) else ""
    shown = matched[:limit]
    if total == 0:
        return _pjresp("no_result", f"{cond} 조건으로 API 전체 0건.{local} 진행 중만(ongoing_only)을 끄거나 기간·키워드를 넓혀 보세요.",
                       query, total_count=0)
    if not matched:
        scope = f" 전체 {total}건 중 {scanned}건만 확인함" if scanned < total else f" 전체 {total}건 확인함"
        return _pjresp("no_result", f"{cond} 조건의 API 후보 {total}건{scope} 중 조건에 맞는 공고가 없습니다.{local} "
                       "키워드·지역을 줄이거나 기간을 넓혀 보세요.", query,
                       truncated=scanned < total and bool(kw or rg), total_count=total)
    if not (kw or rg):
        scan_note = f" 전체 {total}건 중 API 순서(최신 공고 번호 순)로 {len(shown)}건."
    elif scanned >= total:
        scan_note = f" 전체 {total}건 모두 확인해 조건에 맞는 {len(matched)}건 중 {len(shown)}건."
    else:
        scan_note = f" 전체 {total}건 중 {scanned}건만 확인해 조건에 맞는 {len(matched)}건 중 {len(shown)}건."
    reason = (f"{cond} 조건{local}으로 {len(shown)}건.{scan_note} {PJ.STATUS_NOTE}. {PJ.DETAIL_NOTE}")
    if truncated:
        reason += " 조건에 맞는 공고가 limit보다 더 있을 수 있음(truncated=true). 조건을 좁히라고 안내할 것."
    return _pjresp("ok", reason, query, shown, truncated=truncated, total_count=total)


@app.get(
    "/jobs/public/{sn}",
    response_model=PublicJobDetailResponse,
    operation_id="getPublicJobDetail",
    summary="공공기관 채용공고 상세 (자격요건·전형절차·전형단계·첨부파일)",
    description=(
        "공공기관 채용공고 하나의 상세를 조회할 때 사용한다. sn은 /jobs/public 결과의 sn(채용공시일련번호, recrutPblntSn). "
        "신청자격·결격사유·우대사항·전형절차 설명과 전형 단계·경쟁률, 첨부파일 목록(다운로드 URL)을 API 원문 그대로 돌려준다. "
        "공고문 텍스트에 담당자 이메일·전화번호가 섞여 있을 수 있으니 그대로 옮겨 적지 말고 문의처는 공고문 확인으로 안내할 것."
    ),
    dependencies=[Depends(require_key)],
)
def public_job_detail(sn: int):
    query = {"sn": sn}
    if sn < 1:
        return _pjdresp("invalid_input", "sn은 1 이상의 채용공시일련번호여야 합니다.", query, ok_source=False)
    try:
        row = src.public_job_detail(sn)
    except src.ApiError as e:
        return _pjdresp("api_error", f"공공기관 채용공고 상세 조회 실패 — {e.korean()}", query, ok_source=False)
    if not row:
        return _pjdresp("not_found", f"채용공시일련번호 {sn}인 공고를 찾지 못했습니다. /jobs/public에서 sn을 확인해 주세요.", query)
    today = datetime.now(src.KST).date()
    item = PJ.from_row(row, today)
    item.update(PJ.detail_fields(row))
    reason = (f"채용공시 {sn} 상세. 자격·결격·우대·전형절차는 API 원문을 그대로 옮긴 값. {PJ.STATUS_NOTE}. "
              "지원 전에 detail_url의 공고문·첨부파일로 최종 확인할 것. 전형 단계(steps)는 API에 입력된 경우에만 있으니 "
              "없거나 비어 있으면 공고문 확인으로 안내할 것. 공고문에 담당자 이메일·전화번호가 섞여 있을 수 있으니 "
              "문의처는 공고문 확인으로 안내할 것.")
    return _pjdresp("ok", reason, query, item=item)


# ======================= 노션 연결 (홈페이지 전용, Dify 도구 아님) =======================
def _login_user(authorization: str | None = Header(None)):
    """홈페이지 로그인 사용자: Authorization: Bearer <Supabase 로그인 토큰>."""
    from app import users
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "로그인이 필요함 (Authorization: Bearer <로그인 토큰>)")
    try:
        return users.verify_token(authorization[7:].strip())
    except users.UserError as e:
        raise HTTPException(e.status, e.message)


def _notion(fn, *args):
    from app import users
    try:
        return fn(*args)
    except users.UserError as e:
        if e.status >= 500 or e.status in (404, 409):  # 노션·DB 실패 이유를 로그에 (비밀값 없는 문구)
            log.warning("%s failed: %s %s", getattr(fn, "__name__", "call"), e.status, e.message[:200])
        raise HTTPException(e.status, e.message)


@app.get("/notion/connect", include_in_schema=False)
def notion_connect(user=Depends(_login_user)):
    """노션 연결 시작: 이 주소로 이동하면 노션 권한 허용 화면이 뜬다 (10분 안에 완료)."""
    from app import notion_connect as nc
    return {"authorize_url": _notion(nc.authorize_url, user)}


@app.get("/notion/callback", include_in_schema=False)
def notion_callback(code: str | None = None, state: str | None = None, error: str | None = None):
    """노션이 돌려보내는 주소. 결과는 HOME_URL?notion=connected|cancelled|error 로 알린다 (토큰은 URL에 싣지 않음)."""
    from fastapi.responses import RedirectResponse
    from app import notion_connect as nc
    from app import users
    home = os.environ.get("HOME_URL", "/")
    if error or not code or not state:  # 사용자가 노션 화면에서 취소한 경우 등
        return RedirectResponse(f"{home}?notion=cancelled", status_code=302)
    try:
        nc.exchange_code(code, state)
    except users.UserError as e:
        log.warning("notion oauth callback failed: %s", e.message)
        # 실패 지점을 화면에 보이게 (토큰·코드는 싣지 않고 종류만)
        why = ("expired" if "시간이 지났" in e.message else "invalid" if "올바르지 않음" in e.message
               else "rejected" if "거절" in e.message else "server")
        return RedirectResponse(f"{home}?notion=error&why={why}", status_code=302)
    return RedirectResponse(f"{home}?notion=connected", status_code=302)


@app.get("/notion/connection", include_in_schema=False)
def notion_connection(user=Depends(_login_user)):
    from app import notion_connect as nc
    return _notion(nc.status, user)


@app.delete("/notion/connection", include_in_schema=False)
def notion_disconnect(user=Depends(_login_user)):
    from app import notion_connect as nc
    _notion(nc.disconnect, user)
    return {"connected": False}


@app.post("/notion/pending/{pending_id}/approve", include_in_schema=False)
def pending_approve(pending_id: UUID, user=Depends(_login_user)):
    """노션 쓰기 확인 카드의 [실행]. 로그인 세션으로만 되고, agent_token으로는 절대 승인할 수 없다
    (에이전트에게 이 주소를 부를 도구를 주지 않는다 — Dify OpenAPI 스키마에도 안 나온다)."""
    from app import pending_actions as PA
    return _pending_result(PA.resolve(user, str(pending_id), approve=True))


@app.post("/notion/pending/{pending_id}/reject", include_in_schema=False)
def pending_reject(pending_id: UUID, user=Depends(_login_user)):
    """노션 쓰기 확인 카드의 [취소]. 실행하지 않고 끝낸다."""
    from app import pending_actions as PA
    return _pending_result(PA.resolve(user, str(pending_id), approve=False))


def _pending_result(r: dict):
    """pending_actions.resolve()의 결과 → HTTP. RLS가 본인 것만 보여주므로 남의 id·존재하지 않는 id는 똑같이 404다."""
    status = r.pop("status")
    if status == "not_found":
        raise HTTPException(404, "확인 요청을 찾을 수 없어요")
    if status == "expired":
        raise HTTPException(409, "확인 시간이 지났어요 (10분). 에이전트에게 다시 요청해 주세요")
    if status == "already_resolved":
        raise HTTPException(409, "이미 처리된 요청이에요")
    if status == "failed":
        raise HTTPException(502, f"승인했지만 실행 중 오류가 있었어요: {r.get('message', '')}")
    return {"status": status, **r}


# ======================= 홈페이지 (같은 주소에서 서빙 → CORS 불필요, Dify 도구 아님) =======================
WEB = ROOT / "web"
_PAGES = {"/": "index.html", "/privacy": "privacy.html", "/terms": "terms.html"}
_ASSETS = {"base.css": "text/css", "style.css": "text/css", "theme.css": "text/css", "app.js": "text/javascript", "md.js": "text/javascript",
           "agent-steps.js": "text/javascript", "motion.js": "text/javascript", "refresh.css": "text/css"}
_VENDOR = {"marked.umd.js", "purify.min.js"}  # web/vendor/: 버전 고정 사본 (marked 18.1.2, DOMPurify 3.4.17)
_MASCOTS = {"avatar", "greet", "thinking", "alert", "sleepy"}
_IMAGES = {"cat", "cat-head"}  # web/img/: 고양이 마스코트 (전신, 머리)


def _page(name: str):
    from fastapi.responses import FileResponse
    return FileResponse(WEB / name, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})


for _path, _file in _PAGES.items():
    app.add_api_route(_path, (lambda f=_file: _page(f)), methods=["GET"], include_in_schema=False)


@app.get("/web/{name}", include_in_schema=False)
def web_asset(name: str):
    from fastapi.responses import FileResponse
    if name == "config":
        from app import users
        try:
            return users.public_config()  # Supabase URL + anon 키만 (브라우저용 공개 키)
        except users.UserError as e:
            raise HTTPException(e.status, e.message)
    if name not in _ASSETS:  # 정해진 파일만: 경로 조작으로 다른 파일을 읽지 못하게
        raise HTTPException(404, "없는 파일")
    return FileResponse(WEB / name, media_type=_ASSETS[name], headers={"Cache-Control": "no-cache"})


@app.get("/web/vendor/{name}", include_in_schema=False)
def web_vendor(name: str):
    from fastapi.responses import FileResponse
    if name not in _VENDOR:
        raise HTTPException(404, "없는 파일")
    return FileResponse(WEB / "vendor" / name, media_type="text/javascript", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/web/mascot/{name}.svg", include_in_schema=False)
def web_mascot(name: str):
    from fastapi.responses import FileResponse
    if name not in _MASCOTS:
        raise HTTPException(404, "없는 파일")
    return FileResponse(WEB / "mascot" / f"{name}.svg", media_type="image/svg+xml",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/web/img/{name}.png", include_in_schema=False)
def web_image(name: str):
    from fastapi.responses import FileResponse
    if name not in _IMAGES:
        raise HTTPException(404, "없는 파일")
    return FileResponse(WEB / "img" / f"{name}.png", media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/me", include_in_schema=False)
def me(user=Depends(_login_user)):
    from app import users
    p = _notion(users.get_profile, user)
    return {"email": user.email, "created_at": p.get("created_at"), "privacy_agreed_at": p.get("privacy_agreed_at")}


@app.delete("/me", include_in_schema=False)
def delete_me(user=Depends(_login_user)):
    """회원 탈퇴: auth 사용자 삭제 → profiles·설정·노션 연결이 on delete cascade로 함께 삭제."""
    from app import users
    _notion(users.delete_account, user)
    return {"deleted": True}


class ChatIn(BaseModel):
    query: str = Field(min_length=1, max_length=20000)
    conversation_id: str = Field("", max_length=100)


def _notion_context(user) -> str:
    """새 대화 첫 메시지에 붙이는 한 줄: 지금 노션 연결 상태와 허용된 페이지 제목. 다시 연결하면 화면이 새 대화로 시작하므로
    에이전트가 예전 연결 상태를 기억해 틀리게 답하지 않는다. 실패하면 붙이지 않는다 (대화는 계속)."""
    from app import notion_connect as nc
    from app import notion_templates as nt
    try:
        st = nc.status(user)
        if not st["connected"]:
            return ("[시스템 참고, 사용자 요청 아님] 이 사용자는 노션을 연결하지 않았다. 노션 작업을 부탁하면 "
                    "홈페이지 왼쪽 '연결' 메뉴에서 노션을 연결하라고 안내할 것.")
        found = nt.request(nc.token_for(user), "POST", "/search", {"page_size": 20, "filter": {"property": "object", "value": "page"}})
        titles = []
        for p in found.get("results", []):
            if (p.get("parent") or {}).get("type") in ("data_source_id", "database_id"):
                continue  # 데이터베이스 행은 빼고 페이지만
            t = next((nt._plain(v.get("title")) for v in (p.get("properties") or {}).values() if v.get("type") == "title"), "")
            titles.append((t or "(제목 없음)")[:40])
    except Exception as e:  # 노션·DB 오류여도 대화는 막지 않는다
        log.warning("notion context skipped: %s", type(e).__name__)
        return ""
    pages = ", ".join(f"'{t}'" for t in titles[:15]) or "없음"
    return (f"[시스템 참고, 사용자 요청 아님] 노션 연결됨 (워크스페이스 '{st.get('workspace_name') or '이름 없음'}'). "
            f"허용된 페이지: {pages}. 사용자의 경험·자격·프로젝트 등 노션 기록 내용이 필요하면 notion_user_context로 본문을 읽을 것 "
            "(notion_pages는 저장 위치 찾기용, 예전 대화의 노션 상태는 무시).")


def _pending_label(row: dict) -> str:
    """확인 결과를 알릴 때 쓸 짧은 이름. preview는 app/notion_templates.py·app/exams.py의 preview_* 모양."""
    p = row.get("preview") or {}
    kind, action = row["kind"], row.get("action")
    if kind in ("notion_create", "notion_note"):
        return f"'{p.get('page_title') or p.get('title') or ''}' 만들기".strip()
    if kind == "notion_edit":
        return {"update_block": "블록 수정", "delete_blocks": "블록 삭제", "insert_blocks": "내용 넣기", "add_row": "행 추가",
               "update_row": "행 수정"}.get(action, "노션 편집")
    if kind == "notion_move":
        return "이동"
    if kind in ("notion_schedule_save", "notion_schedule_edit"):
        title = p.get("title") or (p.get("current") or {}).get("title") or ""
        return f"일정 '{title}'" if title else "일정"
    return kind


def _pending_result_note(user) -> str:
    """지난 대화에서 확인 대기로 남겨 둔 작업의 결과(승인 실행 완료·실패·거절)를, 다음 메시지에 한 번만 알린다.
    새 대화든 이어지는 대화든(메시지마다) 확인하므로, 사용자가 홈페이지에서 승인·거절한 뒤 아무 말이나 하면 전달된다."""
    from app import pending_actions as PA
    rows = PA.unnotified_results(user)
    if not rows:
        return ""
    lines = []
    for r in rows:
        label = _pending_label(r)
        if r["status"] == "rejected":
            lines.append(f"- {label}: 사용자가 거절해 실행하지 않았습니다")
        elif (r.get("result") or {}).get("ok"):
            lines.append(f"- {label}: 사용자가 승인해 완료했습니다")
        else:
            lines.append(f"- {label}: 사용자가 승인했지만 실행 중 오류가 있었습니다 ({(r.get('result') or {}).get('message') or '알 수 없음'})")
    PA.mark_notified(user, [r["id"] for r in rows])
    return "[시스템 참고, 사용자 요청 아님] 앞서 확인을 기다리던 작업 결과:\n" + "\n".join(lines)


def _dify_call(body: ChatIn, user) -> tuple[str, str, dict]:
    """홈페이지 대화 한 번에 필요한 (주소, 키, 보낼 값). 누구의 요청인지는 서버가 서명한 agent_token을 inputs로 넣어
    알린다 (LLM이 채우는 값이 아님). Dify 키·주소는 서버 환경변수에만 있다."""
    from app import users
    base, key = os.environ.get("DIFY_API_BASE", "").rstrip("/"), os.environ.get("DIFY_API_KEY", "")
    if not base or not key:
        raise HTTPException(503, "에이전트가 아직 연결되지 않았어요 (서버에 DIFY_API_BASE·DIFY_API_KEY 설정 필요)")
    token, _ = _notion(users.make_agent_token, user)
    query = body.query
    if not body.conversation_id:  # 새 대화 첫 메시지에만 (메시지마다 노션을 검색하지 않게)
        ctx = _notion_context(user)
        query = f"{ctx}\n\n{body.query}" if ctx else body.query
    note = _pending_result_note(user)  # 메시지마다 확인 (새 대화든 이어지는 대화든)
    if note:
        query = f"{note}\n\n{query}"
    return f"{base}/chat-messages", key, {"query": query, "inputs": {"agent_token": token},
                                          "conversation_id": body.conversation_id, "user": user.id}


@app.post("/agent/chat", include_in_schema=False)
def agent_chat(body: ChatIn, user=Depends(_login_user)):
    """홈페이지 대화 → Dify. 답이 다 될 때까지 기다렸다가 한 번에 돌려준다 (스트리밍이 막힌 환경의 대비책)."""
    import httpx
    body, rail = _input_rail(body)
    if rail.blocked:  # LLM을 부르지 않고 정해진 답만 돌려준다
        return {"answer": rail.message, "conversation_id": body.conversation_id, "guardrail": rail.category}
    url, key, payload = _dify_call(body, user)
    try:
        status, d = _dify_stream(url, key, payload, user=user)
    except httpx.HTTPError:
        raise HTTPException(503, "에이전트 서버에 연결하지 못했어요. 잠시 후 다시 시도해 주세요")
    if status != 200:
        raise HTTPException(*_dify_fail(status, body.conversation_id))
    if rail.action == "mask":
        d = {**d, "answer": f"{rail.message}\n\n{d['answer']}", "guardrail": rail.category}
    return d


@app.post("/agent/chat/stream", include_in_schema=False)
def agent_chat_stream(body: ChatIn, user=Depends(_login_user)):
    """홈페이지 대화 → Dify. 답 조각과 진행 상황을 생기는 대로 화면에 흘려보낸다 (SSE).

    HTTP 상태는 본문보다 먼저 나가므로, Dify 호출이 실패해도 200으로 열고 본문에 error 를 실어 알린다."""
    import httpx
    body, rail = _input_rail(body)
    headers = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
    if rail.blocked:  # LLM을 부르지 않는다. 화면은 done 의 answer 를 그대로 말풍선에 쓴다
        done = {"type": "done", "answer": rail.message, "conversation_id": body.conversation_id,
                "message_id": "", "metadata": {}, "files": [], "guardrail": rail.category}
        return StreamingResponse(iter([_sse(done)]), media_type="text/event-stream", headers=headers)
    url, key, payload = _dify_call(body, user)

    def gen():
        if rail.action == "mask":  # 가렸다는 사실을 답 맨 앞에 알린다
            yield _sse({"type": "delta", "text": f"{rail.message}\n\n"})
        try:
            for u in _dify_updates(url, key, payload, user=user):
                if u.get("type") != "open":
                    # Dify가 실패한 대화는 기록(예: 모델이 거절한 질문)이 다음 요청에 다시 실려 또 실패할 수 있다:
                    # 화면이 다음 메시지부터 새 대화로 시작하게 reset을 붙인다 (우리 쪽 시간 초과는 제외)
                    yield _sse({**u, "reset": True} if u.get("type") == "error" and u.get("code") != "timeout" else u)
                    continue
                if u["status"] != 200:
                    status, detail = _dify_fail(u["status"], body.conversation_id)
                    yield _sse({"type": "error", "code": str(status), "message": detail, "reset": True})
                    return
        except httpx.HTTPError:
            yield _sse({"type": "error", "code": "connect",
                        "message": "에이전트 서버에 연결하지 못했어요. 잠시 후 다시 시도해 주세요"})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             # 중간에 모아 두면 흘려보내는 뜻이 없다: 프록시·브라우저 캐시를 끈다
                             headers=headers)


def _input_rail(body: ChatIn):
    """입력 레일(app/guardrails.py)을 거친 (body, 판정). 막힌 이유만 로그에 남기고 사용자 문장은 남기지 않는다."""
    from app import guardrails as G
    v = G.check_input(body.query)
    if v.action != "pass":
        log.warning("guardrail %s: %s", v.action, v.category)
    if v.action == "mask":
        body = body.model_copy(update={"query": v.text})
    return body, v


def _sse(update: dict) -> str:
    """화면으로 보낼 갱신 한 건. Dify가 쓰는 것과 같은 `data: {JSON}` 모양으로 보낸다."""
    return "data: " + json.dumps(update, ensure_ascii=False) + "\n\n"


class StopIn(BaseModel):
    task_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")


@app.post("/agent/chat/stop", include_in_schema=False)
def agent_chat_stop(body: StopIn, user=Depends(_login_user)):
    """홈페이지의 [멈추기]. task_id는 /agent/chat/stream이 흘려보낸 {"type": "task"} 갱신에서 화면이 받아 보낸다.
    Dify가 user로 같은 요청의 사용자인지 확인하므로, 다른 사람의 task_id를 보내도 멈추지 못한다."""
    import httpx
    base, key = os.environ.get("DIFY_API_BASE", "").rstrip("/"), os.environ.get("DIFY_API_KEY", "")
    if not base or not key:
        raise HTTPException(503, "에이전트가 아직 연결되지 않았어요")
    try:
        r = httpx.post(f"{base}/chat-messages/{body.task_id}/stop", headers={"Authorization": f"Bearer {key}"},
                       json={"user": user.id}, timeout=10)
    except httpx.HTTPError:
        raise HTTPException(503, "에이전트 서버에 연결하지 못했어요")
    if r.status_code != 200:
        log.warning("dify chat stop failed: HTTP %s", r.status_code)
        raise HTTPException(502, f"멈추지 못했어요 (HTTP {r.status_code})")
    return {"stopped": True}


def _dify_fail(status: int, conversation_id: str) -> tuple[int, str]:
    """Dify 호출 실패 → 사람이 읽을 (상태, 문구)."""
    if status == 404 and conversation_id:
        return 409, "이전 대화를 찾지 못했어요. 새로고침 후 다시 시작해 주세요"
    if status == 504:
        return 504, "답을 만드는 데 너무 오래 걸려 멈췄어요. 질문을 나눠서 다시 물어봐 주세요"
    log.warning("dify chat failed: HTTP %s", status)
    return 502, f"에이전트가 응답하지 못했어요 (HTTP {status})"


CHAT_DEADLINE = 270  # Vercel 함수 한도 300초보다 먼저 끝내고 알린다


def _new_pending_updates(user, seen: set):
    """이 사용자의 지금 확인 대기(pending) 작업 중, 이번 스트림에서 아직 안 알린 것 → confirm 갱신.
    notion_create 등 쓰기 도구가 Dify 이벤트 바깥(별도 HTTP 요청, X-API-Key+agent_token)에서 만든 행이라
    Dify의 SSE 자체에는 안 실려 온다: user_id로 맞춰 서버가 직접 더 생긴 게 있는지 확인한다."""
    from app import pending_actions as PA
    for row in PA.list_pending(user):
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        yield {"type": "confirm", "id": row["id"], "kind": row["kind"], "action": row.get("action"), "preview": row["preview"]}


WEB_TOOLS = ("searchNews", "read_article")


def _web_tool_seen(e: dict) -> bool:
    """이번 턴에 웹 도구 이벤트가 지나갔는가. Agent 앱은 agent_thought.tool(여러 개면 ';'로 이음),
    Chatflow는 노드 제목·agent_log 라벨에 도구 이름이 보이는지로 본다.
    shortcut: Chatflow는 이름이 제목·라벨에 드러날 때만 잡는다, 실제 Dify 이벤트에서 안 잡히면 tool_name 등 필드를 확인해 넓힌다."""
    names = set((e.get("tool") or "").split(";"))
    d = e.get("data") if isinstance(e.get("data"), dict) else {}
    text = f"{d.get('title') or ''} {d.get('label') or ''}"
    return any(t in names or t in text for t in WEB_TOOLS)


def _dify_updates(url: str, key: str, payload: dict, user=None):
    """_dify_stream_updates 와 같다. 여기에 더해, 이번 턴에 웹 도구 이벤트가 보이면 이 사용자에 "웹 사용" 표시를
    켜고(노션 새로 쓰기에 확인을 받게, app/pending_actions.py) 스트림이 끝나면(message_end 뒤·오류·끊김 모두) 끈다."""
    from app import pending_actions as PA
    flagged = False
    try:
        for u in _dify_stream_updates(url, key, payload, user=user):
            if u.get("type") == "_event":
                if user is not None and not flagged and _web_tool_seen(u["event"]):
                    flagged = True
                    _try(PA.set_stream_web, user, True)
                continue
            yield u
    finally:
        if flagged:
            _try(PA.set_stream_web, user, False)


def _try(fn, *args) -> None:
    """부가 표시용 호출. Supabase에 문제가 있어도 대화 자체는 계속된다."""
    try:
        fn(*args)
    except Exception as e:
        log.warning("%s failed: %s", fn.__name__, type(e).__name__)


def _dify_stream_updates(url: str, key: str, payload: dict, user=None):
    """Dify 스트리밍 호출 → 화면용 갱신(app/dify_stream.py 의 모양)을 하나씩.

    첫 항목은 항상 {"type": "open", "status": HTTP 상태} 다 (200이 아니면 거기서 끝난다).
    블로킹 호출은 답이 다 될 때까지 한 바이트도 안 와서 Cloudflare 터널(100초 무응답이면 끊음)을 넘는 긴 답이
    끊긴다. 스트리밍은 Dify가 10초마다 ping을 보내 연결이 유지된다.

    user를 주면(홈페이지 호출) 두 가지를 더 한다: (1) 노션 쓰기 도구가 확인 대기로 남긴 pending_actions를
    감지해 confirm 갱신으로 알린다. (2) 답 안에 PROMPT_LEAK_CANARY(시스템 프롬프트에 심어 둔 표식)가 보이면
    유출 의심으로 보고 그 자리에서 스트림을 끊는다."""
    import time
    import httpx
    from app import dify_stream as DS
    deadline = time.monotonic() + CHAT_DEADLINE
    canary = os.environ.get("PROMPT_LEAK_CANARY", "")
    reply = DS.Reply(payload.get("conversation_id") or "", canary=canary)
    seen_pending: set = set()
    with httpx.stream("POST", url, headers={"Authorization": f"Bearer {key}"}, json={**payload, "response_mode": "streaming"},
                      timeout=httpx.Timeout(30, read=60)) as r:
        if r.status_code != 200:
            r.read()  # 본문을 버려 연결을 정리한다 (키가 로그에 남지 않게 내용은 읽지 않는다)
            yield {"type": "open", "status": r.status_code}
            return
        yield {"type": "open", "status": 200}
        sent_task = False
        for e in DS.sse_events(r.iter_lines()):
            if time.monotonic() > deadline:
                yield from reply.flush()
                yield {"type": "error", "code": "timeout", "message": "답이 너무 오래 걸려 멈췄어요"}
                return
            if e.get("event") == "ping":  # 화면 쪽 프록시도 끊기지 않게 그대로 전달한다
                yield {"type": "ping"}
                continue
            if not sent_task and e.get("task_id"):  # [멈추기] 버튼이 Dify에 알려 줄 task_id. 한 번만 보낸다
                sent_task = True
                yield {"type": "task", "task_id": e["task_id"]}
            yield {"type": "_event", "event": e}  # _dify_updates 가 웹 도구 표시에 쓰고 버린다 (화면엔 안 나감)
            yield from reply.feed(e)
            if reply.error and reply.error.get("code") == "prompt_leak":
                return  # 유출 의심: 바로 멈춘다 (Dify 연결도 여기서 닫는다)
            if user is not None and e.get("event") in ("agent_thought", "node_finished"):
                yield from _new_pending_updates(user, seen_pending)  # 도구 호출이 막 끝났을 법한 때만 확인
    if reply.done:  # message_end·error 로 이미 끝을 알렸다
        return
    if reply.error and not reply.answer:  # 답 한 조각도 없이 워크플로가 실패했다
        yield {"type": "error", **reply.error}
        return
    yield from reply.flush()  # canary 검사로 들고 있던 끝 글자
    yield reply.result()  # message_end 없이 끊겨도 받은 만큼은 답으로 준다


def _dify_stream(url: str, key: str, payload: dict, user=None) -> tuple[int, dict]:
    """Dify 스트리밍 호출 → (상태, {answer, conversation_id}). 조각을 다 모아 한 번에 돌려준다."""
    status, done, pending = 0, None, []
    for u in _dify_updates(url, key, payload, user=user):
        kind = u.get("type")
        if kind == "open":
            status = u["status"]
            if status != 200:
                return status, {}
        elif kind == "error":
            if u.get("code") == "timeout":
                return 504, {}
            log.warning("dify chat stream error: %s", u.get("code"))
            return 502, {}
        elif kind == "confirm":  # SSE가 아닌 이 길(스트리밍이 막힌 환경 대비책)에서는 한 번에만 보여줄 수 있다
            pending.append({k: u[k] for k in ("id", "kind", "action", "preview")})
        elif kind == "done":
            done = u
    if done is None:
        return 502, {}
    return status, {"answer": done["answer"], "conversation_id": done["conversation_id"], **({"pending": pending} if pending else {})}


# ======================= 홈 화면: 최신 뉴스, 할 일(사용자 노션) =======================
PAGE = 12


def _news_keyword(user, keyword: str) -> str:
    """키워드를 안 주면 첫 브리핑 분야의 첫 관심 항목, 없으면 예전 뉴스 키워드(user_keywords), 그것도 없으면 '취업'."""
    from app import briefing as B
    from app import users
    kw = " ".join(keyword.split())
    if kw:
        return kw
    try:
        rows = B.interests(user)
    except users.UserError:
        rows = []
    if rows:
        return rows[0]["items"][0]
    try:  # shortcut: user_keywords 정리(홈페이지 7번) 전까지만 쓰는 예전 경로
        saved = users.list_rows(user, "keywords")
    except users.UserError:
        saved = []
    return saved[0]["keyword"] if saved else "취업"


@app.get("/home/news", include_in_schema=False)
def home_news(user=Depends(_login_user), keyword: str = Query("", max_length=30), page: int = Query(0, ge=0, le=1000)):
    """네이버 뉴스: 최근 7일, 분류 구분 없이 한 목록, 중복 제외. page마다 다음 12건, 끝나면 처음부터.
    (구글 Gemini 검색은 토큰 비용 때문에 2026-11-13에 껐다: docs/service-design.md)"""
    kw = _news_keyword(user, keyword)
    try:
        items, fetched_at = NEWS.search_all(kw, 7)
    except Exception as e:  # 뉴스가 안 돼도 홈 화면은 떠야 한다
        log.warning("home news failed: %s", type(e).__name__)
        return {"keyword": kw, "items": [], "reason": "뉴스를 불러오지 못했어요. 잠시 후 다시 시도해 주세요"}
    pages = max(1, -(-len(items) // PAGE))
    slot = page % pages
    return {"keyword": kw, "source": "naver", "fetched_at": fetched_at, "total": len(items), "page": page,
            "items": items[slot * PAGE:(slot + 1) * PAGE],
            "notice": "네이버는 처음 기사부터 다시 보여 드려요" if page and slot == 0 and pages > 1 else ""}


@app.get("/home/papers", include_in_schema=False)
def home_papers(user=Depends(_login_user), keyword: str = Query("", max_length=30)):
    """관심 키워드의 최근 5년 논문 (OpenAlex, 관련도순 6건). 검색어 기본값은 최신 뉴스와 같다."""
    from app import papers as P
    kw = _news_keyword(user, keyword)
    try:
        items = P.search(kw)
    except Exception as e:  # 논문이 안 돼도 화면은 떠야 한다
        log.warning("home papers failed: %s", type(e).__name__)
        return {"keyword": kw, "items": [], "reason": "논문을 불러오지 못했어요. 잠시 후 다시 시도해 주세요"}
    return {"keyword": kw, "source": "OpenAlex", "fetched_at": datetime.now(src.KST).isoformat(timespec="seconds"),
            "items": items, "reason": None if items else f"'{kw}'로 최근 {P.YEARS}년 논문을 찾지 못했어요. 다른 키워드로 찾아보세요"}


# ======================= 텔레그램 알림 (app/notify.py) =======================
class MorningIn(BaseModel):
    morning_on: bool
    morning_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="HH:MM (한국 시간)")


class ReportPrefsIn(BaseModel):
    greeting: str = Field("", max_length=60, description="첫 줄 인사 (비우면 보내는 시각·계절·날씨에 맞춘 자동 인사)")
    sections: list[str] = Field(default_factory=lambda: ["weather", "todos", "reminders", "exams", "news"], max_length=6,
                                description="보낼 칸과 순서: weather, todos, reminders, exams, news, briefing(Paperclip 주간 브리핑)")
    playlist: bool = True
    todo_days: int = Field(3, ge=0, le=7)
    news_per_keyword: int = Field(3, ge=1, le=5)
    news_summary: bool = True
    links: bool = True
    emoji: bool = True
    reminder_prefix: str = Field("⏰ 알림:", max_length=20)
    briefing_offer: bool = True


class ReportRequestIn(BaseModel):
    text: str = Field(min_length=2, max_length=300, description="원하는 리포트를 말로 (예: 뉴스는 빼고 시험 일정 먼저)")


class ReminderIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    remind_at: datetime = Field(description="알림 시각 (ISO 8601, 시간대가 없으면 한국 시간)")


@app.post("/telegram/webhook", include_in_schema=False)
def telegram_webhook(update: dict, secret: str | None = Header(None, alias="X-Telegram-Bot-Api-Secret-Token")):
    """텔레그램이 봇 메시지를 보내는 곳. setWebhook 때 정한 secret_token이 맞아야 처리한다."""
    from app import notify
    try:
        expected = notify.webhook_secret()
    except Exception:
        raise HTTPException(503, "server not configured")
    if not secret or not secrets.compare_digest(secret, expected):
        raise HTTPException(401, "bad secret")
    try:
        notify.handle_update(update)
    except Exception as e:  # 텔레그램이 같은 메시지를 계속 다시 보내지 않게 200으로 답한다
        log.warning("telegram update failed: %s", type(e).__name__)
    return {"ok": True}


class AdminSummaryIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@app.post("/notify/admin-summary", include_in_schema=False, dependencies=[Depends(require_key)])
def notify_admin_summary(body: AdminSummaryIn):
    """관리용: 주간 점검 요약(숫자·링크만)을 운영자 텔레그램으로 보낸다. 봇 토큰은 서버 밖으로 나가지 않는다."""
    from app import notify
    if not _notion(notify.admin_summary, body.text):
        raise HTTPException(502, "텔레그램 전송 실패")
    return {"sent": True}


@app.post("/telegram/setup", include_in_schema=False, dependencies=[Depends(require_key)])
def telegram_setup():
    """관리용: 서버가 자기 봇 토큰으로 웹훅을 등록한다 (봇 토큰을 바꾼 뒤 한 번 호출)."""
    from app import notify
    home = os.environ.get("HOME_URL", "")
    base = home.rstrip("/") if home.startswith("https://") else "https://career-copilot-api.vercel.app"
    return _notion(notify.setup_webhook, base)


@app.get("/notify/telegram", include_in_schema=False)
def notify_status(user=Depends(_login_user)):
    from app import notify
    return _notion(notify.status, user)


@app.delete("/notify/telegram", include_in_schema=False)
def notify_unlink(user=Depends(_login_user)):
    from app import notify
    _notion(notify.unlink, user)
    return {"linked": False}


@app.patch("/notify/settings", include_in_schema=False)
def notify_settings(body: MorningIn, user=Depends(_login_user)):
    from app import notify
    return _notion(notify.set_morning, user, body.morning_on, body.morning_time)


@app.patch("/notify/report", include_in_schema=False)
def notify_report(body: ReportPrefsIn, user=Depends(_login_user)):
    """아침 리포트·알림 메시지 꾸미기 (인사, 칸 순서·켜고 끄기, 할 일 기간, 뉴스 수, 요약, 알림 머리말)."""
    from app import notify
    cur = _notion(notify.get_prefs, user.id)
    return _notion(notify.set_prefs, user, {**body.model_dump(), "request": cur["request"]})


@app.post("/notify/report/request", include_in_schema=False)
def notify_report_request(body: ReportRequestIn, user=Depends(_login_user)):
    """말로 한 요청을 리포트 설정으로 바꿔 저장하고, 바뀐 점을 돌려준다."""
    from app import notify
    return _notion(notify.apply_request, user, body.text)


@app.post("/notify/test", include_in_schema=False)
def notify_test(user=Depends(_login_user)):
    """지금 설정으로 아침 리포트를 한 번 보내 본다 (2분에 한 번)."""
    from app import notify
    return _notion(notify.send_test, user)


@app.get("/home/reminders", include_in_schema=False)
def reminders_list(user=Depends(_login_user)):
    from app import notify
    return {"items": _notion(notify.list_reminders, user)}


@app.post("/home/reminders", include_in_schema=False)
def reminders_add(body: ReminderIn, user=Depends(_login_user)):
    from app import notify
    return _notion(notify.add_reminder, user, body.title, body.remind_at)


@app.delete("/home/reminders/{rid}", include_in_schema=False)
def reminders_delete(rid: int, user=Depends(_login_user)):
    from app import notify
    _notion(notify.delete_reminder, user, rid)
    return {"deleted": True}


@app.post("/cron/tick", include_in_schema=False)
def cron_tick(authorization: str | None = Header(None)):
    """Supabase pg_cron이 1분마다 부른다 (Authorization: Bearer CRON_SECRET)."""
    from app import notify
    expected = os.environ.get("CRON_SECRET", "")
    if not expected or not secrets.compare_digest(authorization or "", f"Bearer {expected}"):
        raise HTTPException(401, "bad cron secret")
    from app import pending_actions as PA
    _try(PA.cleanup)  # 만료·처리 후 하루 지난 확인 대기 행 정리 (실패해도 알림 보내기는 계속)
    return _notion(notify.tick)


class InterestIn(BaseModel):
    keyword: str = Field(min_length=1, max_length=30)
    category: str = Field("tech", pattern=r"^[a-z_]{1,20}$")


def _interest_list(rows: list[dict]) -> dict:
    return {"items": list(dict.fromkeys(r["keyword"] for r in rows))}  # 같은 키워드가 분류별로 여러 줄이어도 한 번만


@app.get("/home/interests", include_in_schema=False)
def home_interests(user=Depends(_login_user)):
    """내 관심 분야(뉴스 키워드). 첫 번째가 뉴스 기본 키워드."""
    from app import users
    return _interest_list(_notion(users.list_rows, user, "keywords"))


@app.post("/home/interests", include_in_schema=False)
def add_interest(body: InterestIn, user=Depends(_login_user)):
    """관심 분야 추가 (최대 20개는 DB 트리거가 막는다). 이미 있으면 그대로."""
    from app import users
    kw = " ".join(body.keyword.split())
    if not kw:
        raise HTTPException(422, "관심 분야를 적어 주세요")
    category = body.category if body.category in NEWS.CATEGORIES else "tech"
    rows = _notion(users.list_rows, user, "keywords")
    if not any(r["keyword"] == kw for r in rows):
        rows = _notion(users.replace_rows, user, "keywords", rows + [{"keyword": kw, "category": category}])
    return _interest_list(rows)


@app.delete("/home/interests", include_in_schema=False)
def delete_interest(keyword: str = Query(..., min_length=1, max_length=30), user=Depends(_login_user)):
    from app import users
    rows = _notion(users.list_rows, user, "keywords")
    return _interest_list(_notion(users.replace_rows, user, "keywords", [r for r in rows if r["keyword"] != keyword]))


# ======================= 커리어 브리핑 (app/briefing.py) =======================
class BriefingInterestIn(BaseModel):
    items: list[str] = Field(min_length=1, max_length=8, description="관심 항목 1~4개 (서버가 정리·검사, 동의어가 3개 미만이면 서버가 Dify로 채움)")
    synonyms: dict[str, list[str]] = Field(default_factory=dict, description="{항목: [동의어]}; 자동 표시는 서버가 이어받음")


class BriefingOrderIn(BaseModel):
    field_ids: list[UUID] = Field(min_length=1, max_length=3)


class DeepSearchIn(BaseModel):
    field_id: UUID
    item: str = Field(min_length=1, max_length=30)


@app.get("/home/briefing/fields", include_in_schema=False)
def briefing_fields(user=Depends(_login_user)):
    from app import briefing as B
    return {"items": _notion(B.fields, user)}


@app.get("/home/briefing/interests", include_in_schema=False)
def briefing_interests(user=Depends(_login_user)):
    """내 브리핑 분야들 (최대 3개, 순서대로): 항목·동의어·자동 동의어(synonyms_auto)."""
    from app import briefing as B
    return {"items": _notion(B.interests, user)}


@app.put("/home/briefing/interests/{field_id}", include_in_schema=False)
def briefing_save_interest(field_id: UUID, body: BriefingInterestIn, user=Depends(_login_user)):
    """분야 추가 또는 수정. 새 분야는 비어 있는 가장 앞 순서로 (3개 넘으면 409)."""
    from app import briefing as B
    return {"items": _notion(B.save_interest, user, str(field_id), body.items, body.synonyms)}


@app.delete("/home/briefing/interests/{field_id}", include_in_schema=False)
def briefing_delete_interest(field_id: UUID, user=Depends(_login_user)):
    from app import briefing as B
    return {"items": _notion(B.delete_interest, user, str(field_id))}


@app.put("/home/briefing/order", include_in_schema=False)
def briefing_order(body: BriefingOrderIn, user=Depends(_login_user)):
    from app import briefing as B
    return {"items": _notion(B.reorder, user, [str(f) for f in body.field_ids])}


@app.get("/home/briefing/suggest", include_in_schema=False)
def briefing_suggest(user=Depends(_login_user)):
    """노션 기록에서 진로 관련 추천 키워드 (이미 저장한 키워드는 뺌). 노션 미연결이면 빈 목록."""
    from app import briefing as B
    mine = [i for r in _notion(B.interests, user) for i in r.get("items") or []]
    return B.suggest_keywords(user, mine)


@app.get("/home/briefing", include_in_schema=False)
def briefing_week(field_id: UUID, base_date: date | None = None, user=Depends(_login_user)):
    """분야 하나의 이번 주 추천 (base_date를 주면 그 주). weeks는 받은 주 목록 (최근 순)."""
    from app import briefing as B
    return _notion(B.briefing, user, str(field_id), base_date.isoformat() if base_date else None)


@app.get("/home/briefing/deep-search", include_in_schema=False)
def briefing_deep_search_status(user=Depends(_login_user)):
    from app import briefing as B
    return _notion(B.deep_search_status, user)


@app.post("/home/briefing/deep-search", include_in_schema=False)
def briefing_deep_search(body: DeepSearchIn, user=Depends(_login_user)):
    from app import briefing as B
    return _notion(B.request_deep_search, user, str(body.field_id), body.item)


class TodoIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    date: str | None = Field(None, description="YYYY-MM-DD")


class TodoDone(BaseModel):
    done: bool


def _todo_call(user, fn, *args):
    """노션 미연결이면 409 → 화면이 '설정에서 노션 연결' 안내를 띄운다."""
    from app import notion_connect as nc
    token = _notion(nc.token_for, user)
    return _notion(fn, user, token, *args)


@app.get("/home/todos", include_in_schema=False)
def home_todos(user=Depends(_login_user)):
    from app import notion_todos as nt_todo
    return _todo_call(user, nt_todo.list_todos)


@app.post("/home/todos", include_in_schema=False)
def home_todo_add(body: TodoIn, user=Depends(_login_user)):
    from app import notion_todos as nt_todo
    return _todo_call(user, nt_todo.add_todo, body.title, body.date)


class ExamIn(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    exam_date: str | None = Field(None, description="YYYY-MM-DD")
    link: str | None = Field(None, max_length=2000, description="공지사항 게시판 주소 (http/https)")


@app.post("/home/exams", include_in_schema=False)
def home_exam_add(body: ExamIn, user=Depends(_login_user)):
    from app import exams
    return _todo_call(user, exams.add_exam, body.title, body.exam_date, body.link)


@app.get("/home/exams", include_in_schema=False)
def home_exams(user=Depends(_login_user)):
    """캘린더용: 사용자 노션 '시험' 데이터베이스의 접수 기간·시험일·결과 발표 (적힌 값 그대로)."""
    from app import exams
    r = _todo_call(user, exams.list_exams)
    return {"items": _notion(exams.with_watch, r["items"], datetime.now(src.KST).date())}


@app.get("/home/records", include_in_schema=False)
def home_records(user=Depends(_login_user)):
    """캘린더용: 에이전트가 저장한 노션 '일정' 데이터베이스 행 (구분이 시험 접수·시험·성적 발표면 exam=true)."""
    from app import exams
    return _todo_call(user, exams.list_records)


@app.patch("/home/todos/{row_id}", include_in_schema=False)
def home_todo_done(row_id: str, body: TodoDone, user=Depends(_login_user)):
    from app import notion_todos as nt_todo
    return _todo_call(user, nt_todo.set_done, row_id, body.done)


# ======================= 사용자별 노션 도구 (Dify 에이전트용) =======================
# 누구의 노션인지는 agent_token(서버가 서명한 1시간짜리 토큰)으로만 정한다. Dify에서는 이 파라미터를
# LLM이 채우지 않도록 시작 변수 agent_token으로 고정해 둔다. 서명을 서버가 확인하므로 지어낸 값은 통과하지 못한다.
AGENT_TOKEN_DESC = "사용자 확인용 토큰. Dify에서 시작 변수 agent_token으로 고정 (LLM이 채우지 않음)"
NOT_CONNECTED = {"status": "not_connected",
                 "reason": "이 사용자는 노션을 연결하지 않았습니다. 홈페이지(https://career-copilot-api.vercel.app/)에서 '노션 연결'을 먼저 하라고 안내하세요."}


def _agent_notion(agent_token: str):
    """(User, 노션 토큰) 또는 (None, 실패 응답)."""
    from app import notion_connect as nc
    from app import users
    try:
        user = users.verify_agent_token(agent_token or "")
    except users.UserError as e:
        raise HTTPException(401, e.message)
    try:
        return user, nc.token_for(user), None
    except users.UserError as e:
        if e.status == 409:
            return user, None, NOT_CONNECTED
        raise HTTPException(e.status, e.message)


def _maybe_confirm(user, kind: str, action: str | None, params: dict, preview: dict) -> dict | None:
    """삭제·이동·기존 것 덮어쓰기는 항상, 새로 만들기는 방금 웹 도구(뉴스 검색·읽기)를 썼을 때만 사람 확인을 먼저
    받는다(app/pending_actions.py). 확인이 필요하면 pending_actions에 남기고 "확인 대기" 응답을, 필요 없으면
    None을 돌려준다 — None이면 부르는 쪽이 그대로 실제 실행으로 넘어간다."""
    from app import pending_actions as PA
    if not PA.needs_confirmation(user, kind, action):
        return None
    row = PA.create_pending(user, kind, action, params, preview)
    return {"status": "pending_confirmation", "pending_id": row["id"],
           "reason": f"사용자 확인을 기다리는 중입니다 (id: {row['id']}). 홈페이지에서 승인·거절해야 실행됩니다. "
                     "사용자에게 그렇게 안내만 하고, 이미 확인받은 것처럼 되묻거나 결과를 지어내지 마세요. "
                     "실행 결과는 다음 메시지에서 알려드립니다."}


def _notion_call(fn, *args, **kw) -> dict:
    """노션 템플릿 모듈 호출 → 응답. 입력 오류·노션 오류는 status로 돌려 LLM이 사용자에게 설명하게 한다."""
    from app import notion_templates as nt
    from app import users
    try:
        return {"status": "ok", "reason": "", **fn(*args, **kw)}
    except nt.InputError as e:
        return {"status": "invalid", "reason": str(e)}
    except users.UserError as e:  # 홈페이지 찾기 등 일정 모듈 경유 오류
        return {"status": "no_access" if e.status in (404, 409) else "notion_error", "reason": e.message}
    except nt.NotionError as e:
        detail = {"status": e.status, "code": e.code, "message": e.message}
        if e.status in (401, 403, 404):
            return {"status": "no_access", "reason": "노션에서 이 페이지·데이터베이스에 접근할 수 없습니다. 노션 연결 때 허용한 페이지인지 확인하라고 안내하세요.",
                    "detail": detail}
        return {"status": "notion_error", "reason": f"노션 오류 (HTTP {e.status} {e.code}): {e.message}", "detail": detail}


@app.get("/notion/templates", dependencies=[Depends(require_key)], operation_id="notion_templates",
         summary="노션 템플릿 목록 (자격증 준비, 프로젝트 회고, 시험 일정 관리, 주간 계획)")
def notion_templates_list():
    """사용자가 노션에 정리 페이지를 만들고 싶어 할 때 먼저 호출. 템플릿마다 id, 이름, 설명, 입력값(name, label, required), 미리보기."""
    from app import notion_templates as nt
    return {"status": "ok", "reason": "", "items": nt.list_templates()}


HOME = "home"
HOME_DESC = "'home'이면 사용자의 홈페이지(노션 연결 때 허용한 가장 처음 만든 최상위 페이지)"


def _home(token: str, page_id: str) -> str:
    """'home' → 사용자의 홈페이지 id. 그 밖의 값은 그대로."""
    from app import notion_todos as todo
    return todo._parent_page(token)["id"] if page_id.strip().lower() == HOME else page_id


def _resolve_home(token: str, page_id: str) -> tuple[str | None, dict | None]:
    """_home()을 안전하게: (대상 page_id 또는 None, 실패하면 status 응답). 허용된 페이지가 하나도 없을 때
    UserError(409)가 나는데, preview_*·실제 실행보다 먼저(게이트 바깥에서) 부르므로 따로 받아 준다."""
    from app import users
    try:
        return (_home(token, page_id) or None), None
    except users.UserError as e:
        return None, {"status": "no_access" if e.status in (404, 409) else "notion_error", "reason": e.message}


@app.get("/notion/pages", dependencies=[Depends(require_key)], operation_id="notion_pages",
         summary="사용자 노션에서 저장 위치로 쓸 수 있는 페이지 찾기")
def notion_pages(agent_token: str = Query(..., description=AGENT_TOKEN_DESC),
                 query: str = Query("", max_length=100, description="페이지 제목 검색어. 비우면 최근 페이지")):
    """사용자가 노션 연결 때 허용한 페이지 중에서 찾는다 (최대 20개). notion_create·notion_note의 parent_page_id로 쓴다.
    사용자의 경험·자격 등 기록 내용을 확인할 때는 이 도구 대신 notion_user_context를 쓸 것."""
    from app import notion_templates as nt
    _, token, fail = _agent_notion(agent_token)
    if fail:
        return fail

    def search():
        found = nt.request(token, "POST", "/search", {"query": query, "page_size": 20,
                                                      "filter": {"property": "object", "value": "page"}})
        items = []
        for p in found.get("results", []):
            title = next((nt._plain(v.get("title")) for v in (p.get("properties") or {}).values()
                          if v.get("type") == "title"), "")
            if p.get("parent", {}).get("type") in ("data_source_id", "database_id"):
                continue  # 데이터베이스 행은 저장 위치가 아님
            items.append({"page_id": p["id"], "title": title or "(제목 없음)", "url": p.get("url")})
        return {"items": items}
    r = _notion_call(search)
    if r["status"] == "ok" and not r["items"]:
        r["reason"] = (f"제목에 '{query.strip()}'이(가) 들어간 페이지가 없습니다. 노션 검색은 제목 글자만 맞추므로 다른 언어·표기의 제목"
                       "(예: '프로필'로 'My Profile')은 찾지 못합니다. query 없이 다시 불러 전체 목록을 보고, "
                       "페이지 내용이 필요하면 notion_user_context를 쓰세요." if query.strip() else
                       "찾은 페이지가 없습니다. 노션 연결 때 페이지를 하나도 허용하지 않았을 수 있습니다.")
    return r


@app.get("/notion/context", dependencies=[Depends(require_key)], operation_id="notion_user_context",
         summary="사용자 노션 기록(프로필·자기소개·경험·자격·프로젝트) 본문을 한 번에 읽기")
def notion_user_context(agent_token: str = Query(..., description=AGENT_TOKEN_DESC),
                        focus: str = Query("", max_length=100, description="이번 질문과 관련된 낱말 (예: '상담 봉사 자격증'). "
                                           "제목이 맞는 페이지를 먼저 읽는다. 비워도 됨"),
                        page_ids: str = Query("", max_length=1000, description="특정 페이지만 읽을 때 page_id를 쉼표로 "
                                              "(앞선 결과의 skipped에서 고른다). 비우면 서버가 골라 읽는다")):
    """사용자의 경험·스펙·자격·목표를 판단하기 전에 먼저 호출한다. 사용자가 기록 페이지를 지정했으면 그 페이지와 하위 페이지만,
    아니면 허용된 페이지 중 에이전트가 만든 페이지(노트 등)를 빼고 관련 제목 우선(같으면 최근 수정 순)으로
    최대 8개 본문을 하위 블록·표·인라인 데이터베이스 행까지 읽어 준다.
    items의 content에 있는 내용만 '기록에서 확인됨'으로 쓰고, skipped의 페이지는 읽지 않은 것이므로 '기록 없음'의 근거로 쓰지 말 것.
    conflicts가 있으면(페이지마다 목표 직무·전공·학년이 다름) 한쪽으로 단정하지 말고 사용자에게 지금 기준을 물을 것.
    샘플·예시·템플릿으로 보이는 페이지는 skipped(skip_reason)로 가거나 sample로 표시되니 사용자 기록 근거로 쓰지 말 것.
    답할 때 실제로 읽은 페이지 제목을 밝힐 것. record_page_set=false이고 기록과 상관없는 페이지가 섞였으면 reason대로 기록 페이지 지정을 제안할 것."""
    from app import notion_connect as nc
    from app import notion_profile as npf
    user, token, fail = _agent_notion(agent_token)
    if fail:
        return fail
    try:
        cfg = nc.profile_settings(user)
    except Exception as e:  # 열 추가(마이그레이션) 전이거나 DB 오류여도 기록 읽기는 막지 않는다
        log.warning("notion profile settings skipped: %s", type(e).__name__)
        cfg = {}
    ids = [i.strip() for i in page_ids.split(",") if i.strip()]
    return _notion_call(npf.collect, token, focus, ids or None,
                        root_id=cfg.get("profile_page_id"), bot_id=cfg.get("bot_id"))


class ProfilePageIn(BaseModel):
    agent_token: str = Field(description=AGENT_TOKEN_DESC)
    page_id: str = Field("", max_length=100, description="기록 페이지로 쓸 page_id (notion_pages·notion_user_context 결과의 것). "
                                                         "비우면 지정 해제")


@app.get("/notion/profile-page", dependencies=[Depends(require_key)], operation_id="notion_profile_page_get",
         summary="사용자가 지정한 노션 기록 페이지(경험·스펙을 정리한 페이지) 확인")
def notion_profile_page_get(agent_token: str = Query(..., description=AGENT_TOKEN_DESC)):
    """지정된 기록 페이지가 무엇인지 물을 때 호출. page가 null이면 아직 지정하지 않은 것."""
    from app import notion_connect as nc
    from app import notion_profile as npf
    from app import users
    user, token, fail = _agent_notion(agent_token)
    if fail:
        return fail
    try:
        pid = nc.profile_settings(user).get("profile_page_id")
    except users.UserError as e:
        return {"status": "notion_error", "reason": e.message}
    if not pid:
        return {"status": "ok", "page": None,
                "reason": "기록 페이지가 지정되지 않았습니다. notion_user_context는 허용된 페이지 중 에이전트가 만든 페이지를 빼고 읽습니다."}
    r = _notion_call(npf.page_info, token, pid)
    if r["status"] != "ok":
        r["reason"] = "지정된 기록 페이지를 열 수 없습니다(연결에서 빠졌거나 삭제됨). 다시 지정하라고 안내하세요. " + r["reason"]
    return r


@app.post("/notion/profile-page", dependencies=[Depends(require_key)], operation_id="notion_profile_page_set",
          summary="노션 기록 페이지 지정·해제: 이후 notion_user_context는 이 페이지와 하위 페이지만 읽는다")
def notion_profile_page_set(body: ProfilePageIn):
    """사용자가 '이 페이지를 내 기록으로 써'라고 하거나, notion_user_context가 기록 페이지 지정을 권할 때 사용한다.
    notion_pages로 후보를 보여 주고 사용자가 고른 페이지로, 동의를 받은 뒤 한 번만 호출할 것. page_id를 비우면 지정을 해제한다."""
    from app import notion_connect as nc
    from app import notion_profile as npf
    from app import users
    user, token, fail = _agent_notion(body.agent_token)
    if fail:
        return fail
    pid, page = body.page_id.strip(), None
    if pid:
        r = _notion_call(npf.page_info, token, pid)
        if r["status"] != "ok":
            return r
        page = r["page"]
    try:
        nc.set_profile_page(user, page["page_id"] if page else None)
    except users.UserError as e:
        return {"status": "notion_error", "reason": e.message}
    return {"status": "ok", "page": page,
            "reason": (f"기록 페이지를 「{page['title']}」로 지정했습니다. 이제 notion_user_context는 이 페이지와 하위 페이지만 읽습니다."
                       if page else "기록 페이지 지정을 해제했습니다. notion_user_context는 허용된 페이지 중 에이전트가 만든 페이지를 빼고 읽습니다.")}


class NotionCreateIn(BaseModel):
    agent_token: str = Field(description=AGENT_TOKEN_DESC)
    template_id: str = Field(description="notion_templates의 id (예: cert-prep)")
    inputs: dict[str, Any] = Field(default_factory=dict, description='템플릿 입력값 {"필드 name": 값}. 날짜는 YYYY-MM-DD')
    parent_page_id: str = Field("", description="만들 위치 (notion_pages의 page_id). 비우면 연결된 홈페이지 아래. " + HOME_DESC)


@app.post("/notion/create", dependencies=[Depends(require_key)], operation_id="notion_create",
          summary="사용자 노션에 템플릿 페이지 만들기 (페이지 + 인라인 데이터베이스 + 달력·보드 보기)")
def notion_create(body: NotionCreateIn):
    """결과의 page_url을 사용자에게 보여 주고, manual_steps가 있으면 그대로 안내. status가 pending_confirmation이면
    아직 안 만든 것이다 — 사용자가 홈페이지에서 승인해야 만들어진다 (방금 웹 도구를 쓴 뒤라 확인이 필요한 경우)."""
    from app import notion_templates as nt
    user, token, fail = _agent_notion(body.agent_token)
    if fail:
        return fail
    parent, fail2 = _resolve_home(token, body.parent_page_id.strip() or HOME)  # 위치를 안 주면 연결된 홈페이지 아래
    if fail2:
        return fail2
    preview = _notion_call(nt.preview_create, token, body.template_id, body.inputs, parent)
    if preview["status"] != "ok":
        return preview
    gated = _maybe_confirm(user, "notion_create", None, {"template_id": body.template_id, "inputs": body.inputs,
                                                         "parent_page_id": parent}, preview)
    return gated or _notion_call(lambda: nt.create(token, body.template_id, body.inputs, parent))


@app.get("/notion/read", dependencies=[Depends(require_key)], operation_id="notion_read",
         summary="사용자 노션 페이지의 블록 목록 또는 데이터베이스 행 목록 읽기")
def notion_read(agent_token: str = Query(..., description=AGENT_TOKEN_DESC),
                page_id: str = Query("", description="페이지 → blocks {index, block_id, type, preview, text, has_children, inner}"),
                database_id: str = Query("", description="데이터베이스 → rows {index, row_id, values}")):
    """notion_edit 전에 호출해 block_id·row_id를 얻는다. 둘 중 하나만 넣을 것.
    preview는 80자까지만이다. 글이 더 길면 text에 전체가, 콜아웃·토글·컬럼처럼 안에 블록이 있으면 inner에 안쪽 글이 있다.
    페이지 내용을 답할 때는 preview가 아니라 text·inner까지 읽고 답할 것."""
    from app import notion_templates as nt
    _, token, fail = _agent_notion(agent_token)
    return fail or _notion_call(nt.read, token, page_id=page_id or None, database_id=database_id or None)


class NotionNoteIn(BaseModel):
    agent_token: str = Field(description=AGENT_TOKEN_DESC)
    title: str = Field(min_length=1, max_length=2000, description="사용자가 정한 제목 그대로")
    content: str = Field("", max_length=50000, description="사용자가 준 내용 그대로 (요약·수정하지 말 것). 줄바꿈은 그대로 문단이 된다")
    parent_page_id: str = Field("", description="저장 위치 (notion_pages의 page_id). 비우면 연결된 홈페이지 아래. " + HOME_DESC)


@app.post("/notion/note", dependencies=[Depends(require_key)], operation_id="notion_note",
          summary="사용자 노션에 노트(하위 페이지) 만들기: 제목·내용을 받은 그대로 저장")
def notion_note(body: NotionNoteIn):
    """결과의 page_url을 보여 줄 것. status가 pending_confirmation이면 방금 웹 도구를 쓴 뒤라 사용자 확인이
    필요한 것이다 — 아직 저장되지 않았다."""
    from app import notion_templates as nt
    user, token, fail = _agent_notion(body.agent_token)
    if fail:
        return fail
    parent, fail2 = _resolve_home(token, body.parent_page_id.strip() or HOME)  # 위치를 안 주면 연결된 홈페이지 아래
    if fail2:
        return fail2
    preview = _notion_call(nt.preview_note, token, body.title, body.content, parent)
    if preview["status"] != "ok":
        return preview
    gated = _maybe_confirm(user, "notion_note", None, {"title": body.title, "content": body.content,
                                                       "parent_page_id": parent}, preview)
    return gated or _notion_call(lambda: nt.note(token, body.title, body.content, parent))


class NotionEditIn(BaseModel):
    agent_token: str = Field(description=AGENT_TOKEN_DESC)
    action: str = Field(description="update_block | delete_blocks | insert_blocks | add_row | update_row")
    page_id: str = Field("", description="update_block·delete_blocks·insert_blocks: 대상 페이지")
    database_id: str = Field("", description="add_row·update_row: 대상 데이터베이스")
    block_id: str = Field("", description="update_block: 고칠 블록. insert_blocks: 이 블록 바로 뒤에 넣는다(비우면 페이지 끝, 'start'면 페이지 맨 위). notion_read의 block_id")
    block_ids: list[str] = Field(default_factory=list, description="delete_blocks: 지울 block_id 목록 (최대 20)")
    row_id: str = Field("", description="update_row: notion_read의 row_id")
    text: str | None = Field(None, description="update_block: 새 글. insert_blocks: 넣을 내용(줄마다 문단, **굵게**·==하이라이트== 가능)")
    checked: bool | None = Field(None, description="update_block: to_do 체크 상태")
    values: dict[str, Any] = Field(default_factory=dict, description='add_row·update_row: {"속성 이름": 값}')


@app.post("/notion/edit", dependencies=[Depends(require_key)], operation_id="notion_edit",
          summary="사용자 노션 블록 수정·삭제, 데이터베이스 행 추가·수정")
def notion_edit(body: NotionEditIn):
    """block_id·row_id는 notion_read 결과의 것만 쓰고, 서버가 그 페이지·DB 소속인지 확인한다. 결과의 before(수정 전
    내용)로 되돌릴 수 있다. update_block·delete_blocks·update_row는 사람 확인을 반드시 거친다(status가
    pending_confirmation) — 아직 안 바뀐 것이니 사용자에게 다시 물을 필요 없이 홈페이지에서 승인해 달라고만 안내할 것.
    insert_blocks는 이미 있는 페이지 안의 원하는 자리(block_id 바로 뒤, 'start'면 맨 위, 비우면 끝)에 새 내용을 넣는다: 새 페이지를 만들지 말고
    '「시험 정보」 제목 아래에 넣어줘'처럼 페이지 안에 넣어 달라고 하면 이것을 쓴다. 제목 바로 아래면 그 제목의 block_id,
    그 제목 구역 끝이면 다음 제목 바로 앞 블록의 block_id를 쓴다.
    add_row·insert_blocks는 평소엔 바로 되지만, 방금 웹 도구를 썼다면 마찬가지로 확인을 거친다."""
    from app import notion_templates as nt
    user, token, fail = _agent_notion(body.agent_token)
    if fail:
        return fail
    if len(body.block_ids) > 20:
        return {"status": "invalid", "reason": "한 번에 최대 20개까지 지울 수 있습니다"}
    preview = _notion_call(nt.preview_edit, token, body.action, page_id=body.page_id or None, database_id=body.database_id or None,
                           block_id=body.block_id or None, block_ids=body.block_ids or None, row_id=body.row_id or None,
                           values=body.values or None, text=body.text)
    if preview["status"] != "ok":
        return preview
    params = {"page_id": body.page_id or None, "database_id": body.database_id or None, "block_id": body.block_id or None,
             "block_ids": body.block_ids or None, "row_id": body.row_id or None, "text": body.text,
             "checked": body.checked, "values": body.values or None}
    gated = _maybe_confirm(user, "notion_edit", body.action, params, preview)
    return gated or _notion_call(nt.edit, token, body.action, page_id=body.page_id or None, database_id=body.database_id or None,
                                 block_id=body.block_id or None, block_ids=body.block_ids or None, row_id=body.row_id or None,
                                 text=body.text, checked=body.checked, values=body.values or None)


class NotionMoveIn(BaseModel):
    agent_token: str = Field(description=AGENT_TOKEN_DESC)
    target_page_id: str = Field(description="옮겨 갈 페이지 (notion_pages의 page_id). " + HOME_DESC)
    page_ids: list[str] = Field(default_factory=list, description="통째로 옮길 페이지 id 목록 (하위 내용·링크 그대로)")
    from_page_id: str = Field("", description="block_ids가 있는 원래 페이지")
    block_ids: list[str] = Field(default_factory=list, description="옮길 블록 (notion_read의 block_id, 최대 50). 대상 페이지 끝에 붙는다")
    after_block_id: str = Field("", description="block_ids를 대상 페이지의 이 블록 바로 뒤에 넣는다 (대상 페이지를 notion_read한 block_id). "
                                               "비우면 끝, 'start'면 맨 위. 같은 페이지 안에서 순서를 바꿀 때도 쓴다")


@app.post("/notion/move", dependencies=[Depends(require_key)], operation_id="notion_move",
          summary="사용자 노션의 페이지 또는 페이지 안 내용(블록)을 다른 페이지 안으로 옮기기")
def notion_move(body: NotionMoveIn):
    """페이지는 링크가 그대로이고, 블록은 새로 복사된 뒤 원래 자리에서 지워진다 (하위 블록이 있는 블록·이미지 등은
    옮기지 못한다). 이동은 항상 사람 확인을 거친다 (status가 pending_confirmation) — 아직 안 옮긴 것이니 사용자에게
    홈페이지에서 승인해 달라고만 안내할 것."""
    from app import notion_templates as nt
    user, token, fail = _agent_notion(body.agent_token)
    if fail:
        return fail
    if len(body.block_ids) > 50 or len(body.page_ids) > 20:
        return {"status": "invalid", "reason": "한 번에 페이지 20개, 블록 50개까지 옮길 수 있습니다"}
    target, fail2 = _resolve_home(token, body.target_page_id)
    if fail2:
        return fail2
    preview = _notion_call(nt.preview_move, token, target, page_ids=body.page_ids or None,
                           from_page_id=body.from_page_id or None, block_ids=body.block_ids or None,
                           after_block_id=body.after_block_id or None)
    if preview["status"] != "ok":
        return preview
    params = {"target_page_id": target, "page_ids": body.page_ids or None, "from_page_id": body.from_page_id or None,
             "block_ids": body.block_ids or None, "after_block_id": body.after_block_id or None}
    gated = _maybe_confirm(user, "notion_move", None, params, preview)
    return gated or _notion_call(lambda: nt.move(token, target, page_ids=body.page_ids or None,
                                                 from_page_id=body.from_page_id or None, block_ids=body.block_ids or None,
                                                 after_block_id=body.after_block_id or None))


class ScheduleIn(BaseModel):
    agent_token: str = Field(description=AGENT_TOKEN_DESC)
    title: str = Field(description="일정 제목 (예: '정보처리기사 필기 접수', '기출 1회 풀기')")
    start: str = Field(description="YYYY-MM-DD (도구 결과에 있는 날짜만, 지어내지 말 것)")
    end: str | None = Field(None, description="기간이면 끝 날짜 YYYY-MM-DD, 하루면 비움")
    category: str = Field(description="할 일 | 시험 접수 | 시험 | 성적 발표. 시험 관련 날짜는 셋 중 하나, 그 밖(공부·준비·제출 등)은 할 일")
    memo: str | None = Field(None, description="메모 (2000자 이내)")
    source: str | None = Field(None, description="출처 링크 (http/https). 공식 일정이면 반드시 넣을 것")
    fee: str | None = Field(None, description="'응시료' 칸: 응시료와 그 밖의 비용 (예: '응시료 19,400원 · 자격증 발급 3,100원'). 확인된 값만")


@app.post("/notion/schedule", dependencies=[Depends(require_key)], operation_id="notion_schedule_save",
          summary="사용자 노션 '일정'에 할 일·시험 일정 저장 (데이터베이스가 없으면 만든다). 홈페이지 달력에 표시됨")
def notion_schedule_save(body: ScheduleIn):
    """일정을 저장할 때는 이 도구를 쓴다 (사용자 본인의 노션에 저장). duplicate=true면 같은 제목·날짜가 이미 있어
    다시 저장하지 않았다는 뜻. created_in이 있으면 그 페이지에 DB를 새로 만들었다고 알릴 것. 평소엔 바로 저장되지만,
    방금 웹 도구(뉴스 검색·읽기)를 쓴 뒤라면 사람 확인을 거친다(status가 pending_confirmation) — 그때는 아직
    저장되지 않은 것이니 사용자에게 다시 묻지 말고 홈페이지에서 승인해 달라고만 안내할 것."""
    from app import exams
    user, token, fail = _agent_notion(body.agent_token)
    if fail:
        return fail
    preview = _schedule_result(user, token, exams.preview_add_record, body.title, body.start, body.end, body.category,
                               body.memo, body.source, body.fee)
    if preview["status"] != "ok":
        return preview
    if preview.get("duplicate"):  # 이미 있음: 확인 없이 "안 썼다"고 그대로 알린다
        return {"status": "ok", "reason": "", "saved": False, "duplicate": True, "url": preview.get("url")}
    params = {"title": body.title, "start": body.start, "end": body.end, "category": body.category,
             "memo": body.memo, "source": body.source, "fee": body.fee}
    gated = _maybe_confirm(user, "notion_schedule_save", None, params, preview)
    return gated or _schedule_result(user, token, exams.add_record, body.title, body.start, body.end, body.category,
                                     body.memo, body.source, body.fee)


def _schedule_call(agent_token: str, fn, *args) -> dict:
    """일정 도구 공통: agent_token → (사용자, 노션 토큰), 입력·노션 오류는 status로 돌려 LLM이 설명하게 한다."""
    user, token, fail = _agent_notion(agent_token)
    return fail or _schedule_result(user, token, fn, *args)


def _schedule_result(user, token: str, fn, *args) -> dict:
    from app import notion_templates as nt
    from app.users import UserError
    try:
        return {"status": "ok", "reason": "", **fn(user, token, *args)}
    except UserError as e:
        status = {400: "invalid", 404: "no_access", 409: "no_access"}.get(e.status, "notion_error")
        n = e.__cause__
        detail = {"detail": {"status": n.status, "code": n.code, "message": n.message}} if isinstance(n, nt.NotionError) else {}
        return {"status": status, "reason": e.message, **detail}


@app.get("/notion/schedule", dependencies=[Depends(require_key)], operation_id="notion_schedule_list",
         summary="사용자 노션 '일정' 목록 (날짜 오름차순, 요일·D-day 포함)")
def notion_schedule_list(agent_token: str = Query(..., description=AGENT_TOKEN_DESC)):
    """저장된 일정을 물을 때, 그리고 수정·삭제 전에 대상을 찾을 때 호출. 결과의 record_id만 notion_schedule_edit에 쓴다.
    순서·요일·D-day는 결과 값을 그대로 쓴다."""
    from app import exams
    return _schedule_call(agent_token, exams.schedule_for_agent, datetime.now(src.KST).date())


class ScheduleEditIn(BaseModel):
    agent_token: str = Field(description=AGENT_TOKEN_DESC)
    action: str = Field(description="update | delete")
    record_id: str = Field(description="notion_schedule_list 결과의 record_id (추측하지 말 것)")
    title: str | None = Field(None, description="update: 새 제목. 안 바꾸면 비움")
    start: str | None = Field(None, description="update: 새 시작일 YYYY-MM-DD. 사용자가 날짜를 직접 말한 경우에만")
    end: str | None = Field(None, description="update: 새 끝 날짜 YYYY-MM-DD (기간일 때)")
    category: str | None = Field(None, description="update: 할 일 | 시험 접수 | 시험 | 성적 발표")
    memo: str | None = Field(None, description="update: 새 메모")
    memo_mode: str = Field("replace", description="replace | append (기존 메모 뒤에 붙이기)")
    source: str | None = Field(None, description="update: 출처 링크 (http/https)")
    fee: str | None = Field(None, description="update: '응시료' 칸 새 값")


@app.post("/notion/schedule/edit", dependencies=[Depends(require_key)], operation_id="notion_schedule_edit",
          summary="사용자 노션 '일정' 한 건 수정(update) 또는 삭제(delete, 노션 휴지통·30일 복구)")
def notion_schedule_edit(body: ScheduleEditIn):
    """준 칸만 바뀐다. 수정·삭제는 항상 사람 확인을 거친다 (status가 pending_confirmation) — 아직 안 바뀐 것이니
    사용자에게 다시 묻지 말고 홈페이지에서 승인해 달라고만 안내할 것."""
    from app import exams
    user, token, fail = _agent_notion(body.agent_token)
    if fail:
        return fail
    preview = _schedule_result(user, token, exams.preview_edit_record, body.action, body.record_id, body.title, body.start,
                               body.end, body.category, body.memo, body.memo_mode, body.source, body.fee)
    if preview["status"] != "ok":
        return preview
    params = {"record_id": body.record_id, "title": body.title, "start": body.start, "end": body.end,
             "category": body.category, "memo": body.memo, "memo_mode": body.memo_mode, "source": body.source, "fee": body.fee}
    gated = _maybe_confirm(user, "notion_schedule_edit", body.action, params, preview)
    return gated or _schedule_result(user, token, exams.edit_record, body.action, body.record_id, body.title, body.start,
                                     body.end, body.category, body.memo, body.memo_mode, body.source, body.fee)


# ======================= /exam/places: 대한상공회의소 상시검정 시험장 (별도 스키마) =======================
from app import korcham_places as KP  # noqa: E402

PLACES_NOTICE = f"접수 가능 날짜와 남은 자리는 원서접수({KP.APPLY_URL})에서 확인"


class NearPlace(BaseModel):
    name: str = Field(description="시험장(상공회의소) 이름")
    rooms: list[str] = Field(description="같은 건물의 시험실 이름들")
    address: str
    distance_km: float = Field(description="기준 장소에서 직선 거리(km)")
    map_url: str = Field(description="카카오맵 약도 링크 (시험장 주소 좌표)")
    phone: str | None = None
    memo: str | None = Field(None, description="시험장 안내 메모(원문)")


class PlacesResponse(BaseModel):
    status: str = Field(description="ok | place_not_found(장소를 좌표로 못 바꿈, candidates 참고) | exam_not_found | api_error | invalid_input")
    reason: str
    query: dict[str, Any]
    origin: dict[str, Any] | None = Field(None, description="좌표로 바꾼 기준 장소 {name, address}")
    places: list[NearPlace] = []
    candidates: list[str] = Field([], description="status=place_not_found일 때 비슷한 장소 이름")
    notice: str = PLACES_NOTICE
    source: str = "대한상공회의소 시험장정보조회(상시검정)"
    official_url: str = KP.PAGE_URL
    fetched_at: str


@app.get("/exam/places", response_model=PlacesResponse, operation_id="findExamPlaces", include_in_schema=False,
         summary="대한상공회의소 상시검정 시험장 중 기준 장소에서 가까운 3곳", dependencies=[Depends(require_key)])
def exam_places(
    near: str = Query(..., description="사용자가 말한 장소. 예: 서강대, 신촌역, 부산역"),
    exam: str = Query(..., description="종목. 컴퓨터활용능력(컴활), 워드프로세서, 전산회계운용사, 경영정보시각화능력, 상공회의소 한자, 무역영어, 비서. 급수는 무시"),
    phase: Literal["필기", "실기"] = Query("필기", description="필기 또는 실기 (시험장이 다름)"),
):
    query = {"near": near, "exam": exam, "phase": phase}
    now = datetime.now(src.KST).isoformat(timespec="seconds")
    out = lambda status, reason, **kw: PlacesResponse(status=status, reason=reason, query=query, fetched_at=now, **kw)  # noqa: E731
    if not near.strip() or not exam.strip():
        return out("invalid_input", "near(장소)와 exam(종목)이 필요합니다.")
    try:
        got = KP.resolve_exam(exam, phase)
        if not got:
            names = sorted({n for n, ph in KP.exam_options() if ph == phase})
            return out("exam_not_found", f"'{exam}' {phase}은 대한상공회의소 상시검정 시험장정보조회에 없습니다. 가능한 종목: {', '.join(names)}.")
        name, code = got
        query["matched"] = name
        origin, cands = KP.geocode_place(near)
        if origin is None:
            return out("place_not_found", f"'{near}'을(를) 카카오 지도에서 찾지 못했습니다. 장소를 더 구체적으로 알려 달라고 하세요.",
                       candidates=cands)
        near3 = KP.nearest(origin, KP.places(code))
    except KP.PlaceError as e:
        return out("api_error", str(e))
    reason = (f"{origin['name']}에서 가까운 {name} {phase} 상시검정 시험장 {len(near3)}곳 (직선 거리). {PLACES_NOTICE}."
              if near3 else f"{name} {phase} 시험장 주소를 좌표로 바꾸지 못했습니다.")
    return out("ok" if near3 else "api_error", reason, origin={"name": origin["name"], "address": origin["address"]},
               places=near3)


@app.get("/openapi-places.json", include_in_schema=False)
def openapi_places():
    """Dify 새 제공자용: /exam/places 하나만 담은 스키마 (career-copilot-api 제공자와 별개)."""
    from fastapi.openapi.utils import get_openapi
    route = next(r for r in app.routes if getattr(r, "path", "") == "/exam/places")
    route.include_in_schema = True
    try:
        schema = get_openapi(title="대한상공회의소 시험장 찾기", version="1.0.0", routes=[route], servers=app.servers,
                             description="'○○ 근처 컴활 시험장' 질문용. 기준 장소에서 가까운 대한상공회의소 상시검정 시험장 3곳.")
    finally:
        route.include_in_schema = False
    for op in schema["paths"]["/exam/places"].values():
        for prm in op.get("parameters", []):
            sch = prm.get("schema", {})
            types = [x for x in sch.get("anyOf", []) if x.get("type") != "null"]
            if len(types) == 1:
                sch.pop("anyOf")
                sch.update(types[0])
    return schema


# ======================= OpenAPI: Dify 가져오기 호환 =======================
def _dify_openapi():
    """선택 파라미터의 anyOf [X, null]을 type: X 하나로 펴서 Dify가 파라미터 타입을 읽을 수 있게 한다."""
    if app.openapi_schema:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi
    schema = get_openapi(title=app.title, version=app.version, description=app.description,
                         routes=app.routes, servers=app.servers)
    for path in schema["paths"].values():
        for op in path.values():
            for p in op.get("parameters", []):
                s = p.get("schema", {})
                types = [a for a in s.get("anyOf", []) if a.get("type") != "null"]
                if len(types) == 1:
                    s.pop("anyOf")
                    s.update(types[0])
    app.openapi_schema = schema
    return schema


app.openapi = _dify_openapi
