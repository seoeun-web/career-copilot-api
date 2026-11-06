"""고용24 훈련과정 목록 API 파라미터 실험 (명세서 없음): 파라미터 하나씩 넣고 scn_cnt 변화와 실제 값으로 효과 확인."""
import datetime, json, sys
from pathlib import Path
import httpx, xmltodict

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
env = {}
for l in (ROOT / ".env").read_text().splitlines():
    if "=" in l and not l.lstrip().startswith("#"):
        k, v = l.split("=", 1); env[k.strip()] = v.strip()
KEY = env["WORK24_TRAINING_AUTH_KEY"]
URL = "https://www.work24.go.kr/cm/openApi/call/hr/callOpenApiSvcInfo310L01.do"
d = datetime.date.today()
BASE = dict(returnType="XML", outType="1", pageNum=1, pageSize=50, srchTraStDt=d.strftime("%Y%m%d"),
            srchTraEndDt=(d + datetime.timedelta(days=92)).strftime("%Y%m%d"), sort="ASC", sortCol="2")


def run(label, extra, check=None, save=None):
    r = httpx.get(URL, params={**BASE, **extra, "authKey": KEY}, timeout=30)
    text = r.text.replace(KEY, "***")
    if save:
        (FIX / save).write_text(text, encoding="utf-8")
    try:
        x = xmltodict.parse(text)
    except Exception:
        print(f"{label:38} HTTP {r.status_code} XML 파싱 실패 {text[:120]!r}"); return
    root = x.get("HRDNet") or {}
    if "error" in (x.get("GO24") or {}):
        print(f"{label:38} ERROR {x['GO24']['error']}"); return
    rows = ((root.get("srchList") or {}).get("scn_list")) or []
    rows = rows if isinstance(rows, list) else [rows]
    ok = f"{sum(1 for r in rows if check(r))}/{len(rows)}" if check else "-"
    print(f"{label:38} scn_cnt {root.get('scn_cnt'):>7}  조건충족 {ok:>6}  예: {[(r.get('trainTargetCd'), r.get('address'), (r.get('title') or '')[:18]) for r in rows[:2]]}")


tests = [
    ("기준(날짜만)", {}, None, None),
    ("crseTracseSe=C0061", {"crseTracseSe": "C0061"}, lambda r: r["trainTargetCd"] == "C0061", "work24_probe_crseTracseSe_C0061.xml"),
    ("crseTracseSe=C0031", {"crseTracseSe": "C0031"}, lambda r: r["trainTargetCd"] == "C0031", None),
    ("srchTraArea1=11 (코드)", {"srchTraArea1": "11"}, lambda r: r["address"].startswith("서울"), "work24_probe_area1_11.xml"),
    ("srchTraArea1=서울 (글자)", {"srchTraArea1": "서울"}, lambda r: r["address"].startswith("서울"), None),
    ("srchTraArea1=41 (경기 코드)", {"srchTraArea1": "41"}, lambda r: r["address"].startswith("경기"), None),
    ("srchTraArea1=11 + srchTraArea2=11680", {"srchTraArea1": "11", "srchTraArea2": "11680"}, lambda r: r["address"] == "서울 강남구", None),
    ("srchTraProcessNm=파이썬", {"srchTraProcessNm": "파이썬"}, lambda r: "파이썬" in r["title"], "work24_probe_processnm.xml"),
    ("srchTraProcessNm=빅데이터", {"srchTraProcessNm": "빅데이터"}, lambda r: "빅데이터" in r["title"], None),
    ("C0061 + 서울(11) + 파이썬", {"crseTracseSe": "C0061", "srchTraArea1": "11", "srchTraProcessNm": "파이썬"},
     lambda r: r["trainTargetCd"] == "C0061" and r["address"].startswith("서울") and "파이썬" in r["title"], "work24_probe_combined.xml"),
    ("pageSize=100 최대 확인(200)", {"pageSize": 200}, None, None),
]
for t in tests:
    run(*t)
