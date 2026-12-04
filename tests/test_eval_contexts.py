"""eval/run_agent.py 근거 추출: Chatflow 에이전트 노드(agent_log) 모양 (Dify 1.x 실제 이벤트에서 줄인 것)."""
import json

from eval.run_agent import contexts_from_events

RESULT = {"status": "ok", "source": "kuksiwon", "data_as_of": "2026-07-21",
          "items": [{"qualification": "간호사", "exam_date": "2027-01-22"}, {"qualification": "조산사", "exam_date": "2027-01-23"}]}


def log(label, output, status="success"):
    return {"event": "agent_log", "data": {"label": label, "status": status, "data": {"output": output}}}


def test_agent_log_reads_tool_response_and_skips_thought_and_round():
    call = {"tool_call_name": "getExamSchedule", "tool_call_input": {"name": "간호사"}, "tool_response": json.dumps(RESULT)}
    events = [
        log("career-tools Thought", ""),
        log("CALL getExamSchedule", call),
        log("ROUND 1", {"llm_response": "", "tool_responses": [call]}),
        log("CALL naver_search", {"tool_call_name": "naver_search", "tool_response": 'tool response: {"items": [{"title": "기사"}]}'}),
        log("career-tools Thought", "최종 답: 간호사 시험은 2027-01-22"),  # 마지막 Thought = 답 자체. 근거에 들어가면 안 된다
        log("ROUND 3", {"llm_response": "최종 답: 간호사 시험은 2027-01-22"}),
    ]
    chunks, tools = contexts_from_events(events)
    assert tools == ["getExamSchedule", "naver_search"]
    assert len(chunks) == 3  # 시험 항목 2개 + 검색 항목 1개 (items 별로 쪼갠다, ROUND 중복 없음)
    assert json.loads(chunks[0])["qualification"] == "간호사" and json.loads(chunks[0])["source"] == "kuksiwon"
    assert not any("최종 답" in c for c in chunks)


def test_failed_tool_call_is_not_a_context():
    _, tools = contexts_from_events([log("CALL getExamSchedule", {"tool_call_name": "getExamSchedule", "tool_response": "x"}, status="error")])
    assert tools == []
