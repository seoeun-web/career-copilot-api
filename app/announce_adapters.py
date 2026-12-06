"""시행계획 공고 감시 — 기관별 어댑터. 기관마다 다른 것(목록 받기, 첨부 받기, 글 고르기, 일정 표 읽기)만 여기 둔다.
추출(key_points·문의처)·저장·PR 본문은 app/announce_watch.py 가 공통으로 한다.

어댑터가 갖출 것:
  key, label, institution_name    파일 이름(data/announcements/{key}_{연도}_n{seq}.json)·PR 제목·문서 기관명
  list_notices(get)               → [{seq, title, posted}]  (시행계획 공고만)
  attachments(notice, get)        → [{file_seq, name}]
  pick_main(atts)                 → 본 공고문 후보 (먼저 쓸 것부터)
  view_url(notice), file_url(notice, att)
  extract(tables, pages, main_name, notice) → (items, originals)  형식이 다르면 FormatError
  verify                          httpx verify= 값 (기본 True)
"""
from __future__ import annotations

import re
import ssl
from functools import cached_property
from pathlib import Path
from urllib.parse import quote

from app import announce_watch as W

CERTS = Path(__file__).resolve().parent / "certs"


def _rows(page: str) -> list[tuple[str, list[str]]]:
    """HTML 표 행 → [(행 원문, [칸 텍스트])]."""
    return [(tr, [W._text(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)])
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S)]


def _is_plan(title: str) -> bool:
    return "시행계획" in title and "공고" in title


# ---------- 국시원 (기존 동작 그대로) ----------
class Kuksiwon:
    key, label, institution_name = "kuksiwon", "국시원", "한국보건의료인국가시험원"
    verify = True

    def list_notices(self, get):
        return W.parse_list(get(W.LIST_URL).decode("utf-8", "replace"))

    def attachments(self, notice, get):
        return W.parse_attachments(get(self.view_url(notice)).decode("utf-8", "replace"))

    def pick_main(self, atts):
        return W.pick_main(atts)

    def view_url(self, notice):
        return f"{W.BOARD}view.do?seq={notice['seq']}"

    def file_url(self, notice, att):
        return W.download_url(notice["seq"], att["file_seq"])

    def extract(self, tables, pages, main_name, notice):
        return W.extract_items(tables, main_name, W.notice_year(notice))


# ---------- 큐넷 국가전문자격 (gSite=L, gId = 국가전문자격 API seriesCd) ----------
QNET = "https://www.q-net.or.kr/man004.do"

# 세로로 쌓인 일정 칸(라벨 | 날짜)의 라벨 → (단계, 필드). 공백을 뺀 라벨에 이 문자열이 들어 있으면 해당.
# 필기 항목의 pass_announce 는 "1차 결과"(합격예정자 발표)다: 사용자가 필기 일정을 저장하면 그날 결과를 묻는다.
# 서류심사 뒤 "필기시험 최종합격자 발표"는 note 로 남긴다.
VERTICAL_LABELS = [
    ("필기시험원서접수", "필기", "reg_regular"), ("필기시험시행", "필기", "exam"),
    ("필기시험합격예정자발표", "필기", "pass_announce"), ("필기시험최종합격자발표", "필기", "note"),
    ("서류제출및심사", "필기", "note"),
    ("면접시험원서접수", "면접", "reg_regular"), ("면접시험시행", "면접", "exam"), ("최종합격자발표", "면접", "pass_announce"),
]
ADDITIONAL_NOTE = "환불로 생긴 자리 범위 내 선착순, 조기 마감 가능"


def extract_vertical(tables, pages, quals: list[str], round_: int | None, year: int, source_file: str):
    """'필기시험 원서접수' | '‘26. 6. 29. ～ 7. 3.' 처럼 라벨과 값이 위아래(또는 좌우) 한 쌍인 작은 표들 → 급수×단계 항목.
    라벨을 하나도 못 찾거나 시험일이 없으면 FormatError (값을 지어내지 않는다)."""
    cells: dict[tuple[str, str], tuple[str, int | None, str]] = {}  # (단계, 필드) → (원문 값, 쪽, 원문 라벨)
    notes: dict[str, list[str]] = {"필기": [], "면접": []}
    for page, grid in tables:
        flat = [c for row in grid for c in row if c]
        if len(flat) != 2:
            continue
        label, value = flat
        key = re.sub(r"\s+", "", label)
        # 더 긴 라벨부터 본다 ("최종합격자발표"가 "필기시험최종합격자발표"를 먼저 잡지 않게)
        for lab, phase, field in sorted(VERTICAL_LABELS, key=lambda x: -len(x[0])):
            if lab in key:
                if field == "note":
                    notes[phase].append(f"{label}: {value}(원문)")
                else:
                    cells.setdefault((phase, field), (value, page, label))
                break
    if not cells:
        raise W.FormatError("일정 칸(필기시험 원서접수·시행 등)을 찾지 못함. 이 공고는 형식이 달라 사람이 정리해야 함")
    text = re.sub(r"\s+", " ", " ".join(t for _, t in pages))
    m = re.search(r"빈자리\s*추가\s*접수.{0,120}?\(([^()]*~[^()]*)\)", text)  # 필기 빈자리 추가접수 기간 (본문 문장)
    items, originals = [], []
    for phase in ("필기", "면접"):
        got = {f: cells.get((phase, f)) for f in ("reg_regular", "exam", "pass_announce")}
        if not got["exam"]:
            continue
        exam, reg, pas = (W.parse_period(got[f][0], year) if got[f] else None for f in ("exam", "reg_regular", "pass_announce"))
        add = W.parse_period(m.group(1), year) if (m and phase == "필기") else None
        note = list(notes[phase])
        if add:
            note.insert(0, ADDITIONAL_NOTE)
        page = got["exam"][1]
        for q in quals:
            items.append({"qualification": q, "year": int(exam["start"][:4]), "round": round_, "phase": phase,
                          "phase_raw": phase, "reg_regular": reg, "reg_additional": add, "reg_period_unsplit": None,
                          "exam": exam, "pass_announce": pas, "note": "; ".join(note) or None,
                          "source_file": source_file, "source_page": page, "fee": None, "fee_raw": None})
            originals.append([f"{q} {phase}", *(got[f][0] if got[f] else "" for f in ("reg_regular", "exam", "pass_announce")), ""])
    if not items:
        raise W.FormatError("시험일(필기시험 시행·면접시험 시행) 칸을 찾지 못함")
    return items, originals


class QnetPro:
    """큐넷 국가전문자격 공지. 목록은 처음 HTML에 없고 man00401s01 XHR 로 따로 온다. 상세는 POST, 첨부는 GET."""
    label, institution_name = "큐넷", "한국산업인력공단"
    verify = True

    def __init__(self, gid: int, qualification: str, grades: list[str]):
        self.gid, self.qualification, self.grades = gid, qualification, grades
        self.key = f"qnet_L{gid}"

    def list_url(self, page: int = 1) -> str:
        return f"{QNET}?id=man00401s01&gSite=L&gId={self.gid}&page={page}&schText=&schType=A&notiType=10"

    def parse_list(self, page: str) -> list[dict]:
        out = []
        for tr, tds in _rows(page):
            m = re.search(r"goNext\('(\d+)'", tr)
            if not m or len(tds) < 4:
                continue
            title, posted = tds[1], tds[3].replace(".", "-")
            if _is_plan(title) and self.qualification in title and re.fullmatch(r"\d{4}-\d{2}-\d{2}", posted):
                out.append({"seq": m.group(1), "title": title, "posted": posted})
        return out

    def list_notices(self, get):
        return self.parse_list(get(self.list_url()).decode("utf-8", "replace"))

    def parse_attachments(self, page: str) -> list[dict]:
        return [{"file_seq": seq, "name": name, "path": path}
                for path, name, seq in re.findall(r"fileDownMan004\('([^']+)',\s*'([^']+)',\s*'(\d+)'\)", page)]

    def attachments(self, notice, get):
        body = {"page": "1", "BOARD_ID": "Q001", "ARTL_SEQ": notice["seq"], "schType": "A", "schText": "", "notiType": "10"}
        return self.parse_attachments(get(f"{QNET}?id=man00402&gSite=L&gId={self.gid}", data=body).decode("utf-8", "replace"))

    def pick_main(self, atts):
        """'시행계획 공고' 파일만 (자격검정요강·별첨 제외). HWP 먼저, 없으면 PDF."""
        main = [a for a in atts if re.search(r"시행계획\s*공고", a["name"]) and "요강" not in a["name"]]
        return W.rank_main(main)

    def view_url(self, notice):  # 상세는 POST 라 주소만으로는 열리지 않는다 → 목록 주소와 글번호를 같이 안내
        return f"https://www.q-net.or.kr/man004.do?id=man00401&gSite=L&gId={self.gid} (글번호 {notice['seq']})"

    def file_url(self, notice, att):
        path = att.get("path") or f"bbs/Q001/Q001_{att['file_seq']}"
        return (f"{QNET}?id=man00402s01&gSite=L&gId={self.gid}&fileCode=R001&BOARD_ID=Q001&ARTL_SEQ={notice['seq']}"
                f"&filePath={quote(path)}&fileName={quote(att['name'])}&fileSeq={att['file_seq']}&href=0")

    def extract(self, tables, pages, main_name, notice):
        rnd = re.search(r"제\s*(\d+)\s*회", notice["title"])
        quals = [f"{g} {self.qualification}" for g in self.grades] or [self.qualification]  # 큐넷 종목명 형식(1급 청소년지도사)과 같게: 다르면 같은 자격이 두 이름으로 잡힌다
        return extract_vertical(tables, pages, quals, int(rnd.group(1)) if rnd else None, W.notice_year(notice), main_name)


# ---------- 한국청소년활동진흥원 (2027년부터 청소년지도사 2급 검정 수행) ----------
KYWA = "https://www.kywa.or.kr"
KYWA_INTERMEDIATE = CERTS / "kywa_intermediate_sectigo_dv_r36.pem"


class Kywa:
    """공지사항 게시판(서버 HTML, EUC-KR). 서버가 중간 인증서를 빠뜨려 보내므로, certifi 묶음 + 동봉한 중간 인증서 하나로 만든
    묶음을 이 어댑터의 요청에서만 verify= 로 쓴다 (검증은 켠 상태, 전역 CA 설정에는 섞지 않는다). 자세한 건 app/certs/README.md"""
    key, label, institution_name = "kywa", "청소년활동진흥원", "한국청소년활동진흥원"
    qualification = "청소년지도사"

    @cached_property
    def verify(self) -> ssl.SSLContext:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
        ctx.load_verify_locations(cadata=KYWA_INTERMEDIATE.read_text(encoding="ascii"))
        return ctx

    def parse_list(self, page: str) -> list[dict]:
        out = []
        for tr, tds in _rows(page):
            m = re.search(r"notice_view\.jsp\?no=(\d+)", tr)
            if not m or len(tds) < 4:
                continue
            title = tds[1]
            posted = next((t for t in tds[2:] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t)), None)
            if _is_plan(title) and self.qualification in title and posted:
                out.append({"seq": m.group(1), "title": title, "posted": posted})
        return out

    def list_notices(self, get):
        return self.parse_list(get(f"{KYWA}/pressinfo/notice_list.jsp").decode("cp949", "replace"))

    def parse_attachments(self, page: str) -> list[dict]:
        return [{"file_seq": no, "name": W._text(name)} for no, name in re.findall(r'download\.jsp\?file_no=(\d+)"[^>]*>(.*?)</a>', page, re.S)]

    def attachments(self, notice, get):
        return self.parse_attachments(get(self.view_url(notice)).decode("cp949", "replace"))

    def pick_main(self, atts):
        main = [a for a in atts if "공고" in a["name"] and not re.search(r"별첨|붙임|요강", a["name"])]
        return W.rank_main(main)

    def view_url(self, notice):
        return f"{KYWA}/pressinfo/notice_view.jsp?no={notice['seq']}"

    def file_url(self, notice, att):
        return f"{KYWA}/inc/download.jsp?file_no={att['file_seq']}"

    def extract(self, tables, pages, main_name, notice):  # 2급 공고 형식이 아직 없다: 큐넷과 같은 세로 칸이면 읽고, 아니면 이슈
        rnd = re.search(r"제\s*(\d+)\s*회", notice["title"])
        return extract_vertical(tables, pages, [f"2급 {self.qualification}"], int(rnd.group(1)) if rnd else None,
                                W.notice_year(notice), main_name)


ADAPTERS = [Kuksiwon(), QnetPro(66, "청소년지도사", ["1급", "2급", "3급"]),
            QnetPro(67, "청소년상담사", ["1급", "2급", "3급"]), Kywa()]
BY_KEY = {a.key: a for a in ADAPTERS}
