"""외부 공공 API 호출: 타임아웃 10초 + 1회 재시도, 결과코드 검사, 메모리 캐시."""
from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import xmltodict

KST = ZoneInfo("Asia/Seoul")
ROOT = Path(__file__).resolve().parent.parent
QUAL_DEFAULT = ROOT / "config" / "qualifications.json"  # 저장소에 커밋된 기본값 (읽기 전용으로만 사용)
QUAL_CACHE = Path(tempfile.gettempdir()) / "career_api_qualifications.json"  # 갱신본 (Vercel은 /tmp만 쓰기 가능)

TECH_URL = "http://apis.data.go.kr/B490007/qualExamSchd/getQualExamSchdList"
PRO_URL = "http://openapi.q-net.or.kr/api/service/rest/InquiryTestDatesNationalProfessionalQualificationSVC/getList"
JMLIST_URL = "http://openapi.q-net.or.kr/api/service/rest/InquiryListNationalQualifcationSVC/getList"
# 국가자격 종목별 자격정보 (data.go.kr 15003003): 응시자격·시험과목·취득방법 원문. 응답에 갱신일 없음
QUALINFO_URL = "http://openapi.q-net.or.kr/api/service/rest/InquiryInformationTradeNTQSVC/getList"
# Swagger(15061941/v1)의 데이터셋 중 가장 최신. 새 데이터셋이 올라오면 이 두 값을 바꾼다.
KUKSIWON_URL = "https://api.odcloud.kr/api/15061941/v1/uddi:e98378a4-9c24-417e-9805-c81133dc3678"
KUKSIWON_AS_OF = "2026-06-02"

MAX_PAGES = 20
AUTH_CODES = {"20", "30", "31", "32", "900"}  # 명세서 에러코드: 접근거부/미등록키/만료/IP/게이트웨이 인증


class ApiError(Exception):
    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind, self.detail = kind, detail  # kind: timeout | auth | server | bad_response

    def korean(self) -> str:
        label = {"timeout": "타임아웃", "auth": "인증 오류", "server": "서버 오류",
                 "bad_response": "응답 형식 오류"}[self.kind]
        return f"{label}: {self.detail}"


def service_key() -> str:
    return os.environ.get("DATA_GO_KR_SERVICE_KEY", "")


def _get(url: str, params: dict) -> httpx.Response:
    last = None
    for _ in range(2):  # 최초 1회 + 재시도 1회
        try:
            r = httpx.get(url, params={**params, "serviceKey": service_key()}, timeout=10)
        except httpx.TimeoutException:
            last = ApiError("timeout", "외부 API가 10초 안에 응답하지 않음")
            continue
        except httpx.HTTPError as e:
            last = ApiError("server", f"연결 실패 ({type(e).__name__})")
            continue
        if r.status_code in (401, 403):
            raise ApiError("auth", f"HTTP {r.status_code}")
        if r.status_code >= 500:
            last = ApiError("server", f"HTTP {r.status_code}")
            continue
        if r.status_code != 200:
            raise ApiError("bad_response", f"HTTP {r.status_code}")
        return r
    raise last


def _check_header(code, msg):
    code = str(code or "").strip()
    if code in ("00", "0"):
        return
    kind = "auth" if code in AUTH_CODES or "KEY" in str(msg).upper() else "server"
    raise ApiError(kind, f"resultCode {code} {msg or ''}".strip())


def _parse_xml(r: httpx.Response) -> dict:
    try:
        doc = xmltodict.parse(r.text)
    except Exception:
        raise ApiError("bad_response", "XML 파싱 실패")
    if "OpenAPI_ServiceResponse" in doc:  # data.go.kr 게이트웨이 오류 형식
        h = doc["OpenAPI_ServiceResponse"].get("cmmMsgHeader", {})
        _check_header(h.get("returnReasonCode"), h.get("returnAuthMsg") or h.get("errMsg"))
    resp = doc.get("response") or {}
    h = resp.get("header") or {}
    _check_header(h.get("resultCode"), h.get("resultMsg"))
    items = ((resp.get("body") or {}).get("items") or {}).get("item") or []
    return {"items": items if isinstance(items, list) else [items], "body": resp.get("body") or {}}


# ---------- 캐시 ----------
_cache: dict = {}


def _end_of_day() -> float:
    now = datetime.now(KST)
    return (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()


def cached(key, ttl_fn, fn):
    hit = _cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    val = fn()
    _cache[key] = (ttl_fn(), val)
    return val


# ---------- API별 조회 ----------
def tech_rows(year: int, jm_cd: str, qualgb: str = "T") -> list[dict]:
    """응답에 jmCd가 없으므로 jmCd별로 호출하고 하루 캐시한다. 한 페이지 최대 50건(에러 930)."""
    def fetch():
        rows = []
        for page in range(1, MAX_PAGES + 1):
            r = _get(TECH_URL, {"dataFormat": "json", "implYy": year, "qualgbCd": qualgb,
                                "jmCd": jm_cd, "numOfRows": 50, "pageNo": page})
            try:
                d = r.json()
            except ValueError:
                d = _parse_xml(r)  # 키 오류 등은 json 요청에도 XML로 올 수 있음
                rows += d["items"]
                break
            h = d.get("header") or {}
            _check_header(h.get("resultCode"), h.get("resultMsg"))
            body = d.get("body") or {}
            items = body.get("items") or []
            rows += items if isinstance(items, list) else [items]
            if page * 50 >= int(body.get("totalCount") or 0):
                break
        return rows
    return cached(("tech", year, jm_cd, qualgb), _end_of_day, fetch)


def pro_rows(series_cd: str) -> list[dict]:
    return cached(("pro", series_cd), _end_of_day,
                  lambda: _parse_xml(_get(PRO_URL, {"seriesCd": series_cd}))["items"])


def qual_info_rows(jm_cd: str) -> list[dict]:
    """종목 하나의 자격정보 [{infogb, contents(HTML), jmfldnm, ...}]. 하루 캐시."""
    return cached(("qualinfo", jm_cd), _end_of_day,
                  lambda: _parse_xml(_get(QUALINFO_URL, {"jmCd": jm_cd}))["items"])


def kuksiwon_rows() -> list[dict]:
    def fetch():
        rows, total = [], None
        for page in range(1, MAX_PAGES + 1):
            r = _get(KUKSIWON_URL, {"page": page, "perPage": 100})
            try:
                d = r.json()
            except ValueError:
                raise ApiError("bad_response", "JSON 파싱 실패")
            if "data" not in d:  # odcloud 오류 형식: {"code": -4, "msg": "등록되지 않은 인증키 입니다."}
                msg = d.get("msg") or str(d)[:100]
                raise ApiError("auth" if "인증" in msg or "key" in msg.lower() else "server", msg)
            rows += d["data"]
            total = d.get("totalCount") or 0
            if len(rows) >= total or not d["data"]:
                break
        return rows
    return cached(("kuksiwon",), _end_of_day, fetch)


def qualifications() -> list[dict]:
    """종목 목록(613개). 하루 한 번 API로 갱신해 /tmp에 저장. 실패하면 /tmp 갱신본 → 저장소 기본값 순으로 쓴다.
    /tmp와 메모리 캐시는 재시작·인스턴스 교체로 사라질 수 있고, 그래도 기본값으로 동작한다."""
    def fetch():
        try:
            items = _parse_xml(_get(JMLIST_URL, {}))["items"]
            quals = [{k: i.get(k) for k in ("jmcd", "jmfldnm", "qualgbcd", "qualgbnm", "seriescd", "seriesnm")}
                     for i in items]
            if quals:
                try:  # 디스크가 읽기 전용이거나 재시작으로 사라져도 API 결과는 그대로 쓴다
                    QUAL_CACHE.write_text(json.dumps(quals, ensure_ascii=False), encoding="utf-8")
                except OSError:
                    pass
                return quals
        except ApiError:
            pass
        for f in (QUAL_CACHE, QUAL_DEFAULT):
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
        raise ApiError("server", "종목 목록 API 실패, 기본값 파일도 읽을 수 없음")
    return cached(("quals",), _end_of_day, fetch)


# ---------- 3등급: 연간 공고문 (data/announcements/{기관}_{연도}.json, 사람이 확인 후 저장) ----------
ANNOUNCE_DIR = ROOT / "data" / "announcements"
ANNOUNCE_REQUIRED = ("institution", "institution_name", "year", "data_as_of", "official_url", "items")


def announcements() -> list[dict]:
    """확인·저장된 공고문 파일 목록. 필수 키가 빠졌거나 JSON이 깨진 파일은 건너뛴다."""
    out = []
    for f in sorted(ANNOUNCE_DIR.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if all(k in d for k in ANNOUNCE_REQUIRED):
            d["file"] = f.name
            out.append(d)
    return out


# ---------- 1등급: 고용24 국민내일배움카드 훈련과정 (목록 310L01, 상세 310L02) ----------
WORK24_LIST_URL = "https://www.work24.go.kr/cm/openApi/call/hr/callOpenApiSvcInfo310L01.do"
WORK24_DETAIL_URL = "https://www.work24.go.kr/cm/openApi/call/hr/callOpenApiSvcInfo310L02.do"


def _work24_get(url: str, params: dict) -> dict:
    """고용24 호출 (타임아웃 10초 + 1회 재시도). 키는 authKey로 붙이고 오류 메시지에 넣지 않는다."""
    key = os.environ.get("WORK24_TRAINING_AUTH_KEY", "")
    last = None
    for _ in range(2):
        try:
            r = httpx.get(url, params={**params, "authKey": key}, timeout=10)
        except httpx.TimeoutException:
            last = ApiError("timeout", "고용24가 10초 안에 응답하지 않음")
            continue
        except httpx.HTTPError as e:
            last = ApiError("server", f"고용24 연결 실패 ({type(e).__name__})")
            continue
        if r.status_code >= 500:
            last = ApiError("server", f"고용24 HTTP {r.status_code}")
            continue
        if r.status_code != 200:
            raise ApiError("auth" if r.status_code in (401, 403) else "bad_response", f"고용24 HTTP {r.status_code}")
        try:
            doc = xmltodict.parse(r.text)
        except Exception:
            raise ApiError("bad_response", "고용24 XML 파싱 실패")
        if "GO24" in doc:  # 키 미등록/서비스 미신청: <GO24><error>…</error></GO24>
            raise ApiError("auth", str((doc["GO24"] or {}).get("error") or "고용24 오류"))
        root = doc.get("HRDNet") or {}
        if root.get("errMsg"):  # 파라미터 오류: <HRDNet><errMsg>…</errMsg></HRDNet>
            raise ApiError("bad_response", str(root["errMsg"]))
        return root
    raise last


def _as_list(v):
    return [] if not v else (v if isinstance(v, list) else [v])


def training_list_page(params: dict, page: int) -> tuple[int, list[dict]]:
    """목록 한 페이지 (최대 100건). 반환: (전체 건수 scn_cnt, 행 목록). 1시간 캐시."""
    def fetch():
        root = _work24_get(WORK24_LIST_URL, {**params, "returnType": "XML", "outType": "1",
                                             "pageNum": page, "pageSize": 100, "sort": "ASC", "sortCol": "2"})
        return int(root.get("scn_cnt") or 0), _as_list((root.get("srchList") or {}).get("scn_list"))
    return cached(("training_list", tuple(sorted(params.items())), page), lambda: time.time() + 3600, fetch)


def training_detail(trpr_id: str, degr: str, torg_id: str) -> dict:
    """상세 기초정보+상세정보. 하루 캐시. 과정이 없으면 HTTP 200에 빈 기초정보가 와서 ApiError로 바꾼다."""
    def fetch():
        root = _work24_get(WORK24_DETAIL_URL, {"returnType": "XML", "outType": "2", "srchTrprId": trpr_id,
                                               "srchTrprDegr": degr, "srchTorgId": torg_id})
        base = _as_list(root.get("inst_base_info"))
        detail = _as_list(root.get("inst_detail_info"))
        if not base or not base[0].get("trprId"):
            raise ApiError("bad_response", "상세 응답에 과정 기초정보가 없음")
        return {"base": base[0], "detail": detail[0] if detail else {}}
    return cached(("training_detail", trpr_id, degr), _end_of_day, fetch)


# ---------- 1등급: 재정경제부 공공기관 채용정보 조회서비스 (잡알리오, data.go.kr 15125273) ----------
# data.go.kr swagger: host apis.data.go.kr/1051000/recruitment, GET /list (목록) · GET /detail (상세, sn)
PUBLIC_JOBS_LIST_URL = "https://apis.data.go.kr/1051000/recruitment/list"
PUBLIC_JOBS_DETAIL_URL = "https://apis.data.go.kr/1051000/recruitment/detail"
_PUBLIC_JOBS_OK = {"0", "00", "3", "200"}  # 3=데이터 없음: 오류가 아니라 빈 결과로 다룬다


def _public_jobs_json(r: httpx.Response) -> dict:
    """JSON 응답. 성공 코드는 실제 응답과 swagger 모두 200(명세상 0도 성공).
    키 오류 등 게이트웨이 오류는 JSON 요청에도 XML(OpenAPI_ServiceResponse)로 오므로 ApiError로 바꾼다."""
    try:
        d = r.json()
    except ValueError:
        try:
            doc = xmltodict.parse(r.text)
        except Exception:
            raise ApiError("bad_response", "응답 파싱 실패")
        if "OpenAPI_ServiceResponse" in doc:
            h = doc["OpenAPI_ServiceResponse"].get("cmmMsgHeader") or {}
            _check_header(h.get("returnReasonCode"), h.get("returnAuthMsg") or h.get("errMsg"))
        raise ApiError("bad_response", "JSON 요청에 JSON이 아닌 응답")
    if not isinstance(d, dict):
        raise ApiError("bad_response", "응답이 JSON 객체가 아님")
    code = str(d.get("resultCode") if d.get("resultCode") is not None else "").strip()
    msg = str(d.get("resultMsg") or "")
    if code not in _PUBLIC_JOBS_OK:
        kind = "auth" if code in AUTH_CODES or code == "7" or "KEY" in msg.upper() or "인증" in msg else "server"
        raise ApiError(kind, f"resultCode {code} {msg}".strip())
    return d


def _public_jobs_rows(v) -> list[dict]:
    """result 배열. swagger는 [{"item": {...}}]라지만 실제 응답은 객체 배열이라 둘 다 받는다."""
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        if isinstance(x, dict) and isinstance(x.get("item"), dict):
            x = x["item"]
        if isinstance(x, dict):
            out.append(x)
    return out


def public_jobs_list_page(params: dict, page: int, num_of_rows: int = 100) -> tuple[int, list[dict]]:
    """목록 한 페이지. 반환: (전체 건수 totalCount, 공고 행 목록). 1시간 캐시."""
    def fetch():
        d = _public_jobs_json(_get(PUBLIC_JOBS_LIST_URL, {**params, "resultType": "json",
                                                          "pageNo": page, "numOfRows": num_of_rows}))
        return int(d.get("totalCount") or 0), _public_jobs_rows(d.get("result"))
    return cached(("public_jobs_list", tuple(sorted(params.items())), page, num_of_rows),
                  lambda: time.time() + 3600, fetch)


def public_job_detail(sn: int) -> dict | None:
    """상세 1건 (첨부파일 files·전형단계 steps 포함). 없으면 None. 하루 캐시."""
    def fetch():
        d = _public_jobs_json(_get(PUBLIC_JOBS_DETAIL_URL, {"resultType": "json", "sn": sn}))
        r = d.get("result")
        if isinstance(r, dict) and isinstance(r.get("item"), dict):
            r = r["item"]
        return r if isinstance(r, dict) and r else None
    return cached(("public_job_detail", sn), _end_of_day, fetch)
