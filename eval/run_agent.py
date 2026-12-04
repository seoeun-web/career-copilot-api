"""평가셋 질문을 Dify 에이전트에 하나씩 보내 답·근거·지연·토큰을 모은다 (14주차 실습 1~2단계).

PC(Dify가 도는 곳)에서 실행:
    DIFY_API_BASE=http://localhost/v1 DIFY_API_KEY=app-... python -m eval.run_agent --label baseline

- 질문마다 새 대화로 보낸다 (앞 질문이 다음 답에 섞이지 않게).
- 근거(retrieved_contexts) = 에이전트가 이번 답을 위해 부른 도구의 결과.
  도구 결과 JSON에 items 목록이 있으면 항목 하나를 근거 한 덩어리로 쪼갠다 (Context Precision이 "몇 번째에 관련 근거가
  있나"를 재므로, 결과 전체를 한 덩어리로 두면 이 지표가 의미가 없다). notices(주의사항)도 한 덩어리로 뺀다.
- 결과: eval/runs/{label}/answers.jsonl, 이벤트 원본은 eval/runs/{label}/raw/{id}.jsonl (근거 추출이 이상하면 여기서 확인)
- 키·토큰은 파일에 쓰지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import dify_stream as DS  # noqa: E402

EVAL = Path(__file__).resolve().parent
MAX_CONTEXT_CHARS = 3000   # 근거 한 덩어리 최대 길이 (판사 LLM 비용 상한)
MAX_CONTEXTS = 20          # 질문 하나당 근거 덩어리 최대 개수


def _as_json(v):
    if isinstance(v, (dict, list)):
        return v
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return None


def split_observation(text) -> list[str]:
    """도구 결과 하나 → 근거 덩어리 목록. items 가 있으면 항목별로, 아니면 통째로."""
    if not text:
        return []
    data = _as_json(text)
    chunks: list[str] = []
    if isinstance(data, dict) and isinstance(data.get("items"), list) and data["items"]:
        head = {k: data.get(k) for k in ("source", "data_as_of", "official_url") if data.get(k)}
        for it in data["items"]:
            if isinstance(it, dict):
                notices = it.pop("notices", None) if "notices" in it else None
                chunks.append(json.dumps({**it, **head}, ensure_ascii=False))
                if notices:
                    chunks.append(json.dumps({"qualification": it.get("qualification"), "notices": notices}, ensure_ascii=False))
            else:
                chunks.append(json.dumps(it, ensure_ascii=False))
    else:
        chunks.append(text if isinstance(text, str) else json.dumps(text, ensure_ascii=False))
    return [c[:MAX_CONTEXT_CHARS] for c in chunks if c and c.strip() not in ("{}", "[]", "null")]


def contexts_from_events(events: list[dict]) -> tuple[list[str], list[str]]:
    """이벤트 목록 → (근거 덩어리, 부른 도구 이름). Agent 앱·Chatflow(에이전트 노드·지식 검색 노드) 둘 다."""
    obs: dict = {}      # Agent 앱 agent_thought: 같은 position 이 여러 번 오고 마지막이 완성본
    extra: list = []
    tools: list[str] = []
    for e in events:
        ev = e.get("event")
        if ev == "agent_thought":
            pos = e.get("position") or len(obs) + 1
            names = [t for t in str(e.get("tool") or "").split(";") if t]
            tools += names
            if e.get("observation"):
                o = _as_json(e["observation"])
                # Agent 앱은 {"도구이름": "결과", ...} 모양으로 준다 (한 번에 여러 도구면 키가 여러 개): 도구별로 푼다
                if isinstance(o, dict) and o and set(o) <= set(names):
                    obs[pos] = list(o.values())
                else:
                    obs[pos] = [e["observation"]]
        elif ev == "agent_log":  # Chatflow 에이전트 노드 안의 도구 호출 기록
            d = e.get("data") or {}
            inner = d.get("data") or {}
            label = str(d.get("label") or "")
            # "… Thought"(모델 생각·마지막엔 답 자체)·"ROUND n"(같은 도구 결과 반복)은 근거가 아니다. 도구 결과는 "CALL 도구" 로그에만 있다
            if label.endswith("Thought") or label.startswith("ROUND"):
                continue
            out = inner.get("output") or inner.get("tool_response") or inner.get("observation")
            if isinstance(out, dict) and "tool_response" in out:  # Dify 1.x: {"tool_call_name", "tool_call_input", "tool_response": "<결과>"}
                if d.get("status") in (None, "success", "succeeded") and out.get("tool_response"):
                    tools.append(str(out.get("tool_call_name") or label.removeprefix("CALL ")))
                    resp = out["tool_response"]
                    if isinstance(resp, str):
                        resp = resp.removeprefix("tool response: ")  # 일부 플러그인 도구가 붙이는 머리말
                    extra.append(resp if isinstance(resp, str) else json.dumps(resp, ensure_ascii=False))
                continue
            if out and d.get("status") in (None, "success", "succeeded"):
                name = inner.get("tool_name") or d.get("label") or ""
                if name:
                    tools.append(str(name))
                extra.append(out if isinstance(out, str) else json.dumps(out, ensure_ascii=False))
        elif ev == "node_finished":
            d = e.get("data") or {}
            if d.get("node_type") in ("tool", "knowledge-retrieval") and d.get("status") == "succeeded":
                tools.append(d.get("title") or d.get("node_type"))
                out = d.get("outputs") or {}
                if d.get("node_type") == "knowledge-retrieval":
                    extra += [r.get("content", "") for r in out.get("result", []) if isinstance(r, dict)]
                else:
                    extra.append(out.get("text") or out.get("json") or json.dumps(out, ensure_ascii=False))
        elif ev == "message_end":
            for r in (e.get("metadata") or {}).get("retriever_resources") or []:
                if r.get("content"):
                    extra.append(r["content"])
    chunks: list[str] = []
    for raw in [v for k in sorted(obs) for v in obs[k]] + extra:
        for c in split_observation(raw):
            if c not in chunks:
                chunks.append(c)
    return chunks[:MAX_CONTEXTS], list(dict.fromkeys(tools))


_SECRET_KEYS = {"inputs", "agent_token", "tool_input", "process_data"}


def scrub(v):
    """원본 이벤트를 파일로 남기기 전에 입력값(agent_token 등)이 실릴 수 있는 키를 지운다."""
    if isinstance(v, dict):
        return {k: ("(삭제됨)" if k in _SECRET_KEYS else scrub(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [scrub(x) for x in v]
    return v


def ask(base: str, key: str, question: str, inputs: dict, user: str, timeout: float) -> tuple[dict, list[dict]]:
    """질문 한 건 → (결과 요약, 이벤트 원본)."""
    events: list[dict] = []
    reply = DS.Reply()
    t0 = time.monotonic()
    ttft = None
    body = {"query": question, "inputs": inputs, "user": user, "conversation_id": "", "response_mode": "streaming"}
    with httpx.stream("POST", f"{base}/chat-messages", headers={"Authorization": f"Bearer {key}"}, json=body,
                      timeout=httpx.Timeout(30, read=timeout)) as r:
        if r.status_code != 200:
            r.read()
            return {"error": f"HTTP {r.status_code}", "latency_s": round(time.monotonic() - t0, 2)}, events
        for e in DS.sse_events(r.iter_lines()):
            if e.get("event") == "ping":
                continue
            events.append(e)
            before = len(reply.answer)
            reply.feed(e)
            if ttft is None and len(reply.answer) > before:
                ttft = time.monotonic() - t0
    res = reply.result()
    contexts, tools = contexts_from_events(events)
    usage = (res.get("metadata") or {}).get("usage") or {}
    return {"answer": res["answer"], "contexts": contexts, "tools": tools,
            "ttft_s": round(ttft, 2) if ttft is not None else None, "latency_s": round(time.monotonic() - t0, 2),
            "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
            "total_price": usage.get("total_price"), "currency": usage.get("currency"),
            # message_end 없이 스트림이 끝나면(연결이 중간에 닫힘) 빈 답이 채점되지 않게 오류로 남긴다 → 다시 돌리면 이 질문만 다시 묻는다
            "error": (reply.error or {}).get("code") or (None if reply.done else "stream_incomplete")}, events


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True, help="결과 폴더 이름 (예: baseline, after_grounding)")
    ap.add_argument("--golden", default=str(EVAL / "golden.jsonl"))
    ap.add_argument("--only", default="", help="쉼표로 구분한 id만 (예: G01,U02)")
    ap.add_argument("--timeout", type=float, default=240)
    args = ap.parse_args()

    base, key = os.environ.get("DIFY_API_BASE", "").rstrip("/"), os.environ.get("DIFY_API_KEY", "")
    if not base or not key:
        sys.exit("DIFY_API_BASE·DIFY_API_KEY 환경변수가 필요해요 (Dify 앱 → API 접근)")
    inputs = {"agent_token": os.environ.get("EVAL_AGENT_TOKEN", "")}  # 일정 도구는 로그인 없이 동작. 노션 도구는 안 씀
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    rows = [json.loads(l) for l in Path(args.golden).read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = [r for r in rows if not only or r["id"] in only]

    out = EVAL / "runs" / args.label
    (out / "raw").mkdir(parents=True, exist_ok=True)
    path = out / "answers.jsonl"
    done = {}
    if path.exists():  # 이어 돌리기: 이미 성공한 id는 건너뛴다
        for l in path.read_text(encoding="utf-8").splitlines():
            if l.strip():
                d = json.loads(l)
                if not d.get("error"):
                    done[d["id"]] = d
    results = dict(done)
    for r in rows:
        if r["id"] in done:
            continue
        print(f"[{r['id']}] {r['question']}", flush=True)
        try:
            res, events = ask(base, key, r["question"], inputs, f"eval-{args.label}", args.timeout)
        except httpx.HTTPError as e:
            res, events = {"error": type(e).__name__}, []
        (out / "raw" / f"{r['id']}.jsonl").write_text(
            "\n".join(json.dumps(scrub(e), ensure_ascii=False) for e in events) + "\n", encoding="utf-8")
        results[r["id"]] = {**r, **res}
        print(f"    → 근거 {len(res.get('contexts') or [])}개, 도구 {res.get('tools')}, {res.get('latency_s')}s"
              + (f", 오류 {res['error']}" if res.get("error") else ""), flush=True)
        path.write_text("\n".join(json.dumps(results[k], ensure_ascii=False) for k in sorted(results)) + "\n", encoding="utf-8")
    print(f"저장: {path}")


if __name__ == "__main__":
    main()
