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

import json
from collections.abc import Iterable, Iterator
from typing import Any

# 답 본문이 흘러오는 이벤트. message=Chatflow, agent_message=Agent 앱
ANSWER_EVENTS = ("message", "agent_message")
# 노드가 성공으로 끝난 상태. 나머지(failed·exception·stopped)는 실패로 본다
NODE_OK = ("succeeded",)
# 워크플로가 답을 낸 것으로 보는 상태. partial-succeeded는 일부 노드가 실패했어도 출력은 있다
WORKFLOW_OK = ("succeeded", "partial-succeeded")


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
    - {"type": "thought",   "position", "thought", "tool", "tool_input", "observation"}   Agent 앱
    - {"type": "step",      "id", "label", "node_type", "state", "status", "error"}       Chatflow
    - {"type": "file",      "url", "kind", "belongs_to"}
    - {"type": "paused",    "message", "node_title"}       사람 입력을 기다리며 멈춤
    - {"type": "error",     "code", "message"}
    - {"type": "done",      "answer", "conversation_id", "message_id", "metadata", "files"}
    """

    def __init__(self, conversation_id: str = ""):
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
            text = e.get("answer") or ""
            self.answer += text
            return [{"type": "delta", "text": text}] if text else []

        if ev == "message_replace":  # 답 전체를 바꿔서 다시 보냄
            self.answer = e.get("answer") or ""
            return [{"type": "replace", "text": self.answer}]

        if ev == "text_chunk":  # Workflow(완성형) 앱의 답 조각. Chatflow 는 message 를 쓴다
            text = (e.get("data") or {}).get("text") or ""
            self.answer += text
            return [{"type": "delta", "text": text}] if text else []

        if ev == "text_replace":
            self.answer = (e.get("data") or {}).get("text") or ""
            return [{"type": "replace", "text": self.answer}]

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
            return [self.result()]

        if ev in ("human_input_required", "workflow_paused"):
            d = e.get("data") or {}
            self.error = {"code": ev, "message": d.get("form_content") or "사람 입력을 기다리는 중"}
            return [{"type": "paused", "message": self.error["message"], "node_title": d.get("node_title") or ""}]

        if ev == "error":
            self.error = {"code": e.get("code") or "", "message": e.get("message") or ""}
            self.done = True
            return [{"type": "error", **self.error}]

        # ping·tts_message·agent_log·node_retry·iteration_*·loop_* 등은 화면에 쓸 게 없다
        return []

    def _thought(self, e: dict[str, Any]) -> list[dict[str, Any]]:
        """Agent 앱: 같은 position 으로 생각 → 도구 호출 → 결과(observation) 순서로 여러 번 온다. 같은 칸을 갱신한다."""
        pos = e.get("position")
        if not isinstance(pos, int):
            pos = len(self.thoughts) + 1
        got = {"position": pos, "thought": e.get("thought") or "", "tool": e.get("tool") or "",
               "tool_input": e.get("tool_input") or "", "observation": e.get("observation") or ""}
        prev = next((t for t in self.thoughts if t["position"] == pos), None)
        if prev is None:
            self.thoughts.append(got)
        else:
            prev.update({k: v for k, v in got.items() if v})  # 빈 값으로 덮어쓰지 않는다
            got = dict(prev)
        return [{"type": "thought", **got}] if (got["thought"] or got["tool"]) else []

    def _step(self, ev: str, e: dict[str, Any]) -> list[dict[str, Any]]:
        """Chatflow: 워크플로·노드 진행. 화면에는 "지금 무엇을 하는 중"만 보여 주면 된다."""
        d = e.get("data") or {}
        if ev == "workflow_started":
            self._outputs = {}
            return [{"type": "step", "id": e.get("workflow_run_id") or "", "label": "", "node_type": "",
                     "state": "running", "status": "running", "error": ""}]

        if ev == "workflow_finished":
            status = d.get("status") or ""
            self._outputs = d.get("outputs") or {}
            self.files += [f for f in (d.get("files") or []) if isinstance(f, dict)]
            if status not in WORKFLOW_OK and not self.answer:
                # 답이 하나도 없이 실패한 때만 오류다. 답이 있으면 보여 주고 끝낸다
                self.error = {"code": status or "workflow_failed", "message": d.get("error") or "워크플로가 끝나지 못했어요"}
            return [{"type": "step", "id": e.get("workflow_run_id") or "", "label": "", "node_type": "",
                     "state": "done" if status in WORKFLOW_OK else "failed",
                     "status": status, "error": d.get("error") or ""}]

        node_id = d.get("node_id") or d.get("id") or ""
        label = d.get("title") or d.get("node_type") or ""
        if ev == "node_started":
            step = {"id": node_id, "label": label, "node_type": d.get("node_type") or "",
                    "state": "running", "status": "running", "error": ""}
            self.steps.append(step)
            return [{"type": "step", **step}]

        status = d.get("status") or ""
        step = {"id": node_id, "label": label, "node_type": d.get("node_type") or "",
                "state": "done" if status in NODE_OK else "failed", "status": status, "error": d.get("error") or ""}
        prev = next((s for s in self.steps if s["id"] == node_id), None)
        if prev is None:
            self.steps.append(step)
        else:
            prev.update(step)
        return [{"type": "step", **step}]


def collect(lines: Iterable[str | bytes], conversation_id: str = "") -> Reply:
    """SSE 줄을 끝까지 읽어 Reply 하나로. 조각조각 보여 줄 필요 없는 곳(요약·키워드 만들기)에서 쓴다."""
    reply = Reply(conversation_id)
    for e in sse_events(lines):
        reply.feed(e)
    return reply
