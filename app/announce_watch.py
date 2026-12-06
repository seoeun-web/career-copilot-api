"""시행계획 공고 감시: 기관 게시판에서 새 '시행계획 공고'를 찾아 일정·주의사항·문의처를 추출한다. AI API 없이 pyhwp(HWP)·pdfplumber(PDF)만 쓴다.
기관별 차이(목록·첨부·글 고르기·일정 표 형식)는 app/announce_adapters.py, 추출·저장·PR 본문은 여기서 공통으로.

GitHub Actions(.github/workflows/announce-watch.yml)가 주 1회 실행:
  python -m app.announce_watch scan              → 아직 처리하지 않은 공고를 한 줄에 하나씩(JSON, source=어댑터 key) 출력.
                                                    인증서 검증 실패가 있으면 종료 코드 3 ("인증서 갱신 필요")
  python -m app.announce_watch process NOTICE OUT → 성공: data/announcements/{source}_{연도}_n{seq}.json 생성,
                                                    processed/{source}.json 갱신, OUT/pr.md 작성 (종료 코드 0)
                                                  실패·형식 다름: OUT/issue.md 작성 (종료 코드 2)
추출 결과는 PR로만 들어간다. 사람이 PR에서 원문과 대조하고 병합해야 서버에 반영된다 (CLAUDE.md 3등급 규칙).
key_points·contacts 도 자동 추출하지만(extracted_by: "auto"), 원문 문장을 그대로 옮기고 원문 일치 검사를 통과한 것만 넣는다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

BOARD = "https://www.kuksiwon.or.kr/notice/brd/m_51/"
LIST_URL = BOARD + "list.do?seq=51&srchTp=0&srchWord=%EC%8B%9C%ED%96%89%EA%B3%84%ED%9A%8D"  # 검색어 '시행계획'
ANNOUNCE_DIR = Path(__file__).resolve().parent.parent / "data" / "announcements"
PROCESSED_DIR = ANNOUNCE_DIR / "processed"  # 기관별 처리한 글번호: processed/{어댑터 key}.json
UA = {"User-Agent": "Mozilla/5.0 (career-copilot announcement watcher)"}


class FormatError(Exception):
    """표 형식이 예상과 다르거나 값이 이상함 → PR 대신 이슈."""


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", s))).strip()


# ---------- 게시판 ----------
def parse_list(page: str) -> list[dict]:
    """검색 결과 목록 → [{seq, title, posted}]. 제목에 '시행계획'과 '공고'가 모두 있는 글만."""
    out = []
    for seq, block in re.findall(r'<div class="board-section">\s*<a href="\./view\.do\?seq=(\d+)[^"]*">(.*?)</a>', page, re.S):
        tp = re.search(r'<div class="tp">(.*?)</div>', block, re.S)
        posted = re.search(r"게시일 :</strong>\s*(\d{4}-\d{2}-\d{2})", block)
        title = re.sub(r"^\[[^\]]*\]\s*", "", _text(tp.group(1))) if tp else ""
        if "시행계획" in title and "공고" in title and posted:
            out.append({"seq": seq, "title": title, "posted": posted.group(1)})
    return out


def parse_attachments(page: str) -> list[dict]:
    """글 상세 → [{file_seq, name}]."""
    return [{"file_seq": fs, "name": re.sub(r"^>\s*", "", _text(body))}
            for fs, body in re.findall(r'down\.do\?brd_id=NOTICE&amp;seq=\d+&amp;data_tp=A&amp;file_seq=(\d+)"(.*?)</a>', page, re.S)]


def rank_main(main: list[dict]) -> list[dict]:
    """HWP가 표 구조를 더 정확히 주므로 HWP 먼저, 없으면 PDF. 다른 형식은 뺀다."""
    rank = {"hwp": 0, "pdf": 1}
    main = [a for a in main if a["name"].rsplit(".", 1)[-1].lower() in rank]
    return sorted(main, key=lambda a: rank[a["name"].rsplit(".", 1)[-1].lower()])


def pick_main(atts: list[dict]) -> list[dict]:
    """본 공고문만 (별첨 제외)."""
    return rank_main([a for a in atts if "공고문" in a["name"] and "별첨" not in a["name"]])


def download_url(seq: str, file_seq: str) -> str:
    return f"{BOARD}down.do?brd_id=NOTICE&seq={seq}&data_tp=A&file_seq={file_seq}"


# ---------- 표 추출: 모두 (page, grid) 로. grid는 병합 셀을 펼친 직사각형 표 ----------
class _Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables, self.stack = [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self.stack.append({"rows": [], "cell": None})
        elif not self.stack:
            return
        elif tag == "tr":
            self.stack[-1]["rows"].append([])
        elif tag in ("td", "th"):
            self.stack[-1]["cell"] = {"text": [], "rs": int(a.get("rowspan") or 1), "cs": int(a.get("colspan") or 1)}

    def handle_endtag(self, tag):
        if not self.stack:
            return
        t = self.stack[-1]
        if tag in ("td", "th") and t["cell"] is not None and t["rows"]:
            c = t.pop("cell")
            t["cell"] = None
            t["rows"][-1].append((re.sub(r"\s+", " ", " ".join(c["text"])).strip(), c["rs"], c["cs"]))
        elif tag == "table":
            self.tables.append(_expand(self.stack.pop()["rows"]))

    def handle_data(self, data):
        if self.stack and self.stack[-1]["cell"] is not None:
            self.stack[-1]["cell"]["text"].append(data)


def _expand(rows) -> list[list[str]]:
    """rowspan/colspan을 펼쳐 같은 값을 반복 채운 직사각형 표로."""
    grid, carry = [], {}  # carry: 열 → (남은 행 수, 값)
    for row in rows:
        out, col, cells = [], 0, list(row)
        while cells or any(c >= col for c in carry):
            if col in carry:
                n, v = carry[col]
                out.append(v)
                carry[col] = (n - 1, v) if n > 1 else None
                if carry[col] is None:
                    del carry[col]
                col += 1
                continue
            if not cells:
                break
            text, rs, cs = cells.pop(0)
            for k in range(cs):
                out.append(text)
                if rs > 1:
                    carry[col + k] = (rs - 1, text)
            col += cs
        grid.append(out)
    return grid


def html_tables(html: str) -> list[tuple[int | None, list[list[str]]]]:
    p = _Tables()
    p.feed(html)
    return [(None, g) for g in p.tables]


def hwp_tables(path: Path) -> list[tuple[int | None, list[list[str]]]]:
    exe = shutil.which("hwp5html") or str(Path(sys.executable).parent / "hwp5html")
    r = subprocess.run([exe, "--html", str(path)], capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or "<table" not in r.stdout:
        raise FormatError(f"HWP 변환 실패 (hwp5html 종료 코드 {r.returncode}): {r.stderr[-300:]}")
    return html_tables(r.stdout)  # HWP는 페이지 개념이 없어 source_page는 null


def pdf_tables(path: Path) -> list[tuple[int | None, list[list[str]]]]:
    import pdfplumber
    out = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            for t in page.extract_tables():
                prev = []
                grid = []
                for r in t:  # pdfplumber는 병합 셀을 None으로 준다 → 위 행 값으로 채움
                    row = [(c if c is not None else (prev[i] if i < len(prev) else "")) for i, c in enumerate(r)]
                    row = [re.sub(r"\s+", " ", x or "").strip() for x in row]
                    grid.append(row)
                    prev = row
                out.append((pno, grid))
    return out


# ---------- 날짜 ----------
_YMD = r"(?:(\d{4})\s*\.\s*)?(\d{1,2})\s*\.\s*(\d{1,2})\s*\.?"


def parse_period(text: str, year: int) -> dict | None:
    """'2026. 8. 25.(화) ~ 9. 1.(화)', '2027. 1. 7.(목) ~ 8.(금)', '2026. 11. 21.(토)' → {start, end}.
    형식이 다르면 FormatError (값을 지어내지 않는다). 빈 값은 None."""
    t = re.sub(r"\([^)]*\)", "", text or "")  # 요일 괄호 제거
    t = re.sub(r"\d{1,2}:\d{2}", "", t).replace("～", "~").replace("∼", "~")  # 시각(09:00)·전각 물결
    t = re.sub(r"[‘’']\s*(\d{2})\s*\.", r"20\1.", t).strip()  # ‘26. → 2026.
    if not t or t in ("-", "–"):
        return None
    left, _, right = t.partition("~")
    m = re.fullmatch(r"\s*" + _YMD + r"\s*", left)
    if not m:
        raise FormatError(f"날짜 형식을 읽을 수 없음: {text!r}")
    y, mo, d = int(m.group(1) or year), int(m.group(2)), int(m.group(3))
    start = date(y, mo, d)
    if not right.strip():
        return {"start": start.isoformat(), "end": start.isoformat()}
    m2 = re.fullmatch(r"\s*(?:(?:(\d{4})\s*\.\s*)?(\d{1,2})\s*\.\s*)?(\d{1,2})\s*\.?\s*", right)
    if not m2:
        raise FormatError(f"날짜 형식을 읽을 수 없음: {text!r}")
    ey, emo, ed = m2.group(1), m2.group(2), int(m2.group(3))
    emo = int(emo) if emo else mo
    ey = int(ey) if ey else (y + 1 if emo < mo else y)
    end = date(ey, emo, ed)
    if end < start:
        raise FormatError(f"끝 날짜가 시작보다 이름: {text!r}")
    return {"start": start.isoformat(), "end": end.isoformat()}


def parse_fee(text: str) -> int | None:
    """'140,000원' → 140000. 빈 값은 None, 다른 형식은 FormatError."""
    t = (text or "").strip()
    if not t:
        return None
    m = re.fullmatch(r"([\d,]+)\s*원", t)
    if not m:
        raise FormatError(f"응시수수료 형식을 읽을 수 없음: {text!r}")
    return int(m.group(1).replace(",", ""))


SHARED_NOTE = "{what} 실기·필기 공통 한 칸으로 표기됨(원문)"


def mark_shared(items: list[dict], originals: list[list[str]]) -> None:
    """같은 직종·회차의 단계들이 라벨 없는 같은 칸(접수기간·수수료)을 함께 쓰면 note에 표시한다."""
    groups: dict[tuple, list[int]] = {}
    for n, i in enumerate(items):
        if i["phase"]:
            groups.setdefault((i["qualification"], i["round"]), []).append(n)
    for idx in groups.values():
        if len({items[n]["phase"] for n in idx}) < 2:
            continue
        for col, what in ((1, "원서접수 기간은"), (4, "응시수수료는")):
            raws = {originals[n][col] for n in idx}
            if len(raws) == 1 and raws != {""} and not re.search(r"(필기|실기|면접)\s*[:：]", next(iter(raws))):
                for n in idx:
                    items[n]["note"] = "; ".join(x for x in (items[n]["note"], SHARED_NOTE.format(what=what)) if x)


def split_phases(text: str) -> dict[str | None, str]:
    """'실기: A 필기: B' → {'실기': 'A', '필기': 'B'}. 라벨이 없으면 {None: text}."""
    parts = re.split(r"(필기|실기|면접)\s*[:：]", text or "")
    if len(parts) == 1:
        return {None: text.strip()}
    out = {None: parts[0].strip()} if parts[0].strip() else {}
    for i in range(1, len(parts), 2):
        out[parts[i]] = parts[i + 1].strip()
    return out


# ---------- 표 → 항목 ----------
def _col(header: list[str], *keys, exclude=()) -> int | None:
    for i, h in enumerate(header):
        h2 = h.replace(" ", "")
        if any(k in h2 for k in keys) and not any(x in h2 for x in exclude):
            return i
    return None


def _names(cell: str) -> tuple[list[str], int | None]:
    """'위생사(제48회)' → (['위생사'], 48). 가운뎃점은 odcloud 직종명처럼 '·'로 통일하고,
    '1 ‧2 급 언어재활사'·'보건교육사 1‧2급'처럼 급수를 묶은 행은 odcloud처럼 급수별 항목으로 나눈다 (같은 일정)."""
    s = re.sub(r"\s*[‧·ㆍ∙]\s*", "·", cell)
    s = re.sub(r"(\d)\s+급", r"\1급", s).strip()
    m = re.search(r"\(\s*제\s*(\d+)\s*회\s*\)", s)
    s = re.sub(r"\(\s*제\s*\d+\s*회\s*\)", "", s).strip()
    g = re.search(r"(\d)·(\d)급", s)
    names = [s[:g.start()] + f"{x}급" + s[g.end():] for x in g.groups()] if g else [s]
    return [re.sub(r"\s+", " ", n).strip() for n in names], int(m.group(1)) if m else None


def extract_items(tables, source_file: str, year: int) -> tuple[list[dict], list[list[str]]]:
    """일정 표(헤더에 '직종'과 '시험일')에서 항목을 만든다. (items, 원문 행) 반환. 일정 표가 없으면 FormatError."""
    items, originals = [], []
    found = False
    for page, grid in tables:
        if not grid:
            continue
        h = grid[0]
        c_name, c_exam = _col(h, "직종"), _col(h, "시험일", exclude=("공고",))
        if c_name is None or c_exam is None:
            continue
        found = True
        c_reg, c_pass, c_fee = _col(h, "접수기간"), _col(h, "합격자"), _col(h, "수수료")
        seen = set()
        for row in grid[1:]:
            if len(row) <= max(c for c in (c_name, c_exam, c_reg, c_pass, c_fee) if c is not None):
                raise FormatError(f"열 개수가 헤더와 다름: {row}")
            if tuple(row) in seen or row == h:  # rowspan 펼침으로 생긴 완전 중복 행
                continue
            seen.add(tuple(row))
            quals, rnd = _names(row[c_name])
            if not all(quals):
                raise FormatError(f"직종 이름이 빈 행: {row}")
            cells = {k: split_phases(row[c]) if c is not None else {None: ""}
                     for k, c in (("reg", c_reg), ("exam", c_exam), ("pass", c_pass), ("fee", c_fee))}
            phases = [p for p in dict.fromkeys(p for v in cells.values() for p in v) if p] or [None]
            for qual, ph in ((q, p) for q in quals for p in phases):
                def pick(k):
                    v = cells[k]
                    return v.get(ph) if ph in v else v.get(None, "")
                exam, reg, pas = (parse_period(pick(k) or "", year) for k in ("exam", "reg", "pass"))
                fee_raw = (pick("fee") or "").strip() or None
                if not exam:
                    raise FormatError(f"시험일이 빈 행: {row}")
                notes = [f"{h[c]}: {row[c]}" for c in range(len(row)) if c < len(h) and re.search(r"\(안\)", row[c])]
                if c_pass is not None and "예정" in h[c_pass] and pas:
                    notes.insert(0, "합격자발표일은 공고문상 '예정'")
                items.append({
                    "qualification": qual, "year": int(exam["start"][:4]), "round": rnd, "phase": ph,
                    "phase_raw": ph, "reg_regular": reg, "reg_additional": None, "reg_period_unsplit": None,
                    "exam": exam, "pass_announce": pas, "note": "; ".join(notes) or None,
                    "source_file": source_file, "source_page": page, "fee": parse_fee(fee_raw), "fee_raw": fee_raw})
                originals.append([row[c] if c is not None else "" for c in (c_name, c_reg, c_exam, c_pass, c_fee)])
    if not found:
        raise FormatError("일정 표(헤더에 '직종'과 '시험일'이 있는 표)를 찾지 못함. 이 공고는 형식이 달라 사람이 정리해야 함")
    if not items:
        raise FormatError("일정 표는 있지만 항목이 0건")
    mark_shared(items, originals)
    return items, originals


def sanity_check(items: list[dict], posted: str) -> None:
    """공고 형식이 바뀌어 엉뚱한 값을 읽었을 때 잡는 최소 검사."""
    lo, hi = date.fromisoformat(posted) - timedelta(days=60), date.fromisoformat(posted) + timedelta(days=730)
    for i in items:
        for k in ("reg_regular", "exam", "pass_announce"):
            p = i[k]
            if p and not (lo.isoformat() <= p["start"] <= hi.isoformat()):
                raise FormatError(f"{i['qualification']} {k} {p['start']}가 공고일 {posted} 기준 범위 밖")
        if i["reg_regular"] and i["reg_regular"]["end"] > i["exam"]["start"]:
            raise FormatError(f"{i['qualification']} 접수 마감이 시험일보다 늦음")
        if i["pass_announce"] and i["pass_announce"]["start"] < i["exam"]["start"]:
            raise FormatError(f"{i['qualification']} 합격자 발표가 시험일보다 이름")


def notice_year(notice: dict) -> int:
    m = re.search(r"(20\d\d)", notice["title"])
    return int(m.group(1)) if m else int(notice["posted"][:4])


# ---------- 주의사항(key_points)·문의처 자동 추출: 원문 문장을 그대로 옮기고, 원문에 글자 그대로 있는지 검사 ----------
_MARK = re.compile(r"^\s*([○❍▢□◦•※ㆍ⦁▪\-]|\d+\)|[가-하]\.)\s*")
_HEAD = re.compile(r"^\s*(❍|▢|<|\d+\.\s|[가-하]\.\s)")
KEY_WORDS = ("폐지", "변경", "신분증", "준비물", "지참", "입실", "응시할 수 없", "응시 불가", "반입", "금지", "무효")
SECTION_WORDS = ("변경", "개정", "폐지")  # 이런 제목 아래 문장은 키워드가 없어도 모두 (제도 변경 안내가 빠지지 않게)
_DATE = re.compile(r"[‘'’]?\d{2,4}\s*\.\s*\d{1,2}\s*\.\s*\d{1,2}\s*\.")  # '27. 1. 1. / 2027. 1. 1.
HEAD_MAX = 80  # source에 붙이는 제목 길이 (40이면 "(‘27. 1. 1. 시행)>"의 시행이 잘렸음)


def _ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def announcement_no(pages) -> str | None:
    """'공고 제2026 – 099호', '공고 제2026-078호' → '공고 제2026-099호'. 원문에 없으면 None."""
    for _, text in pages:
        m = re.search(r"공고\s*제\s*(\d{4})\s*[-–]\s*(\d+)\s*호", text or "")
        if m:
            return f"공고 제{m.group(1)}-{m.group(2)}호"
    return None


def _blocks(pages):
    """본문 텍스트 → 글머리표 단락 [{page, head, lines}]. 표시 없는 다음 줄은 같은 단락(줄바꿈된 문장)으로 붙인다."""
    out = []
    for page, text in pages:
        cur, head = None, ""
        for line in (text or "").split("\n"):
            s = line.strip()
            if not s:
                cur = None
                continue
            if _MARK.match(s):
                if _HEAD.match(s):  # 제목급 줄(❍·▢)은 그 자체가 위치다. 아래 단락의 제목이 된다
                    head = s
                cur = {"page": page, "head": head, "lines": [s]}
                out.append(cur)
            elif cur and not _HEAD.match(s):
                cur["lines"].append(s)
            else:
                cur = None
                if _HEAD.match(s):
                    head = s
    return out


def verbatim(text: str, pages) -> bool:
    """추출 문장이 원문에 글자 그대로 있는가 (줄바꿈·연속 공백만 하나의 공백으로 보고 비교)."""
    t = _ws(text)
    return bool(t) and any(t in _ws(p) for _, p in pages)


def extract_key_points(pages) -> tuple[list[dict], list[dict]]:
    """→ (key_points, 원문 대조용 [{text, source, original}]). 요약·해석 없이 단락 원문 그대로.
    표 칸이 섞여 들어온 단락(가운데 ' - ' 가 여러 번)·제목 줄 자체는 뺀다. 원문 일치 검사를 통과한 것만 넣는다."""
    no = announcement_no(pages)
    points, shown, seen = [], [], set()
    for b in _blocks(pages):
        head = _ws(b["head"])
        # 변경 안내 제목 줄에 시행일이 있으면 제목 줄 자체도 넣는다 (본문 단락에는 시행일이 없음)
        if head and head not in seen and any(w in head for w in SECTION_WORDS) and _DATE.search(head) and verbatim(head, pages):
            seen.add(head)
            where = " ".join(x for x in (no or "공고 번호 확인 안 됨", f"p.{b['page']}" if b["page"] else None) if x)
            points.append({"text": head, "source": where, "applies_to": None, "phase": None, "extracted_by": "auto"})
            shown.append({"text": head, "source": where, "original": b["head"]})
        text = " ".join(b["lines"])
        in_section = any(w in b["head"] for w in SECTION_WORDS)
        if not (in_section or any(w in text for w in KEY_WORDS)) or not (8 <= len(text) <= 400):
            continue
        if len(re.findall(r"\s-\s", text)) >= 2 or re.fullmatch(r"[가-하]\.\s.{0,40}", text):
            continue
        if text in seen or not verbatim(text, pages):
            continue
        seen.add(text)
        where = " ".join(x for x in (no or "공고 번호 확인 안 됨", f"p.{b['page']}" if b["page"] else None,
                                       _ws(b["head"])[:HEAD_MAX] or None) if x)
        points.append({"text": text, "source": where, "applies_to": None, "phase": None, "extracted_by": "auto"})
        shown.append({"text": text, "source": where, "original": "\n".join(b["lines"])})
    return points, shown


_PHONE = re.compile(r"(?<![\d-])(0\d{1,2}-\d{3,4}-\d{4}(?:~\d)?|1[5-9]\d{2}-\d{4})(?![\d-])")
_PRIVATE = re.compile(r"(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)|[\w.%+-]+@[\w-]+\.[\w.]+")
_ADDRESS = re.compile(r"\s\S+(?:특별시|광역시|특별자치도|특별자치시)\s")
_GENERIC = ("문의전화", "문의", "전화", "연락처", "전화번호")


def extract_contacts(pages) -> tuple[list[dict], list[str]]:
    """본문 줄 → 기관·부서 대표 번호만 [{name, purpose, phone, source}]. 이름·용도는 그 줄의 원문 표현 그대로.
    (PDF 표는 칸이 깨져 머리글로 채워지는 일이 있어 표 대신 줄을 읽는다.)
    개인 휴대폰·이메일로 보이는 줄은 넣지 않고 두 번째 값(뺀 줄 원문)으로 돌려준다 → PR 설명에 적는다."""
    no = announcement_no(pages) or "공고 번호 확인 안 됨"
    contacts, dropped = {}, []
    for page, text in pages:
        for line in (text or "").split("\n"):
            if _PRIVATE.search(line):
                dropped.append(_ws(line))
                continue
            m = _PHONE.search(line)
            if not m or "http" in line:
                continue
            left = re.sub(r"[\s(☎:：]+$", "", re.sub(r"^[\s※○❍\-ㆍ·•▪\d)]+", "", line[:m.start()]))
            purpose, _, name = left.rpartition(":") if ":" in left else (None, "", left)
            name = _ADDRESS.split(" " + name.strip() + " ")[0].strip()
            paren = re.match(r"\s*\(([^)]{1,30})\)", line[m.end():])
            if paren and (not name or name in _GENERIC):
                purpose, name = name or purpose, paren.group(1)
            elif paren and not purpose:
                purpose = paren.group(1)
            if not name or len(name) > 40 or name in _GENERIC:
                continue
            contacts.setdefault(m.group(1), {"name": name, "purpose": _ws(purpose) or None, "phone": m.group(1),
                                             "source": f"{no} p.{page}" if page else no, "applies_to": None, "extracted_by": "auto"})
    return list(contacts.values()), dropped


def text_pages(path: Path, ext: str) -> list[tuple[int | None, str]]:
    """본문 텍스트 (key_points 용). PDF는 쪽별, HWP는 쪽 개념이 없어 하나로."""
    if ext == "pdf":
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            return [(n, p.extract_text() or "") for n, p in enumerate(pdf.pages, 1)]
    exe = shutil.which("hwp5html") or str(Path(sys.executable).parent / "hwp5html")
    r = subprocess.run([exe, "--html", str(path)], capture_output=True, text=True, timeout=120)
    html = re.sub(r"(?s)<(style|script)[^>]*>.*?</\1>", "", r.stdout)
    return [(None, unescape(re.sub(r"<[^>]+>", "", re.sub(r"</(p|tr|li|div)>|<br\s*/?>", "\n", html))))]


# ---------- 보고서 ----------
def _p(p):
    return "" if not p else (p["start"] if p["start"] == p["end"] else f"{p['start']} ~ {p['end']}")


def _adapter(a=None):
    from app.announce_adapters import Kuksiwon
    return a or Kuksiwon()


def attachments_of(notice: dict, atts: list[dict], main_seqs: set[str], adapter=None) -> list[dict]:
    """본 공고문을 뺀 첨부 → notices.attachments. 제목은 파일명에서 확장자만 뺀 것 (적용 직종은 사람이 판단)."""
    a = _adapter(adapter)
    return [{"title": x["name"].rsplit(".", 1)[0], "file_name": x["name"], "url": a.file_url(notice, x)}
            for x in atts if x["file_seq"] not in main_seqs]


def pr_body(notice: dict, main: dict, items: list[dict], originals: list[list[str]], others: list[dict],
            attachments: list[dict] = (), shown_points: list[dict] = (), contacts: list[dict] = (),
            dropped: list[str] = (), adapter=None) -> str:
    a = _adapter(adapter)
    esc = lambda s: str(s if s is not None else "").replace("|", "\\|")
    links = [f"- 공고 글: {a.view_url(notice)}", f"- 추출에 쓴 원본: [{main['name']}]({a.file_url(notice, main)})"]
    links += [f"- 같은 공고문 다른 형식: [{x['name']}]({a.file_url(notice, x)})" for x in others]
    lines = [f"## {notice['title']}", f"기관: {a.institution_name} · 게시일(= data_as_of): {notice['posted']}", "", *links, "",
             "pyhwp/pdfplumber로 자동 추출했습니다 (AI 미사용). **원문과 추출 값을 대조한 뒤 병합하세요.** "
             "병합 전에는 서버(운영 데이터)에 반영되지 않습니다.", "", "### 일정",
             "| # | 원문: 직종/구분 | 원문: 접수기간 | 원문: 시험일 | 원문: 합격자발표 | 원문: 응시수수료 | → 자격 | 회차 | 단계 | 접수 | 추가접수 | 시험 | 발표 | 수수료 | note |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for n, (i, o) in enumerate(zip(items, originals), 1):
        lines.append("| " + " | ".join(esc(x) for x in [n, *o, i["qualification"], i["round"], i["phase"], _p(i["reg_regular"]),
                                                         _p(i.get("reg_additional")), _p(i["exam"]), _p(i["pass_announce"]), i["fee"], i["note"]]) + " |")
    lines += ["", "### 핵심 주의사항 (notices.key_points, 자동 추출 `extracted_by: auto`)",
              "원문 단락을 요약·해석 없이 그대로 옮겼고, 아래 모든 문장은 원문 텍스트에 글자 그대로 있는지 검사를 통과했습니다 "
              "(줄바꿈만 공백 하나로 봄). 필요 없는 항목은 JSON에서 지우고, 적용 직종(`applies_to`)·단계(`phase`)가 있으면 지정하세요."]
    if shown_points:
        lines += ["", "| # | 원문 (줄바꿈 그대로) | → key_points.text | source |", "|---|---|---|---|"]
        for n, k in enumerate(shown_points, 1):
            lines.append(f"| {n} | {esc(k['original']).replace(chr(10), '<br>')} | {esc(k['text'])} | {esc(k['source'])} |")
    else:
        lines += ["", "- 추출된 문장 없음 (원문에서 찾지 못함 → 빈 목록)"]
    lines += ["", "### 문의처 (notices.contacts, 자동 추출) — 기관·부서 대표 번호만"]
    lines += [f"- {esc(c['name'])}: {c['phone']} ({esc(c['source'])})" for c in contacts] or ["- 없음"]
    if dropped:
        lines += ["", "**개인 휴대폰·개인 이메일로 보여 넣지 않은 칸** (원문 확인 후 필요하면 사람이 판단):"]
        lines += [f"- {esc(d)}" for d in dropped]
    lines += ["", "### 별첨 (notices.attachments, 적용 직종은 비어 있음 = 공고 전체)"]
    lines += [f"- {x['title']}: [{x['file_name']}]({x['url']})" for x in attachments] or ["- 없음"]
    lines += ["", "### 확인할 것", "- [ ] 항목 수가 원문 표 행 수(급수·필기/면접 분리 포함)와 같다",
              "- [ ] 날짜·회차가 원문과 같다 (연도가 바뀌는 구간 특히)",
              "- [ ] 원문에 '(안)', '예정' 표기가 있으면 note에 남아 있다",
              "- [ ] 응시수수료가 원문과 같다 (원문에 없으면 null)",
              "- [ ] key_points 원문 대조 (필요 없는 항목 삭제, applies_to·phase 지정)",
              "- [ ] contacts 가 기관·부서 대표 번호뿐이다"]
    return "\n".join(lines)


def issue_body(notice: dict, reason: str, atts: list[dict], adapter=None) -> str:
    a = _adapter(adapter)
    files = [f"- [{x['name']}]({a.file_url(notice, x)})" for x in atts] or ["- (첨부 없음)"]
    return "\n".join([
        f"## {notice['title']}", f"기관: {a.institution_name} · 게시일: {notice['posted']}", f"공고 글: {a.view_url(notice)}", "",
        f"**자동 추출 실패**: {reason}", "", "첨부파일", *files, "",
        f"처리 방법: 원본을 `data/announcements/raw/{a.key}/{{연도}}/` 에 넣고 CLAUDE.md 3등급 절차로 정리한 뒤, "
        f"`data/announcements/processed/{a.key}.json` 에 `\"{notice['seq']}\"` 를 추가하세요. "
        "정리하지 않을 공고여도 추가해 두면 다시 알리지 않습니다."])


# ---------- 실행 ----------
class CertError(RuntimeError):
    """TLS 인증서 검증 실패 → 워크플로를 '인증서 갱신 필요'로 실패시킨다."""


def _get(url: str, data: dict | None = None, verify=True) -> bytes:
    import httpx
    try:
        r = (httpx.post(url, data=data, headers=UA, timeout=60, follow_redirects=True, verify=verify) if data is not None
             else httpx.get(url, headers=UA, timeout=60, follow_redirects=True, verify=verify))
    except httpx.ConnectError as e:
        if "CERTIFICATE_VERIFY_FAILED" in str(e) or "certificate" in str(e).lower():
            raise CertError(f"인증서 갱신 필요: {url.split('/')[2]} 인증서 검증 실패 ({e}). app/certs/README.md 참고") from e
        raise
    r.raise_for_status()
    return r.content


def getter(adapter):
    return lambda url, data=None: _get(url, data, adapter.verify)


def processed_path(key: str) -> Path:
    return PROCESSED_DIR / f"{key}.json"


def load_processed(key: str = "kuksiwon") -> dict:
    try:
        return json.loads(processed_path(key).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def scan(adapters=None) -> tuple[list[dict], list[str], list[str]]:
    """→ (새 공고 [{source, label, seq, title, posted}], 인증서 오류, 그 밖의 접속·구조 오류).
    한 기관이 실패해도 다른 기관은 계속 본다 (오류는 모아서 끝에 실패로 알린다)."""
    import httpx
    from app.announce_adapters import ADAPTERS
    new, cert_errors, errors = [], [], []
    for a in adapters or ADAPTERS:
        try:
            notices = a.list_notices(getter(a))
            if not notices and a.key == "kuksiwon":  # 국시원 목록은 늘 시행계획 공고가 있다 → 0건이면 구조 변경
                raise RuntimeError("게시판 목록에서 시행계획 공고를 하나도 읽지 못함 (게시판 구조 변경 가능)")
        except CertError as e:
            cert_errors.append(f"[{a.key}] {e}")
            continue
        except (httpx.HTTPError, RuntimeError) as e:
            errors.append(f"[{a.key}] {type(e).__name__}: {e}")
            continue
        done = load_processed(a.key)
        new += [{"source": a.key, "label": a.label, **n} for n in notices if n["seq"] not in done]
    return new, cert_errors, errors


def process(notice: dict, out: Path) -> bool:
    from app.announce_adapters import BY_KEY
    a = BY_KEY[notice.get("source", "kuksiwon")]
    get = getter(a)
    seq = notice["seq"]
    atts = a.attachments(notice, get)
    mains = a.pick_main(atts)
    try:
        if not mains:
            raise FormatError("첨부 중 본 공고문 HWP/PDF를 찾지 못함")
        main = mains[0]
        with tempfile.TemporaryDirectory() as td:
            files = {}
            for m in mains:  # 같은 공고문의 다른 형식도 받는다: 표는 HWP, 쪽 번호가 있는 본문 텍스트는 PDF가 낫다
                ext = m["name"].rsplit(".", 1)[-1].lower()
                f = Path(td) / f"main_{m['file_seq']}.{ext}"
                f.write_bytes(get(a.file_url(notice, m)))
                files[ext] = files.get(ext) or f
            ext = main["name"].rsplit(".", 1)[-1].lower()
            tables = hwp_tables(files[ext]) if ext == "hwp" else pdf_tables(files[ext])
            pages = text_pages(files["pdf"], "pdf") if "pdf" in files else text_pages(files["hwp"], "hwp")
        items, originals = a.extract(tables, pages, main["name"], notice)
        sanity_check(items, notice["posted"])
    except FormatError as e:
        (out / "issue.md").write_text(issue_body(notice, str(e), atts, a), encoding="utf-8")
        return False
    points, shown = extract_key_points(pages)
    contacts, dropped = extract_contacts(pages)
    attachments = attachments_of(notice, atts, {m["file_seq"] for m in mains}, a)
    year = notice_year(notice)
    doc = {"institution": a.key, "institution_name": a.institution_name, "year": year,
           "title": notice["title"], "notice_seq": seq, "announcement_no": announcement_no(pages), "data_as_of": notice["posted"],
           "official_url": a.view_url(notice), "extracted_by": "app.announce_watch (자동, 사람 확인 전)",
           "notices": {"key_points": points, "attachments": attachments, "contacts": contacts}, "items": items}
    (ANNOUNCE_DIR / f"{a.key}_{year}_n{seq}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    done = load_processed(a.key)
    done[seq] = f"{notice['posted']} {notice['title']}"
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    processed_path(a.key).write_text(json.dumps(dict(sorted(done.items())), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "pr.md").write_text(pr_body(notice, main, items, originals, mains[1:], attachments, shown, contacts, dropped, a), encoding="utf-8")
    return True


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "scan":  # 종료 코드 3 = 인증서 갱신 필요, 4 = 다른 접속·구조 오류. 어느 쪽이든 다른 기관의 새 공고는 출력한다
        found, cert_errors, errors = scan()
        for n in found:
            print(json.dumps(n, ensure_ascii=False))
        for e in cert_errors + errors:
            print(f"::error::{e}", file=sys.stderr)
        sys.exit(3 if cert_errors else 4 if errors else 0)
    elif cmd == "process":
        out = Path(sys.argv[3])
        out.mkdir(parents=True, exist_ok=True)
        sys.exit(0 if process(json.loads(sys.argv[2]), out) else 2)
    else:
        sys.exit(__doc__)
