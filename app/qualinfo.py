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
