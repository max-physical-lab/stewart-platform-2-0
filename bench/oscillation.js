/* Bench trajectory: the server's feedback timestamps are used for both curves. */
const oscFields = ['osc-amp', 'osc-omega', 'osc-duration'];
const oscId = $('osc-id');
let oscState = null;
let rateDirty = false;
let oscRatio = 16; // gearbox ratio from the server; speed is shown as raw motor-shaft RPM
const RPM_LIMIT = 3000; // F5 speed field maximum: warn above it, never forbid
const rpmScale = () => oscRatio / 6; // output deg/s -> motor RPM
const peakRpm = (cfg) => { let m = 0; for (let i = 0; i <= 1500; i++) m = Math.max(m, Math.abs(theoryAt(i * cfg.duration / 1500, cfg, 'speed'))); return m * rpmScale(); };
const rpmWarning = (peak) => peak > RPM_LIMIT ? `警告：軌跡峰值 ${peak.toFixed(0)} RPM（馬達軸）超過 ${RPM_LIMIT} RPM，驅動器追不上；仍可執行。` : '';
$('command-hz').addEventListener('input', () => { rateDirty = true; $('osc-start').disabled = true; });
$('command-rate-form').onsubmit = async (e) => {
  e.preventDefault();
  const hz = num($('command-hz'));
  if (!Number.isFinite(hz)) return say('請輸入有效的命令頻率', true);
  const msg = await post({op: 'command_hz', arg: hz});
  if (msg?.startsWith('continuous command rate ')) rateDirty = false;
};

let readDirty = false;
for (const id of ['read-hz', 'lead-ms']) $(id).addEventListener('input', () => { readDirty = true; $('osc-start').disabled = true; });
$('read-form').onsubmit = async (e) => {
  e.preventDefault();
  const rd = num($('read-hz')), lead = num($('lead-ms'));
  if (!Number.isFinite(rd) || !Number.isFinite(lead)) return say('請輸入有效的讀取頻率與領先時間', true);
  const a = await post({op: 'read_hz', arg: rd}), b = await post({op: 'lead_ms', arg: lead});
  if (a?.startsWith('read_hz =') && b?.startsWith('lead_ms =')) readDirty = false;
};

function updateFrequency() {
  const w = num($('osc-omega'));
  set($('osc-frequency'), Number.isFinite(w) ? `f = ${(w / (2 * Math.PI)).toFixed(3)} Hz` : '');
}
$('osc-omega').addEventListener('input', updateFrequency);
updateFrequency();
$('osc-form').onsubmit = async (e) => {
  e.preventDefault();
  const [amplitude, omega, duration] = oscFields.map((id) => num($(id)));
  const omega_end = num($('osc-omega-end')), rise = num($('osc-rise')), fall = num($('osc-fall'));
  if (rateDirty) return say('請先套用全局命令頻率', true);
  if (![amplitude, omega, duration, omega_end, rise, fall].every(Number.isFinite) || !oscId.value) return say('請輸入有效的實驗參數並選擇馬達', true);
  const msg = await post({op: 'osc_start', id: Number(oscId.value), amplitude: amplitude / axisScale(), omega, duration, omega_end, rise, fall, profile: $('osc-profile').value, axis_unit: $('axis-unit').value});
  if (msg && !msg.includes('started')) { const w = $('preview-warning'); w.classList.add('warn'); set(w, `無法開始：${msg}`); }
};
$('osc-stop').onclick = () => post({op: 'osc_stop'});

function theoryAt(t, cfg, key) {
  const ramp = (x, d) => { if (!d || x >= d) return [1, 0, 0]; if (x <= 0) return [0, 0, 0]; const u = x / d; return [u*u*(3-2*u), 6*u*(1-u)/d, 6*(1-2*u)/(d*d)]; };
  const [a, da, dda] = ramp(t, cfg.rise), [b, rb, ddb] = ramp(cfg.duration - t, cfg.fall), db = -rb;
  const e = a*b, de = da*b+a*db, dde = dda*b+2*da*db+a*ddb;
  const slope = cfg.profile === 'sweep' ? (cfg.omega_end-cfg.omega)/cfg.duration : 0;
  const phase = cfg.omega*t+slope*t*t/2, w = cfg.omega+slope*t;
  const v = cfg.profile === 'step' ? 1 : Math.sin(phase), dv = cfg.profile === 'step' ? 0 : Math.cos(phase)*w;
  const ddv = cfg.profile === 'step' ? 0 : Math.cos(phase)*slope-Math.sin(phase)*w*w;
  return key === 'angle' ? cfg.center+cfg.amplitude*e*v : key === 'speed' ? cfg.amplitude*(de*v+e*dv) : cfg.amplitude*(dde*v+2*de*dv+e*ddv);
}

function drawPlot(canvas, samples, cfg, key, targets = []) {
  const rect = canvas.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  if (!rect.width) return;
  canvas.width = Math.round(rect.width * dpr); canvas.height = Math.round(rect.height * dpr);
  const ctx = canvas.getContext('2d'); ctx.scale(dpr, dpr);
  const width = rect.width, height = rect.height, left = 52, right = width - 8, top = 8, bottom = height - 22;
  const css = getComputedStyle(document.body);
  const dim = css.getPropertyValue('--dim').trim(), grid = css.getPropertyValue('--line').trim();
  ctx.font = '11px system-ui'; ctx.fillStyle = dim;
  if (!cfg || !Number.isFinite(cfg.omega) || !(cfg.duration > 0)) { ctx.fillText('請輸入有效的動作參數', left, height / 2); return; }
  const start = 0, end = cfg.duration, points = samples;
  const scale = key === 'speed' ? rpmScale() : axisScale(), theory = (t) => theoryAt(t, cfg, key) * scale;
  const grid_t = Array.from({length: 301}, (_, i) => i * end / 300);
  const vals = [...grid_t.map(theory), ...points.flatMap((s) => [Number.isFinite(s[key]) ? s[key]*scale : null, key === 'speed' && Number.isFinite(s.drive_speed) ? s.drive_speed*scale : null])].filter(Number.isFinite);
  let min = Math.min(...vals), max = Math.max(...vals);
  const pad = Math.max((max - min) * 0.12, 0.1); min -= pad; max += pad;
  const x = (t) => left + (t - start) / end * (right - left);
  const y = (v) => bottom - (v - min) / (max - min) * (bottom - top);
  ctx.strokeStyle = grid; ctx.lineWidth = 1;
  for (let i = 0; i < 3; i++) { const py = top + i * (bottom - top) / 2; ctx.beginPath(); ctx.moveTo(left, py); ctx.lineTo(right, py); ctx.stroke(); ctx.fillText((max - i * (max - min) / 2).toFixed(1), 0, py + 4); }
  ctx.fillText('0.0 s', left, height - 3); ctx.textAlign = 'right'; ctx.fillText(`${end.toFixed(1)} s`, right, height - 3); ctx.textAlign = 'left';
  ctx.strokeStyle = '#6c8cad'; ctx.lineWidth = 1.7; ctx.setLineDash([5, 4]); ctx.beginPath();
  grid_t.forEach((t, i) => i ? ctx.lineTo(x(t), y(theory(t))) : ctx.moveTo(x(t), y(theory(t)))); ctx.stroke(); ctx.setLineDash([]);
  const line = (color, dash, fn, when = (s) => s.t) => {
    ctx.strokeStyle = color; ctx.lineWidth = 1.7; ctx.setLineDash(dash); ctx.beginPath(); let connected = false, previous = null;
    for (const s of points) { const v = fn(s), t = when(s); if (!Number.isFinite(v) || !Number.isFinite(t) || t < 0 || t > end) { connected = false; continue; } if (previous !== null && t - previous > 0.5) connected = false; if (connected) ctx.lineTo(x(t), y(v)); else ctx.moveTo(x(t), y(v)); connected = true; previous = t; }
    ctx.stroke(); ctx.setLineDash([]);
  };
  if (key === 'angle') { ctx.fillStyle = '#7451a0'; for (const p of targets) if (p.t >= 0 && p.t <= end) ctx.fillRect(x(p.t)-1, y(p.angle*scale)-1, 2, 2); }
  line('#1b9d8b', [], (s) => Number.isFinite(s[key]) ? s[key]*scale : null, (s) => key === 'angle' ? s.t : s[`${key}_t`]);
  if (key === 'speed') line('#d38232', [1, 4], (s) => Number.isFinite(s.drive_speed) ? s.drive_speed*scale : null, (s) => s.drive_t);
}

// The theory is drawn from the form (or from the running experiment); a finished run's data stays only while the form still matches it.
function formConfig() {
  const amp = num($('osc-amp')), omega = num($('osc-omega')), end = num($('osc-omega-end')), duration = num($('osc-duration')), rise = num($('osc-rise')), fall = num($('osc-fall'));
  if (![amp, omega, end, duration, rise, fall].every(Number.isFinite) || amp <= 0 || omega <= 0 || end <= 0 || duration <= 0 || rise < 0 || fall < 0 || rise + fall > duration) return null;
  return {center: 0, amplitude: amp / axisScale(), omega, omega_end: end, duration, rise, fall, profile: $('osc-profile').value};
}
const sameRun = (a, b) => ['amplitude', 'omega', 'omega_end', 'duration', 'rise', 'fall', 'profile'].every((k) => typeof a[k] === 'number' ? Math.abs(a[k] - b[k]) < 1e-9 * Math.max(1, Math.abs(a[k])) : a[k] === b[k]);
function renderPlots() {
  const osc = oscState, run = osc?.config && Number.isFinite(osc.config.omega) ? osc.config : null, form = formConfig();
  const live = run && (osc.active || (form && sameRun(form, run)));
  const cfg = live ? run : form;
  const samples = live ? osc.samples : [], targets = live ? osc.targets : [];
  for (const key of ['angle', 'speed', 'accel']) drawPlot($(`plot-${key}`), samples, cfg, key, targets);
  return cfg;
}

function renderPreview() {
  const cfg = renderPlots(), hz = num($('command-hz'));
  if (!formConfig()) { set($('preview-warning'), '請檢查參數：振幅與頻率須大於 0，起步與結束時間相加不得超過總時間。'); return; }
  const peak = peakRpm(formConfig()), over = rpmWarning(peak);
  $('preview-warning').classList.toggle('warn', !!over);
  const maxFrequency = Math.max(cfg.omega, cfg.profile === 'sweep' ? cfg.omega_end : cfg.omega) / (2*Math.PI);
  set($('preview-warning'), over || (cfg.profile !== 'step' && Number.isFinite(hz) && hz < maxFrequency*10 ? '命令頻率低於最高軌跡頻率的 10 倍，理論曲線不代表實際可追蹤。' : '虛線為理論，實線為實測；改動參數即更新理論曲線。'));
}
for (const id of ['osc-amp', 'osc-omega', 'osc-omega-end', 'osc-duration', 'osc-rise', 'osc-fall', 'osc-profile', 'command-hz', 'axis-unit']) $(id).addEventListener('input', renderPreview);
$('osc-profile').addEventListener('change', renderPreview);
document.addEventListener('DOMContentLoaded', renderPreview);

function renderOscillation(state) {
  const osc = state.osc;
  if (!osc) return;
  if (state.ratio) oscRatio = state.ratio;
  const ids = Object.keys(state.motors), prev = oscId.value;
  if (Array.from(oscId.options).map((o) => o.value).join(',') !== ids.join(',')) {
    oscId.replaceChildren(...ids.map((id) => { const o = document.createElement('option'); o.value = id; o.textContent = `ID ${id}`; return o; }));
    if (ids.includes(prev)) oscId.value = prev;
  }
  if (!rateDirty && document.activeElement !== $('command-hz')) $('command-hz').value = state.command_hz;
  if (!readDirty && !['read-hz', 'lead-ms'].includes(document.activeElement?.id)) { $('read-hz').value = state.read_hz; $('lead-ms').value = state.lead_ms; }
  set($('read-current'), `已套用 讀取 ${state.read_hz} Hz · 領先 ${state.lead_ms} ms` + (state.command_hz + state.read_hz > state.command_budget_hz ? ` · F5 + 讀取超過驅動器約 ${state.command_budget_hz} 幀/秒，讀取會被擠掉` : '') + (readDirty ? ' · 尚未套用' : ''));
  $('read-hz').disabled = $('lead-ms').disabled = $('read-apply').disabled = osc.active;
  set($('command-current'), `已套用 F5 ${state.command_hz} Hz` + (state.command_hz > state.command_budget_hz ? ' · 超過驅動器服務上限' : '') + (rateDirty ? ' · 尚未套用' : ''));
  $('command-hz').disabled = osc.active;
  $('axis-unit').disabled = osc.active;
  $('command-apply').disabled = osc.active;
  $('osc-start').disabled = osc.active || !ids.length || rateDirty || readDirty || (state.lab && state.lab.state !== 'idle') || !state.motors[oscId.value]?.ok;
  $('osc-stop').disabled = !osc.active;
  $('osc-status').classList.toggle('running', osc.active);
  const bd = osc.board || {};
  const board = Number.isFinite(bd.n) ? ` · 板上 ${bd.n} tick · 排程抖動 σ ${bd.lat_std_us.toFixed(2)} µs（最大 ${bd.lat_max_us} µs，間隔偏差 rms ${bd.interval_dev_rms_us.toFixed(2)} µs）· 欠載 ${bd.underruns}` : '';
  const wire = bd.wire?.b1 ? ` · CAN 線上間隔 σ ${bd.wire.b1.std_us.toFixed(1)} µs（${bd.wire.b1.min_us}–${bd.wire.b1.max_us} µs，FDCAN 起始幀時戳，2 µs 解析度）` : '';
  const feedback = Number.isFinite(osc.feedback_hz) ? ` · 位置回授 ${osc.feedback_hz.toFixed(1)} Hz` : '';
  set($('osc-status'), (osc.active ? `ID ${osc.id} · 執行中` : ({idle:'待機', stopped:'停止命令已送出', completed:'時間到，停止命令已送出', 'feedback lost':'回授中斷，停止命令已送出'}[osc.status] || osc.status)) + board + wire + feedback);
  $('speed-warning').hidden = !osc.speed_repeated_while_moving;
  set($('speed-warning'), '驅動器速度連續重複至少 1 秒，期間位置仍有變化；請以原始紀錄與位置差分交叉檢查。');
  const measuredPeak = Math.max(0, ...osc.samples.flatMap((x) => [x.speed, x.drive_speed]).filter(Number.isFinite).map(Math.abs)) * rpmScale();
  const livePeak = Number.isFinite(osc.config?.omega) ? Math.max(peakRpm(osc.config), measuredPeak) : measuredPeak;
  const over = rpmWarning(livePeak).replace('軌跡峰值', '軌跡或實測峰值');
  $('rpm-warning').hidden = !over; set($('rpm-warning'), over);
  if (oscState?.active && !osc.active) refreshHistory();
  oscState = osc;
  renderPlots();
}
addEventListener('resize', renderPlots);
