"""국시원 공지사항에서 새 '시행계획 공고'를 찾아 일정 표를 추출한다. AI API 없이 pyhwp(HWP)·pdfplumber(PDF)만 쓴다.

GitHub Actions(.github/workflows/kuksiwon-announce.yml)가 주 1회 실행:
  python -m app.announce_watch scan              → 아직 처리하지 않은 공고 seq를 한 줄에 하나씩 출력
  python -m app.announce_watch process SEQ OUT   → 성공: data/announcements/kuksiwon_{연도}_n{SEQ}.json 생성,
                                                    processed.json 갱신, OUT/pr.md 작성 (종료 코드 0)
                                                  실패·형식 다름: OUT/issue.md 작성 (종료 코드 2)
추출 결과는 PR로만 들어간다. 사람이 원문과 대조하고 병합해야 서버에 반영된다 (CLAUDE.md 3등급 규칙).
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
PROCESSED = ANNOUNCE_DIR / "processed.json"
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


def pick_main(atts: list[dict]) -> list[dict]:
    """본 공고문만 (별첨 제외). HWP가 표 구조를 더 정확히 주므로 HWP 먼저, 없으면 PDF."""
    main = [a for a in atts if "공고문" in a["name"] and "별첨" not in a["name"]]
    rank = {"hwp": 0, "pdf": 1}
    main = [a for a in main if a["name"].rsplit(".", 1)[-1].lower() in rank]
    return sorted(main, key=lambda a: rank[a["name"].rsplit(".", 1)[-1].lower()])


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
    t = re.sub(r"\([^)]*\)", "", text or "").strip()  # 요일 괄호 제거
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


# ---------- 보고서 ----------
def _p(p):
    return "" if not p else (p["start"] if p["start"] == p["end"] else f"{p['start']} ~ {p['end']}")


def attachments_of(notice: dict, atts: list[dict], main_seqs: set[str]) -> list[dict]:
    """본 공고문을 뺀 첨부 → notices.attachments. 제목은 파일명에서 확장자만 뺀 것 (적용 직종은 사람이 판단)."""
    return [{"title": a["name"].rsplit(".", 1)[0], "file_name": a["name"], "url": download_url(notice["seq"], a["file_seq"])}
            for a in atts if a["file_seq"] not in main_seqs]


def pr_body(notice: dict, main: dict, items: list[dict], originals: list[list[str]], others: list[dict],
            attachments: list[dict] = ()) -> str:
    seq = notice["seq"]
    links = [f"- 공고 글: {BOARD}view.do?seq={seq}", f"- 추출에 쓴 원본: [{main['name']}]({download_url(seq, main['file_seq'])})"]
    links += [f"- 같은 공고문 다른 형식: [{a['name']}]({download_url(seq, a['file_seq'])})" for a in others]
    lines = [f"## {notice['title']}", f"게시일(= data_as_of): {notice['posted']}", "", *links, "",
             "pyhwp/pdfplumber로 자동 추출했습니다 (AI 미사용). **원문 칸과 추출 칸을 대조한 뒤 병합하세요.** "
             "병합 전에는 서버에 반영되지 않습니다.", "",
             "| # | 원문: 직종 | 원문: 접수기간 | 원문: 시험일 | 원문: 합격자발표 | 원문: 응시수수료 | → 자격 | 회차 | 단계 | 접수 | 시험 | 발표 | 수수료 | note |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    esc = lambda s: str(s if s is not None else "").replace("|", "\\|")
    for n, (i, o) in enumerate(zip(items, originals), 1):
        lines.append("| " + " | ".join(esc(x) for x in [n, *o, i["qualification"], i["round"], i["phase"],
                                                         _p(i["reg_regular"]), _p(i["exam"]), _p(i["pass_announce"]), i["fee"], i["note"]]) + " |")
    lines += ["", "별첨 (notices.attachments에 자동 저장, 적용 직종은 비어 있음 = 공고 전체)"]
    lines += [f"- {a['title']}: [{a['file_name']}]({a['url']})" for a in attachments] or ["- 없음"]
    lines += ["", "**핵심 주의사항(notices.key_points)은 사람이 확인 후 채움.** 자동 추출하지 않고 빈 목록으로 저장했습니다. "
              "입실 시간·신분증·준비물·시험장 선택제 등을 공고문에서 옮기고, 항목마다 source(공고 번호, 원문 위치)를 남기세요.",
              "", "**문의처(notices.contacts)도 사람이 확인 후 채움.** 공고문에 실린 기관·협회의 공개 대표 연락처만 "
              "(name, purpose는 원문 표현 그대로, phone, source). 개인 휴대폰·개인 이메일은 넣지 않습니다."]
    lines += ["", "확인할 것", "- [ ] 항목 수가 원문 표 행 수(필기/실기 분리 포함)와 같다",
              "- [ ] 날짜·회차가 원문과 같다 (연도가 바뀌는 구간 특히)",
              "- [ ] 원문에 '(안)', '예정' 표기가 있으면 note에 남아 있다",
              "- [ ] 응시수수료가 원문과 같다 (실기·필기 공통 한 칸이면 note에 표시됨)",
              "- [ ] notices.key_points를 채웠다 (또는 비워 두기로 했다)",
              "- [ ] notices.contacts를 채웠다 (공개 대표 연락처만)"]
    return "\n".join(lines)


def issue_body(notice: dict, reason: str, atts: list[dict]) -> str:
    seq = notice["seq"]
    files = [f"- [{a['name']}]({download_url(seq, a['file_seq'])})" for a in atts] or ["- (첨부 없음)"]
    return "\n".join([
        f"## {notice['title']}", f"게시일: {notice['posted']}", f"공고 글: {BOARD}view.do?seq={seq}", "",
        f"**자동 추출 실패**: {reason}", "", "첨부파일", *files, "",
        "처리 방법: 원본을 `data/announcements/raw/kuksiwon/{연도}/` 에 넣고 CLAUDE.md 3등급 절차로 정리한 뒤, "
        f"`data/announcements/processed.json` 에 `\"{seq}\"` 를 추가하세요. 정리하지 않을 공고여도 추가해 두면 다시 알리지 않습니다."])


# ---------- 실행 ----------
def _get(url: str) -> bytes:
    import httpx
    r = httpx.get(url, headers=UA, timeout=60, follow_redirects=True)
    r.raise_for_status()
    return r.content


def load_processed() -> dict:
    try:
        return json.loads(PROCESSED.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def scan() -> list[dict]:
    done = load_processed()
    notices = parse_list(_get(LIST_URL).decode("utf-8", "replace"))
    if not notices:
        raise RuntimeError("게시판 목록에서 시행계획 공고를 하나도 읽지 못함 (게시판 구조 변경 가능)")
    return [n for n in notices if n["seq"] not in done]


def process(notice: dict, out: Path) -> bool:
    seq = notice["seq"]
    atts = parse_attachments(_get(f"{BOARD}view.do?seq={seq}").decode("utf-8", "replace"))
    mains = pick_main(atts)
    try:
        if not mains:
            raise FormatError("첨부 중 '공고문' HWP/PDF를 찾지 못함")
        main = mains[0]
        ext = main["name"].rsplit(".", 1)[-1].lower()
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / f"main.{ext}"
            f.write_bytes(_get(download_url(seq, main["file_seq"])))
            tables = hwp_tables(f) if ext == "hwp" else pdf_tables(f)
        year = int(re.search(r"(20\d\d)", notice["title"]).group(1)) if re.search(r"20\d\d", notice["title"]) else int(notice["posted"][:4])
        items, originals = extract_items(tables, main["name"], year)
        sanity_check(items, notice["posted"])
    except FormatError as e:
        (out / "issue.md").write_text(issue_body(notice, str(e), atts), encoding="utf-8")
        return False
    attachments = attachments_of(notice, atts, {m["file_seq"] for m in mains})
    doc = {"institution": "kuksiwon", "institution_name": "한국보건의료인국가시험원", "year": year,
           "title": notice["title"], "notice_seq": seq, "data_as_of": notice["posted"],
           "official_url": f"{BOARD}view.do?seq={seq}", "extracted_by": "app.announce_watch (자동, 사람 확인 전)",
           "notices": {"key_points": [], "attachments": attachments, "contacts": []}, "items": items}
    (ANNOUNCE_DIR / f"kuksiwon_{year}_n{seq}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    done = load_processed()
    done[seq] = f"{notice['posted']} {notice['title']}"
    PROCESSED.write_text(json.dumps(dict(sorted(done.items())), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "pr.md").write_text(pr_body(notice, main, items, originals, mains[1:], attachments), encoding="utf-8")
    return True


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "scan":
        for n in scan():
            print(json.dumps(n, ensure_ascii=False))
    elif cmd == "process":
        out = Path(sys.argv[3])
        out.mkdir(parents=True, exist_ok=True)
        sys.exit(0 if process(json.loads(sys.argv[2]), out) else 2)
    else:
        sys.exit(__doc__)
