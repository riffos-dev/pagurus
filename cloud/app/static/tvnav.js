// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
// RiffCloud am Fernseher: bedient eine normale Webseite (Cloud-Oberfläche, Geräteseiten) mit dem Steuerkreuz.
// Die App lädt die Datei aus der Cloud und führt sie in der Seite aus. Pfeile = nächstes Element in der Richtung,
// OK = klicken; Auswahllisten bekommen eine eigene Liste, Schieber und Textfelder einen Bearbeiten-Zustand.
// Zurück-Taste ruft tvBack() (true = verbraucht), Programm +/− ruft tvPage(±1).
(function () {
  if (window.tvBack) return;
  var SEL = 'a,button,input,select,textarea,summary,[onclick],[role=button],label.tgl,label.sw';
  var css = document.createElement('style');
  css.textContent = ':focus:not(.tvf){outline:none!important}.tvf{outline:3px solid #fff!important;outline-offset:2px;box-shadow:0 0 0 7px rgba(47,155,224,.55)!important;border-radius:6px}' +
    '.tvf.tve{outline-color:#d29922!important;box-shadow:0 0 0 7px rgba(210,153,34,.55)!important}' +
    '.tvpick{position:fixed;top:0;left:0;right:0;bottom:0;z-index:2147483000;background:rgba(0,0,0,.7);display:flex;align-items:center;justify-content:center}' +
    '.tvpick>div{background:#1c242d;color:#f0f3f6;border:1px solid #3a4654;border-radius:12px;padding:10px;min-width:280px;max-width:80vw;max-height:84vh;overflow:auto;font:16px/1.4 system-ui,sans-serif}' +
    '.tvpick b{display:block;font-size:13px;color:#b0bac5;padding:8px 12px 4px}.tvpick a{display:block;padding:10px 14px;border-radius:8px;color:#f0f3f6;cursor:pointer}' +
    '.tvpick a.on:before{content:"✓ "}*{scroll-behavior:auto!important}';
  document.head.appendChild(css);

  var cur = null, sig = null, edit = false, pick = null, pickFor = null, memo = null, rtimer = 0, touched = false;
  var root = function () {
    if (pick) return pick;
    var d = [].slice.call(document.querySelectorAll('dialog[open]')).pop();
    if (d) return d;
    var l = document.getElementById('login');
    return l && getComputedStyle(l).display != 'none' ? l : document.body;
  };
  var isText = function (e) { return e && (e.tagName == 'TEXTAREA' || e.tagName == 'INPUT' && !/^(checkbox|radio|button|submit|reset|range|file|color|image|date|time|datetime-local|month|week)$/.test(e.type)); };
  var isPicker = function (e) { return e.tagName == 'INPUT' && /^(date|time|datetime-local|month|week|color)$/.test(e.type); };
  function usable(e) {
    if (e.disabled || e.type == 'hidden') return false;
    if (e.tagName == 'A' && !e.hasAttribute('href') && !e.onclick && !e.hasAttribute('onclick') && getComputedStyle(e).cursor != 'pointer') return false;
    var r = e.getBoundingClientRect();
    if (r.width < 6 || r.height < 6) return false;
    return e.checkVisibility ? e.checkVisibility({ checkVisibilityCSS: true, visibilityProperty: true }) : getComputedStyle(e).visibility != 'hidden';
  }
  // Bereiche: in Menüs bleiben hoch/runter unter sich, links/rechts wechselt den Bereich
  function zone(e) { return e.closest('#nav') ? 'nav' : e.closest('.sehead') ? 'se' : 'main'; }
  function list() { return [].slice.call(root().querySelectorAll(SEL)).filter(usable); }
  function sign(e) {
    var d = Object.keys(e.dataset).map(function (k) { return k + '=' + e.dataset[k]; }).join();
    return [e.tagName, e.id, e.getAttribute('onclick') || '', d, e.type || '', e.getAttribute('href') || ''].join('|');
  }
  function pos(e) { var r = e.getBoundingClientRect(); return { x: r.left + scrollX, y: r.top + scrollY }; }
  function remember() { if (cur) sig = { s: sign(cur), t: (cur.textContent || '').trim().slice(0, 40), p: pos(cur) }; }
  function set(e, quiet) {
    if (cur && cur !== e) cur.classList.remove('tvf', 'tve');
    if (edit && cur !== e) stopEdit();
    cur = e;
    if (!e) return;
    if (!e.classList.contains('tvf')) e.classList.add('tvf');
    if (!quiet) show(e);
    if (zone(e) == 'main' && !pick && root() === document.body) memo = e;
    remember();
  }
  function show(e) {
    var r = e.getBoundingClientRect(), h = innerHeight, m = Math.min(90, h * .16);
    if (r.top < m || r.bottom > h - m) e.scrollIntoView({ block: r.height > h * .6 ? 'start' : 'center', inline: 'nearest' });
  }
  // Seite wurde neu gezeichnet: dasselbe Element wiederfinden (gleiche Aktion, dann gleicher Text, dann nächste Stelle)
  function refind() {
    var l = list(), best = null, bv = 1e12;
    if (sig) l.forEach(function (e) {
      var p = pos(e), v = Math.abs(p.x - sig.p.x) + Math.abs(p.y - sig.p.y);
      if (sign(e) != sig.s) v += 1e6;
      if ((e.textContent || '').trim().slice(0, 40) != sig.t) v += 3e3;
      if (v < bv) { bv = v; best = e; }
    });
    set(best || l[0] || null, true);
  }
  function start() {
    var r = root();
    if (r === document.body) {
      if (memo && memo.isConnected && usable(memo)) return set(memo);
      return set(document.querySelector('#nav a.a') || list()[0] || null);
    }
    var l = list();
    set(pick ? pick.querySelector('a.on') || l[0] : l[0] || null);
  }
  function ok() { return cur && cur.isConnected && root().contains(cur) && usable(cur); }

  function dirMove(k) {
    var c = cur.getBoundingClientRect(), z = zone(cur), hor = k == 'ArrowLeft' || k == 'ArrowRight', back = k == 'ArrowLeft' || k == 'ArrowUp';
    var best = null, bv = 1e9, card = cur.closest('.card,.dev,.cv,.app');
    list().forEach(function (e) {
      if (e === cur || cur.contains(e) && hor && back) return;
      if (zone(e) != z) return;
      var r = e.getBoundingClientRect(), gap, off;
      if (e.contains(cur) && !back) return;
      if (hor) {
        gap = back ? c.left - r.right : r.left - c.right;
        if (cur.contains(e)) gap = 0; else if (e.contains(cur)) return;
        off = Math.max(0, r.top - c.bottom, c.top - r.bottom);
        if (off > 4 && (back || off > 200)) return;   // links/rechts in derselben Zeile; rechts zur Not auch schräg
        off = off > 4 ? 1e4 + off * 3 : Math.abs((r.top + r.bottom - c.top - c.bottom) / 2) * .5;
      } else {
        gap = back ? c.top - r.bottom : r.top - c.bottom;
        if (cur.contains(e)) gap = back ? -99 : 0; else if (e.contains(cur)) gap = back ? c.top - r.top : -99;
        off = Math.max(0, r.left - c.right, c.left - r.right) * 2 + Math.abs(r.left - c.left) * .15;
        if (card && !card.contains(e)) off += 60;    // erst alles in der eigenen Karte, dann weiter
      }
      if (gap < -4) return;
      var v = Math.max(0, gap) + off;
      if (v < bv) { bv = v; best = e; }
    });
    return best;
  }
  function move(k) {
    var n = dirMove(k), up = k == 'ArrowUp', h = innerHeight;
    if (k == 'ArrowUp' || k == 'ArrowDown') {
      var sc = pick ? pick.firstChild : root().tagName == 'DIALOG' && root().scrollHeight > root().clientHeight + 4 ? root() : document.scrollingElement;
      var far = n ? (up ? -n.getBoundingClientRect().bottom : n.getBoundingClientRect().top - h) : 1;
      if (zone(cur) == 'main' && far > h * .35 || !n && zone(cur) == 'main') {      // langer Text dazwischen: erst weiterblättern
        var y = sc.scrollTop; sc.scrollBy(0, (up ? -1 : 1) * h * .5);
        if (sc.scrollTop != y) { remember(); return; }
      }
      if (n) set(n);
      return;
    }
    if (!n && root() === document.body) {                                             // Bereich wechseln
      var z = zone(cur), se = document.getElementById('se_nav'), seOn = se && se.offsetParent;
      if (k == 'ArrowLeft') n = z == 'main' && seOn ? se.querySelector('a.a') || se.querySelector('a') : z != 'nav' ? document.querySelector('#nav a.a') || document.querySelector('#nav a') : null;
      else if (z == 'nav' && seOn) n = se.querySelector('a.a') || se.querySelector('a');
      else if (z != 'main') {
        var c = cur.getBoundingClientRect(), bv = 1e9;
        if (memo && memo.isConnected && usable(memo) && memo.getBoundingClientRect().left >= c.right - 4) n = memo;
        else list().forEach(function (e) {                                         // sonst das oberste sichtbare rechts daneben
          var b = e.getBoundingClientRect(); if (zone(e) != 'main' || b.left < c.right - 4 || b.bottom < 0) return;
          var v = b.top * 4 + b.left; if (v < bv) { bv = v; n = e; }
        });
      }
    }
    if (n) set(n);
  }

  function fire(e, t) { e.dispatchEvent(new Event(t, { bubbles: true })); }
  function openPick(s) {
    var at = root(); pickFor = s; pick = document.createElement('div'); pick.className = 'tvpick';
    var box = document.createElement('div'); pick.appendChild(box);
    var add = function (o) {
      if (o.disabled || o.hidden) return;
      var a = document.createElement('a'); a.textContent = o.textContent || '–'; if (o.selected) a.className = 'on';
      a.onclick = function () { if (s.multiple) { o.selected = !o.selected; a.classList.toggle('on', o.selected); } else { s.value = o.value; s.selectedIndex = o.index; closePick(); } fire(s, 'input'); fire(s, 'change'); };
      box.appendChild(a);
    };
    [].forEach.call(s.children, function (c) {
      if (c.tagName == 'OPTGROUP') { var b = document.createElement('b'); b.textContent = c.label; box.appendChild(b); [].forEach.call(c.children, add); } else if (c.tagName == 'OPTION') add(c);
    });
    at.appendChild(pick); start();
  }
  function closePick() { var s = pickFor; if (pick) pick.remove(); pick = pickFor = null; if (s && s.isConnected) set(s); else start(); }
  function startEdit() { edit = true; cur.classList.add('tve'); if (isText(cur)) { cur.focus(); try { cur.select(); } catch (e) { } location.href = 'riffcloud://ime'; } }
  function stopEdit() { edit = false; if (cur) { cur.classList.remove('tve'); if (cur.type == 'range') { clearTimeout(rtimer); if (cur._tv) { cur._tv = 0; fire(cur, 'change'); } } if (document.activeElement === cur) cur.blur(); } }
  function range(d) {
    var a = +(cur.min || 0), b = +(cur.max || 100), st = +cur.step || 1, big = Math.max(st, Math.round((b - a) / 20 / st) * st);
    cur.value = Math.min(b, Math.max(a, +cur.value + d * big)); cur._tv = 1; fire(cur, 'input');
    var e = cur; clearTimeout(rtimer); rtimer = setTimeout(function () { if (e._tv) { e._tv = 0; fire(e, 'change'); } }, 700);
  }
  function press() {
    var e = cur;
    if (e.tagName == 'SELECT') return openPick(e);
    if (isText(e) && !e.readOnly || e.type == 'range') return startEdit();
    if (isPicker(e)) { try { e.showPicker(); } catch (x) { e.focus(); e.click(); } return; }
    e.click();
  }

  addEventListener('keydown', function (ev) {
    var k = ev.key;
    if (!/^(Arrow(Up|Down|Left|Right)|Enter)$/.test(k)) return;
    if (edit && ok()) {
      if (cur.type == 'range') {
        if (k == 'ArrowLeft' || k == 'ArrowRight') range(k == 'ArrowLeft' ? -1 : 1); else { var g = cur; stopEdit(); if (k != 'Enter') { set(g); move(k); } }
      } else {
        if (k == 'ArrowLeft' || k == 'ArrowRight') return;                             // Schreibmarke
        if (k == 'Enter') { if (cur.tagName == 'TEXTAREA') return; var f = cur; stopEdit(); var o = f.onkeydown; if (o) o.call(f, ev); }
        else { if (cur.tagName == 'TEXTAREA') return; stopEdit(); move(k); }
      }
      ev.preventDefault(); ev.stopPropagation(); return;
    }
    ev.preventDefault(); ev.stopPropagation(); touched = true;
    if (!ok()) { start(); if (k != 'Enter') return; if (!cur) return; }
    if (k == 'Enter') { if (!ev.repeat) press(); } else move(k);
  }, true);

  // Nichts springt von allein in ein Textfeld (sonst geht die Bildschirmtastatur auf)
  addEventListener('focusin', function (ev) { if (!edit && isText(ev.target)) ev.target.blur(); }, true);
  var pending = 0;
  new MutationObserver(function () {
    if (pending) return;
    pending = setTimeout(function () {
      pending = 0;
      if (!cur) return;
      if (root() !== lastRoot) touched = false;
      if (!touched && !edit && root().tagName == 'DIALOG') { lastRoot = root(); return start(); }   // Inhalt kommt nach: oben beginnen
      if (ok()) { lastRoot = root(); if (!cur.classList.contains('tvf')) cur.classList.add('tvf'); return; }
      if (edit) { edit = false; }
      if (cur) cur.classList.remove('tvf', 'tve');
      if (cur.isConnected || !sig || !document.body.contains(root())) start();      // Dialog auf/zu, Reiter gewechselt
      else { var r = root(); if (r !== document.body && r !== lastRoot) start(); else refind(); }
      lastRoot = root();
    }, 30);
  }).observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'style', 'open', 'disabled'] });
  var lastRoot = root();

  window.tvBack = function () {
    if (pick) { closePick(); return true; }
    if (edit) { stopEdit(); return true; }
    var r = root();
    if (r.tagName == 'DIALOG') { r.close(); return true; }
    var nav = document.querySelector('#nav a.a') || document.querySelector('#nav a');
    if (nav && cur && zone(cur) != 'nav') { set(nav); return true; }
    return false;
  };
  window.tvPage = function (d) { var r = root(); (r.tagName == 'DIALOG' && r.scrollHeight > r.clientHeight + 4 ? r : document.scrollingElement).scrollBy(0, d * innerHeight * .8);
    var l = list().filter(function (e) { var b = e.getBoundingClientRect(); return zone(e) == 'main' && b.top >= 0 && b.bottom <= innerHeight; }); if (l.length) set(l[0], true); };
  setTimeout(start, 50);
})();
