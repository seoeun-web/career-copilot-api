#!/usr/bin/env python3
"""Dify 앱의 agent_token 도구 인자가 시작 변수 agent_token에 고정돼 있는지 점검 (도구 스키마를 다시 가져온 뒤 확인용).

    python3 scripts/check_agent_token.py                  # career_agent 초안 + 최신 게시본 점검
    python3 scripts/check_agent_token.py --app 다른앱
    python3 scripts/check_agent_token.py --fix-draft      # 초안만: 고정 안 된 agent_token을 시작 변수 참조로 (먼저 ~/dify-backups에 백업)
게시는 하지 않는다. 토큰 값은 읽지도 출력하지도 않는다(설정 모양만 본다). 하나라도 고정 안 됐으면 종료 코드 1.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

PSQL = ["docker", "exec", "-i", "docker-db_postgres-1", "psql", "-U", "postgres", "-d", "dify", "-At", "-v", "ON_ERROR_STOP=1"]
BACKUP = Path.home() / "dify-backups"


def sql(q: str, stdin: str | None = None) -> str:
    return subprocess.run(PSQL + ([] if stdin else ["-c", q]), input=stdin, capture_output=True, text=True, check=True).stdout


def lit(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def tools(graph: dict):
    """(에이전트 노드, 도구, agent_token 설정, 시작 노드 id) 순회."""
    start = next((n["id"] for n in graph["nodes"] if n["data"].get("type") == "start"
                  and any(v.get("variable") == "agent_token" for v in n["data"].get("variables", []))), None)
    for n in graph["nodes"]:
        for t in (n["data"].get("agent_parameters", {}).get("tools", {}).get("value") or []):
            p = (t.get("parameters") or {})
            if "agent_token" in p:
                yield n, t, p, start


def fixed(p: dict, start: str | None) -> bool:
    a = p["agent_token"] or {}
    v = a.get("value") if isinstance(a, dict) else None
    if not (isinstance(a, dict) and a.get("auto") == 0 and isinstance(v, dict)):
        return False
    # 변수 참조로 넣은 경우와, 화면에서 시작 변수를 골라 넣은 경우(mixed 템플릿) 둘 다 고정으로 본다
    return (v.get("type") == "variable" and v.get("value") == [start, "agent_token"]) or \
        (v.get("type") == "mixed" and v.get("value") == f"{{{{#{start}.agent_token#}}}}")


def report(label: str, graph: dict) -> int:
    ok, bad = [], []
    start = None
    for _, t, p, start in tools(graph):
        (ok if fixed(p, start) else bad).append(t.get("tool_name"))
    print(f"[{label}] 시작 변수 agent_token: {'있음' if start else '없음!'} | 고정 {len(ok)}개, 고정 안 됨 {len(bad)}개")
    for name in bad:
        print(f"   ✗ {name}")
    return len(bad) + (0 if start else 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default="career_agent")
    ap.add_argument("--fix-draft", action="store_true")
    a = ap.parse_args()
    app_id = sql(f"select id from apps where name={lit(a.app)}").strip()
    if not app_id or "\n" in app_id:
        sys.exit(f"앱 '{a.app}'을 하나로 찾지 못함")
    draft = json.loads(sql(f"select graph from workflows where app_id={lit(app_id)} and version='draft'"))
    pub = sql(f"select a.workflow_id||chr(9)||w.graph from apps a join workflows w on w.id=a.workflow_id where a.id={lit(app_id)}")
    bad = report("초안", draft)
    if pub.strip():
        wid, g = pub.split("\t", 1)
        bad += report(f"게시본 {wid[:8]}", json.loads(g))
    if not a.fix_draft:
        sys.exit(1 if bad else 0)
    BACKUP.mkdir(exist_ok=True)
    path = BACKUP / f"draft_{a.app}_{time.strftime('%Y%m%d-%H%M%S')}.graph.json"
    path.write_text(json.dumps(draft, ensure_ascii=False))
    path.chmod(0o600)
    changed = []
    for _, t, p, start in tools(draft):
        if start and not fixed(p, start):
            p["agent_token"] = {"auto": 0, "value": {"type": "variable", "value": [start, "agent_token"]}}
            changed.append(t.get("tool_name"))
    if not changed:
        print("바꿀 것 없음")
        return
    tag = "$g" + str(int(time.time())) + "$"
    sql("", stdin=f"update workflows set graph = {tag}{json.dumps(draft, ensure_ascii=False)}{tag} "
                  f"where app_id = {lit(app_id)} and version = 'draft';\n")
    print(f"백업: {path}\n초안에서 바꾼 도구 {len(changed)}개: {', '.join(changed)}")
    report("초안(수정 뒤)", json.loads(sql(f"select graph from workflows where app_id={lit(app_id)} and version='draft'")))


if __name__ == "__main__":
    main()
