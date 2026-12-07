"""큐넷 국가전문자격 공지 목록 주소(notice_board_url): config/notice_boards.json 매핑만 쓰고, 해당 없으면 필드가 없다."""
import json

import pytest
from fastapi.testclient import TestClient

from app import main
from app.main import ExamResponse, app

H = {"X-API-Key": "test-key"}
QUALS = json.loads((main.ROOT / "config" / "qualifications.json").read_text(encoding="utf-8"))
BOARD = "https://www.q-net.or.kr/man004.do?id=man00401&gSite=L&gId="


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(main.src, "qualifications", lambda: QUALS)


def test_mapping_comes_from_config_and_matches_qualification_list():
    assert main.NOTICE_BOARDS == {"66": "청소년지도사", "67": "청소년상담사"}
    names = {q["seriescd"]: q["seriesnm"] for q in QUALS}
    assert all(names[k] == v for k, v in main.NOTICE_BOARDS.items())  # 설정의 계열명이 종목 목록과 어긋나지 않게


def test_url_for_pro_series_only():
    assert main.notice_board_url(["2급 청소년지도사"]) == BOARD + "66"
    assert main.notice_board_url(["1급 청소년지도사", "2급 청소년지도사", "3급 청소년지도사"]) == BOARD + "66"  # 계열당 한 번
    assert main.notice_board_url(["2급 청소년지도사", "1급 청소년상담사"]) == BOARD + "66 / " + BOARD + "67"
    assert main.notice_board_url(["세무사"]) is None  # 국가전문자격이어도 설정에 없는 계열
    assert main.notice_board_url(["정보처리기사", "간호사"]) is None
    assert main.notice_board_url([]) is None


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SERVER_API_KEY", "test-key")
    return TestClient(app)


def _fake(matched, status="ok"):
    return lambda name, year, *a: ExamResponse(status=status, reason="x", query={"name": name, "matched": matched}, fetched_at="t")


def test_endpoint_adds_field_even_without_schedule(client, monkeypatch):
    # 2027년 일정이 아직 없어도(no_result) 공지 목록 주소는 준다 — 제도 변경 공지는 일정보다 먼저 올라온다
    monkeypatch.setattr(main, "_exam_schedule", _fake(["1급 청소년지도사", "2급 청소년지도사"], "no_result"))
    d = client.get("/exam/schedule", params={"name": "청소년지도사", "year": 2027}, headers=H).json()
    assert d["notice_board_url"] == BOARD + "66"


def test_endpoint_omits_field_for_other_sources(client, monkeypatch):
    monkeypatch.setattr(main, "_exam_schedule", _fake(["정보처리기사"], "no_result"))
    d = client.get("/exam/schedule", params={"name": "정보처리기사"}, headers=H).json()
    assert "notice_board_url" not in d
