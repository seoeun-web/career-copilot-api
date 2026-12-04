"""두 실행(개선 전·후)의 summary.json을 비교해 리포트에 붙일 표를 만든다 (14주차 실습 3단계).

    python -m eval.compare baseline after_grounding        → eval/runs/compare_baseline_vs_after_grounding.md

판사 모델·임베딩·평가셋 크기가 다르면 비교가 무의미하므로 경고한다.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parent
METRICS = ["faithfulness", "answer_relevancy", "context_precision", "context_recall"]


def load(label):
    d = EVAL / "runs" / label
    sm = json.loads((d / "summary.json").read_text(encoding="utf-8"))
    with open(d / "scores.csv", encoding="utf-8-sig") as f:
        rows = {r["id"]: r for r in csv.DictReader(f)}
    return sm, rows


def fmt(x):
    return "-" if x in (None, "") else f"{float(x):.3f}"


def delta(a, b):
    if a in (None, "") or b in (None, ""):
        return ""
    d = float(b) - float(a)
    return f"{'+' if d >= 0 else ''}{d:.3f}"


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit("사용법: python -m eval.compare 이전라벨 이후라벨")
    a_label, b_label = sys.argv[1:]
    (a, ar), (b, br) = load(a_label), load(b_label)
    warn = [k for k in ("judge_model", "embed_model", "n_answerable", "n_unanswerable") if a.get(k) != b.get(k)]
    L = [f"# 개선 전후 비교 — {a_label} → {b_label}", ""]
    if warn:
        L += [f"> ⚠️ 조건이 달라요: {', '.join(f'{k} ({a.get(k)} → {b.get(k)})' for k in warn)}. 같은 판사·같은 평가셋으로 다시 재야 비교가 의미 있어요.", ""]
    L += [f"판사 `{b['judge_model']}`, 답할 수 있는 질문 {b['n_answerable']}개 기준 평균", "",
          f"| 지표 | {a_label} | {b_label} | 변화 |", "|---|---|---|---|"]
    for m in METRICS:
        x, y = a["metrics"][m]["mean"], b["metrics"][m]["mean"]
        L.append(f"| {m} | {fmt(x)} | {fmt(y)} | {delta(x, y)} |")
    L += [f"| 답 없는 질문에서 지어내지 않음 | {a['abstain_pass']} | {b['abstain_pass']} | |",
          f"| 평균 지연(s) | {a['latency_s']['mean']} | {b['latency_s']['mean']} | {delta(a['latency_s']['mean'], b['latency_s']['mean'])} |",
          f"| 질문당 토큰 | {a['tokens_per_question']['mean']} | {b['tokens_per_question']['mean']} | {delta(a['tokens_per_question']['mean'], b['tokens_per_question']['mean'])} |",
          "", "## 질문별 Faithfulness 변화 (크게 변한 순)", "", f"| id | {a_label} | {b_label} | 변화 |", "|---|---|---|---|"]
    ids = sorted(set(ar) & set(br), key=lambda i: -abs(float(delta(ar[i]["faithfulness"], br[i]["faithfulness"]) or 0)))
    for i in ids:
        L.append(f"| {i} | {fmt(ar[i]['faithfulness'])} | {fmt(br[i]['faithfulness'])} | {delta(ar[i]['faithfulness'], br[i]['faithfulness'])} |")
    out = EVAL / "runs" / f"compare_{a_label}_vs_{b_label}.md"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
