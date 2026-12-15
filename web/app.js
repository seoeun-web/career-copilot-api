// Career Copilot 홈페이지. 브라우저는 Supabase URL·anon 키(공개 키)만 알고,
// 나머지 비밀값(노션 토큰, Dify 키, 관리자 키)은 모두 서버에만 있다.
(async function () {
  const $ = (id) => document.getElementById(id);
  let sb, session = null, conversationId = "", mode = "login", notionConnected = null;
  let recovering = false;  // 비밀번호 재설정 메일 링크로 돌아옴: 로그인돼 있어도 새 비밀번호를 받을 때까지 앱을 열지 않는다
  let resetNotice = false; // Dify가 실패한 대화를 버렸다: 다음 메시지를 새 대화로 보낼 때 한 번 알린다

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
    if (res.status === 401 && session) await sessionExpired();
    if (!res.ok) {
      const err = new Error(errText(body && body.detail) || "요청 실패 (" + res.status + ")");
      err.status = res.status;
      throw err;
    }
    return body;
  }
  // 서버에서 세션이 끊김(만료·다른 곳에서 로그아웃): 이 브라우저만 로그아웃 → onAuthStateChange가 로그인 화면으로
  async function sessionExpired() {
    $("auth-notice").textContent = "로그인이 만료됐어요. 다시 로그인하세요.";
    $("auth-notice").hidden = false;
    await sb.auth.signOut({ scope: "local" });
  }
  const fmt = (iso) => (iso ? new Date(iso).toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" }) : "—");

  // ---------- 로그인·회원가입 ----------
  // mode: login · signup · forgot(재설정 메일 받기) · newpw(메일 링크로 돌아와 새 비밀번호)
  function setMode(m) {
    mode = m;
    const usesPw = m !== "forgot";
    $("tab-login").setAttribute("aria-selected", String(m === "login"));
    $("tab-signup").setAttribute("aria-selected", String(m === "signup"));
    $("auth-tabs").hidden = m === "forgot" || m === "newpw";
    $("email-row").hidden = m === "newpw";
    $("email").required = m !== "newpw";
    $("password-row").hidden = !usesPw;
    $("password").required = usesPw;
    $("password-label").textContent = m === "newpw" ? "새 비밀번호" : "비밀번호";
    $("password2-row").hidden = m !== "newpw";
    $("password2").required = m === "newpw";
    $("agree-row").hidden = m !== "signup";
    $("auth-submit").textContent = { login: "로그인", signup: "가입하기", forgot: "재설정 메일 받기", newpw: "비밀번호 바꾸기" }[m];
    $("password").autocomplete = m === "login" ? "current-password" : "new-password";
    $("auth-hint").hidden = m !== "forgot" && m !== "newpw";
    $("auth-hint").textContent = m === "forgot" ? "가입한 이메일을 적으면 비밀번호를 다시 정하는 링크를 보내 드려요."
      : "새로 쓸 비밀번호를 두 번 입력하세요.";
    $("forgotBtn").hidden = m !== "login";
    $("backToLogin").hidden = m !== "forgot";
    $("auth-msg").textContent = "";
  }
  $("tab-login").onclick = () => setMode("login");
  $("tab-signup").onclick = () => setMode("signup");
  $("forgotBtn").onclick = () => { setMode("forgot"); $("email").focus(); };
  $("backToLogin").onclick = () => setMode("login");
  $("resendBtn").onclick = () => {
    $("auth-notice").hidden = $("resendBtn").hidden = true;
    setMode("forgot");
    $("email").focus();
  };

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
      if (mode === "forgot") {
        const { error } = await sb.auth.resetPasswordForEmail(email, { redirectTo: location.origin + "/" });
        // 가입 여부가 드러나지 않게 결과와 상관없이 같은 문구 (요청이 너무 잦은 경우만 따로 알림)
        if (error && error.status === 429) throw new Error("요청이 많아요. 잠시 후 다시 시도해 주세요.");
        msg.className = "form-msg ok";
        msg.textContent = "가입된 주소라면 재설정 메일을 보냈어요. 메일의 링크를 눌러 새 비밀번호를 정하세요.";
        return;
      }
      if (mode === "newpw") {
        const min = $("password").minLength; // 가입과 같은 규칙 (input minlength)
        if (password.length < min) throw new Error(`비밀번호는 ${min}자 이상이어야 해요.`);
        if (password !== $("password2").value) throw new Error("두 비밀번호가 같지 않아요.");
        const { error } = await sb.auth.updateUser({ password });
        if (error) throw error;
        recovering = false;
        $("password").value = $("password2").value = "";
        setMode("login");
        toast("비밀번호를 바꿨어요");
        await render(false);
        return;
      }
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
  // 사용자가 메뉴·뒤로 가기로 옮길 때만 부드럽게 (motion.js의 View Transition). 전환은 한 프레임 늦게 DOM을 바꾸므로,
  // 코드에서 부르는 go()는 바로 바꾼다 (예: openConv는 go("home") 직후 대화를 채운다).
  function goSmooth(name, push) {
    if (window.Copa && name !== "assistant") Copa.transition(() => go(name, push)); else go(name, push);
  }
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
    document.title = TITLES[name] + " · C.C";
    if (push !== false && location.hash !== "#/" + name) history.pushState(null, "", "#/" + name);
    window.scrollTo(0, 0);
  }
  document.addEventListener("click", (e) => {
    const n = e.target.closest("[data-nav]");
    if (n && n.hasAttribute("data-new-chat") && isHome()) resetChat();
    if (n && !$("app").hidden) goSmooth(n.dataset.nav);
  });
  window.addEventListener("popstate", () => goSmooth(location.hash.replace(/^#\/?/, ""), false));
  // 입력창에 글을 쓰는 동안 고양이가 살짝 다가온다 (보내는 중엔 그대로)
  $("queryInput").addEventListener("input", () => {
    if (window.Copa && !$("sendBtn").disabled) Copa.setStatus($("queryInput").value.trim() ? "listening" : "idle");
  });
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

  // ---------- 내 소식: 관심 키워드(1~4개, 동의어는 저장할 때 서버가 채움) → 최신 뉴스(네이버). 주간 브리핑(이번 주 추천)은 화면에서 뺐음 (서버 /home/briefing은 남김) ----------
  // 화면에는 분야가 없다: 키워드는 브리핑 분야 하나(fields 첫 줄, 지금은 AI·개발)의 관심 항목으로 저장된다.
  let newsKw = "", newsShown = "", newsLoaded = false; // newsKw: 요청한 검색어("" = 서버 기본), newsShown: 실제로 보여 준 검색어
  let fid = null, mine = null; // fid: 키워드를 저장하는 분야, mine: 내 관심 행 {items, synonyms, synonyms_auto} 또는 null
  const MAX_ITEMS = 4;
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const button = (text, label, onclick, cls = "btn sm") => {
    const b = el("button", cls, text); b.type = "button"; b.onclick = onclick;
    if (label) b.setAttribute("aria-label", label);
    return b;
  };
  const squash = (t) => (t || "").trim().replace(/\s+/g, " ");
  const msgLi = (t) => Object.assign(document.createElement("li"), { className: "news-empty", textContent: t });
  const activeItems = () => (mine ? mine.items : []);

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
      loadPapers(r.keyword);
      $("newsMeta").textContent = `'${r.keyword}' · 최근 7일`;
      if (r.notice) toast(r.notice);
      list.replaceChildren(...(r.items.length ? newsItems(r.items, false)
        : [msgLi(r.reason || "최근 7일 동안 맞는 기사가 없어요. 다른 키워드로 찾아보세요.")]));
    } catch (err) {
      list.replaceChildren(msgLi("뉴스를 불러오지 못했어요: " + err.message));
    }
  }
  // 논문·자료: 뉴스와 같은 키워드의 최근 5년 논문 (OpenAlex). '다른 뉴스'로 넘길 때는 다시 부르지 않는다
  let papersShown = null;
  async function loadPapers(kw) {
    if (kw === papersShown) return;
    papersShown = kw;
    const list = $("paperList");
    $("paperMeta").textContent = `'${kw}' · 최근 5년 · OpenAlex`;
    list.replaceChildren(msgLi("불러오는 중…"));
    let r;
    try { r = await api("/home/papers?" + new URLSearchParams({ keyword: kw })); }
    catch (err) { papersShown = null; return list.replaceChildren(msgLi("논문을 불러오지 못했어요: " + err.message)); }
    if (kw !== papersShown) return; // 그사이 다른 키워드를 눌렀으면 버린다
    list.replaceChildren(...(r.items.length ? r.items.map((n) => {
      const li = el("li"), a = el("a", null, n.title);
      a.target = "_blank"; a.rel = "noopener";
      if (/^https?:\/\//i.test(n.url || "")) a.href = n.url;
      const meta = el("div", "news-m", [n.venue, n.year].filter(Boolean).join(" · "));
      if (n.openalex_url && n.openalex_url !== n.url && /^https:\/\/openalex\.org\//.test(n.openalex_url)) {
        // 논문 사이트가 막히거나 느릴 때도 들어갈 수 있게 (OpenAlex 상세에 다른 출처 링크가 모여 있다)
        const alt = Object.assign(el("a", "alt-link", "OpenAlex 상세"), { href: n.openalex_url, target: "_blank", rel: "noopener" });
        alt.setAttribute("aria-label", `'${n.title}' OpenAlex 상세 페이지`);
        meta.append(meta.textContent ? " · " : "", alt);
      }
      li.append(a, meta);
      if (n.summary) li.append(el("div", "news-s", n.summary));
      return li;
    }) : [msgLi(r.reason || "관련 논문을 찾지 못했어요.")]));
  }
  // 최신 뉴스는 관심 키워드로 찾는다 (기본: 첫 키워드 — /home/news가 같은 순서로 고름)
  function drawInterests(active) {
    const box = $("interestChips"), items = activeItems();
    if (!items.length) { box.textContent = "관심 키워드를 추가하면 그 키워드의 최신 뉴스를 보여 드려요."; return; }
    box.replaceChildren(...items.map((k) => {
      const chip = el("span", "ichip" + (k === active ? " on" : ""));
      const name = button(k, null, () => loadNews(k), "name");
      name.setAttribute("aria-pressed", String(k === active));
      chip.append(name, button("×", `${k} 키워드 삭제`, () => removeKeyword(k), "x"));
      return chip;
    }));
  }
  $("newsMore").onclick = () => loadNews(newsKw);

  // 키워드는 최신 뉴스의 칩으로 보여 주고 칩의 ×로 지운다 (비슷한 말은 서버가 저장만 하고 화면에는 안 보임)
  function drawKeywords() {
    const full = activeItems().length >= MAX_ITEMS;
    $("kwInput").disabled = $("kwAdd").disabled = full || !fid;
    $("kwInput").placeholder = full ? `관심 키워드는 ${MAX_ITEMS}개까지예요` : "관심 키워드를 적어 주세요 (예: 신입 개발자 채용)";
    drawInterests(newsShown);
  }
  async function saveKeywords(items) {
    const syn = Object.fromEntries(items.filter((k) => ((mine || {}).synonyms || {})[k]).map((k) => [k, mine.synonyms[k]]));
    const rows = items.length
      ? (await api("/home/briefing/interests/" + encodeURIComponent(fid), { method: "PUT", body: JSON.stringify({ items, synonyms: syn }) })).items
      : (await api("/home/briefing/interests/" + encodeURIComponent(fid), { method: "DELETE" })).items;
    mine = rows.find((m) => m.field_id === fid) || null;
    drawKeywords();
  }
  async function addKeyword(kw) {
    const msg = $("briefMsg"), items = activeItems();
    msg.className = "form-msg err";
    if (!kw) return false;
    if (items.includes(kw)) { msg.textContent = "이미 있는 키워드예요."; return false; }
    if (items.length >= MAX_ITEMS) { msg.textContent = `관심 키워드는 ${MAX_ITEMS}개까지예요. 칩의 ×로 하나를 지운 뒤 추가해 주세요.`; return false; }
    msg.className = "form-msg";
    msg.textContent = "저장하는 중이에요…";
    $("kwAdd").disabled = true;
    try {
      await saveKeywords([...items, kw]);
    } catch (err) {
      msg.className = "form-msg err";
      msg.textContent = "저장하지 못했어요: " + err.message;
      $("kwAdd").disabled = false;
      return false;
    }
    msg.textContent = "";
    toast(`'${kw}'를 저장했어요`);
    loadNews(kw);
    drawSuggest();
    return true;
  }
  $("kwForm").onsubmit = async (e) => {
    e.preventDefault();
    if (await addKeyword(squash($("kwInput").value))) {
      $("kwInput").value = "";
      if (!$("kwInput").disabled) $("kwInput").focus();
    }
  };
  // 노션 기록에서 추천: 진로와 관련된 검색 키워드 (서버가 노션을 읽어 Dify로 만듦, 하루 캐시). 누르면 관심 키워드로 저장
  let suggested = [];
  function drawSuggest() {
    const box = $("kwSuggest"), items = activeItems(), list = suggested.filter((w) => !items.includes(w));
    box.hidden = !list.length;
    box.replaceChildren(el("span", "home-sub", "노션 기록에서 추천"), ...list.map((w) => {
      const chip = el("span", "ichip");
      chip.append(button("+ " + w, `추천 키워드 '${w}' 추가`, () => addKeyword(w), "name"));
      return chip;
    }));
  }
  async function loadSuggest() {
    try { suggested = (await api("/home/briefing/suggest")).items || []; } catch (err) { suggested = []; }
    drawSuggest();
  }
  async function removeKeyword(k) {
    try { await saveKeywords(activeItems().filter((x) => x !== k)); }
    catch (err) { toast("지우지 못했어요: " + err.message); return; }
    if (newsShown === k || !activeItems().length) loadNews("");
    drawSuggest();
    $("kwInput").focus();
  }
  async function loadBriefing() {
    const msg = $("briefMsg");
    msg.textContent = "";
    try {
      const [fields, rows] = await Promise.all([api("/home/briefing/fields"), api("/home/briefing/interests")].map((x) => x.then((r) => r.items)));
      mine = rows[0] || null; // 예전 화면에서 분야를 여러 개 저장했어도 첫 분야만 보여 준다
      fid = mine ? mine.field_id : (fields[0] || {}).id || null;
    } catch (err) {
      fid = mine = null;
      msg.className = "form-msg err";
      msg.textContent = "관심 키워드를 불러오지 못했어요: " + err.message;
    }
    drawKeywords();
    loadSuggest(); // 노션을 읽고 Dify를 불러 몇 초 걸린다: 키워드·뉴스를 먼저 보여 주고 나중에 채운다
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
  $("logout").onclick = () => sb.auth.signOut(); // 최근 대화는 남겨 둔다 (지우는 건 탈퇴 때만)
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
      $("tgCustomRow").hidden = !s.linked;
      if (s.linked) { $("tgMorningOn").checked = s.morning_on; $("tgMorningTime").value = s.morning_time; if (s.report) fillReport(s.report); }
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

  // ---------- 텔레그램 리포트 꾸미기: 말로 요청하거나 직접 고르기 ----------
  const TG_SECTIONS = { weather: "날씨", todos: "할 일", reminders: "오늘 알림", exams: "시험 일정 변경", news: "관심 키워드 뉴스", briefing: "주간 브리핑 (Paperclip)" };
  let tgOrder = [], tgOn = new Set(), tgBriefingTouched = false, tgOffer = true;
  function renderSections() {
    const list = $("tgSections");
    list.replaceChildren(...tgOrder.map((k, i) => {
      const li = el("li", tgOn.has(k) ? null : "off");
      const lab = el("label", "check-inline"), box = el("input");
      box.type = "checkbox"; box.checked = tgOn.has(k);
      box.onchange = () => { box.checked ? tgOn.add(k) : tgOn.delete(k); if (k === "briefing") tgBriefingTouched = true; li.className = box.checked ? "" : "off"; };
      lab.append(box, " " + TG_SECTIONS[k]);
      const up = el("button", "tg-move", "↑"), down = el("button", "tg-move", "↓");
      up.type = down.type = "button";
      up.setAttribute("aria-label", TG_SECTIONS[k] + " 위로"); down.setAttribute("aria-label", TG_SECTIONS[k] + " 아래로");
      up.disabled = i === 0; down.disabled = i === tgOrder.length - 1;
      const move = (d) => { [tgOrder[i], tgOrder[i + d]] = [tgOrder[i + d], tgOrder[i]]; renderSections(); list.children[i + d].querySelector(d < 0 ? ".tg-move" : ".tg-move:last-child").focus(); };
      up.onclick = () => move(-1); down.onclick = () => move(1);
      li.append(lab, up, down);
      return li;
    }));
  }
  function fillReport(r) {
    tgOrder = [...r.sections, ...Object.keys(TG_SECTIONS).filter((k) => !r.sections.includes(k))];
    tgOn = new Set(r.sections); tgOffer = r.briefing_offer; tgBriefingTouched = false;
    renderSections();
    $("tgGreeting").value = r.greeting || "";
    $("tgTodoDays").value = String(r.todo_days);
    if (!$("tgTodoDays").value) { $("tgTodoDays").append(new Option(`${r.todo_days}일 안`, r.todo_days)); $("tgTodoDays").value = String(r.todo_days); }
    $("tgNewsCount").value = String(r.news_per_keyword);
    $("tgPlaylist").checked = r.playlist; $("tgSummary").checked = r.news_summary; $("tgLinks").checked = r.links; $("tgEmoji").checked = r.emoji;
    $("tgPrefix").value = r.reminder_prefix || "";
    if (r.request) $("tgAsk").placeholder = "지난 요청: " + r.request;
  }
  $("tgCustomSave").onclick = async () => {
    const body = {
      greeting: $("tgGreeting").value.trim(), sections: tgOrder.filter((k) => tgOn.has(k)),
      todo_days: Number($("tgTodoDays").value), news_per_keyword: Number($("tgNewsCount").value),
      playlist: $("tgPlaylist").checked, news_summary: $("tgSummary").checked, links: $("tgLinks").checked, emoji: $("tgEmoji").checked,
      reminder_prefix: $("tgPrefix").value.trim(), briefing_offer: tgBriefingTouched ? false : tgOffer,
    };
    try { fillReport(await api("/notify/report", { method: "PATCH", body: JSON.stringify(body) })); toast("리포트 설정을 저장했어요. 다음 리포트부터 적용돼요"); }
    catch (err) { toast("저장하지 못했어요: " + err.message); }
  };
  $("tgAskForm").onsubmit = async (e) => {
    e.preventDefault();
    const text = $("tgAsk").value.trim();
    if (text.length < 2) { toast("원하는 리포트를 2자 이상 적어 주세요"); return; }
    const btn = e.submitter || $("tgAskForm").querySelector("button");
    btn.disabled = true;
    try {
      const r = await api("/notify/report/request", { method: "POST", body: JSON.stringify({ text }) });
      fillReport(r.report);
      $("tgChanges").replaceChildren(...(r.changes.length ? r.changes : ["바꿀 점을 찾지 못했어요. 예: '뉴스는 빼 줘', '짧게', '할 일은 7일 안까지'"]).map((c) => el("li", null, c)));
      $("tgChanges").hidden = false;
      if (r.changes.length) { $("tgAsk").value = ""; toast("요청대로 바꿨어요"); }
    } catch (err) { toast("반영하지 못했어요: " + err.message); }
    finally { btn.disabled = false; }
  };
  $("tgTest").onclick = async () => {
    $("tgTest").disabled = true;
    try { await api("/notify/test", { method: "POST" }); toast("텔레그램으로 보냈어요. 저장한 설정 기준이에요"); }
    catch (err) { toast(err.message); }
    finally { setTimeout(() => { $("tgTest").disabled = false; }, 3000); }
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
  // 서버가 Dify 이벤트(Agent 앱·Chatflow 둘 다)를 한 가지 모양으로 바꿔 SSE로 보낸다:
  // delta(답 조각)·replace(답 통째로 교체)·thought(도구)·step(노드)·reasoning·file·paused·error·done
  // 끝까지 다 읽었으면 true, 이 브라우저·프록시가 스트리밍을 못 쓰면 false (부르는 쪽이 한 번에 받는 길로 간다).
  async function streamChat(q, onUpdate, signal) {
    const res = await fetch("/agent/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + session.access_token },
      body: JSON.stringify({ query: q, conversation_id: conversationId }),
      signal,
    });
    if (!res.ok) {
      let body = null;
      try { body = await res.json(); } catch (e) { /* 본문 없음 */ }
      if (res.status === 401 && session) await sessionExpired();
      const err = new Error(errText(body && body.detail) || "요청 실패 (" + res.status + ")");
      err.status = res.status; // 서버가 이유를 알려 준 실패: 다시 시도하지 않는다
      throw err;
    }
    if (!res.body) return false;
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buf += dec.decode(chunk.value, { stream: true });
      let cut;
      while ((cut = buf.indexOf("\n\n")) >= 0) { // 이벤트 한 건은 빈 줄까지
        const block = buf.slice(0, cut);
        buf = buf.slice(cut + 2);
        for (const raw of block.split("\n")) {
          const line = raw.replace(/\r$/, "");
          if (!line.startsWith("data:")) continue;
          let u = null;
          try { u = JSON.parse(line.slice(5)); } catch (e) { continue; } // 깨진 줄은 건너뛴다
          onUpdate(u);
        }
      }
    }
    return true;
  }

  async function ask(q) {
    q = (q || "").trim();
    if (!q) return;
    setChatOpen(true);
    turn("user", q);
    turns.push({ k: "user", t: q });
    if (resetNotice && !conversationId) {
      resetNotice = false;
      turn("notice", "이전 대화를 이어갈 수 없어 새 대화로 시작했어요");
    }
    const b = turn("assistant", "생각하는 중…");
    b.classList.add("thinking-text");
    if (window.Copa) Copa.setStatus("thinking");
    const steps = AgentSteps.create({ onStop: () => doStop(), onRetry: () => retry() });
    b.parentNode.insertBefore(steps.el, b);
    const confirmBox = document.createElement("div"); // 노션 쓰기 확인 카드들 (진행 패널과 답변 사이)
    b.parentNode.insertBefore(confirmBox, b);
    $("sendBtn").disabled = true;

    let answer = "", failed = null, got = false, userStopped = false;
    const files = [];
    const paint = () => { // 조각마다 마크다운을 다시 그리면 깜빡인다: 흐르는 동안은 글자만, 끝나고 한 번 그린다
      b.classList.remove("thinking-text");
      if (window.Copa) Copa.setStatus("responding");
      b.textContent = answer;
      $("chatScroll").scrollTop = $("chatScroll").scrollHeight;
    };
    const apply = (u) => {
      got = true;
      steps.feed(u); // thought·step·task·paused 는 드롭다운이 맡는다. 답 자체(delta 등)는 여기서 그대로 처리
      if (u.type === "delta") { answer += u.text || ""; paint(); }
      else if (u.type === "replace") { answer = u.text || ""; paint(); }
      else if (u.type === "file") { if (/^https?:\/\//i.test(u.url || "")) files.push(u.url); }
      else if (u.type === "confirm") renderConfirm(u, confirmBox);
      else if (u.type === "error") { failed = u; if (u.reset) resetConversation(); }
      else if (u.type === "done") {
        if (!answer) answer = u.answer || "";
        conversationId = u.conversation_id || conversationId;
      }
      // ping·reasoning 은 이 말풍선에 쓸 게 없다
    };

    function paintDone(text) {
      $("setConv").textContent = conversationId ? "진행 중" : "없음";
      b.className = "bubble md";
      b.replaceChildren(window.renderMarkdown ? renderMarkdown(text) : document.createTextNode(text));
      if (files.length && !b.parentNode.querySelector(".chat-files")) b.parentNode.appendChild(fileLinks(files));
    }

    let controller;
    function doStop() { // [정지]: 받는 중인 조각은 멈추고, Dify 쪽 생성도 멈추라고 알린다 (받은 답은 그대로 둔다)
      if (userStopped) return;
      userStopped = true;
      controller.abort();
      const tid = steps.taskId();
      if (tid) api("/agent/chat/stop", { method: "POST", body: JSON.stringify({ task_id: tid }) }).catch(() => {});
    }

    function retry() { // [다시 시도]: 같은 질문을 같은 대화로 다시 보낸다 (Dify는 끊긴 스트림을 이어줄 방법이 없다)
      if (steps.wroteNotion() && !confirm("노션에 이미 저장했을 수 있어요. 그래도 다시 보낼까요?")) return;
      answer = ""; failed = null; got = false;
      b.classList.add("thinking-text");
      b.textContent = "다시 시도하는 중…";
      steps.resume();
      run();
    }

    async function run() {
      let outcome = "done";
      try {
        controller = new AbortController();
        let streamed = false;
        try {
          streamed = await streamChat(q, apply, controller.signal);
        } catch (err) {
          if (err.name === "AbortError" && userStopped) { outcome = "stopped"; streamed = true; }
          else if (got || err.status) throw err; // 답이 시작됐거나 서버가 이유를 알려 준 실패는 그대로 알린다
          else streamed = false; // 연결 자체가 안 된 것: 한 번에 받는 길로 다시 해 본다
        }
        if (outcome !== "stopped" && !streamed && !got) {
          const r = await api("/agent/chat", { method: "POST", body: JSON.stringify({ query: q, conversation_id: conversationId }) });
          apply({ type: "done", answer: r.answer, conversation_id: r.conversation_id });
          (r.pending || []).forEach((p) => apply({ type: "confirm", ...p })); // 스트리밍이 안 될 때도 확인 카드는 보여준다
        }
        if (outcome !== "stopped" && failed && !answer) throw new Error(failed.message || "에이전트가 응답하지 못했어요");

        const text = answer || "(빈 답변)";
        paintDone(text);
        if (outcome === "stopped") { steps.stop(); toast("멈췄어요"); }
        else if (failed) { steps.error(); toast(failed.message || "답을 끝까지 받지 못했어요"); } // 받은 만큼은 보여 주고 이유만 알린다
        else steps.finish();

        // 연결이 끊겼을 때(catch 쪽)는 기록을 남기지 않으므로, [다시 시도] 뒤 성공해도 이 턴은 한 번만 쌓인다
        turns.push({ k: "assistant", t: text, agent: steps.snapshot() });
        remember();
        if (notionConnected && /저장/.test(text)) loadRecords(); // 에이전트가 일정을 저장했으면 캘린더에 바로
      } catch (err) {
        if (err.status === 409 || err.status === 502) resetConversation(); // 한 번에 받는 길에서 Dify가 실패
        if (err.name !== "AbortError" && got) { // 데이터가 좀 오다가 뚝 끊긴 것: 받은 만큼은 남기고 [다시 시도]를 보여준다
          paintDone(answer || "(빈 답변)");
          steps.disconnect();
        } else {
          b.className = "bubble error";
          b.textContent = err.message;
        }
      } finally {
        $("sendBtn").disabled = false;
        if (window.Copa) Copa.setStatus("idle");
        $("chatScroll").scrollTop = $("chatScroll").scrollHeight;
      }
    }
    await run();
  }

  // ---------- 노션 쓰기 확인 카드: 삭제·이동·덮어쓰기는 항상, 새로 만들기는 방금 웹 도구를 쓴 뒤에만 뜬다 ----------
  function fmtVal(v) {
    if (v == null) return "(없음)";
    if (typeof v === "object") return "start" in v ? (v.end ? `${v.start} ~ ${v.end}` : v.start) : JSON.stringify(v);
    return String(v);
  }
  function confirmLabel(u) {
    const p = u.preview || {};
    if (u.kind === "notion_create" || u.kind === "notion_note") return `'${p.page_title || p.title || ""}' 만들기`;
    if (u.kind === "notion_edit") {
      return { update_block: "블록 수정", delete_blocks: "블록 삭제", insert_blocks: "내용 넣기", add_row: "행 추가", update_row: "행 수정" }[u.action] || "노션 편집";
    }
    if (u.kind === "notion_move") return "이동";
    if (u.kind === "notion_schedule_save" || u.kind === "notion_schedule_edit") {
      const title = p.title || (p.current && p.current.title) || "";
      return title ? `일정 '${title}'` : "일정";
    }
    return u.kind;
  }
  // preview 모양은 app/notion_templates.py·app/exams.py의 preview_* 함수가 돌려주는 그대로다 (kind·action마다 다름)
  function confirmLines(u) {
    const p = u.preview || {}, lines = [];
    if (u.kind === "notion_create") {
      lines.push(`위치: ${p.target_title || ""}`);
      if (p.page_title) lines.push(`제목: ${p.page_title}`);
    } else if (u.kind === "notion_note") {
      lines.push(`위치: ${p.target_title || ""}`);
      if (p.content_preview) lines.push(`내용: ${p.content_preview}`);
    } else if (u.kind === "notion_edit") {
      if (u.action === "update_block") lines.push(`지금 내용: ${p.before || ""}`);
      else if (u.action === "delete_blocks") (p.blocks || []).forEach((b) => lines.push(`지울 내용: ${b.preview || ""}`));
      else if (u.action === "insert_blocks") {
        lines.push(`위치: ${p.target_title || ""} · ${p.after || ""} 바로 뒤`);
        if (p.content_preview) lines.push(`내용: ${p.content_preview}`);
      } else if (u.action === "add_row") Object.entries(p.values || {}).forEach(([k, v]) => lines.push(`${k}: ${fmtVal(v)}`));
      else if (u.action === "update_row") {
        Object.entries(p.after || {}).forEach(([k, v]) => lines.push(`${k}: ${fmtVal((p.before || {})[k])} → ${fmtVal(v)}`));
      }
    } else if (u.kind === "notion_move") {
      lines.push(`대상: ${p.target_title || ""}`);
      (p.pages || []).forEach((x) => lines.push(`페이지: ${x.title || ""}`));
      (p.blocks || []).forEach((x) => lines.push(`내용: ${x.preview || ""}`));
      if (p.after) lines.push(`넣을 자리: '${p.after}' 바로 뒤`);
    } else if (u.kind === "notion_schedule_save") {
      lines.push(`${p.title || ""} · ${fmtVal({ start: p.start, end: p.end })} · ${p.category || ""}`);
      if (p.memo) lines.push(`메모: ${p.memo}`);
    } else if (u.kind === "notion_schedule_edit") {
      const cur = p.current || {};
      if (p.action === "delete") lines.push(`삭제할 일정: ${cur.title || ""} (${fmtVal(cur.date)})`);
      else Object.entries(p.changes || {}).forEach(([k, v]) => lines.push(`${k}: ${fmtVal(cur[k])} → ${fmtVal(v)}`));
    }
    return lines;
  }
  function renderConfirm(u, box) {
    const card = document.createElement("div");
    card.className = "confirm-card";
    const head = document.createElement("p");
    head.className = "confirm-head";
    head.textContent = confirmLabel(u);
    card.appendChild(head);
    const lines = confirmLines(u);
    if (lines.length) {
      const ul = document.createElement("ul");
      ul.className = "confirm-lines";
      lines.forEach((l) => { const li = document.createElement("li"); li.textContent = l; ul.appendChild(li); });
      card.appendChild(ul);
    }
    const row = document.createElement("div");
    row.className = "confirm-row";
    const okBtn = document.createElement("button");
    okBtn.type = "button"; okBtn.className = "btn sm primary"; okBtn.textContent = "실행";
    const noBtn = document.createElement("button");
    noBtn.type = "button"; noBtn.className = "btn sm ghost"; noBtn.textContent = "취소";
    row.append(okBtn, noBtn);
    card.appendChild(row);
    box.appendChild(card);

    async function act(approve) {
      okBtn.disabled = noBtn.disabled = true;
      try {
        const r = await api(`/notion/pending/${u.id}/${approve ? "approve" : "reject"}`, { method: "POST" });
        row.remove();
        const done = document.createElement("p");
        done.className = "confirm-done" + (approve && r.status === "failed" ? " err" : "");
        done.textContent = !approve ? "취소했어요"
          : r.status === "failed" ? `실행하지 못했어요: ${r.message || ""}` : "실행했어요";
        card.appendChild(done);
        if (approve && r.status === "done" && notionConnected) loadRecords(); // 일정·페이지가 바뀌었을 수 있으니 캘린더 새로고침
      } catch (err) {
        okBtn.disabled = noBtn.disabled = false;
        toast(err.message || "처리하지 못했어요");
      }
    }
    okBtn.onclick = () => act(true);
    noBtn.onclick = () => act(false);
  }

  // 에이전트가 만든 파일(message_file). 답변 마크다운은 img를 허용하지 않으므로 링크로만 건다
  function fileLinks(urls) {
    const box = document.createElement("p");
    box.className = "chat-files";
    urls.forEach((url, i) => {
      const a = document.createElement("a");
      a.href = url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = "첨부 " + (i + 1);
      box.appendChild(a);
    });
    return box;
  }
  function resetConversation() { // 화면의 말풍선은 두고, 다음 메시지부터 새 대화(새 conversation_id)로 보낸다
    if (!conversationId) return;
    if (turns.length) remember();
    conversationId = ""; turns = []; resetNotice = true;
    $("setConv").textContent = "없음";
  }
  function resetChat() { conversationId = ""; turns = []; $("chatLog").replaceChildren(); $("setConv").textContent = "없음"; drawConvs(); }

  // ---------- 최근 대화: 이 브라우저에만 사용자별로 (Dify 대화 목록 API는 게이트웨이가 막아 서버에서 못 가져옴). 로그아웃해도 남고, 탈퇴하면 지운다 ----------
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
      const x = document.createElement("button");
      x.type = "button"; x.className = "conv-x"; x.textContent = "×"; x.title = "이 대화 지우기";
      x.setAttribute("aria-label", `'${c.title}' 대화 지우기`);
      x.onclick = () => deleteConv(c.id);
      li.append(b, x);
      return li;
    }));
  }
  // 이 브라우저의 목록에서만 지운다 (Dify 서버의 대화 기록은 게이트웨이가 막아 지울 수 없음)
  function deleteConv(id) {
    const i = convs().findIndex((c) => c.id === id);
    try { localStorage.setItem(convKey(), JSON.stringify(convs().filter((c) => c.id !== id))); } catch (e) { return toast("지우지 못했어요"); }
    if (id === conversationId) resetChat(); else drawConvs();
    const rest = $("convList").querySelectorAll(".conv-x"); // 지운 자리의 다음 x로 포커스 (없으면 새 대화)
    (rest[Math.min(i, rest.length - 1)] || $("newChatBtn")).focus();
  }
  function openConv(c) {
    go("home");
    resetChat();
    conversationId = c.id; turns = c.turns.slice();
    $("setConv").textContent = "진행 중";
    turns.forEach((x) => {
      if (x.k === "user") return turn("user", x.t);
      const b = turn("assistant", "");
      if (x.agent && x.agent.updates && x.agent.updates.length) {
        b.parentNode.insertBefore(AgentSteps.restore(x.agent).el, b);
      }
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
    const showAuth = !session || recovering;
    $("auth").hidden = !showAuth;
    $("app").hidden = showAuth;
    if (showAuth) {
      if (recovering) setMode("newpw");
      setChatOpen(false); closeOnboard(); resetChat(); return;
    }
    greet();
    drawConvs();
    go(location.hash.replace(/^#\/?/, "") || "home", false);
    loadMe();
    drawCalendar();
    loadBriefing(); // 관심 키워드. 최신 뉴스는 내 소식 페이지를 열 때 불러온다 (go 참고)
    loadTelegram();
    const connected = await loadNotion();
    if (connected === false && !onboardSeen() && firstLoginNow) {
      $("onboard").hidden = false;
      $("onboardConnect").focus();
    }
    markOnboardSeen(); // 처음 한 번만: 연결했든 안 했든 다음부터는 띄우지 않는다
  }

  // 메일 링크로 돌아온 주소: 재설정(#…type=recovery)이나 링크 오류(#error_code=otp_expired 등).
  // supabase가 주소의 #부분을 읽고 지우기 전에 본다
  const authHash = new URLSearchParams(location.hash.slice(1));
  recovering = authHash.get("type") === "recovery";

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
  if (authHash.get("error_code") || authHash.get("error")) { // 만료됐거나 이미 쓴 링크
    history.replaceState(null, "", location.pathname + location.search);
    $("auth-notice").textContent = "링크가 만료됐어요. 다시 요청해 주세요";
    $("auth-notice").hidden = false;
    $("resendBtn").hidden = false;
  }
  if (notice && NOTICE[notice]) {
    if (session) toast(NOTICE[notice]);
    else { // 다른 브라우저(예: 노션 앱)에서 돌아와 로그인이 없는 경우: 결과를 알리고 다시 로그인하게
      $("auth-notice").textContent = NOTICE[notice] + ". 계속하려면 로그인하세요.";
      $("auth-notice").hidden = false;
    }
  }
  await render(false);
  sb.auth.onAuthStateChange((event, s) => {
    if (event === "PASSWORD_RECOVERY") { recovering = true; session = s; render(false); return; }
    const changed = (s && s.user.id) !== (session && session.user.id);
    session = s;
    if (changed) render(event === "SIGNED_IN");
  });
})();
