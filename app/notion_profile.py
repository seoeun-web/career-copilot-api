"""사용자 노션 기록 모으기 (Dify 도구 notion_user_context).

에이전트가 사용자의 경험·자격·프로젝트를 판단하려면 본문이 필요하다. 그런데
- 노션 /search 의 query는 제목 글자만 맞춰서 '프로필'로는 'My Profile'을 못 찾고,
- notion_read는 블록마다 80자 미리보기만 주며 토글·표·컬럼 안의 내용은 읽지 않는다.
그래서 허용된 페이지를 검색어 없이 전부 받아, 관련 있어 보이는 제목을 앞에 두고(같으면 최근 수정 순)
상위 몇 개의 본문을 하위 블록·표·인라인 데이터베이스 행까지 읽어 한 번에 돌려준다.
사용자가 기록 페이지를 지정했으면(notion_connections.profile_page_id) 그 페이지와 하위 페이지만 읽고,
지정하지 않았으면 에이전트가 만든 페이지(노트 등)를 뺀다: 공부 노트·대화 메모가 경력 근거로 섞이지 않게.
노션 호출은 notion_templates.request 하나로만 한다 (테스트에서 바꿔 끼우기 쉽게).
"""
from __future__ import annotations

import re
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


def _parent_of(token: str, p: dict, cache: dict) -> str | None:
    """페이지의 상위 페이지 id(정규화). 토글·컬럼 안에 있는 페이지는 블록을 따라 올라간다 (최대 4단계)."""
    par = p.get("parent") or {}
    for _ in range(4):
        t = par.get("type")
        if t == "page_id":
            return _norm_id(par["page_id"])
        if t != "block_id":
            return None
        bid = par["block_id"]
        if bid not in cache:
            try:
                cache[bid] = nt.request(token, "GET", f"/blocks/{bid}").get("parent") or {}
            except nt.NotionError:
                cache[bid] = {}
        par = cache[bid]
    return None


def _subtree(token: str, pages: list[dict], root_id: str) -> list[dict]:
    """허용된 페이지 중 root와 그 하위 페이지만 (root가 맨 앞)."""
    root = _norm_id(root_id)
    cache: dict = {}
    parent = {_norm_id(p["id"]): _parent_of(token, p, cache) for p in pages}
    keep = []
    for p in pages:
        cur, seen = _norm_id(p["id"]), set()
        while cur and cur not in seen:
            if cur == root:
                keep.append(p)
                break
            seen.add(cur)
            cur = parent.get(cur)
    keep.sort(key=lambda p: _norm_id(p["id"]) != root)
    return keep


def page_info(token: str, page_id: str) -> dict:
    """기록 페이지로 지정할 페이지 확인: 접근 가능하고 데이터베이스 행이 아니어야 한다."""
    p = nt.request(token, "GET", f"/pages/{page_id.strip()}")
    if (p.get("parent") or {}).get("type") in ("data_source_id", "database_id"):
        raise nt.InputError("데이터베이스 행은 기록 페이지로 지정할 수 없습니다. 그 데이터베이스가 들어 있는 페이지를 고르세요")
    if p.get("in_trash") or p.get("archived"):
        raise nt.InputError("휴지통에 있는 페이지입니다")
    return {"page": {"page_id": p["id"], "title": _title(p), "url": p.get("url")}}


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


# 샘플·예시·테스트 페이지와 노션 기본 템플릿 예시. 제목은 낱말만 있어도, 본문은 '예시 데이터'처럼 표시로 쓴 경우만
# (본문의 '예시'·'test' 한 낱말은 '예시 자격 3급'·'TOEIC test'처럼 실제 기록에도 나온다)
SAMPLE_TITLE = re.compile(r"샘플|예시|템플릿|테스트|sample|example|template|\btest\b|^(untitled|제목 없음)$|"
                          r"^(getting started|시작하기|quick note|빠른 메모|personal home|개인 홈|task list|할 일 목록|"
                          r"reading list|독서 목록|weekly to-?do list|journal)$", re.I)
SAMPLE_BODY = re.compile(r"lorem ipsum|(샘플|예시|테스트)\s*(데이터|페이지|내용|입니다|문서)|이\s*템플릿|템플릿\s*(사용법|예시)|"
                         r"sample (data|page)|example (data|page)|this is (a|an) (sample|example|template)|"
                         r"[\[(](샘플|예시|sample|example|test|테스트)[\])]", re.I)
# 프로필 필드: '목표 직무: …'처럼 이름표가 붙은 값만 (줄 또는 데이터베이스 행의 ' / ' 구분)
FIELDS = {"목표 직무": r"(?:목표|희망|지원)\s*직무|목표\s*직군", "전공": r"(?:주\s*)?전공|학과", "학년": r"학년"}


def _sample_reason(title: str, content: str) -> str | None:
    if SAMPLE_TITLE.search(title or ""):
        return f"제목이 샘플·예시·템플릿으로 보임(「{title}」)"
    m = SAMPLE_BODY.search(content or "")
    return f"본문에 샘플·예시 표시가 있음(「{m.group(0)}」)" if m else None


def _field_values(content: str) -> dict[str, str]:
    out = {}
    for field, label in FIELDS.items():
        m = re.search(rf"(?:^|\n|/)\s*[-*•]?\s*(?:{label})\s*[:：]\s*([^\n/]+)", content or "")
        if m and (v := m.group(1).strip(" .,·")):
            out[field] = v[:40]
    return out


def _norm_val(field: str, v: str) -> str:
    v = re.sub(r"\s+", "", v).lower()
    return re.sub(r"(학년|년)$", "", v) if field == "학년" else re.sub(r"(학과|학부)$", "학", re.sub(r"전공$", "", v))  # 통계학과·통계학부·통계학 전공 → 통계학


def conflicts_of(items: list[dict]) -> list[dict]:
    """읽은 페이지들에서 목표 직무·전공·학년이 서로 다르면 [{field, values: [{value, pages}]}]."""
    out = []
    for field in FIELDS:
        seen: dict[str, dict] = {}
        for it in items:
            if v := _field_values(it.get("content", "")).get(field):
                seen.setdefault(_norm_val(field, v), {"value": v, "pages": []})["pages"].append(it["title"])
        if len(seen) > 1:
            out.append({"field": field, "values": list(seen.values())})
    return out


def collect(token: str, focus: str = "", page_ids: list[str] | None = None,
            root_id: str | None = None, bot_id: str | None = None) -> dict:
    """허용된 페이지를 관련 제목 우선(같으면 최근 수정 순)으로 골라 본문을 읽는다. page_ids를 주면 그 페이지만.
    root_id(사용자가 지정한 기록 페이지)가 있으면 그 페이지와 하위 페이지만 읽는다 (root가 맨 앞).
    없으면 에이전트(bot_id)가 만든 페이지(노트 등)는 사용자 기록이 아니므로 자동 선택에서 뺀다."""
    pages = _allowed_pages(token)
    if not pages:
        return {"reason": "허용된 페이지가 없습니다. 노션 연결 때 페이지를 하나도 허용하지 않았을 수 있으니, "
                          "홈페이지에서 노션을 다시 연결하며 기록 페이지(프로필·경험 등)를 허용하라고 안내하세요.",
                "total_allowed": 0, "read": 0, "items": [], "skipped": [], "record_page_set": bool(root_id)}
    notes = []
    scoped = _subtree(token, pages, root_id) if root_id else []
    if root_id and not scoped:
        notes.append("지정된 기록 페이지에 접근할 수 없어(연결에서 빠졌거나 삭제됨) 허용된 페이지 전체에서 읽었습니다. "
                     "사용자에게 기록 페이지를 다시 지정하라고 안내하세요.")
    if scoped:
        pool = scoped
        notes.append(f"사용자가 지정한 기록 페이지 「{_title(scoped[0])}」와 하위 페이지만 읽었습니다.")
    else:
        mine = {p["id"] for p in pages
                if bot_id and _norm_id((p.get("created_by") or {}).get("id", "")) == _norm_id(bot_id)}
        pool = [p for p in pages if p["id"] not in mine]
        if mine:
            notes.append(f"에이전트가 만든 페이지 {len(mine)}개(노트 등)는 사용자 기록이 아니라서 뺐습니다.")
        notes.append("기록 페이지가 지정되지 않았습니다. 기록과 상관없는 페이지가 섞였으면, 사용자에게 경험·스펙을 정리한 "
                     "페이지를 물어 동의를 받고 notion_profile_page_set으로 지정하세요 (한 대화에 한 번만 물을 것).")
    if not pool:
        return {"reason": " ".join(["읽을 사용자 기록 페이지가 없습니다."] + notes),
                "total_allowed": len(pages), "read": 0, "items": [], "skipped": [], "record_page_set": bool(scoped)}

    if page_ids:
        wanted = {_norm_id(i) for i in page_ids}
        chosen = [p for p in pool if _norm_id(p["id"]) in wanted][:MAX_PAGES]
        if not chosen:
            raise nt.InputError("읽을 수 있는 기록 페이지 중에 그 page_id가 없습니다. 이전 결과의 items·skipped에 있는 page_id만 쓸 수 있어요")
        rest = [p for p in pool if p not in chosen]
    else:
        words = [w for w in (_key(x) for x in focus.split()) if len(w) >= 2]
        head = pool[:1] if scoped else []  # 지정한 기록 페이지는 항상 먼저
        body = pool[1:] if scoped else list(pool)
        body.sort(key=lambda p: p.get("last_edited_time") or "", reverse=True)
        body.sort(key=lambda p: _score(_title(p), words), reverse=True)  # 안정 정렬: 점수가 같으면 최근 수정 순 유지
        body.sort(key=lambda p: bool(SAMPLE_TITLE.search(_title(p))))  # 샘플·예시로 보이는 제목은 맨 뒤
        ordered = head + body
        chosen, rest = ordered[:MAX_PAGES], ordered[MAX_PAGES:]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool_ex:
        items = list(pool_ex.map(lambda p: _read_page(token, p), chosen))
    total = 0
    for it in items:  # 응답 전체 상한: 앞(관련 높은) 페이지부터 채운다
        room = max(TOTAL_CHARS - total, 0)
        if len(it["content"]) > room:
            it["content"], it["truncated"] = it["content"][:room], True
        total += len(it["content"])

    skipped = [{"page_id": p["id"], "title": _title(p), "url": p.get("url")} for p in rest]
    samples = []
    for it in items:
        if why := _sample_reason(it["title"], it["content"]):
            it["sample"] = why
            samples.append(it)
    if not page_ids:  # 서버가 고른 경우만: 샘플은 읽은 목록에서 빼 skipped로 (사용자가 page_ids로 고른 페이지는 표시만)
        items = [it for it in items if it not in samples]
        skipped = [{"page_id": it["page_id"], "title": it["title"], "url": it["url"], "skip_reason": it["sample"]}
                   for it in samples] + skipped
    conflicts = conflicts_of([it for it in items if not it.get("sample")])
    reason = f"기록 후보 페이지 {len(pool)}개 중 {len(items)}개의 본문을 읽었습니다"
    reason += " (요청한 page_ids)." if page_ids else " (관련 제목 우선, 같으면 최근 수정 순)."
    reason += " " + " ".join(notes)
    if skipped:
        reason += (f" 나머지 {len(skipped)}개(skipped)는 읽지 않았으니 '기록 없음'의 근거로 쓰지 말고, "
                   "필요하면 page_ids나 focus를 바꿔 다시 부르세요.")
    if any(it["truncated"] for it in items):
        reason += " 일부 페이지는 길어서 앞부분만 담았습니다(truncated=true)."
    if any(it.get("error") for it in items):
        reason += " 일부 페이지는 읽지 못했습니다(error)."
    if samples:
        reason += (f" 샘플·예시·템플릿으로 보이는 페이지 {len(samples)}개는 "
                   + ("skipped로 보냈습니다(skip_reason). 사용자 기록 근거로 쓰지 마세요." if not page_ids
                      else "요청대로 읽었지만 sample로 표시했습니다. 사용자 기록 근거로 쓰기 전에 확인하세요."))
    if conflicts:
        reason += (" 페이지마다 " + ", ".join(c["field"] for c in conflicts)
                   + "이(가) 다릅니다(conflicts). 어느 쪽이 현재인지 사용자에게 확인하고, 한쪽으로 단정하지 마세요.")
    return {"reason": reason, "total_allowed": len(pages), "read": len(items), "items": items, "skipped": skipped,
            "record_page_set": bool(scoped), "conflicts": conflicts}
