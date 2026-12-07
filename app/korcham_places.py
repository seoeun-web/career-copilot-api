"""대한상공회의소 상시검정 시험장 + 카카오 로컬 좌표로 '○○ 근처 시험장'.

시험장 목록: 시험장정보조회(상시검정) 화면이 지역을 고르면 부르는 내부 요청 /ex/ajaxDailyExamSangwiList.do
(로그인·캡차 없음, EUC-KR JSON). 종목 코드(jmcdKey)는 화면의 종목 선택 목록에서 읽는다 (연도가 바뀌면 코드도 바뀜).
남은 자리 표(/ex/ajaxDailyExamPlaceConfTalbe.do)는 reCAPTCHA라 쓰지 않는다 → 원서접수에서 확인하라고 안내.
좌표: 카카오 로컬 API (env KAKAO_REST_API_KEY). 키는 헤더에만 싣고 로그·응답에 남기지 않는다."""
from __future__ import annotations

import json
import math
import os
import re
from urllib.parse import quote

import httpx

from app import sources as src

BASE = "https://license.korcham.net"
PAGE_URL = f"{BASE}/ex/dailyExamPlaceConf.do"
LIST_URL = f"{BASE}/ex/ajaxDailyExamSangwiList.do"
APPLY_URL = f"{BASE}/ex/examInfo1.do"
AREAS = {"01": "특별광역시", "02": "경기도", "03": "강원특별자치도", "04": "충청북도", "05": "충청남도",
         "06": "전북특별자치도", "07": "전남광주통합특별시", "08": "경상북도", "09": "경상남도", "10": "제주도"}
KAKAO = "https://dapi.kakao.com/v2/local/search"
UA = {"User-Agent": "Mozilla/5.0 (career-copilot)"}
ABBR = {"컴활": "컴퓨터활용능력", "워드": "워드프로세서", "전산회계": "전산회계운용사", "한자": "상공회의소 한자"}


class PlaceError(Exception):
    pass


def kakao_key() -> str:
    return os.environ.get("KAKAO_REST_API_KEY", "")


def _post(url: str, data: dict) -> dict:
    try:
        r = httpx.post(url, data=data, headers=UA, timeout=10)
        r.raise_for_status()
        return json.loads(r.content.decode("cp949", "replace"))
    except (httpx.HTTPError, ValueError) as e:
        raise PlaceError(f"대한상공회의소 시험장 조회 실패 ({type(e).__name__})")


def exam_options() -> dict[tuple[str, str], str]:
    """{(종목명, 필기|실기): jmcdKey} — 화면의 종목 선택 목록. 하루 캐시."""
    def load():
        try:
            r = httpx.get(PAGE_URL, headers=UA, timeout=10)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise PlaceError(f"대한상공회의소 시험장정보조회 화면을 못 읽음 ({type(e).__name__})")
        html = r.content.decode("cp949", "replace")
        out = {}
        for key, label in re.findall(r'<option value="(\d{6}[A-Z]{3}\d)">\s*([^<]+?)\s*</option>', html):
            name, _, phase = label.rpartition(" - ")
            out.setdefault((name.strip(), phase.strip()), key)  # '비서 워드프로세서 - 실기'처럼 같은 코드가 두 번 나와도 첫 이름
        if not out:
            raise PlaceError("시험장정보조회 화면에서 종목 목록을 찾지 못함 (화면 구조 변경 가능)")
        return out
    return src.cached(("korcham_options",), src._end_of_day, load)


def resolve_exam(name: str, phase: str) -> tuple[str, str] | None:
    """'컴활 1급' → ('컴퓨터활용능력', jmcdKey). 급수는 시험장 목록에 영향이 없어 무시."""
    key = re.sub(r"\s+|[1-9]\s*급|단일등급", "", name or "")
    key = next((v for k, v in ABBR.items() if key == k), key)
    for (n, ph), code in exam_options().items():
        if re.sub(r"\s+", "", n) == re.sub(r"\s+", "", key) and ph == phase:
            return n, code
    return None


def places(jmcd_key: str) -> list[dict]:
    """전국 시험장 [{name, address, phone, memo, area, place_code}] — 지역 10곳을 모두 부른다. 하루 캐시."""
    def load():
        out = []
        for code, area in AREAS.items():
            for p in _post(LIST_URL, {"areaCode": code, "jmcdKey": jmcd_key, "elevel": "1"}).get("snagwiList") or []:
                out.append({"name": p.get("placeName", "").strip(), "address": p.get("address", "").strip(),
                            "phone": p.get("phone") or None, "memo": p.get("memo") or None, "area": area,
                            "place_code": p.get("placeCode")})
        return out
    return src.cached(("korcham_places", jmcd_key), src._end_of_day, load)


def _kakao(kind: str, query: str) -> list[dict]:
    if not kakao_key():
        raise PlaceError("KAKAO_REST_API_KEY 미설정")
    try:
        r = httpx.get(f"{KAKAO}/{kind}.json", params={"query": query, "size": 5},
                      headers={"Authorization": f"KakaoAK {kakao_key()}"}, timeout=10)
    except httpx.HTTPError as e:
        raise PlaceError(f"카카오 로컬 API 연결 실패 ({type(e).__name__})")
    if r.status_code in (401, 403):
        try:  # 카카오 오류 문구(예: 앱에 카카오맵 사용 설정이 꺼져 있음). 키는 들어 있지 않다
            msg = str(r.json().get("message") or "")[:120]
        except ValueError:
            msg = ""
        raise PlaceError(f"카카오 로컬 API 인증 오류 (HTTP {r.status_code}{': ' + msg if msg else ''})")
    if r.status_code != 200:
        raise PlaceError(f"카카오 로컬 API 오류 (HTTP {r.status_code})")
    return r.json().get("documents") or []


def geocode_place(query: str) -> tuple[dict | None, list[str]]:
    """사용자가 말한 장소 → ({name, address, x, y}, []) 또는 (None, 후보 이름들)."""
    q = re.sub(r"\s*(근처|부근|주변|인근|가까운 곳)\s*$", "", query.strip())
    docs = _kakao("keyword", q) if q else []
    if docs:
        d = docs[0]
        return {"name": d["place_name"], "address": d.get("road_address_name") or d.get("address_name"),
                "x": float(d["x"]), "y": float(d["y"])}, []
    docs = _kakao("address", q) if q else []
    if docs:
        d = docs[0]
        return {"name": q, "address": d.get("address_name"), "x": float(d["x"]), "y": float(d["y"])}, []
    cands = []  # 단어별로 다시 찾아 비슷한 장소 이름만 후보로 (좌표는 지어내지 않음)
    for w in [w for w in q.split() if len(w) >= 2][:3]:
        cands += [d["place_name"] for d in _kakao("keyword", w)[:3]]
    return None, list(dict.fromkeys(cands))[:5]


def geocode_address(address: str) -> tuple[float, float] | None:
    """시험장 주소 → (x, y). 괄호·층수를 떼고 주소 검색. 하루 캐시."""
    def load():
        addr = re.sub(r"^\s*\(우:?\s*\d+\)\s*", "", address)  # 앞에 붙은 우편번호
        base = re.split(r"\s*\(|\s+\d+층|\s+지하", addr)[0].strip() or addr.strip()
        if not base:
            return None
        docs = _kakao("address", base) or _kakao("keyword", base)
        return (float(docs[0]["x"]), float(docs[0]["y"])) if docs else None
    return src.cached(("kakao_addr", address), src._end_of_day, load)


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """두 (경도, 위도) 사이 직선 거리(km, 하버사인)."""
    (x1, y1), (x2, y2) = a, b
    p1, p2 = math.radians(y1), math.radians(y2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(x2 - x1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def _building(rooms: list[str]) -> str:
    """시험실 이름에서 건물 이름: 끝의 '제1시험장(B1)'·'A 시험장' 같은 시험실 표기만 뗀다. 괄호가 깨지면 원래 이름."""
    name = re.sub(r"\s+(제?\d+시험장|[A-Z] ?시험장)(\([^)]*\))?\s*$", "", rooms[0]).strip()
    return name if name and name.count("(") == name.count(")") else rooms[0]


def nearest(origin: dict, items: list[dict], n: int = 3) -> list[dict]:
    """같은 주소(같은 건물)의 시험실은 한 곳으로 묶고 가까운 순 n곳."""
    groups: dict[str, dict] = {}
    for p in items:
        g = groups.setdefault(p["address"], {"address": p["address"], "rooms": [], "phone": p["phone"], "memo": p["memo"]})
        g["rooms"].append(p["name"])
    out = []
    for g in groups.values():
        xy = geocode_address(g["address"])
        if xy is None:
            continue
        name = _building(g["rooms"])
        out.append({"name": name, "rooms": g["rooms"], "address": g["address"], "phone": g["phone"], "memo": g["memo"],
                    "distance_km": round(km((origin["x"], origin["y"]), xy), 1),
                    "map_url": f"https://map.kakao.com/link/map/{quote(name)},{xy[1]},{xy[0]}"})
    return sorted(out, key=lambda r: r["distance_km"])[:n]
