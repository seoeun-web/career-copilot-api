"""배포된 서버에서 각 공공 API가 응답하는지 점검 (배포 리전에서 국내 API가 막히지 않는지 확인용).

사용: BASE_URL=https://career-copilot-api.vercel.app SERVER_API_KEY=... python scripts/check_deployed.py
서버의 GET /health/upstream 을 호출한다. 키는 환경변수에서만 읽고 출력하지 않는다. 종료 코드 0 정상, 1 실패.
"""
import os
import sys

import httpx

url = os.environ["BASE_URL"].rstrip("/")
key = os.environ["SERVER_API_KEY"]

r = httpx.get(f"{url}/health", timeout=60)  # 콜드 스타트 대비
print(f"/health: HTTP {r.status_code}")
r = httpx.get(f"{url}/health/upstream", headers={"X-API-Key": key}, timeout=180)
if r.status_code != 200:
    print(f"/health/upstream: HTTP {r.status_code} {r.text[:200]}")
    sys.exit(1)
d = r.json()
for x in d["results"]:
    print(f"{'✅' if x['ok'] else '❌'} {x['api']}: {x['detail']}")
for w in d["warnings"]:
    print(f"⚠️  {w}")
sys.exit(0 if d["ok"] else 1)
