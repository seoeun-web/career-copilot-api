"""시행계획 공고 감시 — 기관별 어댑터(큐넷 국가전문자격·한국청소년활동진흥원)와 key_points·문의처 자동 추출.
실제 게시판 응답·공고문(2026년도 제34회 청소년지도사, 공고 제2026-078호)에서 뽑은 fixture 기반. 네트워크 없음."""
import json
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path

import certifi
import httpx
import pytest
from cryptography import x509

from app import announce_adapters as AD
from app import announce_watch as w

FX = Path(__file__).parent / "fixtures"
L66, L67, KYWA = AD.BY_KEY["qnet_L66"], AD.BY_KEY["qnet_L67"], AD.BY_KEY["kywa"]
NOTICE = {"source": "qnet_L66", "seq": "5263726", "title": "2026년도 제34회 청소년지도사 자격시험 시행계획 공고", "posted": "2026-05-22"}


def pages(kind="pdf"):
    return [(p["page"], p["text"]) for p in json.loads((FX / f"qnet_L66_notice_5263726_{kind}_text.json").read_text(encoding="utf-8"))]


def tables():
    return [(t["page"], t["grid"]) for t in json.loads((FX / "qnet_L66_notice_5263726_pdf_tables.json").read_text(encoding="utf-8"))]


# ---------- 목록 파싱·새 글만 고르기 ----------
def test_qnet_list_keeps_only_plan_notices_of_that_qualification():
    got = L66.parse_list((FX / "qnet_L66_notice_list.html").read_text(encoding="utf-8"))
    # 같은 목록의 '2027년도 청소년지도사 2급 자격검정 제도 변경 안내'·합격자 공고 등은 시행계획 공고가 아니라 뺀다
    assert got == [{"seq": "5263726", "title": NOTICE["title"], "posted": "2026-05-22"}]
    assert L67.parse_list((FX / "qnet_L66_notice_list.html").read_text(encoding="utf-8")) == []  # 청소년상담사 글이 아님
    assert "gId=66" in L66.list_url() and "id=man00401s01" in L66.list_url()


def test_kywa_list_parses_cp949_rows_and_finds_no_plan_yet():
    page = (FX / "kywa_notice_list_cp949.html").read_bytes().decode("cp949")
    assert KYWA.parse_list(page) == []  # 2026-12 현재 청소년지도사 시행계획 공고 없음 (2급 접수 '27년 2월말 예정)
    row = ('<tr><td>1</td><td><a href="../pressinfo/notice_view.jsp?no=40001">2027년도 청소년지도사 2급 자격검정 시행계획 공고</a></td>'
           '<td>(작성자)</td><td>2027-01-20</td><td>3</td></tr>')
    assert KYWA.parse_list(row) == [{"seq": "40001", "title": "2027년도 청소년지도사 2급 자격검정 시행계획 공고", "posted": "2027-01-20"}]


def test_scan_returns_only_unprocessed_per_institution(monkeypatch):
    class Fake:
        key, label, verify = "fake", "가짜", True

        def list_notices(self, get):
            return [{"seq": "1", "title": "a", "posted": "2026-01-01"}, {"seq": "2", "title": "b", "posted": "2026-01-02"}]

    monkeypatch.setattr(w, "load_processed", lambda key: {"1": "done"} if key == "fake" else {})
    new, cert_errors, errors = w.scan([Fake()])
    assert [n["seq"] for n in new] == ["2"] and new[0]["source"] == "fake" and cert_errors == errors == []


def test_processed_is_split_per_institution():
    assert w.processed_path("qnet_L66").name == "qnet_L66.json"
    assert "4015" in w.load_processed("kuksiwon")  # 기존 processed.json → processed/kuksiwon.json
    assert w.load_processed("kywa") == {}


# ---------- 첨부 ----------
def test_qnet_attachments_and_main_excludes_guide():
    atts = L66.parse_attachments((FX / "qnet_L66_notice_view_5263726.html").read_text(encoding="utf-8"))
    assert [a["file_seq"] for a in atts] == ["2257434", "2257435"]
    main = L66.pick_main(atts)
    assert [m["name"] for m in main] == ["1. 2026년도 제34회 청소년지도사 국가자격시험 시행계획 공고.pdf"]  # 자격검정요강.hwp 제외
    url = L66.file_url(NOTICE, main[0])
    assert "id=man00402s01" in url and "ARTL_SEQ=5263726" in url and "fileSeq=2257434" in url


def test_kywa_attachments():
    page = (FX / "kywa_notice_view_37037_cp949.html").read_bytes().decode("cp949")
    atts = KYWA.parse_attachments(page)
    assert [a["file_seq"] for a in atts] == ["88160", "88161", "88162", "88163"]
    assert [a["name"] for a in KYWA.pick_main(atts)] == ["2026년 제4차 개방형 직위 채용 공고문.hwp"]  # (붙임) 제외
    assert KYWA.file_url({"seq": "37037"}, atts[0]) == "https://www.kywa.or.kr/inc/download.jsp?file_no=88160"


# ---------- 일정 추출 (PDF 세로 칸) ----------
def test_vertical_schedule_per_grade_and_phase():
    items, orig = L66.extract(tables(), pages(), "공고.pdf", NOTICE)
    w.sanity_check(items, NOTICE["posted"])
    assert [(i["qualification"], i["phase"]) for i in items] == [
        (f"{g} 청소년지도사", ph) for ph in ("필기", "면접") for g in ("1급", "2급", "3급")]  # 큐넷 종목명 형식
    pil = items[0]
    assert pil["round"] == 34 and pil["source_page"] == 3 and pil["fee"] is None  # 검정 수수료 금액은 원문에 없음
    assert pil["reg_regular"] == {"start": "2026-06-29", "end": "2026-07-03"}
    assert pil["reg_additional"] == {"start": "2026-08-13", "end": "2026-08-14"}  # 본문 '빈자리 추가접수' 문장
    assert pil["exam"] == {"start": "2026-08-22", "end": "2026-08-22"}
    assert pil["pass_announce"] == {"start": "2026-10-07", "end": "2026-10-07"}  # 필기 = 1차 결과(합격예정자 발표)
    assert "선착순" in pil["note"] and "필기시험 최종합격 자발표: 11. 4.(원문)" in pil["note"]
    face = items[3]
    assert face["exam"] == {"start": "2026-12-07", "end": "2026-12-12"} and face["pass_announce"]["start"] == "2026-12-30"
    assert face["reg_additional"] is None and orig[0][1] == "‘26. 6. 29. ～ 7. 3."


def test_parse_period_short_year_fullwidth_tilde_and_time():
    assert w.parse_period("‘26. 6. 29.(월) 09:00 ～ 7. 3.(금) 18:00", 2026) == {"start": "2026-06-29", "end": "2026-07-03"}
    assert w.parse_period("11. 16 ∼ 11. 20.", 2026) == {"start": "2026-11-16", "end": "2026-11-20"}


def test_unreadable_layout_becomes_issue_not_guess():
    with pytest.raises(w.FormatError, match="일정 칸"):
        L67.extract([(1, [["구분", "원서접수", "시험일자"], ["제1차", "섞인 글자", "섞인 글자"]])], [(1, "")], "a.pdf",
                    {"title": "2026년도 제25회 청소년상담사 자격시험 시행계획 공고", "posted": "2026-06-12"})


# ---------- key_points: 원문 그대로 + 원문 일치 검사 ----------
CHANGE_2027 = ["○ 청소년지도사 2급 필기 및 면접시험 폐지 → 서류심사로 대체",
               "- 2급 취득에 필요한 검정과목에 「청소년기관 현장실습」 추가(총 9개 과목 이수 필수)",
               "○ 청소년지도사 1급 필기시험 주관식 폐지", "○ 청소년지도사 3급 자격 폐지"]


@pytest.mark.parametrize("kind", ["pdf", "hwp"])
def test_key_points_are_verbatim_and_include_2027_change(kind):
    pg = pages(kind)
    points, shown = w.extract_key_points(pg)
    texts = [k["text"] for k in points]
    for k in points:
        assert w.verbatim(k["text"], pg), k["text"]  # 추출 문장이 원문에 글자 그대로 있다
        assert k["extracted_by"] == "auto" and k["applies_to"] is None
    if kind == "pdf":
        assert all(t in texts for t in CHANGE_2027)
        k = next(k for k in points if k["text"] == CHANGE_2027[0])
        assert k["source"].startswith("공고 제2026-078호 p.1 <「청소년기본법 시행령 및 시행규칙」 변경사항 안내")
        assert len(shown) == len(points)
    else:  # 자격검정요강(HWP)은 쪽·공고 번호가 없다 → 만들지 않고 '확인 안 됨'
        assert "○ 청소년지도사 3급 자격 폐지" in texts and points[0]["source"].startswith("공고 번호 확인 안 됨")


def test_verbatim_rejects_altered_text():
    pg = pages()
    assert w.verbatim("○ 청소년지도사 3급 자격 폐지", pg)
    assert not w.verbatim("○ 청소년지도사 3급 자격이 폐지됩니다", pg)  # 요약·말 바꿈은 통과 못 함
    assert w.announcement_no([(1, "공고 제2026 – 099호")]) == "공고 제2026-099호"


# ---------- 문의처: 기관 대표 번호만, 개인 연락처는 빼고 알림 ----------
def test_contacts_institution_numbers_only():
    contacts, dropped = w.extract_contacts(pages())
    got = {(c["name"], c["phone"]) for c in contacts}
    assert ("고객센터", "1644-8000") in got and ("서울지역본부 전문자격시험부", "02-2137-0559") in got
    assert ("한국청소년활동진흥원", "041-620-7745") in got and dropped == []
    c = next(c for c in contacts if c["phone"] == "1644-8000")
    assert c["purpose"] == "일반적인 사항 안내" and c["source"] == "공고 제2026-078호 p.3" and c["extracted_by"] == "auto"
    contacts, dropped = w.extract_contacts([(2, "담당 주무관 010-1234-5678\n문의 : abc@example.com\n※ 고객센터 : 1644-8000")])
    assert [c["phone"] for c in contacts] == ["1644-8000"] and len(dropped) == 2


def test_pr_body_shows_original_and_extracted_side_by_side():
    items, orig = L66.extract(tables(), pages(), "공고.pdf", NOTICE)
    points, shown = w.extract_key_points(pages())
    contacts, dropped = w.extract_contacts(pages())
    body = w.pr_body(NOTICE, {"file_seq": "2257434", "name": "공고.pdf"}, items, orig, [], [], shown, contacts, ["담당 010-0000-0000"], L66)
    assert "| 원문 (줄바꿈 그대로) | → key_points.text | source |" in body
    assert "| ○ 청소년지도사 3급 자격 폐지 | ○ 청소년지도사 3급 자격 폐지 |" in body
    assert "기관: 한국산업인력공단" in body and "fileSeq=2257434" in body and "병합 전에는 서버(운영 데이터)에 반영되지 않습니다" in body
    assert "개인 휴대폰·개인 이메일로 보여 넣지 않은 칸" in body and "02-2137-0559" in body


# ---------- KYWA 중간 인증서 ----------
def _intermediate():
    return x509.load_pem_x509_certificate(AD.KYWA_INTERMEDIATE.read_bytes())


def test_kywa_intermediate_is_not_root_and_chains_to_certifi_root():
    pem = AD.KYWA_INTERMEDIATE.read_text(encoding="ascii")
    assert pem.count("BEGIN CERTIFICATE") == 1 and "PRIVATE KEY" not in pem  # 공개 인증서 한 장만
    cert = _intermediate()
    assert cert.subject != cert.issuer  # 자체 서명(루트)이 아니다
    assert cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    roots = [r for r in x509.load_pem_x509_certificates(Path(certifi.where()).read_bytes()) if r.subject == cert.issuer]
    assert roots, "certifi 에 발급자 루트가 없음"
    cert.verify_directly_issued_by(roots[0])  # 루트가 이 중간 인증서에 직접 서명했는지 (아니면 예외)


def test_kywa_intermediate_expires_more_than_30_days_from_now():
    left = _intermediate().not_valid_after_utc - datetime.now(timezone.utc)
    assert left > timedelta(days=30), f"KYWA 중간 인증서 만료 {left.days}일 전: 인증서 갱신 필요 (app/certs/README.md)"


def test_kywa_bundle_used_only_by_kywa():
    assert isinstance(KYWA.verify, ssl.SSLContext) and KYWA.verify.verify_mode == ssl.CERT_REQUIRED
    assert all(a.verify is True for a in AD.ADAPTERS if a is not KYWA)  # 다른 출처는 기본 검증 그대로
    assert ssl.get_default_verify_paths().cafile != str(AD.KYWA_INTERMEDIATE)  # 전역 설정은 건드리지 않음


def test_certificate_failure_reports_renewal_needed(monkeypatch):
    def boom(url, **k):
        if "kywa" in url:
            raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate")
        raise httpx.ConnectError("timed out")
    monkeypatch.setattr(httpx, "get", boom)
    new, cert_errors, errors = w.scan([KYWA, L66])  # KYWA 인증서가 깨져도 큐넷은 계속 본다 (여기선 큐넷도 접속 실패)
    assert new == [] and len(cert_errors) == 1 and "인증서 갱신 필요" in cert_errors[0] and "www.kywa.or.kr" in cert_errors[0]
    assert len(errors) == 1 and errors[0].startswith("[qnet_L66] ConnectError")


def test_key_points_change_heading_with_effective_date():
    # 변경 안내 제목 줄의 시행일은 본문 단락에 없어서, 제목 줄 자체를 key_point로 넣는다 (공고 제2026-078호 p.1 모양)
    from app.announce_watch import extract_key_points
    text = ("공고 제2026-078호\n<「청소년기본법 시행령 및 시행규칙」 변경사항 안내(‘27. 1. 1. 시행)>\n"
            "○ 청소년지도사 2급 필기 및 면접시험 폐지 → 서류심사로 대체\n<응시 안내>\n○ 신분증을 지참해야 함\n")
    pts, _ = extract_key_points([(1, text)])
    texts = [p["text"] for p in pts]
    assert texts[0] == "<「청소년기본법 시행령 및 시행규칙」 변경사항 안내(‘27. 1. 1. 시행)>"
    assert "○ 청소년지도사 2급 필기 및 면접시험 폐지 → 서류심사로 대체" in texts
    assert "<응시 안내>" not in texts  # 날짜 없는 제목 줄은 넣지 않음
    assert pts[1]["source"].endswith("시행)>")  # 제목을 40자에서 자르지 않음
