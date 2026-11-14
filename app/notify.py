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
import os
import struct
import time
import uuid
from datetime import date, datetime, timedelta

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
        send(chat_id, "저는 알림만 보내요. 질문은 커리어 코파일럿 홈페이지에서 해 주세요.")


# ---------- 사용자 설정 ----------
def status(user: User) -> dict:
    rows = nc._db("GET", f"{LINKS}?user_id=eq.{user.id}&select=morning_on,morning_time,linked_at") or []
    bot = os.environ.get("TELEGRAM_BOT_USERNAME", "").lstrip("@")
    out = {"configured": bool(bot and os.environ.get("TELEGRAM_BOT_TOKEN")), "linked": bool(rows)}
    if rows:
        out.update(morning_on=rows[0]["morning_on"], morning_time=rows[0]["morning_time"][:5], linked_at=rows[0]["linked_at"])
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
NEWS_TOTAL, NEWS_KEYWORDS = 3, 3  # 뉴스는 모두 합쳐 3건, 앞의 키워드 3개에서 번갈아 고른다


def morning_report(user_id: str, today: date) -> str:
    """날씨·추천 플레이리스트, 3일 안 할 일(노션)·오늘 알림, 등록한 시험의 공식 일정 변경, 관심 키워드 뉴스 3건.
    칸마다 따로 실패를 처리해서 한 칸이 안 돼도 나머지는 보낸다."""
    from app import exams as EX
    from app import news as NEWS
    from app import notice_watch as NW
    from app import notion_todos as todo
    from app import weather as W
    user = User(user_id, "", None)
    lines = [f"좋은 아침이에요. {today.month}월 {today.day}일 리포트예요."]

    try:
        rows = nc._db("GET", f"user_settings?user_id=eq.{user_id}&select=region") or []
        w = W.today_weather(rows[0]["region"] if rows else None)
        lines.append(f"\n🌤 날씨 ({w['region']}): {w['desc']}, {w['min']}~{w['max']}°C, 강수 확률 {w['rain']}%")
        lines.append(f"🎧 추천 플레이리스트: {w['mood']}" + "".join(f"\n· {n}: {u}" for n, u in W.playlist_links(w["mood"])))
    except Exception:
        lines.append("\n🌤 날씨: 불러오지 못했어요")

    try:
        token = nc.token_for(user)
    except Exception:
        token = None
    if token is None:
        lines.append("\n📋 할 일: 노션이 연결되지 않았어요")
    else:
        try:
            items = todo.list_todos(user, token).get("items", [])
            soon = [t for t in items if not t["done"] and t.get("date") and today.isoformat() <= t["date"] <= (today + timedelta(days=3)).isoformat()]
            lines.append("\n📋 해야 할 일 (3일 안)" + ("".join(f"\n· {t['date'][5:].replace('-', '/')} {t['title']}" for t in soon[:8]) or "\n· 없어요"))
        except Exception:
            lines.append("\n📋 할 일: 노션에서 불러오지 못했어요")
    rem = nc._db("GET", f"{REMINDERS}?user_id=eq.{user_id}&sent_at=is.null&remind_at=lt.{(today + timedelta(days=1)).isoformat()}T00:00:00%2B09:00"
                        f"&select=title,remind_at&order=remind_at.asc") or []
    if rem:
        lines.append("\n⏰ 오늘 알림" + "".join(f"\n· {datetime.fromisoformat(r['remind_at']).astimezone(KST):%H:%M} {r['title']}" for r in rem[:8]))

    if token is not None:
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
                        out += [f"\n· {n} 새 공지: {x['title']}\n  {x['url']}" for x in r["new"][:5]]
                except Exception:
                    out.append(f"\n· {n}: 일정·공지를 확인하지 못했어요")
            body = "".join(out) or ("\n· 바뀐 점 없어요" if names else "\n· 노션 '시험' 데이터베이스에 등록된 시험이 없어요")
            lines.append("\n📝 등록한 시험 일정 변경" + body)
        except Exception:
            lines.append("\n📝 시험 일정: 노션에서 불러오지 못했어요")

    try:
        kws = [r["keyword"] for r in nc._db("GET", f"user_keywords?user_id=eq.{user_id}&select=keyword&order=created_at.asc&limit={NEWS_KEYWORDS}") or []] or ["취업"]
        pools = []
        for kw in kws:
            try:
                pools.append(list(NEWS.search_all(kw, 1)[0]))
            except Exception:
                pass
        if not pools:
            raise RuntimeError("모든 키워드 검색 실패")  # '새 기사 없음'과 구분
        picked, seen = [], set()
        while len(picked) < NEWS_TOTAL and any(pools):
            for pool in pools:  # 키워드를 번갈아 하나씩
                while pool and pool[0]["url"] in seen:
                    pool.pop(0)
                if pool and len(picked) < NEWS_TOTAL:
                    n = pool.pop(0); seen.add(n["url"]); picked.append(n)
        lines.append(f"\n📰 관심 키워드 뉴스 ({', '.join(kws)})" + ("".join(f"\n· {n['title']}\n  {n['url']}" for n in picked) or "\n· 어제 이후 새 기사가 없어요"))
    except Exception:
        lines.append("\n📰 뉴스: 불러오지 못했어요")
    return "\n".join(lines)


# ---------- 1분마다 ----------
def tick(now: datetime | None = None) -> dict:
    """보낼 시각이 된 알림과, 아침 리포트 시각이 지난(오늘 아직 안 보낸) 사용자에게 보낸다."""
    now = (now or datetime.now(KST)).astimezone(KST)
    links = {r["user_id"]: r for r in nc._db("GET", f"{LINKS}?select=user_id,chat_id,morning_on,morning_time,last_morning_date") or []}
    sent = morning = 0
    due = nc._db("GET", f"{REMINDERS}?sent_at=is.null&remind_at=lte.{now.isoformat().replace('+', '%2B')}&select=id,user_id,title,remind_at&limit=200") or []
    for r in due:
        link = links.get(r["user_id"])
        if link and send(link["chat_id"], f"⏰ 알림: {r['title']}"):
            sent += 1
        # 연결이 끊겼거나 보내지 못해도 표시해 둔다 (1분마다 같은 알림을 다시 보내지 않게)
        nc._db("PATCH", f"{REMINDERS}?id=eq.{int(r['id'])}", json={"sent_at": now.isoformat()})
    today = now.date()
    for uid, link in links.items():
        if not link["morning_on"] or (link["last_morning_date"] or "") >= today.isoformat() or now.strftime("%H:%M:%S") < link["morning_time"]:
            continue
        nc._db("PATCH", f"{LINKS}?user_id=eq.{uid}", json={"last_morning_date": today.isoformat()})  # 먼저 표시: 중복 발송 방지
        if send(link["chat_id"], morning_report(uid, today)):
            morning += 1
    return {"reminders": sent, "due": len(due), "morning": morning}
