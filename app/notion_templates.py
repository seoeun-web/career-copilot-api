"""(복사본: ~/career-copilot/tools/notion-templates/notion_templates.py — shortcut: 두 곳을 손으로 맞춘다, 템플릿이 자주 바뀌면 패키지로 분리)

Template-based Notion pages: create from templates/*.json, read, edit.

Stdlib only, and every call takes the user's Notion token as an argument (no
env, no globals), so the same module runs on the local tool server and on
Vercel. Notion API version 2026-03-11 (views + data sources); the older
notion-records tools stay on 2022-06-28.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request

NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2026-03-11"
TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
TEXT_BLOCKS = ("paragraph", "heading_1", "heading_2", "heading_3", "bulleted_list_item",
               "numbered_list_item", "to_do", "quote", "callout", "toggle")
SHORT = {"p": "paragraph", "h1": "heading_1", "h2": "heading_2", "h3": "heading_3",
         "bullet": "bulleted_list_item", "number": "numbered_list_item", "todo": "to_do",
         "quote": "quote", "callout": "callout"}
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_BR = re.compile(r"<br\s*/?>", re.I)
TEXT_LIMIT, MAX_RUNS, MAX_CHILDREN = 2000, 100, 100  # 노션: 조각 하나 2000자, 블록 하나 조각 100개, 요청 하나 블록 100개
log = logging.getLogger("notion")


class NotionError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class InputError(ValueError):
    """Bad caller input (unknown template, missing field, block not on the page...)."""


def request(token: str, method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        NOTION_API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Notion-Version": NOTION_VERSION,
                 "Content-Type": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(min(float(e.headers.get("Retry-After") or 1), 5))
                continue
            try:
                err = json.loads(e.read())
            except ValueError:
                err = {}
            log.warning("notion %s %s -> %s %s: %s", method, path.split("?")[0], e.code, err.get("code", ""), err.get("message", ""))
            raise NotionError(e.code, err.get("code", ""), err.get("message", "")) from None
    raise AssertionError("unreachable")


def _paginate(token: str, method: str, path: str, body: dict | None = None) -> list[dict]:
    out, cursor = [], None
    while True:
        if method == "GET":
            sep = "&" if "?" in path else "?"
            data = request(token, "GET", path + (f"{sep}start_cursor={cursor}" if cursor else ""))
        else:
            data = request(token, method, path, {**(body or {}), **({"start_cursor": cursor} if cursor else {})})
        out += data.get("results", [])
        if not data.get("has_more"):
            return out
        cursor = data["next_cursor"]


def _norm_id(i: str | None) -> str:
    return (i or "").replace("-", "").lower()


def _rt(text: str) -> list[dict]:
    return [{"type": "text", "text": {"content": text[i:i + TEXT_LIMIT]}} for i in range(0, len(text), TEXT_LIMIT)] if text else []


HIGHLIGHT = "yellow_background"
CALLOUT_COLOR = "blue_background"
# 기호 바로 안쪽이 공백이면 강조가 아니다: 'if a == b and c == d' 같은 코드·수식은 그대로 둔다
_EMPH = re.compile(r"\*\*(?P<b>\S(?:.*?\S)?)\*\*|==(?P<h>\S(?:.*?\S)?)==")


def _spans(text: str, ann: dict) -> list[tuple[str, dict]]:
    """**굵게**·==하이라이트== 표시를 (글, 꾸밈) 조각으로. 짝이 없는 기호는 글자 그대로 둔다."""
    out, pos = [], 0
    for m in _EMPH.finditer(text):
        if m.start() > pos:
            out.append((text[pos:m.start()], ann))
        if m.group("b") is not None:
            out += _spans(m.group("b"), {**ann, "bold": True})
        else:
            out += _spans(m.group("h"), {**ann, "color": HIGHLIGHT})
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], ann))
    return out


def rich(text: str) -> list[dict]:
    """_rt와 같되 **굵게**는 굵게, ==하이라이트==는 노란 배경으로 저장한다 (기호는 빼고 글은 그대로)."""
    runs = []
    for part, ann in _spans(text or "", {}):
        for r in _rt(part):
            if ann:
                r["annotations"] = dict(ann)
            runs.append(r)
    return runs


def normalize_newlines(text: str) -> str:
    """<br>와 글자 그대로의 \\n(백슬래시+n)을 실제 줄바꿈으로. 공백은 건드리지 않는다."""
    return _BR.sub("\n", text).replace("\\n", "\n")


def paragraphs(text: str) -> list[dict]:
    """줄마다 문단 하나(빈 줄도 그대로). **굵게**·==하이라이트==는 노션 서식으로. 긴 줄은 2000자 조각으로,
    조각이 100개를 넘으면 다음 문단으로 잇는다."""
    out = []
    for line in text.split("\n"):
        runs = rich(line)
        for i in range(0, max(len(runs), 1), MAX_RUNS):
            out.append({"object": "block", "type": "paragraph", "paragraph": {"rich_text": runs[i:i + MAX_RUNS]}})
    return out


START = "start"  # 블록 id 대신 쓰면 페이지 맨 위


def append_children(token: str, block_id: str, blocks: list[dict], after_block_id: str | None = None) -> list[str]:
    """100개씩 붙이고 새 블록 id들을 돌려준다. after_block_id가 있으면 그 블록 바로 뒤에, START("start")면 맨 위에
    (다음 묶음은 앞 묶음의 마지막 블록 뒤에) 넣어 순서를 지킨다. 없으면 끝에."""
    ids: list[str] = []
    for i in range(0, len(blocks), MAX_CHILDREN):
        body: dict = {"children": blocks[i:i + MAX_CHILDREN]}
        if after_block_id == START:
            body["position"] = {"type": "start"}
        elif after_block_id:
            body["position"] = {"type": "after_block", "after_block": {"id": after_block_id}}
        got = [b["id"] for b in (request(token, "PATCH", f"/blocks/{block_id}/children", body) or {}).get("results", [])
               if isinstance(b, dict) and b.get("id")]
        ids += got
        if after_block_id and got:
            after_block_id = got[-1]
    return ids


def create_page(token: str, body: dict, blocks: list[dict]) -> dict:
    """페이지를 만들 때 블록은 100개까지만 넣고, 나머지는 100개씩 이어 붙인다."""
    page = request(token, "POST", "/pages", {**body, "children": blocks[:MAX_CHILDREN]})
    append_children(token, page["id"], blocks[MAX_CHILDREN:])
    return page


def _plain(rich: list[dict] | None) -> str:
    return "".join(r.get("plain_text") or r.get("text", {}).get("content", "") for r in rich or [])


# --- templates --------------------------------------------------------------

def load_templates(directory: str = TEMPLATES_DIR) -> dict[str, dict]:
    out = {}
    for name in sorted(os.listdir(directory)):
        if name.endswith(".json"):
            with open(os.path.join(directory, name), encoding="utf-8") as f:
                t = json.load(f)
            out[t["id"]] = t
    return out


def list_templates(directory: str = TEMPLATES_DIR) -> list[dict]:
    """Gallery entries: id, name, description, icon, inputs, and a preview outline
    (headings and databases with their views, in page order)."""
    out = []
    for t in load_templates(directory).values():
        dbs = {d["key"]: d for d in t["databases"]}
        outline = []
        for b in t["page"]["blocks"]:
            if "database" in b:
                d = dbs[b["database"]]
                outline.append({"type": "database", "title": d["title"], "views": [v["type"] for v in d.get("views", [])]})
            elif any(k in b for k in ("h1", "h2", "h3")):
                outline.append({"type": "heading", "text": next(b[k] for k in ("h1", "h2", "h3") if k in b)})
        out.append({k: t[k] for k in ("id", "name", "description", "icon", "inputs")} | {"preview": outline})
    return out


def _fill(text: str, values: dict) -> str | None:
    """Placeholders filled; None when the text had a placeholder and every one was empty
    (so "목표: {goal}" without a goal is left out instead of written half-empty)."""
    names = _PLACEHOLDER.findall(text)
    if names and not any(values.get(n) for n in names):
        return None
    return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1)) or ""), text)


def resolve_inputs(template: dict, inputs: dict) -> dict:
    values = {}
    for field in template["inputs"]:
        v = inputs.get(field["name"])
        v = (v.strip() if isinstance(v, str) else v) or field.get("default", "")
        if field.get("required") and not v:
            raise InputError(f"'{field['label']}'({field['name']}) 값이 필요합니다")
        if v and field.get("type") == "date" and not (isinstance(v, str) and _DATE.match(v)):
            raise InputError(f"'{field['label']}'은 YYYY-MM-DD 형식이어야 합니다")
        values[field["name"]] = v
    unknown = set(inputs) - {f["name"] for f in template["inputs"]}
    if unknown:
        raise InputError(f"알 수 없는 입력값: {', '.join(sorted(unknown))}")
    return values


def _block(b: dict, values: dict) -> dict | None:
    (short, text), = b.items()
    text = _fill(text, values)
    if text is None:
        return None
    kind = SHORT[short]
    body: dict = {"rich_text": rich(text)}
    if kind == "to_do":
        body["checked"] = False
    if kind == "callout":
        body["icon"] = {"type": "emoji", "emoji": "💡"}
        body["color"] = CALLOUT_COLOR
    return {"type": kind, kind: body}


def _schema(prop: dict, data_sources: dict[str, str]) -> dict:
    t = prop["type"]
    if t in ("select", "multi_select"):
        return {t: {"options": [{"name": o} for o in prop.get("options", [])]}}
    if t == "relation":
        return {"relation": {"data_source_id": data_sources[prop["database"]], "type": "single_property",
                             "single_property": {}}}
    return {t: {}}


def _view_body(view: dict, database_id: str, ds_id: str, prop_ids: dict[str, str]) -> dict:
    body = {"database_id": database_id, "data_source_id": ds_id, "name": view["name"], "type": view["type"]}
    if view["type"] == "board":
        body["configuration"] = {"type": "board", "group_by": {
            "type": "select", "property_id": prop_ids[view["group_by"]], "sort": {"type": "manual"}}}
    elif view["type"] == "calendar" and view.get("date_property"):
        body["configuration"] = {"type": "calendar", "date_property_id": prop_ids[view["date_property"]]}
    return body


def create(token: str, template_id: str, inputs: dict, parent_page_id: str | None = None,
           templates: dict[str, dict] | None = None) -> dict:
    """Creates the template's page under parent_page_id (none → workspace top level). Blocks and inline
    databases are added in template order (an inline database lands at the end of
    the page when created, so blocks before it are appended first). A view the
    API refuses becomes a manual_steps entry instead of failing the whole page."""
    t = (templates or load_templates()).get(template_id)
    if t is None:
        raise InputError(f"알 수 없는 템플릿: {template_id}")
    values = resolve_inputs(t, inputs)
    dbs = {d["key"]: d for d in t["databases"]}
    page = request(token, "POST", "/pages", {
        "parent": page_parent(parent_page_id),
        "icon": {"type": "emoji", "emoji": t["icon"]},
        "properties": {"title": {"title": _rt(_fill(t["page"]["title"], values) or t["name"])}}})
    page_id = page["id"]
    created: dict[str, dict] = {}
    manual_steps: list[str] = []
    pending: list[dict] = []

    def flush():
        if pending:
            append_children(token, page_id, pending[:])
            pending.clear()

    for b in t["page"]["blocks"]:
        if "database" not in b:
            blk = _block(b, values)
            if blk:
                pending.append(blk)
            continue
        flush()
        d = dbs[b["database"]]
        ds_ids = {k: v["data_source_id"] for k, v in created.items()}
        db = request(token, "POST", "/databases", {
            "parent": {"type": "page_id", "page_id": page_id}, "is_inline": True, "title": _rt(d["title"]),
            "initial_data_source": {"properties": {n: _schema(p, ds_ids) for n, p in d["properties"].items()}}})
        ds_id = db["data_sources"][0]["id"]
        created[d["key"]] = {"title": d["title"], "database_id": db["id"], "data_source_id": ds_id}
        if d.get("views"):
            prop_ids = {n: p["id"] for n, p in request(token, "GET", f"/data_sources/{ds_id}")["properties"].items()}
            for v in d["views"]:
                try:
                    request(token, "POST", "/views", _view_body(v, db["id"], ds_id, prop_ids))
                except NotionError as e:
                    kind = {"calendar": "달력", "board": "보드"}.get(v["type"], v["type"])
                    how = f" ('{v['date_property']}' 기준)" if v.get("date_property") else (
                        f" ('{v['group_by']}'로 묶기)" if v.get("group_by") else "")
                    manual_steps.append(f"'{d['title']}' 데이터베이스에 {kind} 보기 '{v['name']}' 추가{how}")
                    created[d["key"]].setdefault("view_errors", []).append(e.message)
        for row in d.get("rows", []):
            props = {}
            for name, raw in row.items():
                v = _fill(raw, values)
                if v:
                    props[name] = _prop_value(d["properties"][name]["type"], v)
            title_name = next(n for n, p in d["properties"].items() if p["type"] == "title")
            if title_name in props:  # a row without its title value (optional input left empty) is skipped
                request(token, "POST", "/pages", {"parent": {"type": "data_source_id", "data_source_id": ds_id},
                                                  "properties": props})
    flush()
    return {"page_id": page_id, "page_url": page.get("url"), "databases": created, "manual_steps": manual_steps}


def _page_title(token: str, page_id: str) -> str:
    """사람 확인 카드에 보여줄 페이지 제목. 못 읽으면(권한 없음 등) 그대로 NotionError가 올라간다."""
    p = request(token, "GET", f"/pages/{page_id}")
    return next((_plain(v.get("title")) for v in (p.get("properties") or {}).values()
                if v.get("type") == "title"), "") or "(제목 없음)"


def preview_create(token: str, template_id: str, inputs: dict, parent_page_id: str | None = None,
                   templates: dict[str, dict] | None = None) -> dict:
    """create()와 같은 입력 검증만 하고 아무것도 만들지 않는다. 사람 확인 카드에 쓸 요약을 돌려준다."""
    t = (templates or load_templates()).get(template_id)
    if t is None:
        raise InputError(f"알 수 없는 템플릿: {template_id}")
    values = resolve_inputs(t, inputs)
    return {"template_id": template_id, "template_name": t["name"], "page_title": _fill(t["page"]["title"], values) or t["name"],
            "target_title": _page_title(token, parent_page_id) if parent_page_id else "노션 최상위(개인 페이지)"}


def preview_note(token: str, title: str, content: str, parent_page_id: str | None = None) -> dict:
    """note()와 같은 입력 검증만 하고 아무것도 만들지 않는다."""
    if not title or not title.strip():
        raise InputError("노트 제목이 필요합니다")
    n = 200
    return {"title": title, "content_preview": content[:n] + ("…" if len(content) > n else ""),
            "target_title": _page_title(token, parent_page_id) if parent_page_id else "노션 최상위(개인 페이지)"}


# --- read -------------------------------------------------------------------

MEDIA_LABEL = {"image": "이미지", "video": "동영상", "audio": "오디오", "file": "파일", "pdf": "PDF"}
NO_TEXT = ("divider", "table_of_contents", "breadcrumb", "column_list", "column", "table", "synced_block", "template")


def block_text(block: dict) -> str:
    """블록 하나의 글 (꾸밈 없이). rich_text가 없는 블록도 읽을 수 있는 것은 글로 바꾼다:
    수식은 식, 북마크·임베드는 설명+주소, 이미지·파일·PDF는 이름·설명(노션에 올린 파일 주소는 1시간 뒤 만료라 빼고, 외부 주소만),
    페이지 링크는 대상 page_id. 노션 API가 내용을 주지 않는 블록(unsupported 등)은 그렇다고 적는다."""
    t = block.get("type", "")
    body = block.get(t) or {}
    if t in ("child_page", "child_database"):
        return body.get("title", "")
    if t == "table_row":
        return " | ".join(_plain(c) for c in body.get("cells") or [])
    if t == "equation":
        return body.get("expression") or ""
    if t in ("bookmark", "embed", "link_preview"):
        return " ".join(x for x in (_plain(body.get("caption")), body.get("url") or "") if x)
    if t in MEDIA_LABEL:
        url = (body.get("external") or {}).get("url") if body.get("type") == "external" else None
        parts = [body.get("name") or "", _plain(body.get("caption")), url or ""]
        return f"[{MEDIA_LABEL[t]}] " + (" ".join(x for x in parts if x) or "(설명 없음)")
    if t == "link_to_page":
        target = body.get(body.get("type") or "") or ""
        return f"[페이지 링크] {target}"
    if t in NO_TEXT:
        return ""
    if "rich_text" in body:
        text = _plain(body.get("rich_text"))
        if t == "code":
            cap = _plain(body.get("caption"))
            return f"[코드 {body.get('language') or ''}] ".replace(" ]", "]") + text + (f" ({cap})" if cap else "")
        return text
    return f"(노션 API로 읽을 수 없는 블록: {t})"


def children_id(block: dict) -> str:
    """안쪽 블록을 읽을 id. 다른 곳의 동기화 블록을 붙여 넣은 사본(synced_from)은 원본에서 읽는다."""
    src = (block.get("synced_block") or {}).get("synced_from") or {}
    return src.get("block_id") or block["id"]


def _preview(block: dict, n: int = 80) -> str:
    t = block["type"]
    text = block_text(block)
    if t == "to_do":
        text = ("[x] " if (block.get(t) or {}).get("checked") else "[ ] ") + text
    return text[:n] + ("…" if len(text) > n else "")


def _simple(prop: dict):
    t = prop["type"]
    v = prop.get(t)
    if t in ("title", "rich_text"):
        return _plain(v)
    if t in ("select", "status"):
        return v and v.get("name")
    if t == "multi_select":
        return [o["name"] for o in v or []]
    if t == "date":
        return v and (v["start"] if not v.get("end") else {"start": v["start"], "end": v["end"]})
    if t == "relation":
        return [r["id"] for r in v or []]
    if t in ("checkbox", "number", "url", "email", "phone_number"):
        return v
    return None


def _data_source(token: str, database_id: str) -> str:
    sources = request(token, "GET", f"/databases/{database_id}").get("data_sources") or []
    if not sources:
        raise InputError("데이터베이스에 데이터 소스가 없습니다")
    return sources[0]["id"]


READ_TEXT_LIMIT = 2000  # preview(80자)가 잘린 블록의 전체 글 상한


def _read_block(token: str, i: int, b: dict) -> dict:
    """{index, block_id, type, preview}에 더해: 글이 80자를 넘으면 text(전체), 안에 블록이 있으면(콜아웃·토글·컬럼 등)
    has_children과 inner(안쪽 글, 들여쓰기로 깊이 표시). 콜아웃에 두 줄 이상 쓰면 둘째 줄부터는 안쪽 블록으로 저장된다."""
    out = {"index": i, "block_id": b["id"], "type": b["type"], "preview": _preview(b)}
    t = b["type"]
    full = block_text(b)
    if len(full) > 80:
        out["text"] = full[:READ_TEXT_LIMIT] + ("…" if len(full) > READ_TEXT_LIMIT else "")
    if b.get("has_children") and t not in ("child_page", "child_database"):
        from app import notion_profile as npf  # notion_profile이 이 모듈을 import하므로 여기서
        r = npf._Reader(token)
        try:
            r.blocks_of(children_id(b), 0)
        except NotionError as e:
            out.update(has_children=True, inner=None, inner_error=f"안쪽 블록을 읽지 못함 (HTTP {e.status} {e.code})")
            return out
        out.update(has_children=True, inner="\n".join(r.lines)[:npf.PAGE_CHARS])
        if r.cut:
            out["inner_truncated"] = True
    return out


def read(token: str, page_id: str | None = None, database_id: str | None = None) -> dict:
    """Page → its top-level blocks {index, block_id, type, preview, text?, has_children?, inner?} (an inline
    database shows up as type child_database, block_id = its database_id). 콜아웃·토글 안쪽 글은 inner.
    Database → its rows {index, row_id, values}."""
    if bool(page_id) == bool(database_id):
        raise InputError("page_id 또는 database_id 중 하나만 주세요")
    if page_id:
        blocks = _paginate(token, "GET", f"/blocks/{page_id}/children?page_size=100")
        return {"page_id": page_id, "blocks": [_read_block(token, i, b) for i, b in enumerate(blocks)]}
    ds_id = _data_source(token, database_id)
    rows = _paginate(token, "POST", f"/data_sources/{ds_id}/query", {"page_size": 100})
    return {"database_id": database_id, "rows": [
        {"index": i, "row_id": r["id"], "values": {n: _simple(p) for n, p in r["properties"].items()}}
        for i, r in enumerate(rows)]}


# --- edit -------------------------------------------------------------------

def _prop_value(t: str, v) -> dict:
    if t == "title":
        return {"title": _rt(str(v))}
    if t == "rich_text":
        return {"rich_text": _rt(str(v))}
    if t in ("select", "status"):
        return {t: {"name": str(v)} if v else None}
    if t == "multi_select":
        return {"multi_select": [{"name": str(x)} for x in (v if isinstance(v, list) else [v])]}
    if t == "date":
        if not v:
            return {"date": None}
        start, end = (v["start"], v.get("end")) if isinstance(v, dict) else (str(v), None)
        if not _DATE.match(start) or (end and not _DATE.match(end)):
            raise InputError(f"날짜는 YYYY-MM-DD 형식이어야 합니다: {v}")
        return {"date": {"start": start, **({"end": end} if end else {})}}
    if t == "checkbox":
        if not isinstance(v, bool):
            raise InputError(f"체크박스 값은 true/false여야 합니다: {v}")
        return {"checkbox": v}
    if t == "number":
        return {"number": v}
    if t == "relation":
        return {"relation": [{"id": x} for x in (v if isinstance(v, list) else [v])]}
    if t in ("url", "email", "phone_number"):
        return {t: v or None}
    raise InputError(f"이 속성 형식은 수정할 수 없습니다: {t}")


def _props_payload(token: str, ds_id: str, values: dict) -> tuple[dict, dict]:
    """(payload, schema types) for {property name: simple value}; unknown names are rejected."""
    schema = {n: p["type"] for n, p in request(token, "GET", f"/data_sources/{ds_id}")["properties"].items()}
    unknown = set(values) - set(schema)
    if unknown:
        raise InputError(f"없는 속성: {', '.join(sorted(unknown))} (있는 속성: {', '.join(schema)})")
    return {n: _prop_value(schema[n], v) for n, v in values.items()}, schema


def _anchor(block_id: str | None) -> str | None:
    """넣을 자리: 'start'(대소문자·공백 무시)면 START, 그 밖엔 그대로."""
    b = (block_id or "").strip()
    return START if b.lower() == START else (b or None)


def _own_block(token: str, page_id: str, block_id: str) -> dict:
    b = request(token, "GET", f"/blocks/{block_id}")
    parent = b.get("parent") or {}
    if parent.get("type") != "page_id" or _norm_id(parent.get("page_id")) != _norm_id(page_id) or b.get("in_trash"):
        raise InputError(f"이 페이지의 블록이 아닙니다: {block_id} (read 결과의 block_id만 쓸 수 있어요)")
    return b


def _own_row(token: str, database_id: str, row_id: str) -> dict:
    r = request(token, "GET", f"/pages/{row_id}")
    parent = r.get("parent") or {}
    if _norm_id(parent.get("database_id")) != _norm_id(database_id) or r.get("in_trash"):
        raise InputError(f"이 데이터베이스의 행이 아닙니다: {row_id} (read 결과의 row_id만 쓸 수 있어요)")
    return r


def _restorable(b: dict) -> dict:
    """The block as a children[] entry, for undo (re-adding it gives a new id)."""
    t = b["type"]
    body = {k: v for k, v in (b.get(t) or {}).items() if k in ("rich_text", "checked", "icon", "color", "language")}
    return {"type": t, t: body}


def edit(token: str, action: str, *, page_id: str | None = None, database_id: str | None = None,
         block_id: str | None = None, block_ids: list[str] | None = None, row_id: str | None = None,
         text: str | None = None, checked: bool | None = None, values: dict | None = None) -> dict:
    """update_block / delete_blocks (page_id) and add_row / update_row (database_id).
    Every block/row is checked to belong to the given page/database, and the
    content before the change comes back as "before" (undo)."""
    if action == "update_block":
        if not page_id or not block_id or (text is None and checked is None):
            raise InputError("update_block에는 page_id, block_id, text 또는 checked가 필요합니다")
        b = _own_block(token, page_id, block_id)
        t = b["type"]
        if t not in TEXT_BLOCKS:
            raise InputError(f"이 블록 형식은 글 수정이 안 됩니다: {t}")
        if checked is not None and t != "to_do":
            raise InputError("checked는 to_do 블록에만 쓸 수 있습니다")
        patch = {**({"rich_text": rich(text)} if text is not None else {}),
                 **({"checked": checked} if checked is not None else {})}
        request(token, "PATCH", f"/blocks/{block_id}", {t: patch})
        return {"action": action, "block_id": block_id, "before": _restorable(b)}
    if action == "delete_blocks":
        ids = block_ids or ([block_id] if block_id else [])
        if not page_id or not ids:
            raise InputError("delete_blocks에는 page_id와 block_ids가 필요합니다")
        blocks = [_own_block(token, page_id, i) for i in ids]  # verify all before deleting any
        for i in ids:
            request(token, "DELETE", f"/blocks/{i}")
        return {"action": action, "deleted": ids, "before": [
            {"block_id": b["id"], "block": _restorable(b)} for b in blocks]}
    if action == "insert_blocks":
        if not page_id or not (text or "").strip():
            raise InputError("insert_blocks에는 page_id와 text(넣을 내용)가 필요합니다")
        block_id = _anchor(block_id)
        if block_id and block_id != START:
            _own_block(token, page_id, block_id)  # 이 페이지 맨 위 단계의 블록 뒤에만 넣는다
        new_ids = append_children(token, page_id, paragraphs(normalize_newlines(text)), block_id or None)
        return {"action": action, "page_id": page_id, "after_block_id": block_id or None, "inserted": new_ids,
                "before": None}
    if action == "add_row":
        if not database_id or not values:
            raise InputError("add_row에는 database_id와 values가 필요합니다")
        ds_id = _data_source(token, database_id)
        payload, _ = _props_payload(token, ds_id, values)
        row = request(token, "POST", "/pages", {"parent": {"type": "data_source_id", "data_source_id": ds_id},
                                                "properties": payload})
        return {"action": action, "row_id": row["id"], "before": None}
    if action == "update_row":
        if not database_id or not row_id or not values:
            raise InputError("update_row에는 database_id, row_id, values가 필요합니다")
        r = _own_row(token, database_id, row_id)
        ds_id = (r.get("parent") or {}).get("data_source_id") or _data_source(token, database_id)
        payload, _ = _props_payload(token, ds_id, values)
        request(token, "PATCH", f"/pages/{row_id}", {"properties": payload})
        return {"action": action, "row_id": row_id,
                "before": {n: _simple(r["properties"][n]) for n in values}}
    raise InputError(f"알 수 없는 action: {action} (update_block, delete_blocks, insert_blocks, add_row, update_row)")


def preview_edit(token: str, action: str, *, page_id: str | None = None, database_id: str | None = None,
                 block_id: str | None = None, block_ids: list[str] | None = None, row_id: str | None = None,
                 values: dict | None = None, text: str | None = None) -> dict:
    """edit()과 같은 확인(소속·형식)만 하고 아무것도 바꾸지 않는다. 사람 확인 카드에 쓸 "지금 상태"를 돌려준다."""
    if action == "update_block":
        if not page_id or not block_id:
            raise InputError("update_block에는 page_id, block_id가 필요합니다")
        b = _own_block(token, page_id, block_id)
        if b["type"] not in TEXT_BLOCKS:
            raise InputError(f"이 블록 형식은 글 수정이 안 됩니다: {b['type']}")
        return {"action": action, "block_id": block_id, "before": _preview(b)}
    if action == "delete_blocks":
        ids = block_ids or ([block_id] if block_id else [])
        if not page_id or not ids:
            raise InputError("delete_blocks에는 page_id와 block_ids가 필요합니다")
        blocks = [_own_block(token, page_id, i) for i in ids]
        return {"action": action, "blocks": [{"block_id": b["id"], "preview": _preview(b)} for b in blocks]}
    if action == "insert_blocks":
        if not page_id or not (text or "").strip():
            raise InputError("insert_blocks에는 page_id와 text(넣을 내용)가 필요합니다")
        block_id = _anchor(block_id)
        where = ("(페이지 맨 위)" if block_id == START else _preview(_own_block(token, page_id, block_id)) if block_id
                 else "(페이지 끝)")
        n = 200
        return {"action": action, "target_title": _page_title(token, page_id), "after": where,
                "content_preview": text[:n] + ("…" if len(text) > n else "")}
    if action == "add_row":
        if not database_id or not values:
            raise InputError("add_row에는 database_id와 values가 필요합니다")
        _data_source(token, database_id)  # 있는 데이터베이스인지만 확인
        return {"action": action, "values": values}
    if action == "update_row":
        if not database_id or not row_id or not values:
            raise InputError("update_row에는 database_id, row_id, values가 필요합니다")
        r = _own_row(token, database_id, row_id)
        ds_id = (r.get("parent") or {}).get("data_source_id") or _data_source(token, database_id)
        _props_payload(token, ds_id, values)  # 속성 이름이 유효한지는 여기서 미리 확인 (실행 때와 같은 오류를 미리 알림)
        return {"action": action, "row_id": row_id, "before": {n: _simple(r["properties"][n]) for n in values if n in r["properties"]},
                "after": values}
    raise InputError(f"알 수 없는 action: {action} (update_block, delete_blocks, insert_blocks, add_row, update_row)")


# --- move -------------------------------------------------------------------
MOVABLE_BLOCKS = TEXT_BLOCKS + ("code", "divider")


def move(token: str, target_page_id: str, page_ids: list[str] | None = None,
         from_page_id: str | None = None, block_ids: list[str] | None = None, after_block_id: str | None = None) -> dict:
    """페이지는 노션 이동 API로 옮기고(링크·하위 내용 그대로), 블록은 API로 옮길 수 없어 대상에 복사한 뒤 원본을 지운다
    (after_block_id가 있으면 대상 페이지의 그 블록 바로 뒤에, 없으면 끝에).
    블록은 모두 확인한 뒤에 복사하고, 복사가 끝난 뒤에만 지운다 (중간에 실패해도 원본은 남는다)."""
    if not target_page_id or not (page_ids or block_ids):
        raise InputError("target_page_id와 page_ids 또는 block_ids가 필요합니다")
    moved_pages = []
    for pid in page_ids or []:
        if _norm_id(pid) == _norm_id(target_page_id):
            raise InputError("페이지를 자기 자신 안으로 옮길 수 없습니다")
        page = request(token, "POST", f"/pages/{pid}/move", {"parent": {"type": "page_id", "page_id": target_page_id}})
        if _norm_id((page.get("parent") or {}).get("page_id")) != _norm_id(target_page_id):
            raise InputError(f"노션이 이동을 반영하지 않았습니다: {pid}")
        moved_pages.append({"page_id": pid, "page_url": page.get("url")})
    moved_blocks = []
    if block_ids:
        if not from_page_id:
            raise InputError("block_ids를 옮길 때는 from_page_id(원래 페이지)가 필요합니다")
        blocks = [_own_block(token, from_page_id, i) for i in block_ids]
        for b in blocks:
            if b["type"] == "child_page":
                raise InputError(f"하위 페이지는 page_ids로 옮기세요: {b['id']}")
            if b["type"] not in MOVABLE_BLOCKS or b.get("has_children"):
                raise InputError(f"이 블록은 옮길 수 없습니다 ({b['type']}{', 안에 다른 블록이 있음' if b.get('has_children') else ''}): {b['id']}")
        after_block_id = _anchor(after_block_id)
        if after_block_id and after_block_id != START:
            _own_block(token, target_page_id, after_block_id)
        append_children(token, target_page_id, [_restorable(b) for b in blocks], after_block_id)
        for b in blocks:
            request(token, "DELETE", f"/blocks/{b['id']}")
        moved_blocks = [b["id"] for b in blocks]
    return {"target_page_id": target_page_id, "moved_pages": moved_pages, "moved_blocks": moved_blocks,
            "after_block_id": after_block_id}


def preview_move(token: str, target_page_id: str, page_ids: list[str] | None = None,
                 from_page_id: str | None = None, block_ids: list[str] | None = None,
                 after_block_id: str | None = None) -> dict:
    """move()와 같은 확인만 하고 아무것도 옮기지 않는다."""
    if not target_page_id or not (page_ids or block_ids):
        raise InputError("target_page_id와 page_ids 또는 block_ids가 필요합니다")
    pages = []
    for pid in page_ids or []:
        if _norm_id(pid) == _norm_id(target_page_id):
            raise InputError("페이지를 자기 자신 안으로 옮길 수 없습니다")
        pages.append({"page_id": pid, "title": _page_title(token, pid)})
    blocks = []
    if block_ids:
        if not from_page_id:
            raise InputError("block_ids를 옮길 때는 from_page_id(원래 페이지)가 필요합니다")
        for b in [_own_block(token, from_page_id, i) for i in block_ids]:
            if b["type"] == "child_page":
                raise InputError(f"하위 페이지는 page_ids로 옮기세요: {b['id']}")
            if b["type"] not in MOVABLE_BLOCKS or b.get("has_children"):
                raise InputError(f"이 블록은 옮길 수 없습니다 ({b['type']}{', 안에 다른 블록이 있음' if b.get('has_children') else ''}): {b['id']}")
            blocks.append({"block_id": b["id"], "preview": _preview(b)})
    after = None
    if after_block_id:
        if not block_ids:
            raise InputError("after_block_id는 block_ids를 옮길 때만 쓸 수 있습니다 (페이지는 대상 페이지 끝에 들어갑니다)")
        after_block_id = _anchor(after_block_id)
        after = "(페이지 맨 위)" if after_block_id == START else _preview(_own_block(token, target_page_id, after_block_id))
    return {"target_page_id": target_page_id, "target_title": _page_title(token, target_page_id), "pages": pages, "blocks": blocks,
            "after": after}


# --- notes (free-form, verbatim) ---------------------------------------------
def page_parent(parent_page_id: str | None) -> dict:
    """위치를 안 주면 워크스페이스 최상위(노션 사이드바의 개인 페이지)에 만든다. 공개 OAuth 통합만 가능."""
    return {"type": "page_id", "page_id": parent_page_id} if parent_page_id else {"type": "workspace", "workspace": True}


def note(token: str, title: str, content: str, parent_page_id: str | None = None) -> dict:
    """제목·본문을 받은 그대로(고치지 않고) 페이지로 만든다. 줄마다 문단 하나, 빈 줄도 그대로."""
    if not title or not title.strip():
        raise InputError("노트 제목이 필요합니다")
    blocks = paragraphs(normalize_newlines(content)) if content else []
    page = create_page(token, {"parent": page_parent(parent_page_id),
                               "properties": {"title": {"title": _rt(title)}}}, blocks)
    return {"page_id": page["id"], "page_url": page.get("url"), "parent_page_id": parent_page_id,
            "in_workspace_root": not parent_page_id}
