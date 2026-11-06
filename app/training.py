"""훈련과정 순수 로직: 지역 별칭, 목록 행 → 항목, 필터, 상세 병합, 정렬. 네트워크 없음."""
from __future__ import annotations

import logging
from datetime import date

log = logging.getLogger("training")

UNKNOWN = "확인 불가"
SEATS_NOTE = "확정 인원 기준이라 실제 남은 자리는 더 적을 수 있음"


def add_note(item: dict, text: str) -> None:
    item["note"] = "; ".join(x for x in (item.get("note"), text) if x)
DAYS_PER_MONTH = 30  # 개월 환산 기준 (reason에 명시)


def region_code(name: str | None, regions: list[dict]) -> dict | None:
    """'광주광역시' → {name: '전남광주', code: '12', note: ...}. 공백 무시, 정확히 일치하는 이름/별칭만."""
    q = "".join((name or "").split())
    for r in regions:
        if q in ["".join(n.split()) for n in (r["name"], *r.get("aliases", []))]:
            return r
    return None


def _int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def from_list_row(r: dict) -> dict:
    """목록 행 → 항목. yardMan=정원(모집인원), regCourseMan=수강확정 인원 (고용24 과정 페이지와 대조해 확인)."""
    start, end = r.get("traStartDate"), r.get("traEndDate")
    days = months = None
    try:
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        months = round(days / DAYS_PER_MONTH, 1)
    except (TypeError, ValueError):
        pass
    cap, confirmed = _int(r.get("yardMan")), _int(r.get("regCourseMan"))
    return {
        "title": r.get("title"), "institution": r.get("subTitle"), "address": r.get("address"),
        "address_detail": None, "start_date": start, "end_date": end,
        "duration_days": days, "duration_months": months,
        "capacity": cap, "confirmed_count": confirmed,
        "seats_left_estimate": cap - confirmed if cap is not None and confirmed is not None else None,
        "training_type": r.get("trainTarget"), "delivery": UNKNOWN, "training_method_code": None,
        "self_pay": None, "total_hours": None, "total_days": None, "homepage": None,
        "contact_email": None, "contact_tel": None,
        "detail_url": r.get("titleLink"), "course_id": r.get("trprId"), "course_round": r.get("trprDegr"),
        "institution_id": r.get("trainstCstId"),
        "note": SEATS_NOTE if cap is not None and confirmed is not None else None,
    }


def apply_filters(items: list[dict], *, today: date, start_from: str | None, start_to: str | None,
                  max_months: float | None, only_open: bool, only_seats_left: bool) -> tuple[list[dict], list[tuple[str, int]]]:
    """조건을 순서대로 적용하고 단계별 남은 건수를 돌려준다 (0건일 때 어느 조건에서 빠졌는지 설명용)."""
    stages = [("목록 조회", len(items))]

    def step(label, keep):
        nonlocal items
        items = [i for i in items if keep(i)]
        stages.append((label, len(items)))

    if start_from or start_to:
        step("개강일 범위", lambda i: bool(i["start_date"]) and (not start_from or i["start_date"] >= start_from)
             and (not start_to or i["start_date"] <= start_to))
    if only_open:  # 모집기간 필드가 없어 '개강일이 내일 이후'로 판단 (오늘 개강은 신청 마감됐을 가능성이 큼)
        step("모집 중(개강일이 내일 이후)", lambda i: bool(i["start_date"]) and i["start_date"] > today.isoformat())
    if max_months is not None:
        step(f"훈련기간 {max_months}개월 이하", lambda i: i["duration_days"] is not None
             and i["duration_days"] <= max_months * DAYS_PER_MONTH)
    if only_seats_left:
        step("잔여석 있음", lambda i: i["seats_left_estimate"] is not None and i["seats_left_estimate"] > 0)
    return items, stages


def merge_detail(item: dict, detail: dict | None, methods: dict, error: str | None = None) -> dict:
    """상세 결과를 합친다. 상세 실패나 표에 없는 코드는 delivery '확인 불가'."""
    if detail is None:
        add_note(item, f"상세 조회 실패({error})로 수업 방식 확인 불가" if error else "수업 방식 확인 불가")
        return item
    b, d = detail.get("base") or {}, detail.get("detail") or {}
    code = b.get("traingMthCd")
    m = methods.get(code)
    if m:
        item["delivery"] = m["delivery"]
        if m.get("source") == "observed":
            add_note(item, f"훈련방법코드 {code}는 공식 표에 없어 관찰 기반으로 '{m['delivery']}' 표시")
    else:
        log.warning("unknown traingMthCd=%s course=%s", code, item["course_id"])
        add_note(item, f"훈련방법코드 {code or '없음'}가 코드표에 없어 수업 방식 확인 불가")
    item["training_method_code"] = code
    addr = " ".join(x for x in (b.get("addr1"), b.get("addr2")) if x)
    item.update(
        address_detail=addr or None,
        self_pay=_int(d.get("tgcrGnrlTrneOwepAllt")),
        total_hours=_int(b.get("trtm") or d.get("totTraingTime")),
        total_days=_int(b.get("trDcnt") or d.get("totTraingDyct")),
        homepage=b.get("hpAddr") or None,
        contact_email=b.get("trprChapEmail") or None,
        contact_tel=b.get("trprChapTel") or None,
    )
    return item


def sort_items(items: list[dict], order: list[str]) -> list[dict]:
    """수업 방식 순서(대면 → 혼합 → 확인 불가 → 원격), 같은 방식 안에서는 개강일 → 잔여석 많은 순."""
    rank = {d: n for n, d in enumerate(order)}
    return sorted(items, key=lambda i: (rank.get(i["delivery"], len(order)), i["start_date"] or "9999",
                                        -(i["seats_left_estimate"] or 0)))
