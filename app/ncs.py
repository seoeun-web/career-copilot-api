"""NCS(국가직무능력표준) 조회: 공공데이터포털 한국산업인력공단_국가직무능력표준 정보 (B490007/ncsInfo).
직무명으로 분류표(세분류=직무)를 찾고, 직무 정의·능력단위(·능력단위요소)를 돌려준다."""
import re
import time

from app import sources as src

BASE = "https://apis.data.go.kr/B490007/ncsInfo"
SOURCE = "한국산업인력공단 국가직무능력표준 정보 (공공데이터포털)"
PAGE = "https://www.ncs.go.kr/unity/th03/ncsSearchMain.do"
TTL_S = 24 * 3600
_cache: dict[str, tuple[float, object]] = {}


def _call(op: str, **params) -> list[dict]:
    """한 오퍼레이션 호출. 없는 코드(002)는 빈 목록, 그 밖의 오류 코드는 ApiError."""
    r = src._get(f"{BASE}/{op}", {"returnType": "json", "pageNo": 1, "numOfRows": 1000, **params})
    try:
        d = r.json()
    except ValueError:
        raise src.ApiError("bad_response", "JSON이 아님")
    code = str((d.get("dataInfo") or {}).get("code", ""))
    if code not in ("000", "002"):
        raise src.ApiError("auth" if code in ("030", "031", "032") else "server", f"code {code} {d['dataInfo'].get('message', '')}")
    return d.get("data") or []


def _cached(key: str, fn):
    hit = _cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    val = fn()
    _cache[key] = (time.time() + TTL_S, val)
    return val


NCS_ABBR = {"소프트웨어": "sw", "하드웨어": "hw", "네트워크": "nw"}  # NCS 직무명은 줄임말(응용SW엔지니어링)로 적는다


def _norm(s: str) -> str:
    s = re.sub(r"[\s·・ㆍ,()\-]", "", s or "").lower()
    for full, ab in NCS_ABBR.items():
        s = s.replace(full, ab)
    return s


def classification() -> list[dict]:
    """세분류(직무) 전체, 약 1,100개. {duty_cd, name, path}"""
    def load():
        return [{"duty_cd": r["ncsLclasCd"] + r["ncsMclasCd"] + r["ncsSclasCd"] + r["ncsSubdCd"], "name": r["ncsSubdCdNm"],
                 "path": " > ".join([r["ncsLclasCdNm"], r["ncsMclasCdNm"], r["ncsSclasCdNm"], r["ncsSubdCdNm"]])}
                for r in _call("ncsCdInfo", numOfRows=2000)]
    return _cached("cd", load)


def find_duties(name: str) -> list[dict]:
    """직무명과 정확히 같으면 그것만, 아니면 이름·분류 경로에 들어 있는 직무들."""
    q = _norm(name)
    rows = classification()
    exact = [r for r in rows if _norm(r["name"]) == q]
    return exact or [r for r in rows if q in _norm(r["name"])] or [r for r in rows if q in _norm(r["path"])]


def duty_detail(duty_cd: str, with_elements: bool = False) -> dict | None:
    def load():
        info = _call("ncsDutyInfo", dutyCd=duty_cd)
        if not info:
            return None
        units = [{"code": u["compUnitCd"], "name": re.sub(r"^\d+\.", "", u["compUnitName"]).strip(),
                  "level": u.get("compUnitLevel"), "definition": u.get("compUnitDef")}
                 for u in sorted(_call("ncsCompeUnitInfo", dutyCd=duty_cd), key=lambda u: u["compUnitCd"])]
        return {"duty_cd": duty_cd, "name": info[0]["dutyNm"], "definition": info[0].get("dutyDef"), "units": units}
    got = _cached(f"duty:{duty_cd}", load)
    if got and with_elements:
        els = _cached(f"el:{duty_cd}", lambda: _call("ncsCompeUnitFactrInfo", dutyCd=duty_cd, numOfRows=2000))
        by = {}
        for e in els:
            by.setdefault(e["compUnitCd"], []).append((e["compUnitFactrNo"], re.sub(r"^\d+\.", "", e["compUnitFactrName"]).strip()))
        got = {**got, "units": [{**u, "elements": [n for _, n in sorted(by.get(u["code"], []))]} for u in got["units"]]}
    return got
