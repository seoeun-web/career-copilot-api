"""텔레그램 알림: 계정 연결, 예약 알림(할 일 시각), 매일 아침 리포트.

- 연결: 설정 화면의 링크(t.me/<봇>?start=<코드>)로 봇을 열고 시작하면, 봇 웹훅이 코드를 검증해 chat_id를 저장한다.
  코드는 30분짜리 서명 값이라(에이전트 토큰과 같은 비밀값에서 용도별 키) 남의 계정에 연결할 수 없다.
- 시각 맞춰 보내기: Supabase pg_cron이 1분마다 POST /cron/tick 을 부른다 (Vercel 무료 크론은 하루 1번뿐).
- 저장: telegram_links·reminders (RLS on, 정책 없음 = 서버 service role만). 토큰·키는 환경변수에만.
키: TELEGRAM_BOT_TOKEN, TELEGRAM_BOT_USERNAME, CRON_SECRET, AGENT_TOKEN_SECRET (웹훅 비밀값은 여기서 용도별로 계산).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import time
import uuid
from datetime import date, datetime, timedelta
from itertools import zip_longest

import httpx

from app import notion_connect as nc
from app.sources import KST
from app.users import User, UserError, _env

CODE_TTL = 30 * 60
MAX_PENDING = 100
LINKS, REMINDERS = "telegram_links", "reminders"


# ---------- 연결 코드 (t.me 시작 파라미터: 64자 이내, A-Z a-z 0-9 _ -) ----------
def _key() -> bytes:
    return hmac.new(_env("AGENT_TOKEN_SECRET").encode(), b"telegram-link", hashlib.sha256).digest()


def webhook_secret() -> str:
    """setWebhook의 secret_token (텔레그램 규칙: 1~256자, A-Z a-z 0-9 _ -). 따로 환경변수를 두지 않는다."""
    return hmac.new(_env("AGENT_TOKEN_SECRET").encode(), b"telegram-webhook", hashlib.sha256).hexdigest()


def setup_webhook(base_url: str) -> dict:
    """서버가 자기 봇 토큰으로 웹훅을 등록 (토큰이 서버 밖으로 나가지 않게). 봇 이름도 확인해 돌려준다."""
    token = _env("TELEGRAM_BOT_TOKEN")
    api = f"https://api.telegram.org/bot{token}"
    try:
        me = httpx.get(f"{api}/getMe", timeout=10).json()
        r = httpx.post(f"{api}/setWebhook", timeout=10, json={"url": f"{base_url}/telegram/webhook", "secret_token": webhook_secret(),
                                                               "allowed_updates": ["message"], "drop_pending_updates": True}).json()
    except (httpx.HTTPError, ValueError):
        raise UserError(502, "텔레그램에 연결하지 못함")
    if not me.get("ok") or not r.get("ok"):
        raise UserError(502, f"텔레그램 설정 실패: {(me if not me.get('ok') else r).get('description', '')[:120]}")
    return {"bot": me["result"].get("username"), "webhook": r.get("description")}


def link_code(user_id: str, now: float | None = None) -> str:
    body = uuid.UUID(user_id).bytes + struct.pack(">I", int((now or time.time()) + CODE_TTL))
    sig = hmac.new(_key(), body, hashlib.sha256).digest()[:12]
    return base64.urlsafe_b64encode(body + sig).rstrip(b"=").decode()  # 43자


def verify_code(code: str, now: float | None = None) -> str | None:
    try:
        raw = base64.urlsafe_b64decode(code + "=" * (-len(code) % 4))
    except ValueError:
        return None
    if len(raw) != 32:
        return None
    body, sig = raw[:20], raw[20:]
    if not hmac.compare_digest(sig, hmac.new(_key(), body, hashlib.sha256).digest()[:12]):
        return None
    if struct.unpack(">I", body[16:])[0] < (now or time.time()):
        return None
    return str(uuid.UUID(bytes=body[:16]))


# ---------- 텔레그램 ----------
def send(chat_id: int, text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        return False
    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=10,
                       json={"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True})
    except httpx.HTTPError:
        return False
    return r.status_code == 200


# ---------- 관리자 요약 (주간 점검이 숫자·링크만 보냄) ----------
ADMIN_MAX = 1000
# 내부 주소·키처럼 보이는 것은 텔레그램으로 내보내지 않는다 (보내는 쪽 실수 방지)
_ADMIN_BLOCK = ("localhost", "127.0.0.1", "0.0.0.0", "192.168.", "10.0.", "::1", "sk-", "app-", "Bearer ", "CCPY-")


def admin_summary(text: str) -> bool:
    """ADMIN_USER_ID(운영자 Supabase user id)의 연결된 텔레그램 채팅으로 보낸다."""
    uid = os.environ.get("ADMIN_USER_ID", "")
    if not uid:
        raise UserError(503, "ADMIN_USER_ID가 설정되지 않음")
    if any(b in text for b in _ADMIN_BLOCK):
        raise UserError(400, "내부 주소나 키로 보이는 값이 들어 있어 보내지 않음")
    rows = nc._db("GET", f"{LINKS}?user_id=eq.{uid}&select=chat_id") or []
    if not rows:
        raise UserError(404, "운영자 텔레그램이 연결되어 있지 않음")
    return send(rows[0]["chat_id"], text)


def handle_update(update: dict) -> None:
    """봇이 받은 메시지: "/start <코드>" 연결, "/stop" 해제. 그 밖에는 안내만."""
    msg = update.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or "").strip()
    if not chat_id or (msg.get("chat") or {}).get("type") != "private":
        return
    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        uid = verify_code(parts[1]) if len(parts) > 1 else None
        if not uid:
            send(chat_id, "커리어 코파일럿 설정 화면의 '텔레그램 연결' 버튼으로 다시 열어 주세요. (연결 링크는 30분 동안만 쓸 수 있어요)")
            return
        nc._db("DELETE", f"{LINKS}?chat_id=eq.{int(chat_id)}")  # 이 텔레그램 계정은 한 사용자에게만
        nc._db("POST", f"{LINKS}?on_conflict=user_id", json={"user_id": uid, "chat_id": int(chat_id)})
        send(chat_id, "연결됐어요. 할 일 알림과 매일 아침 리포트(기본 09:00)를 여기로 보내 드릴게요. 끊으려면 /stop")
    elif text.startswith("/stop"):
        nc._db("DELETE", f"{LINKS}?chat_id=eq.{int(chat_id)}")
        send(chat_id, "알림 연결을 끊었어요. 다시 받으려면 설정 화면에서 연결해 주세요.")
    else:
        send(chat_id, _reply_request(int(chat_id), text))


def _reply_request(chat_id: int, text: str) -> str:
    """연결된 사용자가 봇에 보낸 말: 브리핑 받기/안 받기, 그 밖에는 리포트를 바꾸는 요청으로 알아듣는다."""
    rows = nc._db("GET", f"{LINKS}?chat_id=eq.{chat_id}&select=user_id") or []
    if not rows:
        return "커리어 코파일럿 설정 화면의 '텔레그램 연결' 버튼으로 먼저 연결해 주세요."
    user = User(rows[0]["user_id"], "", None)
    t = text.replace(" ", "")
    if t in ("브리핑받기", "브리핑안받기"):
        cur = get_prefs(user.id)
        on = t == "브리핑받기"
        secs = [k for k in cur["sections"] if k != "briefing"] + (["briefing"] if on else [])
        set_prefs(user, {**cur, "sections": secs, "briefing_offer": False})
        return ("좋아요. 새 주간 브리핑이 나오면 리포트에 같이 붙여 드릴게요." if on
                else "알겠어요. 브리핑은 더 묻지 않을게요. 받고 싶어지면 '브리핑 받기'라고 보내 주세요.")
    try:
        got = apply_request(user, text)
    except UserError as e:
        return e.message
    if not got["changes"]:
        return ("리포트를 어떻게 바꿀지 알아듣지 못했어요. 예: '뉴스는 빼고 시험 일정 먼저', '짧게 보내 줘', '할 일은 7일 안까지'. "
                "질문은 커리어 코파일럿 홈페이지에서 해 주세요.")
    return "리포트를 이렇게 바꿨어요.\n" + "\n".join(f"· {c}" for c in got["changes"]) + "\n내일 리포트부터 적용돼요."


# ---------- 사용자 설정 ----------
def status(user: User) -> dict:
    rows = nc._db("GET", f"{LINKS}?user_id=eq.{user.id}&select=morning_on,morning_time,linked_at") or []
    bot = os.environ.get("TELEGRAM_BOT_USERNAME", "").lstrip("@")
    out = {"configured": bool(bot and os.environ.get("TELEGRAM_BOT_TOKEN")), "linked": bool(rows)}
    if rows:
        out.update(morning_on=rows[0]["morning_on"], morning_time=rows[0]["morning_time"][:5], linked_at=rows[0]["linked_at"])
        out["report"] = get_prefs(user.id)
    elif out["configured"]:
        out["link_url"] = f"https://t.me/{bot}?start={link_code(user.id)}"
    return out


def unlink(user: User) -> None:
    nc._db("DELETE", f"{LINKS}?user_id=eq.{user.id}")


def set_morning(user: User, on: bool, at: str) -> dict:
    datetime.strptime(at, "%H:%M")  # 형식 확인 (ValueError → 422)
    rows = nc._db("PATCH", f"{LINKS}?user_id=eq.{user.id}", json={"morning_on": on, "morning_time": at}) or []
    if not rows:
        raise UserError(409, "텔레그램을 먼저 연결해 주세요")
    return status(user)


# ---------- 예약 알림 ----------
def add_reminder(user: User, title: str, remind_at: datetime, now: datetime | None = None) -> dict:
    title = " ".join((title or "").split())
    if not 2 <= len(title) <= 200:  # DB 제약과 같게 (reminders.title 2~200자)
        raise UserError(400, "알림 내용은 2~200자로 적어 주세요")
    if remind_at.tzinfo is None:
        remind_at = remind_at.replace(tzinfo=KST)
    if remind_at <= (now or datetime.now(KST)):
        raise UserError(400, "알림 시각은 지금보다 뒤여야 해요")
    if not nc._db("GET", f"{LINKS}?user_id=eq.{user.id}&select=user_id"):
        raise UserError(409, "설정에서 텔레그램을 먼저 연결해 주세요")
    pending = nc._db("GET", f"{REMINDERS}?user_id=eq.{user.id}&sent_at=is.null&select=id") or []
    if len(pending) >= MAX_PENDING:
        raise UserError(400, f"보내지 않은 알림은 {MAX_PENDING}개까지예요")
    rows = nc._db("POST", REMINDERS, json={"user_id": user.id, "title": title, "remind_at": remind_at.isoformat()}) or [{}]
    return {k: rows[0].get(k) for k in ("id", "title", "remind_at")}


def list_reminders(user: User) -> list[dict]:
    return nc._db("GET", f"{REMINDERS}?user_id=eq.{user.id}&sent_at=is.null&select=id,title,remind_at&order=remind_at.asc") or []


def delete_reminder(user: User, rid: int) -> None:
    nc._db("DELETE", f"{REMINDERS}?user_id=eq.{user.id}&id=eq.{int(rid)}")


# ---------- 매일 아침 리포트 ----------
NEWS_PER_KEYWORD, NEWS_KEYWORDS = 3, 3  # 검색어 3개, 검색어마다 3건(기본, 설정에서 1~5) (한 줄 요약과 함께)


def news_keywords(user_id: str) -> list[str]:
    """아침 뉴스 검색어: 브리핑 관심 항목을 분야 순서(position)대로 번갈아 3개 (분야마다 하나씩은 들어가게).
    없으면 예전 뉴스 키워드(user_keywords), 그것도 없으면 '취업'."""
    rows = sorted(nc._db("GET", f"user_interests?user_id=eq.{user_id}&select=items,position&order=position.asc") or [],
                  key=lambda r: r.get("position") or 1)
    picked = list(dict.fromkeys(i for col in zip_longest(*(r["items"] for r in rows)) for i in col if i))[:NEWS_KEYWORDS]
    if picked:
        return picked
    # shortcut: user_keywords 정리(홈페이지 7번) 전까지만 쓰는 예전 경로
    old = nc._db("GET", f"user_keywords?user_id=eq.{user_id}&select=keyword&order=created_at.asc&limit={NEWS_KEYWORDS}") or []
    return [r["keyword"] for r in old] or ["취업"]


# ---------- 리포트 꾸미기 (telegram_links.report_prefs·report_state, jsonb) ----------
# 칸 이름. 사용자가 고른 순서대로, 고른 칸만 보낸다. 값이 없거나 이상하면 기본값 = 예전과 같은 리포트.
# briefing = Paperclip 에이전트팀이 만든 주간 관심 분야 브리핑(briefings 표). 기본은 꺼 두고, 사용자가 말한 적이 없으면 주 1회 제안한다.
SECTIONS = ("weather", "todos", "reminders", "exams", "news", "briefing")
SECTION_NAMES = {"weather": "날씨", "todos": "할 일", "reminders": "오늘 알림", "exams": "시험 일정 변경",
                 "news": "관심 키워드 뉴스", "briefing": "주간 브리핑(Paperclip)"}
DEFAULT_SECTIONS = ["weather", "todos", "reminders", "exams", "news"]
DEFAULT_PREFS = {
    "greeting": "",                       # 비우면 보내는 시각·계절·날씨에 맞춘 인사 (예: 선선한 저녁이에요)
    "sections": DEFAULT_SECTIONS,         # 보낼 칸과 순서
    "playlist": True,                     # 날씨 칸의 추천 플레이리스트
    "todo_days": 3,                       # 할 일: 오늘부터 며칠 안 (0~7)
    "news_per_keyword": NEWS_PER_KEYWORD,  # 검색어마다 기사 수 (1~5)
    "news_summary": True,                 # 기사 한 줄 요약
    "links": True,                        # 기사·공지 주소
    "emoji": True,                        # 칸 제목의 이모지
    "reminder_prefix": "⏰ 알림:",         # 시각 맞춰 오는 할 일 알림의 머리말
    "briefing_offer": True,               # 브리핑을 아직 켜지도 끄지도 않았으면 제안 (말한 적이 있으면 False)
    "request": "",                        # 마지막으로 말로 요청한 내용 (화면에 보여 주기용)
}
GREETING_MAX, PREFIX_MAX, REQUEST_MAX, TEST_COOLDOWN = 60, 20, 300, 120
OFFER_EVERY_DAYS, BRIEFING_PICKS, BRIEFING_FRESH_DAYS = 7, 3, 7
_EMOJI = ("🌤", "🎧", "📋", "⏰", "📝", "📰", "🗞", "💡")


def _clean_text(v, limit: int, default: str) -> str:
    """한 줄, 제어문자 없이, 길이 제한. 문자열이 아니면 기본값 (빈 문자열은 사용자가 비운 것이라 그대로 둔다)."""
    if not isinstance(v, str):
        return default
    v = " ".join("".join(ch if ch.isprintable() else " " for ch in v).split())
    return v[:limit]


def normalize_prefs(raw) -> dict:
    """저장된 값이나 화면·요청에서 온 값을 안전한 설정으로. 모르는 키는 버리고, 범위를 벗어나면 가까운 값으로."""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULT_PREFS, sections=list(DEFAULT_SECTIONS))
    for k, limit in (("greeting", GREETING_MAX), ("reminder_prefix", PREFIX_MAX), ("request", REQUEST_MAX)):
        out[k] = _clean_text(raw.get(k), limit, DEFAULT_PREFS[k])
    if isinstance(raw.get("sections"), list):
        out["sections"] = list(dict.fromkeys(x for x in raw["sections"] if x in SECTIONS))
    for k in ("playlist", "news_summary", "links", "emoji", "briefing_offer"):
        if isinstance(raw.get(k), bool):
            out[k] = raw[k]
    if "briefing" in out["sections"]:
        out["briefing_offer"] = False
    for k, lo, hi in (("todo_days", 0, 7), ("news_per_keyword", 1, 5)):
        v = raw.get(k)
        if isinstance(v, int) and not isinstance(v, bool):
            out[k] = min(hi, max(lo, v))
    return out


def _link_row(user_id: str, cols: str) -> dict:
    """telegram_links 한 줄의 일부 열. 열이 아직 없거나(마이그레이션 전) 읽지 못하면 {} (리포트가 멈추지 않게)."""
    try:
        rows = nc._db("GET", f"{LINKS}?user_id=eq.{user_id}&select={cols}") or []
    except Exception:
        rows = []
    return rows[0] if rows else {}


def get_prefs(user_id: str) -> dict:
    return normalize_prefs(_link_row(user_id, "report_prefs").get("report_prefs"))


def _save_state(user_id: str, state: dict) -> None:
    try:
        nc._db("PATCH", f"{LINKS}?user_id=eq.{user_id}", json={"report_state": state})
    except Exception:
        pass  # 상태를 못 남기면 다음 날 한 번 더 보일 뿐


def set_prefs(user: User, raw: dict) -> dict:
    prefs = normalize_prefs(raw)
    rows = nc._db("PATCH", f"{LINKS}?user_id=eq.{user.id}", json={"report_prefs": prefs}) or []
    if not rows:
        raise UserError(409, "텔레그램을 먼저 연결해 주세요")
    return prefs


# ---------- 말로 한 요청 → 설정 ----------
_REQ_SECTION_WORDS = {  # 요청 문장에서 칸을 찾는 말 (Dify가 없을 때 쓰는 규칙)
    "weather": ("날씨",), "todos": ("할 일", "할일", "투두", "todo"), "reminders": ("알림",),
    "exams": ("시험",), "news": ("뉴스", "기사"), "briefing": ("브리핑", "페이퍼클립", "paperclip", "주간 소식"),
}
_REQ_OFF = ("빼", "끄", "꺼", "없이", "안 받", "안받", "제외", "필요 없", "필요없", "싫", "그만")
_REQ_ON = ("넣어", "추가", "받을래", "받고 싶", "받아 볼", "받아볼", "켜", "보내 줘", "보내줘", "붙여", "같이", "받기")
REQUEST_PROMPT = ("도구를 쓰지 말고 답해. 사용자가 매일 텔레그램으로 받는 리포트를 어떻게 바꾸고 싶은지 말한 문장이다. "
                  "지금 설정과 요청을 보고, 바꿀 설정만 담은 JSON 객체 하나로만 답해. 쓸 수 있는 키: "
                  "sections(보낼 칸을 보낼 순서대로 모두 나열: weather 날씨, todos 할 일, reminders 오늘 알림, exams 시험 일정 변경, "
                  "news 관심 키워드 뉴스, briefing Paperclip 주간 관심 분야 브리핑), greeting(첫 줄 인사 문장, 시각에 맞춘 자동 인사로 "
                  "돌리려면 빈 문자열), playlist·news_summary·links·emoji(참/거짓), todo_days(0~7), news_per_keyword(1~5), "
                  "reminder_prefix(할 일 알림 앞에 붙는 말, 20자 이내). 요청이 리포트와 관계없으면 {}로 답해.\n\n")


def _rule_request(text: str, cur: dict) -> dict:
    """Dify 없이 알아들을 수 있는 요청만: 칸 켜고 끄기, '~만', 짧게, 이모지, 할 일 며칠, 뉴스 몇 개."""
    import re
    t = text.lower()
    patch: dict = {}
    hit = [k for k, words in _REQ_SECTION_WORDS.items() if any(w in t for w in words)]
    secs = list(cur["sections"])
    if hit and re.search(r"(" + "|".join(sum((list(_REQ_SECTION_WORDS[k]) for k in hit), [])) + r")\s*만", t):
        secs = [k for k in SECTIONS if k in hit]
    elif hit and any(w in t for w in _REQ_OFF):
        secs = [k for k in secs if k not in hit]
    elif hit and any(w in t for w in _REQ_ON):
        secs += [k for k in hit if k not in secs]
    if secs != cur["sections"]:
        patch["sections"] = secs
    if any(w in t for w in ("짧게", "간단히", "간단하게", "요약만")):
        patch.update(playlist=False, news_summary=False, news_per_keyword=1)
    if "이모지" in t or "이모티콘" in t:
        patch["emoji"] = not any(w in t for w in _REQ_OFF)
    m = re.search(r"(\d)\s*일", t)
    if m and ("할 일" in t or "할일" in t):
        patch["todo_days"] = int(m.group(1))
    m = re.search(r"(\d)\s*(개|건)", t)
    if m and ("뉴스" in t or "기사" in t):
        patch["news_per_keyword"] = int(m.group(1))
    return patch


def apply_request(user: User, text: str) -> dict:
    """말로 한 요청을 설정으로 바꿔 저장한다. Dify가 있으면 Dify에, 없거나 답이 형식에 안 맞으면 규칙으로.
    돌려주는 것: 새 설정, 바뀐 점(사람이 읽는 문장 목록)."""
    from app import briefing as B
    text = _clean_text(text, REQUEST_MAX, "")
    if len(text) < 2:
        raise UserError(400, "원하는 리포트를 2자 이상 적어 주세요")
    if not _link_row(user.id, "user_id"):
        raise UserError(409, "텔레그램을 먼저 연결해 주세요")
    cur = get_prefs(user.id)
    shown = {k: cur[k] for k in DEFAULT_PREFS if k not in ("briefing_offer", "request")}
    got = B._json_in(B._ask_dify(user, REQUEST_PROMPT + f"지금 설정: {json.dumps(shown, ensure_ascii=False)}\n요청: {text}", timeout=45), "{", "}")
    patch = {k: v for k, v in got.items() if k in DEFAULT_PREFS and k not in ("briefing_offer", "request")} if isinstance(got, dict) else None
    if patch is None:
        patch = _rule_request(text, cur)
    new = normalize_prefs({**cur, **patch, "request": text})
    if any(w in text.lower() for w in _REQ_SECTION_WORDS["briefing"]):
        new["briefing_offer"] = False  # 브리핑을 켜든 끄든 말했으면 더 제안하지 않는다
    changes = describe_changes(cur, new)
    set_prefs(user, new)
    return {"report": new, "changes": changes}


def describe_changes(old: dict, new: dict) -> list[str]:
    out = []
    if old["sections"] != new["sections"]:
        out.append("보낼 칸: " + (" → ".join(SECTION_NAMES[k] for k in new["sections"]) or "없음"))
    if old["greeting"] != new["greeting"]:
        out.append(f"인사: {new['greeting']}" if new["greeting"] else "인사: 보내는 시각에 맞춰 자동으로")
    for k, on, off in (("playlist", "플레이리스트 넣기", "플레이리스트 빼기"), ("news_summary", "기사 한 줄 요약 넣기", "기사 한 줄 요약 빼기"),
                       ("links", "주소 넣기", "주소 빼기"), ("emoji", "이모지 넣기", "이모지 빼기")):
        if old[k] != new[k]:
            out.append(on if new[k] else off)
    if old["todo_days"] != new["todo_days"]:
        out.append("할 일: " + ("오늘만" if new["todo_days"] == 0 else f"{new['todo_days']}일 안"))
    if old["news_per_keyword"] != new["news_per_keyword"]:
        out.append(f"뉴스: 키워드마다 {new['news_per_keyword']}건")
    if old["reminder_prefix"] != new["reminder_prefix"]:
        out.append(f"할 일 알림 머리말: {new['reminder_prefix'] or '(없음)'}")
    return out


def send_test(user: User, now: datetime | None = None) -> dict:
    """설정 화면의 '지금 보내 보기': 지금 설정으로 리포트를 한 번 보낸다. 뉴스·요약 호출이 들어 있어 2분에 한 번만.
    시험해 보는 것이라 브리핑 제안·보낸 기록은 남기지 않는다."""
    now = (now or datetime.now(KST)).astimezone(KST)
    row = _link_row(user.id, "chat_id,test_sent_at")
    if not row:
        raise UserError(409, "텔레그램을 먼저 연결해 주세요")
    last = row.get("test_sent_at")
    if last and now - datetime.fromisoformat(last) < timedelta(seconds=TEST_COOLDOWN):
        raise UserError(429, "보내 보기는 2분에 한 번만 할 수 있어요")
    nc._db("PATCH", f"{LINKS}?user_id=eq.{user.id}", json={"test_sent_at": now.isoformat()})
    if not send(row["chat_id"], morning_report(user.id, now.date(), now=now, record=False)):
        raise UserError(502, "텔레그램으로 보내지 못했어요")
    return {"sent": True}


# ---------- 인사: 보내는 시각·계절·날씨에 맞춰 ----------
_TIME_OF_DAY = ((5, 11, "아침"), (11, 14, "점심"), (14, 18, "오후"), (18, 22, "저녁"))  # 나머지는 밤
_SEASON = {12: "겨울", 1: "겨울", 2: "겨울", 3: "봄", 4: "봄", 5: "봄", 6: "여름", 7: "여름", 8: "여름", 9: "가을", 10: "가을", 11: "가을"}
_GREETINGS = {
    "아침": {"봄": "포근한 아침이에요.", "여름": "상쾌한 아침이에요.", "가을": "선선한 아침이에요.", "겨울": "쌀쌀한 아침이에요. 따뜻하게 입으세요."},
    "점심": {"봄": "햇살 좋은 점심이에요.", "여름": "더운 점심이에요. 물 자주 드세요.", "가을": "맑은 점심이에요.", "겨울": "따뜻한 점심 드셨어요?"},
    "오후": {"봄": "나른한 오후예요.", "여름": "무더운 오후예요.", "가을": "선선한 오후예요.", "겨울": "포근한 오후 보내고 계세요?"},
    "저녁": {"봄": "포근한 저녁이에요.", "여름": "시원한 저녁 보내세요.", "가을": "선선한 저녁이에요.", "겨울": "추운 저녁이에요. 따뜻하게 쉬세요."},
    "밤": {"봄": "고요한 밤이에요.", "여름": "열대야 조심하세요, 늦은 밤이에요.", "가을": "선선한 밤이에요.", "겨울": "추운 밤이에요. 푹 쉬세요."},
}


def time_greeting(now: datetime, weather: dict | None = None) -> str:
    """보내는 시각(한국 시간)·계절, 그리고 날씨가 있으면 비·눈 소식을 반영한 짧은 인사."""
    h = now.astimezone(KST).hour
    part = next((name for lo, hi, name in _TIME_OF_DAY if lo <= h < hi), "밤")
    if weather:
        desc, rain = str(weather.get("desc") or ""), weather.get("rain") or 0
        if "눈" in desc:
            return f"눈 소식이 있는 {part}이에요. 길 조심하세요."
        if "비" in desc or (isinstance(rain, (int, float)) and rain >= 60):
            return f"비 소식이 있는 {part}이에요. 우산 챙기세요."
    return _GREETINGS[part][_SEASON[now.month]]


def morning_report(user_id: str, today: date, prefs: dict | None = None, now: datetime | None = None, record: bool = True) -> str:
    """날씨·추천 플레이리스트, N일 안 할 일(노션)·오늘 알림, 등록한 시험의 공식 일정 변경, 관심 키워드별 뉴스+한 줄 요약,
    (켜면) Paperclip 주간 브리핑. 사용자가 고른 칸만 고른 순서대로. 칸마다 따로 실패를 처리해서 한 칸이 안 돼도 나머지는 보낸다.
    record=False면 브리핑 제안·보낸 기록을 남기지 않는다 (보내 보기)."""
    prefs = normalize_prefs(prefs) if prefs is not None else get_prefs(user_id)
    now = (now or datetime.combine(today, datetime.min.time().replace(hour=9), KST)).astimezone(KST)
    user = User(user_id, "", None)
    state = dict(_link_row(user_id, "report_state").get("report_state") or {})
    ctx = {"token": [], "weather": [], "state": dict(state), "record": record}

    def notion_token():
        if not ctx["token"]:
            try:
                ctx["token"].append(nc.token_for(user))
            except Exception:
                ctx["token"].append(None)
        return ctx["token"][0]

    def weather():
        if not ctx["weather"]:
            from app import weather as W
            try:
                rows = nc._db("GET", f"user_settings?user_id=eq.{user_id}&select=region") or []
                ctx["weather"].append(W.today_weather(rows[0]["region"] if rows else None))
            except Exception:
                ctx["weather"].append(None)
        return ctx["weather"][0]

    ctx["notion_token"], ctx["get_weather"] = notion_token, weather
    greeting = prefs["greeting"] or time_greeting(now, weather() if "weather" in prefs["sections"] else None)
    lines = [f"{greeting} {today.month}월 {today.day}일 리포트예요."]
    builders = {"weather": _sec_weather, "todos": _sec_todos, "reminders": _sec_reminders, "exams": _sec_exams,
                "news": _sec_news, "briefing": _sec_briefing}
    for name in prefs["sections"]:
        part = builders[name](user, today, prefs, ctx)
        if part:
            lines.append(part)
    if len(lines) == 1:
        lines.append("\n오늘은 새로 알려 드릴 소식이 없어요." if prefs["sections"] else "\n(설정에서 리포트에 넣을 칸을 모두 껐어요)")
    offer = _briefing_offer(user, today, prefs, ctx)
    if offer:
        lines.append(offer)
    if record and ctx["state"] != state:
        _save_state(user_id, ctx["state"])
    text = "\n".join(lines)
    if not prefs["emoji"]:
        for e in _EMOJI:
            text = text.replace(e + " ", "")
    return text


def _latest_briefings(user_id: str, today: date) -> list[dict]:
    """분야마다 가장 최근 주간 브리핑 (최근 BRIEFING_FRESH_DAYS일 안). 분야 이름은 fields 표에서."""
    since = (today - timedelta(days=BRIEFING_FRESH_DAYS)).isoformat()
    rows = nc._db("GET", f"briefings?user_id=eq.{user_id}&base_date=gte.{since}&select=field_id,base_date,picks,notice"
                         "&order=base_date.desc&limit=20") or []
    latest: dict = {}
    for r in sorted(rows, key=lambda r: r["base_date"], reverse=True):
        latest.setdefault(r["field_id"], r)
    if not latest:
        return []
    names = {f["id"]: f["name"] for f in nc._db("GET", "fields?select=id,name") or []}
    order = {r["field_id"]: r.get("position") or 9
             for r in nc._db("GET", f"user_interests?user_id=eq.{user_id}&select=field_id,position") or []}
    return [{**r, "field_name": names.get(f, "관심 분야")} for f, r in sorted(latest.items(), key=lambda x: order.get(x[0], 9))]


def _sec_briefing(user, today, prefs, ctx) -> str:
    """Paperclip 주간 브리핑. 새 주 브리핑이 나온 날 한 번 보낸다 (매일 같은 추천을 되풀이하지 않게)."""
    try:
        rows = _latest_briefings(user.id, today)
    except Exception:
        return "\n🗞 주간 브리핑: 불러오지 못했어요"
    if not rows:
        return "\n🗞 주간 브리핑: 최근 1주일 안에 나온 브리핑이 없어요 (홈페이지 '내 소식'에서 관심 분야를 정하면 매주 만들어져요)"
    newest = max(r["base_date"] for r in rows)
    if newest <= (ctx["state"].get("briefing_sent") or ""):
        return ""  # 이번 주 브리핑은 이미 보냈다
    out = []
    for r in rows:
        out.append(f"\n[{r['field_name']}]")
        picks = [p for p in r.get("picks") or [] if isinstance(p, dict) and p.get("title")][:BRIEFING_PICKS]
        if not picks:
            out.append(f"\n· {r['notice']}: 이번 주에는 추천을 고르지 못했어요" if r.get("notice") else "\n· 이번 주는 관련 소식이 없어요")
        for p in picks:
            url = p.get("url") if str(p.get("url") or "").startswith(("https://", "http://")) else None
            out.append(f"\n· {p['title']}" + (f"\n  ↳ {p['why']}" if p.get("why") else "") + (f"\n  {url}" if url and prefs["links"] else ""))
    ctx["state"]["briefing_sent"] = newest
    return f"\n🗞 이번 주 관심 분야 브리핑 ({newest[5:].replace('-', '/')} 기준)" + "".join(out)


def _briefing_offer(user, today, prefs, ctx) -> str:
    """브리핑을 켜지도 끄지도 않은 사용자에게, 받을 브리핑이 있을 때만 주 1회 제안한다."""
    if not prefs["briefing_offer"] or "briefing" in prefs["sections"]:
        return ""
    last = ctx["state"].get("offered_on")
    if last and (today - date.fromisoformat(last)).days < OFFER_EVERY_DAYS:
        return ""
    try:
        if not _latest_briefings(user.id, today):
            return ""
    except Exception:
        return ""
    if ctx["record"]:
        ctx["state"]["offered_on"] = today.isoformat()
    return ("\n💡 Paperclip 에이전트팀이 관심 분야 소식을 골라 만든 주간 브리핑도 이 리포트에 같이 받아 보시겠어요? "
            "받으려면 여기에 '브리핑 받기', 그만 물어보려면 '브리핑 안 받기'라고 보내 주세요.")


def _sec_weather(user, today, prefs, ctx) -> str:
    from app import weather as W
    try:
        w = ctx["get_weather"]()
        if w is None:
            raise RuntimeError("weather")
        out = f"\n🌤 날씨 ({w['region']}): {w['desc']}, {w['min']}~{w['max']}°C, 강수 확률 {w['rain']}%"
        if prefs["playlist"]:
            out += f"\n🎧 추천 플레이리스트: {w['mood']}" + "".join(f"\n· {n}: {u}" for n, u in W.playlist_links(w["mood"]))
        return out
    except Exception:
        return "\n🌤 날씨: 불러오지 못했어요"


def _sec_todos(user, today, prefs, ctx) -> str:
    from app import exams as EX
    from app import notion_todos as todo
    days = prefs["todo_days"]
    label = "오늘" if days == 0 else f"{days}일 안"
    token = ctx["notion_token"]()
    if token is None:
        return "\n📋 할 일: 노션이 연결되지 않았어요"
    # 할 일 DB(웹에서 적은 것) + 일정 DB의 할 일(에이전트가 저장, 구분이 시험 쪽이 아닌 것). 한쪽이 실패해도 다른 쪽은 보낸다.
    lo, hi = today.isoformat(), (today + timedelta(days=days)).isoformat()
    soon, failed = {}, 0
    try:
        for t in todo.list_todos(user, token).get("items", []):
            if not t["done"] and t.get("date") and lo <= t["date"] <= hi:
                soon.setdefault((t["date"], t["title"]), t["date"][5:].replace("-", "/"))
    except Exception:
        failed += 1
    try:
        for r in EX.list_records(user, token)["items"]:
            s, e = r["date"]["start"], r["date"]["end"]
            if not r["exam"] and s <= hi and e >= lo:  # 기간 일정은 창과 겹치면
                when = s[5:].replace("-", "/") + (f"~{e[5:].replace('-', '/')}" if e != s else "")
                soon.setdefault((max(s, lo), r["title"]), when)
    except Exception:
        failed += 1
    if failed == 2:
        return "\n📋 할 일: 노션에서 불러오지 못했어요"
    rows = [f"\n· {when} {title}" for (_, title), when in sorted(soon.items())[:8]]
    return (f"\n📋 해야 할 일 ({label})" + ("".join(rows) or "\n· 없어요")
            + ("\n· (일부를 노션에서 불러오지 못했어요)" if failed else ""))


def _sec_reminders(user, today, prefs, ctx) -> str:
    rem = nc._db("GET", f"{REMINDERS}?user_id=eq.{user.id}&sent_at=is.null&remind_at=lt.{(today + timedelta(days=1)).isoformat()}T00:00:00%2B09:00"
                        f"&select=title,remind_at&order=remind_at.asc") or []
    if not rem:
        return ""
    return "\n⏰ 오늘 알림" + "".join(f"\n· {datetime.fromisoformat(r['remind_at']).astimezone(KST):%H:%M} {r['title']}" for r in rem[:8])


def _sec_exams(user, today, prefs, ctx) -> str:
    from app import exams as EX
    from app import notice_watch as NW
    token = ctx["notion_token"]()
    if token is None:
        return ""  # 노션이 없으면 할 일 칸이 이미 안내한다 (예전과 같게)
    try:
        links = {}
        for e in EX.list_exams(user, token)["items"]:
            links.setdefault(e["title"], e.get("link"))
        names = list(links)[:EX.MAX_EXAMS]
        out = []
        for n in names:
            try:
                out += [f"\n· {c}" for c in EX.check(n, today)]
                if links[n] and not EX.covered(n):  # 공식 API가 다루지 않는 시험: 등록 링크의 공지 목록
                    r = NW.check(links[n], today)
                    if not r["watchable"]:
                        out.append(f"\n· {n}: 자동 감시 불가 — {r['reason']}")
                    out += [f"\n· {n} 새 공지: {x['title']}" + (f"\n  {x['url']}" if prefs["links"] else "") for x in r["new"][:5]]
            except Exception:
                out.append(f"\n· {n}: 일정·공지를 확인하지 못했어요")
        body = "".join(out) or ("\n· 바뀐 점 없어요" if names else "\n· 노션 '시험' 데이터베이스에 등록된 시험이 없어요")
        return "\n📝 등록한 시험 일정 변경" + body
    except Exception:
        return "\n📝 시험 일정: 노션에서 불러오지 못했어요"


def _sec_news(user, today, prefs, ctx) -> str:
    from app import news as NEWS
    per = prefs["news_per_keyword"]
    try:
        kws = news_keywords(user.id)
        groups, seen, failed = [], set(), 0
        for kw in kws:  # 키워드마다 N건, 앞 키워드에서 이미 고른 기사는 건너뛴다
            try:
                pool = NEWS.search_all(kw, 1)[0]
            except Exception:
                failed += 1
                groups.append((kw, None))
                continue
            picked = [n for n in pool if n["url"] not in seen][:per]
            seen.update(n["url"] for n in picked)
            groups.append((kw, picked))
        if failed == len(kws):
            raise RuntimeError("모든 키워드 검색 실패")  # '새 기사 없음'과 구분
        articles = [n for _, picked in groups for n in picked or []]
        one_line = _one_line_summaries(user, articles) if prefs["news_summary"] else [""] * len(articles)
        out, i = [], 0
        for kw, picked in groups:
            out.append(f"\n[{kw}]")
            if picked is None:
                out.append("\n· 불러오지 못했어요")
            for n in picked or []:
                out.append(f"\n· {n['title']}" + (f"\n  ↳ {one_line[i]}" if one_line[i] else "") + (f"\n  {n['url']}" if prefs["links"] else ""))
                i += 1
            if picked == []:
                out.append("\n· 어제 이후 새 기사가 없어요")
        return f"\n📰 관심 키워드 뉴스 ({', '.join(kws)})" + "".join(out)
    except Exception:
        return "\n📰 뉴스: 불러오지 못했어요"


SUMMARY_LINE = 70  # 한 줄 요약 최대 글자 수


def _excerpt(n: dict) -> str:
    """AI 요약이 없을 때: 네이버가 준 기사 발췌의 첫 문장을 한 줄로 (요약이 아니라 발췌)."""
    s = " ".join((n.get("summary") or "").split())
    s = s.split(". ")[0]
    return s if len(s) <= SUMMARY_LINE else s[:SUMMARY_LINE - 1] + "…"


def _one_line_summaries(user: User, articles: list[dict]) -> list[str]:
    """기사마다 한 줄 요약. Dify 에이전트에 제목·발췌만 주고 한 번에 묻는다 (본문을 읽거나 도구를 쓰지 않게).
    Dify가 없거나(DIFY_API_BASE·KEY), 꺼져 있거나(로컬 Dify + 임시 터널), 답이 형식에 안 맞으면 발췌로 대신한다."""
    fallback = [_excerpt(n) for n in articles]
    base, key = os.environ.get("DIFY_API_BASE", "").rstrip("/"), os.environ.get("DIFY_API_KEY", "")
    if not articles or not base or not key:
        return fallback
    from app import users
    listing = "\n".join(f"{i + 1}. {n['title']} — {n.get('summary') or ''}" for i, n in enumerate(articles))
    query = ("도구를 쓰지 말고, 아래 뉴스 기사들을 제목과 발췌만 보고 각각 40자 안팎 한국어 한 줄로 요약해. "
             "발췌에 없는 사실은 넣지 마. 다른 말 없이 JSON 문자열 배열 하나로만 답해 "
             f"(기사 {len(articles)}개, 순서 그대로).\n\n{listing}")
    try:
        r = httpx.post(f"{base}/chat-messages", timeout=60, headers={"Authorization": f"Bearer {key}"},
                       json={"query": query, "inputs": {"agent_token": users.make_agent_token(user)[0]},
                             "response_mode": "blocking", "user": user.id})
        r.raise_for_status()
        answer = r.json().get("answer", "")
        got = json.loads(answer[answer.index("["): answer.rindex("]") + 1])
    except Exception:
        return fallback
    if not isinstance(got, list) or len(got) != len(articles) or not all(isinstance(s, str) for s in got):
        return fallback
    out = []
    for s, fb in zip(got, fallback):
        s = " ".join(s.split())
        out.append((s if len(s) <= SUMMARY_LINE else s[:SUMMARY_LINE - 1] + "…") or fb)
    return out


# ---------- 1분마다 ----------
def tick(now: datetime | None = None) -> dict:
    """보낼 시각이 된 알림과, 아침 리포트 시각이 지난(오늘 아직 안 보낸) 사용자에게 보낸다."""
    now = (now or datetime.now(KST)).astimezone(KST)
    links = {r["user_id"]: r for r in nc._db("GET", f"{LINKS}?select=user_id,chat_id,morning_on,morning_time,last_morning_date") or []}
    sent = morning = 0
    due = nc._db("GET", f"{REMINDERS}?sent_at=is.null&remind_at=lte.{now.isoformat().replace('+', '%2B')}&select=id,user_id,title,remind_at&limit=200") or []
    prefixes: dict[str, str] = {}
    for r in due:
        link = links.get(r["user_id"])
        if link and r["user_id"] not in prefixes:
            prefixes[r["user_id"]] = get_prefs(r["user_id"])["reminder_prefix"]
        if link and send(link["chat_id"], " ".join(x for x in (prefixes.get(r["user_id"]), r["title"]) if x)):
            sent += 1
        # 연결이 끊겼거나 보내지 못해도 표시해 둔다 (1분마다 같은 알림을 다시 보내지 않게)
        nc._db("PATCH", f"{REMINDERS}?id=eq.{int(r['id'])}", json={"sent_at": now.isoformat()})
    today = now.date()
    for uid, link in links.items():
        if not link["morning_on"] or (link["last_morning_date"] or "") >= today.isoformat() or now.strftime("%H:%M:%S") < link["morning_time"]:
            continue
        nc._db("PATCH", f"{LINKS}?user_id=eq.{uid}", json={"last_morning_date": today.isoformat()})  # 먼저 표시: 중복 발송 방지
        if send(link["chat_id"], morning_report(uid, today, now=now)):
            morning += 1
    return {"reminders": sent, "due": len(due), "morning": morning}
