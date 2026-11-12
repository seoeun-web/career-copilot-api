// 커리어 코파일럿 홈페이지. 브라우저는 Supabase URL·anon 키(공개 키)만 알고,
// 나머지 비밀값(노션 토큰, Dify 키, 관리자 키)은 모두 서버에만 있다.
(async function () {
  const $ = (id) => document.getElementById(id);
  let sb, session = null, conversationId = "", mode = "login";

  function toast(text) {
    const t = document.createElement("div");
    t.className = "toast";
    t.setAttribute("role", "status");
    t.textContent = text;
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 3500);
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
    msg.className = "msg";
    const email = $("email").value.trim(), password = $("password").value;
    if (mode === "signup" && !$("agree").checked) {
      msg.className = "msg err";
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
          email, password,
          options: { data: { privacy_agreed: true }, emailRedirectTo: location.origin + "/" },
        });
        if (error) throw error;
        if (!data.session) {
          msg.className = "msg ok";
          msg.textContent = "확인 메일을 보냈어요. 메일의 링크를 누른 뒤 로그인하세요.";
        }
      }
    } catch (err) {
      msg.className = "msg err";
      msg.textContent = err.message === "Invalid login credentials" ? "이메일 또는 비밀번호가 맞지 않아요." : err.message;
    } finally {
      $("auth-submit").disabled = false;
    }
  };

  // ---------- 홈 ----------
  async function loadHome() {
    $("me-email").textContent = session.user.email;
    try {
      const me = await api("/me");
      $("me-created").textContent = fmt(me.created_at);
      $("me-agreed").textContent = me.privacy_agreed_at ? fmt(me.privacy_agreed_at) : "기록 없음";
    } catch (err) {
      $("me-created").textContent = "불러오지 못했어요";
    }
    loadNotion();
  }

  async function loadNotion() {
    const text = $("notion-text"), dot = $("notion-dot");
    try {
      const c = await api("/notion/connection");
      dot.classList.toggle("on", c.connected);
      text.textContent = c.connected ? `'${c.workspace_name || "워크스페이스"}' 연결됨 (${fmt(c.connected_at)})` : "연결 안 됨";
      $("notion-connect").hidden = c.connected;
      $("notion-disconnect").hidden = !c.connected;
      $("onboard").hidden = c.connected || laterChosen();
    } catch (err) {
      text.textContent = "연결 상태를 확인하지 못했어요: " + err.message;
      $("notion-connect").hidden = false;
    }
  }

  // 처음 들어온(노션 미연결) 사용자에게 연결 안내. "나중에"는 이 브라우저에서 사용자별로 기억한다.
  const laterKey = () => "notion-later:" + session.user.id;
  function laterChosen() {
    try { return localStorage.getItem(laterKey()) === "1"; } catch (e) { return false; }
  }
  $("onboard-later").onclick = () => {
    try { localStorage.setItem(laterKey(), "1"); } catch (e) { /* 저장 안 되면 이번 화면에서만 닫음 */ }
    $("onboard").hidden = true;
  };
  $("onboard-connect").onclick = () => $("notion-connect").onclick();

  $("notion-connect").onclick = async () => {
    const msg = $("notion-error");
    msg.hidden = true;
    $("notion-connect").disabled = $("onboard-connect").disabled = true;
    try {
      const { authorize_url } = await api("/notion/connect");
      location.href = authorize_url;
    } catch (err) {
      // 토스트는 금방 사라져 "눌러도 아무 일 없음"처럼 보이므로, 이유를 카드에 남긴다
      msg.textContent = "노션 화면을 열지 못했어요. " + (err.message.includes("설정") ?
        "서버의 노션 연결 설정이 아직 끝나지 않았어요 (운영자 확인 필요): " : "") + err.message;
      msg.hidden = false;
      msg.scrollIntoView({ block: "nearest", behavior: "smooth" });
      $("notion-connect").disabled = $("onboard-connect").disabled = false;
    }
  };
  $("notion-disconnect").onclick = async () => {
    if (!confirm("노션 연결을 해제할까요? 노션 쪽 권한까지 없애려면 노션 설정 → 연결에서도 해제하세요.")) return;
    try { await api("/notion/connection", { method: "DELETE" }); toast("노션 연결을 해제했어요"); } catch (err) { toast(err.message); }
    loadNotion();
  };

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

  // ---------- 대화 ----------
  function bubble(kind, text) {
    const b = document.createElement("div");
    b.className = "bubble " + kind;
    b.textContent = text;
    $("chat-log").appendChild(b);
    $("chat-log").scrollTop = $("chat-log").scrollHeight;
    return b;
  }
  function setExpanded(on) {
    $("chat").classList.toggle("expanded", on);
    document.body.classList.toggle("chat-open", on);
    $("chat-expand").setAttribute("aria-expanded", String(on));
    $("chat-expand").textContent = on ? "닫기" : "⤢ 크게 보기";
    $("chat-input").focus();
  }
  $("chat-expand").onclick = () => setExpanded(!$("chat").classList.contains("expanded"));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("chat").classList.contains("expanded")) setExpanded(false);
  });
  $("chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("chat-form").requestSubmit(); }
  });
  $("chat-form").onsubmit = async (e) => {
    e.preventDefault();
    const q = $("chat-input").value.trim();
    if (!q) return;
    $("chat-input").value = "";
    bubble("me", q);
    const wait = bubble("bot", "…");
    $("chat-send").disabled = true;
    try {
      const r = await api("/agent/chat", { method: "POST", body: JSON.stringify({ query: q, conversation_id: conversationId }) });
      conversationId = r.conversation_id || conversationId;
      wait.textContent = r.answer || "(빈 답변)";
    } catch (err) {
      wait.className = "bubble note";
      wait.textContent = err.message;
    } finally {
      $("chat-send").disabled = false;
    }
  };

  // ---------- 화면 전환 ----------
  function render() {
    $("loading").hidden = true;
    $("auth").hidden = !!session;
    $("home").hidden = !session;
    if (session) loadHome();
    else { setExpanded(false); conversationId = ""; $("chat-log").replaceChildren(); }
  }

  try {
    const cfg = await (await fetch("/web/config")).json();
    if (!cfg.supabase_url) throw new Error(cfg.detail || "서버 설정이 없어요");
    sb = supabase.createClient(cfg.supabase_url, cfg.supabase_anon_key);
  } catch (err) {
    $("loading").textContent = "로그인 설정을 불러오지 못했어요: " + err.message;
    return;
  }

  const notice = new URLSearchParams(location.search).get("notion");
  if (notice) {
    toast({ connected: "노션이 연결됐어요", cancelled: "노션 연결을 취소했어요", error: "노션 연결에 실패했어요. 다시 시도해 주세요" }[notice] || "");
    history.replaceState(null, "", location.pathname);
  }

  session = (await sb.auth.getSession()).data.session;
  render();
  sb.auth.onAuthStateChange((_event, s) => {
    const changed = (s && s.user.id) !== (session && session.user.id);
    session = s;
    if (changed) render();
  });
})();
