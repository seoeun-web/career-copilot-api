// 데스크탑 고양이: 화면 아래(작업 표시줄 위)를 걸어 다니다가, 누르면 에이전트 채팅 창을 연다.
// 창 자체를 움직여서 걷는다. 좌표는 모두 물리 픽셀(모니터 배율을 곱한 값).
(() => {
  const T = window.__TAURI__;
  const win = T.window.getCurrentWindow();
  const { invoke } = T.core;
  const pet = document.getElementById("pet");
  const bubble = document.getElementById("bubble");
  const isMac = navigator.userAgent.includes("Mac");
  const HOTKEY = isMac ? "<kbd>⌘</kbd><kbd>⇧</kbd><kbd>K</kbd>" : "<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>K</kbd>";

  const SPEED = 38;          // 걷는 속도 (논리 px/초)
  const TICK = 33;           // 약 30fps
  const IDLE_TIPS = [
    "오늘 할 일, 같이 정리해 볼까요?",
    "다가오는 시험 일정 확인해 드릴까요?",
    "관심 분야 새 소식이 있을지도 몰라요",
    "공부한 내용, 노션에 정리해 드릴게요",
  ];

  let state = "walk";        // walk | sit | sleep | hello | held
  let dir = Math.random() < 0.5 ? -1 : 1;
  let x = 0, y = 0;          // 창 왼쪽 위 (물리 px)
  let area = null;           // {left, right, floor, scale}
  let until = 0;             // 지금 상태를 언제까지 할지
  let chatOpen = false;
  let lastPointer = Date.now();
  let busy = false;          // setPosition 이 끝나기 전에 다음 이동을 보내지 않게

  // ---- 그림 ----
  fetch("cat.svg").then((r) => r.text()).then((svg) => { pet.innerHTML = svg; }); // 앱에 들어 있는 파일만 읽는다

  function setState(s, ms) {
    state = s;
    until = Date.now() + (ms || 0);
    pet.className = "pet " + (s === "held" ? "hello" : s) + (dir > 0 ? " right" : "");
    document.body.classList.toggle("sleeping", s === "sleep");
  }

  let bubbleTimer = 0;
  function say(html, ms = 3500) {
    bubble.innerHTML = html; // 이 파일 안의 고정 문구만 넣는다
    bubble.hidden = false;
    clearTimeout(bubbleTimer);
    bubbleTimer = setTimeout(() => { bubble.hidden = true; }, ms);
  }

  // ---- 화면 영역 ----
  async function measure() {
    const m = await T.window.currentMonitor();
    if (!m) return;
    const size = await win.outerSize();
    const wa = m.workArea || { position: m.position, size: { width: m.size.width, height: m.size.height - Math.round(48 * m.scaleFactor) } };
    area = {
      left: wa.position.x,
      right: wa.position.x + wa.size.width - size.width,
      floor: wa.position.y + wa.size.height - size.height,
      scale: m.scaleFactor,
    };
  }

  async function moveTo(nx, ny) {
    if (busy) return;
    busy = true;
    try { await win.setPosition(new T.dpi.PhysicalPosition(Math.round(nx), Math.round(ny))); }
    finally { busy = false; }
  }

  // ---- 다음 행동 고르기 ----
  function nextBehavior() {
    if (chatOpen) return setState("sit", 4000);
    const idleMin = (Date.now() - lastPointer) / 60000;
    const r = Math.random();
    if (idleMin > 15 && r < 0.5) return setState("sleep", 60000 + Math.random() * 120000);
    if (r < 0.62) {
      if (Math.random() < 0.3) dir = -dir;
      return setState("walk", 5000 + Math.random() * 9000);
    }
    if (r < 0.95) {
      setState("sit", 3000 + Math.random() * 6000);
      if (Math.random() < 0.15) say(IDLE_TIPS[Math.floor(Math.random() * IDLE_TIPS.length)], 4500);
      return;
    }
    setState("sleep", 20000 + Math.random() * 30000);
  }

  let lastTick = performance.now();
  async function tick() {
    const now = performance.now();
    const dt = Math.min(0.1, (now - lastTick) / 1000);
    lastTick = now;
    if (!area || state === "held") return;

    if (Date.now() > until) nextBehavior();

    // 바닥보다 위에 있으면 (끌어다 놓은 뒤) 떨어진다
    if (y < area.floor - 1) {
      y = Math.min(area.floor, y + 900 * area.scale * dt);
      return moveTo(x, y);
    }
    y = area.floor;

    if (state === "walk") {
      x += dir * SPEED * area.scale * dt;
      if (x <= area.left) { x = area.left; dir = 1; setState("walk", until - Date.now()); }
      if (x >= area.right) { x = area.right; dir = -1; setState("walk", until - Date.now()); }
      await moveTo(x, y);
    }
  }

  // ---- 마우스: 누르면 열기, 끌면 옮기기 ----
  let down = null;
  pet.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    down = { x: e.screenX, y: e.screenY };
  });
  pet.addEventListener("pointermove", async (e) => {
    lastPointer = Date.now();
    if (!down) return;
    if (Math.abs(e.screenX - down.x) + Math.abs(e.screenY - down.y) < 5) return;
    down = null;
    setState("held");
    say("어디로 갈까요?", 1500);
    await win.startDragging();
    watchDrop();
  });
  pet.addEventListener("pointerup", () => {
    if (!down) return;
    down = null;
    openChat();
  });
  pet.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") openChat(); });
  pet.addEventListener("pointerenter", () => {
    lastPointer = Date.now();
    if (state === "held") return;
    if (state === "sleep") say("…냐? 깨웠어요?", 2000);
    else say(`눌러서 물어보세요 · ${HOTKEY}`, 2600);
    setState("hello", 1600);
  });

  // 끌기가 끝났는지: 창 위치가 잠깐 멈추면 끝난 것으로 본다
  function watchDrop() {
    let last = null, still = 0;
    const t = setInterval(async () => {
      const p = await win.outerPosition();
      if (last && p.x === last.x && p.y === last.y) still++; else still = 0;
      last = p;
      if (still >= 4) {
        clearInterval(t);
        x = p.x; y = p.y;
        await measure(); // 다른 모니터로 옮겼을 수 있다
        x = Math.max(area.left, Math.min(area.right, x));
        setState("sit", 2500);
      }
    }, 80);
  }

  async function openChat() {
    setState("hello", 1200);
    try { await invoke("toggle_chat"); } catch (err) { say("창을 열지 못했어요", 2500); }
  }

  // 오른쪽 클릭 메뉴
  pet.addEventListener("contextmenu", async (e) => {
    e.preventDefault();
    const { Menu } = T.menu;
    const menu = await Menu.new({ items: [
      { id: "open", text: "에이전트 열기", action: openChat },
      { id: "nap", text: "낮잠 재우기", action: () => setState("sleep", 10 * 60000) },
      { id: "hide", text: "고양이 숨기기 (트레이에서 다시 보기)", action: () => invoke("set_pet_visible", { visible: false }) },
      { item: "Separator" },
      { id: "quit", text: "종료", action: () => invoke("quit_app") },
    ] });
    menu.popup();
  });

  // 채팅 창이 열리면 옆에 앉아서 기다린다
  T.event.listen("chat-visibility", (ev) => {
    chatOpen = !!ev.payload;
    if (chatOpen) setState("sit", 4000);
  });
  T.event.listen("pet-wake", () => { setState("hello", 1500); say("불렀어요?", 1800); });

  // ---- 시작 ----
  (async () => {
    await measure();
    if (!area) return;
    x = area.left + Math.random() * (area.right - area.left);
    y = area.floor;
    await moveTo(x, y);
    setState("walk", 6000);
    const first = await invoke("first_run").catch(() => false);
    setTimeout(() => say(first ? `안녕하세요! 저를 누르면 커리어 에이전트가 열려요 · ${HOTKEY}` : "다시 왔어요!", first ? 7000 : 2200), 600);
    setInterval(tick, TICK);
    setInterval(measure, 5000); // 해상도·작업 표시줄이 바뀌어도 따라간다
  })();
})();
