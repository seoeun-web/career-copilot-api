// web/agent-steps.js 스모크 테스트 (jsdom). 실행: cd tests/js && npm install && npm test
import { test, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const SRC = readFileSync(new URL("../../web/agent-steps.js", import.meta.url), "utf8");

const opened = [];
afterEach(() => { while (opened.length) opened.pop().close(); }); // 진행 중 패널의 1초 타이머가 테스트를 붙잡지 않게

function load() {
  const dom = new JSDOM("<!doctype html><body></body>", { runScripts: "outside-only" });
  const w = dom.window;
  // jsdom에는 CSS.escape가 없다 (브라우저엔 있음). 테스트 키(t1·s n1)는 escape할 글자가 없어 그대로 돌려준다
  w.CSS = { escape: (s) => String(s) };
  w.eval(SRC);
  opened.push(w);
  return w;
}
const icons = (el) => [...el.querySelectorAll(".as-item .as-tool-icon use")].map((u) => u.getAttribute("href"));
const labels = (el) => [...el.querySelectorAll(".as-item .as-item-label")].map((x) => x.textContent);

test("도구가 2번째 조각에서 밝혀지면 같은 줄의 아이콘·문구가 바뀐다 (회귀)", () => {
  const w = load();
  const c = w.AgentSteps.create({});
  c.feed({ type: "thought", position: 1, tool: "", detail: "", state: "running" });
  assert.deepEqual(icons(c.el), ["#i-dot"]);
  c.feed({ type: "thought", position: 1, tool: "notion_user_context", detail: "My Profile", state: "running" });
  assert.deepEqual(icons(c.el), ["#i-doc"]);
  assert.deepEqual(labels(c.el), ["노션 기록 읽는 중"]);
  assert.equal(c.el.querySelector(".as-detail").textContent, "(My Profile)");
  c.feed({ type: "thought", position: 1, tool: "notion_user_context", detail: "", state: "done" });
  assert.equal(c.el.querySelectorAll(".as-item").length, 1);
  assert.equal(c.el.querySelector(".as-dot .spinner"), null); // 끝나면 스피너 대신 체크
});

test("같은 도구를 두 번 부르면 줄이 따로 생긴다", () => {
  const w = load();
  const c = w.AgentSteps.create({});
  c.feed({ type: "thought", position: 1, tool: "notion_user_context", detail: "My Profile", state: "done" });
  c.feed({ type: "thought", position: 2, tool: "notion_user_context", detail: "자기 소개", state: "running" });
  assert.deepEqual([...c.el.querySelectorAll(".as-detail")].map((x) => x.textContent), ["(My Profile)", "(자기 소개)"]);
});

test("Chatflow 노드는 tool·agent·knowledge-retrieval 만 보인다", () => {
  const w = load();
  const c = w.AgentSteps.create({});
  for (const [id, t] of [["a", "llm"], ["b", "if-else"], ["c", "code"], ["d", "variable-assigner"], ["e", "template-transform"],
                         ["f", "tool"], ["g", "agent"], ["h", "knowledge-retrieval"]]) {
    c.feed({ type: "step", id, label: `노드 ${id}`, node_type: t, state: "done", detail: "" });
  }
  assert.deepEqual(labels(c.el), ["노드 f", "노드 g", "노드 h"]);
});

test("헤더를 누르면 펼치고 접는다 (aria-expanded)", () => {
  const w = load();
  const c = w.AgentSteps.create({});
  const head = c.el.querySelector(".as-head");
  assert.equal(head.getAttribute("aria-expanded"), "false");
  head.click();
  assert.equal(head.getAttribute("aria-expanded"), "true");
  assert.equal(c.el.querySelector(".as-body").hidden, false);
  head.click();
  assert.equal(head.getAttribute("aria-expanded"), "false");
  c.finish();
});

test("노션 쓰기 도구가 끝났으면 wroteNotion() 이 true (다시 시도 확인용)", () => {
  const w = load();
  const read = w.AgentSteps.create({});
  read.feed({ type: "thought", position: 1, tool: "notion_user_context", detail: "", state: "done" });
  assert.equal(read.wroteNotion(), false);
  const write = w.AgentSteps.create({});
  write.feed({ type: "thought", position: 1, tool: "notion_create", detail: "", state: "running" });
  assert.equal(write.wroteNotion(), false); // 아직 진행 중
  write.disconnect(); // 끊기면 진행 중이던 것도 "했을 수 있음"으로 본다
  assert.equal(write.wroteNotion(), true);
  assert.ok(w.AgentSteps.WRITE_TOOLS.has("notion_schedule_edit"));
});

test("단계 기록을 저장했다가 되살릴 수 있다", () => {
  const w = load();
  const c = w.AgentSteps.create({});
  c.feed({ type: "thought", position: 1, tool: "searchNews", detail: "AI", state: "done" });
  c.finish();
  const snap = JSON.parse(JSON.stringify(c.snapshot()));
  const r = w.AgentSteps.restore(snap);
  assert.deepEqual(icons(r.el), ["#i-globe"]);
  assert.equal(r.el.querySelector(".as-label").textContent, "작업 1개 완료");
  assert.equal(r.el.querySelector(".as-stop"), null);
});
