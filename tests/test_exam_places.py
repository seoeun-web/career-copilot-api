"""/exam/places: 대한상공회의소 상시검정 시험장(실제 응답 fixture) + 카카오 좌표(가짜) → 가까운 3곳."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import korcham_places as KP
from app import main
from app import sources as src

REAL_KAKAO = KP._kakao
FIX = json.loads((Path(__file__).parent / "fixtures" / "korcham_places_202600AKK0.json").read_text(encoding="utf-8"))
OPTIONS = {tuple(k.split("|")): v for k, v in FIX["options"].items()}
# 테스트용 좌표 (경도, 위도): 장소 이름·주소 앞부분 → 좌표
XY = {"서강대학교": (126.9410, 37.5509), "부산역": (129.0414, 35.1151),
      "서울특별시 중구 세종대로 39": (126.9759, 37.5596), "인천광역시 부평구 경원대로 1382": (126.7244, 37.4905),
      "부산광역시 부산진구 황령대로 24": (129.0622, 35.1489)}


def fake_kakao(kind, query):
    q = {"서강대": "서강대학교"}.get(query, query)
    for k, (x, y) in XY.items():
        if q.startswith(k):
            return [{"place_name": k, "road_address_name": k, "address_name": k, "x": str(x), "y": str(y)}]
    if kind == "keyword" and query == "서강":
        return [{"place_name": "서강대학교", "x": "126.94", "y": "37.55"}]
    # 그 밖의 시험장 주소는 멀리(제주) 둔다
    if kind == "address" and query.split() and query.split()[0].endswith(("시", "도")):
        return [{"address_name": query, "x": "126.53", "y": "33.50"}]
    return []


@pytest.fixture
def c(monkeypatch):
    monkeypatch.setenv("SERVER_API_KEY", "k")
    monkeypatch.setenv("KAKAO_REST_API_KEY", "test")
    src._cache.clear()
    monkeypatch.setattr(KP, "exam_options", lambda: OPTIONS)
    monkeypatch.setattr(KP, "places", lambda code: FIX["places"])
    monkeypatch.setattr(KP, "_kakao", fake_kakao)
    return TestClient(main.app)


def get(c, **q):
    return c.get("/exam/places", params=q, headers={"X-API-Key": "k"}).json()


def test_sogang_computer_1st(c):
    d = get(c, near="서강대 근처", exam="컴활 1급")
    assert d["status"] == "ok" and d["query"]["matched"] == "컴퓨터활용능력" and len(d["places"]) == 3
    top = d["places"][0]
    assert top["name"] == "서울상공회의소(남대문)" and len(top["rooms"]) == 4 and 3 < top["distance_km"] < 4
    assert top["map_url"].startswith("https://map.kakao.com/link/map/")
    assert [p["distance_km"] for p in d["places"]] == sorted(p["distance_km"] for p in d["places"])
    assert "원서접수(https://license.korcham.net/ex/examInfo1.do)에서 확인" in d["notice"]
    assert d["source"].startswith("대한상공회의소 시험장정보조회") and d["fetched_at"]


def test_busan_station_word(c):
    d = get(c, near="부산역", exam="워드프로세서")
    assert d["status"] == "ok" and d["places"][0]["name"] == "부산상공회의소(범천동)"


def test_unknown_place_not_invented(c):
    d = get(c, near="서강 없는곳xyz", exam="컴활")
    assert d["status"] == "place_not_found" and d["places"] == [] and "서강대학교" in d["candidates"]


def test_exam_not_offered(c):
    d = get(c, near="서강대", exam="정보처리기사")
    assert d["status"] == "exam_not_found" and "컴퓨터활용능력" in d["reason"]


def test_missing_kakao_key_is_api_error(c, monkeypatch):
    monkeypatch.setenv("KAKAO_REST_API_KEY", "")
    monkeypatch.setattr(KP, "_kakao", REAL_KAKAO)
    d = get(c, near="서강대", exam="컴활")
    assert d["status"] == "api_error" and "KAKAO_REST_API_KEY" in d["reason"]


def test_separate_schema_only_has_places(c):
    s = c.get("/openapi-places.json").json()
    assert list(s["paths"]) == ["/exam/places"] and s["paths"]["/exam/places"]["get"]["operationId"] == "findExamPlaces"
    assert "/exam/places" not in c.get("/openapi.json").json()["paths"]


@pytest.mark.parametrize("room,building", [
    ("서울상공회의소(남대문) 제1시험장(B1)", "서울상공회의소(남대문)"),
    ("부산상공회의소(범천동) A 시험장", "부산상공회의소(범천동)"),
    ("부천상공회의소(신중동역 소재) 상설시험장(1시험장)", "부천상공회의소(신중동역 소재) 상설시험장(1시험장)"),
    ("광명상공회의소", "광명상공회의소"),
])
def test_building_name_not_cut(room, building):
    assert KP._building([room]) == building


def test_map_url_is_encoded(c):
    url = get(c, near="서강대", exam="컴활")["places"][0]["map_url"]
    assert url.startswith("https://map.kakao.com/link/map/%EC") and "(" not in url
