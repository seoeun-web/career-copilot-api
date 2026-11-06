"""고용24 훈련과정 상세 API(310L02) 실험. 담당자 이름/이메일/전화는 fixture에 남기지 않는다."""
import re, sys
from pathlib import Path
import httpx, xmltodict

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
env = {}
for l in (ROOT / ".env").read_text().splitlines():
    if "=" in l and not l.lstrip().startswith("#"):
        k, v = l.split("=", 1); env[k.strip()] = v.strip()
KEY = env["WORK24_TRAINING_AUTH_KEY"]
URL = "https://www.work24.go.kr/cm/openApi/call/hr/callOpenApiSvcInfo310L02.do"
PRIVATE = ("trprChap", "trprChapEmail", "trprChapTel")


def scrub(text: str) -> str:
    text = text.replace(KEY, "***")
    for tag in PRIVATE:
        text = re.sub(rf"<{tag}>[^<]*</{tag}>", f"<{tag}>***</{tag}>", text)
    return text


def detail(trpr_id, degr, torg_id, save=None):
    r = httpx.get(URL, params={"authKey": KEY, "returnType": "XML", "outType": "2", "srchTrprId": trpr_id,
                               "srchTrprDegr": degr, "srchTorgId": torg_id}, timeout=30)
    text = scrub(r.text)
    if save:
        (FIX / save).write_text(text, encoding="utf-8")
    return r.status_code, text
