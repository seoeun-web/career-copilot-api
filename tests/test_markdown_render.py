"""에이전트 답변 마크다운 렌더링 (web/md.js + web/vendor의 marked·DOMPurify)을 실제 헤드리스 브라우저에서 검사.
크로미움이 없으면(예: CI) 건너뛴다. 실행: .venv/bin/python -m pytest tests/test_markdown_render.py"""
import json
import shutil
import subprocess

import pytest

from app.main import WEB

BROWSER = shutil.which("chromium") or shutil.which("google-chrome-stable") or shutil.which("chromium-browser")
pytestmark = pytest.mark.skipif(not BROWSER, reason="헤드리스 크로미움이 없음")

CASES = {
    "script": "안녕<script>alert(1)</script>하세요",
    "img": '<img src=x onerror="alert(1)">이미지',
    "jslink": "[눌러](javascript:alert(1)) 그리고 <a href=\"javascript:alert(2)\">이것</a>",
    "datalink": "[데이터](data:text/html,<script>alert(1)</script>)",
    "iframe": '<iframe src="https://evil.example"></iframe>끝',
    "style": '<p style="color:red" onclick="alert(1)">스타일</p><form><input></form><svg><circle/></svg>',
    "table": "| 회차 | 시험일 |\n|---|---|\n| 1회 | 2026-03-07 |",
    "link": "공식 사이트: [큐넷](https://www.q-net.or.kr) 확인",
    "rich": "# 제목\n**굵게** *기울임*\n- 하나\n- 둘\n\n`code`\n\n> 인용",
    "tilde": "접수 2027-01-18~2027-01-21 · 시험 2027-02-12~2027-03-02 · 발표 2027-03-10",
}


def _render(tmp_path) -> dict:
    page = tmp_path / "harness.html"
    page.write_text(f"""<!doctype html><meta charset="utf-8">
<script src="{(WEB / 'vendor' / 'purify.min.js').as_uri()}"></script>
<script src="{(WEB / 'vendor' / 'marked.umd.js').as_uri()}"></script>
<script src="{(WEB / 'md.js').as_uri()}"></script>
<pre id="out"></pre>
<script>
const cases = {json.dumps(CASES, ensure_ascii=False).replace("</", "<\\/")};
window.__x = 0; window.alert = () => {{ window.__x++; }};
const out = {{}};
for (const [k, v] of Object.entries(cases)) {{ const d = document.createElement("div"); d.appendChild(renderMarkdown(v)); out[k] = d.innerHTML; }}
out.__alerts = window.__x;
document.getElementById("out").textContent = JSON.stringify(out);
</script>""", encoding="utf-8")
    r = subprocess.run([BROWSER, "--headless=new", "--disable-gpu", "--no-sandbox", "--allow-file-access-from-files", "--virtual-time-budget=3000",
                        f"--user-data-dir={tmp_path / 'prof'}", "--dump-dom", page.as_uri()],
                       capture_output=True, text=True, timeout=60)
    import html as h
    import re
    m = re.search(r'<pre id="out">(.*?)</pre>', r.stdout, re.S)
    assert m and m.group(1), r.stdout[-500:] + r.stderr[-500:]
    return json.loads(h.unescape(m.group(1)))


@pytest.fixture(scope="module")
def out(tmp_path_factory):
    return _render(tmp_path_factory.mktemp("md"))


def test_dangerous_content_removed(out):
    assert out["__alerts"] == 0
    for k in ("script", "img", "jslink", "datalink", "iframe", "style"):
        low = out[k].lower()
        for bad in ("<script", "<img", "onerror", "onclick", "javascript:", "data:", "<iframe", "style=", "<form", "<input", "<svg"):
            assert bad not in low, (k, bad, out[k])
    assert "안녕" in out["script"] and "끝" in out["iframe"] and "스타일" in out["style"]


def test_table_and_links_render(out):
    assert "<table>" in out["table"] and "<th>회차</th>" in out["table"] and "<td>2026-03-07</td>" in out["table"]
    assert 'class="md-table"' in out["table"]  # 좁은 화면 가로 스크롤용
    assert '<a href="https://www.q-net.or.kr" target="_blank" rel="noopener noreferrer">큐넷</a>' in out["link"]
    rich = out["rich"]
    assert "<h3>제목</h3>" in rich and "<strong>굵게</strong>" in rich and "<em>기울임</em>" in rich
    assert "<li>하나</li>" in rich and "<code>code</code>" in rich and "<blockquote>" in rich


def test_date_range_tildes_survive(out):
    # 물결 두 개가 취소선으로 묶여 사라지던 문제: 날짜 범위의 ~가 그대로 보여야 한다
    assert "2027-01-18~2027-01-21" in out["tilde"] and "2027-02-12~2027-03-02" in out["tilde"]
    assert "<del>" not in out["tilde"] and "<s>" not in out["tilde"]


def test_vendor_files_served():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.get("/web/vendor/purify.min.js").status_code == 200 and c.get("/web/md.js").status_code == 200
    assert c.get("/web/vendor/other.js").status_code == 404
