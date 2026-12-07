"""3등급 공고문 정리본: 저장된 JSON(data/announcements/)이 서버에서 어떻게 나오는지. 외부 호출 없음."""
import pytest
from fastapi.testclient import TestClient

from app import schedule as S
from app import sources as src
from app.main import app

H = {"X-API-Key": "k"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SERVER_API_KEY", "k")
    monkeypatch.setattr(src, "kuksiwon_rows", lambda: [])  # 공고문만 보도록 odcloud는 비움
    return TestClient(app)


def test_saved_announcements_load():
    docs = {d["file"]: d for d in src.announcements() if d["file"].startswith("kuksiwon_")}  # 국시원 정리본만 (큐넷 공고는 아래)
    assert set(docs) == {"kuksiwon_2026_n3977.json", "kuksiwon_2026_n3974.json"}  # processed/*.json은 정리본이 아니라 무시
    items = [i for d in docs.values() for i in S.from_announcement(d)]
    assert len(items) == 32 and all(i["source_page"] in (None, 4) for i in items)
    assert all(isinstance(i["fee"], int) and i["fee_raw"].endswith("원") for i in items)
    for d in docs.values():  # key_point·문의처마다 출처(공고 번호)가 있다
        assert all(k["source"].startswith("공고 제2026-") for k in d["notices"]["key_points"] + d["notices"]["contacts"])
    phones = {(c["name"], c["phone"]) for d in docs.values() for c in d["notices"]["contacts"]}
    assert phones == {("고객상담센터", "1544-4244"), ("대한보건의료정보관리사협회", "02-424-8514")}  # 공개 대표 연락처만


def test_notices_scoped_by_qualification_and_phase():
    doc = {"data_as_of": "2026-07-21", "notices": {
        "key_points": [{"text": "공통", "source": "s1", "applies_to": None, "phase": None},
                       {"text": "선택제", "source": "s2", "applies_to": ["간호사", "치과위생사"], "phase": "필기"},
                       {"text": "실기 준비물", "source": "s3", "applies_to": ["치과위생사"], "phase": "실기"}],
        "attachments": [{"title": "실기 유의사항", "file_name": "a.hwp", "url": "u", "applies_to": ["치과위생사"], "phase": "실기"}],
        "contacts": [{"name": "고객상담센터", "purpose": "기타", "phone": "1544-0000", "source": "s4", "applies_to": None},
                     {"name": "협회", "purpose": "책자", "phone": "02-000-0000", "source": "s5", "applies_to": ["간호사"]}]},
        "items": [{"qualification": "간호사", "phase": None, "fee": 90000, "fee_raw": "90,000원"},
                  {"qualification": "치과위생사", "phase": "필기"}, {"qualification": "치과위생사", "phase": "실기"}]}
    nurse, dh_written, dh_prac = S.from_announcement(doc)
    texts = lambda i: [k["text"] for k in i["notices"]["key_points"]]
    assert texts(nurse) == ["공통", "선택제"] and nurse["fee"] == 90000  # 단계가 하나뿐인 직종은 필기 항목에도 해당
    assert texts(dh_written) == ["공통", "선택제"] and dh_written["notices"]["attachments"] == []
    assert [c["name"] for c in nurse["notices"]["contacts"]] == ["고객상담센터", "협회"]
    assert dh_prac["notices"]["contacts"] == [{"name": "고객상담센터", "purpose": "기타", "phone": "1544-0000", "source": "s4"}]
    assert texts(dh_prac) == ["공통", "실기 준비물"] and dh_prac["notices"]["attachments"][0] == {"title": "실기 유의사항", "file_name": "a.hwp", "url": "u"}
    assert S.from_announcement({"data_as_of": "x", "items": [{"qualification": "a"}]})[0]["notices"] is None


def test_fee_always_included_and_details_control_notices(client):
    q = {"name": "간호사", "year": 2027}
    body = client.get("/exam/schedule", params={**q, "ask_cost": "true"}, headers=H).json()
    plain = body["items"][0]
    assert "notices" not in plain and plain["exam"]["start"] == "2027-01-22" and plain["round"] == 67
    assert (plain["fee"], plain["fee_raw"]) == (90000, "90,000원")  # 일정만 물어도 응시료는 함께
    assert "자격증 발급 수수료" in body["next_action"] and "응시료 국시원" not in body["next_action"]  # 응시료는 있으니 부대비용만 검색
    full = client.get("/exam/schedule", params={**q, "include_details": "true"}, headers=H).json()["items"][0]
    assert (full["fee"], full["fee_raw"]) == (90000, "90,000원")
    texts = [k["text"] for k in full["notices"]["key_points"]]
    assert "신분증을 지참하지 않은 자는 시험에 응시할 수 없습니다." in texts
    assert any(t.startswith("1교시 응시자 입장 완료시간 08:30") for t in texts) and any("도시락" in t for t in texts)
    assert [a["title"][:3] for a in full["notices"]["attachments"]] == ["별첨1", "별첨3", "별첨4"]  # 실기 유의사항(별첨2)은 간호사 아님
    assert [(c["name"], c["phone"]) for c in full["notices"]["contacts"]] == [("고객상담센터", "1544-4244")] * 2  # 협회 번호는 보건의료정보관리사만
    p = client.get("/openapi.json").json()["paths"]["/exam/schedule"]["get"]["parameters"]
    assert "fee(응시수수료)·fee_raw는 항상" in next(x for x in p if x["name"] == "include_details")["description"]


def test_phase_scoped_details_for_dental_hygienist(client):
    items = client.get("/exam/schedule", params={"name": "치과위생사", "year": 2026, "include_details": "true"}, headers=H).json()["items"]
    prac = next(i for i in items if i["phase"] == "실기")
    writ = next(i for i in items if i["phase"] == "필기")
    assert any("라텍스장갑" in k["text"] for k in prac["notices"]["key_points"])
    assert not any("시험장 선택제" in k["text"] for k in writ["notices"]["key_points"])  # 원문: 치과위생사 제외
    assert "응시수수료는 실기·필기 공통" in prac["note"] and prac["fee"] == writ["fee"] == 140000


def test_qnet_announcement_names_match_qualification_list(client, monkeypatch):
    """큐넷 공고 정리본의 자격명은 종목 목록 형식(1급 청소년지도사)이어야 한다. 다르면 같은 자격이 두 이름으로 잡혀
    '청소년지도사' 조회가 후보 6개(한도 5)로 no_result가 된다."""
    docs = {d["file"]: d for d in src.announcements()}
    names = {q["jmfldnm"] for q in src.qualifications()}
    assert {i["qualification"] for i in docs["qnet_L66_2026_n5263726.json"]["items"]} <= names
    monkeypatch.setattr(src, "pro_rows", lambda series_cd: [])  # 큐넷 API 없이 공고 정리본만
    body = client.get("/exam/schedule", params={"name": "청소년지도사", "year": 2026, "include_details": "true"}, headers=H).json()
    assert body["status"] == "ok" and len(body["query"]["matched"]) == 3, body["reason"]
    texts = {k["text"] for i in body["items"] for k in i["notices"]["key_points"]}
    assert "○ 청소년지도사 2급 필기 및 면접시험 폐지 → 서류심사로 대체" in texts  # 2027 제도 변경 문장이 원문 그대로
