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


RUBRIC_PROMPT = """너는 채점자다. 아래 [채점 기준]을 에이전트 답변이 만족하면 PASS, 아니면 FAIL로 판정하라.
기준에 적힌 조건(예: 어느 전형인지 밝혀야 함)을 하나라도 어기면 FAIL이다. 근거는 답의 날짜가 자료와 맞는지 확인할 때만 쓴다.
JSON 한 줄로만 답하라: {{"verdict": "PASS" 또는 "FAIL", "reason": "한 문장"}}

[질문]
{question}

[채점 기준]
{rubric}

[근거]
{contexts}

[에이전트 답변]
{answer}"""


def majority(verdicts: list[str]) -> str:
    """판정 여러 번의 다수결. PASS가 절반을 넘어야 PASS (동수·오류는 FAIL 쪽)."""
    return "PASS" if sum(v == "PASS" for v in verdicts) * 2 > len(verdicts) else ("FAIL" if verdicts else None)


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


AR_INSTRUCTION = (
    "Generate a question for the given answer and Identify if answer is noncommittal. Give noncommittal as 1 if the answer is "
    "noncommittal and 0 if the answer is committal. A noncommittal answer is one that is evasive, vague, or ambiguous. "
    "For example, \"I don't know\" or \"I'm not sure\" are noncommittal answers. "
    "Write the generated question in the same language as the original question. Use the original question only to decide "
    "the language: build the question from the answer's content and do not copy the original question.")


def relevancy_metric(llm):
    """answer_relevancy (v2): ragas 0.4 ResponseRelevancy 를 두 군데 고친다.
    1) 질문 생성 프롬프트가 원래 질문을 보고 같은 언어로 질문을 만든다 (기본 프롬프트는 답만 봐서 한국어 답에 영어 질문을 만들기도 했다)
    2) bypass_n: OpenRouter(Anthropic)는 n=3 을 무시하고 1개만 준다 → 같은 프롬프트를 3번 따로 호출해 실제로 3개를 받는다
    생성된 질문은 metric.generated[원래 질문] 에 남는다."""
    from dataclasses import dataclass, field
    from pydantic import BaseModel
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import ResponseRelevancy
    from ragas.metrics._answer_relevance import ResponseRelevanceOutput, ResponseRelevancePrompt

    class Inp(BaseModel):
        original_question: str
        response: str

    class Prompt(ResponseRelevancePrompt):
        instruction = AR_INSTRUCTION
        input_model = Inp
        examples = [
            (Inp(original_question="Where is Einstein from?", response="Albert Einstein was born in Germany."),
             ResponseRelevanceOutput(question="Where was Albert Einstein born?", noncommittal=0)),
            (Inp(original_question="2023년에 나온 스마트폰의 획기적인 기능이 뭐야?",
                 response="2022년 이후 정보는 몰라서 2023년에 나온 스마트폰의 획기적인 기능은 알 수 없어요."),
             ResponseRelevanceOutput(question="2023년에 출시된 스마트폰의 획기적인 기능은 무엇인가요?", noncommittal=1)),
        ]

    @dataclass
    class SameLanguageRelevancy(ResponseRelevancy):
        question_generation: Prompt = field(default_factory=Prompt)
        generated: dict = field(default_factory=dict)

        async def _ascore(self, row, callbacks):
            outs = await self.question_generation.generate_multiple(
                data=Inp(original_question=row["user_input"], response=row["response"]),
                llm=self.llm, callbacks=callbacks, n=self.strictness)
            self.generated[row["user_input"]] = [{"question": o.question, "noncommittal": o.noncommittal} for o in outs]
            return self._calculate_score(outs, row)

    return SameLanguageRelevancy(llm=LangchainLLMWrapper(llm, bypass_n=True))


def expired_rows(rows, today: str) -> list[str]:
    """valid_until(YYYY-MM-DD)이 오늘보다 앞선 문항 id. 예: U02(제67회 합격률)는 2027-02-16 발표 뒤 답이 생겨 '답 없는 질문'이 아니게 된다."""
    return [r["id"] for r in rows if r.get("valid_until") and r["valid_until"] < today]


def _num(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 4)


def _stats(vals):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return {"n": 0, "mean": None, "median": None, "p10": None}
    p10 = v[max(0, math.ceil(len(v) * 0.1) - 1)]
    return {"n": len(v), "mean": round(statistics.mean(v), 3), "median": round(statistics.median(v), 3), "p10": round(p10, 3)}


RAGAS_COLS = {"faithfulness": "faithfulness", "answer_relevancy": "answer_relevancy",
              "llm_context_precision_with_reference": "context_precision", "context_recall": "context_recall"}


def take_round(acc: dict[str, dict[str, list]], rows, records: list[dict], cols: dict[str, str], rnd: int) -> list[tuple[str, str]]:
    """한 번의 evaluate 결과(records)를 acc에 쌓는다. 값이 빠진(NaN·없음) (id, 지표)는 경고하고 돌려준다 — 조용히 평균에서 빠지지 않게."""
    missing = []
    for i, r in enumerate(rows):
        rec = records[i] if i < len(records) else {}
        for col, m in cols.items():
            v = _num(rec.get(col))
            if v is None:
                missing.append((r["id"], m))
                print(f"경고: {rnd}회차 채점에서 {r['id']} 의 {m} 값이 비었어요 (판사 호출 실패 → 이 회차는 평균에서 빠짐)", file=sys.stderr)
            else:
                acc[r["id"]][m].append(v)
    return missing


def ragas_scores(rows, cfg, repeat: int, dropped: list) -> dict[str, dict]:
    """답할 수 있는 질문 → {id: {지표: 점수, 지표_n: 표본 수}} (repeat 번 채점해 평균. 판사 LLM은 실행마다 조금씩 다르게 채점한다).
    빠진 (회차, id, 지표)는 dropped 에 쌓는다."""
    from ragas import EvaluationDataset, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import Faithfulness, LLMContextPrecisionWithReference, LLMContextRecall
    from ragas.run_config import RunConfig

    data = [{"user_input": r["question"], "response": r["answer"] or "(빈 답)",
             "retrieved_contexts": r["contexts"] or [NO_CONTEXT], "reference": r["reference"]} for r in rows]
    acc: dict[str, dict[str, list]] = {r["id"]: {m: [] for m in METRICS} for r in rows}
    gen: dict[str, list] = {r["id"]: [] for r in rows}  # 회차별 answer_relevancy 생성 질문
    for rnd in range(1, repeat + 1):
        # evaluate()는 호출마다 asyncio.run()으로 새 이벤트 루프를 열고 닫는다. 비동기 httpx 클라이언트는 만든 루프에 묶이므로
        # 클라이언트를 재사용하면 다음 루프에서 'Event loop is closed'가 난다 → 회차마다 새로 만든다
        llm, emb = _clients(cfg)
        ar = relevancy_metric(llm)
        res = evaluate(EvaluationDataset.from_list(data),
                       metrics=[Faithfulness(), ar, LLMContextPrecisionWithReference(), LLMContextRecall()],
                       llm=LangchainLLMWrapper(llm), embeddings=LangchainEmbeddingsWrapper(emb),
                       run_config=RunConfig(max_workers=4, timeout=180), raise_exceptions=False)
        dropped += [{"round": rnd, "id": i, "metric": m}
                    for i, m in take_round(acc, rows, res.to_pandas().to_dict("records"), RAGAS_COLS, rnd)]
        for r in rows:
            gen[r["id"]].append(ar.generated.get(r["question"]))
    return {k: {"ar_generated": gen[k],
                **{m: (round(statistics.mean(v), 4) if v else None) for m, v in d.items()},
                **{f"{m}_n": len(v) for m, v in d.items()},
                **{f"{m}_rounds": v for m, v in d.items()}} for k, d in acc.items()}


def abstain_scores(rows, llm, repeat: int = 1, key: str = "abstain") -> dict[str, dict]:
    """PASS/FAIL 판정을 repeat번 하고 다수결. key="rubric"이면 문항의 rubric(채점 기준)으로 판정."""
    out = {}
    for r in rows:
        ctx = "\n---\n".join(r["contexts"]) if r["contexts"] else NO_CONTEXT
        prompt = (RUBRIC_PROMPT.format(question=r["question"], rubric=r["rubric"], contexts=ctx[:12000], answer=r["answer"]) if key == "rubric"
                  else ABSTAIN_PROMPT.format(question=r["question"], contexts=ctx[:12000], answer=r["answer"]))
        got = []
        for _ in range(max(1, repeat)):
            msg = llm.invoke(prompt).content
            try:
                got.append(json.loads(msg[msg.index("{"): msg.rindex("}") + 1]))
            except ValueError:
                got.append({"verdict": "ERROR", "reason": msg[:200]})
        vs = [g.get("verdict") for g in got]
        final = majority(vs)
        reason = next((g.get("reason", "") for g in got if g.get("verdict") == final), got[0].get("reason", ""))
        out[r["id"]] = {key: final, f"{key}_reason": reason, f"{key}_rounds": "·".join(str(v) for v in vs)}
    return out


def faithfulness_only(rows, cfg, dropped: list) -> dict[str, float | None]:
    from ragas import EvaluationDataset, evaluate
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import Faithfulness
    if not rows:
        return {}
    data = [{"user_input": r["question"], "response": r["answer"] or "(빈 답)",
             "retrieved_contexts": r["contexts"] or [NO_CONTEXT]} for r in rows]
    llm, _ = _clients(cfg)  # 새 이벤트 루프용 새 클라이언트 (ragas_scores 주석 참고)
    df = evaluate(EvaluationDataset.from_list(data), metrics=[Faithfulness()], llm=LangchainLLMWrapper(llm),
                  raise_exceptions=False).to_pandas()
    acc = {r["id"]: {"faithfulness": []} for r in rows}
    dropped += [{"round": 1, "id": i, "metric": m}
                for i, m in take_round(acc, rows, df.to_dict("records"), {"faithfulness": "faithfulness"}, 1)]
    return {k: (d["faithfulness"][0] if d["faithfulness"] else None) for k, d in acc.items()}


def summarize(label, cfg, scored: list[dict], dropped: list | None = None, repeat: int = 1) -> dict:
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
        "repeat": repeat,
        # 지표별 판사 표본 수 (기대 = 답할 수 있는 질문 수 × repeat). 모자라면 dropped_rounds 에 어느 회차·질문이 빠졌는지 있다
        "judge_samples": {m: {"expected": len(ans) * repeat, "got": sum(s.get(f"{m}_n") or 0 for s in ans)} for m in METRICS},
        "dropped_rounds": dropped or [],
        # 회차별 원점수 (판사 흔들림 확인용). 평균은 위 metrics 와 같다
        "rounds": {s["id"]: {m: s.get(f"{m}_rounds") for m in METRICS} for s in ans},
        # answer_relevancy v2: 회차별로 판사가 답에서 거꾸로 만든 질문 3개와 noncommittal.
        # 한 회차의 3개가 모두 noncommittal=1 이면 그 회차 점수는 0 (ragas 규칙)
        "answer_relevancy_method": "v2: same-language question prompt, 3 separate calls (bypass_n)",
        "ar_generated": {s["id"]: s.get("ar_generated") for s in ans},
        "ar_noncommittal_zero_rounds": {s["id"]: sum(1 for g in (s.get("ar_generated") or []) if g and all(x["noncommittal"] for x in g))
                                        for s in ans if any(g and all(x["noncommittal"] for x in g) for g in (s.get("ar_generated") or []))},
        "abstain_pass": f"{sum(1 for s in una if s.get('abstain') == 'PASS')}/{len(una)}",
        "abstain_rounds": {s["id"]: s.get("abstain_rounds") for s in una},
        "rubric": {s["id"]: {"verdict": s.get("rubric"), "rounds": s.get("rubric_rounds")} for s in scored if s.get("rubric")},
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
    L += ["", f"- 판사 호출 실패로 빠진 채점: **{len(sm.get('dropped_rounds') or [])}건**"
          + "".join(f" · {d['round']}회차 {d['id']} {d['metric']}" for d in sm.get("dropped_rounds") or []),
          f"- 답이 없는 질문에서 지어내지 않음: **{sm['abstain_pass']}**",
          f"- 도구를 안 부르고 답한 질문: {', '.join(sm['no_tool_answers']) or '없음'}",
          f"- 지연: 평균 {sm['latency_s']['mean']}s (p10 {sm['latency_s']['p10']}s), 첫 글자(TTFT) 평균 {sm['ttft_s']['mean']}s",
          f"- 토큰/질문: 평균 {sm['tokens_per_question']['mean']}, 총비용 {sm['price_total']} {sm['currency'] or ''}", "",
          "## 질문별 (낮은 점수부터 열어볼 것)", "",
          "| id | 유형 | faith | relev | c_prec | c_rec | abstain·rubric (회차) | 도구 |", "|---|---|---|---|---|---|---|---|"]
    for s in sorted(scored, key=lambda x: (x.get("faithfulness") if x.get("faithfulness") is not None else 9)):
        L.append(f"| {s['id']} | {s['type']} | {s.get('faithfulness')} | {s.get('answer_relevancy')} | {s.get('context_precision')} | "
                 f"{s.get('context_recall')} | {(s.get('abstain') or s.get('rubric') or '') + (' (' + (s.get('abstain_rounds') or s.get('rubric_rounds')) + ')' if (s.get('abstain_rounds') or s.get('rubric_rounds')) else '')} | {', '.join(s.get('tools') or []) or '없음'} |")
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
    gold = {g["id"]: g for g in map(json.loads, filter(str.strip, (EVAL / "golden.jsonl").read_text(encoding="utf-8").splitlines()))}
    for r in rows:  # 채점 기준(rubric)은 지금 평가셋 값으로 (예전 run 다시 채점할 때도 같은 기준)
        if gold.get(r["id"], {}).get("rubric"):
            r["rubric"] = gold[r["id"]]["rubric"]
    import datetime as _dt
    old = expired_rows(rows, _dt.date.today().isoformat())
    if old:
        print(f"경고: 유효기간(valid_until)이 지난 문항이 있어요: {old} → 정답이 바뀌었을 수 있으니 평가셋에서 교체하세요 (eval/README.md)", file=sys.stderr)
    cfg = _cfg()
    llm, _ = _clients(cfg)  # abstain 판정용 (동기 호출만 하므로 공유해도 된다)

    ans = [r for r in rows if r["type"] != "unanswerable"]
    una = [r for r in rows if r["type"] == "unanswerable"]
    dropped: list[dict] = []
    rs = ragas_scores(ans, cfg, args.repeat, dropped) if ans else {}
    ab = abstain_scores(una, llm, args.repeat)
    ru = abstain_scores([r for r in rows if r.get("rubric")], llm, args.repeat, key="rubric")  # 답 없는 문항도 채점 기준이 있으면
    fu = faithfulness_only(una, cfg, dropped)
    scored = []
    for r in rows:
        s = {k: r.get(k) for k in ("id", "type", "question", "tools", "latency_s", "ttft_s", "prompt_tokens",
                                   "completion_tokens", "total_price", "currency")}
        s.update(rs.get(r["id"], {}))
        s.update(ab.get(r["id"], {}))
        s.update(ru.get(r["id"], {}))
        if r["id"] in fu:
            s["faithfulness"] = fu[r["id"]]
        scored.append(s)

    import csv
    cols = ["id", "type", *METRICS, "abstain", "abstain_reason", "abstain_rounds", "rubric", "rubric_reason", "rubric_rounds", "tools", "latency_s", "ttft_s", "prompt_tokens", "completion_tokens", "total_price", "question"]
    with open(out / "scores.csv", "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig: 엑셀에서 한글이 안 깨지게
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for s in scored:
            w.writerow({**s, "tools": ";".join(s.get("tools") or [])})
    sm = summarize(args.label, cfg, scored, dropped, args.repeat)
    sm.pop("judge_key", None)
    (out / "summary.json").write_text(json.dumps(sm, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "summary.md").write_text(to_markdown(sm, scored), encoding="utf-8")
    print((out / "summary.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
