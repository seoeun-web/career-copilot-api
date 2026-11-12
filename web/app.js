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

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      ...opts,
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + session.access_token, ...(opts.headers || {}) },
    });
    let body = null;
    try { body = await res.json(); } catch (e) { /* 본문 없음 */ }
    if (!res.ok) throw new Error((body && body.detail) || "요청 실패 (" + res.status + ")");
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
  const TITLES = { overview: "Overview", notion: "Notion Knowledge", news: "Personalized News", schedule: "Schedule", settings: "Settings" };
  function setNavOpen(open) {
    document.body.classList.toggle("nav-open", open);
    $("menuBtn").setAttribute("aria-expanded", String(open));
  }
  function setChatOpen(open) {
    $("chatPanel").hidden = !open;
    document.body.classList.toggle("chat-open", open);
    document.querySelector('.nav-item[data-nav="assistant"]').setAttribute("aria-expanded", String(open));
    if (!open) setWide(false);
    if (open) setTimeout(() => $("queryInput").focus(), 0);
  }
  function setWide(on) {
    $("chatPanel").classList.toggle("wide", on);
    $("wideChatBtn").setAttribute("aria-pressed", String(on));
    $("wideChatBtn").textContent = on ? "⤡ 작게 보기" : "⤢ 크게 보기";
  }
  function go(name, push) {
    if (name === "assistant") { setChatOpen(true); setNavOpen(false); return; }
    if (!TITLES[name]) name = "overview";
    const view = ["notion", "news", "schedule"].includes(name) ? "soon" : name;
    document.querySelectorAll("[data-view]").forEach((v) => { v.hidden = v.dataset.view !== view; });
    document.querySelectorAll(".nav-item[data-nav]").forEach((n) => {
      if (n.dataset.nav === name) n.setAttribute("aria-current", "page"); else n.removeAttribute("aria-current");
    });
    $("soonTitle").textContent = TITLES[name];
    $("crumbTitle").textContent = TITLES[name];
    document.title = TITLES[name] + " · Career Copilot";
    if (push !== false && location.hash !== "#/" + name) history.pushState(null, "", "#/" + name);
    setNavOpen(false);
    window.scrollTo(0, 0);
  }
  document.addEventListener("click", (e) => {
    const n = e.target.closest("[data-nav]");
    if (n && !$("app").hidden) go(n.dataset.nav);
  });
  window.addEventListener("popstate", () => go(location.hash.replace(/^#\/?/, ""), false));
  $("menuBtn").onclick = () => setNavOpen(!document.body.classList.contains("nav-open"));
  $("scrim").onclick = () => setNavOpen(false);
  $("closeChatBtn").onclick = () => setChatOpen(false);
  $("wideChatBtn").onclick = () => setWide(!$("chatPanel").classList.contains("wide"));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!$("onboard").hidden) return closeOnboard();
      if ($("chatPanel").classList.contains("wide")) return setWide(false);
      setNavOpen(false); setChatOpen(false);
    }
    if (e.key === "/" && !$("app").hidden && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) {
      e.preventDefault(); $("quickAskInput").focus();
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
    $("ovTitle").textContent = h < 5 ? "늦은 밤이에요" : h < 11 ? "좋은 아침이에요" : h < 17 ? "좋은 오후예요" : "좋은 저녁이에요";
    $("todayLabel").textContent = new Date().toLocaleDateString("ko-KR", { dateStyle: "full" });
  }

  // ---------- 설정: 계정 ----------
  async function loadMe() {
    $("meEmail").textContent = session.user.email;
    try {
      const me = await api("/me");
      $("meCreated").textContent = fmt(me.created_at);
      $("meAgreed").textContent = me.privacy_agreed_at ? fmt(me.privacy_agreed_at) : "기록 없음";
    } catch (err) {
      $("meCreated").textContent = "불러오지 못했어요";
    }
  }
  $("logout").onclick = () => sb.auth.signOut();
  $("withdraw").onclick = async () => {
    const typed = prompt(`탈퇴하면 모든 정보가 지워지고 되돌릴 수 없어요.\n확인을 위해 이메일(${session.user.email})을 입력하세요.`);
    if (typed === null) return;
    if (typed.trim() !== session.user.email) { toast("이메일이 맞지 않아 탈퇴하지 않았어요"); return; }
    try {
      await api("/me", { method: "DELETE" });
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
      $("statusDot").className = "dot" + (c.connected ? " ok" : "");
      $("statusText").textContent = c.connected ? "노션 연결됨" : "노션 연결 안 됨";
      $("ovNotionT").textContent = c.connected ? label : "노션이 아직 연결되지 않았어요";
      $("ovNotionD").textContent = c.connected ? "에이전트가 이 워크스페이스에서 허용된 페이지에 정리해요."
        : "설정에서 노션을 연결하면 에이전트가 내 노션에 일정과 노트를 정리해요.";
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
    loadNotion();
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
    const b = turn("assistant", "생각하는 중…");
    b.classList.add("thinking-text");
    $("sendBtn").disabled = true;
    try {
      const r = await api("/agent/chat", { method: "POST", body: JSON.stringify({ query: q, conversation_id: conversationId }) });
      conversationId = r.conversation_id || conversationId;
      $("setConv").textContent = conversationId ? "진행 중" : "없음";
      b.classList.remove("thinking-text");
      b.textContent = r.answer || "(빈 답변)";
    } catch (err) {
      b.className = "bubble error";
      b.textContent = err.message;
    } finally {
      $("sendBtn").disabled = false;
      $("chatScroll").scrollTop = $("chatScroll").scrollHeight;
    }
  }
  function resetChat() { conversationId = ""; $("chatLog").replaceChildren(); $("setConv").textContent = "없음"; }
  $("newChatBtn").onclick = resetChat;
  $("resetConv").onclick = () => { resetChat(); toast("새 대화를 시작해요"); };
  $("composer").onsubmit = (e) => { e.preventDefault(); const q = $("queryInput").value; $("queryInput").value = ""; ask(q); };
  $("queryInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("composer").requestSubmit(); }
  });
  $("quickAsk").onsubmit = (e) => { e.preventDefault(); const q = $("quickAskInput").value; $("quickAskInput").value = ""; ask(q); };

  // ---------- 화면 전환 ----------
  async function render(firstLoginNow) {
    $("loading").hidden = true;
    $("auth").hidden = !!session;
    $("app").hidden = !session;
    if (!session) { setChatOpen(false); closeOnboard(); resetChat(); return; }
    greet();
    go(location.hash.replace(/^#\/?/, "") || "overview", false);
    loadMe();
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
  if (notice) history.replaceState(null, "", location.pathname + "#/settings");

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
