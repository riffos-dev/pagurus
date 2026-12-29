// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Weboberflaeche Pagurus OS Bluetooth-Bruecke (ESP32): Shelly BLU / BTHome und Victron an die Pagurus Cloud
#pragma once
#include <Arduino.h>

const char INDEX_HTML[] PROGMEM = R"HTML(<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RiffOS Bluetooth-Brücke</title>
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
.row{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0}.g2{display:grid;grid-template-columns:1fr 1fr;gap:0 10px}
@media(max-width:600px){.g2{grid-template-columns:1fr}}
label{display:block;font-size:12px;color:var(--m);margin:10px 0 4px}input,select{width:100%;padding:9px;border-radius:6px;border:1px solid var(--b);background:var(--bg);color:var(--fg);font:inherit}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);padding:9px 16px;border-radius:6px;display:none;color:#fff;background:var(--e)}#toast.ok{background:var(--on)}
.warn{color:var(--e)}.ok{color:var(--on)}
table{width:100%;border-collapse:collapse}td{padding:7px 4px;border-top:1px solid var(--b);vertical-align:middle}td.c{font:12px ui-monospace,monospace;color:var(--m);word-break:break-all}
</style></head><body>
<header><div style="display:flex;align-items:center;gap:6px"><h1 id="ti">RiffOS Bluetooth-Brücke</h1><b style="font-size:10px;background:#d29922;color:#111;border-radius:4px;padding:1px 5px">BETA</b></div><nav><a data-t="h" class="a">Geräte</a><a data-t="f">Gefunden</a><a data-t="v">Victron</a><a data-t="w">WLAN</a><a data-t="q">MQTT</a><a data-t="s">System</a></nav></header>
<main>
<section class="tab a" id="h">
<div class="card"><div id="st" class="l"></div></div>
<div id="dv"></div>
<div class="card" id="ed" style="display:none"><h2 id="ed_h">Gerät</h2>
<div class="g2"><div><label>Bluetooth-Adresse</label><input id="e_a" readonly></div><div><label>Name (in der Cloud, wenn dort keiner vergeben ist)</label><input id="e_n"></div></div>
<label>BTHome-Schlüssel (nur bei verschlüsselten Geräten, 32 Hex-Zeichen)</label><input id="e_k" type="password">
<div class="row"><button class="bt p" onclick="saveE()">Speichern</button><button class="bt" onclick="$('ed').style.display='none'">Abbrechen</button></div></div>
</section>
<section class="tab" id="f"><div class="card"><h2>Gehörte BTHome-Geräte, nicht übernommen</h2>
<table id="sn"></table><div id="sn0" class="l">Noch nichts gehört.</div>
<div class="row"><button class="bt" onclick="run(()=>rpc('BleBridge.Scan',{duration:8}),'Frage 8 s lang nach Namen …')">Namen abfragen</button></div>
<div class="l" style="margin-top:8px">Unverschlüsselte Geräte mit genug Empfang übernimmt die Brücke selbst (siehe unten). Verschlüsselte brauchen den Schlüssel aus der Shelly-App bzw. der Fühler-Firmware.</div></div>
<div class="card"><h2>Einstellungen</h2>
<div class="row" style="align-items:center"><input type="checkbox" id="c_a" style="width:auto"><span>Neue unverschlüsselte BTHome-Geräte selbst übernehmen</span></div>
<label>… ab Empfang (dBm)</label><input id="c_r" type="number" min="-110" max="-30">
<div class="row" style="align-items:center"><input type="checkbox" id="c_v" style="width:auto"><span>Victron (Instant Readout) an die Cloud weitergeben</span></div>
<div class="row"><button class="bt p" onclick="saveC()">Speichern</button></div>
<h2 style="margin-top:16px">Ignoriert</h2><table id="ig"></table><div id="ig0" class="l">Keine.</div></div></section>
<section class="tab" id="v"><div class="card"><h2>Victron in Reichweite</h2><table id="vc"></table><div id="vc0" class="l">Noch kein Victron-Gerät gehört (Instant Readout in VictronConnect einschalten).</div>
<div class="l" style="margin-top:8px">Die Brücke gibt die Werbung weiter, entschlüsselt wird in der Pagurus Cloud: dort unter Victron den Schlüssel je Gerät eintragen.</div></div></section>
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
let S=null,C=null,B=null,E=null;
function toast(m,ok){const t=$('toast');t.textContent=m;t.className=ok?'ok':'';t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',3000)}
async function rpc(m,p){const r=await fetch('/rpc',{method:'POST',body:JSON.stringify({id:1,method:m,params:p||{}})});const j=await r.json();if(j.error)throw new Error(j.error.message);return j.result}
async function run(f,ok){try{await f();if(ok)toast(ok,1)}catch(e){toast(e.message)}}
const kv=a=>a.map(([l,v])=>`<div><div class="v">${v}</div><div class="l">${l}</div></div>`).join('');
const esc=t=>String(t==null?'':t).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ago=s=>s<90?s+' s':s<5400?Math.round(s/60)+' min':Math.round(s/3600)+' h';
// BTHome-Objekt -> [Beschriftung, Einheit, Stellen] bzw. [Beschriftung, wahr, falsch]
const OB={2:['Temperatur','°C',1],3:['Feuchte','%',0],4:['Luftdruck','hPa',1],5:['Helligkeit','lx',0],8:['Taupunkt','°C',1],9:['Zähler','',0],10:['Energie','kWh',3],11:['Leistung','W',1],12:['Spannung','V',2],13:['PM2,5','µg/m³',0],14:['PM10','µg/m³',0],18:['CO₂','ppm',0],19:['VOC','µg/m³',0],20:['Bodenfeuchte','%',0],
 46:['Feuchte','%',0],47:['Bodenfeuchte','%',0],61:['Zähler','',0],62:['Zähler','',0],63:['Drehung','°',1],64:['Abstand','mm',0],65:['Abstand','m',1],67:['Strom','A',3],68:['Wind','m/s',1],69:['Temperatur','°C',1],70:['UV-Index','',1],74:['Spannung','V',1],87:['Temperatur','°C',0],88:['Temperatur','°C',1],94:['Richtung','°',0],95:['Regen','mm',1],100:['Licht','',0]};
const OBB={15:['Schalter','an','aus'],16:['Strom','an','aus'],17:['Öffnung','offen','zu'],21:['Batterie','schwach','ok'],22:['Laden','ja','nein'],26:['Tür','offen','zu'],27:['Garagentor','offen','zu'],32:['Nässe','nass','trocken'],33:['Bewegung','ja','nein'],34:['Bewegt','ja','nein'],35:['Anwesend','ja','nein'],41:['Rauch','Alarm','ok'],43:['Sabotage','ja','nein'],44:['Vibration','ja','nein'],45:['Fenster','offen','zu']};
function val(x){const b=OBB[x.obj];if(b||typeof x.v=='boolean')return[(b?b[0]:'Objekt 0x'+x.obj.toString(16))+(x.idx?' '+(x.idx+1):''),b?(x.v?b[1]:b[2]):(x.v?'ja':'nein')];
 const o=OB[x.obj]||['Objekt 0x'+x.obj.toString(16),'',2];return[o[0]+(x.idx?' '+(x.idx+1):''),dez(x.v,o[2])+(o[1]?' '+o[1]:'')]}
function render(){const D=B.devices||[];
 $('st').textContent=`${D.length} Geräte · Suche ${B.scan} · gehört: ${B.bthome_rx} BTHome, ${B.victron_rx} Victron von ${B.adv} Werbungen`+(B.drops?` · ${B.drops} verworfen`:'')+` · an die Cloud: ${B.sent} Werte, ${B.events} Ereignisse`+(B.presence?` · Anwesenheit: ${B.presence} Geräte auf der Liste, ${B.presence_hits}× gemeldet`:'');
 $('dv').innerHTML=D.length?D.map(d=>`<div class="card"><h2>${esc(d.name||d.model||'BTHome')} · ${esc(d.addr)}</h2>
  <div class="kv">${kv((d.values||[]).map(val).concat([['Batterie',d.battery!=null?d.battery+' %':'–'],['Empfang',d.rssi!=null?d.rssi+' dBm':'–']]))}</div>
  <div class="l">${d.age_s!=null?'zuletzt vor '+ago(d.age_s):'noch nichts empfangen'}${d.model?' · '+esc(d.model):''}${d.ad_name&&d.ad_name!=d.model?' · „'+esc(d.ad_name)+'“':''}${d.fw?' · Firmware '+esc(d.fw):''} · ${d.packets} Pakete${d.errors?', '+d.errors+' Fehler':''}${d.encrypted?' · verschlüsselt'+(d.key_set?'':' – <span class="warn">Schlüssel fehlt</span>'):''}${d.error?` · <span class="warn">${esc(d.error)}</span>`:''} · Komponente bthomedevice:${d.id}</div>
  <div class="row"><button class="bt" onclick="edit('${d.addr}')">Name / Schlüssel</button><button class="bt" onclick="del('${d.addr}')">Entfernen</button></div></div>`).join(''):'<div class="card"><div class="l">Noch kein Gerät übernommen. Unter „Gefunden“ stehen die Geräte in Reichweite.</div></div>';
 const N=B.seen_list||[];$('sn0').style.display=N.length?'none':'';
 $('sn').innerHTML=N.map(x=>`<tr><td class="c">${esc(x.addr)}</td><td class="l">${esc(x.model||x.name||'')} ${x.rssi} dBm · ${x.packets} Pakete · vor ${ago(x.age_s)}${x.encrypted?' · verschlüsselt':''}</td><td style="text-align:right;white-space:nowrap"><button class="bt p" onclick="add('${x.addr}',${x.encrypted})">Übernehmen</button> <button class="bt" onclick="ign('${x.addr}')">Ignorieren</button></td></tr>`).join('');
 const I=B.config.ignored||[];$('ig0').style.display=I.length?'none':'';
 $('ig').innerHTML=I.map(a=>`<tr><td class="c">${esc(a)}</td><td style="text-align:right"><button class="bt" onclick="unign('${a}')">Wieder zulassen</button></td></tr>`).join('');
 const V=B.victron_list||[];$('vc0').style.display=V.length?'none':'';
 $('vc').innerHTML=V.map(x=>`<tr><td class="c">${esc(x.addr)}</td><td class="l">Modell ${esc(x.model_id)} · Art ${x.mode} · ${x.rssi} dBm · vor ${ago(x.age_s)} · ${x.sent}× weitergegeben</td></tr>`).join('');
 const wi=S.wifi;$('ws').textContent=wi.sta_ip?`Verbunden mit ${wi.ssid} · ${wi.sta_ip}${wi.fallback?' (Ersatz-IP, DHCP fehlt)':''} · ${wi.rssi} dBm`:'Nicht verbunden'+(wi.ap?' – Zugangspunkt aktiv':'');
 $('qs').textContent=S.mqtt.connected?'MQTT verbunden':'MQTT nicht verbunden';
 const u=S.sys;$('fv').innerHTML=`Version ${C?C._ver:''} · Laufzeit ${Math.floor(u.uptime/3600)} h ${Math.floor(u.uptime%3600/60)} min · RAM frei ${Math.round(u.ram_free/1024)} KB`+(u.available_updates&&u.available_updates.stable?` · <b>neu: ${u.available_updates.stable.version}</b>`:'')+(u.upd_error?` · <span class="warn">${u.upd_error}</span>`:'');
 $('ui').style.display=u.available_updates&&u.available_updates.stable?'':'none'}
function edit(a,isAdd){const d=(B.devices||[]).find(x=>x.addr==a)||{};E={addr:a,add:!!isAdd};$('ed_h').textContent=isAdd?'Gerät übernehmen':'Gerät bearbeiten';$('e_a').value=a;$('e_n').value=d.name||'';$('e_k').value='';
 $('e_k').placeholder=d.key_set?'gesetzt – leer = unverändert':'nicht gesetzt';document.querySelector('nav a[data-t=h]').click();$('ed').style.display='';$('ed').scrollIntoView({behavior:'smooth'})}
function saveE(){const p={addr:E.addr,name:$('e_n').value.trim()};if(E.add)p.add=true;if($('e_k').value.trim())p.key=$('e_k').value.trim();run(async()=>{await rpc('BleBridge.SetDevice',p);$('ed').style.display='none';load()},'Gespeichert')}
function add(a,enc){if(enc)return edit(a,true);run(async()=>{await rpc('BleBridge.SetDevice',{addr:a,add:true});load()},'Übernommen')}
function del(a){if(confirm(a+' entfernen? Die Brücke ignoriert das Gerät danach (unter „Gefunden“ wieder zulassen).'))run(async()=>{await rpc('BleBridge.SetDevice',{addr:a,delete:true,ignore:true});await cfg();load()},'Entfernt')}
function ign(a){run(async()=>{await rpc('BleBridge.SetDevice',{addr:a,delete:true,ignore:true});await cfg();load()},'Ignoriert')}
function unign(a){run(async()=>{await rpc('BleBridge.SetDevice',{addr:a,unignore:true});await cfg();load()},'Wieder zugelassen')}
function saveC(){run(async()=>{await rpc('BleBridge.SetConfig',{config:{auto_add:$('c_a').checked,min_rssi:+$('c_r').value||-85,victron:$('c_v').checked}});await cfg()},'Gespeichert')}
async function load(){try{S=await rpc('Shelly.GetStatus');B=await rpc('BleBridge.GetStatus');render()}catch(e){}}
async function cfg(){C=await rpc('Shelly.GetConfig');const i=await rpc('Shelly.GetDeviceInfo');C._ver=i.ver;$('ti').textContent=i.name||'RiffOS Bluetooth-Brücke';
 $('u_fl').textContent=`Firmware-Datei hochladen (${i.variant}.bin)`;
 const b=C.blebridge;$('c_a').checked=b.auto_add;$('c_r').value=b.min_rssi;$('c_v').checked=b.victron;
 $('s_n').value=C.sys.device.name||'';
 $('q_e').checked=C.mqtt.enable;$('q_s').value=C.mqtt.server||'';$('q_u').value=C.mqtt.user||'';$('q_t').value=C.mqtt.topic_prefix||'';
 $('u_m').value=C.update.mode;$('u_u').value=C.update.url;$('w_m').value=C.wifi.sta.ssid||''}
function scan(){run(async()=>{const r=await rpc('WiFi.Scan');const seen=new Set();$('w_s').innerHTML='<option value="">– Netz wählen –</option>'+r.results.sort((a,b)=>b.rssi-a.rssi).filter(x=>x.ssid&&!seen.has(x.ssid)&&seen.add(x.ssid)).map(x=>`<option>${esc(x.ssid)}</option>`).join('')})}
function saveW(){const s=($('w_s').value||$('w_m').value).trim();if(!s)return toast('Netz wählen oder Namen eintragen');if(!confirm(`Mit „${s}“ verbinden? Das Gerät startet danach neu.`))return;run(()=>rpc('WiFi.SetConfig',{config:{sta:{ssid:s,pass:$('w_p').value}}}),'Gespeichert – Neustart')}
function saveQ(){const c={enable:$('q_e').checked,server:$('q_s').value,user:$('q_u').value,topic_prefix:$('q_t').value};if($('q_p').value)c.pass=$('q_p').value;run(()=>rpc('MQTT.SetConfig',{config:c}),'Gespeichert')}
function saveS(){run(async()=>{await rpc('Sys.SetConfig',{config:{device:{name:$('s_n').value}}});await cfg()},'Gespeichert')}
function saveU(){run(()=>rpc('Sys.SetConfig',{config:{update:{mode:$('u_m').value,url:$('u_u').value}}}),'Gespeichert')}
function chk(){run(async()=>{const r=await rpc('Shelly.CheckForUpdate');await load();toast(r.stable?'Neu: '+r.stable.version:'Firmware ist aktuell',1)})}
function upl(){const f=$('u_f').files[0];if(!f)return toast('Datei wählen');const fd=new FormData();fd.append('f',f);toast('Lade hoch …',1);
 fetch('/update',{method:'POST',body:fd}).then(r=>r.text().then(t=>toast(t,r.ok))).catch(e=>toast(e.message))}
function inst(){if(confirm('Update installieren? Das Gerät startet danach neu.'))run(()=>rpc('Shelly.Update'),'Update läuft …')}
document.querySelectorAll('nav a').forEach(a=>a.onclick=()=>{document.querySelectorAll('nav a').forEach(x=>x.classList.toggle('a',x===a));document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('a',t.id==a.dataset.t));if(a.dataset.t=='w'&&!$('w_s').options.length)scan()});
cfg().then(load);setInterval(load,3000);
</script></body></html>)HTML";
