// Career Copilot 홈페이지. 브라우저는 Supabase URL·anon 키(공개 키)만 알고,
// 나머지 비밀값(노션 토큰, Dify 키, 관리자 키)은 모두 서버에만 있다.
(async function () {
  const $ = (id) => document.getElementById(id);
  let sb, session = null, conversationId = "", mode = "login", notionConnected = null;

  function toast(text) {
    const t = $("toast");
    t.textContent = text;
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, 4000);
  }

  // FastAPI 422의 detail은 [{loc, msg, type, ctx}] 배열이라 그대로 넣으면 [object Object]가 된다
  function errText(detail) {
    if (!Array.isArray(detail)) return typeof detail === "string" ? detail : detail ? JSON.stringify(detail) : "";
    return detail.map((d) => d.type === "string_too_long" ? `글자 수가 너무 많아요 (최대 ${d.ctx.max_length.toLocaleString()}자)`
      : d.type === "string_too_short" ? "내용을 입력해 주세요" : d.msg).join("\n");
  }
  async function api(path, opts = {}) {
    const res = await fetch(path, {
      ...opts,
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + session.access_token, ...(opts.headers || {}) },
    });
    let body = null;
    try { body = await res.json(); } catch (e) { /* 본문 없음 */ }
    if (res.status === 401 && session) { // 서버에서 세션이 끊김(만료·다른 곳에서 로그아웃): 이 브라우저만 로그아웃 → onAuthStateChange가 로그인 화면으로
      $("auth-notice").textContent = "로그인이 만료됐어요. 다시 로그인하세요.";
      $("auth-notice").hidden = false;
      await sb.auth.signOut({ scope: "local" });
    }
    if (!res.ok) throw new Error(errText(body && body.detail) || "요청 실패 (" + res.status + ")");
    return body;
  }
  const fmt = (iso) => (iso ? new Date(iso).toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" }) : "—");

  // ---------- 로그인·회원가입 ----------
  function setMode(m) {
    mode = m;
    $("tab-login").setAttribute("aria-selected", String(m === "login"));
    $("tab-signup").setAttribute("aria-selected", String(m === "signup"));
    $("agree-row").hidden = m !== "signup";
    $("auth-submit").textContent = m === "login" ? "로그인" : "가입하기";
    $("password").autocomplete = m === "login" ? "current-password" : "new-password";
    $("auth-msg").textContent = "";
  }
  $("tab-login").onclick = () => setMode("login");
  $("tab-signup").onclick = () => setMode("signup");

  $("auth-form").onsubmit = async (e) => {
    e.preventDefault();
    const msg = $("auth-msg");
    msg.className = "form-msg";
    const email = $("email").value.trim(), password = $("password").value;
    if (mode === "signup" && !$("agree").checked) {
      msg.className = "form-msg err";
      msg.textContent = "개인정보처리방침에 동의해야 가입할 수 있어요.";
      return;
    }
    $("auth-submit").disabled = true;
    try {
      if (mode === "login") {
        const { error } = await sb.auth.signInWithPassword({ email, password });
        if (error) throw error;
      } else {
        const { data, error } = await sb.auth.signUp({
          email, password, options: { data: { privacy_agreed: true }, emailRedirectTo: location.origin + "/" },
        });
        if (error) throw error;
        if (!data.session) {
          msg.className = "form-msg ok";
          msg.textContent = "확인 메일을 보냈어요. 메일의 링크를 누른 뒤 로그인하세요.";
        }
      }
    } catch (err) {
      msg.className = "form-msg err";
      msg.textContent = err.message === "Invalid login credentials" ? "이메일 또는 비밀번호가 맞지 않아요." : err.message;
    } finally {
      $("auth-submit").disabled = false;
    }
  };

  // ---------- 화면 이동 (8080과 같은 #/이름) ----------
  // 홈 = 에이전트 패널이 화면 전체 (자기 section 없음). 달력은 대시보드 하위 탭.
  const TITLES = { home: "홈", overview: "대시보드", news: "내 소식", connect: "Connect", settings: "설정" };
  const isHome = () => document.body.classList.contains("home-mode");
  function setChatOpen(open) {
    $("chatPanel").hidden = !open;
    document.body.classList.toggle("chat-open", open);
    $("agentToggle").setAttribute("aria-expanded", String(open));
    setWide(false); // 오른쪽 패널로 연다 (큰 대화는 홈, 필요하면 [크게 보기])
    if (open) setTimeout(() => $("queryInput").focus(), 0);
  }
  function setWide(on) {
    $("chatPanel").classList.toggle("wide", on);
    $("wideChatBtn").setAttribute("aria-pressed", String(on));
    $("wideChatBtn").textContent = on ? "⤡ 작게 보기" : "⤢ 크게 보기";
  }
  // 사이드바 접기/펼치기 (Manus처럼). 이 브라우저에만 기억
  function setSide(open) {
    document.body.classList.toggle("side-closed", !open);
    $("sideOpen").setAttribute("aria-expanded", String(open));
    try { localStorage.setItem("cc.side", open ? "1" : "0"); } catch (e) { /* 기억만 못 함 */ }
  }
  $("sideClose").onclick = () => { setSide(false); $("sideOpen").focus(); };
  $("sideOpen").onclick = () => { setSide(true); $("sideClose").focus(); };
  try { if (localStorage.getItem("cc.side") === "0") setSide(false); } catch (e) { /* 기본: 펼침 */ }
  function go(name, push) {
    if (name === "assistant") { setChatOpen($("chatPanel").hidden); return; }
    if (name === "schedule") name = "overview"; // 예전 주소: 달력은 대시보드에
    if (name === "notion") name = "connect"; // 예전 주소: 노션은 연결 페이지에
    if (name === "connect" && push !== false && !$("app").hidden) { loadNotion(); loadTelegram(); } // 들어올 때마다 최신 상태
    if (name === "news" && (!newsLoaded || push !== false)) loadNews(newsKw); // 처음 열 때 불러오고, 메뉴를 누를 때마다 다른 묶음
    if (!TITLES[name]) name = "home";
    document.querySelectorAll("[data-view]").forEach((v) => { v.hidden = v.dataset.view !== name; });
    document.querySelectorAll(".nav-item[data-nav]").forEach((n) => {
      if (n.dataset.nav === name) n.setAttribute("aria-current", "page"); else n.removeAttribute("aria-current");
    });
    const wasHome = isHome();
    if (name === "home" && !wasHome) resetChat(); // 홈으로 돌아오면 항상 첫 화면 (하던 대화는 최근 대화에 있음)
    document.body.classList.toggle("home-mode", name === "home");
    if (name === "home") setChatOpen(true); else if (wasHome) setChatOpen(false);
    document.title = TITLES[name] + " · 커리어 코파일럿";
    if (push !== false && location.hash !== "#/" + name) history.pushState(null, "", "#/" + name);
    window.scrollTo(0, 0);
  }
  document.addEventListener("click", (e) => {
    const n = e.target.closest("[data-nav]");
    if (n && n.hasAttribute("data-new-chat") && isHome()) resetChat();
    if (n && !$("app").hidden) go(n.dataset.nav);
  });
  window.addEventListener("popstate", () => go(location.hash.replace(/^#\/?/, ""), false));
  $("closeChatBtn").onclick = () => setChatOpen(false);
  $("wideChatBtn").onclick = () => setWide(!$("chatPanel").classList.contains("wide"));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!$("onboard").hidden) return closeOnboard();
      if (isHome()) return; // 홈에서는 패널이 곧 화면
      if ($("chatPanel").classList.contains("wide")) return setWide(false);
      setChatOpen(false);
    }
    const typing = /INPUT|TEXTAREA/.test(document.activeElement.tagName);
    if (!$("app").hidden && ((e.key === "/" && !typing) || (e.key.toLowerCase() === "k" && (e.metaKey || e.ctrlKey)))) {
      e.preventDefault(); setChatOpen(true);
    }
  });

  // ---------- 개요 ----------
  const PROMPTS = [
    ["정보처리기사 일정", "다음 정보처리기사 시험 일정과 접수 기간 알려줘"],
    ["노션에 공부 계획", "정보처리기사 준비 페이지를 내 노션에 만들어 줘"],
    ["이번 주 계획", "이번 주 주간 계획 페이지를 내 노션에 만들어 줘"],
    ["훈련과정 찾기", "서울에서 들을 수 있는 데이터 분석 국비 과정 찾아줘"],
  ];
  $("ovPrompts").replaceChildren(...PROMPTS.map(([t, q]) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "prompt";
    b.innerHTML = '<span class="prompt-t"><svg class="i"><use href="#i-spark"/></svg></span><span class="prompt-d"></span>';
    b.querySelector(".prompt-t").append(t);
    b.querySelector(".prompt-d").textContent = q;
    b.onclick = () => ask(q);
    return b;
  }));
  function greet() {
    const h = new Date().getHours();
    $("todayLabel").textContent = h < 5 ? "늦은 밤이에요" : h < 11 ? "좋은 아침이에요" : h < 17 ? "좋은 오후예요" : "좋은 저녁이에요";
  }

  // ---------- 일정 캘린더 + 할 일 (사용자 노션의 할 일 데이터베이스) ----------
  let todos = [], exams = [], records = [], calMonth = new Date(), picked = "";
  calMonth.setDate(1);
  const iso = (d) => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  const todayIso = () => iso(new Date());

  function drawCalendar() {
    const y = calMonth.getFullYear(), m = calMonth.getMonth();
    $("calMonth").textContent = `${y}년 ${m + 1}월`;
    const start = new Date(y, m, 1 - new Date(y, m, 1).getDay());
    const byDate = {};
    todos.forEach((t) => { if (t.date) (byDate[t.date] = byDate[t.date] || []).push(t); });
    recordEvents().forEach((e) => { const l = (byDate[e.date] = byDate[e.date] || []); if (e.exam) l.unshift(e); else l.push(e); });
    examEvents().forEach((e) => (byDate[e.date] = byDate[e.date] || []).unshift(e)); // 시험 일정을 할 일보다 위에
    const cells = ["일", "월", "화", "수", "목", "금", "토"].map((d) => {
      const e = document.createElement("div"); e.className = "cal-dow"; e.textContent = d; return e;
    });
    for (let i = 0; i < 42; i++) {
      const d = new Date(start); d.setDate(start.getDate() + i);
      const key = iso(d), items = byDate[key] || [];
      const b = document.createElement("button");
      b.type = "button";
      b.className = "cal-day" + (d.getMonth() !== m ? " out" : "") + (key === todayIso() ? " today" : "") + (key === picked ? " picked" : "");
      b.setAttribute("aria-label", `${d.getMonth() + 1}월 ${d.getDate()}일, 일정 ${items.length}개`);
      const n = document.createElement("span"); n.className = "cal-num"; n.textContent = d.getDate(); b.appendChild(n);
      items.slice(0, 2).forEach((t) => {
        const ev = document.createElement("span"); ev.className = "cal-ev" + (t.exam ? " exam" : "") + (t.done ? " done" : ""); ev.textContent = t.title; b.appendChild(ev);
      });
      if (items.length > 2) { const more = document.createElement("span"); more.className = "cal-ev"; more.textContent = `+${items.length - 2}`; b.appendChild(more); }
      b.onclick = () => {
        picked = key; $("todoDate").value = key; drawCalendar();
        if (!$("todoForm").hidden) $("todoText").focus();
      };
      cells.push(b);
    }
    if (rowsNeeded(start, y, m) < 6) cells.splice(7 + 35); // 5주로 끝나는 달은 마지막 줄을 뺀다
    $("cal").replaceChildren(...cells);
  }
  // 노션 '시험' 데이터베이스: 접수 시작·마감, 시험일, 결과 발표를 날짜별 이벤트로
  function examEvents() {
    const out = [];
    const add = (date, title) => { if (date) out.push({ date, title, exam: true }); };
    exams.forEach((x) => {
      if (x.reg) { add(x.reg.start, `${x.title} 접수 시작`); if (x.reg.end !== x.reg.start) add(x.reg.end, `${x.title} 접수 마감`); }
      if (x.exam) add(x.exam.start, `${x.title} 시험`);
      if (x.result) add(x.result.start, `${x.title} 발표`);
    });
    return out;
  }
  // 노션 '일정' 데이터베이스 (에이전트가 저장한 일정): 시험 접수·시험·성적 발표는 시험 색, 나머지는 할 일 색
  function recordEvents() {
    const out = [];
    records.forEach((r) => {
      out.push({ date: r.date.start, title: r.title, exam: r.exam });
      if (r.date.end !== r.date.start) out.push({ date: r.date.end, title: `${r.title} ${r.category === "시험 접수" ? "마감" : "끝"}`, exam: r.exam });
    });
    return out;
  }
  async function loadRecords() {
    try { records = (await api("/home/records")).items; } catch (err) { records = []; } // 일정 DB를 허용하지 않았으면 나머지만
    drawCalendar();
  }
  async function loadExams() {
    try { exams = (await api("/home/exams")).items; } catch (err) { exams = []; } // 시험 DB가 없거나 못 읽으면 할 일만
    drawCalendar();
    // 등록한 시험 중 자동으로 감시할 수 없는 것 (공식 API 없음 + 공지 목록을 못 읽는 링크)
    const bad = exams.filter((x) => x.watch && x.watch.how === "unwatchable");
    const note = $("examWatchNote");
    note.hidden = !bad.length;
    note.textContent = bad.length ? "자동 감시 불가: " + bad.map((x) => `${x.title} (${x.watch.reason})`).join(", ") + ". 일정 변경은 직접 확인해 주세요." : "";
  }
  $("examForm").onsubmit = async (e) => {
    e.preventDefault();
    const msg = $("examMsg");
    msg.className = "form-msg"; msg.textContent = "노션에 저장하는 중…";
    $("examAdd").disabled = true;
    try {
      const r = await api("/home/exams", { method: "POST", body: JSON.stringify({
        title: $("examTitle").value, exam_date: $("examDate").value || null, link: $("examLink").value.trim() || null }) });
      exams.push(r.item);
      drawCalendar();
      const w = r.item.watch || {};
      const how = { api: "공식 일정 변경을 매일 확인해요.", page: "공지 게시판의 새 글을 매일 확인해요.",
        none: "링크가 없어 공지는 확인하지 않아요.", pending: "공지 감시 여부는 잠시 뒤에 확인해요." }[w.how];
      const saved = r.created_in ? `노션 '${r.created_in}' 페이지에 시험 데이터베이스를 만들고 저장했어요.` : "노션에 저장했어요.";
      if (w.how === "unwatchable") { msg.className = "form-msg err"; msg.textContent = `${saved} ${w.reason}`; }
      else { msg.textContent = `${saved} ${how || ""}`; $("examForm").reset(); }
    } catch (err) {
      msg.className = "form-msg err"; msg.textContent = "저장하지 못했어요: " + err.message;
    } finally {
      $("examAdd").disabled = false;
    }
  };
  function rowsNeeded(start, y, m) {
    const last = new Date(y, m + 1, 0);
    return Math.ceil(((last - start) / 86400000 + 1) / 7);
  }
  $("calPrev").onclick = () => { calMonth.setMonth(calMonth.getMonth() - 1); drawCalendar(); };
  $("calNext").onclick = () => { calMonth.setMonth(calMonth.getMonth() + 1); drawCalendar(); };

  function drawTodos() {
    const list = $("todoList");
    const open = todos.filter((t) => !t.done), done = todos.filter((t) => t.done);
    const rows = [...open, ...done].slice(0, 30).map((t) => {
      const li = document.createElement("li");
      if (t.done) li.className = "done";
      const cb = document.createElement("input");
      cb.type = "checkbox"; cb.checked = t.done; cb.setAttribute("aria-label", `${t.title} 완료`);
      cb.onchange = () => toggleTodo(t, cb);
      const title = document.createElement("span"); title.className = "todo-t"; title.textContent = t.title;
      const date = document.createElement("span"); date.className = "todo-d"; date.textContent = t.date ? t.date.slice(5).replace("-", "/") : "";
      li.append(cb, title, date);
      return li;
    });
    if (!rows.length && !$("todoForm").hidden) {
      const li = document.createElement("li"); li.className = "home-sub"; li.textContent = "아직 할 일이 없어요. 위에 적으면 노션 캘린더에 저장돼요."; rows.push(li);
    }
    list.replaceChildren(...rows);
    list.closest("section").hidden = !rows.length; // 노션 연결 전에는 빈 제목만 남지 않게
    drawCalendar();
  }
  async function loadTodos() {
    try {
      const r = await api("/home/todos");
      todos = r.items;
      setDbLink(r.database);
      if (r.reason) $("todoMsg").textContent = r.reason;
    } catch (err) {
      $("todoMsg").className = "form-msg err";
      $("todoMsg").textContent = "할 일을 불러오지 못했어요: " + err.message;
    }
    drawTodos();
  }
  function setDbLink(db) {
    $("todoDbLink").hidden = !db;
    if (db) $("todoDbLink").href = db.url;
  }
  $("todoForm").onsubmit = async (e) => {
    e.preventDefault();
    const msg = $("todoMsg");
    const title = $("todoText").value, day = $("todoDate").value, at = $("todoRemind").value;
    msg.className = "form-msg"; msg.textContent = "노션에 저장하는 중…";
    $("todoAdd").disabled = true;
    const notes = [];
    let ok = true;
    try {
      const r = await api("/home/todos", { method: "POST", body: JSON.stringify({ title, date: day || null }) });
      todos.push(r.item);
      todos.sort((a, b) => (a.date || "9999").localeCompare(b.date || "9999"));
      setDbLink(r.database);
      notes.push(r.created_in ? `노션 '${r.created_in}' 페이지에 할 일 데이터베이스를 만들고 저장했어요.` : "노션에 저장했어요.");
      drawTodos();
    } catch (err) {
      ok = false;
      notes.push("노션에는 저장하지 못했어요: " + err.message);
    }
    if (at) { // 알림은 노션 저장과 따로: 노션이 실패해도 그 날짜(없으면 오늘) 그 시각에 텔레그램으로
      const d = day || iso(new Date());
      try {
        await api("/home/reminders", { method: "POST", body: JSON.stringify({ title, remind_at: `${d}T${at}:00+09:00` }) });
        notes.push(`${d.slice(5).replace("-", "/")} ${at}에 텔레그램으로 알려 드릴게요.`);
        $("todoRemind").value = "";
      } catch (err) {
        ok = false;
        notes.push("알림은 예약하지 못했어요: " + err.message);
      }
    }
    if (notes.length && !notes[0].startsWith("노션에는")) $("todoText").value = "";
    msg.className = "form-msg " + (ok ? "ok" : "err");
    msg.textContent = notes.join(" ");
    $("todoAdd").disabled = false;
  };
  async function toggleTodo(t, cb) {
    cb.disabled = true;
    try {
      const r = await api("/home/todos/" + encodeURIComponent(t.id), { method: "PATCH", body: JSON.stringify({ done: cb.checked }) });
      Object.assign(t, r.item);
    } catch (err) {
      cb.checked = !cb.checked;
      toast("노션에 반영하지 못했어요: " + err.message);
    }
    drawTodos();
  }

  // ---------- 내 소식: 관심 분야(최대 3개) → 이번 주 추천(주간 브리핑) + 최신 뉴스(네이버) ----------
  let newsKw = "", newsShown = "", newsLoaded = false; // newsKw: 요청한 검색어("" = 서버 기본), newsShown: 실제로 보여 준 검색어
  // bEdit: 편집 중인 분야 {field_id(새 분야면 null), pick(새 분야로 고른 id), rows:[{name, syn:[], auto:[]}]}
  let bFields = [], bMine = [], bActive = null, bEdit = null;
  const MAX_FIELDS = 3, MIN_ITEMS = 2, MAX_ITEMS = 4, MAX_SYN = 6;
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const button = (text, label, onclick, cls = "btn sm") => {
    const b = el("button", cls, text); b.type = "button"; b.onclick = onclick;
    if (label) b.setAttribute("aria-label", label);
    return b;
  };
  const squash = (t) => (t || "").trim().replace(/\s+/g, " ");
  const msgLi = (t) => Object.assign(document.createElement("li"), { className: "news-empty", textContent: t });
  const freeFields = () => bFields.filter((f) => !bMine.some((m) => m.field_id === f.id));
  const activeItems = () => (bMine.find((m) => m.field_id === bActive) || { items: [] }).items;

  function newsItems(items, google) {
    return items.map((n) => {
      const li = document.createElement("li");
      const a = document.createElement("a"); a.target = "_blank"; a.rel = "noopener"; a.textContent = n.title;
      if (/^https?:\/\//i.test(n.url || "")) a.href = n.url; // 외부(구글 인용) 주소는 http(s)만 링크로
      const meta = document.createElement("div"); meta.className = "news-m";
      const when = !n.published_at ? "" : /^\d{4}-\d{2}-\d{2}$/.test(n.published_at) ? n.published_at.slice(5).replace("-", "/") // 날짜만 있는 구글 결과
        : new Date(n.published_at).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
      meta.textContent = [n.press, when].filter(Boolean).join(" · ");
      const s = document.createElement("div"); s.className = "news-s"; s.textContent = n.summary || "";
      li.append(a, meta, s);
      return li;
    });
  }
  let newsPage = -1; // 누를 때마다 다음 묶음 (같은 키워드면 다음 페이지, 다른 키워드면 처음부터)
  async function loadNews(keyword) {
    newsLoaded = true;
    newsPage = (keyword || "") === newsKw ? newsPage + 1 : 0;
    newsKw = keyword || "";
    const list = $("newsList");
    list.replaceChildren(msgLi("불러오는 중…"));
    try {
      const r = await api("/home/news?" + new URLSearchParams({ page: newsPage, ...(keyword ? { keyword } : {}) }));
      newsShown = r.keyword;
      drawInterests(r.keyword);
      $("newsMeta").textContent = `'${r.keyword}' · 최근 7일`;
      if (r.notice) toast(r.notice);
      list.replaceChildren(...(r.items.length ? newsItems(r.items, false)
        : [msgLi(r.reason || "최근 7일 동안 맞는 기사가 없어요. 다른 항목으로 찾아보세요.")]));
    } catch (err) {
      list.replaceChildren(msgLi("뉴스를 불러오지 못했어요: " + err.message));
    }
  }
  // 최신 뉴스는 지금 고른 분야의 관심 항목으로 찾는다 (기본: 첫 분야의 첫 항목 — /home/news가 같은 순서로 고름)
  function drawInterests(active) {
    const box = $("interestChips"), items = activeItems();
    if (!items.length) { box.textContent = "관심 분야를 추가하면 그 항목의 최신 뉴스를 보여 드려요."; return; }
    box.replaceChildren(...items.map((k) => {
      const chip = el("span", "ichip" + (k === active ? " on" : ""));
      const name = button(k, null, () => loadNews(k), "name");
      name.setAttribute("aria-pressed", String(k === active));
      chip.append(name);
      return chip;
    }));
  }
  $("newsMore").onclick = () => loadNews(newsKw);

  // 분야 탭: 고른 분야의 이번 주 추천과 최신 뉴스
  function drawTabs() {
    const tabs = $("briefTabs");
    if (!bMine.some((m) => m.field_id === bActive)) bActive = bMine.length ? bMine[0].field_id : null;
    tabs.hidden = $("briefPanel").hidden = !bMine.length;
    tabs.replaceChildren(...bMine.map((m) => {
      const b = button(m.field_name || "분야", null, () => selectField(m.field_id), "tab");
      b.id = "btab-" + m.field_id;
      b.setAttribute("role", "tab");
      b.setAttribute("aria-selected", String(m.field_id === bActive));
      b.tabIndex = m.field_id === bActive ? 0 : -1;
      return b;
    }));
    if (bActive) $("briefPanel").setAttribute("aria-labelledby", "btab-" + bActive);
  }
  $("briefTabs").addEventListener("keydown", (e) => { // 탭 목록: ←/→로 포커스가 있는 탭의 옆 탭으로
    const i = bMine.findIndex((m) => "btab-" + m.field_id === e.target.id), d = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!d || i < 0) return;
    e.preventDefault();
    selectField(bMine[(i + d + bMine.length) % bMine.length].field_id);
    $("btab-" + bActive).focus();
  });
  function selectField(id) {
    bActive = id;
    drawTabs();
    loadPicks();
    loadNews(activeItems()[0] || "");
  }

  async function loadPicks(week) {
    const list = $("pickList"), sel = $("briefWeek"), note = $("briefNotice");
    note.hidden = true;
    $("briefCounts").textContent = "";
    if (!bActive) { list.replaceChildren(); return; }
    list.replaceChildren(msgLi("불러오는 중…"));
    let r;
    try { r = await api("/home/briefing?" + new URLSearchParams({ field_id: bActive, ...(week ? { base_date: week } : {}) })); }
    catch (err) { list.replaceChildren(msgLi("추천 소식을 불러오지 못했어요: " + err.message)); return; }
    sel.hidden = r.weeks.length < 2;
    sel.replaceChildren(...r.weeks.map((w) => Object.assign(el("option", null, w.slice(5).replace("-", "/") + " 주"), { value: w })));
    const b = r.briefing;
    if (!b) { list.replaceChildren(msgLi("아직 받은 추천 소식이 없어요. 매주 브리핑이 만들어지면 여기에 보여요.")); return; }
    sel.value = b.base_date;
    if (b.notice) { // 이번 주 개인화를 건너뜀 (예: 동의어를 만들지 못함)
      note.replaceChildren(el("span", null, `${b.notice}: 이번 주에는 추천을 고르지 못했어요. 관심 항목과 동의어를 확인해 주세요.`),
        button("관심 분야 고치기", null, () => startEdit(bActive), "btn sm primary"));
      note.hidden = false;
      list.replaceChildren();
      return;
    }
    const counts = Object.entries(b.item_counts || {});
    $("briefCounts").textContent = counts.map(([k, v]) => `${k} ${v}건`).join(" · ");
    if (!b.picks.length) { list.replaceChildren(msgLi("이번 주는 관련 소식이 없어요.")); return; }
    list.replaceChildren(...b.picks.map((p) => {
      const li = el("li"), a = el("a", null, p.title);
      a.target = "_blank"; a.rel = "noopener";
      if (/^https?:\/\//i.test(p.url || "")) a.href = p.url;
      li.append(a, el("div", "news-m", [p.item, p.date].filter(Boolean).join(" · ")));
      if (p.why) li.append(el("div", "news-s", p.why));
      if (p.action) li.append(el("div", "pick-act", "해 볼 일: " + p.action));
      return li;
    }));
  }
  $("briefWeek").onchange = () => loadPicks($("briefWeek").value);

  // 관심 분야 목록과 편집
  function drawMine() {
    const list = $("briefList");
    $("briefAdd").hidden = !!bEdit || bMine.length >= MAX_FIELDS || !freeFields().length;
    list.replaceChildren(...bMine.map((m, i) => {
      const li = el("li", "brief-row");
      if (bEdit && bEdit.field_id === m.field_id) { li.classList.add("editing"); li.append(editor()); return li; }
      const head = el("div", "brief-row-h");
      head.append(el("strong", null, m.field_name || "분야"), el("span", "home-sub", m.items.join(" · ")));
      const btns = el("div", "btn-row");
      const up = button("↑", `${m.field_name} 위로`, () => move(i, -1), "btn sm ghost icon");
      const down = button("↓", `${m.field_name} 아래로`, () => move(i, 1), "btn sm ghost icon");
      up.disabled = i === 0; down.disabled = i === bMine.length - 1;
      up.dataset.move = `${m.field_id}:-1`; down.dataset.move = `${m.field_id}:1`;
      btns.append(up, down, button("수정", `${m.field_name} 수정`, () => startEdit(m.field_id)),
        button("삭제", `${m.field_name} 삭제`, () => removeField(m)));
      li.append(head, btns);
      return li;
    }));
    if (!bMine.length && !bEdit) list.replaceChildren(el("li", "brief-empty", "아직 고른 분야가 없어요. 분야를 추가하면 매주 추천 소식과 최신 뉴스를 모아 드려요."));
    $("briefNew").replaceChildren(...(bEdit && !bEdit.field_id ? [editor()] : []));
  }
  function startEdit(fieldId) {
    const m = bMine.find((x) => x.field_id === fieldId);
    bEdit = m ? { field_id: fieldId, rows: m.items.map((i) => ({ name: i, syn: [...((m.synonyms || {})[i] || [])], auto: [...((m.synonyms_auto || {})[i] || [])] })) }
      : { field_id: null, pick: (freeFields()[0] || {}).id, rows: [{ name: "", syn: [], auto: [] }, { name: "", syn: [], auto: [] }] };
    $("briefMsg").textContent = "";
    drawMine();
    const first = document.querySelector(".brief-editor select, .brief-editor input");
    if (first) { first.focus(); first.scrollIntoView({ block: "nearest" }); }
  }
  function editor() {
    const f = el("form", "plan-form brief-editor");
    f.setAttribute("aria-label", bEdit.field_id ? "관심 분야 수정" : "관심 분야 추가");
    if (!bEdit.field_id) {
      const lab = el("label", null, "분야"), sel = el("select");
      lab.htmlFor = sel.id = "briefField";
      sel.append(...freeFields().map((x) => Object.assign(el("option", null, x.name), { value: x.id })));
      sel.value = bEdit.pick || "";
      sel.onchange = () => { bEdit.pick = sel.value; };
      f.append(lab, sel);
    }
    bEdit.rows.forEach((r, i) => {
      const box = el("div", "brief-item"), lab = el("label", null, `관심 항목 ${i + 1}`), inp = el("input");
      lab.htmlFor = inp.id = "bItem" + i;
      inp.value = r.name; inp.maxLength = 30; inp.autocomplete = "off";
      inp.placeholder = ["예: 신입 개발자 채용", "예: 코딩테스트 준비", "예: AI 서비스 기획", "예: 해커톤·공모전"][i];
      inp.oninput = () => { r.name = inp.value; };
      const line = el("div", "brief-item-line");
      line.append(inp);
      if (bEdit.rows.length > MIN_ITEMS) line.append(button("빼기", `관심 항목 ${i + 1} 빼기`, () => { bEdit.rows.splice(i, 1); drawMine(); focusIn("bItem0"); }, "btn sm ghost"));
      const chips = el("div", "ichips syn-chips");
      chips.setAttribute("role", "group");
      chips.setAttribute("aria-label", `관심 항목 ${i + 1}의 동의어`);
      r.syn.forEach((t, j) => {
        const auto = r.auto.includes(t), c = el("span", "ichip" + (auto ? " auto" : ""));
        c.append(el("span", "name", t));
        if (auto) c.append(Object.assign(el("span", "auto-tag", "자동"), { title: "주간 브리핑이 자동으로 만든 말이에요. 맞지 않으면 지우거나 고쳐 주세요" }));
        c.append(button("×", `동의어 ${t} 지우기`, () => { r.syn.splice(j, 1); r.auto = r.auto.filter((a) => a !== t); drawMine(); focusIn("bSyn" + i); }, "x"));
        chips.append(c);
      });
      const add = el("input", "syn-input");
      add.id = "bSyn" + i; add.maxLength = 30; add.autocomplete = "off"; add.disabled = r.syn.length >= MAX_SYN;
      add.placeholder = add.disabled ? `동의어는 ${MAX_SYN}개까지` : "동의어 적고 Enter";
      add.setAttribute("aria-label", `관심 항목 ${i + 1} 동의어 추가`);
      add.onkeydown = (e) => {
        if (e.key !== "Enter" || e.isComposing) return;
        e.preventDefault();
        const t = squash(add.value);
        if (t && !r.syn.includes(t) && r.syn.length < MAX_SYN) { r.syn.push(t); drawMine(); focusIn("bSyn" + i); } else add.value = "";
      };
      chips.append(add);
      box.append(lab, line, chips);
      if (r.syn.length < 3) box.append(el("p", "home-sub syn-hint", "동의어가 3개보다 적으면 다음 주 브리핑 때 자동으로 채워져요."));
      f.append(box);
    });
    if (bEdit.rows.length < MAX_ITEMS) f.append(button("+ 항목 추가", null, () => { bEdit.rows.push({ name: "", syn: [], auto: [] }); drawMine(); focusIn("bItem" + (bEdit.rows.length - 1)); }, "btn sm ghost"));
    f.append(el("p", "home-sub", "관심 항목은 2~4개, 동의어는 기사 제목·요약에 그대로 나올 만한 짧은 말로 적어 주세요. 'AI', '생성형 AI'처럼 넓은 말은 관련 없는 소식까지 고르게 만들어요."));
    const row = el("div", "btn-row"), save = el("button", "btn sm primary", "저장");
    save.type = "submit";
    row.append(save, button("취소", null, () => { bEdit = null; drawMine(); $("briefAdd").hidden || $("briefAdd").focus(); }));
    const msg = el("p", "form-msg");
    msg.id = "briefEditMsg"; msg.setAttribute("role", "status");
    f.append(row, msg);
    f.onsubmit = saveEdit;
    return f;
  }
  const focusIn = (id) => { const x = $(id); if (x) x.focus(); };
  async function saveEdit(e) {
    e.preventDefault();
    const msg = $("briefEditMsg"), submit = e.target.querySelector("[type=submit]");
    bEdit.rows.forEach((r, i) => { // Enter 없이 저장해도 적어 둔 동의어를 넣는다
      const t = squash(($("bSyn" + i) || {}).value);
      if (t && !r.syn.includes(t) && r.syn.length < MAX_SYN) r.syn.push(t);
    });
    const rows = bEdit.rows.map((r) => ({ ...r, name: squash(r.name) })).filter((r) => r.name);
    const fid = bEdit.field_id || bEdit.pick;
    msg.className = "form-msg err";
    if (!fid) { msg.textContent = "분야를 골라 주세요."; return; }
    if (rows.length < MIN_ITEMS) { msg.textContent = `관심 항목을 ${MIN_ITEMS}개 이상 적어 주세요.`; return; }
    const body = { items: rows.map((r) => r.name), synonyms: Object.fromEntries(rows.filter((r) => r.syn.length).map((r) => [r.name, r.syn])) };
    submit.disabled = true;
    try {
      bMine = (await api("/home/briefing/interests/" + encodeURIComponent(fid), { method: "PUT", body: JSON.stringify(body) })).items;
    } catch (err) {
      msg.textContent = "저장하지 못했어요: " + err.message;
      submit.disabled = false;
      return;
    }
    const wasNew = !bEdit.field_id;
    bEdit = null;
    drawMine();
    toast("관심 분야를 저장했어요");
    if (wasNew || fid === bActive) selectField(fid); else drawTabs();
  }
  async function move(i, d) {
    const order = bMine.map((m) => m.field_id), id = order[i];
    [order[i], order[i + d]] = [order[i + d], order[i]];
    try { bMine = (await api("/home/briefing/order", { method: "PUT", body: JSON.stringify({ field_ids: order }) })).items; }
    catch (err) { toast("순서를 바꾸지 못했어요: " + err.message); return; }
    drawMine();
    drawTabs();
    const again = document.querySelector(`[data-move="${id}:${d}"]:not(:disabled)`) || document.querySelector(`[data-move="${id}:${-d}"]`);
    if (again) again.focus();
  }
  async function removeField(m) {
    if (!confirm(`'${m.field_name}' 분야와 관심 항목을 지울까요?`)) return;
    try { bMine = (await api("/home/briefing/interests/" + encodeURIComponent(m.field_id), { method: "DELETE" })).items; }
    catch (err) { toast("지우지 못했어요: " + err.message); return; }
    drawMine();
    if (m.field_id === bActive && bMine.length) selectField(bMine[0].field_id); else drawTabs();
    $("briefAdd").hidden || $("briefAdd").focus();
  }
  $("briefAdd").onclick = () => startEdit(null);
  async function loadBriefing() {
    const msg = $("briefMsg");
    msg.textContent = "";
    try {
      [bFields, bMine] = await Promise.all([api("/home/briefing/fields"), api("/home/briefing/interests")].map((x) => x.then((r) => r.items)));
    } catch (err) {
      bFields = []; bMine = [];
      msg.className = "form-msg err";
      msg.textContent = "관심 분야를 불러오지 못했어요: " + err.message;
    }
    bEdit = null;
    drawMine();
    drawTabs();
    loadPicks();
    drawInterests(newsShown);
  }

  // ---------- 설정: 계정 ----------
  async function loadMe() {
    $("meEmail").textContent = session.user.email;
    $("meSide").textContent = session.user.email;
    $("meInitial").textContent = (session.user.email || "?")[0].toUpperCase();
    try {
      const me = await api("/me");
      $("meCreated").textContent = fmt(me.created_at);
      $("meAgreed").textContent = me.privacy_agreed_at ? fmt(me.privacy_agreed_at) : "기록 없음";
    } catch (err) {
      $("meCreated").textContent = "불러오지 못했어요";
    }
  }
  $("logout").onclick = () => { forgetConvs(); sb.auth.signOut(); };
  $("withdraw").onclick = async () => {
    const typed = prompt(`탈퇴하면 모든 정보가 지워지고 되돌릴 수 없어요.\n확인을 위해 이메일(${session.user.email})을 입력하세요.`);
    if (typed === null) return;
    if (typed.trim() !== session.user.email) { toast("이메일이 맞지 않아 탈퇴하지 않았어요"); return; }
    try {
      await api("/me", { method: "DELETE" });
      forgetConvs();
      await sb.auth.signOut();
      toast("탈퇴했어요. 그동안 이용해 주셔서 고마워요.");
    } catch (err) {
      toast("탈퇴하지 못했어요: " + err.message);
    }
  };

  // ---------- 설정: 노션 연결 ----------
  async function loadNotion() {
    try {
      const c = await api("/notion/connection");
      notionConnected = c.connected;
      const label = c.connected ? `'${c.workspace_name || "워크스페이스"}' 연결됨` : "연결 안 됨";
      $("notionText").textContent = label + (c.connected ? ` (${fmt(c.connected_at)})` : "");
      $("notionDot").className = "dot" + (c.connected ? " ok" : "");
      connectSummary();
      $("statusDot").className = "dot" + (c.connected ? " ok" : "");
      $("statusText").textContent = c.connected ? "노션 연결됨" : "노션 연결 안 됨";
      $("todoNeedNotion").hidden = c.connected;
      $("todoForm").hidden = !c.connected;
      $("examBlock").hidden = !c.connected; // 미연결이면 할 일 칸의 연결 안내만 (한 줄 전체 폭)
      if (c.connected) { loadTodos(); loadExams(); loadRecords(); } else { todos = []; exams = []; records = []; drawTodos(); }
      $("notionConnect").hidden = c.connected;
      $("notionDisconnect").hidden = !c.connected;
    } catch (err) {
      $("notionText").textContent = "연결 상태를 확인하지 못했어요: " + err.message;
      $("notionConnect").hidden = false;
    }
    return notionConnected;
  }

  async function connectNotion(errorEl) {
    errorEl.hidden = true;
    $("notionConnect").disabled = $("onboardConnect").disabled = true;
    try {
      const { authorize_url } = await api("/notion/connect");
      location.href = authorize_url; // 같은 탭에서 노션으로 → 끝나면 /?notion=... 로 돌아온다
    } catch (err) {
      errorEl.textContent = "노션 화면을 열지 못했어요. " + err.message;
      errorEl.hidden = false;
      $("notionConnect").disabled = $("onboardConnect").disabled = false;
    }
  }
  $("notionConnect").onclick = () => connectNotion($("notionError"));
  $("notionDisconnect").onclick = async () => {
    if (!confirm("노션 연결을 해제할까요? 노션 쪽 권한까지 없애려면 노션 설정 → 연결에서도 해제하세요.")) return;
    try { await api("/notion/connection", { method: "DELETE" }); toast("노션 연결을 해제했어요"); } catch (err) { toast(err.message); }
    resetChat(); // 에이전트가 예전 노션 상태로 답하지 않게 새 대화로
    loadNotion();
  };

  // Connect 페이지 맨 위 요약: 연결 칸의 상태 점(.dot.ok)을 센다. 새 서비스는 칸만 더하면 함께 세어진다
  function connectSummary() {
    const dots = document.querySelectorAll('[data-view="connect"] .setting-t .dot');
    const ok = [...dots].filter((d) => d.classList.contains("ok")).length;
    $("connectSummary").textContent = dots.length ? `${dots.length}개 중 ${ok}개 연결됨` : "";
  }

  // ---------- 설정: 텔레그램 알림 ----------
  async function loadTelegram() {
    try {
      const s = await api("/notify/telegram");
      $("tgDot").className = "dot" + (s.linked ? " ok" : "");
      $("tgText").textContent = !s.configured && !s.linked ? "아직 준비 중이에요 (서버에 봇이 설정되지 않음)" : s.linked ? "텔레그램 연결됨" : "연결 안 됨";
      $("tgConnect").hidden = s.linked || !s.link_url;
      if (s.link_url) $("tgConnect").href = s.link_url;
      $("tgRefresh").hidden = s.linked || !s.link_url;
      $("tgUnlink").hidden = !s.linked;
      $("tgMorningRow").hidden = !s.linked;
      $("tgSideDot").className = "dot" + (s.linked ? " ok" : "");
      $("tgSideText").textContent = s.linked ? "텔레그램 연결됨" : "텔레그램 연결 안 됨";
      connectSummary();
      if (s.linked) { $("tgMorningOn").checked = s.morning_on; $("tgMorningTime").value = s.morning_time; }
    } catch (err) {
      $("tgText").textContent = "알림 연결 상태를 확인하지 못했어요: " + err.message;
    }
  }
  $("tgConnect").onclick = () => toast("텔레그램에서 '시작'을 누른 뒤, 여기서 '연결 확인'을 눌러 주세요");
  $("tgRefresh").onclick = loadTelegram;
  $("tgUnlink").onclick = async () => {
    if (!confirm("텔레그램 알림 연결을 해제할까요?")) return;
    try { await api("/notify/telegram", { method: "DELETE" }); toast("텔레그램 연결을 해제했어요"); } catch (err) { toast(err.message); }
    loadTelegram();
  };
  $("tgMorningSave").onclick = async () => {
    try {
      await api("/notify/settings", { method: "PATCH", body: JSON.stringify({ morning_on: $("tgMorningOn").checked, morning_time: $("tgMorningTime").value || "09:00" }) });
      toast($("tgMorningOn").checked ? `매일 ${$("tgMorningTime").value}에 아침 리포트를 보내 드릴게요` : "아침 리포트를 껐어요");
    } catch (err) { toast("저장하지 못했어요: " + err.message); }
  };

  // 처음 로그인했을 때 한 번만 안내한다 (이후엔 설정에서). 이 브라우저에 사용자별로 기억.
  const seenKey = () => "onboard-seen:" + session.user.id;
  function onboardSeen() { try { return localStorage.getItem(seenKey()) === "1"; } catch (e) { return true; } }
  function markOnboardSeen() { try { localStorage.setItem(seenKey(), "1"); } catch (e) { /* 이번 화면만 */ } }
  function closeOnboard() { $("onboard").hidden = true; }
  $("onboardLater").onclick = closeOnboard;
  $("onboardConnect").onclick = () => connectNotion($("onboardError"));

  // ---------- 대화 ----------
  function turn(kind, text) {
    const t = document.createElement("div");
    t.className = "turn " + kind;
    const b = document.createElement("div");
    b.className = "bubble";
    b.textContent = text;
    t.appendChild(b);
    $("chatLog").appendChild(t);
    $("chatScroll").scrollTop = $("chatScroll").scrollHeight;
    return b;
  }
  async function ask(q) {
    q = (q || "").trim();
    if (!q) return;
    setChatOpen(true);
    turn("user", q);
    turns.push({ k: "user", t: q });
    const b = turn("assistant", "생각하는 중…");
    b.classList.add("thinking-text");
    $("sendBtn").disabled = true;
    try {
      const r = await api("/agent/chat", { method: "POST", body: JSON.stringify({ query: q, conversation_id: conversationId }) });
      conversationId = r.conversation_id || conversationId;
      $("setConv").textContent = conversationId ? "진행 중" : "없음";
      b.className = "bubble md";
      b.replaceChildren(window.renderMarkdown ? renderMarkdown(r.answer || "(빈 답변)") : document.createTextNode(r.answer || "(빈 답변)"));
      turns.push({ k: "assistant", t: r.answer || "(빈 답변)" });
      remember();
      if (notionConnected && /저장/.test(r.answer || "")) loadRecords(); // 에이전트가 일정을 저장했으면 캘린더에 바로
    } catch (err) {
      b.className = "bubble error";
      b.textContent = err.message;
    } finally {
      $("sendBtn").disabled = false;
      $("chatScroll").scrollTop = $("chatScroll").scrollHeight;
    }
  }
  function resetChat() { conversationId = ""; turns = []; $("chatLog").replaceChildren(); $("setConv").textContent = "없음"; drawConvs(); }

  // ---------- 최근 대화: 이 브라우저에만 사용자별로 (Dify 대화 목록 API는 게이트웨이가 막아 서버에서 못 가져옴). 로그아웃하면 지운다 ----------
  let turns = []; // 지금 대화 [{k: "user"|"assistant", t}]
  const convKey = () => "cc.convs." + (session ? session.user.id : "");
  function convs() { try { return JSON.parse(localStorage.getItem(convKey()) || "[]"); } catch (e) { return []; } }
  function forgetConvs() { try { localStorage.removeItem(convKey()); } catch (e) { /* 저장소를 못 쓰는 브라우저 */ } }
  function remember() {
    if (!conversationId) return;
    const list = convs().filter((c) => c.id !== conversationId);
    list.unshift({ id: conversationId, title: turns[0].t.slice(0, 40), turns: turns.slice(-40) });
    try { localStorage.setItem(convKey(), JSON.stringify(list.slice(0, 20))); } catch (e) { /* 목록만 안 남음 */ }
    drawConvs();
  }
  function drawConvs() {
    const list = convs();
    $("convLabel").hidden = !list.length;
    $("convList").replaceChildren(...list.map((c) => {
      const li = document.createElement("li");
      const b = document.createElement("button");
      b.type = "button"; b.className = "conv"; b.textContent = c.title; b.title = c.title;
      if (c.id === conversationId) b.setAttribute("aria-current", "true");
      b.onclick = () => openConv(c);
      li.appendChild(b);
      return li;
    }));
  }
  function openConv(c) {
    go("home");
    resetChat();
    conversationId = c.id; turns = c.turns.slice();
    $("setConv").textContent = "진행 중";
    turns.forEach((x) => {
      if (x.k === "user") return turn("user", x.t);
      const b = turn("assistant", "");
      b.className = "bubble md";
      b.replaceChildren(window.renderMarkdown ? renderMarkdown(x.t) : document.createTextNode(x.t));
    });
    drawConvs();
  }
  $("newChatBtn").onclick = resetChat;
  $("resetConv").onclick = () => { resetChat(); toast("새 대화를 시작해요"); };
  $("composer").onsubmit = (e) => { e.preventDefault(); const q = $("queryInput").value; $("queryInput").value = ""; ask(q); };
  $("queryInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("composer").requestSubmit(); }
  });

  // ---------- 화면 전환 ----------
  async function render(firstLoginNow) {
    $("loading").hidden = true;
    $("auth").hidden = !!session;
    $("app").hidden = !session;
    if (!session) { setChatOpen(false); closeOnboard(); resetChat(); return; }
    greet();
    drawConvs();
    go(location.hash.replace(/^#\/?/, "") || "home", false);
    loadMe();
    drawCalendar();
    loadBriefing(); // 관심 분야·이번 주 추천. 최신 뉴스는 내 소식 페이지를 열 때 불러온다 (go 참고)
    loadTelegram();
    const connected = await loadNotion();
    if (connected === false && !onboardSeen() && firstLoginNow) {
      $("onboard").hidden = false;
      $("onboardConnect").focus();
    }
    markOnboardSeen(); // 처음 한 번만: 연결했든 안 했든 다음부터는 띄우지 않는다
  }

  try {
    const cfg = await (await fetch("/web/config")).json();
    if (!cfg.supabase_url) throw new Error(cfg.detail || "서버 설정이 없어요");
    sb = supabase.createClient(cfg.supabase_url, cfg.supabase_anon_key);
  } catch (err) {
    $("loading").textContent = "로그인 설정을 불러오지 못했어요: " + err.message;
    return;
  }

  // 노션에서 돌아온 결과 (/notion/callback → /?notion=...&why=...)
  const params = new URLSearchParams(location.search);
  const notice = params.get("notion");
  const WHY = { expired: "연결 시간(10분)이 지났어요", invalid: "연결 요청이 올바르지 않아요", rejected: "노션이 연결을 거절했어요", server: "서버 오류가 났어요" };
  const NOTICE = { connected: "노션이 연결됐어요", cancelled: "노션 연결을 취소했어요",
                   error: "노션 연결에 실패했어요" + (WHY[params.get("why")] ? ": " + WHY[params.get("why")] : "") + ". 설정에서 다시 시도해 주세요" };
  if (notice) history.replaceState(null, "", location.pathname + "#/connect");

  session = (await sb.auth.getSession()).data.session;
  if (notice && NOTICE[notice]) {
    if (session) toast(NOTICE[notice]);
    else { // 다른 브라우저(예: 노션 앱)에서 돌아와 로그인이 없는 경우: 결과를 알리고 다시 로그인하게
      $("auth-notice").textContent = NOTICE[notice] + ". 계속하려면 로그인하세요.";
      $("auth-notice").hidden = false;
    }
  }
  await render(false);
  sb.auth.onAuthStateChange((event, s) => {
    const changed = (s && s.user.id) !== (session && session.user.id);
    session = s;
    if (changed) render(event === "SIGNED_IN");
  });
})();
