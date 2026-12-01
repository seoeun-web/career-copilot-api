"""사용자 노션 기록 모으기 (Dify 도구 notion_user_context).

에이전트가 사용자의 경험·자격·프로젝트를 판단하려면 본문이 필요하다. 그런데
- 노션 /search 의 query는 제목 글자만 맞춰서 '프로필'로는 'My Profile'을 못 찾고,
- notion_read는 블록마다 80자 미리보기만 주며 토글·표·컬럼 안의 내용은 읽지 않는다.
그래서 허용된 페이지를 검색어 없이 전부 받아, 관련 있어 보이는 제목을 앞에 두고(같으면 최근 수정 순)
상위 몇 개의 본문을 하위 블록·표·인라인 데이터베이스 행까지 읽어 한 번에 돌려준다.
노션 호출은 notion_templates.request 하나로만 한다 (테스트에서 바꿔 끼우기 쉽게).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from app import notion_templates as nt

# 제목에 이 낱말이 있으면 먼저 읽는다 (소문자·띄어쓰기 없이 비교)
HINTS = ("프로필", "profile", "자기소개", "소개", "이력", "경력", "경험", "포트폴리오", "portfolio", "resume",
         "자격", "스펙", "활동", "봉사", "인턴", "프로젝트", "project", "수상", "about", "커리어", "career")
MAX_SEARCH_PAGES = 3   # /search 100개씩 최대 300개
MAX_PAGES = 8          # 본문까지 읽는 페이지 수
MAX_DEPTH = 3          # 하위 블록 깊이 (토글·표·컬럼 안)
MAX_BLOCKS = 300       # 페이지 하나에서 읽는 블록 수
MAX_DB_ROWS = 30       # 인라인 데이터베이스에서 읽는 행 수
PAGE_CHARS = 4000      # 페이지 하나 본문 최대 글자
TOTAL_CHARS = 20000    # 응답 전체 본문 최대 글자
WORKERS = 3            # 노션 요청 제한(초당 약 3회)에 맞춘 동시 읽기 수
LIST_PREFIX = {"bulleted_list_item": "- ", "numbered_list_item": "1. ", "quote": "> "}


def _key(s: str) -> str:
    return "".join((s or "").lower().split())


def _norm_id(i: str) -> str:
    return (i or "").replace("-", "").lower()


def _title(p: dict) -> str:
    return next((nt._plain(v.get("title")) for v in (p.get("properties") or {}).values()
                 if v.get("type") == "title"), "") or "(제목 없음)"


def _score(title: str, focus: list[str]) -> int:
    t = _key(title)
    return sum(h in t for h in HINTS) + 2 * sum(f in t for f in focus)


def _allowed_pages(token: str) -> list[dict]:
    """연결 때 허용된 페이지 전부 (데이터베이스 행·휴지통 제외)."""
    pages, cursor = [], None
    for _ in range(MAX_SEARCH_PAGES):
        body = {"page_size": 100, "filter": {"property": "object", "value": "page"}}
        if cursor:
            body["start_cursor"] = cursor
        data = nt.request(token, "POST", "/search", body)
        pages += [p for p in data.get("results", [])
                  if (p.get("parent") or {}).get("type") not in ("data_source_id", "database_id")
                  and not p.get("in_trash") and not p.get("archived")]
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return pages


def _fmt(v) -> str:
    if isinstance(v, list):
        return ", ".join(map(str, v))
    if isinstance(v, dict):
        return f"{v.get('start')}~{v.get('end')}"
    if isinstance(v, bool):
        return "예" if v else "아니오"
    return str(v)


def _line(b: dict) -> str:
    t = b.get("type", "")
    body = b.get(t) or {}
    if t == "child_page":
        return f"[하위 페이지] {body.get('title', '')}"
    if t == "child_database":
        return f"[데이터베이스] {body.get('title', '')}"
    if t == "table_row":
        return " | ".join(nt._plain(c) for c in body.get("cells") or [])
    if t in ("bookmark", "embed", "link_preview"):
        return body.get("url") or ""
    text = nt._plain(body.get("rich_text"))
    if not text and t != "to_do":
        return ""
    if t == "to_do":
        return ("[x] " if body.get("checked") else "[ ] ") + text
    if t.startswith("heading_"):
        return "#" * int(t[-1]) + " " + text
    return LIST_PREFIX.get(t, "") + text


class _Reader:
    def __init__(self, token: str):
        self.token, self.lines, self.chars, self.blocks, self.cut = token, [], 0, 0, False

    def full(self) -> bool:
        return self.cut or self.blocks >= MAX_BLOCKS

    def add(self, depth: int, text: str) -> None:
        if text:
            line = "  " * depth + text
            self.lines.append(line)
            self.chars += len(line) + 1
            self.cut = self.cut or self.chars >= PAGE_CHARS

    def blocks_of(self, block_id: str, depth: int) -> None:
        cursor = None
        while True:
            path = f"/blocks/{block_id}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
            data = nt.request(self.token, "GET", path)
            for b in data.get("results", []):
                if self.full():
                    self.cut = True  # 더 남았는데 상한에 닿음
                    return
                self.blocks += 1
                self.add(depth, _line(b))
                t = b.get("type")
                if t == "child_database":
                    self.rows_of(b["id"], depth + 1)
                elif b.get("has_children") and t != "child_page" and depth < MAX_DEPTH:
                    self.blocks_of(b["id"], depth + 1)  # 토글·표·컬럼 안 (하위 페이지는 따로 목록에 나온다)
            if not data.get("has_more"):
                return
            cursor = data.get("next_cursor")

    def rows_of(self, database_id: str, depth: int) -> None:
        try:
            ds = nt._data_source(self.token, database_id)
            data = nt.request(self.token, "POST", f"/data_sources/{ds}/query", {"page_size": MAX_DB_ROWS})
        except (nt.NotionError, nt.InputError):
            self.add(depth, "(이 데이터베이스는 읽지 못함: 연결 때 허용되지 않았거나 다른 곳의 데이터베이스를 링크한 보기일 수 있음)")
            return
        for r in data.get("results", []):
            parts = []
            for name, prop in (r.get("properties") or {}).items():
                if prop.get("type") == "relation":
                    continue  # 다른 행 id라 읽어도 뜻이 없다
                v = nt._simple(prop)
                if v not in (None, "", []):
                    parts.append(f"{name}: {_fmt(v)}")
            self.add(depth, "- " + " / ".join(parts))
            if self.cut:
                return
        if data.get("has_more"):
            self.add(depth, f"(행이 더 있음: 앞 {MAX_DB_ROWS}개만 읽음)")


def _read_page(token: str, p: dict) -> dict:
    item = {"page_id": p["id"], "title": _title(p), "url": p.get("url"),
            "last_edited": (p.get("last_edited_time") or "")[:10] or None}
    r = _Reader(token)
    try:
        r.blocks_of(p["id"], 0)
    except nt.NotionError as e:
        return {**item, "content": "", "truncated": False, "error": f"읽지 못함 (HTTP {e.status} {e.code})"}
    return {**item, "content": "\n".join(r.lines)[:PAGE_CHARS], "truncated": r.cut}


def collect(token: str, focus: str = "", page_ids: list[str] | None = None) -> dict:
    """허용된 페이지를 관련 제목 우선(같으면 최근 수정 순)으로 골라 본문을 읽는다. page_ids를 주면 그 페이지만."""
    pages = _allowed_pages(token)
    if not pages:
        return {"reason": "허용된 페이지가 없습니다. 노션 연결 때 페이지를 하나도 허용하지 않았을 수 있으니, "
                          "홈페이지에서 노션을 다시 연결하며 기록 페이지(프로필·경험 등)를 허용하라고 안내하세요.",
                "total_allowed": 0, "read": 0, "items": [], "skipped": []}
    if page_ids:
        wanted = {_norm_id(i) for i in page_ids}
        chosen = [p for p in pages if _norm_id(p["id"]) in wanted][:MAX_PAGES]
        if not chosen:
            raise nt.InputError("허용된 페이지 중에 그 page_id가 없습니다. 이전 결과의 items·skipped에 있는 page_id만 쓸 수 있어요")
        rest = [p for p in pages if p not in chosen]
    else:
        words = [w for w in (_key(x) for x in focus.split()) if len(w) >= 2]
        pages.sort(key=lambda p: p.get("last_edited_time") or "", reverse=True)
        pages.sort(key=lambda p: _score(_title(p), words), reverse=True)  # 안정 정렬: 점수가 같으면 최근 수정 순 유지
        chosen, rest = pages[:MAX_PAGES], pages[MAX_PAGES:]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        items = list(pool.map(lambda p: _read_page(token, p), chosen))
    total = 0
    for it in items:  # 응답 전체 상한: 앞(관련 높은) 페이지부터 채운다
        room = max(TOTAL_CHARS - total, 0)
        if len(it["content"]) > room:
            it["content"], it["truncated"] = it["content"][:room], True
        total += len(it["content"])

    skipped = [{"page_id": p["id"], "title": _title(p), "url": p.get("url")} for p in rest]
    reason = f"허용된 페이지 {len(pages)}개 중 {len(items)}개의 본문을 읽었습니다"
    reason += " (요청한 page_ids)." if page_ids else " (관련 제목 우선, 같으면 최근 수정 순)."
    if skipped:
        reason += (f" 나머지 {len(skipped)}개(skipped)는 읽지 않았으니 '기록 없음'의 근거로 쓰지 말고, "
                   "필요하면 page_ids나 focus를 바꿔 다시 부르세요.")
    if any(it["truncated"] for it in items):
        reason += " 일부 페이지는 길어서 앞부분만 담았습니다(truncated=true)."
    if any(it.get("error") for it in items):
        reason += " 일부 페이지는 읽지 못했습니다(error)."
    return {"reason": reason, "total_allowed": len(pages), "read": len(items), "items": items, "skipped": skipped}
