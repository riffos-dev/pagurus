// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Weboberflaeche Pagurus OS Sprechstelle (ESP32 Audio Kit / ESP32-A1S)
#pragma once
#include <Arduino.h>

const char INDEX_HTML[] PROGMEM = R"HTML(<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RiffOS Sprechstelle</title>
<style>
:root{--bg:#0f1419;--c:#1a2129;--fg:#e6e9ec;--m:#8a96a3;--a:#2f9be0;--on:#3fb950;--e:#f85149;--b:#2a333c}
*{box-sizing:border-box}body{margin:0;font:15px/1.4 system-ui,sans-serif;background:var(--bg);color:var(--fg)}
header{padding:12px 16px;background:var(--c);display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
h1{font-size:18px;margin:0}main{max-width:900px;margin:auto;padding:12px}
nav{display:flex;gap:6px;flex-wrap:wrap}nav a{color:var(--fg);padding:7px 12px;border-radius:6px;background:var(--bg);cursor:pointer}nav a.a{background:var(--a)}
.tab{display:none}.tab.a{display:block}.card{background:var(--c);border-radius:10px;padding:16px;margin:12px 0}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--m);margin:0 0 12px}
.kv{display:grid;grid-template-columns:repeat(auto-fill,minmax(110px,1fr));gap:10px 18px;margin:8px 0}.v{font-size:22px;font-weight:600}.l{font-size:12px;color:var(--m)}
.bt{padding:8px 14px;border:0;border-radius:6px;background:#3a444f;color:#fff;font:inherit;cursor:pointer}.bt.p{background:var(--a)}
.row{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0}.g2{display:grid;grid-template-columns:1fr 1fr;gap:0 10px}.g5{display:grid;grid-template-columns:repeat(5,1fr);gap:0 10px}
@media(max-width:600px){.g2,.g5{grid-template-columns:1fr 1fr}}
label{display:block;font-size:12px;color:var(--m);margin:10px 0 4px}input,select{width:100%;padding:9px;border-radius:6px;border:1px solid var(--b);background:var(--bg);color:var(--fg);font:inherit}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);padding:9px 16px;border-radius:6px;display:none;color:#fff;background:var(--e)}#toast.ok{background:var(--on)}
.warn{color:var(--e)}.ok{color:var(--on)}
table{width:100%;border-collapse:collapse}td{padding:7px 4px;border-top:1px solid var(--b);vertical-align:middle}td.c{font:12px ui-monospace,monospace;color:var(--m);word-break:break-all}
.bar{height:10px;background:var(--bg);border-radius:5px;overflow:hidden}.bar i{display:block;height:100%;background:var(--on);transition:width .2s}
.bn{display:inline-block;min-width:46px;text-align:center;padding:6px 10px;border-radius:6px;background:var(--bg);margin-right:6px}.bn.on{background:var(--on);color:#000}
input[type=range]{padding:0}
</style></head><body>
<header><div style="display:flex;align-items:center;gap:6px"><h1 id="ti">RiffOS Sprechstelle</h1><b style="font-size:10px;background:#d29922;color:#111;border-radius:4px;padding:1px 5px">BETA</b></div><nav><a data-t="h" class="a">Sprechstelle</a><a data-t="w">WLAN</a><a data-t="q">MQTT</a><a data-t="s">System</a></nav></header>
<main>
<section class="tab a" id="h">
<div class="card"><h2>Zustand</h2><div class="kv" id="kv"></div><div id="er" class="warn"></div>
<label>Mikrofon</label><div class="bar"><i id="mb" style="width:0"></i></div><label>Lautsprecher</label><div class="bar"><i id="sb" style="width:0"></i></div></div>
<div class="card"><h2>Klingeltaster</h2><div id="bt"></div>
<div class="l" style="margin-top:8px">Jeder Taster meldet sich in der Pagurus Cloud als eigener Eingang (Taster 1 = Eingang 1 …). In der Cloud unter Kameras → Klingel je Taster eine Klingel mit diesem Gerät anlegen.</div>
<div class="row" id="tb"></div></div>
<div class="card"><h2>Einstellungen</h2>
<div class="g2"><div><label>Lautstärke Lautsprecher <span id="v_vv"></span></label><input type="range" id="v_v" min="0" max="100"></div>
<div><label>Gong beim Klingeln <span id="v_dv"></span></label><input type="range" id="v_d" min="0" max="100"></div></div>
<div class="g2"><div><label>Mikrofon-Verstärkung</label><select id="v_g"></select></div>
<div><label>Mikrofon</label><select id="v_m"><option value="0">auf dem Board (LIN1/RIN1)</option><option value="1">Klinke / LIN2/RIN2</option></select></div></div>
<div class="row" style="align-items:center"><input type="checkbox" id="v_a" style="width:auto"><span>Automatische Pegelregelung (ALC)</span></div>
<div class="row" style="align-items:center"><input type="checkbox" id="v_o" style="width:auto"><span>Gong am Lautsprecher, wenn geklingelt wird</span></div>
<div class="g5" id="pins"></div>
<div class="row" style="align-items:center"><input type="checkbox" id="v_i" style="width:auto"><span>Taster schließt gegen GND (sonst gegen 3,3 V)</span></div>
<label>Wechselsprechen: Mikrofon nach Empfang stumm (ms)</label><input id="v_h" type="number" min="0" max="2000">
<div class="row"><button class="bt p" onclick="saveV()">Speichern</button><button class="bt" onclick="run(()=>rpc('Intercom.Tone'),'Gong')">Gong testen</button></div></div>
</section>
<section class="tab" id="w"><div class="card"><h2>WLAN</h2>
<div id="ws" class="l"></div><label>Netz</label><select id="w_s"></select><button class="bt" style="margin-top:6px" onclick="scan()">Netze suchen</button>
<label>oder Name von Hand (gilt, wenn oben nichts gewählt ist)</label><input id="w_m"><label>Passwort</label><input id="w_p" type="password">
<div class="row"><button class="bt p" onclick="saveW()">Speichern und neu starten</button></div></div></section>
<section class="tab" id="q"><div class="card"><h2>MQTT (Pagurus Cloud)</h2>
<div class="row" style="align-items:center"><input type="checkbox" id="q_e" style="width:auto"><span>MQTT einschalten</span></div>
<label>Server (host:port)</label><input id="q_s" placeholder="192.168.4.102:1883"><label>Benutzer</label><input id="q_u"><label>Passwort</label><input id="q_p" type="password" placeholder="leer = unverändert">
<label>Topic-Präfix</label><input id="q_t"><div id="qs" class="l" style="margin-top:8px"></div>
<div class="row"><button class="bt p" onclick="saveQ()">Speichern</button></div></div></section>
<section class="tab" id="s"><div class="card"><h2>Gerät</h2><label>Name</label><input id="s_n">
<div class="row"><button class="bt p" onclick="saveS()">Speichern</button></div></div>
<div class="card"><h2>Firmware</h2><div id="fv" class="l"></div>
<label>Update-Modus</label><select id="u_m"><option value="check">Nur prüfen und anzeigen</option><option value="auto">Automatisch installieren</option><option value="off">Aus</option></select>
<label>Update-Quelle (update.json)</label><input id="u_u">
<div class="row"><button class="bt" onclick="saveU()">Speichern</button><button class="bt" onclick="chk()">Jetzt prüfen</button><button class="bt p" id="ui" style="display:none" onclick="inst()">Installieren</button><button class="bt" onclick="if(confirm('Neu starten?'))rpc('Shelly.Reboot')">Neu starten</button></div>
<label id="u_fl">Firmware-Datei hochladen</label><input type="file" id="u_f" accept=".bin"><div class="row"><button class="bt" onclick="upl()">Hochladen</button></div></div></section>
</main><div id="toast"></div>
<script>
const $=i=>document.getElementById(i);
let S=null,C=null,I=null;
const GP=[-1,36,19,23,18,13,5,22,39,34,4,2,12,14,15];
const KEY={36:'KEY1',13:'KEY2',19:'KEY3',23:'KEY4',18:'KEY5',5:'KEY6'};
function toast(m,ok){const t=$('toast');t.textContent=m;t.className=ok?'ok':'';t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',3000)}
async function rpc(m,p){const r=await fetch('/rpc',{method:'POST',body:JSON.stringify({id:1,method:m,params:p||{}})});const j=await r.json();if(j.error)throw new Error(j.error.message);return j.result}
async function run(f,ok){try{await f();if(ok)toast(ok,1)}catch(e){toast(e.message)}}
const kv=a=>a.map(([l,v])=>`<div><div class="v">${v}</div><div class="l">${l}</div></div>`).join('');
const esc=t=>String(t==null?'':t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const ago=s=>s<90?s+' s':s<5400?Math.round(s/60)+' min':Math.round(s/3600)+' h';
function render(){
 $('kv').innerHTML=kv([['Codec',esc(I.codec.toUpperCase())+(I.ok?' ✓':'')],['Gegenstelle',I.session?esc(I.peer):'–'],['Sprechen',{idle:'frei',listen:'Tablet spricht',speak:'draußen spricht'}[I.talk]],['Pakete ein/aus',I.rx_pkts+' / '+I.tx_pkts],['verloren',I.lost],['zuletzt',I.last_button?'Taster '+I.last_button+' vor '+ago(I.last_button_ago_s):'–']]);
 $('er').textContent=I.error||'';$('mb').style.width=I.mic_peak+'%';$('sb').style.width=I.spk_peak+'%';
 $('bt').innerHTML=I.buttons.map((b,i)=>`<span class="bn ${b?'on':''}">${i+1}${C&&C['intercom:0'].pins[i]<0?' –':''}</span>`).join('');
 const wi=S.wifi;$('ws').textContent=wi.sta_ip?`Verbunden mit ${wi.ssid} · ${wi.sta_ip}${wi.fallback?' (Ersatz-IP, DHCP fehlt)':''} · ${wi.rssi} dBm`:'Nicht verbunden'+(wi.ap?' – Zugangspunkt aktiv':'');
 $('qs').textContent=S.mqtt.connected?'MQTT verbunden':'MQTT nicht verbunden – Klingeln erreicht die Cloud nicht';
 const u=S.sys;$('fv').innerHTML=`Version ${C?C._ver:''} · Laufzeit ${Math.floor(u.uptime/3600)} h ${Math.floor(u.uptime%3600/60)} min · RAM frei ${Math.round(u.ram_free/1024)} KB`+(u.available_updates&&u.available_updates.stable?` · <b>neu: ${u.available_updates.stable.version}</b>`:'')+(u.upd_error?` · <span class="warn">${u.upd_error}</span>`:'');
 $('ui').style.display=u.available_updates&&u.available_updates.stable?'':'none'}
async function load(){try{S=await rpc('Shelly.GetStatus');I=S['intercom:0'];render()}catch(e){}}
async function cfg(){C=await rpc('Shelly.GetConfig');const i=await rpc('Shelly.GetDeviceInfo');C._ver=i.ver;$('ti').textContent=i.name||'RiffOS Sprechstelle';
 $('u_fl').textContent=`Firmware-Datei hochladen (${i.variant}.bin)`;const v=C['intercom:0'];
 $('v_v').value=v.vol;$('v_d').value=v.ding_vol;$('v_g').innerHTML=[0,1,2,3,4,5,6,7,8].map(g=>`<option value="${g}">+${g*3} dB</option>`).join('');$('v_g').value=v.mic_gain;
 $('v_m').value=v.mic_in;$('v_a').checked=v.alc;$('v_o').checked=v.ding;$('v_i').checked=v.inv;$('v_h').value=v.hold_ms;sl();
 $('pins').innerHTML=v.pins.map((p,i)=>`<div><label>Taster ${i+1}</label><select id="v_p${i}">${GP.map(g=>`<option value="${g}" ${g==p?'selected':''}>${g<0?'– aus –':'GPIO '+g+(KEY[g]?' ('+KEY[g]+')':'')}</option>`).join('')}</select></div>`).join('');
 $('tb').innerHTML=v.pins.map((p,i)=>`<button class="bt" onclick="run(()=>rpc('Intercom.Ring',{id:${i}}),'Klingel ${i+1} gemeldet')">Taster ${i+1} testen</button>`).join('');
 $('s_n').value=C.sys.device.name||'';
 $('q_e').checked=C.mqtt.enable;$('q_s').value=C.mqtt.server||'';$('q_u').value=C.mqtt.user||'';$('q_t').value=C.mqtt.topic_prefix||'';
 $('u_m').value=C.update.mode;$('u_u').value=C.update.url;$('w_m').value=C.wifi.sta.ssid||''}
function sl(){$('v_vv').textContent=$('v_v').value+' %';$('v_dv').textContent=$('v_d').value+' %'}
$('v_v').oninput=$('v_d').oninput=sl;
function saveV(){const c={vol:+$('v_v').value,ding_vol:+$('v_d').value,mic_gain:+$('v_g').value,mic_in:+$('v_m').value,alc:$('v_a').checked,ding:$('v_o').checked,inv:$('v_i').checked,hold_ms:+$('v_h').value,pins:[0,1,2,3].map(i=>+$('v_p'+i).value)};
 run(async()=>{await rpc('Intercom.SetConfig',{config:c});await cfg();load()},'Gespeichert')}
function scan(){run(async()=>{const r=await rpc('WiFi.Scan');const seen=new Set();$('w_s').innerHTML='<option value="">– Netz wählen –</option>'+r.results.sort((a,b)=>b.rssi-a.rssi).filter(x=>x.ssid&&!seen.has(x.ssid)&&seen.add(x.ssid)).map(x=>`<option>${x.ssid}</option>`).join('')})}
function saveW(){const s=($('w_s').value||$('w_m').value).trim();if(!s)return toast('Netz wählen oder Namen eintragen');if(!confirm(`Mit „${s}“ verbinden? Das Gerät startet danach neu.`))return;run(()=>rpc('WiFi.SetConfig',{config:{sta:{ssid:s,pass:$('w_p').value}}}),'Gespeichert – Neustart')}
function saveQ(){const c={enable:$('q_e').checked,server:$('q_s').value,user:$('q_u').value,topic_prefix:$('q_t').value};if($('q_p').value)c.pass=$('q_p').value;run(()=>rpc('MQTT.SetConfig',{config:c}),'Gespeichert')}
function saveS(){run(async()=>{await rpc('Sys.SetConfig',{config:{device:{name:$('s_n').value}}});await cfg()},'Gespeichert')}
function saveU(){run(()=>rpc('Sys.SetConfig',{config:{update:{mode:$('u_m').value,url:$('u_u').value}}}),'Gespeichert')}
function chk(){run(async()=>{const r=await rpc('Shelly.CheckForUpdate');await load();toast(r.stable?'Neu: '+r.stable.version:'Firmware ist aktuell',1)})}
function upl(){const f=$('u_f').files[0];if(!f)return toast('Datei wählen');const fd=new FormData();fd.append('f',f);toast('Lade hoch …',1);
 fetch('/update',{method:'POST',body:fd}).then(r=>r.text().then(t=>toast(t,r.ok))).catch(e=>toast(e.message))}
function inst(){if(confirm('Update installieren? Das Gerät startet danach neu.'))run(()=>rpc('Shelly.Update'),'Update läuft …')}
document.querySelectorAll('nav a').forEach(a=>a.onclick=()=>{document.querySelectorAll('nav a').forEach(x=>x.classList.toggle('a',x===a));document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('a',t.id==a.dataset.t));if(a.dataset.t=='w'&&!$('w_s').options.length)scan()});
cfg().then(load);setInterval(load,1000);
</script></body></html>)HTML";
