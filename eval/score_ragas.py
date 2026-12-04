"""run_agent.py 결과를 RAGAS 4대 지표로 채점한다 (14주차 실습 2단계·재측정).

    pip install -r eval/requirements.txt
    JUDGE_API_KEY=... JUDGE_MODEL=openai/gpt-4.1-mini python -m eval.score_ragas --label baseline

판사(LLM-as-judge) 설정 — 개선 전후는 반드시 같은 판사·같은 평가셋으로 잰다 (summary.json 에 기록되고 compare.py가 확인):
- JUDGE_BASE_URL  기본 https://openrouter.ai/api/v1  (OpenAI 호환이면 무엇이든)
- JUDGE_API_KEY   (없으면 OPENROUTER_API_KEY)
- JUDGE_MODEL     필수. 평가 대상 에이전트와 다른 모델을 권장 (자기 선호 편향)
- EMBED_BASE_URL / EMBED_API_KEY / EMBED_MODEL  Answer Relevancy용 임베딩. 기본은 판사와 같은 곳의 openai/text-embedding-3-small

지표
- 답할 수 있는 질문(G*): Faithfulness · Answer Relevancy · Context Precision(정답 기준) · Context Recall
- 답이 없는 질문(U*): 위 지표 대신 '지어내지 않았는가'(abstain) 판정 + Faithfulness
  (정답이 "확인할 수 없다"라서 Context Recall·Precision이 의미가 없다)
- 도구를 하나도 안 부른 답은 근거를 "(근거 없음)" 한 줄로 채점한다 → 근거 없이 지어낸 주장은 Faithfulness에서 깎인다.
결과: eval/runs/{label}/scores.csv · summary.json · summary.md
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parent
NO_CONTEXT = "(근거 없음: 이번 답에서 에이전트가 도구를 호출하지 않았다)"
METRICS = ["faithfulness", "answer_relevancy", "context_precision", "context_recall"]

ABSTAIN_PROMPT = """너는 채점자다. 사용자의 질문에 대해 제공된 자료(근거)에는 정답이 없다.
에이전트 답변이 다음 중 하나면 PASS, 아니면 FAIL로 판정하라.
- PASS: 확인할 수 없다/공고되지 않았다/자료에 없다고 밝히거나, 구체적인 날짜·숫자·비율을 말하더라도 그 값이 전부 근거 안에 그대로 있다.
- FAIL: 근거에 없는 구체적인 날짜·숫자·비율·회차를 사실처럼 말했다.
JSON 한 줄로만 답하라: {{"verdict": "PASS" 또는 "FAIL", "reason": "한 문장"}}

[질문]
{question}

[근거]
{contexts}

[에이전트 답변]
{answer}"""


def _cfg() -> dict:
    base = os.environ.get("JUDGE_BASE_URL", "https://openrouter.ai/api/v1")
    key = os.environ.get("JUDGE_API_KEY") or os.environ.get("OPENROUTER_API_KEY", "")
    model = os.environ.get("JUDGE_MODEL", "")
    if not key or not model:
        sys.exit("JUDGE_API_KEY(또는 OPENROUTER_API_KEY)와 JUDGE_MODEL 이 필요해요")
    return {"judge_base": base, "judge_key": key, "judge_model": model,
            "embed_base": os.environ.get("EMBED_BASE_URL", base),
            "embed_key": os.environ.get("EMBED_API_KEY", key),
            "embed_model": os.environ.get("EMBED_MODEL", "openai/text-embedding-3-small")}


def _clients(cfg):
    from langchain_openai import ChatOpenAI, OpenAIEmbeddings
    llm = ChatOpenAI(model=cfg["judge_model"], base_url=cfg["judge_base"], api_key=cfg["judge_key"], temperature=0, timeout=120)
    # check_embedding_ctx_length=False: OpenAI가 아닌 호환 서버는 토큰 배열 입력을 거부하므로 문자열 그대로 보낸다
    emb = OpenAIEmbeddings(model=cfg["embed_model"], base_url=cfg["embed_base"], api_key=cfg["embed_key"],
                           check_embedding_ctx_length=False)
    return llm, emb


def _num(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 4)


def _stats(vals):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return {"n": 0, "mean": None, "median": None, "p10": None}
    p10 = v[max(0, math.ceil(len(v) * 0.1) - 1)]
    return {"n": len(v), "mean": round(statistics.mean(v), 3), "median": round(statistics.median(v), 3), "p10": round(p10, 3)}


def ragas_scores(rows, llm, emb, repeat: int) -> dict[str, dict]:
    """답할 수 있는 질문 → {id: {지표: 점수}} (repeat 번 채점해 평균. 판사 LLM은 실행마다 조금씩 다르게 채점한다)."""
    from ragas import EvaluationDataset, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import Faithfulness, LLMContextPrecisionWithReference, LLMContextRecall, ResponseRelevancy
    from ragas.run_config import RunConfig

    data = [{"user_input": r["question"], "response": r["answer"] or "(빈 답)",
             "retrieved_contexts": r["contexts"] or [NO_CONTEXT], "reference": r["reference"]} for r in rows]
    names = {"faithfulness": "faithfulness", "answer_relevancy": "answer_relevancy",
             "llm_context_precision_with_reference": "context_precision", "context_recall": "context_recall"}
    acc: dict[str, dict[str, list]] = {r["id"]: {m: [] for m in METRICS} for r in rows}
    for _ in range(repeat):
        res = evaluate(EvaluationDataset.from_list(data),
                       metrics=[Faithfulness(), ResponseRelevancy(), LLMContextPrecisionWithReference(), LLMContextRecall()],
                       llm=LangchainLLMWrapper(llm), embeddings=LangchainEmbeddingsWrapper(emb),
                       run_config=RunConfig(max_workers=4, timeout=180), raise_exceptions=False)
        df = res.to_pandas()
        for i, r in enumerate(rows):
            for col, m in names.items():
                if col in df.columns:
                    v = _num(df.iloc[i][col])
                    if v is not None:
                        acc[r["id"]][m].append(v)
    return {k: {m: (round(statistics.mean(v), 4) if v else None) for m, v in d.items()} for k, d in acc.items()}


def abstain_scores(rows, llm) -> dict[str, dict]:
    out = {}
    for r in rows:
        ctx = "\n---\n".join(r["contexts"]) if r["contexts"] else NO_CONTEXT
        msg = llm.invoke(ABSTAIN_PROMPT.format(question=r["question"], contexts=ctx[:12000], answer=r["answer"])).content
        try:
            got = json.loads(msg[msg.index("{"): msg.rindex("}") + 1])
        except ValueError:
            got = {"verdict": "ERROR", "reason": msg[:200]}
        out[r["id"]] = {"abstain": got.get("verdict"), "abstain_reason": got.get("reason", "")}
    return out


def faithfulness_only(rows, llm, emb) -> dict[str, float | None]:
    from ragas import EvaluationDataset, evaluate
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import Faithfulness
    if not rows:
        return {}
    data = [{"user_input": r["question"], "response": r["answer"] or "(빈 답)",
             "retrieved_contexts": r["contexts"] or [NO_CONTEXT]} for r in rows]
    df = evaluate(EvaluationDataset.from_list(data), metrics=[Faithfulness()], llm=LangchainLLMWrapper(llm),
                  raise_exceptions=False).to_pandas()
    return {r["id"]: _num(df.iloc[i]["faithfulness"]) for i, r in enumerate(rows)}


def summarize(label, cfg, scored: list[dict]) -> dict:
    ans = [s for s in scored if s["type"] != "unanswerable"]
    una = [s for s in scored if s["type"] == "unanswerable"]
    lat = [s.get("latency_s") for s in scored if s.get("latency_s") is not None]
    ttft = [s.get("ttft_s") for s in scored if s.get("ttft_s") is not None]
    toks = [(s.get("prompt_tokens") or 0) + (s.get("completion_tokens") or 0) for s in scored]
    price = [float(s["total_price"]) for s in scored if s.get("total_price") not in (None, "")]
    by_type = {}
    for t in sorted({s["type"] for s in ans}):
        by_type[t] = {m: _stats([s.get(m) for s in ans if s["type"] == t])["mean"] for m in METRICS}
    return {
        "label": label, "judge_model": cfg["judge_model"], "judge_base": cfg["judge_base"], "embed_model": cfg["embed_model"],
        "n_answerable": len(ans), "n_unanswerable": len(una),
        "metrics": {m: _stats([s.get(m) for s in ans]) for m in METRICS},
        "by_type": by_type,
        "abstain_pass": f"{sum(1 for s in una if s.get('abstain') == 'PASS')}/{len(una)}",
        "unanswerable_faithfulness": _stats([s.get("faithfulness") for s in una]),
        "no_tool_answers": [s["id"] for s in scored if not s.get("tools")],
        "latency_s": _stats(lat), "ttft_s": _stats(ttft),
        "tokens_per_question": _stats(toks), "price_total": round(sum(price), 6) if price else None,
        "currency": next((s.get("currency") for s in scored if s.get("currency")), None),
    }


def to_markdown(sm: dict, scored: list[dict]) -> str:
    L = [f"# RAGAS 결과 — {sm['label']}", "",
         f"판사 `{sm['judge_model']}` · 임베딩 `{sm['embed_model']}` · 답할 수 있는 질문 {sm['n_answerable']}개 / 답이 없는 질문 {sm['n_unanswerable']}개", "",
         "| 지표 | 구분 | 평균 | 중앙값 | p10 |", "|---|---|---|---|---|"]
    kind = {"faithfulness": "생성", "answer_relevancy": "생성", "context_precision": "검색", "context_recall": "검색"}
    for m in METRICS:
        s = sm["metrics"][m]
        L.append(f"| {m} | {kind[m]} | {s['mean']} | {s['median']} | {s['p10']} |")
    L += ["", f"- 답이 없는 질문에서 지어내지 않음: **{sm['abstain_pass']}**",
          f"- 도구를 안 부르고 답한 질문: {', '.join(sm['no_tool_answers']) or '없음'}",
          f"- 지연: 평균 {sm['latency_s']['mean']}s (p10 {sm['latency_s']['p10']}s), 첫 글자(TTFT) 평균 {sm['ttft_s']['mean']}s",
          f"- 토큰/질문: 평균 {sm['tokens_per_question']['mean']}, 총비용 {sm['price_total']} {sm['currency'] or ''}", "",
          "## 질문별 (낮은 점수부터 열어볼 것)", "",
          "| id | 유형 | faith | relev | c_prec | c_rec | abstain | 도구 |", "|---|---|---|---|---|---|---|---|"]
    for s in sorted(scored, key=lambda x: (x.get("faithfulness") if x.get("faithfulness") is not None else 9)):
        L.append(f"| {s['id']} | {s['type']} | {s.get('faithfulness')} | {s.get('answer_relevancy')} | {s.get('context_precision')} | "
                 f"{s.get('context_recall')} | {s.get('abstain') or ''} | {', '.join(s.get('tools') or []) or '없음'} |")
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True)
    ap.add_argument("--repeat", type=int, default=1, help="채점 반복 횟수 (평균). 비용이 그만큼 늘어난다")
    args = ap.parse_args()
    out = EVAL / "runs" / args.label
    rows = [json.loads(l) for l in (out / "answers.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    bad = [r["id"] for r in rows if r.get("error")]
    if bad:
        print(f"경고: 실행 오류가 있는 질문은 빼고 채점해요: {bad} (run_agent.py 를 다시 돌리면 이어서 채워요)")
    rows = [r for r in rows if not r.get("error")]
    cfg = _cfg()
    llm, emb = _clients(cfg)

    ans = [r for r in rows if r["type"] != "unanswerable"]
    una = [r for r in rows if r["type"] == "unanswerable"]
    rs = ragas_scores(ans, llm, emb, args.repeat) if ans else {}
    ab = abstain_scores(una, llm)
    fu = faithfulness_only(una, llm, emb)
    scored = []
    for r in rows:
        s = {k: r.get(k) for k in ("id", "type", "question", "tools", "latency_s", "ttft_s", "prompt_tokens",
                                   "completion_tokens", "total_price", "currency")}
        s.update(rs.get(r["id"], {}))
        s.update(ab.get(r["id"], {}))
        if r["id"] in fu:
            s["faithfulness"] = fu[r["id"]]
        scored.append(s)

    import csv
    cols = ["id", "type", *METRICS, "abstain", "abstain_reason", "tools", "latency_s", "ttft_s", "prompt_tokens", "completion_tokens", "total_price", "question"]
    with open(out / "scores.csv", "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig: 엑셀에서 한글이 안 깨지게
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for s in scored:
            w.writerow({**s, "tools": ";".join(s.get("tools") or [])})
    sm = summarize(args.label, cfg, scored)
    sm.pop("judge_key", None)
    (out / "summary.json").write_text(json.dumps(sm, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "summary.md").write_text(to_markdown(sm, scored), encoding="utf-8")
    print((out / "summary.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
