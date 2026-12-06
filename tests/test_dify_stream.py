"""Dify 스트리밍 이벤트 읽기 (네트워크 없음).

이벤트 모양은 Dify 소스(api/core/app/entities/task_entities.py 의 StreamEvent·*StreamResponse,
api/core/app/apps/base_app_generator.py 의 convert_to_event_stream)를 그대로 따랐다.
Agent 앱과 Chatflow 는 이벤트 이름이 달라서 둘 다 확인한다.
"""
import json

import pytest

from app import dify_stream as DS

C = {"conversation_id": "conv-1", "message_id": "msg-1", "task_id": "task-1", "created_at": 1764000000}


def wire(*events):
    """이벤트 dict → Dify가 실제로 보내는 줄. `data: {JSON}\\n\\n` 를 httpx iter_lines 가 끊은 모양."""
    lines = []
    for e in events:
        lines += ["data: " + json.dumps(e, ensure_ascii=False), ""]
    return lines


# ---------- 전선 위의 모양 (SSE) ----------

def test_reads_dify_wire_format_including_ping():
    """ping 은 data 없이 `event: ping` 만 온다 (10초 무응답 방지). 주석·CRLF·바이트 줄도 받는다."""
    lines = [b"data: {\"event\": \"message\", \"answer\": \"\xed\x95\x98\xec\x9d\xb4\"}\r", "", "event: ping", "",
             ": keep-alive", "", 'data: {"event": "message_end"}', ""]
    got = list(DS.sse_events(lines))
    assert [e["event"] for e in got] == ["message", "ping", "message_end"]
    assert got[0]["answer"] == "하이"


def test_survives_missing_blank_lines_and_broken_json():
    """빈 줄을 합치는 프록시가 있어도 한 건씩 끊고, 깨진 JSON 한 줄 때문에 나머지를 잃지 않는다."""
    lines = ['data: {"event": "message", "answer": "ㄱ"}', 'data: {"event": "message", "answer": "ㄴ"}',
             "data: {깨짐", "", 'data: {"event": "message", "answer": "ㄷ"}', ""]
    assert [e.get("answer") for e in DS.sse_events(lines)] == ["ㄱ", "ㄴ", "ㄷ"]


def test_joins_data_split_over_several_lines():
    """SSE 규격상 data 가 여러 줄로 쪼개질 수 있다. JSON이 끝날 때까지 이어 붙인다."""
    assert list(DS.sse_events(['data: {"event": "message",', 'data:  "answer": "나뉨"}', ""])) == \
        [{"event": "message", "answer": "나뉨"}]


def test_empty_stream_is_not_an_event():
    assert list(DS.sse_events([])) == [] and list(DS.sse_events(["", "", ": hi", ""])) == []


# ---------- Agent 앱 ----------

AGENT = wire(
    {**C, "event": "agent_thought", "id": "th-1", "position": 1, "thought": "시험 일정을 찾아볼게요",
     "tool": "", "tool_input": "", "observation": "", "message_files": []},
    {**C, "event": "agent_thought", "id": "th-1", "position": 1, "thought": "", "tool": "exam_schedule",
     "tool_input": '{"qual": "정보처리기사"}', "observation": ""},
    {**C, "event": "agent_thought", "id": "th-1", "position": 1, "thought": "", "tool": "exam_schedule",
     "tool_input": '{"qual": "정보처리기사"}', "observation": '{"status": "ok"}'},
    {**C, "event": "agent_message", "id": "msg-1", "answer": "정보처리기사"},
    {**C, "event": "agent_message", "id": "msg-1", "answer": " 필기는 3월입니다"},
    {**C, "event": "message_file", "id": "file-1", "type": "image", "belongs_to": "assistant",
     "url": "https://files.example.invalid/a.png"},
    {**C, "event": "message_end", "id": "msg-1", "metadata": {"usage": {"total_tokens": 42}}, "files": []},
)


def test_agent_app_answer_thought_and_file():
    r = DS.collect(AGENT)
    assert r.answer == "정보처리기사 필기는 3월입니다"
    assert r.done and r.error is None
    assert r.conversation_id == "conv-1" and r.message_id == "msg-1"
    assert r.metadata == {"usage": {"total_tokens": 42}}
    assert r.files == [{"url": "https://files.example.invalid/a.png", "kind": "image", "belongs_to": "assistant"}]
    # 같은 position 으로 세 번 와도 한 칸이고, 빈 값이 앞의 값을 지우지 않는다
    # 화면에 보낼 것만 남긴다: 도구 입력·결과·생각 글 원문은 없다
    assert r.thoughts == [{"position": 1, "tool": "exam_schedule", "detail": "정보처리기사", "state": "done"}]
    assert r.steps == []  # Agent 앱에는 노드가 없다


def test_agent_app_updates_are_in_order():
    updates = []
    r = DS.Reply()
    for e in DS.sse_events(AGENT):
        updates += r.feed(e)
    assert [u["type"] for u in updates] == ["thought", "thought", "thought", "delta", "delta", "file", "done"]
    assert "".join(u["text"] for u in updates if u["type"] == "delta") == "정보처리기사 필기는 3월입니다"
    assert updates[-1]["answer"] == r.answer and updates[-1]["conversation_id"] == "conv-1"


# ---------- Chatflow ----------

def node(event, node_id, title, **extra):
    data = {"id": f"exec-{node_id}", "node_id": node_id, "node_type": extra.pop("node_type", "llm"),
            "title": title, "index": 1, "created_at": 1764000000, **extra}
    return {**C, "event": event, "workflow_run_id": "run-1", "data": data}


CHATFLOW = wire(
    {**C, "event": "workflow_started", "workflow_run_id": "run-1",
     "data": {"id": "run-1", "workflow_id": "wf-1", "inputs": {}, "created_at": 1764000000}},
    node("node_started", "start", "시작", node_type="start"),
    node("node_finished", "start", "시작", node_type="start", status="succeeded", elapsed_time=0.01, finished_at=2),
    node("node_started", "llm-1", "답 쓰기"),
    {**C, "event": "message", "id": "msg-1", "answer": "안녕"},
    {**C, "event": "message", "id": "msg-1", "answer": "하세요"},
    node("node_finished", "llm-1", "답 쓰기", status="succeeded", elapsed_time=1.2, finished_at=3),
    {**C, "event": "workflow_finished", "workflow_run_id": "run-1",
     "data": {"id": "run-1", "workflow_id": "wf-1", "status": "succeeded", "outputs": {"answer": "안녕하세요"},
              "elapsed_time": 1.3, "total_tokens": 10, "total_steps": 3, "created_at": 1764000000, "finished_at": 3}},
    {**C, "event": "message_end", "id": "msg-1", "metadata": {"retriever_resources": []}},
)


def test_chatflow_answer_and_node_progress():
    r = DS.collect(CHATFLOW)
    assert r.answer == "안녕하세요" and r.done and r.error is None
    assert r.conversation_id == "conv-1"
    # node_started 한 칸을 node_finished 가 갱신한다 (노드마다 줄이 늘지 않게)
    assert [(s["label"], s["state"]) for s in r.steps] == [("시작", "done"), ("답 쓰기", "done")]
    assert r.thoughts == []  # Chatflow 에는 agent_thought 가 없다


def test_chatflow_update_order():
    updates = []
    r = DS.Reply()
    for e in DS.sse_events(CHATFLOW):
        updates += r.feed(e)
    assert [u["type"] for u in updates] == ["step", "step", "step", "step", "delta", "delta", "step", "step", "done"]


def test_chatflow_without_answer_node_uses_workflow_outputs():
    """답 노드 없이 끝나면 message 이벤트가 없다. workflow_finished 의 outputs 에서 답을 찾는다."""
    r = DS.collect(wire(
        {**C, "event": "workflow_started", "workflow_run_id": "run-1",
         "data": {"id": "run-1", "workflow_id": "wf-1", "inputs": {}, "created_at": 1}},
        {**C, "event": "workflow_finished", "workflow_run_id": "run-1",
         "data": {"id": "run-1", "workflow_id": "wf-1", "status": "succeeded", "outputs": {"text": "출력만 있음"},
                  "elapsed_time": 1, "total_tokens": 1, "total_steps": 1, "created_at": 1, "finished_at": 2}},
        {**C, "event": "message_end", "id": "msg-1", "metadata": {}}))
    assert r.answer == "" and r.result()["answer"] == "출력만 있음"


def test_failed_node_keeps_going_but_failed_workflow_without_answer_is_an_error():
    r = DS.collect(wire(
        node("node_started", "tool-1", "도구"),
        node("node_finished", "tool-1", "도구", status="failed", error="상위 API 응답 없음", elapsed_time=1, finished_at=2),
        {**C, "event": "workflow_finished", "workflow_run_id": "run-1",
         "data": {"id": "run-1", "workflow_id": "wf-1", "status": "failed", "outputs": {}, "error": "상위 API 응답 없음",
                  "elapsed_time": 1, "total_tokens": 0, "total_steps": 1, "created_at": 1, "finished_at": 2}}))
    assert r.steps[0]["state"] == "failed" and r.steps[0]["error"] == "상위 API 응답 없음"
    assert r.error == {"code": "failed", "message": "상위 API 응답 없음"}


def test_partly_succeeded_workflow_with_answer_is_not_an_error():
    """일부 노드가 실패해도(partial-succeeded) 답이 나왔으면 보여 준다."""
    r = DS.collect(wire(
        {**C, "event": "message", "id": "msg-1", "answer": "일부만 찾았어요"},
        {**C, "event": "workflow_finished", "workflow_run_id": "run-1",
         "data": {"id": "run-1", "workflow_id": "wf-1", "status": "partial-succeeded", "outputs": {},
                  "elapsed_time": 1, "total_tokens": 1, "total_steps": 2, "created_at": 1, "finished_at": 2}}))
    assert r.answer == "일부만 찾았어요" and r.error is None


# ---------- 둘 다에 해당 ----------

def test_message_replace_swaps_the_whole_answer():
    """Dify가 민감어 등으로 답을 통째로 바꿔 보낸다. 이어 붙이면 안 된다."""
    r = DS.Reply()
    updates = []
    for e in DS.sse_events(wire({**C, "event": "message", "answer": "원래 답"},
                                {**C, "event": "message_replace", "answer": "바뀐 답", "reason": "sensitive"})):
        updates += r.feed(e)
    assert r.answer == "바뀐 답" and updates[-1] == {"type": "replace", "text": "바뀐 답"}


def test_reasoning_is_kept_out_of_the_answer():
    """reasoning_chunk 는 생각 과정이라 답에 섞이면 안 된다."""
    r = DS.collect(wire({**C, "event": "reasoning_chunk", "data": {"message_id": "msg-1", "reasoning": "음…"}},
                        {**C, "event": "message", "answer": "답입니다"}))
    assert r.answer == "답입니다" and r.reasoning == "음…"


def test_text_chunk_is_the_answer_for_workflow_apps():
    """Workflow(완성형) 앱은 message 대신 text_chunk 로 답을 보낸다."""
    assert DS.collect(wire({**C, "event": "text_chunk", "data": {"text": "조각"}},
                           {**C, "event": "text_chunk", "data": {"text": "둘"}})).answer == "조각둘"


def test_error_event_stops_and_is_reported():
    r = DS.Reply()
    updates = []
    for e in DS.sse_events(wire({**C, "event": "message", "answer": "쓰다 말고"},
                                {**C, "event": "error", "status": 400, "code": "invalid_param",
                                 "message": "Model not found"})):
        updates += r.feed(e)
    assert r.done and r.error == {"code": "invalid_param", "message": "Model not found"}
    assert updates[-1] == {"type": "error", "code": "invalid_param", "message": "Model not found"}


def test_waiting_for_a_person_is_told_instead_of_hanging():
    """사람 입력을 기다리며 멈추면 빈 답 대신 이유를 보여 준다."""
    r = DS.collect(wire({**C, "event": "human_input_required", "workflow_run_id": "run-1",
                         "data": {"form_id": "f1", "node_id": "n1", "node_title": "확인",
                                  "form_content": "진행할까요?", "expiration_time": 1}}))
    assert r.error and r.error["code"] == "human_input_required"


def test_unknown_events_are_ignored():
    """Dify가 이벤트를 추가해도 대화가 끊기지 않아야 한다."""
    r = DS.collect(wire({**C, "event": "ping"}, {**C, "event": "tts_message", "audio": "..."},
                        {**C, "event": "agent_log", "data": {"id": "a", "label": "x", "status": "start",
                                                             "node_execution_id": "n", "node_id": "n", "data": {}}},
                        {**C, "event": "node_retry", "workflow_run_id": "run-1", "data": {}},
                        {**C, "event": "미래에_생길_이벤트"},
                        {**C, "event": "message", "answer": "그래도 답은 온다"}))
    assert r.answer == "그래도 답은 온다" and r.error is None


# ---------- detail (진행 목록에 보여줄 짧은 대상) ----------

def test_short_detail_picks_a_safe_short_field_and_ignores_the_rest():
    assert DS._short_detail('{"qual": "정보처리기사"}') == "정보처리기사"
    assert DS._short_detail({"page_title": "My Profile"}) == "My Profile"  # dict로도 받는다 (Chatflow의 inputs)
    # title이 page_title보다 뒤 우선순위: page_title이 있으면 그걸 쓴다
    assert DS._short_detail({"page_title": "자기 소개", "title": "엉뚱한 값"}) == "자기 소개"


def test_short_detail_never_leaks_long_or_unsafe_values():
    assert DS._short_detail('{"body": "긴 본문...", "access_token": "ntn_secret"}') == ""  # 허용 키가 아니면 아무것도 안 꺼낸다
    assert DS._short_detail({"title": "x" * 60}) == "x" * 39 + "…"  # 너무 길면 잘라서 보여준다
    assert DS._short_detail("깨진 json {") == "" and DS._short_detail(None) == "" and DS._short_detail("") == ""
    assert DS._short_detail({"title": 12345}) == ""  # 문자열이 아니면 (숫자·목록 등) 꺼내지 않는다
    assert DS._short_detail(["아니다"]) == ""  # dict가 아니면 빈 문자열


def test_agent_thought_detail_is_not_erased_by_a_later_empty_tool_input():
    """observation만 오는 마지막 조각엔 tool_input이 없다 (Dify가 이미 보냈던 값을 되풀이하지 않음).
    앞서 꺼낸 detail을 그 때문에 잃으면 안 된다."""
    r = DS.collect(wire(
        {**C, "event": "agent_thought", "id": "t1", "position": 1, "tool": "notion_user_context", "tool_input": '{"page_title": "My Profile"}'},
        {**C, "event": "agent_thought", "id": "t1", "position": 1, "tool": "notion_user_context", "tool_input": "", "observation": "ok"}))
    assert r.thoughts[0]["detail"] == "My Profile"


def test_chatflow_node_detail_survives_into_node_finished_even_without_inputs():
    r = DS.collect(wire(
        node("node_started", "n1", "노션 읽기", node_type="tool", inputs={"page_title": "자기 소개"}),
        node("node_finished", "n1", "노션 읽기", node_type="tool", status="succeeded", elapsed_time=1, finished_at=2)))
    assert r.steps[0]["detail"] == "자기 소개" and r.steps[0]["state"] == "done"


# ---------- 프롬프트 유출 표식(canary) ----------

def test_canary_in_the_answer_cuts_the_stream_and_replaces_it():
    r = DS.Reply(canary="CCPY-SECRET-1")
    updates = []
    for e in DS.sse_events(wire({**C, "event": "message", "answer": "평범한 답"},
                                {**C, "event": "message", "answer": " CCPY-SECRET-1 더 왔다"},
                                {**C, "event": "message", "answer": "이건 안 보여야"})):
        if r.done:
            break  # app/main.py의 _dify_updates가 하는 것과 같다: done이 되면 더 이상 먹이지 않는다
        updates += r.feed(e)
    assert [u["type"] for u in updates] == ["replace"]  # 짧은 앞 조각은 표식 검사 때문에 아직 들고 있었다
    assert r.answer == r.LEAK_MESSAGE and "CCPY-SECRET-1" not in r.answer
    assert r.error == {"code": "prompt_leak", "message": r.LEAK_MESSAGE} and r.done


def test_canary_split_across_chunks_is_still_caught():
    """조각이 나뉘어 와도 answer에 다 모인 뒤 검사하므로 결국 걸린다."""
    r = DS.Reply(canary="CCPY-SECRET-1")
    for text in ("CCPY-", "SECRET", "-1"):
        if r.done:
            break
        r.feed({**C, "event": "message", "answer": text})
    assert r.done and r.error["code"] == "prompt_leak"


def test_no_canary_configured_means_no_check():
    r = DS.collect(wire({**C, "event": "message", "answer": "아무 말"}))  # canary="" (기본값)
    assert r.answer == "아무 말" and r.error is None


def test_canary_also_catches_message_replace_and_text_chunk():
    r1 = DS.collect(wire({**C, "event": "message_replace", "answer": "CCPY-X"}), canary="CCPY-X")
    assert r1.error and r1.error["code"] == "prompt_leak"
    r2 = DS.collect(wire({**C, "event": "text_chunk", "data": {"text": "CCPY-X"}}), canary="CCPY-X")
    assert r2.error and r2.error["code"] == "prompt_leak"


def test_result_keeps_what_arrived_before_the_stream_was_cut():
    """message_end 없이 끊겨도 받은 조각은 답으로 남는다."""
    r = DS.collect(wire({**C, "event": "message", "answer": "여기까지"}), conversation_id="conv-0")
    assert not r.done and r.result() == {"type": "done", "answer": "여기까지", "conversation_id": "conv-1",
                                         "message_id": "msg-1", "metadata": {}, "files": []}


def _emitted(r, chunks):
    """조각을 먹여 화면에 나간 글자(delta 이어 붙이기, replace는 갈아끼우기)를 돌려준다. done이면 멈춘다 (main.py와 같이)."""
    shown, ups = "", []
    for text in chunks:
        if r.done:
            break
        for u in r.feed({**C, "event": "message", "answer": text}):
            ups.append(u)
            shown = shown + u["text"] if u["type"] == "delta" else u["text"] if u["type"] == "replace" else shown
    return shown, ups


@pytest.mark.parametrize("chunks", [
    ["안녕하세요 CCPY-SE", "CRET-1 뒤"],             # 2조각
    ["안녕하세요 CC", "PY-SECR", "ET-1"],              # 3조각
    ["안녕하세요 ", "C", "CPY-SECRET-", "1"],          # 한 글자 조각 포함
])
def test_canary_split_across_chunks_never_reaches_the_screen(chunks):
    """표식이 여러 조각에 걸쳐 와도 그 앞부분이 한 글자도 화면에 먼저 나가지 않는다."""
    r = DS.Reply(canary="CCPY-SECRET-1")
    shown, ups = _emitted(r, chunks)
    sent = "".join(u.get("text", "") for u in ups)
    assert r.error["code"] == "prompt_leak" and shown == r.LEAK_MESSAGE
    for k in range(2, len("CCPY-SECRET-1") + 1):  # 'C' 한 글자는 평범한 글에도 있으니 두 글자부터
        assert "CCPY-SECRET-1"[:k] not in sent


def test_held_back_tail_is_flushed_at_message_end():
    """표식이 없으면 들고 있던 끝 글자는 message_end 에서 다 나가, 받은 답과 화면이 같아진다."""
    r = DS.Reply(canary="CCPY-SECRET-1")
    ups = []
    for e in DS.sse_events(wire({**C, "event": "message", "answer": "정보처리기사 "},
                                {**C, "event": "message", "answer": "필기는 3월이에요"},
                                {**C, "event": "message_end"})):
        ups += r.feed(e)
    assert "".join(u["text"] for u in ups if u["type"] == "delta") == "정보처리기사 필기는 3월이에요"
    assert ups[-1]["type"] == "done"
    r2 = DS.Reply(canary="CCPY-SECRET-1")  # message_end 없이 끊길 때는 부르는 쪽이 flush()로 받는다
    first = r2.feed({**C, "event": "message", "answer": "짧은 답"})
    assert "".join(u["text"] for u in first + r2.flush()) == "짧은 답"


def test_thought_updates_carry_only_safe_fields():
    """tool_input(agent_token 포함)·observation(검색 결과 원문)·생각 글은 화면 갱신에 없다."""
    r = DS.Reply()
    ups = []
    for e in DS.sse_events(wire(
            {**C, "event": "agent_thought", "position": 1, "thought": "비밀스러운 생각", "tool": ""},
            {**C, "event": "agent_thought", "position": 1, "tool": "searchNews",
             "tool_input": '{"keyword": "AI", "agent_token": "AGENT-TOKEN-XYZ"}'},
            {**C, "event": "agent_thought", "position": 1, "tool": "searchNews", "observation": "기사 원문 OBSERVATION-BODY"})):
        ups += r.feed(e)
    assert [set(u) for u in ups] == [{"type", "position", "tool", "detail", "state"}] * 3
    assert [u["state"] for u in ups] == ["running", "running", "done"] and ups[-1]["detail"] == "AI"
    dumped = json.dumps(ups, ensure_ascii=False)
    for secret in ("AGENT-TOKEN-XYZ", "OBSERVATION-BODY", "비밀스러운 생각", "tool_input", "observation"):
        assert secret not in dumped


def test_chatflow_agent_log_tool_calls_become_ordered_steps():
    # 실제 Dify 1.x agent_log 모양 (after_g09 G09 원본에서 줄임): ROUND·Thought 는 건너뛰고 CALL 만 한 줄씩
    def log(id_, label, status, output=None):
        return {"event": "agent_log", "data": {"id": id_, "label": label, "status": status,
                                               "data": {"output": output} if output else {}}}
    r = DS.Reply()
    ups = []
    for e in [log("r1", "ROUND 1", "start"), log("t1", "career-tools Thought", "success"),
              log("c1", "CALL getExamSchedule", "start"),
              log("c1", "CALL getExamSchedule", "success",
                  "{'tool_call_id': 'x', 'tool_call_input': {'include_details': True, 'name': '의사'}, 'tool_call_name': 'getExamSchedule'}"),
              log("c2", "CALL naver_search", "start"), log("c2", "CALL naver_search", "error", "__import__('os')")]:
        ups += r.feed(e)
    assert [(u["label"], u["state"], u["node_type"]) for u in ups] == [
        ("getExamSchedule", "running", "agent_tool"), ("getExamSchedule", "done", "agent_tool"),
        ("naver_search", "running", "agent_tool"), ("naver_search", "failed", "agent_tool")]
    assert ups[1]["detail"] == "의사" and ups[3]["detail"] == ""
    assert [s["label"] for s in r.steps] == ["getExamSchedule", "naver_search"]
