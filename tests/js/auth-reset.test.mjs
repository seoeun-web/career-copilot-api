// web/app.js 로그인 화면: 비밀번호 찾기·재설정과 기존 로그인·가입·노션 안내 (jsdom, 가짜 Supabase). 실행: cd tests/js && npm install && npm test
import { test, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const HTML = readFileSync(new URL("../../web/index.html", import.meta.url), "utf8").replace(/<script\b[\s\S]*?<\/script>/g, "");
const APP = readFileSync(new URL("../../web/app.js", import.meta.url), "utf8");
const ORIGIN = "https://cc.example";

const opened = [];
afterEach(() => { while (opened.length) opened.pop().close(); });

// 가짜 Supabase: 부른 함수를 calls에 남긴다. resetError로 비밀번호 찾기 결과를 바꿔 본다
async function boot(path = "/", { session = null, resetError = null } = {}) {
  const dom = new JSDOM(HTML, { url: ORIGIN + path, runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window;
  opened.push(w);
  const calls = [];
  const log = (...a) => calls.push(JSON.parse(JSON.stringify(a))); // jsdom 창의 객체를 node 객체로 (deepEqual이 프로토타입까지 본다)
  let listener = null;
  const auth = {
    getSession: async () => ({ data: { session } }),
    onAuthStateChange: (f) => { listener = f; return { data: { subscription: { unsubscribe() {} } } }; },
    signInWithPassword: async (a) => { log("signIn", a); return { error: null }; },
    signUp: async (a) => { log("signUp", a); return { data: { session: null }, error: null }; },
    resetPasswordForEmail: async (email, opts) => { log("reset", email, opts); return { data: {}, error: resetError }; },
    updateUser: async (a) => { log("update", a); return { data: {}, error: null }; },
    signOut: async () => ({ error: null }),
  };
  w.supabase = { createClient: () => ({ auth }) };
  w.fetch = async (url) => ({
    ok: true, status: 200,
    json: async () => (String(url).endsWith("/web/config") ? { supabase_url: "https://sb.example", supabase_anon_key: "anon" } : {}),
    text: async () => "{}",
  });
  w.matchMedia = w.matchMedia || (() => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  w.scrollTo = () => {};
  w.eval(APP);
  await until(() => w.document.getElementById("loading").hidden);
  return { w, $: (id) => w.document.getElementById(id), calls, fire: (ev, s) => listener(ev, s) };
}
async function until(ok, ms = 2000) {
  const end = Date.now() + ms;
  while (!ok()) {
    if (Date.now() > end) throw new Error("timeout");
    await new Promise((r) => setTimeout(r, 5));
  }
}
const flush = () => new Promise((r) => setTimeout(r, 20));
async function submit(t) {
  t.$("auth-form").dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await flush();
}

test("로그인·가입은 그대로: signInWithPassword, signUp(emailRedirectTo = origin/)", async () => {
  const t = await boot();
  assert.equal(t.$("auth").hidden, false);
  assert.equal(t.$("forgotBtn").hidden, false);
  t.$("email").value = "a@example.com"; t.$("password").value = "secret1";
  await submit(t);
  assert.deepEqual(t.calls[0], ["signIn", { email: "a@example.com", password: "secret1" }]);
  t.$("tab-signup").click();
  assert.equal(t.$("forgotBtn").hidden, true);
  t.$("agree").checked = true;
  await submit(t);
  assert.equal(t.calls[1][0], "signUp");
  assert.equal(t.calls[1][1].options.emailRedirectTo, ORIGIN + "/");
  assert.match(t.$("auth-msg").textContent, /확인 메일을 보냈어요/);
});

test("비밀번호 찾기: redirectTo = origin/, 가입 여부와 상관없이 같은 문구", async () => {
  const shown = [];
  for (const resetError of [null, { status: 400, message: "User not found" }]) {
    const t = await boot("/", { resetError });
    t.$("forgotBtn").click();
    assert.equal(t.$("password-row").hidden, true);
    assert.equal(t.$("password").required, false); // 숨긴 칸이 제출을 막지 않게
    assert.equal(t.$("auth-tabs").hidden, true);
    t.$("email").value = "who@example.com";
    await submit(t);
    assert.deepEqual(t.calls[0], ["reset", "who@example.com", { redirectTo: ORIGIN + "/" }]);
    shown.push(t.$("auth-msg").textContent);
  }
  assert.equal(shown[0], shown[1]);
  assert.match(shown[0], /가입된 주소라면 재설정 메일을 보냈어요/);
});

test("재설정 링크로 돌아오면(#type=recovery) 앱 대신 새 비밀번호 화면, 두 번 입력·가입 규칙 확인 뒤 updateUser", async () => {
  const session = { user: { id: "u1", email: "a@example.com" }, access_token: "x" };
  const t = await boot("/#access_token=x&refresh_token=y&type=recovery", { session });
  assert.equal(t.$("auth").hidden, false);
  assert.equal(t.$("app").hidden, true);
  assert.equal(t.$("password2-row").hidden, false);
  assert.equal(t.$("email-row").hidden, true);
  assert.equal(t.$("auth-submit").textContent, "비밀번호 바꾸기");

  t.$("password").value = "abc"; t.$("password2").value = "abc";
  await submit(t);
  assert.match(t.$("auth-msg").textContent, /6자 이상/);
  t.$("password").value = "abcdef1"; t.$("password2").value = "abcdef2";
  await submit(t);
  assert.match(t.$("auth-msg").textContent, /같지 않아요/);
  assert.equal(t.calls.length, 0);

  t.$("password2").value = "abcdef1";
  await submit(t);
  assert.deepEqual(t.calls[0], ["update", { password: "abcdef1" }]);
  await until(() => !t.$("app").hidden);
  assert.equal(t.$("auth").hidden, true);
});

test("PASSWORD_RECOVERY 이벤트로도 새 비밀번호 화면", async () => {
  const t = await boot();
  t.fire("PASSWORD_RECOVERY", { user: { id: "u1" } });
  await flush();
  assert.equal(t.$("app").hidden, true);
  assert.equal(t.$("auth-submit").textContent, "비밀번호 바꾸기");
});

test("만료·이미 쓴 링크(#error_code=otp_expired): 안내와 다시 요청 버튼, 주소의 오류는 지운다", async () => {
  const t = await boot("/#error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid+or+has+expired");
  assert.equal(t.$("auth-notice").textContent, "링크가 만료됐어요. 다시 요청해 주세요");
  assert.equal(t.$("resendBtn").hidden, false);
  assert.equal(t.w.location.hash, "");
  t.$("resendBtn").click();
  assert.equal(t.$("auth-submit").textContent, "재설정 메일 받기");
  assert.equal(t.$("auth-notice").hidden, true);
});

test("노션 연결 결과 안내(로그인 없이 돌아옴)는 그대로", async () => {
  const t = await boot("/?notion=connected");
  assert.match(t.$("auth-notice").textContent, /노션이 연결됐어요. 계속하려면 로그인하세요/);
  assert.equal(t.$("resendBtn").hidden, true);
});
