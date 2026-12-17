// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Weboberflaeche Pagurus OS Tuya-BLE-Gateway (ESP32)
#pragma once
#include <Arduino.h>

const char INDEX_HTML[] PROGMEM = R"HTML(<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RiffOS Tuya-BLE</title>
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
</style></head><body>
<header><div style="display:flex;align-items:center;gap:6px"><h1 id="ti">RiffOS Tuya-BLE</h1><b style="font-size:10px;background:#d29922;color:#111;border-radius:4px;padding:1px 5px">BETA</b></div><nav><a data-t="h" class="a">Fühler</a><a data-t="w">WLAN</a><a data-t="q">MQTT</a><a data-t="s">System</a></nav></header>
<main>
<section class="tab a" id="h">
<div id="dv"></div>
<div class="card"><h2>Gefundene Tuya-Bluetooth-Geräte</h2><div id="ph" class="l"></div><table id="sn"></table><div id="sn0" class="l">Noch nichts gefunden.</div>
<div class="row"><button class="bt" onclick="run(()=>rpc('TuyaBle.Scan'),'Suche läuft …')">Suchen</button><button class="bt p" onclick="run(()=>rpc('TuyaBle.Poll'),'Abfrage läuft …')">Jetzt abfragen</button></div></div>
<div class="card" id="ed"><h2 id="ed_h">Fühler einrichten</h2>
<div class="g2"><div><label>Platz</label><select id="e_i"><option value="0">0</option><option value="1">1</option><option value="2">2</option><option value="3">3</option></select></div><div><label>Name</label><input id="e_n" placeholder="TH5 Bad"></div></div>
<div class="g2"><div><label>Bluetooth-Adresse (leer = über UUID finden)</label><input id="e_m" placeholder="a4:c1:38:12:34:56"></div><div><label>UUID (Tuya-Cloud, leer = aus der Werbung)</label><input id="e_u"></div></div>
<div class="g2"><div><label>Device-ID (Tuya-Cloud „id“)</label><input id="e_d"></div><div><label>Local Key (Tuya-Cloud „local_key“)</label><input id="e_k" type="password" placeholder="leer = unverändert"></div></div>
<div class="g2"><div><label>SecKey (neuere Firmware, holt die Pagurus Cloud per Tuya-App-Login)</label><input id="e_s" type="password" placeholder="leer = unverändert"></div><div></div></div>
<div class="g5"><div><label>DP Temperatur</label><input id="e_tp" type="number" min="0" max="255"></div><div><label>÷</label><input id="e_tv" type="number" step="any"></div>
<div><label>DP Feuchte</label><input id="e_hp" type="number" min="0" max="255"></div><div><label>÷</label><input id="e_hv" type="number" step="any"></div>
<div><label>DP Batterie %</label><input id="e_bp" type="number" min="0" max="255"></div></div>
<div class="l" style="margin-top:6px">Standard: DP 1 Temperatur ÷ 10, DP 2 Feuchte ÷ 1, DP 4 Batterie. Die zuletzt empfangenen Datenpunkte stehen oben in der Fühlerkarte.</div>
<label>Abfrage alle (Sekunden, mindestens 30)</label><input id="e_iv" type="number" min="30" max="65535">
<div class="row"><button class="bt p" onclick="saveE()">Speichern und abfragen</button><button class="bt" onclick="delE()">Platz leeren</button></div></div>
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
const dez=(v,d)=>(+v).toLocaleString('de-DE',{minimumFractionDigits:d,maximumFractionDigits:d});
let S=null,C=null,T=null;
function toast(m,ok){const t=$('toast');t.textContent=m;t.className=ok?'ok':'';t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',3000)}
async function rpc(m,p){const r=await fetch('/rpc',{method:'POST',body:JSON.stringify({id:1,method:m,params:p||{}})});const j=await r.json();if(j.error)throw new Error(j.error.message);return j.result}
async function run(f,ok){try{await f();if(ok)toast(ok,1)}catch(e){toast(e.message)}}
const kv=a=>a.map(([l,v])=>`<div><div class="v">${v}</div><div class="l">${l}</div></div>`).join('');
const esc=t=>String(t==null?'':t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const ago=s=>s<90?s+' s':s<5400?Math.round(s/60)+' min':Math.round(s/3600)+' h';
function render(){const D=T.devices||[];
 $('dv').innerHTML=D.length?D.map(d=>`<div class="card"><h2>${esc(d.name||'Fühler '+d.id)} · ${esc(d.addr||'Adresse unbekannt')}</h2>
  <div class="kv">${kv([['Temperatur',d.temperature?dez(d.temperature.tC,1)+' °C':'–'],['Feuchte',d.humidity?dez(d.humidity.rh,0)+' %':'–'],['Batterie',d.battery!=null?d.battery+' %':'–'],['Empfang',d.rssi?d.rssi+' dBm':'–']])}</div>
  <div class="l">${d.age_s!=null?'Stand vor '+ago(d.age_s):'noch keine Werte'} · Abfragen ok ${d.reads_ok}, Fehler ${d.reads_failed}${d.fw?' · Firmware '+esc(d.fw):''}${d.error?` · <span class="warn">${esc(d.error)}</span>`:''}</div>
  ${d.dps?`<div class="l">Datenpunkte: <code>${esc(d.dps)}</code></div>`:''}
  <div class="row"><button class="bt" onclick="edit(${d.id})">Bearbeiten</button></div></div>`).join(''):'<div class="card"><h2>Fühler</h2><div class="l">Noch kein Fühler eingerichtet – unten Device-ID und Local Key eintragen.</div></div>';
 $('ph').textContent=(T.phase=='idle'?'Bereit':T.phase.startsWith('poll')?'Frage ab …':T.phase=='scan'?'Suche …':T.phase)+(T.last_run_s!=null?' · letzte Abfrage vor '+ago(T.last_run_s):'')+' · alle '+T.interval_s+' s';
 const N=T.seen||[];$('sn0').style.display=N.length?'none':'';
 $('sn').innerHTML=N.map(x=>`<tr><td class="c">${esc(x.addr)}${x.uuid?'<br>UUID '+esc(x.uuid):''}</td><td class="l">${x.rssi} dBm · ${x.bound?'gekoppelt':'nicht gekoppelt'} · Prot. ${x.proto} · vor ${ago(x.ago_s)}</td><td style="text-align:right"><button class="bt" onclick='take(${JSON.stringify(x)})'>Übernehmen</button></td></tr>`).join('');
 const wi=S.wifi;$('ws').textContent=wi.sta_ip?`Verbunden mit ${wi.ssid} · ${wi.sta_ip}${wi.fallback?' (Ersatz-IP, DHCP fehlt)':''} · ${wi.rssi} dBm`:'Nicht verbunden'+(wi.ap?' – Zugangspunkt aktiv':'');
 $('qs').textContent=S.mqtt.connected?'MQTT verbunden':'MQTT nicht verbunden';
 const u=S.sys;$('fv').innerHTML=`Version ${C?C._ver:''} · Laufzeit ${Math.floor(u.uptime/3600)} h ${Math.floor(u.uptime%3600/60)} min · RAM frei ${Math.round(u.ram_free/1024)} KB`+(u.available_updates&&u.available_updates.stable?` · <b>neu: ${u.available_updates.stable.version}</b>`:'')+(u.upd_error?` · <span class="warn">${u.upd_error}</span>`:'');
 $('ui').style.display=u.available_updates&&u.available_updates.stable?'':'none'}
function edit(i){const d=(C.tuyable.devices||[])[i]||{};$('e_i').value=i;$('e_n').value=d.name||'';$('e_m').value=d.mac||'';$('e_u').value=d.uuid||'';$('e_d').value=d.device_id||'';
 $('e_k').value='';$('e_k').placeholder=d.key_set?'gesetzt – leer = unverändert':'fehlt';$('e_s').value='';$('e_s').placeholder=d.sec_key_set?'gesetzt – leer = unverändert':'nicht gesetzt';$('e_tp').value=d.temp_dp??1;$('e_tv').value=d.temp_div??10;$('e_hp').value=d.hum_dp??2;$('e_hv').value=d.hum_div??1;$('e_bp').value=d.bat_dp??4;
 $('ed').scrollIntoView({behavior:'smooth'})}
function take(x){$('e_m').value=x.addr;if(x.uuid&&!$('e_u').value)$('e_u').value=x.uuid;$('ed').scrollIntoView({behavior:'smooth'})}
function saveE(){const c={name:$('e_n').value.trim(),mac:$('e_m').value.trim(),uuid:$('e_u').value.trim(),device_id:$('e_d').value.trim(),temp_dp:+$('e_tp').value,temp_div:+$('e_tv').value||10,hum_dp:+$('e_hp').value,hum_div:+$('e_hv').value||1,bat_dp:+$('e_bp').value,interval_s:+$('e_iv').value||300};
 if($('e_k').value.trim())c.local_key=$('e_k').value.trim();if($('e_s').value.trim())c.sec_key=$('e_s').value.trim();run(async()=>{await rpc('TuyaBle.SetConfig',{id:+$('e_i').value,config:c});await cfg();load()},'Gespeichert – Abfrage läuft')}
function delE(){if(confirm('Platz '+$('e_i').value+' leeren?'))run(async()=>{await rpc('TuyaBle.SetConfig',{id:+$('e_i').value,config:{delete:true}});await cfg();edit(+$('e_i').value);load()},'Geleert')}
async function load(){try{S=await rpc('Shelly.GetStatus');T=await rpc('TuyaBle.GetStatus');render()}catch(e){}}
async function cfg(){C=await rpc('Shelly.GetConfig');const i=await rpc('Shelly.GetDeviceInfo');C._ver=i.ver;$('ti').textContent=i.name||'RiffOS Tuya-BLE';
 $('u_fl').textContent=`Firmware-Datei hochladen (${i.variant}.bin)`;$('e_iv').value=C.tuyable.interval_s;
 $('s_n').value=C.sys.device.name||'';
 $('q_e').checked=C.mqtt.enable;$('q_s').value=C.mqtt.server||'';$('q_u').value=C.mqtt.user||'';$('q_t').value=C.mqtt.topic_prefix||'';
 $('u_m').value=C.update.mode;$('u_u').value=C.update.url;$('w_m').value=C.wifi.sta.ssid||''}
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
$('e_i').onchange=()=>edit(+$('e_i').value);
cfg().then(()=>{edit(0);load()});setInterval(load,3000);
</script></body></html>)HTML";
