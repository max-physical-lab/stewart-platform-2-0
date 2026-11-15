// multi-drive experiment panel + bus bar (state.group, state.buses); the form is built once, polls only write text
(() => {
  const root = $('group');
  if (!root) return;
  const F = (id, label, v, unit) => `<label>${label} <span class="field"><input id="g-${id}" type="text" value="${v}">${unit ? `<small>${unit}</small>` : ''}</span></label>`;
  root.innerHTML = `
    <div class="osc-heading"><div><span class="eyebrow">Group lab</span><h2>多馬達同步實驗</h2><p>選定的馬達同時播放同一條參考；板上計時器交錯送出 F5，每顆回覆只走自己的匯流排。</p></div><span id="g-status" class="osc-status"></span></div>
    <div id="g-drives" class="g-drives"></div>
    <div class="osc-fields">
      <label>實驗類型 <select id="g-profile"><option value="sine">正弦追蹤</option><option value="step">步階</option><option value="sweep">線性掃頻</option></select></label>
      ${F('amplitude', '振幅', 20, '°')}${F('omega', '角頻率 ω', 3, 'rad/s')}${F('omega_end', '掃頻終點 ω', 3, 'rad/s')}
      ${F('duration', '運行時間', 6, 's')}${F('rise', '平滑起步', 0.5, 's')}${F('fall', '平滑結束', 0.5, 's')}${F('stagger', '相位錯開 0–1', 0, '')}
      ${F('hz', '每顆命令頻率', 333.33, 'Hz')}${F('div', '每 N 次命令讀一次', 1, '')}${F('lead', '參考領先', 4, 'ms')}${F('ma', '電流', 3000, 'mA')}
    </div>
    <div class="osc-actions"><button class="pri" id="g-start">開始同步實驗</button><button class="stop" id="g-stop">停止</button></div>
    <p class="osc-note" id="g-note"></p>
    <div id="g-result"></div>`;
  const checks = {};
  const picked = () => Object.keys(checks).filter((id) => checks[id].checked).map(Number);
  const note = () => {
    const n = picked().length, hz = num($('g-hz')), div = num($('g-div'));
    if (!n || !(hz > 0) || !(div >= 1)) return set($('g-note'), '');
    const load = (k) => (k * hz * (240 + 380 / div)) / 1e4;
    set($('g-note'), `${n} 顆；每條匯流排最壞負載：平均分在兩條 ${load(Math.ceil(n / 2)).toFixed(0)} %，全在一條 ${load(n).toFixed(0)} %。以目前位置為中心，驅動器會先啟用並設電流（不存檔）。預設 333.33 Hz（週期 3000 µs，驅動器節拍的整數倍）配 4 ms 領先是實測最佳；500 Hz 以上匯流排過載。`);
  };
  $('g-start').onclick = () => {
    const ids = picked();
    if (!ids.length) return say('pick at least one drive', true);
    const body = { op: 'group_start', ids, profile: $('g-profile').value };
    for (const k of ['amplitude', 'omega', 'omega_end', 'duration', 'rise', 'fall', 'stagger', 'hz', 'div', 'lead', 'ma']) body[k] = num($('g-' + k));
    post(body);
  };
  $('g-stop').onclick = () => post({ op: 'group_stop' });
  root.addEventListener('input', note);

  const cell = (v, d = 2) => (v == null ? '—' : typeof v === 'number' ? v.toFixed(d) : v);
  window.renderGroup = (s) => {
    const ids = Object.keys(s.motors);
    const box = $('g-drives');
    for (const id of Object.keys(checks)) if (!ids.includes(id)) { checks[id].closest('label').remove(); delete checks[id]; }
    for (const id of ids) if (!checks[id]) {
      const l = document.createElement('label');
      l.innerHTML = `<input type="checkbox" checked> ID ${id}`;
      checks[id] = l.firstElementChild;
      checks[id].onchange = note;
      box.append(l);
      note();
    }
    const g = s.group || {};
    set($('g-status'), g.active ? `${g.status}${g.progress?.elapsed != null ? ` · ${g.progress.elapsed.toFixed(1)} / ${g.config.duration} s` : ''}` : g.status || 'idle');
    $('g-start').disabled = !ids.length || (s.lab && s.lab.state !== 'idle');
    const r = g.result;
    if (g.active && g.progress?.reads) {
      const p = g.progress;
      $('g-result').innerHTML = `<p class="osc-note">讀回筆數 ${Object.entries(p.reads).map(([k, v]) => `ID${k}: ${v}`).join(' · ')} · TEC 峰值 ${cell(p.tec_max, 0)} · underruns ${cell(p.underruns, 0)}</p>`;
    } else if (r && $('g-result').dataset.run !== r.run_id) {
      $('g-result').dataset.run = r.run_id;
      const rows = r.ids.map((id) => { const d = r['id' + id] || {}; return `<tr><td>ID ${id}</td><td>${cell(d.err_rms, 3)}</td><td>${cell(d.err_max, 2)}</td><td>${cell(d.delay_ms, 1)}</td><td>${cell(d.fit, 3)}</td><td>${cell(d.read_hz, 0)}</td><td>${cell(d.gap_max_ms, 1)}</td><td>${cell(d.ripple_rpm, 1)}</td></tr>`; }).join('');
      $('g-result').innerHTML = `<div class="table-wrap"><table><thead><tr><th></th><th>rms °</th><th>max °</th><th>延遲 ms</th><th>對齊後 rms °</th><th>讀取 Hz</th><th>最大間隔 ms</th><th>速度紋波 RPM</th></tr></thead><tbody>${rows}</tbody></table></div>
        <p class="osc-note">${r.status} · TEC ${cell(r.tec, 0)} / REC ${cell(r.rec, 0)} · underruns ${cell(r.under, 0)} · 遺失行 ${r.lost_lines} · 負載（平均分／全在一條）${(r.load_balanced * 100).toFixed(0)} % / ${(r.load_one_bus * 100).toFixed(0)} % · 原始資料 design/out/lab-group/${r.run_id}.npz</p>`;
    }
    const b = $('bus-bar');
    if (b) set(b, (s.buses || []).map((l) => { const x = l.split(' '); return `FDCAN${x[x.length - 1].slice(1)} ${x[1]} TEC ${x[2]}`; }).join(' · ') || '匯流排狀態未知');
  };
})();
