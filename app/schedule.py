"""시험일정 순수 로직: 자격명 정규화, 응답 → 공통 항목 변환, 접수 상태 계산.
네트워크를 쓰지 않으므로 tests/fixtures 원본으로 바로 테스트한다."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date

ADDITIONAL_NOTE = "추가(빈자리) 접수: 환불로 생긴 자리 범위 내 선착순, 조기 마감 가능"
UNSPLIT_NOTE = "정기 접수는 시작일부터 며칠간이며, 이후 기간은 빈자리 추가 접수가 포함됐을 수 있음. 시작일에 접수 권장"
UNSPLIT_STATUS = "접수 기간(추가 접수 포함 가능)"
UNSPLIT_MAX_DAYS = 7  # main에서 config/rules.json 값으로 덮어쓴다

_ROMAN = {"Ⅰ": "1", "Ⅱ": "2", "Ⅲ": "3", "I": "1", "II": "2", "III": "3"}
_GRADE = re.compile(r"(III|II|I|Ⅰ|Ⅱ|Ⅲ|[1-3])급")


def normalize(name: str) -> tuple[str, str | None]:
    """'청소년상담사 2급' / '2급 청소년상담사' / '청소년상담사Ⅱ급' → ('청소년상담사', '2')."""
    s = re.sub(r"\s+", "", name or "")
    grade = None
    m = _GRADE.search(s)
    if m:
        g = m.group(1)
        grade = _ROMAN.get(g, g)
        s = s[: m.start()] + s[m.end():]
    return s, grade


_ROUND_IN_NAME = re.compile(r"제?\s*(\d+)\s*회차?")
_YEAR_IN_NAME = re.compile(r"(\d{4})\s*년도?")


def split_name(name: str) -> tuple[str, int | None, int | None]:
    """'기능장 80회' → ('기능장', None, 80), '기능장 2026년' → ('기능장', 2026, None).
    '회'가 붙은 숫자는 회차로 먼저 떼어 내므로 연도 후보가 되지 않는다."""
    s, year, rnd = name or "", None, None
    if m := _ROUND_IN_NAME.search(s):
        rnd, s = int(m.group(1)), s[: m.start()] + " " + s[m.end():]
    if m := _YEAR_IN_NAME.search(s):
        year, s = int(m.group(1)), s[: m.start()] + " " + s[m.end():]
    return re.sub(r"\s+", " ", s).strip(), year, rnd


def name_matches(query: str, candidate: str) -> str | None:
    """'exact' | 'partial' | None. 질의에 급수가 있으면 급수도 같아야 한다."""
    qb, qg = normalize(query)
    cb, cg = normalize(candidate)
    if not qb or (qg and qg != cg):
        return None
    if qb == cb:
        return "exact"
    return "partial" if qb in cb else None


def ymd(s) -> str | None:
    """'20260720' → '2026-07-20'. 빈 값/형식 오류는 None (값을 지어내지 않는다)."""
    s = str(s or "").strip()
    if re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    return None


def period(start, end) -> dict | None:
    s, e = ymd(start), ymd(end)
    return {"start": s, "end": e} if (s or e) else None


def parse_range(text) -> dict | None:
    """'2025-09-24 ~ 2025-10-02' → {start, end}. 형식이 다르면 None."""
    m = re.fullmatch(r"\s*(\d{4}-\d{2}-\d{2})\s*~\s*(\d{4}-\d{2}-\d{2})\s*", str(text or ""))
    return {"start": m.group(1), "end": m.group(2)} if m else None


def _in(p: dict | None, today: str) -> bool:
    return bool(p and p.get("start") and p.get("end") and p["start"] <= today <= p["end"])


def compute_status(item: dict, today: date) -> str | None:
    """접수 예정 / 접수 중 / 추가 접수 중 / 접수 마감 / 시험 종료. 판단할 날짜가 없으면 None."""
    t = today.isoformat()
    reg, add, exam = item.get("reg_regular"), item.get("reg_additional"), item.get("exam")
    unsplit = item.get("reg_period_unsplit")
    exam_end = exam and (exam.get("end") or exam.get("start"))
    if exam_end and t > exam_end:
        return "시험 종료"
    if unsplit and not reg:
        if _in(unsplit, t):
            return UNSPLIT_STATUS
        if unsplit.get("start") and t < unsplit["start"]:
            return "접수 예정"
        if unsplit.get("end") and t > unsplit["end"]:
            return "접수 마감"
    if _in(reg, t):
        return "접수 중"
    if _in(add, t):
        return "추가 접수 중"
    if reg and reg.get("start") and t < reg["start"]:
        return "접수 예정"
    if (reg and reg.get("end") and t > reg["end"]) or exam_end:
        return "접수 마감"
    return None


def _item(**kw) -> dict:
    base = dict(qualification=None, source_type=None, year=None, round=None, phase=None,
                phase_raw=None, reg_regular=None, reg_additional=None, exam=None,
                pass_announce=None, status=None, note=None, reg_period_unsplit=None,
                data_as_of=None, source_file=None, source_page=None, fee=None, fee_raw=None, notices=None,
                basis=None, based_on_year=None, source_url=None)
    base.update(kw)
    if base["reg_additional"]:
        base["note"] = "; ".join(x for x in (base["note"], ADDITIONAL_NOTE) if x)
    return base


def mark_unsplit(item: dict, max_days: int | None = None) -> dict:
    """정기/추가가 한 줄로 합쳐져 온 접수기간: max_days 이하면 정기 접수로 두고, 넘으면 reg_period_unsplit으로 옮긴다."""
    reg = item.get("reg_regular")
    if not (reg and reg.get("start") and reg.get("end")):
        return item
    days = (date.fromisoformat(reg["end"]) - date.fromisoformat(reg["start"])).days + 1  # 양 끝 포함
    if days > (max_days if max_days is not None else UNSPLIT_MAX_DAYS):
        item["reg_period_unsplit"], item["reg_regular"] = reg, None
        item["note"] = "; ".join(x for x in (item["note"], UNSPLIT_NOTE) if x)
    return item


# ---------- 2. 국가기술자격 (qualExamSchd, qualgbCd=T, jmCd) ----------
def from_tech(rows: list[dict], qual_name: str, series_nm: str | None) -> list[dict]:
    """같은 회차가 두 줄이면 필기 접수기간만 다르고 나머지는 같다:
    이른 쪽 = 정기 접수, 늦은 쪽 = 추가(빈자리) 접수. 다른 필드까지 다르면 합치지 않는다."""
    groups = defaultdict(list)
    for r in rows:
        groups[(r.get("implYy"), r.get("implSeq"), r.get("description"))].append(r)

    second_phase = "면접" if series_nm == "기술사" else "실기"
    out = []
    for (yy, seq, desc), rs in groups.items():
        rs = sorted(rs, key=lambda r: r.get("docRegStartDt") or "")
        others = {k for r in rs for k in r if not k.startswith("docReg")}
        same_rest = all(r.get(k) == rs[0].get(k) for r in rs for k in others)
        if len(rs) == 2 and same_rest:
            pairs = [(rs[0], period(rs[1]["docRegStartDt"], rs[1]["docRegEndDt"]), None)]
        else:
            note = "같은 회차가 여러 줄로 제공되어 정기/추가 접수를 구분하지 못함" if len(rs) > 1 else None
            pairs = [(r, None, note) for r in rs]
        for r, add, note in pairs:
            common = dict(qualification=qual_name, source_type="tech", year=_int(yy), round=_int(seq),
                          phase_raw=desc, note=note)
            doc = _item(**common, phase="필기",
                        reg_regular=period(r.get("docRegStartDt"), r.get("docRegEndDt")), reg_additional=add,
                        exam=period(r.get("docExamStartDt"), r.get("docExamEndDt")),
                        pass_announce=period(r.get("docPassDt"), r.get("docPassDt")))
            prac = _item(**common, phase=second_phase,
                         reg_regular=period(r.get("pracRegStartDt"), r.get("pracRegEndDt")),
                         exam=period(r.get("pracExamStartDt"), r.get("pracExamEndDt")),
                         pass_announce=period(r.get("pracPassDt"), r.get("pracPassDt")))
            if add is None:  # 필기도 한 줄뿐이면 정기/추가를 나눌 수 없다
                mark_unsplit(doc)
            mark_unsplit(prac)  # 실기는 항상 한 줄
            out += [i for i in (doc, prac) if i["reg_regular"] or i["reg_period_unsplit"] or i["exam"] or i["pass_announce"]]
    return out


# ---------- 3. 국가전문자격 (InquiryTestDates...SVC/getList, seriesCd) ----------
_PRO_DESC = re.compile(r"(\d{4})\s*년도\s*(\d+)\s*회\s*(.*)")


def from_pro(rows: list[dict], qual_name: str) -> list[dict]:
    out = []
    for r in rows:
        desc = r.get("description")
        m = _PRO_DESC.fullmatch((desc or "").strip())
        out.append(_item(
            qualification=qual_name, source_type="pro",
            year=int(m.group(1)) if m else None, round=int(m.group(2)) if m else None,
            phase=(m.group(3).strip() or None) if m else None, phase_raw=desc,
            reg_regular=period(r.get("examregstartdt"), r.get("examregenddt")),
            exam=period(r.get("examstartdt"), r.get("examenddt")),
            pass_announce=period(r.get("passstartdt"), r.get("passenddt"))))
    return out


_SCHD_DESC = re.compile(r".*\((\d{4})\s*년도\s*(\d+)\s*회\s*([^)]*)\)\s*")


def schd_phases(rows: list[dict]) -> set[tuple[int, str]] | None:
    """qualExamSchd(jmCd별) 행에서 (회차, 단계) 목록만 뽑는다. 하나라도 파싱 못 하면 None(애매)."""
    out = set()
    for r in rows:
        m = _SCHD_DESC.fullmatch(r.get("description") or "")
        if not m or not m.group(3).strip():
            return None
        out.add((int(m.group(2)), m.group(3).strip()))
    return out or None


def filter_pro_by_phases(items: list[dict], phases: set | None) -> list[dict] | None:
    """API 3(계열 단위) 항목 중 해당 종목에 있는 (회차, 단계)만 남긴다. 매칭이 애매하면 None."""
    if not phases or any(i["round"] is None or i["phase"] is None for i in items):
        return None
    kept = [i for i in items if (i["round"], i["phase"]) in phases]
    if not kept or {(i["round"], i["phase"]) for i in kept} != phases:
        return None  # qualExamSchd에 있는 단계가 API 3에 없으면 애매한 것으로 본다
    return kept


# ---------- 4. 국시원 (odcloud 15061941) ----------
def kuksiwon_name(job: str) -> tuple[str, str | None]:
    """'의사(실기)' → ('의사', '실기'). '약사(6년제)'처럼 필기/실기가 아닌 괄호는 이름에 남긴다."""
    m = re.fullmatch(r"(.+?)\((.*(?:실기|필기).*)\)", (job or "").strip())
    return (m.group(1).strip(), m.group(2)) if m else ((job or "").strip(), None)


def from_kuksiwon(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        name, phase = kuksiwon_name(r.get("직종"))
        online, visit = parse_range(r.get("온라인접수기간")), parse_range(r.get("방문접수기간"))
        exam_day = ymd(r.get("시험일"))
        out.append(_item(
            qualification=name, source_type="kuksiwon", year=_int(r.get("연도")), round=_int(r.get("회차")),
            phase=phase, phase_raw=r.get("시험명"), reg_regular=online or visit,
            exam={"start": exam_day, "end": exam_day} if exam_day else None,
            pass_announce=period(r.get("합격자발표예정일"), r.get("합격자발표예정일")),
            note=None if online else ("온라인 접수기간이 없어 방문 접수기간 표시" if visit else None)))
    return out


def finalize(items: list[dict], today: date) -> list[dict]:
    """상태 계산 + 오늘 이후 일정 먼저(가까운 순), 지난 일정은 최근 순."""
    t = today.isoformat()
    for i in items:
        i["status"] = compute_status(i, today)

    def key_date(i):
        for p in (i["exam"], i["reg_regular"], i["reg_period_unsplit"], i["pass_announce"]):
            if p and (p.get("start") or p.get("end")):
                return p.get("end") or p.get("start")
        return ""

    upcoming = sorted([i for i in items if key_date(i) >= t], key=key_date)
    past = sorted([i for i in items if key_date(i) < t], key=key_date, reverse=True)
    return upcoming + past


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ---------- 3등급: 공고문 ----------
def from_announcement(doc: dict) -> list[dict]:
    """저장된 공고문 JSON → 공통 항목. 값은 사람이 확인한 그대로 쓰고 없는 키는 null."""
    out = []
    for r in doc.get("items") or []:
        i = _item(**{k: r.get(k) for k in ("qualification", "year", "round", "phase", "phase_raw",
                                             "reg_regular", "reg_additional", "reg_period_unsplit", "exam", "pass_announce", "note")})
        i.update(source_type="announcement", data_as_of=doc["data_as_of"],
                 source_file=r.get("source_file"), source_page=r.get("source_page"),
                 fee=r.get("fee"), fee_raw=r.get("fee_raw"), notices=_notices_for(doc.get("notices"), i))
        out.append(i)
    return out


def _applies(entry: dict, item: dict) -> bool:
    """applies_to(직종 목록)·phase가 비어 있으면 공고 전체에 적용. 단계가 하나뿐인 직종(phase null)은 어느 phase 항목에도 해당."""
    return ((not entry.get("applies_to") or item["qualification"] in entry["applies_to"])
            and (not entry.get("phase") or item["phase"] in (None, entry["phase"])))


def _notices_for(notices: dict | None, item: dict) -> dict | None:
    """공고 단위로 저장한 주의사항·별첨·문의처 중 이 항목(직종·단계)에 해당하는 것만."""
    if not notices:
        return None
    return {"key_points": [{"text": k["text"], "source": k["source"]} for k in notices.get("key_points") or [] if _applies(k, item)],
            "attachments": [{"title": a["title"], "file_name": a["file_name"], "url": a["url"]}
                            for a in notices.get("attachments") or [] if _applies(a, item)],
            "contacts": [{k: c[k] for k in ("name", "purpose", "phone", "source")}
                         for c in notices.get("contacts") or [] if _applies(c, item)]}


def choose_sources(items: list[dict], today: date) -> tuple[list[dict], list[str]]:
    """같은 자격(정규화 이름)에 출처가 여럿이면 '다가오는 일정이 있는 출처 중 data_as_of가 가장 최신'인 것만 남긴다.
    다가오는 일정이 있는 출처가 없으면 data_as_of가 가장 최신인 출처. 반환: (남긴 항목, 제외 설명)."""
    groups = defaultdict(lambda: defaultdict(list))
    for i in items:
        groups[normalize(i["qualification"] or "")][(i["source_type"], i.get("data_as_of") or "")].append(i)
    kept, dropped = [], []
    for key, by_src in groups.items():
        if len(by_src) == 1:
            kept += next(iter(by_src.values()))
            continue
        for its in by_src.values():
            for i in its:
                i["status"] = compute_status(i, today)
        has_upcoming = [s for s, its in by_src.items() if any(i["status"] not in ("시험 종료", None) for i in its)]
        best = max(has_upcoming or by_src, key=lambda s: s[1])
        kept += by_src[best]
        dropped += [f"{by_src[s][0]['qualification']}: {s[0]}({s[1] or '기준일 없음'}) 대신 {best[0]}({best[1]}) 사용"
                    for s in by_src if s != best]
    return kept, dropped


def from_tech_plan(plan: dict | None, qual_name: str, series_nm: str | None, last_rounds: list[int] | None = None) -> list[dict]:
    """큐넷 국가기술자격검정 시행계획 공고(회차별 정기검정 일정) → 공통 항목. 공공데이터 API에 그해 일정이 아직 없을 때만 쓴다.
    공고의 '종목별 시행회' 표(plan['held'])에 그 종목이 있으면 그 회차만(basis=공식). 없으면 최근 연도에 그 종목이 시행한
    회차(last_rounds)에만 붙이고 basis=부분 확인 (last_rounds도 없으면 정기 회차 전부, 부분 확인)."""
    grade = ((plan or {}).get("series") or {}).get(series_nm or "")
    if not grade:
        return []
    held = (plan.get("held") or {}).get(qual_name)
    rounds = held if held is not None else last_rounds
    basis = "공식" if held is not None else "부분 확인"
    general = plan["note"].split("). ", 1)[-1]  # 첫 문장('종목별 시행회 확인')을 뺀 나머지 (CBT·발표 안내)
    note = (f"{plan['year']}년 시행계획 공고 기준 이 종목은 {'·'.join(map(str, held))}회에만 시행. {general}" if held
            else f"{plan['year']}년 시행계획 공고 기준 이 종목은 시행하지 않음." if held is not None else (
        f"{plan['note']} 이 종목의 {plan['year']}년 시행 회차는 공고 표에서 확인하지 못해 최근 연도에 시행된 회차에만 붙였음."))
    out = []
    for rnd, r in sorted(grade["rounds"].items(), key=lambda kv: int(kv[0])):
        if rounds is not None and int(rnd) not in rounds:
            continue
        common = dict(qualification=qual_name, source_type="tech_plan", year=plan["year"], round=int(rnd), note=note,
                      data_as_of=plan["announced"], source_file=plan["source_file"], source_page=plan["source_page"],
                      basis=basis, source_url=plan["official_url"])
        out.append(_item(**common, phase="필기", phase_raw=f"{grade['label']} 제{rnd}회 필기",
                         reg_regular=r["doc_reg"], exam=r["doc_exam"], pass_announce=period(r["doc_pass"], r["doc_pass"])))
        out.append(_item(**common, phase="실기", phase_raw=f"{grade['label']} 제{rnd}회 실기",
                         reg_regular=r["prac_reg"], exam=r["prac_exam"], pass_announce=period(*r["prac_pass"])))
    return out
