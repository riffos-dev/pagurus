// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Weboberflaeche Pagurus OS Gaesteanzeige 7" (ESP32-8048S070)
#pragma once
#include <Arduino.h>

const char INDEX_HTML[] PROGMEM = R"HTML(<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RiffOS Gästeanzeige</title>
<style>
:root{--bg:#0f1419;--c:#1a2129;--fg:#e6e9ec;--m:#8a96a3;--a:#2f9be0;--on:#3fb950;--e:#f85149;--w:#d29922;--b:#2a333c}
*{box-sizing:border-box}body{margin:0;font:15px/1.4 system-ui,sans-serif;background:var(--bg);color:var(--fg)}
header{padding:12px 16px;background:var(--c);display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
h1{font-size:18px;margin:0}main{max-width:900px;margin:auto;padding:12px}
nav{display:flex;gap:6px;flex-wrap:wrap}nav a{color:var(--fg);padding:7px 12px;border-radius:6px;background:var(--bg);cursor:pointer}nav a.a{background:var(--a)}
.tab{display:none}.tab.a{display:block}.card{background:var(--c);border-radius:10px;padding:16px;margin:12px 0}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--m);margin:0 0 12px}
.kv{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px 18px}.v{font-size:18px;font-weight:600}.l{font-size:12px;color:var(--m)}
.bt{padding:8px 14px;border:0;border-radius:6px;background:#3a444f;color:#fff;font:inherit;cursor:pointer}.bt.p{background:var(--a)}
.row{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0;align-items:center}.g2{display:grid;grid-template-columns:1fr 1fr;gap:0 10px}.g3{display:grid;grid-template-columns:repeat(3,1fr);gap:0 10px}
@media(max-width:600px){.g2,.g3{grid-template-columns:1fr}}
label{display:block;font-size:12px;color:var(--m);margin:10px 0 4px}input,select{width:100%;padding:9px;border-radius:6px;border:1px solid var(--b);background:var(--bg);color:var(--fg);font:inherit}
.ck{display:flex;gap:8px;align-items:center;margin:8px 0}.ck input{width:auto}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);padding:9px 16px;border-radius:6px;display:none;color:#fff;background:var(--e)}#toast.ok{background:var(--on)}
.warn{color:var(--e)}.ok{color:var(--on)}.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px;background:var(--m)}.dot.y{background:var(--on)}.dot.n{background:var(--e)}.dot.w{background:var(--w)}
.src{padding:8px 0;border-top:1px solid var(--b)}.src:first-child{border-top:0}
</style></head><body>
<header><div style="display:flex;align-items:center;gap:6px"><h1 id="ti">RiffOS Gästeanzeige</h1><b style="font-size:10px;background:#d29922;color:#111;border-radius:4px;padding:1px 5px">BETA</b></div><nav><a data-t="h" class="a">Anzeige</a><a data-t="b">Bildschirm</a><a data-t="i">Inhalt</a><a data-t="w">WLAN</a><a data-t="q">MQTT</a><a data-t="s">System</a></nav></header>
<main>
<section class="tab a" id="h">
<div class="card"><h2>Bildschirm</h2><div class="kv" id="scr"></div>
<div class="row"><button class="bt p" onclick="run(()=>rpc('Gast.Wake'),'Bildschirm an')">Aufwecken</button><button class="bt" onclick="run(()=>rpc('Light.Set',{id:0,on:false}),'Aus bis zur nächsten Berührung/Bewegung')">Ausschalten</button><button class="bt" onclick="run(()=>rpc('Gast.Refresh').then(()=>setTimeout(load,5000)),'Daten werden neu geholt')">Daten neu laden</button></div></div>
<div class="card"><h2>Quellen</h2><div id="srcs"></div></div>
</section>
<section class="tab" id="b"><div class="card"><h2>Helligkeit und Zeiten</h2>
<label>Betrieb</label><select id="b_mo"><option value="always">Immer an (nachts mit Nacht-Helligkeit)</option><option value="motion">Bewegungsmelder: bei Bewegung an, dann gedimmt, dann aus</option></select>
<div class="g3"><div><label>Helligkeit %</label><input id="b_br" type="number" min="1" max="100"></div><div><label>Gedimmt %</label><input id="b_di" type="number" min="0" max="100"></div><div><label>Nacht-Helligkeit % (0 = aus)</label><input id="b_nb" type="number" min="0" max="100"></div></div>
<div class="g2"><div><label>Nacht von</label><input id="b_nf" type="time"></div><div><label>Nacht bis (gleiche Zeit = keine Nacht)</label><input id="b_nt" type="time"></div></div>
<div class="g2"><div><label>Hell nach Bewegung/Berührung (Sekunden)</label><input id="b_on" type="number" min="10"></div><div><label>Danach gedimmt (Sekunden, 0 = nie aus)</label><input id="b_ds" type="number" min="0"></div></div>
<div class="l" style="margin-top:8px">Berührung macht immer für die eingestellte Zeit hell. Im Betrieb „Immer an“ zählt der Bewegungsmelder nicht. Ist der Bildschirm aus, weckt die erste Berührung nur.</div></div>
<div class="card"><h2>Bewegungsmelder</h2>
<div class="g2"><div><label>Eingang</label><select id="b_pp"><option value="-1">keiner</option><option value="17">IO17 (Stecker P4/P5)</option><option value="18">IO18 (Stecker P4/P5)</option></select></div>
<div><label>Signal</label><select id="b_pi"><option value="0">HIGH = Bewegung (PIR, z. B. AM312, HC-SR501)</option><option value="1">LOW = Bewegung</option></select></div></div>
<label>oder/zusätzlich MQTT-Topic eines anderen Melders</label><input id="b_mt" placeholder="z. B. shellypresence-…/status/presencezone:200">
<div class="l" style="margin-top:6px">PIR an P4/P5: 3,3 V, GND, Ausgang an IO17 oder IO18 (HC-SR501 braucht 5 V vom Stecker P1). Erkannt werden true/false, on/off, 1/0 und JSON mit motion, value oder presence. Die Cloud bekommt das Ereignis <code>motion:0</code> motion/no_motion.</div>
<div id="pirst" class="l" style="margin-top:6px"></div></div>
<div class="card"><h2>Technik</h2>
<div class="ck"><input type="checkbox" id="b_r1"><span>Bild um 180° drehen (Neustart)</span></div>
<div class="ck"><input type="checkbox" id="b_ts"><span>Touch: Achsen tauschen</span></div>
<div class="ck"><input type="checkbox" id="b_tx"><span>Touch: links/rechts spiegeln</span></div>
<div class="ck"><input type="checkbox" id="b_ty"><span>Touch: oben/unten spiegeln</span></div>
<label>Pixeltakt MHz (Neustart; kleiner bei Flackern oder verschobenem Bild)</label><input id="b_pc" type="number" min="8" max="20">
<div class="row"><button class="bt p" onclick="saveB()">Speichern</button></div></div>
</section>
<section class="tab" id="i"><div class="card"><h2>Texte</h2>
<label>Kleine Zeile oben</label><input id="i_eb"><label>Begrüßung (Gastname und „!“ kommen dazu)</label><input id="i_ti"><label>Fußzeile</label><input id="i_fo">
<label>„Gut zu wissen“: Sekunden je Seite</label><input id="i_ps" type="number" min="5" max="600"></div>
<div class="card"><h2>Diashow (SD-Karte)</h2><p class="mu" id="sdi">–</p>
<div class="g2"><div><label>Start nach Sekunden ohne Berührung (0 = aus)</label><input id="i_sh" type="number" min="0" max="86400"></div><div><label>Sekunden je Foto</label><input id="i_sl" type="number" min="3" max="3600"></div></div>
<p class="mu">microSD bis 32 GB, FAT32. Fotos als JPG (800×480, nicht progressiv) in den Ordner <b>bilder</b>. Nach dem Einlegen neu starten oder „Daten neu laden“.</p></div>
<div class="card"><h2>Gäste-WLAN</h2>
<label>Schnittstelle aus gaeste_wlan.py (leer = festes WLAN unten)</label><input id="i_wu" placeholder="http://<LXC-IP>:8080/tv/<tv_token>.json">
<div class="g2"><div><label>WLAN-Name (Vorgabe bzw. festes WLAN)</label><input id="i_ss"></div><div><label>Festes Passwort (nur ohne Schnittstelle)</label><input id="i_pw" type="password" placeholder="leer = unverändert"></div></div>
<div class="ck"><input type="checkbox" id="i_pd"><span>festes Passwort löschen</span></div>
<div class="l">Die Anzeige muss die Schnittstelle erreichen (Home50/VLAN 30 über das VPN zum LXC gaeste-wlan).</div></div>
<div class="card"><h2>Wetter, Pegel, Gästemappe</h2>
<label>Wetter und Pegel (heute.php)</label><input id="i_he"><label>Gästemappe (Karten „Gut zu wissen“)</label><input id="i_ma">
<div class="row"><button class="bt p" onclick="saveI()">Speichern</button></div></div>
</section>
<section class="tab" id="w"><div class="card"><h2>WLAN</h2>
<div id="ws" class="l"></div><label>Netz</label><select id="w_s"></select><button class="bt" style="margin-top:6px" onclick="scan()">Netze suchen</button>
<label>oder Name von Hand (gilt, wenn oben nichts gewählt ist)</label><input id="w_m"><label>Passwort</label><input id="w_p" type="password">
<div class="row"><button class="bt p" onclick="saveW()">Speichern und neu starten</button></div></div></section>
<section class="tab" id="q"><div class="card"><h2>MQTT (Pagurus Cloud)</h2>
<div class="ck"><input type="checkbox" id="q_e"><span>MQTT einschalten</span></div>
<label>Server (host:port)</label><input id="q_s" placeholder="192.168.4.102:1883"><label>Benutzer</label><input id="q_u" placeholder="hermit"><label>Passwort</label><input id="q_p" type="password" placeholder="leer = unverändert">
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
let S=null,C=null;
function toast(m,ok){const t=$('toast');t.textContent=m;t.className=ok?'ok':'';t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',3000)}
async function rpc(m,p){const r=await fetch('/rpc',{method:'POST',body:JSON.stringify({id:1,method:m,params:p||{}})});const j=await r.json();if(j.error)throw new Error(j.error.message);return j.result}
async function run(f,ok){try{await f();if(ok)toast(ok,1)}catch(e){toast(e.message)}}
const kv=a=>a.map(([l,v])=>`<div><div class="v">${v}</div><div class="l">${l}</div></div>`).join('');
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
const age=s=>s==null?'noch nicht geholt':s<90?`vor ${s} s`:s<5400?`vor ${Math.round(s/60)} min`:`vor ${Math.round(s/3600)} h`;
function src(n,x,on,txt){if(!on)return `<div class="src"><span class="dot"></span>${n}: nicht eingetragen</div>`;
 const c=x.error?(x.age_s!=null?'w':'n'):(x.age_s!=null?'y':'');return `<div class="src"><span class="dot ${c}"></span><b>${n}</b> – ${age(x.age_s)}${x.error?` · <span class="warn">${esc(x.error)}</span>`:''}<div class="l">${txt}</div></div>`}
function render(){const g=S['gast:0']||{},s=g.screen||{},m=g.motion||{},w=g.wlan||{},x=g.wetter||{},p=g.pegel||{},k=g.mappe||{};
 $('scr').innerHTML=kv([['Helligkeit',s.level+' %'+(s.target!=s.level?' → '+s.target+' %':'')],['Zustand',s.manual_off?'aus (von Hand)':s.off?'aus':s.night?'Nacht':'an'],['Betrieb',s.mode=='motion'?'Bewegungsmelder':'immer an'],['Bewegung',m.active?'ja':'nein'+(m.age_s!=null?` (${age(m.age_s)})`:'')],['Touch',esc(g.touch)]]);
 $('sdi')&&($('sdi').textContent=g.sd&&g.sd.ok?`Karte ${g.sd.size_mb} MB, ${g.sd.fotos} Fotos in /bilder`:'keine SD-Karte');
 $('pirst').innerHTML=m.pin<0?'Kein Eingang gewählt.':`Eingang IO${m.pin}: <b>${m.pir?'Bewegung':'ruhig'}</b>`+(m.mqtt?' · MQTT: Bewegung':'');
 $('srcs').innerHTML=src('Gäste-WLAN',w,true,w.configured?(w.aktiv?`aktiv: ${esc(w.ssid)}${w.gast?' · '+esc(w.gast):''}${w.abreise?' · Abreise '+w.abreise:''}`:'kein Aufenthalt – WLAN aus')+(w.cached?' · <span class="warn">letzter Stand aus dem Speicher</span>':''):`festes WLAN ${esc(w.ssid)} (keine Schnittstelle)`)
  +src('Wetter und Pegel',x,C&&C['gast:0'].heute_url,x.ok?`${x.temp} °C, ${esc(x.icon)}`+(p.ok?` · Pegel ${p.cm} cm, ${p.steigt?'Flut':'Ebbe'} · HW ${esc(p.hw||'–')}, NW ${esc(p.nw||'–')}`:''):'')
  +src('Gästemappe',k,C&&C['gast:0'].mappe_url,`${k.cards} Karten`+(k.from_net?'':' (Standard bzw. Speicher)'));
 const wi=S.wifi;$('ws').textContent=wi.sta_ip?`Verbunden mit ${wi.ssid} · ${wi.sta_ip}${wi.fallback?' (Ersatz-IP, DHCP fehlt)':''} · ${wi.rssi} dBm`:'Nicht verbunden'+(wi.ap?' – Zugangspunkt aktiv':'');
 $('qs').textContent=S.mqtt.connected?'MQTT verbunden':'MQTT nicht verbunden';
 const u=S.sys;$('fv').innerHTML=`Version ${C?C._ver:''} · Laufzeit ${Math.floor(u.uptime/3600)} h ${Math.floor(u.uptime%3600/60)} min · RAM frei ${Math.round(u.ram_free/1024)} KB`+(u.available_updates&&u.available_updates.stable?` · <b>neu: ${u.available_updates.stable.version}</b>`:'')+(u.upd_error?` · <span class="warn">${esc(u.upd_error)}</span>`:'');
 $('ui').style.display=u.available_updates&&u.available_updates.stable?'':'none'}
async function load(){try{S=await rpc('Shelly.GetStatus');render()}catch(e){}}
async function cfg(){C=await rpc('Shelly.GetConfig');const i=await rpc('Shelly.GetDeviceInfo');C._ver=i.ver;$('ti').textContent=i.name||'RiffOS Gästeanzeige';
 $('u_fl').textContent=`Firmware-Datei hochladen (${i.variant}.bin)`;const g=C['gast:0'];
 $('b_mo').value=g.mode;$('b_br').value=g.bright;$('b_di').value=g.dim;$('b_nb').value=g.night_bright;$('b_nf').value=g.night_from;$('b_nt').value=g.night_to;$('b_on').value=g.on_s;$('b_ds').value=g.dim_s;
 $('b_pp').value=g.pir_pin;$('b_pi').value=g.pir_inv?1:0;$('b_mt').value=g.motion_topic||'';$('b_r1').checked=g.rot180;$('b_ts').checked=g.touch_swap;$('b_tx').checked=g.touch_mx;$('b_ty').checked=g.touch_my;$('b_pc').value=g.pclk_mhz;
 $('i_eb').value=g.eyebrow;$('i_ti').value=g.title;$('i_fo').value=g.footer;$('i_ps').value=g.page_s;$('i_sh').value=g.show_s;$('i_sl').value=g.slide_s;$('i_wu').value=g.wlan_url||'';$('i_ss').value=g.ssid||'';$('i_pw').placeholder=g.pass_set?'gesetzt – leer = unverändert':'nicht gesetzt';$('i_pd').checked=false;$('i_he').value=g.heute_url||'';$('i_ma').value=g.mappe_url||'';
 $('s_n').value=C.sys.device.name||'';
 $('q_e').checked=C.mqtt.enable;$('q_s').value=C.mqtt.server||'';$('q_u').value=C.mqtt.user||'';$('q_t').value=C.mqtt.topic_prefix||'';
 $('u_m').value=C.update.mode;$('u_u').value=C.update.url;$('w_m').value=C.wifi.sta.ssid||''}
async function setG(c){const r=await rpc('Gast.SetConfig',{config:c});await cfg();if(r.restart_required)toast('Gespeichert – Neustart',1);else toast('Gespeichert',1);setTimeout(load,800)}
function saveB(){run(()=>setG({mode:$('b_mo').value,bright:+$('b_br').value,dim:+$('b_di').value,night_bright:+$('b_nb').value,night_from:$('b_nf').value||'22:00',night_to:$('b_nt').value||'07:00',on_s:+$('b_on').value,dim_s:+$('b_ds').value,
 pir_pin:+$('b_pp').value,pir_inv:$('b_pi').value=='1',motion_topic:$('b_mt').value,rot180:$('b_r1').checked,touch_swap:$('b_ts').checked,touch_mx:$('b_tx').checked,touch_my:$('b_ty').checked,pclk_mhz:+$('b_pc').value}))}
function saveI(){const c={eyebrow:$('i_eb').value,title:$('i_ti').value,footer:$('i_fo').value,page_s:+$('i_ps').value,show_s:+$('i_sh').value,slide_s:+$('i_sl').value,wlan_url:$('i_wu').value,ssid:$('i_ss').value,heute_url:$('i_he').value,mappe_url:$('i_ma').value};
 if($('i_pd').checked)c.pass='';else if($('i_pw').value)c.pass=$('i_pw').value;run(()=>setG(c))}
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
cfg().then(()=>{load();if(!C.wifi.sta.ssid)document.querySelector('nav a[data-t=w]').click()});setInterval(load,3000);
</script></body></html>)HTML";
