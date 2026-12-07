"""자격정보(응시자격·시험과목·취득방법) 원문 조회.

출처는 SOURCE_ORDER 순서로 시도하고, 원하는 항목을 처음 돌려준 출처를 쓴다.
지금은 큐넷 자격정보 API 하나뿐이다. 시행계획 공고문의 응시자격이나 국가법령정보(현행 시행령)를 붙일 때는
같은 모양의 함수(qual, titles) -> dict | None 을 SOURCES에 등록하고 SOURCE_ORDER 앞쪽에 넣으면 된다.
"""
from __future__ import annotations

import html
import re

from app import sources as src

QNET_PAGE = "https://www.q-net.or.kr/crf005.do?id=crf00503&jmCd={jm_cd}"
DEFAULT_SECTIONS = ("응시자격",)
QNET_NOTICE = ("답을 미루지 말고 이 원문을 근거로 응시 가능 여부를 판단해 답할 것. "
               "출처는 '큐넷 자격정보(갱신일 미표시)'로 한 번만 밝힐 것. "
               "원문에 갱신일이 없어 옛 기준일 수 있으니, 제도 변경 여부는 최신 시행계획 공고를 검색해 확인할 것.")
QNET_NEXT = ("웹 검색 도구(naver_search, kind=web)로 '{name} 시행계획 공고 응시자격'과 '{name} 응시자격 변경'을 검색해 "
             "최신 시행계획 공고에서 응시자격 변경 여부를 확인하고, 바뀐 점이 있으면 그것을 우선 안내할 것 "
             "(공고 연도와 링크를 붙일 것). 바뀐 점을 찾지 못하면 이 원문 기준으로 답할 것.")


def clean_text(contents: str) -> str:
    """API의 HTML 원문 → 줄 단위 평문. 태그·스타일 제거, 원문 표현은 그대로."""
    t = html.unescape(html.unescape(contents or ""))  # contents는 두 번 이스케이프되어 온다
    t = re.sub(r"<(style|script)\b.*?</\1>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<br\s*/?>|</(p|tr|li|td|th|div|h\d)>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[ \t\r\xa0　]+", " ", t)
    return "\n".join(line.strip() for line in t.split("\n") if line.strip())


_GRADE_LINE = re.compile(r"^([1-3])급$")  # 표의 급수 칸만 (요건 문장 '2급 청소년지도사 자격 취득 후…'는 아님)
_NOTE_START = re.compile(r"^(※|ㅇ|□|[가-하]\.)")


def split_grades(text: str) -> dict | None:
    """'1급'·'2급'·'3급'으로 시작하는 줄을 경계로 급수별 요건을 나눈다.
    {"1급": "...", "2급": "...", "notes": "공통 참고(결격사유·인정 범위 등)"}. 급수가 2개 미만이면 None.
    마지막 급수는 ※·ㅇ 같은 참고 줄, 번호가 1로 다시 시작하거나 '- '로 시작하는 곳(표 아래 각주·비고)에서 끝난다."""
    lines = text.split("\n")
    marks = [(i, m.group(1) + "급") for i, line in enumerate(lines) if (m := _GRADE_LINE.match(line))]
    seen, order = set(), []
    for i, g in marks:  # 표의 첫 등장만
        if g not in seen:
            seen.add(g)
            order.append((i, g))
    if len(order) < 2:
        return None
    out, end = {}, len(lines)
    for n, (i, g) in enumerate(order):
        stop = order[n + 1][0] if n + 1 < len(order) else end
        body = lines[i:stop]
        body = body[1:]  # '2급' 표시는 키로 옮긴다
        while body and (not body[0] or (len(body[0]) <= 6 and not body[0][0].isdigit())):
            body.pop(0)  # 칸이 쪼개진 '청소년'·'상담사' 같은 조각
        if n + 1 == len(order):  # 마지막 급수: 각주가 시작되면 끊는다
            numbered = 0
            for k, line in enumerate(body):
                if _NOTE_START.match(line) or (line.startswith(("1.", "- ")) and numbered >= 2):
                    out["notes"] = "\n".join(body[k:])
                    body = body[:k]
                    break
                numbered += bool(re.match(r"^\d+\.", line))
        out[g] = "\n".join(body)
    return {g: out[g] for _, g in order} | ({"notes": out["notes"]} if "notes" in out else {})


def _qnet(qual: dict, titles: tuple[str, ...]) -> dict | None:
    rows = src.qual_info_rows(qual["jmcd"])
    sections = []
    for r in rows:
        title = (r.get("infogb") or "").strip()
        if titles and title not in titles:
            continue
        text = clean_text(r.get("contents") or "")
        if text.startswith(f"{qual['jmfldnm']} {title}"):
            text = text.split("\n", 1)[1] if "\n" in text else ""  # 첫 줄 '2급 청소년지도사 응시자격' 제목 반복
        sec = {"title": title, "by_grade": split_grades(text) if title == "응시자격" else None}
        sec["text"] = None if sec["by_grade"] else text  # 급수별로 나눴으면 같은 글을 두 번 주지 않는다
        sections.append(sec)
    if not sections:
        return None
    return {"source": "큐넷 자격정보 (한국산업인력공단, 갱신일 미표시)", "data_as_of": None,
            "page_url": QNET_PAGE.format(jm_cd=qual["jmcd"]), "notice": QNET_NOTICE, "next_action": QNET_NEXT,
            "sections": sections, "available": sorted({(r.get("infogb") or "").strip() for r in rows} - {""})}


SOURCES = {"qnet": _qnet}
SOURCE_ORDER = ("qnet",)  # 앞에 있을수록 우선. 예: ("announcement", "law", "qnet")


def lookup(qual: dict, titles: tuple[str, ...]) -> dict | None:
    """우선순위대로 출처를 시도해 처음 찾은 결과. 출처 오류(src.ApiError)는 그대로 올린다."""
    for key in SOURCE_ORDER:
        got = SOURCES[key](qual, titles)
        if got:
            return {**got, "source_key": key}
    return None


def available(qual: dict) -> list[str]:
    """요청한 항목이 없을 때 안내용: 그 종목에 있는 항목 이름들."""
    got = SOURCES["qnet"](qual, ())
    return got["available"] if got else []


# ---------- 등급별 응시자격 (국가기술자격) ----------
# 응시자격은 종목이 아니라 등급별로 정해져 있다. 큐넷 '응시자격별 안내' 페이지는 본문을 따로 불러오므로
# 그 본문 조각(crf00603s10)을 직접 읽는다. 큐넷 내부 주소라 바뀔 수 있어서, 제목·항목이 없으면 fetch_failed.
# 주소 확인: python -m scripts.check_qnet_grades
GRADE_FRAGMENT = "https://www.q-net.or.kr/crf006.do?id=crf00603s10&gSite=Q&gId=&gradeType={code}"
GRADE_PAGE = "https://www.q-net.or.kr/crf006.do?id=crf00603&gSite=Q&gId=&gradeType={code}&tabIdx={tab}"
GRADE_CODES = {"기술사": ("10", 0), "기능장": ("20", 1), "기사": ("30", 2), "산업기사": ("31", 3), "기능사": ("40", 4), "서비스분야": ("32", 5)}
GRADE_SUFFIXES = ("산업기사", "기능장", "기술사", "기사", "기능사")  # 산업기사를 기사보다 먼저
GRADE_TTL_S = 24 * 3600
_grade_cache: dict[str, tuple[float, dict]] = {}


def grade_of(name: str) -> str | None:
    """이름 끝으로 등급. '기사'·'산업기사'처럼 등급 이름 그 자체도 그 등급."""
    n = re.sub(r"\s+", "", name or "")
    return next((g for g in GRADE_SUFFIXES if n.endswith(g)), None)


def _divisions(fragment: str) -> list[tuple[str, str]]:
    """<b class="headLine2">제목</b> … 다음 제목 전까지를 (제목, html)로."""
    parts = re.split(r'<b class="headLine2">\s*(.*?)\s*</b>', fragment, flags=re.S)
    return [(clean_text(parts[i]), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]


def _li(html_part: str) -> list[str]:
    return [t for t in (re.sub(r"\s+", " ", clean_text(x)).strip() for x in re.findall(r"(?s)<li[^>]*>(.*?)</li>", html_part)) if t]


def parse_grade_fragment(fragment: str, grade: str) -> dict | None:
    """'○○ 응시자격' 구간의 항목 전체와 '기타사항'. 제목이나 항목이 없으면 None (지어내지 않음)."""
    divs = _divisions(fragment)
    body = next((h for t, h in divs if t == f"{grade} 응시자격"), None)
    if body is None:
        return None
    items = _li(body)
    intro = next((clean_text(p) for p in re.findall(r'(?s)<p class="txtBody1">(.*?)</p>', body)), None)
    if not items:
        if grade == "기능사" and "제한이 없습니다" in clean_text(body):
            return {"intro": None, "items": ["응시자격 제한 없음"], "other_notes": []}
        return None
    notes = next((_li(h) for t, h in divs if t == "기타사항"), [])
    return {"intro": intro, "items": items, "other_notes": notes}


def parse_service_fragment(fragment: str, name: str) -> dict | None:
    """서비스분야 표에서 그 종목이 든 행의 응시자격만. 못 찾거나 두 행 이상이면 None."""
    key = re.sub(r"[\s,]", "", name)
    hits = []
    for row in re.findall(r"(?s)<tr.*?</tr>", fragment):
        cells = re.findall(r"(?s)<t[hd][^>]*>(.*?)</t[hd]>", row)
        if len(cells) < 2:
            continue
        names = [re.sub(r"[\s,]", "", x) for x in clean_text(cells[0]).split("\n")]
        if key in names:
            hits.append(cells[1])
    if len(hits) != 1:
        return None
    cell = hits[0]
    items = _li(cell)
    text = clean_text(cell)
    text = re.sub(r"^응시자격\s*", "", text)
    if not items:
        if not text:
            return None
        items = [text]  # '제한없음'처럼 한 문장
        intro = None
    else:
        intro = next((clean_text(p) for p in re.findall(r"(?s)<p[^>]*>(.*?)</p>", cell)), None)
    return {"intro": intro, "items": items, "other_notes": []}


def _fetch_fragment(code: str) -> str | None:
    import httpx
    try:
        r = httpx.get(GRADE_FRAGMENT.format(code=code), timeout=10, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0 (career-copilot)"})
    except httpx.HTTPError:
        return None
    return r.text if r.status_code == 200 else None


def grade_eligibility(grade: str, name: str | None = None, fetch=None, now=None) -> dict:
    """등급(또는 서비스분야 종목)의 응시자격. 성공만 24시간 캐시, 실패는 캐시하지 않는다."""
    import time
    from datetime import datetime
    code, tab = GRADE_CODES[grade]
    page_url = GRADE_PAGE.format(code=code, tab=tab)
    key = f"{grade}:{name or ''}" if grade == "서비스분야" else grade
    hit = _grade_cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    frag = (fetch or _fetch_fragment)(code)
    got = None
    if frag:
        got = parse_service_fragment(frag, name or "") if grade == "서비스분야" else parse_grade_fragment(frag, grade)
    stamp = (now or datetime.now(src.KST)).isoformat(timespec="seconds")
    if not got:
        return {"status": "fetch_failed", "grade": grade, "page_url": page_url, "source": GRADE_FRAGMENT.format(code=code),
                "fetched_at": stamp, "official": True,
                "reason": "큐넷 응시자격 안내에서 이 등급(종목)의 응시자격 원문을 읽지 못했습니다. 지어내지 말고 page_url을 안내할 것."}
    out = {"status": "ok", "grade": grade, **got, "source": GRADE_FRAGMENT.format(code=code), "page_url": page_url,
           "fetched_at": stamp, "official": True}
    _grade_cache[key] = (time.time() + GRADE_TTL_S, out)
    return out
