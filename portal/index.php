<?php
// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Pagurus Portal – Oberfläche (Fernzugang zur Pagurus Cloud zu Hause)
header('X-Frame-Options: DENY');
header("Content-Security-Policy: default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:");
header('Referrer-Policy: no-referrer');
?><!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>Pagurus Portal · RiffOS Beta</title>
<meta name="theme-color" content="#1a2129"><meta name="robots" content="noindex,nofollow">
<link rel="manifest" href="manifest.webmanifest"><link rel="icon" href="icon-192.png"><link rel="apple-touch-icon" href="apple-touch-icon.png">
<meta name="apple-mobile-web-app-title" content="Pagurus">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<style>
:root{--bg:#0f1419;--c:#1a2129;--fg:#e6e9ec;--m:#8a96a3;--a:#2f9be0;--on:#3fb950;--off:#56606b;--e:#f85149;--w:#d29922;--b:#2a333c}
*{box-sizing:border-box}body{margin:0;font:15px/1.4 system-ui,sans-serif;background:var(--bg);color:var(--fg);padding-bottom:env(safe-area-inset-bottom)}
header{padding:10px 16px;padding-top:max(10px,env(safe-area-inset-top));background:var(--c);display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;position:sticky;top:0;z-index:5}
h1{font-size:18px;margin:0}main{max-width:1150px;margin:auto;padding:10px}
nav{display:flex;gap:6px}nav a{color:var(--fg);text-decoration:none;padding:7px 11px;border-radius:6px;background:var(--bg);font-size:13px;cursor:pointer}
nav a.a{background:var(--a)}.badge{background:var(--e);border-radius:9px;padding:0 6px;font-size:11px;margin-left:5px}
.tab{display:none}.tab.a{display:block}
.card{background:var(--c);border-radius:10px;padding:16px;margin:12px 0}
h3{font-size:15px;margin:18px 0 6px}
.devs{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px}
.dev{background:var(--c);border-radius:10px;padding:14px;display:flex;flex-direction:column;gap:10px}
.dev.off{opacity:.55}.dn{font-weight:600;font-size:16px}.dm{font-size:12px;color:var(--m)}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block;margin-right:6px;background:var(--off)}.dot.on{background:var(--on)}
.sw{width:64px;height:64px;border-radius:50%;border:0;font-weight:700;color:#fff;background:var(--off);cursor:pointer;flex:none;font-size:14px}
.sw.on{background:var(--on);box-shadow:0 0 16px #3fb95055}.sw:disabled{cursor:default}.sw.wait{opacity:.6}
.dv{display:flex;gap:14px;align-items:center}.kv{display:grid;grid-template-columns:repeat(2,1fr);gap:6px 12px;flex:1}
.v{font-size:17px;font-weight:600}.l{font-size:11px;color:var(--m)}
.bt{padding:7px 13px;border:0;border-radius:6px;background:var(--a);color:#fff;font:inherit;cursor:pointer}.bt.g{background:#3a444f}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.tag{font-size:11px;padding:1px 7px;border-radius:9px;background:#3a444f}.tag.r{background:#5a1d1d}.tag.g{background:#1d4a2a}
input{padding:9px;border-radius:6px;border:1px solid var(--b);background:var(--bg);color:var(--fg);font:inherit;width:100%}
input[type=range]{padding:0;accent-color:var(--a)}
select{padding:7px;border-radius:6px;border:1px solid var(--b);background:var(--bg);color:var(--fg);font:inherit}
table{width:100%;border-collapse:collapse;font-size:13px}td{padding:7px 6px;border-bottom:1px solid var(--b);vertical-align:top}
tr.ack{color:var(--m)}.kind{font-size:11px;padding:1px 6px;border-radius:4px;background:#3a444f;white-space:nowrap}
.kind.overpower,.kind.overtemp,.kind.offline,.kind.fridge{background:#5a1d1d}.kind.online,.kind.reset,.kind.finished{background:#1d4a2a}
#stat{font-size:12px;color:var(--m)}#stat.bad{color:var(--e)}
#login{position:fixed;inset:0;background:var(--bg);display:none;align-items:center;justify-content:center;z-index:20}
#login .card{width:320px}#login .bt{width:100%;margin-top:10px}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);padding:9px 16px;border-radius:6px;display:none;color:#fff;background:var(--e);z-index:30;max-width:90vw}
#toast.ok{background:var(--on)}.empty{color:var(--m);padding:24px;text-align:center}
</style></head><body>
<div id="login"><div class="card"><h1 style="margin-bottom:14px">Pagurus Portal<b title="RiffOS ist in der Beta-Phase: Funktionen können sich noch ändern, Fehler sind möglich." style="font-size:10px;font-weight:700;letter-spacing:.05em;background:#d29922;color:#111;border-radius:4px;padding:1px 6px;margin-left:8px;vertical-align:middle">BETA</b></h1>
<form id="lf"><input type="password" id="pw" placeholder="Passwort" autocomplete="current-password" autofocus>
<button class="bt" type="submit">Anmelden</button></form></div></div>
<header><h1>Pagurus</h1><nav><a data-t="dv" class="a">Geräte</a><a data-t="al">Meldungen<span class="badge" id="nb" style="display:none"></span></a><a id="lo">Abmelden</a></nav>
<div id="stat"></div></header>
<main><section class="tab a" id="dv"><div id="sum" class="kv card" style="grid-template-columns:repeat(2,max-content);gap:6px 28px;padding:12px 16px"></div><div id="scbar" class="row" style="margin:6px 0 2px"></div><div id="devs"><div class="empty">Lade …</div></div></section>
<section class="tab" id="al"><div class="card"><table id="atab"></table></div></section></main>
<div id="toast"></div>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=(v,d,u)=>v==null||isNaN(v)?'–':(+v).toLocaleString('de-DE',{minimumFractionDigits:d,maximumFractionDigits:d})+' '+u;
function ago(t){if(!t)return'nie';const s=Math.max(0,Date.now()/1000-t);return s<60?Math.round(s)+' s':s<3600?Math.round(s/60)+' min':s<86400?Math.round(s/3600)+' h':Math.round(s/86400)+' Tg'}
function toast(m,ok){const t=$('toast');t.textContent=m;t.className=ok?'ok':'';t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',3500)}
async function api(a,body){const o=body?{method:'POST',headers:{'Content-Type':'application/json','X-Pagurus':'1'},body:JSON.stringify(body)}:{cache:'no-store'};
 const r=await fetch('api.php?a='+a,o);const j=await r.json().catch(()=>({}));
 if(r.status==401){$('login').style.display='flex';throw new Error('login')}
 if(!r.ok)throw new Error(j.error||('HTTP '+r.status));return j}
let S=null,PEND={};
const KIND={overpower:'Überlast',overtemp:'Übertemperatur',offline:'Offline',online:'Online',reset:'Reset',overvoltage:'Überspannung',update:'Update',finished:'Fertig',reminder:'Erinnerung',rule:'Regel',fridge:'Kühlgerät',window:'Fenster offen',smoke:'Rauchalarm',smoke_test:'Probealarm',battery:'Batterie'};
const QUIET=['online','reset','update','rule','finished'];
function card(d){const ro=S.read_only,w=PEND[d.id],cov=(d.comp||'').startsWith('cover:'),smk=(d.comp||'').startsWith('smoke:'),sen=d.comp=='sensor:0'||smk;
 let kv='';
 if(d.smoke!=null)kv+=`<div><div class="v" style="color:${d.smoke?'var(--e,#e55)':'inherit'}">${d.smoke?'🔥 RAUCH'+(d.mute?' (stumm)':''):'kein Rauch'}</div><div class="l">Rauchmelder</div></div>`;
 if(d.apower!=null)kv+=`<div><div class="v">${fmt(d.apower,1,'W')}</div><div class="l">Leistung</div></div>`;
 if(d.wh!=null&&!sen)kv+=`<div><div class="v">${fmt(d.wh,0,'Wh')}</div><div class="l">heute</div></div>`;
 if(d.bri!=null)kv+=`<div><div class="v">${d.bri} %</div><div class="l">Helligkeit</div></div>`;
 if(d.tC!=null)kv+=`<div><div class="v">${fmt(d.tC,1,'°C')}</div><div class="l">Temperatur</div></div>`;
 if(d.rh!=null)kv+=`<div><div class="v">${fmt(d.rh,0,'%')}</div><div class="l">Feuchte</div></div>`;
 if(d.lux!=null)kv+=`<div><div class="v">${fmt(d.lux,0,'lx')}</div><div class="l">Helligkeit</div></div>`;
 if(d.battery!=null)kv+=`<div><div class="v">${fmt(d.battery,0,'%')}</div><div class="l">Batterie</div></div>`;
 if(d.contact!=null)kv+=`<div><div class="v">${d.contact?'offen':'zu'}</div><div class="l">Kontakt</div></div>`;
 if(d.motion!=null)kv+=`<div><div class="v">${d.motion?'Bewegung':'ruhig'}</div><div class="l">Bewegung</div></div>`;
 const can=!ro&&d.online&&!d.meter_only&&!sen&&!d.locked;
 let ctl=d.bri!=null&&can?`<input type="range" min="1" max="100" value="${d.bri}" aria-label="Helligkeit" onchange="cmd('${esc(d.id)}','bri',+this.value)">`:'';
 if(cov){const st={open:'offen',closed:'geschlossen',opening:'öffnet',closing:'schließt',stopped:'gestoppt'}[d.state]||d.state||'';
  ctl=`<div class="v">${esc(st)}${d.pos!=null?' · '+d.pos+' %':''}</div>`+(can?`<div class="row"><button class="bt g" onclick="cmd('${esc(d.id)}','open')">▲ Auf</button><button class="bt g" onclick="cmd('${esc(d.id)}','stop')">■ Stopp</button><button class="bt g" onclick="cmd('${esc(d.id)}','close')">▼ Zu</button></div>
  ${d.pos!=null?`<input type="range" min="0" max="100" value="${d.pos}" onchange="cmd('${esc(d.id)}','pos',+this.value)">`:''}`:'');}
 if(d.cl){const c=d.cl,id=esc(d.id),t=c.target_C||24;
  ctl=c.link===false?'<div class="l" style="color:var(--e,#e55)">Klimagerät antwortet nicht</div>':
  (c.paused?`<div class="l" style="color:#e8b13a">Pausiert – ${esc(c.paused)}</div>`:'')+`<div class="l">${d.output?esc(CLM[c.mode]||c.mode||'')+' · Soll '+fmt(t,t%1?1:0,'°C'):'aus'}${c.current_C!=null?' · Raum '+fmt(c.current_C,1,'°C'):''}${c.ext_humidity!=null?' · '+fmt(c.ext_humidity,0,'%'):''} ${c.outdoor_C!=null?' · Außen '+fmt(c.outdoor_C,1,'°C'):''} · Lüfter ${esc(clFanTxt(c))}${c.compressor?' · Kompressor läuft':''}</div>`+
  (can?`<div class="row"><button class="bt g" onclick="cl('${id}',{target_C:${clStep(c,-1)}})">−</button><b style="min-width:3.5em;text-align:center">${fmt(t,t%1?1:0,'°C')}</b><button class="bt g" onclick="cl('${id}',{target_C:${clStep(c,1)}})">+</button>
  <select onchange="cl('${id}',{mode:this.value})">${clModes(c).map(([k,v])=>`<option value="${k}" ${c.mode==k?'selected':''}>${v}</option>`).join('')}</select>
  <select onchange="cl('${id}',{fan:this.value})">${clFans(c).map(([k,v])=>`<option value="${k}" ${c.fan==k?'selected':''}>Lüfter ${v}</option>`).join('')}</select></div>`:'');}
 if(d.chs)ctl=`<div style="display:flex;flex-direction:column;gap:6px">${d.chs.map(c=>{const cw=PEND[c.id],cc=!ro&&c.online&&!c.locked&&!d.locked;
  return `<div class="row" style="flex-wrap:nowrap"><button class="sw ${c.output?'on':''} ${cw?'wait':''}" style="width:46px;height:46px;font-size:12px" ${cc?'':'disabled'} onclick="cmd('${esc(c.id)}','toggle')">${cw?'…':c.output?'AN':'AUS'}</button><div><b>${esc(c.n)}</b><div class="l">${c.apower!=null?fmt(c.apower,1,'W'):''}</div></div></div>`}).join('')}</div>`;
 const btn=d.chs||cov||sen||d.output==null?'':`<button class="sw ${d.output?'on':''} ${w?'wait':''}" ${can?'':'disabled'} onclick="cmd('${esc(d.id)}','toggle')">${w?'…':d.meter_only?'MESS':d.output?'AN':'AUS'}</button>`;
 const tags=[d.appliance?`<span class="tag ${d.appliance.state=='finished'?'g':''}">${esc(d.appliance.label)}</span>`:'',d.fridge_alarm?'<span class="tag r">Kühlgerät-Alarm</span>':'',d.locked?'<span class="tag">🔒 nur Anzeige</span>':''].join('');
 return `<div class="dev ${d.online||sen?'':'off'}"><div><div class="dn">${esc(d.name||d.id)}</div>
 <div class="dm"><span class="dot ${d.online?'on':''}"></span>${smk?(d.online?'Rauchmelder · zuletzt vor ':'Rauchmelder meldet sich nicht mehr · zuletzt vor ')+ago(d.last_seen):sen?'Fühler · zuletzt vor '+ago(d.last_seen):d.online?'online':'offline seit '+ago(d.last_seen)}${d.model?' · '+esc(d.model):''}</div></div>
 ${tags?`<div class="row">${tags}</div>`:''}<div class="dv">${btn}<div class="kv">${kv}</div></div>${ctl}</div>`}
function render(){const ok=S.now-S.last_sync<30;$('stat').className=ok?'':'bad';
 $('stat').textContent=S.last_sync?(ok?'Cloud verbunden':'Cloud nicht erreichbar seit '+ago(S.last_sync))+(S.read_only?' · nur Anzeige':''):'Cloud hat sich noch nicht gemeldet';
 $('scbar').innerHTML=S.read_only?'':(S.scenes||[]).map(x=>`<button class="bt g" onclick="cmd('scene:${x.id}','scene')">${esc(x.name)}</button>`).join('');
 const D=S.devices||[];{const pw=D.reduce((t,d)=>t+(d.apower||0),0),wh=D.reduce((t,d)=>t+(d.wh||0),0);$('sum').innerHTML=D.length?`<div><div class="v">${fmt(pw,0,'W')}</div><div class="l">Leistung jetzt</div></div><div><div class="v">${fmt(wh/1000,2,'kWh')}</div><div class="l">heute</div></div>`:''}
 if(!D.length){$('devs').innerHTML='<div class="empty">Noch keine Geräte – die Pagurus Cloud hat noch nichts übertragen.</div>';}
 else{const g={};D.forEach(d=>(g[d.room||'']=g[d.room||'']||[]).push(d));
  const ks=Object.keys(g).sort((a,b)=>a===''?1:b===''?-1:a.localeCompare(b,'de'));
  $('devs').innerHTML=ks.map(k=>`<h3>${k?esc(k):(ks.length>1?'Ohne Raum':'Alle Geräte')} <span class="l">${g[k].length}</span></h3><div class="devs">${g[k].map(card).join('')}</div>`).join('');}
 const A=S.alerts||[],n=A.filter(x=>!x.ack&&!QUIET.includes(x.kind)).length;$('nb').textContent=n;$('nb').style.display=n?'':'none';
 $('atab').innerHTML=A.length?A.map(x=>`<tr class="${x.ack?'ack':''}"><td style="white-space:nowrap">${new Date(x.ts*1000).toLocaleString('de-DE',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})}</td><td><span class="kind ${esc(x.kind)}">${esc(KIND[x.kind]||x.kind)}</span></td><td><b>${esc(x.name||x.dev)}</b><br>${esc(x.text)}</td></tr>`).join(''):'<tr><td class="empty">Keine Meldungen</td></tr>';
 for(const c of S.cmds||[]){if(PEND[c.dev]===c.id&&c.state!='new'&&c.state!='sent'){delete PEND[c.dev];if(c.state=='error')toast(c.result||'Fehler');else if(c.state=='expired')toast('Cloud hat den Befehl nicht abgeholt');else if(c.dev.startsWith('scene:'))toast('Szene ausgeführt',1)}}}
let busy=false;
async function load(){if(busy||document.hidden)return;busy=true;try{S=await api('state');$('login').style.display='none';render()}catch(e){if(e.message!='login')$('stat').textContent='Portal nicht erreichbar'}finally{busy=false}}
const CLM={cool:'Kühlen',heat:'Heizen',dry:'Entfeuchten',fan:'Lüften',auto:'Automatik'},CLF={auto:'Auto',low:'1',low_mid:'2',mid:'3',mid_high:'4',high:'5'};
function cl(dev,arg){cmd(dev,'climate',null,arg)}
function clModes(s){return Object.entries(CLM).filter(([k])=>!s.modes||s.modes.includes(k))}
function clFans(s){if(!s.fans)return Object.entries(CLF);let n=0;return s.fans.map(k=>[k,k=='auto'?'Auto':String(++n)])}
function clFanTxt(s){const f=clFans(s).find(x=>x[0]==s.fan);return f?f[1]:(s.fan||'–')}
function clStep(s,d){const st=s.step_C||1,mn=s.min_C||16,mx=s.max_C||31;return Math.max(mn,Math.min(mx,Math.round(((s.target_C||24)+d*st)/st)*st))}
async function cmd(dev,act,pos,arg){try{const r=await api('cmd',{dev,act,pos,arg});PEND[dev]=r.id;render();setTimeout(load,800)}catch(e){if(e.message!='login')toast(e.message)}}
$('lf').onsubmit=async e=>{e.preventDefault();try{await api('login',{password:$('pw').value});$('pw').value='';$('login').style.display='none';load()}catch(x){toast(x.message)}};
$('lo').onclick=async()=>{await api('logout',{}).catch(()=>{});location.reload()};
document.querySelectorAll('nav a[data-t]').forEach(a=>a.onclick=()=>{document.querySelectorAll('nav a[data-t]').forEach(x=>x.classList.toggle('a',x===a));document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('a',t.id==a.dataset.t))});
document.addEventListener('visibilitychange',load);
load();setInterval(load,3000);
</script></body></html>
