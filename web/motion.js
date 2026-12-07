/* C.C 모션: 고양이 마스코트(Copa)와 화면 전환.
   - 고양이: 두 가지 스프링. 누를 때·상태가 바뀔 때만 탄탄한 스프링(stiffness 260 / damping 20, Framer Motion 기본값),
     시선·호흡·빛은 부드러운 스프링(90 / 19, 거의 임계 감쇠라 튕기지 않음).
     상태: idle(은은한 민트 빛) → listening(입력 중, 살짝 커짐) → thinking(보낸 뒤, 통통 + 시안/바이올렛 맥동) → responding(답 쓰는 중, 안정된 빛) → idle
   - 화면 전환: View Transitions API로 이전 화면은 사라지고 새 화면이 6px 올라오며 나타남 (지원 안 하는 브라우저는 CSS 페이드).
   - prefers-reduced-motion 이면 모두 끔.
   사용: <span data-copa="hero|brand|head">이미지</span> 는 불러올 때 자동으로 붙는다. Copa.setStatus("thinking"), Copa.transition(fn) */
(function () {
  "use strict";
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  const SNAP = [260, 20], SOFT = [90, 19];
  function spring(v, kc) { return { x: v, v: 0, to: v, k: kc[0], c: kc[1] }; }
  function step(s, dt) { const a = -s.k * (s.x - s.to) - s.c * s.v; s.v += a * dt; s.x += s.v * dt; }
  const STATUS = {
    idle:       { scale: 1,    glow: 0.3,  pulse: 0, bob: 0 },
    listening:  { scale: 1.03, glow: 0.45, pulse: 0, bob: 0 },
    thinking:   { scale: 1.04, glow: 0.25, pulse: 1, bob: 1 },
    responding: { scale: 1,    glow: 0.6,  pulse: 0, bob: 0 },
  };
  // 쓰임새별 기본값: hero(홈 가운데, 커서를 봄), brand(이름 옆, 숨만 쉼), head(채팅 머리, 빛만)
  const KINDS = {
    hero:  { tilt: true,  amp: 3.5, glow: true },
    brand: { tilt: true,  amp: 0.8, glow: false },
    head:  { tilt: false, amp: 1,   glow: true },
  };
  const BREATH = (2 * Math.PI) / 4.6; // 4.6초에 한 번 숨
  let status = "idle";
  const stages = new Set();
  let mx = -1e4, my = -1e4, lastMove = 0, raf = 0, last = 0;

  function mount(host, opts) {
    if (!host || host.querySelector(".copa")) return;
    opts = Object.assign({}, KINDS[host.dataset.copa] || KINDS.hero, opts || {});
    const wrap = document.createElement("span"); wrap.className = "copa"; wrap.setAttribute("aria-hidden", "true");
    const glow = document.createElement("span"); glow.className = "copa-glow";
    const pulse = document.createElement("span"); pulse.className = "copa-pulse";
    const body = document.createElement("span"); body.className = "copa-body";
    while (host.firstChild) body.appendChild(host.firstChild);
    if (opts.glow) wrap.append(glow, pulse, body); else wrap.append(body);
    host.appendChild(wrap);
    const st = { wrap, glow, pulse, body, tilt: opts.tilt, amp: opts.amp, phase: Math.random() * 6,
      sc: spring(STATUS[status].scale, SNAP), press: spring(1, SNAP),
      rx: spring(0, SOFT), ry: spring(0, SOFT), y: spring(0, SOFT), gl: spring(0, SOFT), pl: spring(0, SOFT) };
    body.addEventListener("pointerdown", () => { st.press.to = 0.93; });
    const up = () => { if (st.press.to !== 1) { st.press.to = 1; st.press.v += 1.2; } };
    body.addEventListener("pointerup", up); body.addEventListener("pointerleave", up); body.addEventListener("pointercancel", up);
    stages.add(st); st.sc.to = STATUS[status].scale; kick();
  }
  function setStatus(next) {
    if (!STATUS[next] || next === status) return;
    status = next;
    stages.forEach((st) => { st.sc.to = STATUS[status].scale; });
    kick();
  }
  function kick() { if (!raf) { last = performance.now(); raf = requestAnimationFrame(frame); } }
  function frame(now) {
    raf = 0;
    const dt = Math.min((now - last) / 1000, 1 / 20); last = now;
    const t = now / 1000, S = STATUS[status], still = now - lastMove > 4000;
    stages.forEach((st) => {
      if (!st.wrap.isConnected) { stages.delete(st); return; }
      if (reduce.matches) { st.body.style.transform = ""; st.glow.style.opacity = S.glow; st.pulse.style.opacity = 0; return; }
      if (!st.wrap.getClientRects().length) return; // 숨겨진 화면: 계산하지 않음
      let tx = 0, ty = 0;
      if (st.tilt) {
        const r = st.wrap.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
        const reach = Math.max(r.width * 3, 260), dx = (mx - cx) / reach, dy = (my - cy) / reach;
        if (!still && Math.hypot(dx, dy) < 1.4) {
          // 커서 쪽으로 고개: 좌우 최대 7°, 위아래 5°
          ty = Math.max(-1, Math.min(1, dx)) * 7; tx = Math.max(-1, Math.min(1, -dy)) * 5;
        } else {
          // 마우스가 4초 넘게 멈추면 천천히 두리번 (몇 도 안쪽, 주기가 겹치지 않게 섞음)
          ty = 3 * Math.sin(t * 0.31 + st.phase) + 1.5 * Math.sin(t * 0.73 + st.phase * 2);
          tx = 1.5 * Math.sin(t * 0.47 + st.phase);
        }
      }
      st.ry.to = ty; st.rx.to = tx;
      const breath = Math.sin(t * BREATH + st.phase);
      st.y.to = breath * st.amp + (S.bob ? -Math.abs(Math.sin(t * 3.2)) * st.amp * 0.7 : 0);
      st.gl.to = S.glow + breath * 0.05;
      st.pl.to = S.pulse ? 0.35 + (Math.sin(t * 2.4) * 0.5 + 0.5) * 0.45 : 0;
      for (let left = dt; left > 0; left -= 1 / 120) {
        const h = Math.min(left, 1 / 120);
        step(st.sc, h); step(st.press, h); step(st.rx, h); step(st.ry, h); step(st.y, h); step(st.gl, h); step(st.pl, h);
      }
      const scale = st.sc.x * st.press.x * (1 + breath * 0.008);
      st.body.style.transform = "translateY(" + st.y.x.toFixed(2) + "px) rotateX(" + st.rx.x.toFixed(2) + "deg) rotateY(" +
        st.ry.x.toFixed(2) + "deg) rotateZ(" + (st.ry.x * 0.12).toFixed(2) + "deg) scale(" + scale.toFixed(4) + ")";
      st.glow.style.opacity = Math.max(0, st.gl.x).toFixed(3);
      st.pulse.style.opacity = Math.max(0, st.pl.x).toFixed(3);
      st.pulse.style.transform = "rotate(" + (t * 24 % 360).toFixed(1) + "deg) scale(" + (1 + st.pl.x * 0.08).toFixed(3) + ")";
    });
    if (stages.size && !document.hidden) raf = requestAnimationFrame(frame);
  }
  addEventListener("pointermove", (e) => { mx = e.clientX; my = e.clientY; lastMove = performance.now(); }, { passive: true });
  document.addEventListener("pointerleave", () => { mx = my = -1e4; });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) kick(); });

  // 화면 전환: fn 안에서 DOM을 바꾸면 이전 화면이 사라지고 새 화면이 부드럽게 나타난다
  let busy = false;
  function transition(fn) {
    if (!document.startViewTransition || reduce.matches || busy || document.visibilityState !== "visible") { fn(); return; }
    busy = true;
    try {
      const vt = document.startViewTransition(fn);
      vt.finished.finally(() => { busy = false; });
    } catch (e) { busy = false; fn(); }
  }

  function mountAll() { document.querySelectorAll("[data-copa]").forEach((el) => mount(el)); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mountAll); else mountAll();

  window.Copa = { mount, mountAll, setStatus, transition, get status() { return status; } };
})();
