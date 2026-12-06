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
NEWS_PER_KEYWORD, NEWS_KEYWORDS = 3, 3  # 검색어 3개, 검색어마다 3건 (한 줄 요약과 함께)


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


def morning_report(user_id: str, today: date) -> str:
    """날씨·추천 플레이리스트, 3일 안 할 일(노션)·오늘 알림, 등록한 시험의 공식 일정 변경, 관심 키워드별 뉴스 3건+한 줄 요약.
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
        # 할 일 DB(웹에서 적은 것) + 일정 DB의 할 일(에이전트가 저장, 구분이 시험 쪽이 아닌 것). 한쪽이 실패해도 다른 쪽은 보낸다.
        lo, hi = today.isoformat(), (today + timedelta(days=3)).isoformat()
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
                if not r["exam"] and s <= hi and e >= lo:  # 기간 일정은 3일 창과 겹치면
                    when = s[5:].replace("-", "/") + (f"~{e[5:].replace('-', '/')}" if e != s else "")
                    soon.setdefault((max(s, lo), r["title"]), when)
        except Exception:
            failed += 1
        if failed == 2:
            lines.append("\n📋 할 일: 노션에서 불러오지 못했어요")
        else:
            rows = [f"\n· {when} {title}" for (_, title), when in sorted(soon.items())[:8]]
            lines.append("\n📋 해야 할 일 (3일 안)" + ("".join(rows) or "\n· 없어요")
                         + ("\n· (일부를 노션에서 불러오지 못했어요)" if failed else ""))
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
        kws = news_keywords(user_id)
        groups, seen, failed = [], set(), 0
        for kw in kws:  # 키워드마다 3건, 앞 키워드에서 이미 고른 기사는 건너뛴다
            try:
                pool = NEWS.search_all(kw, 1)[0]
            except Exception:
                failed += 1
                groups.append((kw, None))
                continue
            picked = [n for n in pool if n["url"] not in seen][:NEWS_PER_KEYWORD]
            seen.update(n["url"] for n in picked)
            groups.append((kw, picked))
        if failed == len(kws):
            raise RuntimeError("모든 키워드 검색 실패")  # '새 기사 없음'과 구분
        articles = [n for _, picked in groups for n in picked or []]
        one_line = _one_line_summaries(user, articles)
        out, i = [], 0
        for kw, picked in groups:
            out.append(f"\n[{kw}]")
            if picked is None:
                out.append("\n· 불러오지 못했어요")
            for n in picked or []:
                out.append(f"\n· {n['title']}" + (f"\n  ↳ {one_line[i]}" if one_line[i] else "") + f"\n  {n['url']}")
                i += 1
            if picked == []:
                out.append("\n· 어제 이후 새 기사가 없어요")
        lines.append(f"\n📰 관심 키워드 뉴스 ({', '.join(kws)})" + "".join(out))
    except Exception:
        lines.append("\n📰 뉴스: 불러오지 못했어요")
    return "\n".join(lines)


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
