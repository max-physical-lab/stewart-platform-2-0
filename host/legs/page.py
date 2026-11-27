"""The console page (one HTML string, served at /): the operator's buttons over the daemon's /api (host/legs/daemon.py)."""

PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>六腿慢速執行</title>
<style>
:root{color-scheme:light dark;--bg:#fff;--fg:#111;--mut:#666;--ok:#0a7d33;--warn:#b45309;--bad:#b91c1c;--bd:#ccc}
@media(prefers-color-scheme:dark){:root{--bg:#111;--fg:#eee;--mut:#999;--ok:#4ade80;--warn:#fbbf24;--bad:#f87171;--bd:#444}}
body{margin:0;padding:24px 16px;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif;max-width:560px}
h1{font-size:18px;margin:0 0 16px}
#st{font-size:28px;font-weight:600;margin:4px 0}
.bar{height:10px;border:1px solid var(--bd);border-radius:5px;overflow:hidden;margin:10px 0}
.bar i{display:block;height:100%;width:0;background:var(--ok)}
.row{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0}
button{font:inherit;padding:14px 22px;border-radius:8px;border:1px solid var(--bd);background:transparent;color:var(--fg);cursor:pointer;min-width:110px}
button:disabled{opacity:.35;cursor:default}
#go{border-color:var(--ok);color:var(--ok)} #stop{border-color:var(--bad);color:var(--bad)}
label{color:var(--mut);margin-right:14px} input{font:inherit;width:70px;padding:6px;background:transparent;color:var(--fg);border:1px solid var(--bd);border-radius:6px}
small,.mut{color:var(--mut)} #msg{min-height:1.5em} .bad{color:var(--bad)} code{font-size:13px;word-break:break-all}
td{padding:2px 12px 2px 0;font-variant-numeric:tabular-nums}
button.sm{min-width:0;padding:8px 16px}
</style>
<h1>六腿慢速執行</h1>
<div id=st>…</div><div class=mut id=sub></div>
<div class=bar><i id=pg></i></div>
<div class=row>
 <button id=en>啟用（就地保持）</button><button id=go>啟動</button><button id=pause disabled>暫停</button><button id=stop>停止（煞車保持）</button>
</div>
<div><label>模式 <select id=mode><option value=roundtrip>往返（去了再回來）</option><option value=arrive>到達（停在目標）</option></select></label><label>到 θ <input id=to type=number value=40 step=1></label><label>峰值速度 deg/s <input id=peak type=number value=60 step=1></label></div>
<div id=msg></div>
<table id=th></table>
<h2 style="font-size:16px;margin:18px 0 4px">驅動電流</h2>
<div class=mut id=curnow>—</div>
<div class=mut>G474 只在 off 時收電流（韌體規則）：先「放鬆」（腿會鬆開！）→ 設定 → 啟用，啟用時才寫進驅動器。</div>
<div class=row><label>腿 <select id=cleg><option value=all>全部</option><option value=0>id1</option><option value=1>id2</option><option value=2>id3</option><option value=3>id4</option><option value=4>id5</option><option value=5>id6</option></select></label><label>mA <input id=cma type=number value=1000 step=100></label><button class=sm id=cset>設定</button><button class=sm id=rel>放鬆（腿會鬆開）</button></div>
<h2 style="font-size:16px;margin:18px 0 4px">修正 90° 的定義</h2>
<div class=mut>按下去該腿即時轉動：＋＝往 θ 變大（往垂直）轉，θ 的數字不變，90° 的定義跟著移。沒有上限，修正即時存進校正檔。</div>
<div><label>每次 <input id=step type=number value=1 step=0.1>°</label></div>
<table id=tr></table>
<p><small>所有六腿同時由目前角度走到該 θ：往返＝再回到出發角度，到達＝停在該 θ；兩端速度為零。暫停＝約 0.8 秒內減速到停，保持位置；再按繼續。停止＝立刻煞車保持，這次執行結束。</small></p>
<p id=stat class=mut>—</p>
<p class=mut>資料：<code id=file>—</code></p>
<script>
const $=id=>document.getElementById(id);
let last=null;
const NAME={running:'執行中',pausing:'暫停中…',paused:'已暫停（保持位置）',done:'完成',aborted:'已中止',arming:'準備中…'};
async function post(p,b){const r=await fetch(p,{method:'POST',body:JSON.stringify(b||{})});const j=await r.json();$('msg').textContent=j.ok?'':j.msg;$('msg').className=j.ok?'':'bad';return j}
$('go').onclick=()=>post('/api/start',{mode:$('mode').value,to:$('to').value,peak:$('peak').value});
$('pause').onclick=()=>post(last&&last.run&&['paused','pausing'].includes(last.run.phase)?'/api/resume':'/api/pause');
$('stop').onclick=()=>post('/api/stop');
$('en').onclick=()=>post('/api/enable');
$('cset').onclick=()=>post('/api/current',{legs:$('cleg').value,ma:$('cma').value});
let relArm=0;$('rel').onclick=()=>{if(Date.now()-relArm<4000){relArm=0;$('rel').textContent='放鬆（腿會鬆開）';post('/api/release')}else{relArm=Date.now();$('rel').textContent='確定放鬆？再按一次';setTimeout(()=>{if(Date.now()-relArm>=4000)$('rel').textContent='放鬆（腿會鬆開）'},4100)}};
$('tr').innerHTML='<tr>'+[0,1,2,3,4,5].map(i=>'<td>id'+(i+1)+'</td>').join('')+'</tr><tr>'+[0,1,2,3,4,5].map(i=>'<td><button class=sm data-leg='+i+' data-sign=-1>−</button></td>').join('')+'</tr><tr>'+[0,1,2,3,4,5].map(i=>'<td><button class=sm data-leg='+i+' data-sign=1>＋</button></td>').join('')+'</tr>';
$('tr').onclick=e=>{const b=e.target.closest('button[data-leg]');if(b&&!b.disabled)post('/api/trim',{leg:b.dataset.leg,delta:b.dataset.sign*$('step').value})};
async function poll(){
 try{const j=await (await fetch('/api/status')).json();last=j;const r=j.run;
  const live=r&&['arming','running','pausing','paused'].includes(r.phase);
  $('st').textContent=r?NAME[r.phase]||r.phase:(j.state==='on'?'待命（保持中）':j.state);
  $('sub').textContent='機器：'+j.state+'　驅動器：'+j.drives.join(' ')+(j.fault?'　'+j.fault:'');
  $('pg').style.width=r?Math.min(100,100*r.prog/r.dur)+'%':'0';
  if(r)$('sub').textContent+='　'+r.prog.toFixed(1)+' / '+r.dur.toFixed(2)+' s';
  const tb=document.querySelectorAll('#tr button');tb.forEach(b=>b.disabled=!(j.state==='on'&&!live));
  $('curnow').textContent='目前設定（mA）：'+j.current.map((x,i)=>'id'+(i+1)+' '+x).join('　')+(j.cfg_ok?'　已套用到 G474':'　尚未套用（G474 還是舊值）');$('cset').disabled=j.state!=='off';$('rel').disabled=!['on','stopped','fault'].includes(j.state)||live;
  $('en').disabled=!(['off','stopped'].includes(j.state)&&!live);
  $('go').disabled=live;$('pause').disabled=!(r&&['running','pausing','paused'].includes(r.phase));
  $('pause').textContent=r&&['paused','pausing'].includes(r.phase)?'繼續':'暫停';
  if(r&&r.why){$('msg').textContent='中止原因：'+r.why;$('msg').className='bad'}
  $('file').textContent=r&&r.file?r.file:'—';
  const q=r&&r.stat;$('stat').textContent=!r?'—':live?'執行中…結束後顯示延遲與誤差':!q?'計算中…':q.slow?'這次太慢（<10°/s），算不出延遲':'平均延遲 '+q.delay_ms.toFixed(1)+' ms（各腿 '+Math.min(...q.delay_leg_ms).toFixed(1)+'–'+Math.max(...q.delay_leg_ms).toFixed(1)+'）；扣掉延遲後誤差 rms '+q.rms.toFixed(3)+'°，最大 '+q.max.toFixed(2)+'°，平均偏移 '+q.bias.toFixed(2)+'°';
  $('th').innerHTML='<tr>'+j.theta.map((x,i)=>'<td>id'+(i+1)+'</td>').join('')+'</tr><tr>'+j.theta.map(x=>'<td>'+x.toFixed(1)+'°</td>').join('')+'</tr>';
 }catch(e){$('st').textContent='連不上';$('sub').textContent=String(e)}
}
setInterval(poll,200);poll();
</script>"""
