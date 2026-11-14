/* Compare recorded positions on each experiment's own elapsed-time axis. */
const selectedRuns = new Set();
function runWall(run) {  // epoch seconds: the manifest's own start time, else the local time in the run id (YYYYMMDD-HHMMSS-…)
  if (Number.isFinite(run.started_wall)) return run.started_wall;
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})/.exec(run.id);
  return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]).getTime() / 1000 : null;
}
function ago(wall) {
  if (wall == null) return '';
  const s = Math.max(0, Date.now() / 1000 - wall);
  if (s < 60) return `${Math.floor(s)} 秒前`;
  if (s < 3600) return `${Math.floor(s / 60)} 分鐘前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小時 ${Math.floor(s % 3600 / 60)} 分鐘前`;
  return `${Math.floor(s / 86400)} 天前`;
}
function tickAges() { for (const el of document.querySelectorAll('.run-age')) el.textContent = ago(+el.dataset.wall); }
setInterval(tickAges, 5000);
async function refreshHistory() {
  const root = $('history');
  try {
    const response = await fetch('/api/runs');
    if (!response.ok) throw new Error('history unavailable');
    const runs = await response.json();
    root.replaceChildren();
    if (!runs.length) { root.textContent = '尚無實驗紀錄'; return; }
    for (const run of runs) {
      const row = document.createElement('div'), label = document.createElement('label'), links = document.createElement('span');
      const check = document.createElement('input'); check.type = 'checkbox'; check.checked = selectedRuns.has(run.id);
      check.onchange = () => {
        if (check.checked && selectedRuns.size >= 2) { check.checked = false; return say('最多比較兩次'); }
        if (check.checked) selectedRuns.add(run.id); else selectedRuns.delete(run.id);
        compareRuns();
      };
      row.className = 'run-row';
      const age = document.createElement('b'), wall = runWall(run); age.className = 'run-age'; age.dataset.wall = wall; age.textContent = ago(wall);
      if (wall != null) age.title = new Date(wall * 1000).toLocaleString();
      label.append(check, document.createTextNode(' '), age, document.createTextNode(` · ${run.id} · ${run.status}${run.error ? ` · ${run.error}` : ''}`));
      for (const [kind, text] of [['manifest', '設定'], ['raw', '原始 CAN'], ['events', '事件日誌'], ['analysis', '速度分析']]) {
        const a = document.createElement('a'); a.href = `/api/runs/${encodeURIComponent(run.id)}/${kind}`; a.textContent = text; links.append(a);
      }
      row.append(label, links); root.append(row);
    }
  } catch { root.textContent = '無法讀取實驗紀錄'; }
}

async function compareRuns() {
  const canvas = $('compare-plot'), ctx = canvas.getContext('2d'), rect = canvas.getBoundingClientRect(), dpr = devicePixelRatio || 1;
  canvas.width = rect.width*dpr; canvas.height = rect.height*dpr; ctx.scale(dpr, dpr);
  const ids = [...selectedRuns];
  if (!ids.length) { set($('compare-label'), ''); return; }
  try {
    const series = await Promise.all(ids.map(async (id) => {
      const r = await fetch(`/api/runs/${encodeURIComponent(id)}/samples`);
      if (!r.ok) throw new Error(id);
      const data = await r.json(), center = data.manifest.meta.config.center;
      return data.samples.map((s) => ({t: s.t ?? s.elapsed_s, y: Number.isFinite(s.angle) && Number.isFinite(center) ? s.angle-center : null}));
    }));
    const points = series.flat().filter((p) => Number.isFinite(p.t) && Number.isFinite(p.y));
    if (!points.length) throw new Error('沒有可繪製的樣本');
    const end = Math.max(1, ...points.map((p) => p.t)), low = Math.min(...points.map((p) => p.y)), high = Math.max(...points.map((p) => p.y));
    const range = Math.max(high-low, 0.1), left = 48, bottom = rect.height-22, top = 12, right = rect.width-8;
    ctx.fillStyle = '#777'; ctx.font = '11px system-ui'; ctx.fillText(`${high.toFixed(2)}°`, 0, top+4); ctx.fillText(`${low.toFixed(2)}°`, 0, bottom); ctx.fillText('0 s', left, rect.height-3); ctx.fillText(`${end.toFixed(1)} s`, right-35, rect.height-3);
    series.forEach((arr, i) => {
      ctx.strokeStyle = ['#1b9d8b', '#d38232'][i]; ctx.lineWidth = 1.5; ctx.beginPath(); let connected = false;
      for (const p of arr) {
        if (!Number.isFinite(p.y) || !Number.isFinite(p.t)) { connected = false; continue; }
        const x = left+p.t/end*(right-left), y = bottom-(p.y-low)/range*(bottom-top);
        if (connected) ctx.lineTo(x, y); else ctx.moveTo(x, y); connected = true;
      }
      ctx.stroke();
    });
    set($('compare-label'), ids.map((id, i) => `${i ? '橘色' : '綠色'}：${id}`).join('　'));
  } catch (e) { set($('compare-label'), `無法比較：${e.message}`); }
}
$('history-refresh').onclick = refreshHistory;
refreshHistory();
