"""Dify 스트리밍 응답(SSE) 읽기. 네트워크를 쓰지 않는 순수 코드라 Dify 없이 테스트로 확인할 수 있다.

Dify가 보내는 모양 (api/core/app/apps/base_app_generator.py convert_to_event_stream):
- 이벤트 한 건은 `data: {JSON}\\n\\n`
- 10초쯤 조용하면 `data:` 없이 `event: ping\\n\\n` 만 온다 (연결 유지용)

앱 종류마다 이벤트 이름이 다르다. 둘 다 받는다:
- Agent 앱 : agent_message(답 조각) · agent_thought(도구 사용) · message_file · message_end
- Chatflow : workflow_started · node_started/node_finished · message(답 조각) · workflow_finished · message_end

부르는 쪽(서버·화면)이 앱 종류를 몰라도 되게, 한 가지 모양({"type": ...})으로 바꿔서 돌려준다.
모르는 이벤트는 조용히 버린다 (Dify가 이벤트를 추가해도 대화가 끊기지 않게).
"""
from __future__ import annotations

import ast
import json
from collections.abc import Iterable, Iterator
from typing import Any

# 답 본문이 흘러오는 이벤트. message=Chatflow, agent_message=Agent 앱
ANSWER_EVENTS = ("message", "agent_message")
# 노드가 성공으로 끝난 상태. 나머지(failed·exception·stopped)는 실패로 본다
NODE_OK = ("succeeded",)
# 워크플로가 답을 낸 것으로 보는 상태. partial-succeeded는 일부 노드가 실패했어도 출력은 있다
WORKFLOW_OK = ("succeeded", "partial-succeeded")

# 도구 입력(tool_input)·노드 입력(inputs)에서 "어떤 대상을 다루는 중인지" 보여 줘도 되는 값만 꺼낸다.
# 본문·검색어 원문 전체·토큰 같은 민감하거나 긴 값은 절대 여기 들어가지 않게, 짧은 이름류 키만 허용한다.
_DETAIL_KEYS = ("page_title", "title", "name", "page", "subject", "qual", "keyword", "query", "q")
_DETAIL_MAX = 40


def _short_detail(raw: str | dict | None) -> str:
    """화면 한 줄에 보여줄 짧은 대상 (예: 페이지 제목). 없거나 못 믿을 모양이면 빈 문자열."""
    if isinstance(raw, str):
        if not raw:
            return ""
        try:
            raw = json.loads(raw)
        except ValueError:
            return ""
    if not isinstance(raw, dict):
        return ""
    for key in _DETAIL_KEYS:
        v = raw.get(key)
        if isinstance(v, str) and v.strip():
            v = v.strip()
            return v if len(v) <= _DETAIL_MAX else v[: _DETAIL_MAX - 1] + "…"
    return ""


def _merge_keep(prev: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """prev 를 new 값으로 갱신하되, new 쪽이 빈 값(falsy)이면 prev 값을 그대로 둔다
    (예: node_finished 에 inputs 가 안 실려 와도 node_started 때 꺼낸 detail을 잃지 않는다)."""
    prev.update({k: v for k, v in new.items() if v not in (None, "", {}, [])})
    return prev


def _record(data: list[str], name: str) -> dict[str, Any] | None:
    """SSE 한 건(모아 둔 data 줄 + event 이름) → 이벤트 dict. 비거나 JSON이 아니면 None."""
    text = "\n".join(data)
    if not text:
        return {"event": name} if name else None  # data 없이 이름만 오는 ping
    try:
        got = json.loads(text)
    except ValueError:
        return None
    if not isinstance(got, dict):
        return None
    if name and "event" not in got:
        got["event"] = name
    return got


def sse_events(lines: Iterable[str | bytes]) -> Iterator[dict[str, Any]]:
    """SSE 줄(httpx 의 iter_lines 결과) → 이벤트 dict. 줄 끝 개행·바이트·주석 줄을 알아서 처리한다.

    빈 줄이 이벤트 구분이지만, 빈 줄 없이 data 줄이 이어져도 한 건씩 끊어 준다
    (프록시가 빈 줄을 합치는 경우가 있다). JSON이 아직 안 끝났으면 다음 줄을 이어 붙인다.
    """
    data: list[str] = []
    name = ""
    for raw in lines:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        line = line.rstrip("\r\n")
        if not line:  # 빈 줄 = 이벤트 끝
            got = _record(data, name)
            data, name = [], ""
            if got:
                yield got
            continue
        if line.startswith(":"):  # 주석 (프록시가 넣는 keep-alive)
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):  # `data: {...}` 의 한 칸
            value = value[1:]
        if field == "data":
            if data:
                got = _record(data, name)
                if got:  # 여기까지가 온전한 한 건이면 끊고 새로 시작
                    yield got
                    data, name = [], ""
            data.append(value)
        elif field == "event":
            name = value
        # id·retry 는 Dify가 쓰지 않는다
    got = _record(data, name)
    if got:
        yield got


class Reply:
    """이벤트를 하나씩 넣으면(feed) 화면에 보낼 갱신 목록을 돌려주고, 전체 답은 answer 에 쌓인다.

    갱신 모양:
    - {"type": "delta",     "text"}                        답 조각 (이어 붙인다)
    - {"type": "replace",   "text"}                        답 전체를 갈아끼움 (Dify 민감어 치환)
    - {"type": "reasoning", "text"}                        생각 과정. 답이 아니므로 answer 에 넣지 않는다
    - {"type": "thought",   "position", "tool", "detail", "state"}                            Agent 앱
    - {"type": "step",      "id", "label", "node_type", "state", "status", "error", "detail"}       Chatflow
    - {"type": "file",      "url", "kind", "belongs_to"}
    - {"type": "paused",    "message", "node_title"}       사람 입력을 기다리며 멈춤
    - {"type": "error",     "code", "message"}
    - {"type": "done",      "answer", "conversation_id", "message_id", "metadata", "files"}

    "detail"은 화면 진행 목록 한 줄에 쓸 짧은 대상 이름(예: 읽은 노션 페이지 제목)이다. _short_detail()을 거쳐
    허용한 키의 짧은 문자열만 담기므로, 도구 입력·노드 입력의 나머지(본문·토큰·검색 결과 원문)는 여기 없다.
    thought도 같은 이유로 tool_input·observation·생각 글 원문은 화면에 보내지 않는다 (agent_token이 tool_input에 들어 있다).

    canary를 주면(시스템 프롬프트에 심어 둔 표식 문자열) 답 안에서 그 문자열을 계속 찾는다. 나타나면 시스템
    프롬프트 유출 의심으로 보고 지금까지 보인 내용을 "답을 보여줄 수 없다"로 바꿔치기(replace)하고 스트림을
    끝낸다(done=True, error.code="prompt_leak") — 부르는 쪽(app/main.py)은 이 코드를 보면 Dify 연결 자체를
    끊어 더 이상 아무것도 내보내지 않는다. 답 끝의 len(canary)-1 글자는 다음 조각이 올 때까지 내보내지 않고
    들고 있으므로, canary가 여러 조각에 나뉘어 와도 그 앞부분이 화면에 먼저 나가지 않는다. 들고 있던 글자는
    끝(message_end·flush())에 내보낸다.
    한계: canary가 글자 그대로 나올 때만 잡는다. 바꿔 말하거나(번역·인코딩·띄어쓰기 등) 형태가 바뀌면 못 잡는다.
    """
    LEAK_MESSAGE = "답변을 보여드릴 수 없어요 (내부 정보가 노출된 것으로 보여요)"

    def __init__(self, conversation_id: str = "", canary: str = ""):
        self.answer = ""
        self.reasoning = ""
        self.conversation_id = conversation_id
        self.message_id = ""
        self.task_id = ""
        self.metadata: dict[str, Any] = {}
        self.files: list[dict[str, Any]] = []
        self.thoughts: list[dict[str, Any]] = []  # Agent 앱이 쓴 도구
        self.steps: list[dict[str, Any]] = []  # Chatflow가 지난 노드
        self.error: dict[str, Any] | None = None
        self.done = False
        self._outputs: dict[str, Any] = {}  # workflow_finished 의 outputs (답 조각이 없을 때 쓸 답)
        self._canary = canary
        self._sent = 0  # answer 중 화면에 이미 내보낸 글자 수 (canary 검사 전 끝부분은 들고 있는다)

    def _leak_check(self) -> list[dict[str, Any]] | None:
        """answer를 막 바꾼 뒤 호출. 유출 의심이면 전체를 경고 문구로 바꿔치는 갱신을 돌려주고(그 외엔 None),
        done·error를 세팅해 부르는 쪽이 스트림을 끊게 한다."""
        if not self._canary or self._canary not in self.answer:
            return None
        self.answer = self.LEAK_MESSAGE
        self._sent = len(self.answer)
        self.error = {"code": "prompt_leak", "message": self.LEAK_MESSAGE}
        self.done = True
        return [{"type": "replace", "text": self.answer}]

    def _safe_end(self) -> int:
        """answer 중 지금 내보내도 되는 끝 위치. canary의 앞부분일 수 있는 마지막 len(canary)-1 글자는 남긴다."""
        hold = len(self._canary) - 1 if self._canary else 0
        return max(self._sent, len(self.answer) - hold)

    def _emit_delta(self) -> list[dict[str, Any]]:
        leak = self._leak_check()
        if leak:
            return leak
        end = self._safe_end()
        text, self._sent = self.answer[self._sent:end], end
        return [{"type": "delta", "text": text}] if text else []

    def _emit_replace(self) -> list[dict[str, Any]]:
        leak = self._leak_check()
        if leak:
            return leak
        self._sent = max(0, len(self.answer) - (len(self._canary) - 1 if self._canary else 0))
        return [{"type": "replace", "text": self.answer[:self._sent]}]

    def flush(self) -> list[dict[str, Any]]:
        """스트림이 끝날 때 들고 있던 끝 글자를 내보낸다 (끝까지 canary가 완성되지 않았으므로 안전)."""
        if self.error and self.error.get("code") == "prompt_leak":
            return []
        text, self._sent = self.answer[self._sent:], len(self.answer)
        return [{"type": "delta", "text": text}] if text else []

    # ---------- 결과 ----------

    def result(self) -> dict[str, Any]:
        """끝난 뒤(또는 중간에 끊겼을 때) 지금까지 모은 답. answer 가 비면 워크플로 출력에서 찾는다."""
        return {"type": "done", "answer": self.answer or self._output_answer(),
                "conversation_id": self.conversation_id, "message_id": self.message_id,
                "metadata": self.metadata, "files": self.files}

    def _output_answer(self) -> str:
        """Chatflow 가 답 노드 없이 끝나면 message 이벤트가 없다. workflow_finished 의 outputs 에서 찾는다."""
        out = self._outputs
        if not isinstance(out, dict):
            return ""
        for key in ("answer", "text", "output", "result"):
            v = out.get(key)
            if isinstance(v, str) and v:
                return v
        return ""

    # ---------- 이벤트 ----------

    def feed(self, e: dict[str, Any]) -> list[dict[str, Any]]:
        """이벤트 하나 → 화면에 보낼 갱신 목록 (보낼 게 없으면 빈 목록)."""
        ev = e.get("event") or ""
        # 봉투(conversation_id·message_id·task_id)는 모든 이벤트에 실려 온다
        self.conversation_id = e.get("conversation_id") or self.conversation_id
        self.message_id = e.get("message_id") or self.message_id
        self.task_id = e.get("task_id") or self.task_id

        if ev in ANSWER_EVENTS:
            self.answer += e.get("answer") or ""
            return self._emit_delta()

        if ev == "message_replace":  # 답 전체를 바꿔서 다시 보냄
            self.answer = e.get("answer") or ""
            return self._emit_replace()

        if ev == "text_chunk":  # Workflow(완성형) 앱의 답 조각. Chatflow 는 message 를 쓴다
            self.answer += (e.get("data") or {}).get("text") or ""
            return self._emit_delta()

        if ev == "text_replace":
            self.answer = (e.get("data") or {}).get("text") or ""
            return self._emit_replace()

        if ev == "reasoning_chunk":  # 생각 과정. 답이 아니므로 answer 와 섞지 않는다
            text = (e.get("data") or {}).get("reasoning") or ""
            self.reasoning += text
            return [{"type": "reasoning", "text": text}] if text else []

        if ev == "agent_thought":
            return self._thought(e)

        if ev in ("workflow_started", "node_started", "node_finished", "workflow_finished"):
            return self._step(ev, e)

        if ev == "message_file":  # Agent 앱이 만든 파일 (그림 등)
            f = {"url": e.get("url") or "", "kind": e.get("type") or "", "belongs_to": e.get("belongs_to") or ""}
            self.files.append(f)
            return [{"type": "file", **f}]

        if ev == "message_end":
            self.metadata = dict(e.get("metadata") or {})
            self.files += [f for f in (e.get("files") or []) if isinstance(f, dict)]
            self.done = True
            return self.flush() + [self.result()]

        if ev in ("human_input_required", "workflow_paused"):
            d = e.get("data") or {}
            self.error = {"code": ev, "message": d.get("form_content") or "사람 입력을 기다리는 중"}
            return [{"type": "paused", "message": self.error["message"], "node_title": d.get("node_title") or ""}]

        if ev == "error":
            self.error = {"code": e.get("code") or "", "message": e.get("message") or ""}
            self.done = True
            return self.flush() + [{"type": "error", **self.error}]

        if ev == "agent_log":  # Chatflow 에이전트 노드 안의 도구 호출. "CALL 도구" 로그만 진행 목록 한 줄이 된다
            return self._tool_call(e.get("data") or {})

        # ping·tts_message·node_retry·iteration_*·loop_* 등은 화면에 쓸 게 없다
        return []

    def _tool_call(self, d: dict[str, Any]) -> list[dict[str, Any]]:
        label = str(d.get("label") or "")
        if not label.startswith("CALL "):  # "ROUND n"·"… Thought" 는 도구 호출이 아니다
            return []
        status = d.get("status") or ""
        out = (d.get("data") or {}).get("output")
        args = None
        if isinstance(out, dict):
            args = out.get("tool_call_input")
        elif isinstance(out, str) and "tool_call_input" in out:
            try:  # Dify 가 파이썬 repr 문자열로 준다. literal_eval 은 값만 읽고 코드는 실행하지 않는다
                args = ast.literal_eval(out).get("tool_call_input")
            except (ValueError, SyntaxError, AttributeError):
                args = None
        step = {"id": d.get("id") or "", "label": label.removeprefix("CALL "), "node_type": "agent_tool",
                "state": "running" if status == "start" else "done" if status == "success" else "failed",
                "status": status, "error": d.get("error") or "", "detail": _short_detail(args)}
        prev = next((s for s in self.steps if s["id"] == step["id"]), None)
        if prev is None:
            self.steps.append(step)
        else:
            step = dict(_merge_keep(prev, step))
        return [{"type": "step", **step}]

    def _thought(self, e: dict[str, Any]) -> list[dict[str, Any]]:
        """Agent 앱: 같은 position 으로 생각 → 도구 호출 → 결과(observation) 순서로 여러 번 온다. 같은 칸을 갱신한다.
        화면에는 position·tool·detail·state 만 보낸다. tool_input(agent_token 포함)·observation(검색 결과 원문)·
        생각 글은 여기서 버린다 — 그대로 SSE로 나가면 브라우저와 localStorage(단계 기록)에 남는다."""
        pos = e.get("position")
        if not isinstance(pos, int):
            pos = len(self.thoughts) + 1
        got = {"position": pos, "tool": e.get("tool") or "", "detail": _short_detail(e.get("tool_input")),
               "state": "done" if e.get("observation") else "running"}
        prev = next((t for t in self.thoughts if t["position"] == pos), None)
        if prev is None:
            self.thoughts.append(got)
        else:
            if prev["state"] == "done":  # 결과까지 받은 칸이 뒤늦은 조각 때문에 다시 진행 중으로 돌아가지 않게
                got["state"] = "done"
            got = dict(_merge_keep(prev, got))
        return [{"type": "thought", **got}] if (e.get("thought") or got["tool"]) else []

    def _step(self, ev: str, e: dict[str, Any]) -> list[dict[str, Any]]:
        """Chatflow: 워크플로·노드 진행. 화면에는 "지금 무엇을 하는 중"만 보여 주면 된다."""
        d = e.get("data") or {}
        if ev == "workflow_started":  # label이 없는 것으로 "노드가 아니라 워크플로 전체"를 알린다 (화면은 이 칸을 목록에 안 보여줘도 됨)
            self._outputs = {}
            return [{"type": "step", "id": e.get("workflow_run_id") or "", "label": "", "node_type": "",
                     "state": "running", "status": "running", "error": "", "detail": ""}]

        if ev == "workflow_finished":
            status = d.get("status") or ""
            self._outputs = d.get("outputs") or {}
            self.files += [f for f in (d.get("files") or []) if isinstance(f, dict)]
            if status not in WORKFLOW_OK and not self.answer:
                # 답이 하나도 없이 실패한 때만 오류다. 답이 있으면 보여 주고 끝낸다
                self.error = {"code": status or "workflow_failed", "message": d.get("error") or "워크플로가 끝나지 못했어요"}
            return [{"type": "step", "id": e.get("workflow_run_id") or "", "label": "", "node_type": "",
                     "state": "done" if status in WORKFLOW_OK else "failed",
                     "status": status, "error": d.get("error") or "", "detail": ""}]

        node_id = d.get("node_id") or d.get("id") or ""
        label = d.get("title") or d.get("node_type") or ""
        detail = _short_detail(d.get("inputs"))
        if ev == "node_started":
            step = {"id": node_id, "label": label, "node_type": d.get("node_type") or "",
                    "state": "running", "status": "running", "error": "", "detail": detail}
            self.steps.append(step)
            return [{"type": "step", **step}]

        status = d.get("status") or ""
        step = {"id": node_id, "label": label, "node_type": d.get("node_type") or "",
                "state": "done" if status in NODE_OK else "failed", "status": status, "error": d.get("error") or "",
                "detail": detail}
        prev = next((s for s in self.steps if s["id"] == node_id), None)
        if prev is None:
            self.steps.append(step)
        else:
            step = dict(_merge_keep(prev, step))  # node_finished 에 inputs 가 없어도 먼저 꺼낸 detail을 잃지 않는다
        return [{"type": "step", **step}]


def collect(lines: Iterable[str | bytes], conversation_id: str = "", canary: str = "") -> Reply:
    """SSE 줄을 끝까지 읽어 Reply 하나로. 조각조각 보여 줄 필요 없는 곳(요약·키워드 만들기)에서 쓴다."""
    reply = Reply(conversation_id, canary=canary)
    for e in sse_events(lines):
        reply.feed(e)
    return reply
