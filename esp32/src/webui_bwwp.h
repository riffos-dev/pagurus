// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Weboberflaeche Pagurus OS Brauchwasser-Waermepumpe (Modbus RTU, ESP32/ESP32-S3)
#pragma once
#include <Arduino.h>

const char INDEX_HTML[] PROGMEM = R"HTML(<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RiffOS Warmwasser-WP</title>
<style>
:root{--bg:#0f1419;--c:#1a2129;--fg:#e6e9ec;--m:#8a96a3;--a:#2f9be0;--on:#3fb950;--e:#f85149;--w:#d29922;--b:#2a333c}
*{box-sizing:border-box}body{margin:0;font:15px/1.4 system-ui,sans-serif;background:var(--bg);color:var(--fg)}
header{padding:12px 16px;background:var(--c);display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
h1{font-size:18px;margin:0}main{max-width:900px;margin:auto;padding:12px}
nav{display:flex;gap:6px;flex-wrap:wrap}nav a{color:var(--fg);padding:7px 12px;border-radius:6px;background:var(--bg);cursor:pointer}nav a.a{background:var(--a)}
.tab{display:none}.tab.a{display:block}.card{background:var(--c);border-radius:10px;padding:16px;margin:12px 0}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--m);margin:0 0 12px}
.kv{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:10px 18px;margin:8px 0}.v{font-size:22px;font-weight:600}.l{font-size:12px;color:var(--m)}
.big{font-size:44px;font-weight:700}
.bt{padding:8px 14px;border:0;border-radius:6px;background:#3a444f;color:#fff;font:inherit;cursor:pointer}.bt.p{background:var(--a)}.bt.on{background:var(--on)}
.row{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0;align-items:center}.g2{display:grid;grid-template-columns:1fr 1fr;gap:0 10px}.g3{display:grid;grid-template-columns:repeat(3,1fr);gap:0 10px}
@media(max-width:600px){.g2,.g3{grid-template-columns:1fr}}
label{display:block;font-size:12px;color:var(--m);margin:10px 0 4px}input,select{width:100%;padding:9px;border-radius:6px;border:1px solid var(--b);background:var(--bg);color:var(--fg);font:inherit}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);padding:9px 16px;border-radius:6px;display:none;color:#fff;background:var(--e)}#toast.ok{background:var(--on)}
.warn{color:var(--e)}.ok{color:var(--on)}
.pill{display:inline-block;padding:3px 10px;border-radius:12px;background:var(--bg);color:var(--m);font-size:13px;margin:2px}.pill.on{background:var(--on);color:#fff}
table{width:100%;border-collapse:collapse}td{padding:6px 4px;border-top:1px solid var(--b);vertical-align:middle}td.c{font:12px ui-monospace,monospace;color:var(--m)}
td input{width:90px;padding:6px}
</style></head><body>
<header><div style="display:flex;align-items:center;gap:6px"><h1 id="ti">RiffOS Warmwasser-WP</h1><b style="font-size:10px;background:#d29922;color:#111;border-radius:4px;padding:1px 5px">BETA</b></div><nav><a data-t="h" class="a">Wärmepumpe</a><a data-t="p">Parameter</a><a data-t="m">Modbus</a><a data-t="w">WLAN</a><a data-t="q">MQTT</a><a data-t="s">System</a></nav></header>
<main>
<section class="tab a" id="h">
<div class="card"><h2 id="st_h">Speicher</h2>
<div class="row" style="gap:24px"><div><div class="big" id="t2">–</div><div class="l">Speicher (T2)</div></div><div><div class="v" id="t1">–</div><div class="l">Verdampfer (T1)</div></div><div><div class="v" id="ts">–</div><div class="l">Soll</div></div></div>
<div id="rel"></div><div id="inf" class="l" style="margin-top:8px"></div></div>
<div class="card"><h2>Bedienung</h2>
<div class="g3"><div><label>Solltemperatur °C</label><input id="c_t" type="number" min="5" max="62"></div>
<div><label>Betriebsart</label><select id="c_m"><option value="0">Aus</option><option value="1">Nur Wärmepumpe</option><option value="2">Nur Heizstab</option><option value="3">WP + Heizstab</option><option value="4">Kessel</option><option value="5">WP + Kessel</option></select></div>
<div><label>PV-Modus</label><select id="c_pv"><option value="0">Aus</option><option value="1">Nur WP</option><option value="2">Nur Heizstab</option><option value="3">WP + Heizstab</option></select></div></div>
<div class="g3"><div><label>PV-Soll WP °C</label><input id="c_pw" type="number" min="5" max="62"></div><div><label>PV-Soll Heizstab °C</label><input id="c_pe" type="number" min="5" max="62"></div>
<div><label>Ferien</label><select id="c_f"><option value="0">Aus</option><option value="1">1 Woche</option><option value="2">2 Wochen</option><option value="3">3 Wochen</option><option value="4">3 Tage</option><option value="5">Manuell (Tage)</option></select></div></div>
<div class="row"><button class="bt p" onclick="saveC()">Übernehmen</button><button class="bt" id="bb" onclick="boost()">Boost</button></div>
<div id="wr" class="l"></div></div>
</section>
<section class="tab" id="p"><div class="card"><h2>Holding-Register</h2><div id="pa" class="l"></div>
<table id="pt"></table><div class="row"><button class="bt" onclick="regs(1)">Neu lesen</button>
<label style="margin:0;display:flex;gap:6px;align-items:center;width:auto"><input type="checkbox" id="pf" style="width:auto">Gesperrte Register schreiben (Abtauung, Lüftertyp, Modbus)</label></div></div>
<div class="card"><h2>Input-Register</h2><table id="it"></table></div>
<div class="card"><h2>Roh lesen</h2><div class="g3"><div><label>Funktion</label><select id="r_f"><option value="4">4 Input</option><option value="3">3 Holding</option></select></div>
<div><label>Register</label><input id="r_r" type="number" value="0"></div><div><label>Anzahl</label><input id="r_n" type="number" value="10" min="1" max="60"></div></div>
<div class="row"><button class="bt" onclick="raw()">Lesen</button></div><div id="r_o" class="l" style="font-family:ui-monospace,monospace"></div></div>
</section>
<section class="tab" id="m"><div class="card"><h2>Modbus RTU</h2><div id="ms" class="l"></div>
<div class="g3"><div><label>Adresse am Gerät</label><input id="b_a" type="number" min="1" max="247"></div>
<div><label>Baudrate</label><select id="b_b"><option>19200</option><option>9600</option></select></div>
<div><label>Parität</label><select id="b_p"><option value="0">keine (8N2)</option><option value="1">ungerade (8O1)</option><option value="2">gerade (8E1)</option></select></div></div>
<div class="g3"><div><label>TX-Pin (zu DI)</label><input id="b_tx" type="number"></div><div><label>RX-Pin (von RO)</label><input id="b_rx" type="number"></div>
<div><label>DE/RE-Pin (-1 = automatisch)</label><input id="b_de" type="number" min="-1"></div></div>
<div class="g3"><div><label>Abfrage alle (s)</label><input id="b_iv" type="number" min="1"></div><div><label>Timeout (ms)</label><input id="b_to" type="number" min="50" max="2000"></div>
<div><label>Adressversatz</label><select id="b_of"><option value="0">0 (Liste = Protokolladresse)</option><option value="-1">-1 (Liste zählt ab 1)</option><option value="1">+1</option></select></div></div>
<div class="row"><button class="bt p" onclick="saveB()">Speichern</button><button class="bt" onclick="scanB()">Suchen</button></div>
<div class="l">Suchen probiert 19200/9600 mit allen Paritäten und Adressen 1–10.</div></div></section>
<section class="tab" id="w"><div class="card"><h2>WLAN</h2>
<div id="ws" class="l"></div><label>Netz</label><select id="w_s"></select><button class="bt" style="margin-top:6px" onclick="scan()">Netze suchen</button>
<label>oder Name von Hand (gilt, wenn oben nichts gewählt ist)</label><input id="w_m"><label>Passwort</label><input id="w_p" type="password">
<div class="row"><button class="bt p" onclick="saveW()">Speichern und neu starten</button></div></div></section>
<section class="tab" id="q"><div class="card"><h2>MQTT (optional)</h2>
<div class="row"><input type="checkbox" id="q_e" style="width:auto"><span>MQTT einschalten</span></div>
<label>Server (host:port)</label><input id="q_s" placeholder="192.168.0.10:1883"><label>Benutzer</label><input id="q_u"><label>Passwort</label><input id="q_p" type="password" placeholder="leer = unverändert">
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
let S=null,C=null,B=null,ed=false;
function toast(m,ok){const t=$('toast');t.textContent=m;t.className=ok?'ok':'';t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',3500)}
async function rpc(m,p){const r=await fetch('/rpc',{method:'POST',body:JSON.stringify({id:1,method:m,params:p||{}})});const j=await r.json();if(j.error)throw new Error(j.error.message);return j.result}
async function run(f,ok){try{await f();if(ok)toast(ok,1)}catch(e){toast(e.message)}}
const esc=t=>String(t==null?'':t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const MODE=['Aus','Nur WP','Nur Heizstab','WP + Heizstab','Kessel','WP + Kessel'];
const pill=(on,t)=>on==null?'':`<span class="pill${on?' on':''}">${t}</span>`;
const bits=v=>v==null?'–':'0x'+v.toString(16).toUpperCase().padStart(4,'0')+(v?' (Bits '+[...Array(16).keys()].filter(i=>v>>i&1).join(',')+')':'');
function render(){const b=B;
 $('t2').textContent=b.tC!=null?dez(b.tC,1)+' °C':'–';$('t1').textContent=b.evap_C!=null?dez(b.evap_C,1)+' °C':'–';$('ts').textContent=b.target_C!=null?b.target_C+' °C':'–';
 $('st_h').innerHTML=b.online?'Speicher · <span class="ok">verbunden</span>':'Speicher · <span class="warn">keine Verbindung</span>';
 $('rel').innerHTML=pill(b.compressor,'Verdichter')+pill(b.heater,'Heizstab')+pill(b.boiler,'Kessel')+pill(b.fan,'Lüfter')+pill(b.valve,'Magnetventil')+pill(b.condenser,'Kondensator')+pill(b.pv_in,'PV-Signal')+pill(b.pressostat,'Pressostat')+pill(b.boost,'Boost');
 $('inf').innerHTML=[b.mode_id!=null?'Betriebsart '+(MODE[b.mode_id]||b.mode_id):'',b.clock?'Uhr Gerät '+b.clock:'',b.fw?'Regler-FW '+b.fw:'',b.fan_v!=null&&b.fan_v>0?'EC-Lüfter '+dez(b.fan_v,1)+' V':'',
  b.rest_days!=null?'Resttage '+b.rest_days:'','Status '+bits(b.status),'Alarm '+(b.alarm?'<span class="warn">'+bits(b.alarm)+'</span>':bits(b.alarm)),
  b.age_s!=null?'Stand vor '+b.age_s+' s':'',b.error?'<span class="warn">'+esc(b.error)+'</span>':''].filter(x=>x).join(' · ');
 $('bb').className='bt'+(b.boost?' on':'');$('bb').textContent=b.boost?'Boost aus':'Boost';
 $('wr').innerHTML=b.write_allowed===false?'<span class="warn">Am Gerät ist „ModbusAllowWrite“ aus – Schreiben wird abgelehnt (Servicemenü).</span>':'';
 if(!ed){if(b.target_C!=null)$('c_t').value=b.target_C;if(b.mode_id!=null)$('c_m').value=b.mode_id;if(b.pv_mode!=null)$('c_pv').value=b.pv_mode;if(b.pv_hp_C!=null)$('c_pw').value=b.pv_hp_C;if(b.pv_el_C!=null)$('c_pe').value=b.pv_el_C;if(b.holiday!=null)$('c_f').value=b.holiday}
 $('ms').innerHTML=(b.online?'<span class="ok">Verbunden</span>':'<span class="warn">Keine Verbindung</span>')+` · Abfragen ok ${b.reads_ok}, Fehler ${b.reads_failed}`+(b.error?' · <span class="warn">'+esc(b.error)+'</span>':'');
 const wi=S.wifi;$('ws').textContent=wi.sta_ip?`Verbunden mit ${wi.ssid} · ${wi.sta_ip}${wi.fallback?' (Ersatz-IP, DHCP fehlt)':''} · ${wi.rssi} dBm`:'Nicht verbunden'+(wi.ap?' – Zugangspunkt aktiv':'');
 $('qs').textContent=S.mqtt.connected?'MQTT verbunden':'MQTT nicht verbunden';
 const u=S.sys;$('fv').innerHTML=`Version ${C?C._ver:''} · Laufzeit ${Math.floor(u.uptime/3600)} h ${Math.floor(u.uptime%3600/60)} min · RAM frei ${Math.round(u.ram_free/1024)} KB`+(u.available_updates&&u.available_updates.stable?` · <b>neu: ${u.available_updates.stable.version}</b>`:'')+(u.upd_error?` · <span class="warn">${u.upd_error}</span>`:'');
 $('ui').style.display=u.available_updates&&u.available_updates.stable?'':'none'}
document.querySelectorAll('#h input,#h select').forEach(x=>{x.onfocus=()=>ed=true;x.onchange=()=>ed=true});
function saveC(){const p={target_C:+$('c_t').value,mode:+$('c_m').value,pv_mode:+$('c_pv').value,pv_hp_C:+$('c_pw').value,pv_el_C:+$('c_pe').value,holiday:+$('c_f').value};
 run(async()=>{B=await rpc('BWWP.Set',p);ed=false;render()},'Übernommen')}
function boost(){run(async()=>{B=await rpc('BWWP.Set',{boost:!B.boost});render()},'Gesendet')}
async function regs(f){try{const r=await rpc('BWWP.GetRegs',{refresh:!!f});
 $('pa').textContent=r.age_s!=null?'Gelesen vor '+r.age_s+' s':'Noch nicht gelesen';
 $('pt').innerHTML='<tr><td class="l">Reg</td><td class="l">Parameter</td><td class="l">Wert</td><td class="l">Neu</td><td></td></tr>'+r.holding.map(x=>`<tr><td class="c">${x.reg}</td><td>${esc(x.label)}<div class="l">${esc(x.key)} · ${x.min}–${x.max}${x.guard?' · gesperrt':''}</div></td><td><b>${x.value??'–'}</b></td><td><input id="hr${x.reg}" type="number" min="${x.min}" max="${x.max}"></td><td><button class="bt" onclick="wr(${x.reg})">Schreiben</button></td></tr>`).join('');
 const N={0:'DI1 Pressostat',1:'DI2 PV-Signal',7:'T1 Verdampfer (×0,1 °C)',8:'T2 Speicher (×0,1 °C)',9:'Relais 1 Verdichter',10:'Relais 2 Heizstab',11:'Relais 3 Kessel',12:'Relais 4 Magnetventil',13:'Relais 6 Kondensator',14:'Relais 7 Lüfter',15:'DA0 0–10 V (×0,01 V)',16:'Status (Bits)',17:'Resttage',18:'Alarm (Bits)',119:'Regler-FW (×0,1)'};
 $('it').innerHTML=Object.entries(r.input).map(([k,v])=>`<tr><td class="c">${k}</td><td>${N[k]||''}</td><td><b>${v}</b></td></tr>`).join('')}catch(e){toast(e.message)}}
function wr(reg){const v=$('hr'+reg).value;if(v==='')return toast('Wert eintragen');run(async()=>{await rpc('BWWP.WriteReg',{reg,value:+v,force:$('pf').checked});$('hr'+reg).value='';await regs()},'Geschrieben')}
function raw(){run(async()=>{const r=await rpc('BWWP.ReadRaw',{fc:+$('r_f').value,reg:+$('r_r').value,n:+$('r_n').value});const a=+$('r_r').value;$('r_o').innerHTML=r.values.map((v,i)=>`${a+i}: ${v}`).join('<br>')})}
function fillB(){const c=C['bwwp:0'];$('b_a').value=c.addr;$('b_b').value=c.baud;$('b_p').value=c.parity;$('b_tx').value=c.tx;$('b_rx').value=c.rx;$('b_de').value=c.de;$('b_iv').value=c.interval_s;$('b_to').value=c.timeout_ms;$('b_of').value=c.reg_offset}
function saveB(){const c={addr:+$('b_a').value,baud:+$('b_b').value,parity:+$('b_p').value,tx:+$('b_tx').value,rx:+$('b_rx').value,de:+$('b_de').value,interval_s:+$('b_iv').value,timeout_ms:+$('b_to').value,reg_offset:+$('b_of').value};
 run(async()=>{await rpc('BWWP.SetConfig',{config:c});await cfg()},'Gespeichert')}
function scanB(){toast('Suche läuft (bis ~20 s) …',1);run(async()=>{const r=await rpc('BWWP.Scan');await cfg();toast(`Gefunden: Adresse ${r.addr}, ${r.baud} Baud, Parität ${['keine','ungerade','gerade'][r.parity]}`+(r.tC!=null?`, Speicher ${dez(r.tC,1)} °C`:''),1)})}
async function load(){try{S=await rpc('Shelly.GetStatus');B=S['bwwp:0'];render()}catch(e){}}
async function cfg(){C=await rpc('Shelly.GetConfig');const i=await rpc('Shelly.GetDeviceInfo');C._ver=i.ver;$('ti').textContent=i.name||'RiffOS Warmwasser-WP';
 $('u_fl').textContent=`Firmware-Datei hochladen (${i.variant}.bin)`;fillB();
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
document.querySelectorAll('nav a').forEach(a=>a.onclick=()=>{document.querySelectorAll('nav a').forEach(x=>x.classList.toggle('a',x===a));document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('a',t.id==a.dataset.t));if(a.dataset.t=='w'&&!$('w_s').options.length)scan();if(a.dataset.t=='p')regs()});
cfg().then(load);setInterval(load,3000);
</script></body></html>)HTML";
