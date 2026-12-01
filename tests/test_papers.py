"""논문·자료 칸 /home/papers: OpenAlex 실제 응답 fixture로 (네트워크 없음)."""
import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import papers as P
from app import users
from app.main import app

FIX = json.loads((Path(__file__).parent / "fixtures" / "openalex_play_therapy.json").read_text(encoding="utf-8"))
A = users.User("uid-a", "a@example.invalid", "tok")
H = {"Authorization": "Bearer tok"}
c = TestClient(app)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    P._cache.clear()
    monkeypatch.setattr(users, "verify_token", lambda t: A)
    sent = []

    def fake_get(url, params=None, timeout=None, headers=None):
        sent.append(params)
        return httpx.Response(200, json=FIX, request=httpx.Request("GET", url))
    monkeypatch.setattr(P.httpx, "get", fake_get)
    return sent


def test_items_from_openalex(env):
    items = P.search("놀이치료", today=date(2026, 12, 1))
    assert env[0]["filter"] == "from_publication_date:2021-01-01" and env[0]["per_page"] == 6 and env[0]["search"] == "놀이치료"
    first = items[0]
    assert first["title"].startswith("경증치매 노인 놀이치료") and first["year"] == 2025
    assert first["url"] == "https://doi.org/10.20512/kjace.2025.9.30.22" and first["venue"]
    assert first["summary"] and len(first["summary"]) <= P.SUMMARY_MAX
    no_doi = next(i for i in items if "kyobobook" in (i["url"] or ""))  # DOI가 없으면 출판사 페이지
    assert no_doi["summary"] is None  # 초록이 없으면 만들지 않음
    P.search("놀이치료")
    assert len(env) == 1  # 1시간 캐시


def test_endpoint_uses_news_keyword_and_survives_errors(monkeypatch):
    from app import main as M
    monkeypatch.setattr(M, "_news_keyword", lambda u, kw: kw or "놀이치료")
    r = c.get("/home/papers", headers=H).json()
    assert r["keyword"] == "놀이치료" and r["source"] == "OpenAlex" and len(r["items"]) == 6
    monkeypatch.setattr(P, "search", lambda kw: (_ for _ in ()).throw(P.ApiError("timeout", "x")))
    r = c.get("/home/papers", headers=H, params={"keyword": "x"}).json()
    assert r["items"] == [] and "불러오지 못했어요" in r["reason"]


def test_abstract_first_sentence():
    assert P._abstract_first({"첫": [0], "문장.": [1], "둘째": [2]}) == "첫 문장."
    assert P._abstract_first(None) is None
