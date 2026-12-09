"""노트 저장이 노션 한도(조각 2000자, 블록당 조각 100개, 요청당 블록 100개)를 지키는지, 노션 오류가 그대로 전달되는지.
네트워크 없이 request를 가로채서 본다. 실제 노션 테스트는 NOTION_TEST_TOKEN·NOTION_TEST_PARENT_PAGE_ID가 있을 때만."""
import os

import pytest

from app import notion_templates as nt


@pytest.fixture
def calls(monkeypatch):
    sent = []

    def fake(token, method, path, body=None):
        sent.append((method, path, body))
        return {"id": "page-1", "url": "https://notion.so/page-1"}
    monkeypatch.setattr(nt, "request", fake)
    return sent


def within_limits(sent):
    for _, _, body in sent:
        kids = (body or {}).get("children", [])
        assert len(kids) <= nt.MAX_CHILDREN
        for k in kids:
            runs = k["paragraph"]["rich_text"]
            assert len(runs) <= nt.MAX_RUNS
            assert all(len(r["text"]["content"]) <= nt.TEXT_LIMIT for r in runs)


def text_of(sent):
    paras = [k for _, _, b in sent for k in (b or {}).get("children", [])]
    return "\n".join("".join(r["text"]["content"] for r in k["paragraph"]["rich_text"]) for k in paras)


def test_short_memo(calls):
    nt.note("t", "메모", "짧은  메모", "parent")
    assert [(m, p) for m, p, _ in calls] == [("POST", "/pages")]
    within_limits(calls)
    assert text_of(calls) == "짧은  메모"  # 연속 공백 그대로


def test_5000_chars_one_line(calls):
    body = "가나다라마" * 1000
    nt.note("t", "긴 글", body, "parent")
    within_limits(calls)
    assert len(calls) == 1 and text_of(calls) == body
    assert [len(r["text"]["content"]) for r in calls[0][2]["children"][0]["paragraph"]["rich_text"]] == [2000, 2000, 1000]


def test_over_150_blocks(calls):
    body = "\n".join(f"{i}번째 줄" for i in range(230))
    nt.note("t", "많은 줄", body, "parent")
    within_limits(calls)
    assert [(m, p, len(b["children"])) for m, p, b in calls] == [
        ("POST", "/pages", 100), ("PATCH", "/blocks/page-1/children", 100), ("PATCH", "/blocks/page-1/children", 30)]
    assert text_of(calls) == body


def test_br_and_literal_backslash_n_become_newlines(calls):
    nt.note("t", "줄바꿈", "첫 줄<br>둘째  줄<BR/>셋째\\n넷째   끝", "parent")
    assert text_of(calls) == "첫 줄\n둘째  줄\n셋째\n넷째   끝"


def test_huge_line_splits_into_paragraphs_of_100_runs():
    blocks = nt.paragraphs("가" * (nt.TEXT_LIMIT * nt.MAX_RUNS + 1))
    assert [len(b["paragraph"]["rich_text"]) for b in blocks] == [100, 1]


def test_notion_error_detail_passed_through(monkeypatch):
    from fastapi.testclient import TestClient
    from app import notion_connect as nc
    from app import users
    from app.main import app
    monkeypatch.setenv("SERVER_API_KEY", "k")
    monkeypatch.setenv("AGENT_TOKEN_SECRET", "s" * 40)
    monkeypatch.setattr(nc, "token_for", lambda u: "ntn_x")

    def boom(*a, **k):
        raise nt.NotionError(400, "validation_error", "body.children[0].paragraph.rich_text[0].text.content.length should be ≤ 2000")
    monkeypatch.setattr(nt, "request", boom)
    tok = users.make_agent_token(users.User("uid-a", "", None))[0]
    r = TestClient(app).post("/notion/note", headers={"X-API-Key": "k"},
                             json={"agent_token": tok, "title": "t", "content": "x", "parent_page_id": "p"}).json()
    assert r["status"] == "notion_error"
    assert r["detail"] == {"status": 400, "code": "validation_error",
                           "message": "body.children[0].paragraph.rich_text[0].text.content.length should be ≤ 2000"}


@pytest.mark.skipif(not (os.getenv("NOTION_TEST_TOKEN") and os.getenv("NOTION_TEST_PARENT_PAGE_ID")),
                    reason="실제 노션 테스트: NOTION_TEST_TOKEN, NOTION_TEST_PARENT_PAGE_ID 필요")
@pytest.mark.parametrize("content", ["짧은 메모", "가" * 5000, "\n".join(f"{i}줄" for i in range(160))])
def test_live_note(content):
    token, parent = os.environ["NOTION_TEST_TOKEN"], os.environ["NOTION_TEST_PARENT_PAGE_ID"]
    r = nt.note(token, "career-copilot 테스트 노트", content, parent)
    try:
        blocks = nt._paginate(token, "GET", f"/blocks/{r['page_id']}/children?page_size=100")
        assert "\n".join(nt._plain(b["paragraph"]["rich_text"]) for b in blocks) == content
    finally:
        nt.request(token, "PATCH", f"/pages/{r['page_id']}", {"in_trash": True})


def test_note_turns_bold_and_highlight_marks_into_notion_formatting(calls):
    nt.note("t", "공부 기록", "오늘 **정규화**가 ==헷갈렸다==\nif a == b and c == d\n짝 없는 ** 별표\n==**둘 다**==", "parent")
    paras = calls[0][2]["children"]
    first = paras[0]["paragraph"]["rich_text"]
    assert [(r["text"]["content"], r.get("annotations")) for r in first] == [
        ("오늘 ", None), ("정규화", {"bold": True}), ("가 ", None), ("헷갈렸다", {"color": "yellow_background"})]
    for i, line in ((1, "if a == b and c == d"), (2, "짝 없는 ** 별표")):  # 코드·짝 없는 기호는 글자 그대로
        runs = paras[i]["paragraph"]["rich_text"]
        assert "".join(r["text"]["content"] for r in runs) == line and not any("annotations" in r for r in runs)
    assert paras[3]["paragraph"]["rich_text"][0]["annotations"] == {"color": "yellow_background", "bold": True}
    assert calls[0][2]["properties"]["title"]["title"][0]["text"]["content"] == "공부 기록"  # 제목은 꾸미지 않는다


def test_template_callout_is_colored_and_formatted():
    b = nt._block({"callout": "목표: {goal}"}, {"goal": "**필기** 한 번에 합격"})
    assert b["callout"]["color"] == "blue_background"
    assert b["callout"]["rich_text"][1] == {"type": "text", "text": {"content": "필기"}, "annotations": {"bold": True}}
