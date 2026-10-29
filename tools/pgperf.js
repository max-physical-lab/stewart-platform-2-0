// Playground performance probe: a browser snippet, not part of any page (docs/playground-perf.md).
// Paste it into the page's console (or the Browser pane's javascript_tool) on /control.html with a mode
// running; it installs `window.pgperf` and returns 'installed'. Then
//   await pgperf({ seconds: 5 })            -> one JSON report (also left in window.__pgres)
//   (pgperf({ seconds: 8 }).then((r) => (window.__pgres = r)), 'started')   // without waiting
// Reload the page between a "before" and an "after": the hooks wrap prototypes and stay installed.
// Measured over `seconds` (after `warm` s of nothing counted):
//   raf     requestAnimationFrame gaps of a probe-owned loop: fps, p50/p90/p99/max ms, frames over 25 ms
//   cb      the page's own animation-frame callbacks: runs/s, JS ms per run (p50/p90/max)
//   gl      draw calls/s and triangles/s (drawElements/drawArrays + instanced, by mode), renders/s (animation
//           frames that drew anything), framebuffer binds/s; byPass: draws and triangles by framebuffer:viewport
//           (the shadow map, the MSAA scene target, the AO target, the canvas) per render
//   c2d     2D-canvas draw calls/s and redraw frames/s by canvas (the charts, the camera window)
//   ws      a second socket to /ws (same frames the page gets): frames/s, bytes/frame, bytes/s, and the top-level
//           keys of the last frame by JSON size (the page's own socket is not reachable from outside)
//   dom     mutations/s (text, attributes, nodes) under <body>
//   mem     JS heap (MB); long tasks (count, max ms); canvases/viewport/DPR inventory
(() => {
  if (window.pgperf) return 'already installed';
  const sorted = (xs) => [...xs].sort((a, b) => a - b);
  const pct = (xs, p) => { const s = sorted(xs); return s.length ? +s[Math.min(s.length - 1, Math.floor(p * s.length))].toFixed(2) : null; };
  const st = { on: false, timed: false, frameNo: 0, inCb: false, gl: null, c2d: null, mut: 0, cb: [], longs: [] };
  const fresh = () => ({ calls: 0, tris: 0, byPass: {}, frames: new Set(), binds: 0, off: 0 });

  // ---- WebGL: wrap the draw entry points of both context types ----
  const ids = new WeakMap();
  let nid = 0;
  const idOf = (o) => (o ? ids.get(o) ?? (ids.set(o, ++nid), nid) : 0);
  // GPU time (EXT_disjoint_timer_query_webgl2; WebGL2 only). timed 'frame': one query from the first bind or draw of an animation
  // frame to its end (the GPU time of what the page drew: does not overlap itself); 'pass': a query from one framebuffer bind to
  // the next (a READ bind starts none), named by the pass's first draw: the passes overlap on a tiler, so the sum exceeds the
  // frame's and a pass's number holds the wait for what it reads. Read back after the frame, once the GPU has it.
  const gt = { ns: {}, pending: [], gls: new Set() };
  const qext = (gl) => (gl.__pgx === undefined ? (gl.__pgx = gl.getExtension?.('EXT_disjoint_timer_query_webgl2') ?? null) : gl.__pgx);
  const qend = (gl) => {
    if (!gl.__pgq) return;
    gl.endQuery(gl.__pgx.TIME_ELAPSED_EXT);
    gt.pending.push({ gl, q: gl.__pgq, key: gl.__pgk ?? `fbo${gl.__pgqf}:resolve/other` });
    gl.__pgq = gl.__pgk = null;
  };
  const qbegin = (gl) => { gl.__pgq = gl.createQuery(); gl.__pgqf = gl.__pgfb ?? 0; gl.beginQuery(gl.__pgx.TIME_ELAPSED_EXT, gl.__pgq); gt.gls.add(gl); };
  const qdrain = () => {
    gt.pending = gt.pending.filter((p) => {
      const { gl, q } = p;
      if (!gl.getQueryParameter(q, gl.QUERY_RESULT_AVAILABLE)) return true;
      if (!gl.getParameter(gl.__pgx.GPU_DISJOINT_EXT)) gt.ns[p.key] = (gt.ns[p.key] ?? 0) + gl.getQueryParameter(q, gl.QUERY_RESULT);
      gl.deleteQuery(q);
      return false;
    });
  };
  const tris = (mode, n) => (mode === 4 ? n / 3 : mode === 5 || mode === 6 ? Math.max(0, n - 2) : 0);
  const note = (gl, mode, count, inst) => {
    const g = st.gl, n = tris(mode, count) * inst;
    g.calls++; g.tris += n;
    if (st.inCb) g.frames.add(st.frameNo); else g.off++;
    const v = gl.__pgv ?? [0, 0, 0, 0], key = `fbo${gl.__pgfb ?? 0}:${v[2]}x${v[3]}`;
    if (st.timed === 'frame' && qext(gl) && !gl.__pgq) { qbegin(gl); gl.__pgk = 'frame'; }
    if (gl.__pgq && !gl.__pgk) gl.__pgk = key;
    const p = (g.byPass[key] ??= { calls: 0, tris: 0 });
    p.calls++; p.tris += n;
  };
  for (const C of [WebGLRenderingContext, WebGL2RenderingContext]) {
    const P = C.prototype;
    const wrap = (name, f) => { const o = P[name]; if (o) P[name] = function (...a) { if (st.on) f(this, a); return window.__pgskip?.(this) ? undefined : o.apply(this, a); }; };
    wrap('drawElements', (gl, a) => note(gl, a[0], a[1], 1));
    wrap('drawArrays', (gl, a) => note(gl, a[0], a[2], 1));
    wrap('drawElementsInstanced', (gl, a) => note(gl, a[0], a[1], a[4]));
    wrap('drawArraysInstanced', (gl, a) => note(gl, a[0], a[2], a[3]));
    wrap('drawRangeElements', (gl, a) => note(gl, a[0], a[3], 1));
    // framebuffer / viewport state (always tracked: a bind before the window opens still names the pass)
    const bind = P.bindFramebuffer, vp = P.viewport;
    P.bindFramebuffer = function (t, fb) {
      if (st.on && st.timed && qext(this)) {
        if (st.timed === 'frame') { if (!this.__pgq) { qbegin(this); this.__pgk = 'frame'; } } else { qend(this); if (t !== 0x8ca8) qbegin(this); }
      }
      this.__pgfb = idOf(fb);
      if (st.on) st.gl.binds++;
      return bind.call(this, t, fb);
    };
    P.viewport = function (x, y, w, h) { this.__pgv = [x, y, w, h]; return vp.call(this, x, y, w, h); };
  }

  // ---- 2D canvases: calls and redraw frames by canvas ----
  const label = (cv) => {
    const own = cv.id || cv.className || '';
    const up = cv.closest('[id],[class]');
    return `${own || up?.id || String(up?.className).split(' ')[0] || 'canvas'}#${cv.width}x${cv.height}`;
  };
  const P2 = CanvasRenderingContext2D.prototype;
  for (const name of ['fillRect', 'clearRect', 'stroke', 'fill', 'drawImage', 'fillText', 'putImageData', 'strokeRect']) {
    const o = P2[name];
    P2[name] = function (...a) {
      if (st.on) {
        const k = label(this.canvas), c = (st.c2d[k] ??= { calls: 0, frames: new Set() });
        c.calls++; c.frames.add(st.inCb ? st.frameNo : -1 - Math.floor(performance.now() / 16.7));
      }
      return o.apply(this, a);
    };
  }

  // ---- the page's animation-frame callbacks ----
  const raf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = (cb) => raf((t) => {
    if (!st.on) return cb(t);
    st.inCb = true; st.frameNo++;
    const t0 = performance.now();
    try { return cb(t); } finally { st.cb.push(performance.now() - t0); st.inCb = false; if (st.timed) { for (const gl of gt.gls) qend(gl); qdrain(); } }
  });

  // ---- DOM churn, long tasks ----
  new MutationObserver((m) => { if (st.on) st.mut += m.length; }).observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
  // the page's own sockets (only when this runs before the page: tools/pgperf.mjs): every message, as it comes
  const NativeWS = window.WebSocket, seen = { frames: 0, bytes: 0, big: 0, last: null, sockets: 0 };
  window.WebSocket = class extends NativeWS {
    constructor(...a) {
      super(...a);
      seen.sockets++;
      this.addEventListener('message', ({ data }) => {
        if (!st.on || typeof data !== 'string') return;
        const m = JSON.parse(data);
        if (m.type === 'frame') { seen.frames++; seen.bytes += data.length; seen.big = Math.max(seen.big, data.length); seen.last = m; }
      });
    }
  };
  try { new PerformanceObserver((l) => { if (st.on) for (const e of l.getEntries()) st.longs.push(e.duration); }).observe({ entryTypes: ['longtask'] }); } catch { /* unsupported */ }

  const size = (v) => JSON.stringify(v)?.length ?? 0;
  window.pgperf = async ({ seconds = 5, warm = 1, ws = true, timed = 'frame' } = {}) => {
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    const out = { when: new Date().toISOString(), page: location.pathname + location.search, dpr: devicePixelRatio, viewport: [innerWidth, innerHeight] };
    // ws probe (own socket: same frames the host sends this page)
    const w = { frames: 0, bytes: 0, msgs: 0, big: 0, last: null, hello: 0 };
    let sock = null;
    Object.assign(seen, { frames: 0, bytes: 0, big: 0, last: null });
    if (ws && !seen.sockets) { // injected after the page: a socket of our own gets the same frames
      sock = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws?progress=1`);
      sock.onmessage = ({ data }) => {
        if (!st.on) return;
        const n = typeof data === 'string' ? data.length : data.byteLength, m = JSON.parse(data);
        w.msgs++;
        if (m.type === 'frame') { w.frames++; w.bytes += n; w.big = Math.max(w.big, n); w.last = m; }
        else if (m.type === 'hello') w.hello = n;
      };
    }
    await sleep(warm * 1000);
    Object.assign(st, { gl: fresh(), c2d: {}, mut: 0, cb: [], longs: [], frameNo: 0, on: true, timed });
    gt.ns = {};
    const gaps = [];
    const t0 = performance.now();
    let prev = t0;
    await new Promise((done) => {
      const loop = (t) => { gaps.push(t - prev); prev = t; if (t - t0 < seconds * 1000) raf(loop); else done(); };
      raf((t) => { prev = t; raf(loop); });
    });
    st.on = false;
    const dur = (performance.now() - t0) / 1000, g = st.gl;
    for (const gl of gt.gls) qend(gl);
    for (let i = 0; i < 20 && gt.pending.length; i++) { await sleep(100); qdrain(); }
    sock?.close();
    out.seconds = +dur.toFixed(2);
    out.raf = { fps: +(gaps.length / dur).toFixed(1), p50: pct(gaps, 0.5), p90: pct(gaps, 0.9), p99: pct(gaps, 0.99), max: pct(gaps, 1), over25: gaps.filter((x) => x > 25).length, frames: gaps.length };
    out.cb = { runsPerS: +(st.cb.length / dur).toFixed(1), p50: pct(st.cb, 0.5), p90: pct(st.cb, 0.9), max: pct(st.cb, 1), totalMsPerS: +(st.cb.reduce((a, b) => a + b, 0) / dur).toFixed(1) };
    const renders = g.frames.size;
    out.gl = { drawCallsPerS: Math.round(g.calls / dur), MtrisPerS: +(g.tris / dur / 1e6).toFixed(2), rendersPerS: +(renders / dur).toFixed(1),
      MtrisPerRender: renders ? +(g.tris / renders / 1e6).toFixed(3) : null, drawsPerRender: renders ? Math.round(g.calls / renders) : null,
      bindsPerS: Math.round(g.binds / dur), drawsOutsideRaf: g.off,
      byPass: Object.fromEntries(Object.entries(g.byPass).map(([k, v]) => [k, { drawsPerRender: renders ? +(v.calls / renders).toFixed(1) : 0, MtrisPerRender: renders ? +(v.tris / renders / 1e6).toFixed(3) : 0 }])) };
    const ms = (ns) => +(ns / 1e6 / dur).toFixed(1);
    out.gpuTime = timed ? { mode: timed, msPerS: ms(Object.values(gt.ns).reduce((a, b) => a + b, 0)), msPerRender: renders ? +(Object.values(gt.ns).reduce((a, b) => a + b, 0) / 1e6 / renders).toFixed(2) : null,
      byPassMsPerS: Object.fromEntries(Object.entries(gt.ns).map(([k, v]) => [k, ms(v)])), unread: gt.pending.length } : null;
    out.c2d = Object.fromEntries(Object.entries(st.c2d).map(([k, v]) => [k, { callsPerS: Math.round(v.calls / dur), redrawsPerS: +(v.frames.size / dur).toFixed(1) }]));
    const own = seen.sockets > 0 ? seen : w; // the page's own socket, when hooked at start
    out.ws = { via: own === seen ? 'page socket' : 'probe socket', frames: own.frames, framesPerS: +(own.frames / dur).toFixed(1),
      bytesPerFrame: own.frames ? Math.round(own.bytes / own.frames) : null, maxFrameBytes: own.big, KBperS: +(own.bytes / dur / 1024).toFixed(1),
      lastFrameKeys: own.last ? Object.fromEntries(Object.entries(own.last).map(([k, v]) => [k, size(v)]).sort((a, b) => b[1] - a[1]).slice(0, 12)) : null };
    out.dom = { mutationsPerS: Math.round(st.mut / dur) };
    out.mem = { heapMB: performance.memory ? +(performance.memory.usedJSHeapSize / 1048576).toFixed(0) : null, longTasks: st.longs.length, longTaskMaxMs: pct(st.longs, 1) };
    out.canvases = [...document.querySelectorAll('canvas')].map((c) => { const r = c.getBoundingClientRect(); return `${label(c)} css${Math.round(r.width)}x${Math.round(r.height)}${r.width * r.height === 0 || !c.isConnected ? ' hidden' : ''}`; });
    window.__pgres = out;
    return out;
  };
  return 'installed';
})()
