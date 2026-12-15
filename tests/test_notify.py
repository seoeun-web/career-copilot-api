"""텔레그램 알림: 연결 코드, 웹훅, 예약 알림, 1분 tick, 아침 리포트 (네트워크·DB 없음: 메모리 가짜)."""
from datetime import datetime, timedelta
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from app import notify, users
from app import notion_connect as nc
from app.main import app
from app.sources import KST

UID = "15b25ed1-8291-4963-8cbb-2da3e83c4e03"
A = users.User(UID, "a@example.invalid", "tok-a")
H = {"Authorization": "Bearer tok-a"}
c = TestClient(app)


class FakeDB:
    """PostgREST 흉내: table?col=eq.x&col=is.null&col=lte.t&col=lt.t, POST(on_conflict 병합), PATCH, DELETE."""
    def __init__(self):
        self.t = {"telegram_links": [], "reminders": [], "user_keywords": [], "user_settings": [], "user_interests": [],
                  "briefings": [], "fields": []}
        self.next_id = 1

    def _match(self, row, filters):
        for k, op, v in filters:
            cur = row.get(k)
            if op == "eq" and str(cur) != v: return False
            if op == "is" and cur is not None: return False
            if op == "gte" and not str(cur) >= v: return False
            if op in ("lte", "lt"):
                a, b = datetime.fromisoformat(str(cur)), datetime.fromisoformat(v)
                if not (a <= b if op == "lte" else a < b): return False
        return True

    def __call__(self, method, path, json=None, **kw):
        table, _, q = path.partition("?")
        filters = []
        for part in q.split("&") if q else []:
            k, _, rest = part.partition("=")
            if k in ("select", "order", "on_conflict", "limit"):
                continue
            op, _, v = rest.partition(".")
            filters.append((k, op, unquote(v)))
        rows = self.t[table]
        if method == "GET":
            return [dict(r) for r in rows if self._match(r, filters)]
        if method == "DELETE":
            self.t[table] = [r for r in rows if not self._match(r, filters)]
            return []
        if method == "PATCH":
            hit = [r for r in rows if self._match(r, filters)]
            for r in hit:
                r.update(json)
            return [dict(r) for r in hit]
        if method == "POST":
            row = dict(json)
            if table == "telegram_links":
                row = {"morning_on": True, "morning_time": "09:00:00", "last_morning_date": None, "linked_at": "2026-11-13T00:00:00+09:00", **row}
                self.t[table] = [r for r in rows if r["user_id"] != row["user_id"]]
            if table == "reminders":
                row.update(id=self.next_id, sent_at=None); self.next_id += 1
            self.t[table].append(row)
            return [dict(row)]


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("AGENT_TOKEN_SECRET", "s" * 32)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "cc_test_bot")
    monkeypatch.setenv("CRON_SECRET", "cron-secret")
    monkeypatch.setattr(users, "verify_token", lambda t: A if t == "tok-a" else (_ for _ in ()).throw(users.UserError(401, "x")))
    db = FakeDB()
    monkeypatch.setattr(nc, "_db", db)
    sent = []
    monkeypatch.setattr(notify, "send", lambda chat, text: sent.append((chat, text)) or True)
    return db, sent


def hook(text, chat=777, kind="private", secret=None):
    return c.post("/telegram/webhook", headers={"X-Telegram-Bot-Api-Secret-Token": secret or notify.webhook_secret()},
                  json={"message": {"chat": {"id": chat, "type": kind}, "text": text}})


def test_link_code_roundtrip_expiry_and_tamper(env):
    code = notify.link_code(UID, now=1000)
    assert len(code) <= 64 and all(ch.isalnum() or ch in "-_" for ch in code)  # 텔레그램 start 파라미터 규칙
    assert notify.verify_code(code, now=1001) == UID
    assert notify.verify_code(code, now=1000 + notify.CODE_TTL + 1) is None
    assert notify.verify_code(code[:-2] + ("AA" if code[-2:] != "AA" else "BB"), now=1001) is None
    assert notify.verify_code("garbage", now=1001) is None


def test_connect_via_bot_and_stop(env):
    db, sent = env
    st = c.get("/notify/telegram", headers=H).json()
    assert st["linked"] is False and st["link_url"].startswith("https://t.me/cc_test_bot?start=")
    code = st["link_url"].split("start=")[1]
    assert hook(f"/start {code}", secret="wrong").status_code == 401 and not db.t["telegram_links"]
    hook(f"/start {code}", kind="group")  # 그룹 대화는 무시
    assert not db.t["telegram_links"]
    hook("/start not-a-code")
    assert not db.t["telegram_links"] and "다시 열어" in sent[-1][1]
    hook(f"/start {code}")
    assert db.t["telegram_links"][0]["chat_id"] == 777 and "연결됐어요" in sent[-1][1]
    st = c.get("/notify/telegram", headers=H).json()
    assert st["linked"] and st["morning_on"] and st["morning_time"] == "09:00" and "link_url" not in st
    assert c.patch("/notify/settings", headers=H, json={"morning_on": False, "morning_time": "25:00"}).status_code == 422
    assert c.patch("/notify/settings", headers=H, json={"morning_on": True, "morning_time": "07:30"}).json()["morning_time"] == "07:30"
    hook("/stop")
    assert not db.t["telegram_links"]


def test_reminder_validation_and_tick_sends_once(env):
    db, sent = env
    later = (datetime.now(KST) + timedelta(hours=1)).replace(microsecond=0)
    r = c.post("/home/reminders", headers=H, json={"title": "정처기 접수", "remind_at": later.isoformat()})
    assert r.status_code == 409  # 텔레그램 연결 전
    db.t["telegram_links"].append({"user_id": UID, "chat_id": 777, "morning_on": False, "morning_time": "08:00:00", "last_morning_date": None, "linked_at": "x"})
    assert c.post("/home/reminders", headers=H, json={"title": "과거", "remind_at": "2020-01-01T09:00:00+09:00"}).status_code == 400
    r = c.post("/home/reminders", headers=H, json={"title": "정처기 접수", "remind_at": later.isoformat()}).json()
    assert r["title"] == "정처기 접수" and len(c.get("/home/reminders", headers=H).json()["items"]) == 1
    assert c.post("/cron/tick").status_code == 401
    assert c.post("/cron/tick", headers={"Authorization": "Bearer cron-secret"}).json()["reminders"] == 0  # 아직 시각 전
    assert notify.tick(later + timedelta(seconds=30))["reminders"] == 1 and sent[-1] == (777, "⏰ 알림: 정처기 접수")
    assert notify.tick(later + timedelta(minutes=1))["reminders"] == 0  # 한 번만
    assert c.get("/home/reminders", headers=H).json()["items"] == []


def test_morning_report_once_per_day_after_time(env, monkeypatch):
    db, sent = env
    db.t["telegram_links"].append({"user_id": UID, "chat_id": 777, "morning_on": True, "morning_time": "08:00:00", "last_morning_date": None, "linked_at": "x"})
    monkeypatch.setattr(notify, "morning_report", lambda uid, today, **kw: f"리포트 {today}")
    day = datetime(2026, 11, 13, 7, 59, tzinfo=KST)
    assert notify.tick(day)["morning"] == 0
    assert notify.tick(day + timedelta(minutes=1))["morning"] == 1 and sent[-1] == (777, "리포트 2026-11-13")
    assert notify.tick(day + timedelta(minutes=2))["morning"] == 0  # 하루 한 번
    assert notify.tick(day + timedelta(days=1, minutes=1))["morning"] == 1


def test_morning_report_text(env, monkeypatch):
    from app import news as NEWS
    from app import notion_todos as todo
    db, _ = env
    db.t["user_keywords"].append({"user_id": UID, "keyword": "데이터 분석"})
    monkeypatch.setattr(nc, "token_for", lambda u: "ntn")
    monkeypatch.setattr(todo, "list_todos", lambda u, t: {"items": [
        {"title": "자소서", "date": "2026-11-14", "done": False}, {"title": "끝난 일", "date": "2026-11-13", "done": True},
        {"title": "먼 일", "date": "2026-12-30", "done": False}]})
    db.t["user_keywords"].append({"user_id": UID, "keyword": "AI"})
    db.t["user_settings"].append({"user_id": UID, "region": "부산"})
    news = {"데이터 분석": [{"title": f"데이터 {i}", "url": f"https://n/d{i}"} for i in range(5)],
            "AI": [{"title": "AI 0", "url": "https://n/a0"}, {"title": "중복", "url": "https://n/d0"}]}
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: (news[kw], "now"))
    from app import exams as EX
    from app import weather as W
    monkeypatch.setattr(W, "today_weather", lambda region: {"region": region, "desc": "비", "mood": "비 오는 날 재즈 플레이리스트",
                                                             "min": 9, "max": 14, "rain": 80})
    monkeypatch.setattr(EX, "list_exams", lambda u, t: {"items": [{"title": "정보처리기사", "link": None}, {"title": "정보처리기사", "link": None},
                                                                {"title": "TOEIC", "link": "https://toeic.example"}, {"title": "OPIc", "link": "https://spa.example"}]})
    monkeypatch.setattr(EX, "covered", lambda n: n == "정보처리기사")
    from app import notice_watch as NW
    monkeypatch.setattr(NW, "check", lambda url, today: {"watchable": True, "reason": None, "new": [{"title": "제584회 접수 안내", "url": "https://toeic.example/n/9"}]}
                        if "toeic" in url else {"watchable": False, "reason": "공지 목록을 찾지 못했어요", "new": []})
    checked = []
    monkeypatch.setattr(EX, "check", lambda n, today: checked.append(n) or (["정보처리기사 2026년 3회 실기 시험일: 11/01 → 11/08"] if n == "정보처리기사" else []))
    rec = lambda t, s, e, exam: {"title": t, "date": {"start": s, "end": e}, "exam": exam}  # noqa: E731
    monkeypatch.setattr(EX, "list_records", lambda u, t: {"items": [
        rec("기출 풀기", "2026-11-15", "2026-11-15", False), rec("포트폴리오", "2026-11-10", "2026-11-14", False),
        rec("TOEIC 접수", "2026-11-14", "2026-11-14", True), rec("자소서", "2026-11-14", "2026-11-14", False),
        rec("다음 달 일", "2026-12-20", "2026-12-20", False)]})
    text = notify.morning_report(UID, datetime(2026, 11, 13).date())
    assert "11월 13일" in text and "11/14 자소서" in text and "끝난 일" not in text and "먼 일" not in text
    # 일정 DB의 할 일: 3일 창과 겹치는 것만, 시험 구분은 빼고, 같은 날 같은 제목은 한 번, 날짜순
    todo_part = text[text.index("해야 할 일"):text.index("시험 일정 변경")]
    assert todo_part.index("11/10~11/14 포트폴리오") < todo_part.index("11/14 자소서") < todo_part.index("11/15 기출 풀기")
    assert todo_part.count("자소서") == 1 and "TOEIC 접수" not in todo_part and "다음 달 일" not in todo_part and "일부를" not in todo_part
    assert "날씨 (부산): 비, 9~14°C, 강수 확률 80%" in text and "music.youtube.com/search?q=" in text
    assert "시험일: 11/01 → 11/08" in text and checked == ["정보처리기사", "TOEIC", "OPIc"]  # 같은 이름은 한 번만
    assert "TOEIC 새 공지: 제584회 접수 안내\n  https://toeic.example/n/9" in text and "OPIc: 자동 감시 불가 — 공지 목록을 찾지 못했어요" in text
    assert text.index("날씨") < text.index("해야 할 일") < text.index("시험 일정 변경") < text.index("관심 키워드 뉴스")
    # 뉴스: 키워드마다 3건, 앞 키워드에서 고른 기사는 다시 안 나온다 (AI의 '중복' = d0)
    assert "(데이터 분석, AI)" in text and [u for u in ("d0", "d1", "d2", "d3", "a0") if f"https://n/{u}\n" in text + "\n"] == ["d0", "d1", "d2", "a0"]
    assert text.index("[데이터 분석]") < text.index("https://n/d2") < text.index("[AI]") < text.index("https://n/a0")
    assert "중복" not in text


ARTS = [{"title": "데이터 직무 채용 늘어", "url": "https://n/1", "summary": "올해 하반기 데이터 직무 채용이 늘었다. 기업들은…"},
        {"title": "AI 자격증 신설", "url": "https://n/2", "summary": ""}]


def test_one_line_summary_from_dify_or_excerpt(monkeypatch):
    U2 = users.User(UID, "", None)
    monkeypatch.delenv("DIFY_API_BASE", raising=False)
    # Dify 설정이 없으면 발췌 첫 문장 (발췌가 없으면 빈 줄 → 요약 줄을 안 붙인다)
    assert notify._one_line_summaries(U2, ARTS) == ["올해 하반기 데이터 직무 채용이 늘었다", ""]
    monkeypatch.setenv("DIFY_API_BASE", "https://dify.example/v1")
    monkeypatch.setenv("DIFY_API_KEY", "k")
    monkeypatch.setenv("AGENT_TOKEN_SECRET", "s")
    sent = []

    class R:
        def __init__(self, answer): self.answer = answer
        def raise_for_status(self): pass
        def json(self): return {"answer": self.answer}

    answer = '요약입니다:\n```json\n["데이터 직무 채용 증가", "AI 자격증이 새로 생김"]\n```'
    monkeypatch.setattr(notify.httpx, "post", lambda url, **kw: sent.append(kw["json"]) or R(answer))
    assert notify._one_line_summaries(U2, ARTS) == ["데이터 직무 채용 증가", "AI 자격증이 새로 생김"]
    assert "도구를 쓰지 말고" in sent[0]["query"] and sent[0]["inputs"]["agent_token"]
    # 개수가 안 맞거나 JSON이 아니면 발췌로
    answer = '["하나뿐"]'
    assert notify._one_line_summaries(U2, ARTS) == ["올해 하반기 데이터 직무 채용이 늘었다", ""]
    monkeypatch.setattr(notify.httpx, "post", lambda url, **kw: (_ for _ in ()).throw(notify.httpx.ConnectError("down")))
    assert notify._one_line_summaries(U2, ARTS)[0] == "올해 하반기 데이터 직무 채용이 늘었다"


def test_morning_news_keywords_from_briefing_interests(env):
    """브리핑 관심 항목을 분야 순서대로 번갈아 3개. 없으면 예전 뉴스 키워드, 그것도 없으면 '취업'."""
    db, _ = env
    assert notify.news_keywords(UID) == ["취업"]
    db.t["user_keywords"].append({"user_id": UID, "keyword": "예전 키워드"})
    assert notify.news_keywords(UID) == ["예전 키워드"]
    db.t["user_interests"] += [{"user_id": UID, "position": 2, "items": ["간호사 국가고시", "병원 채용"]},
                               {"user_id": UID, "position": 1, "items": ["신입 개발자 채용", "코딩테스트", "AI 서비스 기획"]},
                               {"user_id": "someone-else", "position": 1, "items": ["남의 항목", "x"]}]
    assert notify.news_keywords(UID) == ["신입 개발자 채용", "간호사 국가고시", "코딩테스트"]
    db.t["user_interests"] = [{"user_id": UID, "position": 1, "items": ["하나", "둘"]}]
    assert notify.news_keywords(UID) == ["하나", "둘"]


def test_morning_report_survives_failures(env, monkeypatch):
    from app import weather as W
    monkeypatch.setattr(nc, "token_for", lambda u: (_ for _ in ()).throw(users.UserError(409, "x")))
    monkeypatch.setattr(W, "today_weather", lambda region: (_ for _ in ()).throw(RuntimeError("down")))
    from app import news as NEWS
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: ([], "now"))
    text = notify.morning_report(UID, datetime(2026, 11, 13).date())
    assert "날씨: 불러오지 못했어요" in text and "노션이 연결되지 않았어요" in text and "(취업)" in text
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: (_ for _ in ()).throw(RuntimeError("no key")))
    assert "뉴스: 불러오지 못했어요" in notify.morning_report(UID, datetime(2026, 11, 13).date())


def test_morning_todos_survive_one_source_failing(env, monkeypatch):
    from app import exams as EX
    from app import news as NEWS
    from app import notion_todos as todo
    monkeypatch.setattr(nc, "token_for", lambda u: "ntn")
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: ([], "now"))
    monkeypatch.setattr(EX, "list_exams", lambda u, t: {"items": []})
    monkeypatch.setattr(todo, "list_todos", lambda u, t: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(EX, "list_records", lambda u, t: {"items": [{"title": "기출", "date": {"start": "2026-11-13", "end": "2026-11-13"}, "exam": False}]})
    text = notify.morning_report(UID, datetime(2026, 11, 13).date())
    assert "11/13 기출" in text and "일부를 노션에서 불러오지 못했어요" in text
    monkeypatch.setattr(EX, "list_records", lambda u, t: (_ for _ in ()).throw(RuntimeError("down")))
    assert "할 일: 노션에서 불러오지 못했어요" in notify.morning_report(UID, datetime(2026, 11, 13).date())


def test_admin_summary(env, monkeypatch):
    db, sent = env
    monkeypatch.setenv("SERVER_API_KEY", "k")
    db.t["telegram_links"].append({"user_id": "owner", "chat_id": 555})
    post = lambda text, key="k": c.post("/notify/admin-summary", headers={"X-API-Key": key}, json={"text": text})
    assert post("x", key="bad").status_code == 401
    monkeypatch.delenv("ADMIN_USER_ID", raising=False)
    assert post("x").status_code == 503
    monkeypatch.setenv("ADMIN_USER_ID", "owner")
    r = post("[주간 점검 2026-12-14] 품질: 통과 6")
    assert r.status_code == 200 and sent[-1] == (555, "[주간 점검 2026-12-14] 품질: 통과 6")
    assert post("http://localhost:8787 실패").status_code == 400 and len(sent) == 1
    assert post("y" * 1001).status_code == 422
    monkeypatch.setenv("ADMIN_USER_ID", "nobody")
    assert post("x").status_code == 404


# ---------- 리포트 꾸미기: 시각에 맞춘 인사, 칸 고르기, 말로 한 요청, Paperclip 브리핑 ----------
def _link(db, **kw):
    db.t["telegram_links"].append({"user_id": UID, "chat_id": 777, "morning_on": True, "morning_time": "08:00:00",
                                   "last_morning_date": None, "linked_at": "x", **kw})


@pytest.fixture
def quiet(env, monkeypatch):
    """바깥 호출 없이: 날씨·뉴스·노션 가짜, Dify 없음."""
    from app import news as NEWS
    from app import weather as W
    monkeypatch.delenv("DIFY_API_BASE", raising=False)
    monkeypatch.setattr(W, "today_weather", lambda region: {"region": "서울", "desc": "맑음", "mood": "m", "min": 1, "max": 5, "rain": 0})
    monkeypatch.setattr(NEWS, "search_all", lambda kw, days: ([{"title": "기사", "url": "https://n/1", "summary": "발췌. 끝"}], "now"))
    monkeypatch.setattr(nc, "token_for", lambda u: (_ for _ in ()).throw(users.UserError(409, "x")))
    return env


def test_greeting_follows_time_season_and_weather():
    k = lambda m, h: datetime(2026, m, 10, h, tzinfo=KST)  # noqa: E731
    assert notify.time_greeting(k(10, 19)) == "선선한 저녁이에요."
    assert notify.time_greeting(k(12, 8)).startswith("쌀쌀한 아침이에요")
    assert notify.time_greeting(k(7, 12)).startswith("더운 점심")
    assert notify.time_greeting(k(4, 23)) == "고요한 밤이에요." and notify.time_greeting(k(4, 3)) == "고요한 밤이에요."
    assert notify.time_greeting(k(10, 8), {"desc": "비", "rain": 80}) == "비 소식이 있는 아침이에요. 우산 챙기세요."
    assert notify.time_greeting(k(1, 19), {"desc": "눈", "rain": 30}).startswith("눈 소식이 있는 저녁")


def test_default_report_keeps_old_shape_with_time_greeting(quiet):
    db, _ = quiet
    text = notify.morning_report(UID, datetime(2026, 10, 13).date(), now=datetime(2026, 10, 13, 19, 0, tzinfo=KST))
    assert text.startswith("선선한 저녁이에요. 10월 13일 리포트예요.")
    assert text.index("날씨") < text.index("할 일") < text.index("관심 키워드 뉴스") and "브리핑" not in text


def test_normalize_prefs_is_safe():
    p = notify.normalize_prefs({"sections": ["news", "bogus", "news", "weather"], "todo_days": 99, "news_per_keyword": 0,
                                "greeting": "안녕\n\x00하세요" + "가" * 100, "emoji": "no", "evil": 1})
    assert p["sections"] == ["news", "weather"] and p["todo_days"] == 7 and p["news_per_keyword"] == 1
    assert p["greeting"].startswith("안녕 하세요") and len(p["greeting"]) == notify.GREETING_MAX and p["emoji"] is True and "evil" not in p
    assert notify.normalize_prefs(None)["sections"] == notify.DEFAULT_SECTIONS
    assert notify.normalize_prefs({"sections": ["briefing"]})["briefing_offer"] is False


def test_custom_sections_order_greeting_and_style(quiet):
    db, _ = quiet
    prefs = {"sections": ["news", "weather"], "greeting": "오늘도 화이팅!", "playlist": False, "news_summary": False,
             "links": False, "emoji": False}
    text = notify.morning_report(UID, datetime(2026, 11, 13).date(), prefs=prefs)
    assert text.startswith("오늘도 화이팅! 11월 13일 리포트예요.")
    assert text.index("관심 키워드 뉴스") < text.index("날씨") and "할 일" not in text and "플레이리스트" not in text
    assert "https://n/1" not in text and "↳" not in text and "📰" not in text and "🌤" not in text
    assert "모두 껐어요" in notify.morning_report(UID, datetime(2026, 11, 13).date(), prefs={"sections": []})


def test_prefs_api_and_reminder_prefix(quiet):
    db, sent = quiet
    assert c.patch("/notify/report", headers=H, json={"sections": ["news"]}).status_code == 409  # 연결 전
    _link(db)
    r = c.patch("/notify/report", headers=H, json={"sections": ["exams", "news"], "todo_days": 7, "reminder_prefix": "🔔"}).json()
    assert r["sections"] == ["exams", "news"] and r["todo_days"] == 7
    assert c.get("/notify/telegram", headers=H).json()["report"]["reminder_prefix"] == "🔔"
    assert c.patch("/notify/report", headers=H, json={"todo_days": 8}).status_code == 422
    db.t["reminders"].append({"id": 1, "user_id": UID, "title": "접수", "remind_at": "2026-11-13T10:00:00+09:00", "sent_at": None})
    notify.tick(datetime(2026, 11, 13, 7, 0, tzinfo=KST) + timedelta(hours=4))
    assert (777, "🔔 접수") in sent


def test_old_db_without_prefs_column_still_sends(quiet, monkeypatch):
    """마이그레이션 전: report_prefs·report_state 열이 없어 DB가 오류를 내도 기본 리포트를 보낸다."""
    db, sent = quiet
    _link(db)
    real = nc._db
    def old_db(method, path, **kw):
        if "report_" in path or "report_" in str(kw.get("json")):
            raise users.UserError(503, "column does not exist")
        return real(method, path, **kw)
    monkeypatch.setattr(nc, "_db", old_db)
    assert notify.tick(datetime(2026, 11, 13, 8, 1, tzinfo=KST))["morning"] == 1 and "11월 13일 리포트" in sent[-1][1]


def test_request_by_rules_when_no_dify(quiet):
    db, sent = quiet
    _link(db)
    r = c.post("/notify/report/request", headers=H, json={"text": "뉴스는 빼 줘"}).json()
    assert "news" not in r["report"]["sections"] and r["changes"] and r["report"]["request"] == "뉴스는 빼 줘"
    r = c.post("/notify/report/request", headers=H, json={"text": "시험이랑 할 일만 보내줘"}).json()
    assert r["report"]["sections"] == ["todos", "exams"]
    r = c.post("/notify/report/request", headers=H, json={"text": "짧게, 이모지 빼고, 할 일은 7일 안까지"}).json()["report"]
    assert r["news_per_keyword"] == 1 and not r["news_summary"] and not r["emoji"] and r["todo_days"] == 7
    # 화면에서 저장해도 마지막 요청 문장은 남는다
    assert c.patch("/notify/report", headers=H, json={}).json()["request"] == "짧게, 이모지 빼고, 할 일은 7일 안까지"


def test_request_by_dify(quiet, monkeypatch):
    from app import briefing as B
    db, _ = quiet
    _link(db)
    monkeypatch.setattr(B, "_ask_dify", lambda u, q, timeout=60: '{"sections": ["exams", "news", "briefing"], "greeting": "", '
                                                                 '"news_per_keyword": 2, "hack": true}')
    r = c.post("/notify/report/request", headers=H, json={"text": "시험 먼저, 뉴스 2개씩, 페이퍼클립 브리핑도 붙여줘"}).json()
    assert r["report"]["sections"] == ["exams", "news", "briefing"] and r["report"]["news_per_keyword"] == 2
    assert r["report"]["briefing_offer"] is False and "hack" not in r["report"]
    assert any("주간 브리핑" in x for x in r["changes"])


def test_bot_free_text_and_briefing_reply(quiet):
    db, sent = quiet
    hook("뉴스 빼줘")
    assert "먼저 연결" in sent[-1][1]
    _link(db)
    hook("뉴스 빼줘")
    assert "바꿨어요" in sent[-1][1] and "news" not in notify.get_prefs(UID)["sections"]
    hook("오늘 날씨 어때?")  # 리포트와 관계없는 말 (켜고 끄는 말이 없음)
    assert "알아듣지 못했어요" in sent[-1][1]
    hook("브리핑 받기")
    assert "briefing" in notify.get_prefs(UID)["sections"] and "붙여 드릴게요" in sent[-1][1]
    hook("브리핑 안 받기")
    p = notify.get_prefs(UID)
    assert "briefing" not in p["sections"] and p["briefing_offer"] is False


BR = {"user_id": UID, "field_id": "f1", "base_date": "2026-11-10", "notice": None,
      "picks": [{"title": f"추천 {i}", "url": f"https://b/{i}", "why": "관심 항목과 관련"} for i in range(5)]}


def test_briefing_offered_weekly_when_not_mentioned(quiet):
    db, _ = quiet
    _link(db)
    day = datetime(2026, 11, 13).date()
    assert "💡" not in notify.morning_report(UID, day)  # 받을 브리핑이 없으면 제안하지 않음
    db.t["briefings"].append(dict(BR))
    db.t["fields"].append({"id": "f1", "name": "AI·개발"})
    assert "브리핑 받기" in notify.morning_report(UID, day, record=False)  # 보내 보기는 기록하지 않음
    assert "브리핑 받기" in notify.morning_report(UID, day)
    assert "브리핑 받기" not in notify.morning_report(UID, day + timedelta(days=3))  # 주 1회
    db.t["briefings"].append({**BR, "base_date": "2026-11-17"})
    assert "브리핑 받기" in notify.morning_report(UID, day + timedelta(days=7))
    db.t["telegram_links"][0]["report_prefs"] = {"briefing_offer": False}  # 안 받는다고 했으면 더 묻지 않음
    assert "브리핑 받기" not in notify.morning_report(UID, day + timedelta(days=14))


def test_briefing_section_sent_once_per_new_week(quiet):
    db, _ = quiet
    _link(db, report_prefs={"sections": ["briefing"]})
    db.t["briefings"].append(dict(BR))
    db.t["fields"].append({"id": "f1", "name": "AI·개발"})
    day = datetime(2026, 11, 13).date()
    text = notify.morning_report(UID, day)
    assert "이번 주 관심 분야 브리핑 (11/10 기준)" in text and "[AI·개발]" in text and "추천 2" in text and "추천 3" not in text
    assert "↳ 관심 항목과 관련" in text and "https://b/0" in text and "💡" not in text
    assert "추천 0" not in notify.morning_report(UID, day + timedelta(days=1))  # 같은 주 브리핑은 한 번만
    db.t["briefings"].append({**BR, "base_date": "2026-11-17", "picks": [{"title": "새 주 추천", "url": "javascript:x"}]})
    text = notify.morning_report(UID, day + timedelta(days=4))
    assert "새 주 추천" in text and "javascript" not in text


def test_send_test_cooldown(quiet):
    db, sent = quiet
    assert c.post("/notify/test", headers=H).status_code == 409
    _link(db)
    assert c.post("/notify/test", headers=H).json() == {"sent": True} and sent[-1][0] == 777
    assert c.post("/notify/test", headers=H).status_code == 429
