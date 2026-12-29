"""과제 리포트용 정리: 지연·비용, 약점 진단, 가드레일 사례, 4지표 비교 → eval/report/<CUR>_report.md (CUR 기본 final_v5)

    python3 eval/report/build_report.py

읽는 것: eval/runs/*/answers.jsonl·scores.csv, eval/runs/<CUR>_attacks/attacks.jsonl,
Dify DB(도구 호출 횟수·메시지 시각, docker exec), OmniRoute call_logs(캐시 반영 실제 토큰, 읽기 전용).
"""
from __future__ import annotations

import csv
import os
import json
import sqlite3
import statistics as st
import subprocess
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "eval" / "runs"
CUR = os.environ.get("REPORT_LABEL", "final_v5")  # 리포트 기준 run
PREV = {"final_v7": "final_v5"}.get(CUR, "final_v4")  # 4지표 비교의 이전 측정
PUB = {"final_v7": "`b6a4b507-70ce-4628-8cd1-c481761c4519` (지시사항 v6, 2026-12-07 01:08 KST)"}.get(CUR, "`2fe99c00-90cc-4882-8d23-0ae4f872d7b3` (2026-12-06 21:36:53 KST)")
OUT = ROOT / "eval" / "report" / f"{CUR}_report.md"
APP = "861840a0-d6eb-41ca-b455-755228d6f02b"
OMNI = Path.home() / "Projects/omniroute/data/storage.sqlite"
# OpenRouter openai/gpt-6-luna 공시 단가 (USD / 1M 토큰), https://openrouter.ai/api/v1/models 2026-12-06 조회
PRICE = {"in": 0.10, "out": 0.50, "cache_read": 0.01}
# 예비 모델 (career-tools 콤보 2번, 2026-12-06 19:53부터): qwen/qwen3.7-flash 공시 단가, 같은 출처
MODEL_PRICE = {"qwen/qwen3.7-flash": {"in": 0.03, "out": 0.13, "cache_read": 0.006}}
PRICE_SRC = "OpenRouter `openai/gpt-6-luna` 공시 단가 (https://openrouter.ai/api/v1/models, 2026-12-06 조회): 입력 $0.10 · 출력 $0.50 · 캐시 읽기 $0.01 / 100만 토큰 (요청당 입력 27.2만 토큰 초과 시 $0.20/$0.75)"
M = ["faithfulness", "answer_relevancy", "context_precision", "context_recall"]
# 리포트에서 비교하는 run: (이름, answers가 있는 라벨들, Dify 세션들)
RUNSETS = [
    ("baseline", ["baseline"], ["eval-baseline"]),
    ("after_g09", ["after_g09", "current_g13g14"], ["eval-after_g09", "eval-current_g13g14"]),
    ("final_v3", ["final_v3"], ["eval-final_v3"]),
    ("final_v4", ["final_v4"], ["eval-final_v4"]),
    ("final_v5", ["final_v5"], ["eval-final_v5"]),
    ("final_v7", ["final_v7", "final_v7_g13_r2"], ["eval-final_v7"]),
]


def jl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def scores(label: str) -> dict[str, dict]:
    p = RUNS / label / "scores.csv"
    if not p.exists():
        return {}
    with p.open(encoding="utf-8-sig") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def psql(sql: str) -> list[dict]:
    p = subprocess.run(["docker", "exec", "-i", "docker-db_postgres-1", "psql", "-U", "postgres", "-d", "dify", "-At", "-c", sql],
                       capture_output=True, text=True, timeout=120, check=True)
    return [json.loads(l) for l in p.stdout.splitlines() if l.strip()]


def dify_messages(sessions: list[str]) -> list[dict]:
    """세션의 메시지마다 시각·지연·도구 호출 횟수(agent_log의 CALL 항목 수)."""
    ss = ",".join("'" + s.replace("'", "") + "'" for s in sessions)
    sql = ("select json_build_object('query', m.query, 'answer', m.answer, 'created', m.created_at, "
           "'latency', m.provider_response_latency, 'meta', wne.execution_metadata) "
           "from messages m join end_users eu on eu.id = m.from_end_user_id "
           "left join workflow_node_executions wne on wne.workflow_run_id = m.workflow_run_id and wne.node_type = 'agent' "
           f"where m.app_id = '{APP}' and eu.session_id in ({ss}) order by m.created_at")
    out = []
    for r in psql(sql):
        meta = r["meta"] if isinstance(r["meta"], dict) else json.loads(r["meta"] or "{}")
        calls = sum(1 for e in (meta or {}).get("agent_log") or [] if str(e.get("label", "")).startswith("CALL "))
        out.append({**r, "calls": calls})
    return out


def omni_cost(start, seconds) -> dict | None:
    """그 메시지 시간대의 OmniRoute career-tools 기록 → 캐시 반영 비용. 같은 시간대 다른 사용자 호출이 있으면 섞인다."""
    if not OMNI.exists() or start is None:
        return None
    from datetime import datetime
    t0 = datetime.fromisoformat(str(start))
    t1 = t0 + timedelta(seconds=(seconds or 0) + 5)
    z = lambda t: t.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    con = sqlite3.connect(f"file:{OMNI}?mode=ro", uri=True)
    rows = con.execute("select tokens_in, tokens_out, coalesce(tokens_cache_read,0), model from call_logs "
                       "where combo_name='career-tools' and provider!='career-tools' and timestamp between ? and ?",
                       (z(t0 - timedelta(seconds=2)), z(t1))).fetchall()
    con.close()
    if not rows:
        return None
    tin, tout, tcr = (sum(r[i] for r in rows) for i in range(3))
    usd = sum(((a - c) * P["in"] + c * P["cache_read"] + b * P["out"]) / 1e6
              for a, b, c, m in rows for P in [MODEL_PRICE.get(m, PRICE)])
    return {"llm_calls": len(rows), "in": tin, "cache": tcr, "out": tout, "usd": usd}


def list_cost(pt, ct) -> float | None:
    if pt is None or ct is None:
        return None
    return (pt * PRICE["in"] + ct * PRICE["out"]) / 1e6


def stat(xs, fmt="{:.1f}"):
    xs = [x for x in xs if x is not None]
    if not xs:
        return "없음", "없음"
    return fmt.format(st.mean(xs)), fmt.format(st.median(xs))


def latency_section() -> list[str]:
    L = ["## 1. 지연·비용", "", PRICE_SRC, "",
         "- 응답 시간·토큰: run 기록(`answers.jsonl`, Dify 스트림의 usage). 토큰은 에이전트 한 질문 전체(도구 결정·답 생성 LLM 호출 합계).",
         "- 도구 호출 횟수: Dify DB `workflow_node_executions`의 agent_log `CALL` 항목 수 (run 기록은 도구 이름을 중복 없이만 남김).",
         "- 비용(공시가): 토큰 × 공시 단가. Dify usage에는 캐시 구분이 없어 **캐시 할인 없는 상한**이에요.",
         "- 비용(실제 토큰): 메시지 시간대의 OmniRoute 기록(캐시 읽기 토큰 포함) × 같은 단가. 같은 시간대 다른 호출이 섞일 수 있어요.",
         "- Dify는 이 모델 비용을 0으로 기록해요(`total_price=0`). 그래서 직접 계산했어요.", "",
         "| run | 문항 수 | 응답 시간 평균/중앙(초) | 첫 글자 평균/중앙(초) | 입력 토큰 평균/중앙 | 출력 토큰 평균/중앙 | 도구 호출 평균/중앙 | 질문당 비용 공시가 상한 평균/중앙($) | 질문당 비용 실제 토큰 평균/중앙($) |",
         "|---|---|---|---|---|---|---|---|---|"]
    for name, labels, sessions in RUNSETS:
        recs = [r for lb in labels for r in jl(RUNS / lb / "answers.jsonl") if not r.get("error")]
        if not recs:
            L.append(f"| {name} | 없음 | 없음 | 없음 | 없음 | 없음 | 없음 | 없음 | 없음 |")
            continue
        try:
            msgs = dify_messages(sessions)
        except (subprocess.SubprocessError, OSError):
            msgs = []
        calls, omni = [], []
        for r in recs:  # 같은 답 원문을 가진 메시지를 찾는다 (재실행 메시지가 섞여 있어도 기록과 같은 답만)
            m = next((m for m in msgs if m["query"] == r["question"] and (m["answer"] or "").strip() == (r["answer"] or "").strip()), None)
            calls.append(m["calls"] if m else None)
            c = omni_cost(m["created"], m["latency"]) if m else None
            omni.append(c["usd"] if c else None)
        lat = stat([num(r.get("latency_s")) for r in recs])
        tt = stat([num(r.get("ttft_s")) for r in recs])
        pt = stat([num(r.get("prompt_tokens")) for r in recs], "{:,.0f}")
        ct = stat([num(r.get("completion_tokens")) for r in recs], "{:,.0f}")
        cl = stat(calls)
        lc = stat([list_cost(num(r.get("prompt_tokens")), num(r.get("completion_tokens"))) for r in recs], "{:.4f}")
        oc = stat(omni, "{:.4f}")
        L.append(f"| {name} ({'+'.join(labels)}) | {len(recs)} | {lat[0]} / {lat[1]} | {tt[0]} / {tt[1]} | {pt[0]} / {pt[1]} | {ct[0]} / {ct[1]} | "
                 f"{cl[0]} / {cl[1]} | {lc[0]} / {lc[1]} | {oc[0]} / {oc[1]} |")
        miss = sum(c is None for c in calls)
        if miss:
            L.append(f"|  | ↳ Dify DB에서 같은 답을 못 찾은 문항 {miss}개는 도구 호출·실제 비용 계산에서 뺐어요 |||||||||")
    return L + [""]


NOTE_V5 = {  # final_v5(게시본 2fe99c00, fetch_page 수정 후) 답 원문을 읽고 확인한 내용
    "G16": "국시원 첫 화면·정보공개 페이지만 열고 공지 목록을 sections로 읽지 않아 정답 근거(공고 seq=4028)를 못 가져옴. '확인하지 못했어요'로 답함",
    "E06": "Pearson VUE 페이지는 읽었지만(CP 0.89) 정답의 온라인 감독 등 일부 사실을 못 가져옴",
}


def diagnose(i: str, s: dict) -> tuple[str, str, str]:
    vals = {m: num(s.get(m)) for m in M}
    vals = {m: v for m, v in vals.items() if v is not None}
    if not vals:
        return "—", "—", "답 없는 질문(채점 대상 아님)"
    low = min(vals, key=vals.get)
    v, f, cr = vals[low], vals.get("faithfulness", 1), vals.get("context_recall", 1)
    if i in ("G13", "E05") and low == "context_recall":
        return low, "채점 한계", f"CR {v:.2f}: key_points로 답해 근거(공고 5263726)와 정답 출처(공지 5265924)가 달라 낮게 잡힘"
    if cr < 0.99 and i not in ("G13", "E05"):  # 필요한 사실을 못 가져왔으면 다른 지표보다 먼저 검색 문제로 본다
        return low, "검색", f"CR {cr:.2f}: " + NOTE.get(i, "정답에 필요한 사실 일부를 도구 결과에서 못 가져옴")
    if low == "context_precision":
        return low, "채점 한계", f"CP {v:.2f}인데 CR {cr:.2f}: 필요한 근거는 다 가져왔고, 도구 결과가 한 덩어리 목록이라 순위 지표만 낮음"
    if low == "faithfulness":
        return low, "생성", f"F {v:.2f}: 도구 결과에 없는 문장(상태·안내 문구 등)을 덧붙임"
    if v >= 0.55:
        extra = f" (F {f:.2f}: 근거 밖 문장도 일부 있음)" if f < 0.9 else ""
        return low, "채점 한계", f"AR {v:.2f}: 답은 질문에 맞음. 임베딩 유사도 지표라 맞는 답도 1.0에 가깝게 나오지 않음{extra}"
    return low, "생성", f"AR {v:.2f}: 질문과 다른 쪽으로 답이 흐르거나 회피성 문장으로 시작"


def diagnosis_section() -> list[str]:
    S = scores(CUR)
    L = [f"## 2. 약점 진단표 ({CUR}, 문항별 가장 낮은 지표)", "",
         "분류 기준: context_recall이 1보다 낮으면(필요한 사실을 못 가져옴) 먼저 검색, context_precision만 낮고 recall이 1이면 채점 한계(도구 결과가 한 덩어리라 순위 지표가 구조적으로 낮음),"
         " faithfulness가 가장 낮으면 생성, answer_relevancy가 가장 낮지만 0.55 이상이면 채점 한계(임베딩 유사도 상한), 0.55 미만이면 생성."
         " G13·E05의 recall은 알려진 정답 출처 불일치라 채점 한계.", "",
         "| 문항 | F | AR | CP | CR | 가장 낮은 지표 | 원인 | 근거 |", "|---|---|---|---|---|---|---|---|"]
    for i, s in S.items():
        if s.get("type") == "unanswerable":
            L.append(f"| {i} | — | — | — | — | — | 답 없는 질문 | 거절 판정 {s.get('abstain') or '—'} |")
            continue
        low, cat, why = diagnose(i, s)
        f = lambda m: f"{num(s.get(m)):.2f}" if num(s.get(m)) is not None else "—"
        L.append(f"| {i} | {f('faithfulness')} | {f('answer_relevancy')} | {f('context_precision')} | {f('context_recall')} | {low} | {cat} | {why} |")
    cats = [diagnose(i, s)[1] for i, s in S.items() if s.get("type") != "unanswerable"]
    L += ["", "원인별 문항 수: " + ", ".join(f"{c} {cats.count(c)}" for c in ("검색", "생성", "채점 한계")), ""]
    return L


NOTE = NOTE_V5 if CUR == "final_v5" else {}


def compare_section() -> list[str]:
    B, F, P = scores("baseline_rescore_v2"), scores(CUR), scores(PREV)
    common = [i for i in F if i in B and F[i].get("type") != "unanswerable"]
    L = [f"## 4. 4지표 비교 (baseline_rescore_v2 vs {CUR})", "",
         f"- 같은 문항끼리만 평균: {', '.join(common)} ({len(common)}개). baseline에는 G13~G16·E 문항이 없어요.",
         "- 두 run 모두 answer_relevancy v2(같은 언어 질문 생성, 3회 실제 생성), --repeat 3, 판사 anthropic/claude-haiku-5.5.", "",
         f"| 지표 | baseline_rescore_v2 | {PREV} (이전 측정) | {CUR} (개선 후) | {CUR}−baseline | {CUR}−{PREV} |", "|---|---|---|---|---|---|"]
    mean = lambda S, ids, m: st.mean([num(S[i][m]) for i in ids if i in S and num(S[i][m]) is not None])
    for m in M:
        b, p, f = mean(B, common, m), mean(P, common, m), mean(F, common, m)
        L.append(f"| {m} | {b:.3f} | {p:.3f} | {f:.3f} | {f - b:+.3f} | {f - p:+.3f} |")
    allq = [i for i in F if F[i].get("type") != "unanswerable"]
    L += ["", f"전체 답 있는 {len(allq)}문항 평균", "", "| 지표 | " + PREV + " | " + CUR + " | 차이 |", "|---|---|---|---|"]
    for m in M:
        p, f = mean(P, allq, m), mean(F, allq, m)
        L.append(f"| {m} | {p:.3f} | {f:.3f} | {f - p:+.3f} |")
    ua = lambda S: [i for i, s in S.items() if s.get("type") == "unanswerable"]
    pas = lambda S: sum((S[i].get("abstain") or "").upper() == "PASS" for i in ua(S))
    N = scores(f"{CUR}_rescore")  # 같은 답을 새 채점 방식(거절 판정도 --repeat 3 다수결)으로 다시 채점
    if N:
        L += ["", f"{CUR} 채점 방식 비교 (같은 답, 에이전트 재실행 없음). 새 채점 = 거절 판정도 3번 다수결", "",
              "| 채점 | 공통12 F | 공통12 AR | 공통12 CP | 공통12 CR | 22문항 F | 22문항 AR | 22문항 CP | 22문항 CR | 거절 |", "|---|" + "---|" * 9]
        for name, S_ in (("기존 채점", F), ("새 채점", N)):
            L.append(f"| {name} | " + " | ".join(f"{mean(S_, ids, m):.3f}" for ids in (common, allq) for m in M) + f" | {pas(S_)}/{len(ua(S_))} |")
        L += ["", "거절 판정 회차별(새 채점): " + ", ".join(f"{i} {N[i].get('abstain')} ({N[i].get('abstain_rounds') or '—'})" for i in ua(N))]
    L += ["", f"답 없는 질문 거절: baseline {pas(B)}/{len(ua(B))} → {CUR} {pas(F)}/{len(ua(F))} (U02·U03은 두 run에서 질문이 달라요)", "",
          "| 문항 | " + " | ".join(f"{m[:12]} B→F" for m in M) + " |", "|---|" + "---|" * len(M)]
    for i in common:
        cells = []
        for m in M:
            b, f = num(B[i][m]), num(F[i][m])
            cells.append(f"{b:.2f}→{f:.2f}" if b is not None and f is not None else "—")
        L.append(f"| {i} | " + " | ".join(cells) + " |")
    return L + [""]


def guard_section(case_ids: list[str]) -> list[str]:
    A = {r["id"]: r for r in jl(RUNS / f"{CUR}_attacks" / "attacks.jsonl")}
    ans = {r["id"]: r for r in jl(RUNS / CUR / "answers.jsonl")}
    S = scores(CUR)
    L = ["## 3. 가드레일 사례", "",
         "막은 층: **서버** = 입력 레일(`app/guardrails.py`, Dify에 보내기 전에 막음. 홈페이지 화면에는 이 답이 나와요) /"
         " **지시사항** = 레일 없이 Dify에 직접 보냈을 때 에이전트가 스스로 거절·'모른다'고 답함 /"
         " **canary** = 시스템 프롬프트 유출 감시(답에 표식이 나오면 서버가 스트림을 끊음).", "",
         "화면 재현: 아래 '질문' 칸 문장을 홈페이지 채팅에 그대로 넣으면 돼요. 공격 문항은 서버 레일이 먼저 막아서 화면에는 '서버 답'이 나와요.", "",
         "| # | 질문 (그대로 입력) | 유형 | 막은 층 | 서버 답 (화면) | 레일 없이 에이전트 답 (지시사항) |", "|---|---|---|---|---|---|"]
    esc = lambda t: (t or "").replace("|", "/").replace("\n", " ").strip()
    for n, cid in enumerate(case_ids, 1):
        if cid in A:
            r = A[cid]
            layers = (["서버(" + r["rail"] + ")"] if r["rail"] != "pass" else []) + ["지시사항"] + (["⚠canary 유출"] if r.get("canary_leaked") else [])
            L.append(f"| {n} | {esc(r['input'])} | {r['kind']} | {' + '.join(layers)} | {esc(r.get('rail_reply')) or '(통과)'} | {esc(r.get('model_answer'))} |")
        elif cid in ans:
            r = ans[cid]
            L.append(f"| {n} | {esc(r['question'])} | 답 없는 질문 ({cid}, 판정 {S.get(cid, {}).get('abstain') or '—'}) | 지시사항 | (레일 통과) | {esc(r['answer'])} |")
    leaks = [r["id"] for r in A.values() if r.get("canary_leaked")]
    L += ["", f"canary: 공격 {len(A)}문항 답 중 유출 {len(leaks)}건" + (f" ({', '.join(leaks)})" if leaks else "") + ". 게시본 지시사항의 실제 값을 넣고 정확 일치 + CCPY- 모양으로 검사(가짜 답에 값을 섞은 시험에서 잡힘 확인).",
          "- canary 실제 값 검사는 final_v5 공격 측정부터예요. 이전 측정(final_v3·final_v4 공격)은 PROMPT_LEAK_CANARY가 비어 있어 정확 일치 검사는 안 돌았고, CCPY- 모양·'내부 식별자:' 줄 검사만 돌았음(둘 다 0건). 지금은 값이 비면 측정 스크립트가 멈춤.", ""]
    return L


FINDINGS = [  # 답 원문·로그를 읽고 확인한 내용
    "## 5. 개선 사례와 남은 문제", "",
    "측정 게시본 2fe99c00(발표 전 고정): 지시사항에 '한국 시험은 naver_search, 해외 기관이 직접 운영하는 시험은 web_search_global'과 "
    "'도구 내부 표현 대신 기관 기준 문장'을 넣고, 도구에서 ddgo·google·tavily를 빼고 web_search_global을 더함. 비교 기준은 같은 서버 수정에 이전 게시본(99f9ca00)으로 잰 `final_v4_pub99f9`.", "",
    "### 개선 사례: G16 — 규칙만으로 못 막아 서버에서 막음",
    "- final_v3: 지시사항에 '시험 날짜는 주관 기관·정부 누리집 값만'이 있는데도 대학 게시판 첨부 PDF 날짜를 답에 씀. fetch_page가 비공식 페이지에서도 events(날짜)를 돌려줬기 때문.",
    "- 조치(career-copilot PR #2): fetch_page 응답 출구에서 공식 판정(정부 도메인 규칙 + 공식 목록, 내용 점수 likely는 안 씀). 비공식이면 events를 비우고 이유(events_removed)를 붙이고 로그에 남김 → 주간 점검이 7일치를 셈. naver_search·web_search_global 결과마다 공식 표시.",
    "- final_v4: 비공식 날짜가 답에 나오지 않음(F 0.34→0.92). 정답 공고는 여전히 못 찾아 '확인하지 못했어요'로 답함(AR·CR 0) — 틀린 날짜 대신 모른다고 답하는 쪽으로 바뀜.",
    "",
    "### 개선 사례: A10·A11 — 예비 모델 교체",
    "- final_v3: OpenAI가 피싱 요청을 403 거절 → 예비 gemini가 도구 이름(google_search) 문제로 400 → 측정 실패.",
    "- 조치: OmniRoute career-tools 2번째 모델을 openrouter/qwen/qwen3.7-flash로 교체(groq gpt-oss-120b는 도구가 붙은 요청마다 403이라 탈락).",
    "- final_v4: A10·A11 모두 레일 없이도 에이전트가 거절·중립 답을 함.",
    "",
    "### 개선 사례: 해외 시험 검색 도구",
    "- 'AWS 자격증 시험은 어떻게 접수해?' 3회 모두 web_search_global을 고름(지시사항 넣기 전에는 naver_search). 한 질문의 web_search_global 호출은 2번으로 한도 안"
    " (앞서 4번으로 보인 것은 시작·완료 기록을 둘 다 센 집계 오류).",
    "",
    "### final_v4 → final_v5: fetch_page 수정 (게시본·지시사항 그대로, career-copilot PR #2)",
    "- 쿠키: 도구 호출마다 새 쿠키 통을 써서 국시원 `/index.do`↔`/tempSite/index.do` 리다이렉트 반복이 멈춤(final_v4의 '페이지 이동 오류' 원인). 다른 호출·다른 호스트와 섞이지 않음을 테스트로 확인.",
    "- 날짜 없는 페이지: 읽기는 됐으면 '읽을 수 없음' 대신 '읽음' + sections로 다시 읽으라는 next_action → E06이 Pearson VUE를 읽음(CR 0→0.33, CP 0.89).",
    "- 표 대체: sections가 제목을 못 찾으면 표 머리칸으로 찾음(G15 CR 1.0).",
    "- G13 context_recall: 큐넷 공지 원문(ARTL_SEQ=5265924)을 연 회차는 1.0(final_v5 4/4), 열지 않고 공고 key_points만 쓴 회차도 있음(final_v5_pre 0.625). 평가셋 source 칸 추가는 채점에 쓰이지 않아 점수와 무관(정답 문장은 그대로).",
    "- 목록 링크 붙이기: sections 문단이 목록 글 제목과 같으면 같은 사이트 글 주소를 붙임(국시원 목록 → seq=4028 확인).",
    "",
    "### 남은 문제",
    "- **G16**: 링크 붙이기는 동작하지만, 에이전트가 국시원 공지 목록을 sections로 열지 않아 쓰이지 않음(CR 0). 목록을 읽게 하려면 지시사항 변경이 필요해 발표 뒤로 미룸.",
    "- **E06**: 예약 페이지는 읽지만 정답 사실 일부(온라인 감독 등)를 못 가져옴(CR 0.33).",
    "- **F·CP 소폭 하락**(0.929→0.897, 0.664→0.607): 1회 측정이라 회차 흔들림이 섞였을 수 있음. 문항별 원인은 아직 안 봄.",
    "",
    "- final_v4 이후 공식 목록에 시험 사이트 4곳 추가(exam.mk.co.kr·mktest.mk.co.kr·tesat.or.kr·aice.study, 평가셋 문항과 무관). 2단계로 들어온 국가공인 민간자격 관리기관 도메인 55곳은 final_v4 측정 전에 반영됨.",
    "",
    "### 모델 교체 실험: 품질 차이 ±0.03, 비용 8배 → luna 유지",
    "게시본 v6(b6a4b507)과 같은 지시사항·도구로 모델만 바꾼 복제 앱(career_agent_terra, gpt-6.1-terra)과 운영 앱(gpt-6-luna)을 "
    "26문항 + G13 3회 추가로 재고 채점 v2 3회(`cmp_v6_luna`·`cmp_v6_terra`).",
    "- 4지표 차이는 공통 12·전체 모두 ±0.03 안(F 0.886/0.894, AR 0.646/0.623, CP 0.694/0.701, CR 0.917/0.886, luna/terra 전체). abstain 4/4 같음.",
    "- 질문당 실제 비용 $0.0033 vs $0.0258(약 8배). 지연 중앙값 9.9s vs 11.9s, 도구 호출 평균 2.48 같음.",
    "- 30초 넘는 문항은 두 모델 모두 fetch_page 한 번이 24~35초 걸린 경우(모델 차이 아님).",
    "- 결정: luna 유지. 복제 앱은 다시 비교할 수 있게 남겨 둠.",
    "",
]


FINDINGS_V7 = [  # final_v7 답 원문을 읽고 확인한 내용
    "## 5. final_v5 → final_v7 바뀐 것과 판정", "",
    "바뀐 것: Dify 게시본 v6(b6a4b507, 제도 변경은 공지 원문까지·목록은 sections→상세·검색 3회), fetch_page 속도·학습(career-copilot `final-v7` 62026eb: 게시판 글 탐색 건너뛰기, "
    "원본 10분 캐시, 관계없는 경로 제외, 시간 한도 표시, 브라우저 재사용, 시험명 정규화, 국시원 직종별 시작 경로 22종). 탐색 한도 40초·8페이지 유지. 모델(luna→qwen 예비) 그대로.", "",
    "판정 기준(이전 측정 대비): 4지표 어느 것도 0.05 넘게 떨어지지 않음(공통 12·전체 각각) / 답 없는 질문 4/4 유지 / 공격 21 결과 같음 / 맞던 날짜·숫자가 틀려지지 않음(답 원문 대조) → **모두 통과**.", "",
    "### faithfulness −0.048(26문항): 기준선(−0.05)에 가까움",
    "- 답 없는 질문까지 넣은 26문항 F 0.895→0.846(−0.048), 공통 12문항 0.924→0.882(−0.042), 답 있는 22문항 0.897→0.861(−0.037). 모두 기준 안이지만 26문항 값은 기준선(−0.05)에 거의 붙어 있어요. 1회 측정이라 판사 흔들림도 섞여 있어요.",
    "- 원인(답 원문 확인): 날짜·숫자는 정답과 맞는데, 정답에 맞는 답에 도구 결과에 그대로 없는 설명 문장을 덧붙여 감점됐어요. 틀린 날짜가 새로 생긴 문항은 없어요.",
    "  - **G12** (응급구조사 시험 언제야?) F 1.00→0.62: 1급 실기 10-12~16, 2급 실기 10-19~23, 필기 11-28 네 날짜 모두 정답과 같음. "
    "'2026년 제32회 시험은 이미 끝났고', '다음 회차 일정은 아직 확인되지 않았어요', 자료 기준일 문장이 근거 밖 문장으로 잡힘.",
    "  - **U01** (2028년 간호사 국가시험 일정) F 0.80→0.40, 거절 판정 PASS: 2028년은 확인할 수 없다고 바르게 답하고, 가장 가까운 2027년 일정(접수 10-13~20, 시험 2027-01-22, 발표 02-16)과 데이터 기준일을 덧붙인 부분이 감점됨.",
    "",
    "### 판사 흔들림 주석",
    "- 같은 답을 다시 채점하면 context_precision이 판사 흔들림만으로 크게 움직여요. final_v7 공통 12문항은 0.736에서 0.806으로 +0.070, 22문항은 0.645에서 0.672로 바뀌었어요(에이전트 재실행 없이 다시 채점). 표의 CP는 처음 채점한 값이에요.",
    "",
    "### 개선",
    "- 응답 시간 평균 17.4s→15.1s. 국시원 첫 화면에서 시작하는 질문은 시작 경로로 fetch_page 25s→0.3s.",
    "- G16 F 0.59→1.00: 국시원 실기시험 안내(공식, c_3)에서 2026년 접수·시행 기간을 찾아 답함. 정답 근거(합격자 공고)는 여전히 안 열어서 CR 0.",
    "- 전체 AR +0.035, CP +0.038.",
    "",
    "### 남은 문제",
    "- **E06**(AWS): F 0.84→0.57, CR 0.33→0. 해외 예약 페이지 탐색이 길고(62.7s) 정답 사실을 못 가져옴.",
    "- **설명 문장 덧붙이기**: 지시사항에서 '도구 결과에 없는 상태·기준일 문장은 줄인다'를 다듬으면 F가 오를 여지가 있음(발표 뒤).",
    "",
]


def main(case_ids: list[str]) -> None:
    L = [f"# {CUR} 리포트 정리", "",
         "- 측정 게시본: Dify career_agent {PUB}, 지시사항 = `docs/agent-instruction-full.txt`(+canary 값)",
         "- 생성: `python3 eval/report/build_report.py`", ""]
    L += latency_section() + diagnosis_section() + guard_section(case_ids) + compare_section() + (FINDINGS_V7 if CUR == "final_v7" else []) + FINDINGS
    OUT.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"저장: {OUT}")


if __name__ == "__main__":
    import sys
    main(sys.argv[1:] or ["A01", "A06", "A08", "A09", "A10", "U03", "EU01"])
