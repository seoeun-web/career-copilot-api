// AgentSteps: 답변 말풍선 위, 에이전트가 지금 무엇을 하는 중인지 보여주는 접고 펼치는 패널.
// app.js가 서버의 정규화된 갱신(app/dify_stream.py 참고: thought·step·task·paused 등)을 그대로 넘기면
// 이 파일이 Agent 앱의 도구 호출과 Chatflow의 노드 진행을 한 가지 화면으로 그린다.
// 다른 화면(뉴스 브리핑 등)에서도 쓸 수 있게 DOM·상태를 여기 안에 다 가둬서 window.AgentSteps 하나로 꺼내 쓴다.
(function () {
  // 도구 이름(Agent 앱의 tool_input이 가리키는 operation_id) → 사람이 읽을 문구.
  // Chatflow는 노드 제목을 디자이너가 이미 한국어로 지어 두므로(예: "노션 기록 읽는 중") 그 제목을 그대로 쓰고,
  // 여기 표는 raw operation_id만 오는 곳(Agent 앱, Chatflow 에이전트 노드 안의 도구 호출)에만 적용한다.
  const TOOL_PHRASES = {
    notion_templates: "노션 템플릿 확인하는 중", notion_pages: "노션 페이지 목록 보는 중",
    notion_user_context: "노션 기록 읽는 중", notion_profile_page_get: "노션 기록 읽는 중",
    notion_profile_page_set: "노션에 기록하는 중", notion_create: "노션에 저장하는 중",
    notion_read: "노션 확인하는 중", notion_note: "노션에 메모하는 중",
    notion_edit: "노션 정리하는 중", notion_move: "노션 정리하는 중",
    notion_schedule_save: "노션에 일정 저장하는 중", notion_schedule_list: "노션 일정 확인하는 중",
    notion_schedule_edit: "노션 일정 고치는 중",
    getExamSchedule: "시험 일정 확인하는 중", getQualificationInfo: "자격 정보 찾는 중",
    searchTrainingCourses: "훈련과정 찾는 중", searchNews: "뉴스 찾는 중", read_article: "기사 읽는 중",
    naver_search: "웹 검색하는 중", google_search: "웹 검색하는 중", ddgo_search: "웹 검색하는 중",
    tavily_search: "웹 검색하는 중", fetch_page: "웹 페이지 읽는 중", search_exam_docs: "시험 문서 찾는 중",
    job_info: "채용 정보 찾는 중",
  };

  // 노션에 쓰는(생성·수정·삭제) 도구. 끊긴 답을 [다시 시도]할 때 이 중 하나가 끝났으면 먼저 확인받는다 (app.js)
  const WRITE_TOOLS = new Set([
    "notion_create", "notion_note", "notion_edit", "notion_move", "notion_profile_page_set",
    "notion_schedule_save", "notion_schedule_edit",
  ]);

  // Chatflow 노드 중 "작업"으로 보여줄 종류. llm·if-else·code·variable-assigner·template-transform 등은 숨긴다
  const SHOWN_NODE_TYPES = new Set(["tool", "agent", "agent_tool", "knowledge-retrieval"]);

  function toolPhrase(tool) {
    return TOOL_PHRASES[tool] || (tool ? `${tool} 쓰는 중` : "생각하는 중");
  }

  // 도구 이름 또는 Chatflow 노드 제목·타입에서 분류 아이콘을 고른다 (notion=문서 · NCS/자격/훈련=가방 · 뉴스/웹=지구 · 그 외=점)
  function classify(text) {
    const s = (text || "").toLowerCase();
    if (/notion|노션/.test(s)) return "doc";
    if (/exam|qualification|training|ncs|자격|훈련|시험/.test(s)) return "bag";
    if (/news|article|web|search|뉴스|기사|검색|웹/.test(s)) return "globe";
    return "dot";
  }

  function fmtElapsed(ms) {
    const sec = Math.max(0, ms / 1000);
    if (sec < 60) return `${sec.toFixed(1)}초`;
    const m = Math.floor(sec / 60);
    return `${m}분 ${Math.round(sec - m * 60)}초`;
  }

  const ICON = (name) => `<svg class="i" aria-hidden="true"><use href="#i-${name}"/></svg>`;

  function create(opts) {
    opts = opts || {};
    const onStop = opts.onStop || function () {};
    const onRetry = opts.onRetry || function () {};

    const wrap = document.createElement("div");
    wrap.className = "agent-steps";
    wrap.dataset.state = "running";
    wrap.innerHTML =
      '<div class="as-row">' +
        '<button type="button" class="as-head" aria-expanded="false">' +
          '<span class="as-ico" aria-hidden="true"><span class="spinner"></span></span>' +
          '<span class="as-label">생각하는 중…</span>' +
          '<span class="as-stale" hidden>· 조금 더 걸리고 있어요</span>' +
          '<span class="as-time mono"></span>' +
          `<span class="as-chevron">${ICON("chevron")}</span>` +
        "</button>" +
        '<button type="button" class="as-stop" hidden>정지</button>' +
      "</div>" +
      '<div class="as-body" hidden><ul class="as-list"></ul></div>' +
      '<p class="as-retry-wrap" hidden><button type="button" class="as-retry">↻ 연결이 끊겼어요. 다시 시도</button></p>';

    const head = wrap.querySelector(".as-head");
    const label = wrap.querySelector(".as-label");
    const stale = wrap.querySelector(".as-stale");
    const timeEl = wrap.querySelector(".as-time");
    const icoBox = wrap.querySelector(".as-ico");
    const body = wrap.querySelector(".as-body");
    const list = wrap.querySelector(".as-list");
    const stopBtn = wrap.querySelector(".as-stop");
    const retryWrap = wrap.querySelector(".as-retry-wrap");

    let state = "running"; // running | done | error | stopped | disconnected
    let startedAt = Date.now();
    let endedAt = null;
    let lastEventAt = Date.now();
    let taskId = "";
    const items = []; // {key, phrase, detail, icon, running, raw} (raw = 되살릴 때 다시 먹일 원본 갱신)

    head.onclick = () => {
      const open = head.getAttribute("aria-expanded") !== "true";
      head.setAttribute("aria-expanded", String(open));
      body.hidden = !open;
    };
    stopBtn.onclick = () => onStop(taskId);
    wrap.querySelector(".as-retry").onclick = () => onRetry();

    function setIcon(kind) {
      icoBox.innerHTML = kind === "spin" ? '<span class="spinner"></span>' : ICON(kind);
    }

    function renderHead() {
      stale.hidden = true;
      if (state === "running") {
        setIcon("spin");
        label.textContent = items.length ? items[items.length - 1].phrase : "생각하는 중…";
        stale.hidden = Date.now() - lastEventAt < 10000;
        timeEl.textContent = fmtElapsed(Date.now() - startedAt);
      } else {
        const ended = endedAt || Date.now();
        timeEl.textContent = fmtElapsed(ended - startedAt);
        if (state === "done") { setIcon("check"); label.textContent = items.length ? `작업 ${items.length}개 완료` : "완료"; }
        else if (state === "stopped") { setIcon("stop"); label.textContent = "멈춤"; }
        else { setIcon("warn"); label.textContent = state === "disconnected" ? "연결이 끊겼어요" : "중간에 멈췄어요"; }
      }
    }

    let ticking = null;
    function startTick() { stopTick(); ticking = setInterval(renderHead, 1000); }
    function stopTick() { if (ticking) { clearInterval(ticking); ticking = null; } }

    function addLi(it) {
      const li = document.createElement("li");
      li.className = "as-item";
      li.dataset.key = it.key;
      li.innerHTML = '<span class="as-dot" aria-hidden="true"></span>' +
        `<span class="as-tool-icon" aria-hidden="true">${ICON(it.icon)}</span>` +
        '<span class="as-item-label"></span><span class="as-detail" hidden></span>';
      list.appendChild(li);
      renderItem(it);
    }
    function renderItem(it) {
      const li = list.querySelector(`[data-key="${CSS.escape(it.key)}"]`);
      if (!li) return;
      li.querySelector(".as-dot").innerHTML = it.running ? '<span class="spinner sm"></span>' : ICON("check");
      li.querySelector(".as-tool-icon").innerHTML = ICON(it.icon); // 도구가 뒤늦게 밝혀지면(agent_thought 2번째 조각) 아이콘도 바뀐다
      li.querySelector(".as-item-label").textContent = it.phrase;
      const d = li.querySelector(".as-detail");
      if (it.detail) { d.hidden = false; d.textContent = `(${it.detail})`; } else d.hidden = true;
    }
    function upsert(key, phrase, detail, icon, running, raw) {
      lastEventAt = Date.now();
      let it = items.find((x) => x.key === key);
      if (!it) { it = { key, phrase, detail, icon, running, raw }; items.push(it); addLi(it); }
      else { it.phrase = phrase; it.detail = detail || it.detail; it.icon = icon; it.running = running; it.raw = raw; renderItem(it); }
      renderHead();
    }

    function closeOut(next) {
      state = next;
      endedAt = Date.now();
      stopTick();
      stopBtn.hidden = true;
      items.forEach((it) => { it.running = false; renderItem(it); });
      wrap.dataset.state = state;
      renderHead();
    }

    startTick();
    renderHead();

    return {
      el: wrap,
      // 서버가 보내는 정규화된 갱신 하나(delta·replace·done 등 이 패널이 모르는 것도 그냥 들어올 수 있다 — 무시한다)
      feed(u) {
        if (state !== "running" || !u || !u.type) return;
        if (u.type === "task") { taskId = u.task_id || taskId; if (taskId) stopBtn.hidden = false; return; }
        if (u.type === "thought") {
          // state가 없는 건 예전에 저장된 기록 (그땐 observation 유무로 끝났는지 봤다)
          const running = u.state ? u.state === "running" : !u.observation;
          upsert("t" + u.position, toolPhrase(u.tool), u.detail, classify(u.tool), running, u);
          return;
        }
        if (u.type === "step") {
          if (!u.label) return; // 워크플로 전체를 나타내는 빈 칸은 목록에 보여줄 "작업"이 아니다
          if (!SHOWN_NODE_TYPES.has(u.node_type)) return;
          // agent_tool = Chatflow 에이전트 노드 안의 도구 호출: 노드 제목이 없어 raw 도구 이름이 온다
          upsert("s" + u.id, u.node_type === "agent_tool" ? toolPhrase(u.label) : u.label, u.detail, classify((u.node_type || "") + " " + u.label), u.state === "running", u);
          return;
        }
        if (u.type === "paused") { label.textContent = u.message || "입력을 기다리는 중…"; stale.hidden = true; }
      },
      taskId: () => taskId,
      // 끝난(또는 끊길 때 진행 중이던) 단계에 노션 쓰기 도구가 있는가.
      // shortcut: Chatflow 도구 노드는 제목이 도구 이름 그대로일 때만 알아본다, 제목을 바꿔 쓰면 node 의 tool 이름을 서버에서 받아야 한다
      wroteNotion() {
        return items.some((it) => !it.running && it.raw &&
          String(it.raw.tool || it.raw.label || "").split(";").some((t) => WRITE_TOOLS.has(t.trim())));
      },
      // 복원 전용: 끝난 상태로 만들 때 closeOut()이 "지금"으로 잡아 버린 시작·끝 시각을 저장해 둔 실제 시각으로 되돌린다
      _setTimes(started, ended) { startedAt = started || startedAt; endedAt = ended != null ? ended : endedAt; renderHead(); },
      finish() { closeOut("done"); },
      error() { closeOut("error"); },
      stop() { closeOut("stopped"); },
      disconnect() { closeOut("disconnected"); retryWrap.hidden = false; },
      // 끊긴 뒤 [다시 시도]: 기록은 남기고 다시 진행 중으로 돌아간다
      resume() {
        state = "running"; endedAt = null; lastEventAt = Date.now();
        retryWrap.hidden = true;
        wrap.dataset.state = state;
        startTick();
        renderHead();
      },
      // 대화 기록과 같이 저장해 뒀다가 새로고침 후 펼쳐볼 수 있게
      snapshot() {
        return { state, startedAt, endedAt, updates: items.map((it) => it.raw) };
      },
    };
  }

  // 지난 대화를 다시 열 때: 저장된 갱신을 그대로 먹여 목록을 복원하고, 접힌 채로 끝난 상태로 보여준다.
  // 정지·다시 시도 버튼은 없다 (이미 끝난 일이라 할 수 있는 게 없다).
  function restore(snap) {
    const c = create({});
    c.el.querySelector(".as-stop").remove();
    const retryWrap = c.el.querySelector(".as-retry-wrap");
    if (retryWrap) retryWrap.remove();
    (snap.updates || []).forEach((u) => c.feed(u));
    if (snap.state === "stopped") c.stop();
    else if (snap.state === "disconnected") c.disconnect();
    else if (snap.state === "error") c.error();
    else c.finish();
    c._setTimes(snap.startedAt, snap.endedAt); // closeOut()이 "지금"으로 잡은 시각을 실제 시각으로 덮어쓰고 다시 그린다
    return c;
  }

  window.AgentSteps = { create, restore, WRITE_TOOLS, SHOWN_NODE_TYPES };
})();
