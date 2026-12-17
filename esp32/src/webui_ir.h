// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Weboberflaeche Pagurus OS IR-Sender (ESP32)
#pragma once
#include <Arduino.h>

const char INDEX_HTML[] PROGMEM = R"HTML(<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RiffOS IR</title>
<style>
:root{--bg:#0f1419;--c:#1a2129;--fg:#e6e9ec;--m:#8a96a3;--a:#2f9be0;--on:#3fb950;--e:#f85149;--b:#2a333c;--o:#f0883e}
*{box-sizing:border-box}body{margin:0;font:15px/1.4 system-ui,sans-serif;background:var(--bg);color:var(--fg)}
header{padding:12px 16px;background:var(--c);display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
h1{font-size:18px;margin:0}main{max-width:900px;margin:auto;padding:12px}
nav{display:flex;gap:6px;flex-wrap:wrap}nav a{color:var(--fg);padding:7px 12px;border-radius:6px;background:var(--bg);cursor:pointer}nav a.a{background:var(--a)}
.tab{display:none}.tab.a{display:block}.card{background:var(--c);border-radius:10px;padding:16px;margin:12px 0}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--m);margin:0 0 12px}
.kv{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:10px 18px}.v{font-size:20px;font-weight:600}.l{font-size:12px;color:var(--m)}
.bt{padding:8px 14px;border:0;border-radius:6px;background:#3a444f;color:#fff;font:inherit;cursor:pointer}.bt.p{background:var(--a)}.bt.on{background:var(--on)}.bt.hot{background:var(--e)}
.row{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0}.g2{display:grid;grid-template-columns:2fr 1fr;gap:0 10px}
label{display:block;font-size:12px;color:var(--m);margin:10px 0 4px}input,select{width:100%;padding:9px;border-radius:6px;border:1px solid var(--b);background:var(--bg);color:var(--fg);font:inherit}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);padding:9px 16px;border-radius:6px;display:none;color:#fff;background:var(--e)}#toast.ok{background:var(--on)}
.warn{color:var(--e)}.ok{color:var(--on)}.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px;background:var(--m)}.dot.y{background:var(--on)}.dot.n{background:var(--e)}
table{width:100%;border-collapse:collapse}td{padding:7px 4px;border-top:1px solid var(--b);vertical-align:middle}td.c{font:12px ui-monospace,monospace;color:var(--m);word-break:break-all}
textarea{width:100%;padding:9px;border-radius:6px;border:1px solid var(--b);background:var(--bg);color:var(--fg);font:12px ui-monospace,monospace;min-height:60px}
.g3{display:grid;grid-template-columns:2fr 3fr 1fr 1fr;gap:0 10px}@media(max-width:600px){.g3{grid-template-columns:1fr 1fr}}
</style></head><body>
<header><div style="display:flex;align-items:center;gap:6px"><h1 id="ti">RiffOS IR</h1><b style="font-size:10px;background:#d29922;color:#111;border-radius:4px;padding:1px 5px">BETA</b></div><nav><a data-t="h" class="a">IR</a><a data-t="d">Anschluss</a><a data-t="w">WLAN</a><a data-t="q">MQTT</a><a data-t="s">System</a></nav></header>
<main>
<section class="tab a" id="h">
<div class="card"><h2>Senden</h2>
<div class="g3"><div><label>Protokoll</label><select id="x_p"></select></div><div><label id="x_vl">Wert (Hex)</label><input id="x_v" placeholder="0x20DF10EF"></div>
<div><label>Bits</label><input id="x_b" type="number" min="1" max="64" placeholder="Std."></div><div><label>Wdh.</label><input id="x_r" type="number" min="0" max="20" placeholder="Std."></div></div>
<label>oder kompletter Code</label><input id="x_c" placeholder="NEC:0x20DF10EF · RAW:38:9000,4500,560,… · PRONTO:0000 006D …">
<div class="row"><button class="bt p" onclick="sendX()">Senden</button><button class="bt" onclick="toForm(codeX())">Als Taste speichern</button></div>
<div id="x_st" class="l"></div></div>
<div class="card"><h2>Tasten</h2><table id="lst"></table><div id="lst0" class="l">Noch keine Tasten gespeichert.</div></div>
<div class="card" id="rc_c" style="display:none"><h2>Empfangen (zum Anlernen)</h2><table id="rc"></table><div id="rc0" class="l">Fernbedienung auf den Empfänger richten und Taste drücken.</div>
<div class="row"><button class="bt" onclick="run(()=>rpc('IR.ClearRecent').then(load))">Liste leeren</button></div></div>
<div class="card" id="ed"><h2 id="ed_h">Neue Taste</h2><input type="hidden" id="e_i">
<div class="g2"><div><label>Name</label><input id="e_n" placeholder="TV Power"></div><div><label>Art</label><select id="e_t"><option value="button">Taste</option><option value="switch">Schalter (switch:&lt;id&gt;)</option><option value="fan">Deckenventilator (fan:&lt;id&gt;)</option></select></div></div>
<div id="e_cd"><label>Code (Taste) bzw. Ein-Code</label><textarea id="e_1"></textarea>
<label>Aus-Code (nur Schalter; leer = Ein-Code schaltet um)</label><textarea id="e_2"></textarea></div>
<div id="e_fan" style="display:none"><div class="l" style="margin-top:8px">Felder leer lassen, wenn die Fernbedienung die Taste nicht hat. <b>↓</b> übernimmt den zuletzt empfangenen Code (Taste an der Original-Fernbedienung drücken).</div><div id="e_ff"></div></div>
<div class="row"><button class="bt p" onclick="saveE()">Speichern</button><button class="bt" onclick="clrE()">Leeren</button><button class="bt" id="e_ts" onclick="run(()=>rpc('IR.Send',{code:$('e_1').value}),'Gesendet')">Code testen</button></div></div>
</section>
<section class="tab" id="d"><div class="card"><h2>Anschluss</h2>
<div class="g2"><div><label>IR-Diode (Sender) GPIO</label><input id="d_tx" type="number" min="0" max="39"><div class="row" style="align-items:center;margin:6px 0 0"><input type="checkbox" id="d_inv" style="width:auto"><span class="l">Signal invertieren (Treiber aktiv low)</span></div></div><div><label>IR-Empfänger GPIO (-1 = keiner)</label><input id="d_rx" type="number" min="-1" max="39"></div></div>
<label>Wiederholungen (0 = Standard des Protokolls)</label><input id="d_rp" type="number" min="0" max="20">
<div class="l">ESP32 DevKit: Sender GPIO4 (D4), Empfänger z. B. GPIO14 oder 34. D1 mini: Sender GPIO14 (D5), Empfänger z. B. GPIO4 (D2) oder GPIO5 (D1). Pin-Änderung startet neu.</div>
<div class="row"><button class="bt p" onclick="saveD()">Speichern</button></div></div></section>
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
<div class="card" id="ax" style="display:none"><h2>Alexa (lokal)</h2><label>Modus</label><select id="a_m"><option value="off">Aus</option><option value="hue">Hue (Philips-Bridge)</option></select>
<div id="a_d" class="l" style="margin-top:8px"></div>
<div class="row"><button class="bt p" onclick="saveAx()">Speichern</button></div>
<div class="l">Danach „Alexa, suche Geräte“. Echo und IR-Sender müssen im selben Netz sein. Als Lampen erscheinen Schalter und Ventilatorlicht; bei nur einer heißt sie wie das Gerät.</div></div>
<div class="card"><h2>Firmware</h2><div id="fv" class="l"></div>
<label>Update-Modus</label><select id="u_m"><option value="check">Nur prüfen und anzeigen</option><option value="auto">Automatisch installieren</option><option value="off">Aus</option></select>
<label>Update-Quelle (update.json)</label><input id="u_u">
<div class="row"><button class="bt" onclick="saveU()">Speichern</button><button class="bt" onclick="chk()">Jetzt prüfen</button><button class="bt p" id="ui" style="display:none" onclick="inst()">Installieren</button><button class="bt" onclick="if(confirm('Neu starten?'))rpc('Shelly.Reboot')">Neu starten</button></div>
<label id="u_fl">Firmware-Datei hochladen</label><input type="file" id="u_f" accept=".bin"><div class="row"><button class="bt" onclick="upl()">Hochladen</button></div></div></section>
</main><div id="toast"></div>
<script>
const $=i=>document.getElementById(i);
const dez=(v,d)=>(+v).toLocaleString('de-DE',{minimumFractionDigits:d,maximumFractionDigits:d});
const f1=(v,u)=>v==null?'–':dez(v,1)+' '+u;
let S=null,C=null;
function toast(m,ok){const t=$('toast');t.textContent=m;t.className=ok?'ok':'';t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',3000)}
async function rpc(m,p){const r=await fetch('/rpc',{method:'POST',body:JSON.stringify({id:1,method:m,params:p||{}})});const j=await r.json();if(j.error)throw new Error(j.error.message);return j.result}
async function run(f,ok){try{await f();if(ok)toast(ok,1)}catch(e){toast(e.message)}}
const kv=a=>a.map(([l,v])=>`<div><div class="v">${v}</div><div class="l">${l}</div></div>`).join('');
const esc=t=>String(t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let P=[];
const FK=[['power','An/Aus (Umschalter)'],['up','Stufe + (Plus)'],['down','Stufe − (Minus)'],['off','Aus'],['s1','Stufe 1'],['s2','Stufe 2'],['s3','Stufe 3'],['s4','Stufe 4'],['s5','Stufe 5'],['s6','Stufe 6'],['light','Licht (Umschalten)'],['light_on','Licht an'],['light_off','Licht aus'],['rev','Drehrichtung']];
function buildFan(){$('e_ff').innerHTML=`<label>Anzahl Stufen (nur bei Plus/Minus-Fernbedienung)</label><input id="f_n" type="number" min="1" max="10" value="3">`+FK.map(([k,l])=>`<label>${l}</label><div style="display:flex;gap:6px"><input id="f_${k}" style="font:12px ui-monospace,monospace"><button class="bt" title="zuletzt empfangen" onclick="learn('${k}')">↓</button><button class="bt" title="testen" onclick="tst('${k}')">▶</button></div>`).join('')}
function learn(k){const r=S&&S['ir:0']&&S['ir:0'].recent;if(!r||!r.length)return toast(S&&S['ir:0']&&S['ir:0'].rx_pin>=0?'Noch nichts empfangen':'Kein Empfänger eingerichtet (Reiter Anschluss)');$('f_'+k).value=r[0].code;toast('Übernommen: '+r[0].code,1)}
function tst(k){const c=$('f_'+k).value.trim();if(!c)return toast('Feld leer');run(()=>rpc('IR.Send',{code:c}),'Gesendet')}
function eType(){const f=$('e_t').value=='fan';$('e_fan').style.display=f?'':'none';$('e_cd').style.display=f?'none':'';$('e_ts').style.display=f?'none':''}
function fan(id,q){run(async()=>{await rpc('Fan.Set',Object.assign({id},q));load()})}
function fanX(m,id){run(async()=>{await rpc(m,{id});load()})}
function codeX(){const c=$('x_c').value.trim();if(c)return c;const p=$('x_p').value,v=$('x_v').value.trim();if(!v)return '';
 if(p=='RAW'||p=='PRONTO')return p+':'+v;let r=p+':'+v;if($('x_b').value||$('x_r').value)r+=':'+($('x_b').value||(P.find(x=>x.name==p)||{}).bits||'');if($('x_r').value)r+=':'+$('x_r').value;return r}
function sendX(){const c=codeX();if(!c)return toast('Code eingeben');run(async()=>{await rpc('IR.Send',{code:c});$('x_st').textContent='Gesendet: '+c;load()})}
function pSel(){const p=$('x_p').value,x=P.find(y=>y.name==p)||{};$('x_vl').textContent=p=='RAW'?'kHz:Puls,Pause,… (µs)':p=='PRONTO'?'Pronto-Hex':x.state?'Zustand (Hex-Bytes)':'Wert (Hex)';
 $('x_v').placeholder=p=='RAW'?'38:9000,4500,560,560,…':p=='PRONTO'?'0000 006D 0022 0002 …':x.state?'11DA2700C5…':'0x20DF10EF';$('x_b').placeholder=x.bits||'–'}
function toForm(c,e){e=e||{};$('e_i').value=e.id==null?'':e.id;$('e_n').value=e.name||'';$('e_t').value=e.type||'button';$('e_1').value=e.code1||c||'';$('e_2').value=e.code2||'';const cd=e.codes||{};FK.forEach(([k])=>$('f_'+k).value=cd[k]||'');$('f_n').value=cd.n||3;eType();
 $('ed_h').textContent=e.id==null?'Neue Taste':'Taste bearbeiten (id '+e.id+')';$('ed').scrollIntoView({behavior:'smooth'})}
function clrE(){toForm('')}
function saveE(){const id=$('e_i').value,q={name:$('e_n').value,type:$('e_t').value};if(q.type=='fan'){q.codes={};FK.forEach(([k])=>q.codes[k]=$('f_'+k).value.trim());q.steps=+$('f_n').value||3}else{q.code1=$('e_1').value.trim();q.code2=$('e_2').value.trim()}
 run(async()=>{if(id==='')await rpc('IR.Add',q);else await rpc('IR.Update',Object.assign({id:+id},q));clrE();await cfg();load()},'Gespeichert')}
function delE(id){if(confirm('Taste löschen?'))run(async()=>{await rpc('IR.Delete',{id});await cfg();load()})}
function snd(id,on){run(async()=>{await rpc('IR.Send',on==null?{id}:{id,on});load()},'Gesendet')}
function render(){const d=S['ir:0']||{},E=(C&&C['ir:0'].entries)||[];
 $('x_st').innerHTML=(d.last?`Zuletzt: <code>${esc(d.last.code)}</code> vor ${d.last.ago_s} s · `:'')+`gesendet ${d.sent||0}`+(d.failed?` · <span class="warn">Fehler ${d.failed}: ${esc(d.last_error||'')}</span>`:'');
 $('lst0').style.display=E.length?'none':'';
 $('lst').innerHTML=E.map(e=>{if(e.type=='fan'){const f=S['fan:'+e.id]||{},n=f.speeds||0,c=e.codes||{};let b=c.off?`<button class="bt${f.speed===0?' p':''}" onclick="fan(${e.id},{speed:0})">Aus</button> `:'';
  if('output' in f&&(!f.relative||n>1))for(let i=1;i<=n;i++)b+=`<button class="bt${f.speed===i?' on':''}" onclick="fan(${e.id},{speed:${i}})">${i}</button> `;
  if(f.relative){if(c.power)b+=`<button class="bt${f.speed&&'output' in f?' on':''}" onclick="fanX('Fan.Toggle',${e.id})">⏻</button> `;if(c.down)b+=`<button class="bt" onclick="fanX('Fan.Down',${e.id})">−</button> `;if(c.up)b+=`<button class="bt" onclick="fanX('Fan.Up',${e.id})">+</button> `;b+='<br style="margin:4px">'}
  if('light' in f)b+=`<button class="bt${f.light?' on':''}" title="Licht" onclick="fanX('Fan.LightToggle',${e.id})">💡</button> `;
  if('reverse' in f)b+=`<button class="bt" title="Drehrichtung" onclick="fanX('Fan.Reverse',${e.id})">⇄</button> `;
  if(f.light_toggle)b+=`<button class="bt" title="Licht umschalten" onclick="fanX('Fan.LightToggle',${e.id})">💡</button> `;
  return `<tr><td><b>${esc(e.name||'Ventilator '+e.id)}</b><div class="l">fan:${e.id} · ${'output' in f?(f.speed?'<span class="ok">Stufe '+f.speed+'</span>':'aus'):'nur umschaltbar'}${'light' in f?' · Licht '+(f.light?'an':'aus'):''}${f.source=='remote'?' · Fernbedienung':''}</div></td><td colspan="2" style="text-align:right">${b}<button class="bt" onclick='toForm("",${JSON.stringify(e).replace(/'/g,"&#39;")})'>✎</button> <button class="bt" onclick="delE(${e.id})">✕</button></td></tr>`}
  const sw=e.type=='switch',st=sw&&S['switch:'+e.id]?S['switch:'+e.id].output:null;
  return `<tr><td><b>${esc(e.name||'Taste '+e.id)}</b><div class="l">${sw?'switch:'+e.id+' · '+(st?'<span class="ok">ein</span>':'aus'):'Taste'}</div></td><td class="c">${esc(e.code1)}${e.code2?'<br>'+esc(e.code2):''}</td>
  <td style="white-space:nowrap;text-align:right">${sw?`<button class="bt${st?' on':''}" onclick="snd(${e.id},true)">Ein</button> <button class="bt" onclick="snd(${e.id},false)">Aus</button>`:`<button class="bt p" onclick="snd(${e.id})">Senden</button>`}
  <button class="bt" onclick='toForm("",${JSON.stringify(e).replace(/'/g,"&#39;")})'>✎</button> <button class="bt" onclick="delE(${e.id})">✕</button></td></tr>`}).join('');
 $('rc_c').style.display=d.rx_pin>=0?'':'none';const R=d.recent||[];$('rc0').style.display=R.length?'none':'';
 $('rc').innerHTML=R.map(r=>`<tr><td class="c">${esc(r.code)}</td><td class="l" style="white-space:nowrap">vor ${r.ago_s} s</td><td style="white-space:nowrap;text-align:right"><button class="bt" onclick='run(()=>rpc("IR.Send",{code:${JSON.stringify(r.code)}}),"Gesendet")'>Senden</button> <button class="bt p" onclick='toForm(${JSON.stringify(r.code)})'>Speichern</button></td></tr>`).join('');
 const wi=S.wifi;$('ws').textContent=wi.sta_ip?`Verbunden mit ${wi.ssid} · ${wi.sta_ip}${wi.fallback?' (Ersatz-IP, DHCP fehlt)':''} · ${wi.rssi} dBm${wi.bssid?' · AP '+wi.bssid:''}${wi.ap_switches?' · '+wi.ap_switches+'× AP ohne Netz gemieden':''}`:'Nicht verbunden'+(wi.ap?' – Zugangspunkt aktiv':'');
 $('qs').textContent=S.mqtt.connected?'MQTT verbunden':'MQTT nicht verbunden';
 const u=S.sys;$('fv').innerHTML=`Version ${C?C._ver:''} · Laufzeit ${Math.floor(u.uptime/3600)} h ${Math.floor(u.uptime%3600/60)} min · RAM frei ${Math.round(u.ram_free/1024)} KB`+(u.available_updates&&u.available_updates.stable?` · <b>neu: ${u.available_updates.stable.version}</b>`:'')+(u.upd_error?` · <span class="warn">${u.upd_error}</span>`:'');
 $('ui').style.display=u.available_updates&&u.available_updates.stable?'':'none'}
async function load(){try{S=await rpc('Shelly.GetStatus');const g=await rpc('IR.GetStatus');S['ir:0']=g;render()}catch(e){}}
async function cfg(){C=await rpc('Shelly.GetConfig');const i=await rpc('Shelly.GetDeviceInfo');C._ver=i.ver;$('ti').textContent=i.name||'RiffOS IR';
 $('u_fl').textContent=`Firmware-Datei hochladen (${i.variant}.bin)`;const d=C['ir:0'];
 $('d_tx').value=d.tx_pin;$('d_inv').checked=!!d.tx_inverted;$('d_rx').value=d.rx_pin;$('d_rp').value=d.repeats;
 $('s_n').value=C.sys.device.name||'';
 $('q_e').checked=C.mqtt.enable;$('q_s').value=C.mqtt.server||'';$('q_u').value=C.mqtt.user||'';$('q_t').value=C.mqtt.topic_prefix||'';
 $('u_m').value=C.update.mode;$('u_u').value=C.update.url;$('w_m').value=C.wifi.sta.ssid||''}
function saveD(){run(async()=>{const r=await rpc('IR.SetConfig',{config:{tx_pin:+$('d_tx').value,tx_inverted:$('d_inv').checked,rx_pin:$('d_rx').value===''?-1:+$('d_rx').value,repeats:+$('d_rp').value||0}});if(r.restart_required){toast('Gespeichert – Neustart',1);setTimeout(()=>location.reload(),6000)}else{toast('Gespeichert',1);await cfg()}})}
function scan(){run(async()=>{const r=await rpc('WiFi.Scan');const seen=new Set();$('w_s').innerHTML='<option value="">– Netz wählen –</option>'+r.results.sort((a,b)=>b.rssi-a.rssi).filter(x=>x.ssid&&!seen.has(x.ssid)&&seen.add(x.ssid)).map(x=>`<option>${x.ssid}</option>`).join('')})}
function saveW(){const s=($('w_s').value||$('w_m').value).trim();if(!s)return toast('Netz wählen oder Namen eintragen');if(!confirm(`Mit „${s}“ verbinden? Das Gerät startet danach neu.`))return;run(()=>rpc('WiFi.SetConfig',{config:{sta:{ssid:s,pass:$('w_p').value}}}),'Gespeichert – Neustart')}
function saveQ(){const c={enable:$('q_e').checked,server:$('q_s').value,user:$('q_u').value,topic_prefix:$('q_t').value};if($('q_p').value)c.pass=$('q_p').value;run(()=>rpc('MQTT.SetConfig',{config:c}),'Gespeichert')}
async function showAx(){try{const a=await rpc('Alexa.GetStatus');$('ax').style.display='';if(document.activeElement!==$('a_m'))$('a_m').value=a.mode;const g=a.diag||{};
 $('a_d').innerHTML=(a.devices.length?'Lampen: '+a.devices.map(x=>esc(x.name)).join(', '):'<span class="warn">Keine Schalter oder Ventilatorlicht angelegt</span>')+(a.mode!='off'?` · ${a.active?'<span class="ok">aktiv</span>':'nicht aktiv'} · Suchen ${g.searches||0}, beantwortet ${g.answered||0}, geschaltet ${g.controls||0}`+(g.last?` · zuletzt: ${esc(g.last)} (vor ${g.last_ago} s)`:''):'')}catch(e){}}
function saveAx(){run(async()=>{await rpc('Alexa.SetConfig',{config:{mode:$('a_m').value}});await showAx()},'Gespeichert')}
function saveS(){run(async()=>{await rpc('Sys.SetConfig',{config:{device:{name:$('s_n').value}}});await cfg();showAx()},'Gespeichert')}
function saveU(){run(()=>rpc('Sys.SetConfig',{config:{update:{mode:$('u_m').value,url:$('u_u').value}}}),'Gespeichert')}
function chk(){run(async()=>{const r=await rpc('Shelly.CheckForUpdate');await load();toast(r.stable?'Neu: '+r.stable.version:'Firmware ist aktuell',1)})}
function upl(){const f=$('u_f').files[0];if(!f)return toast('Datei wählen');const fd=new FormData();fd.append('f',f);toast('Lade hoch …',1);
 fetch('/update',{method:'POST',body:fd}).then(r=>r.text().then(t=>toast(t,r.ok))).catch(e=>toast(e.message))}
function inst(){if(confirm('Update installieren? Das Gerät startet danach neu.'))run(()=>rpc('Shelly.Update'),'Update läuft …')}
document.querySelectorAll('nav a').forEach(a=>a.onclick=()=>{document.querySelectorAll('nav a').forEach(x=>x.classList.toggle('a',x===a));document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('a',t.id==a.dataset.t));if(a.dataset.t=='w'&&!$('w_s').options.length)scan();if(a.dataset.t=='s')showAx()});
$('x_p').onchange=pSel;$('e_t').onchange=eType;buildFan();
rpc('IR.Protocols').then(r=>{P=r.protocols;$('x_p').innerHTML=P.map(x=>`<option${x.name=='NEC'?' selected':''}>${x.name}</option>`).join('');pSel()}).catch(()=>{});
cfg().then(load);showAx();setInterval(load,3000);
</script></body></html>)HTML";
