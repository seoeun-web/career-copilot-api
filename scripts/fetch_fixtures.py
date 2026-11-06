"""0단계: 실제 API를 호출해 응답 원본을 tests/fixtures/ 에 저장한다. 키는 저장/출력하지 않는다."""
import json
import os
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
FIX.mkdir(parents=True, exist_ok=True)


def load_env():
    env = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


ENV = load_env()
KEY = ENV["DATA_GO_KR_SERVICE_KEY"]


def mask(text: str) -> str:
    return re.sub(r"(?i)(serviceKey=)[^&\s\"'<]+", r"\1***", text).replace(KEY, "***")


def get(url, params, name):
    r = httpx.get(url, params={**params, "serviceKey": KEY}, timeout=15)
    (FIX / name).write_text(mask(r.text), encoding="utf-8")
    print(f"{name}: HTTP {r.status_code} {len(r.content)}B :: {mask(r.text[:200])!r}")
    return r


which = sys.argv[1:] or ["tech", "pro", "kuksiwon"]

if "tech" in which:
    url = "http://apis.data.go.kr/B490007/qualExamSchd/getQualExamSchdList"
    for gb in ("T", "S"):
        for p in range(1, 11):  # 명세서상 한 페이지 최대 50건 (resultCode 930)
            body = get(url, {"dataFormat": "json", "implYy": "2026", "qualgbCd": gb, "numOfRows": 50, "pageNo": p},
                       f"qualExamSchd_2026_{gb}_p{p}.json").json()["body"]
            if p * 50 >= int(body.get("totalCount", 0)):
                break

if "pro" in which:
    url = "http://openapi.q-net.or.kr/api/service/rest/InquiryTestDatesNationalProfessionalQualificationSVC/getList"
    for cd in sys.argv[2:] if len(sys.argv) > 2 and which[0] == "pro" else ["21", "43"]:
        get(url, {"seriesCd": cd}, f"proQual_seriesCd_{cd}.xml")

if "kuksiwon" in which:
    # 2026-06-02 기준 최신 데이터셋 (Swagger의 uddi 목록 중 가장 최근)
    url = "https://api.odcloud.kr/api/15061941/v1/uddi:e98378a4-9c24-417e-9805-c81133dc3678"
    page, rows = 1, []
    while page <= 50:
        r = get(url, {"page": page, "perPage": 100}, f"kuksiwon_20260602_p{page}.json")
        d = r.json()
        rows += d.get("data", [])
        if len(rows) >= d.get("totalCount", 0) or not d.get("data"):
            break
        page += 1
    print(f"kuksiwon total rows: {len(rows)} / totalCount {d.get('totalCount')}")
