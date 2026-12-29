"""공공기관 채용공고(잡알리오·재정경제부 15125273) 순수 로직: 응답 행 → 항목, 날짜·상태 계산, 필터. 네트워크 없음.

API 응답 필드(실제 호출로 확인, data.go.kr swagger와 대조):
- 목록 result[]: recrutPblntSn, instNm, recrutPbancTtl, pbancBgngYmd(YYYYMMDD), pbancEndYmd(YYYYMMDD),
  recrutSeNm, hireTypeNmLst, ncsCdNmLst, workRgnNmLst, acbgCondNmLst, recrutNope, replmprYn, ongoingYn,
  srcUrl, decimalDay ... (files·steps는 목록에서는 빈 배열)
- 상세 result: 목록과 같은 필드 + aplyQlfcCn, disqlfcRsn, prefCondCn, prefCn, scrnprcdrMthdExpln,
  nonatchRsn, files[], steps[]
"""
from __future__ import annotations

from datetime import date

ALIO_DETAIL_URL = "https://job.alio.go.kr/recruitview.do?idx={sn}"  # 잡알리오 공고 원문 (공고 번호 idx)

STATUS_OPEN = "접수 중"
STATUS_UPCOMING = "접수 예정"
STATUS_CLOSED = "접수 마감"

STATUS_NOTE = "상태·남은 일수는 오늘(KST) 기준 공고 시작·종료일로 계산한 값이라 실제 접수 기간과 다를 수 있음"
DETAIL_NOTE = ("공고를 안내할 때마다 detail_url(잡알리오 공고 원문)을 [공고명](detail_url) 링크로 붙이고, "
               "자격요건·전형절차·첨부파일은 /jobs/public/{sn} 상세로 확인할 것.")


def _clean(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _int(v) -> int | None:
    if v is None or str(v).strip() == "":
        return None
    try:
        return int(float(str(v).strip().replace(",", "")))
    except (TypeError, ValueError):
        return None


def _float(v) -> float | None:
    if v is None or str(v).strip() == "":
        return None
    try:
        return float(str(v).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None


def _split(v) -> list[str]:
    s = _clean(v)
    if not s:
        return []
    return [x.strip() for x in s.split(",") if x.strip()]


def ymd(v) -> str | None:
    """YYYYMMDD 또는 YYYY-MM-DD → YYYY-MM-DD. 빈 값·'0'·잘못된 날짜는 None."""
    s = "".join(str(v or "").split())
    if len(s) == 8 and s.isdigit():
        s = f"{s[:4]}-{s[4:6]}-{s[6:]}"
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        try:
            return date.fromisoformat(s).isoformat()
        except ValueError:
            return None
    return None


def _http_url(v) -> str | None:
    """기관 원문 주소(srcUrl)는 스킴 없는 값·점·'없음' 같은 값이 섞여 있어 http(s) 주소만 남긴다."""
    s = _clean(v)
    return s if s and s.lower().startswith(("http://", "https://")) else None


def _yn(v) -> bool | None:
    s = (_clean(v) or "").upper()
    return True if s == "Y" else False if s == "N" else None


def status_of(start: str | None, end: str | None, today: date) -> str | None:
    """공고 시작·종료일로 오늘(KST) 기준 상태. 날짜를 하나도 읽지 못하면 None."""
    iso = today.isoformat()
    if end and end < iso:
        return STATUS_CLOSED
    if start and start > iso:
        return STATUS_UPCOMING
    if start or end:
        return STATUS_OPEN
    return None


def from_row(r: dict, today: date) -> dict:
    """목록·상세 응답 행 → 공통 항목."""
    sn = _int(r.get("recrutPblntSn"))
    start, end = ymd(r.get("pbancBgngYmd")), ymd(r.get("pbancEndYmd"))
    days_left = (date.fromisoformat(end) - today).days if end else None
    return {
        "sn": sn,
        "institution": _clean(r.get("instNm")),
        "title": _clean(r.get("recrutPbancTtl")),
        "start_date": start,
        "end_date": end,
        "status": status_of(start, end, today),
        "days_left": days_left,
        "recruitment_type": _clean(r.get("recrutSeNm")),
        "employment_types": _split(r.get("hireTypeNmLst")),
        "job_fields": _split(r.get("ncsCdNmLst")),
        "regions": _split(r.get("workRgnNmLst")),
        "education": _split(r.get("acbgCondNmLst")),
        "headcount": _int(r.get("recrutNope")),
        "replacement": _yn(r.get("replmprYn")),
        "ongoing": _yn(r.get("ongoingYn")),
        "source_url": _http_url(r.get("srcUrl")),
        "detail_url": ALIO_DETAIL_URL.format(sn=sn) if sn is not None else None,
    }


def _unwrap(v, key: str) -> dict | None:
    """명세는 files를 [{"file": {...}}]처럼 감싸지만 실제 응답은 객체 배열. 둘 다 받는다."""
    if isinstance(v, dict) and isinstance(v.get(key), dict):
        v = v[key]
    return v if isinstance(v, dict) else None


def detail_fields(r: dict) -> dict:
    """상세 응답에만 있는 필드 → 항목. 원문 글은 그대로 두고 앞뒤 공백만 정리한다."""
    files, steps = [], []
    for raw in r.get("files") or []:
        f = _unwrap(raw, "file")
        if f:
            files.append({
                "file_no": _int(f.get("recrutAtchFileNo")),
                "sort_no": _int(f.get("sortNo")),
                "file_name": _clean(f.get("atchFileNm")),
                "file_type": _clean(f.get("atchFileType")),
                "url": _clean(f.get("url")),
            })
    for raw in r.get("steps") or []:
        s = _unwrap(raw, "step")
        if s:
            steps.append({
                "step_no": _int(s.get("recrutStepSn")),
                "sort_no": _int(s.get("sortNo")),
                "title": _clean(s.get("recrutPbancTtl")),
                "headcount": _int(s.get("recrutNope")),
                "applicants": _int(s.get("aplyNope")),
                "competition_rate": _float(s.get("cmpttRt")),
                "reason_date": ymd(s.get("rsnOcrnYmd")),
                "min_step_no": _int(s.get("minStepSn")),
                "max_step_no": _int(s.get("maxStepSn")),
            })
    return {
        "qualification": _clean(r.get("aplyQlfcCn")),
        "disqualification": _clean(r.get("disqlfcRsn")),
        "preference_condition": _clean(r.get("prefCondCn")),
        "preference_detail": _clean(r.get("prefCn")),
        "screening_method": _clean(r.get("scrnprcdrMthdExpln")),
        "no_attachment_reason": _clean(r.get("nonatchRsn")),
        "files": files,
        "steps": steps,
    }


def _norm(s: str) -> str:
    """공백 무시·대소문자 무시 부분 일치용."""
    return "".join(str(s).split()).casefold()


def matches_keyword(item: dict, keyword: str) -> bool:
    """공고 제목·기관명·NCS 직무분야명에 키워드가 들어 있는지 (부분 일치)."""
    q = _norm(keyword)
    if not q:
        return True
    hay = [item.get("title") or "", item.get("institution") or "", *(item.get("job_fields") or [])]
    return any(q in _norm(h) for h in hay)


def matches_region(item: dict, region: str) -> bool:
    """근무지역명(시도 약칭) 중 하나에 지역 문자열이 들어 있는지 (예: '광주' → '전남광주'도 일치)."""
    q = _norm(region)
    if not q:
        return True
    return any(q in _norm(r) for r in item.get("regions") or [])


def filter_items(items: list[dict], *, keyword: str | None = None, region: str | None = None) -> list[dict]:
    """API가 지원하지 않는 제목·기관명 키워드와 지역명 필터를 응답 기준으로 적용한다."""
    out = items
    if keyword:
        out = [i for i in out if matches_keyword(i, keyword)]
    if region:
        out = [i for i in out if matches_region(i, region)]
    return out
