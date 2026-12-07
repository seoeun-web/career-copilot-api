"""실제 대한상공회의소·카카오 API로 /exam/places 확인. 키는 .env 또는 환경 변수 KAKAO_REST_API_KEY (출력하지 않음).
사용: .venv/bin/python scripts/check_places.py"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
env = Path(__file__).resolve().parent.parent / ".env"
for line in (env.read_text().splitlines() if env.exists() else []):
    k, _, v = line.partition("=")
    if k.strip() == "KAKAO_REST_API_KEY" and not os.environ.get(k.strip()):
        os.environ[k.strip()] = v.strip().strip('"')
os.environ.setdefault("SERVER_API_KEY", "local-check")

from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402

c = TestClient(main.app)
for q in ({"near": "서강대", "exam": "컴활 1급"}, {"near": "부산역", "exam": "워드프로세서"},
          {"near": "가나다라없는장소qwe", "exam": "컴퓨터활용능력"}):
    d = c.get("/exam/places", params=q, headers={"X-API-Key": os.environ["SERVER_API_KEY"]}).json()
    print(json.dumps({k: d.get(k) for k in ("status", "reason", "origin", "places", "candidates", "notice", "fetched_at")},
                     ensure_ascii=False, indent=1))
