// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 D.Koch – Pagurus OS
// Weboberflaeche RiffOS Musik-Fernbedienung 7" (ESP32-8048S070)
#pragma once
#include <Arduino.h>

const char INDEX_HTML[] PROGMEM = R"HTML(<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RiffOS Musik</title>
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
<header><div style="display:flex;align-items:center;gap:6px"><h1 id="ti">RiffOS Musik</h1><b style="font-size:10px;background:#d29922;color:#111;border-radius:4px;padding:1px 5px">BETA</b></div><nav><a data-t="h" class="a">Anzeige</a><a data-t="c">Cloud</a><a data-t="b">Bildschirm</a><a data-t="w">WLAN</a><a data-t="q">MQTT</a><a data-t="s">System</a></nav></header>
<main>
<section class="tab a" id="h">
<div class="card"><h2>Musik</h2><div class="kv" id="dr"></div>
<div class="row"><button class="bt" onclick="run(()=>rpc('Musik.Wake'),'Bildschirm an')">Aufwecken</button><button class="bt" onclick="run(()=>rpc('Light.Set',{id:0,on:false}),'Aus bis zur nächsten Berührung/Bewegung')">Ausschalten</button><button class="bt" onclick="run(()=>rpc('Musik.Refresh'),'Cloud wird neu gefragt')">Cloud neu fragen</button><a class="bt" href="/screen.bmp" target="_blank" style="text-decoration:none">Bildschirmfoto</a></div></div>
<div class="card"><h2>Bildschirm</h2><div class="kv" id="scr"></div></div>
<div class="card"><h2>Cloud</h2><div id="cl"></div></div>
</section>
<section class="tab" id="c"><div class="card"><h2>Pagurus Cloud</h2>
<label>Adresse der Cloud</label><input id="c_u" placeholder="http://192.168.4.102:8080">
<label>Tafel-Schlüssel („-“ = die Tafel ist in der Cloud an dieses Gerät gebunden)</label><input id="c_k" placeholder="-">
<div class="l" style="margin-top:8px">In der Cloud unter <b>Einstellungen → Wandtafeln</b> eine Tafel anlegen, „Schalten erlaubt“ an und unter <b>Gerät</b> diese Fernbedienung wählen. Dann bleibt der Schlüssel „-“. Ohne Bindung den Schlüssel aus der Adresse der Tafel eintragen (…/wd/<b>Schlüssel</b>). Navidrome und Ziele (Denon, Tablets) richtet man in der Cloud unter <b>Multimedia</b> ein, dort steht auch die Senderliste.</div>
<div class="ck"><input type="checkbox" id="c_sd"><span>Cover auf der SD-Karte zwischenspeichern (schnelleres Blättern)</span></div>
<div class="row"><button class="bt p" onclick="saveC()">Speichern</button></div></div></section>
<section class="tab" id="b"><div class="card"><h2>Helligkeit und Zeiten</h2>
<label>Betrieb</label><select id="b_mo"><option value="always">Immer an (nachts mit Nacht-Helligkeit)</option><option value="motion">Bei Berührung oder Bewegung an, dann gedimmt, dann aus</option></select>
<div class="g3"><div><label>Helligkeit %</label><input id="b_br" type="number" min="1" max="100"></div><div><label>Gedimmt %</label><input id="b_di" type="number" min="0" max="100"></div><div><label>Nacht-Helligkeit % (0 = aus)</label><input id="b_nb" type="number" min="0" max="100"></div></div>
<div class="g2"><div><label>Nacht von</label><input id="b_nf" type="time"></div><div><label>Nacht bis (gleiche Zeit = keine Nacht)</label><input id="b_nt" type="time"></div></div>
<div class="g2"><div><label>Hell nach Bewegung/Berührung (Sekunden)</label><input id="b_on" type="number" min="10"></div><div><label>Danach gedimmt (Sekunden, 0 = nie aus)</label><input id="b_ds" type="number" min="0"></div></div>
<div class="l" style="margin-top:8px">Berührung macht für die eingestellte Zeit hell. Ist der Bildschirm aus, weckt die erste Berührung nur.</div></div>
<div class="card"><h2>Bewegungsmelder</h2>
<div class="g2"><div><label>Eingang</label><select id="b_pp"><option value="-1">keiner</option><option value="17">IO17 (Stecker P4/P5)</option><option value="18">IO18 (Stecker P4/P5)</option></select></div>
<div><label>Signal</label><select id="b_pi"><option value="0">HIGH = Bewegung (PIR, z. B. AM312, HC-SR501)</option><option value="1">LOW = Bewegung</option></select></div></div>
<label>oder/zusätzlich MQTT-Topic eines anderen Melders</label><input id="b_mt" placeholder="z. B. shellypresence-…/status/presencezone:200">
<div class="l" style="margin-top:6px">PIR am 7"-Display an P4/P5: 3,3 V, GND, Ausgang an IO17 oder IO18 (HC-SR501 braucht 5 V vom Stecker P1). Erkannt werden true/false, on/off, 1/0 und JSON mit motion, value oder presence. Die Cloud bekommt das Ereignis <code>motion:0</code> motion/no_motion.</div>
<div id="pirst" class="l" style="margin-top:6px"></div></div>
<div class="card"><h2>Technik</h2>
<div class="ck"><input type="checkbox" id="b_r1"><span>Bild um 180° drehen (Neustart)</span></div>
<div class="ck"><input type="checkbox" id="b_ts"><span>Touch: Achsen tauschen</span></div>
<div class="ck"><input type="checkbox" id="b_tx"><span>Touch: links/rechts spiegeln</span></div>
<div class="ck"><input type="checkbox" id="b_ty"><span>Touch: oben/unten spiegeln</span></div>
<label>Pixeltakt MHz (Neustart; kleiner bei Flackern oder verschobenem Bild)</label><input id="b_pc" type="number" min="8" max="20">
<div class="row"><button class="bt p" onclick="saveB()">Speichern</button></div></div>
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
const age=s=>s==null?'–':s<90?`vor ${s} s`:s<5400?`vor ${Math.round(s/60)} min`:`vor ${Math.round(s/3600)} h`;
function render(){const g=S['musik:0']||{},s=g.screen||{},m=g.motion||{},c=g.cloud||{},n=g.now||{},v=g.cover||{},sd=g.sd||{};
 $('dr').innerHTML=kv([['Ziel',esc(n.target_name||n.target||'–')],['Zustand',{play:'spielt',pause:'Pause',stop:'gestoppt',off:'aus',input:'Eingang'}[n.state]||esc(n.state||'–')],['Quelle',esc(n.src||'–')],['Titel',esc(n.title||'–')],['Künstler',esc(n.artist||'–')],['Lautstärke',n.volume??'–'],['Cover',v.count?`${v.ms} ms${v.sd?' (SD)':''}`:(v.error?'<span class="warn">'+esc(v.error)+'</span>':'–')],['SD-Karte',sd.ok?sd.mb+' MB':'keine']]);
 $('scr').innerHTML=kv([['Helligkeit',s.level+' %'+(s.target!=s.level?' → '+s.target+' %':'')],['Zustand',s.manual_off?'aus (von Hand)':s.off?'aus':s.night?'Nacht':'an'],['Betrieb',s.mode=='motion'?'bei Bedarf':'immer an'],['Bewegung',m.active?'ja':'nein'],['Touch',esc(g.touch)]]);
 $('cl').innerHTML=`<div class="src"><span class="dot ${c.ok?'y':'n'}"></span><b>${c.ok?'verbunden':'nicht verbunden'}</b>${c.panel?' – Tafel „'+esc(c.panel)+'“':''}${c.error?` · <span class="warn">${esc(c.error)}</span>`:''}<div class="l">${esc(c.url)} · ${c.control?'Schalten erlaubt':'nur Anzeige'} · Ziele ${c.targets??0} · Navidrome ${c.navidrome?'ja':'nein'}</div></div>`;
 $('pirst').innerHTML=m.pin<0?'Kein Eingang gewählt.':`Eingang IO${m.pin}: <b>${m.pir?'Bewegung':'ruhig'}</b>`+(m.mqtt?' · MQTT: Bewegung':'');
 const wi=S.wifi;$('ws').textContent=wi.sta_ip?`Verbunden mit ${wi.ssid} · ${wi.sta_ip}${wi.fallback?' (Ersatz-IP, DHCP fehlt)':''} · ${wi.rssi} dBm`:'Nicht verbunden'+(wi.ap?' – Zugangspunkt aktiv':'');
 $('qs').textContent=S.mqtt.connected?'MQTT verbunden':'MQTT nicht verbunden';
 const u=S.sys;$('fv').innerHTML=`Version ${C?C._ver:''} · Laufzeit ${Math.floor(u.uptime/3600)} h ${Math.floor(u.uptime%3600/60)} min · RAM frei ${Math.round(u.ram_free/1024)} KB`+(u.available_updates&&u.available_updates.stable?` · <b>neu: ${u.available_updates.stable.version}</b>`:'')+(u.upd_error?` · <span class="warn">${esc(u.upd_error)}</span>`:'');
 $('ui').style.display=u.available_updates&&u.available_updates.stable?'':'none'}
async function load(){try{S=await rpc('Shelly.GetStatus');render()}catch(e){}}
async function cfg(){C=await rpc('Shelly.GetConfig');const i=await rpc('Shelly.GetDeviceInfo');C._ver=i.ver;$('ti').textContent=i.name||'RiffOS Musik';
 if(i.variant.includes('2432')){$('b_pp').innerHTML='<option value="-1">keiner</option><option value="22">IO22</option><option value="35">IO35 (nur Eingang)</option>';for(const x of ['c_sd','b_pc'])$(x).parentNode.style.display=x=='c_sd'?'none':'';$('b_pc').style.display='none';$('b_pc').previousElementSibling.style.display='none'}
 $('u_fl').textContent=`Firmware-Datei hochladen (${i.variant}.bin)`;const g=C['musik:0'];
 $('c_u').value=g.cloud||'';$('c_k').value=g.key||'-';$('c_sd').checked=g.sd_cache;
 $('b_mo').value=g.mode;$('b_br').value=g.bright;$('b_di').value=g.dim;$('b_nb').value=g.night_bright;$('b_nf').value=g.night_from;$('b_nt').value=g.night_to;$('b_on').value=g.on_s;$('b_ds').value=g.dim_s;
 $('b_pp').value=g.pir_pin;$('b_pi').value=g.pir_inv?1:0;$('b_mt').value=g.motion_topic||'';$('b_r1').checked=g.rot180;$('b_ts').checked=g.touch_swap;$('b_tx').checked=g.touch_mx;$('b_ty').checked=g.touch_my;$('b_pc').value=g.pclk_mhz;
 $('s_n').value=C.sys.device.name||'';
 $('q_e').checked=C.mqtt.enable;$('q_s').value=C.mqtt.server||'';$('q_u').value=C.mqtt.user||'';$('q_t').value=C.mqtt.topic_prefix||'';
 $('u_m').value=C.update.mode;$('u_u').value=C.update.url;$('w_m').value=C.wifi.sta.ssid||''}
async function setT(c){const r=await rpc('Musik.SetConfig',{config:c});await cfg();if(r.restart_required)toast('Gespeichert – Neustart',1);else toast('Gespeichert',1);setTimeout(load,800)}
function saveC(){run(()=>setT({cloud:$('c_u').value,key:$('c_k').value||'-',sd_cache:$('c_sd').checked}))}
function saveB(){run(()=>setT({mode:$('b_mo').value,bright:+$('b_br').value,dim:+$('b_di').value,night_bright:+$('b_nb').value,night_from:$('b_nf').value||'22:30',night_to:$('b_nt').value||'06:30',on_s:+$('b_on').value,dim_s:+$('b_ds').value,
 pir_pin:+$('b_pp').value,pir_inv:$('b_pi').value=='1',motion_topic:$('b_mt').value,rot180:$('b_r1').checked,touch_swap:$('b_ts').checked,touch_mx:$('b_tx').checked,touch_my:$('b_ty').checked,pclk_mhz:+$('b_pc').value}))}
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
