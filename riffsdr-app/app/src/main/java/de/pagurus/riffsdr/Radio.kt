// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
package de.pagurus.riffsdr

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.util.Base64
import androidx.compose.runtime.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.conflate
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

/*
 * Der eingestellte Empfang, gemeinsam fuer Oberflaeche und Android Auto. Empfangen wird in der Cloud (Plugin RIFFSDR):
 * sie liefert Ton als MP3, Wasserfall-Zeilen, S-Meter und Stationsnamen. Abstimmen aendert nur den Zustand hier, der
 * Tonstrom laeuft weiter. Bei Pause wird der Platz am Empfaenger frei.
 */

val MODE_NAMES = linkedMapOf("am" to "AM", "amn" to "AM schmal", "sam" to "AM synchron", "lsb" to "LSB", "usb" to "USB", "cw" to "CW", "nbfm" to "FM", "wfm" to "FM Rundfunk", "drm" to "DRM digital")
val STEPS = listOf(0.01, 0.1, 0.5, 1.0, 5.0, 9.0, 10.0, 12.5, 25.0, 100.0)
const val HF_TOP = 32000.0
const val WF_W = 1024
const val WF_H = 300

fun khz(f: Double): String {
    val s = String.format(Locale.GERMANY, "%.2f", f)
    return if (s.endsWith("0") && !s.endsWith(",00")) s.dropLast(1) else s.removeSuffix(",00")
}

/** ab 30 MHz in MHz, mindestens drei Stellen: 145,500 · 446,00625 */
fun freqNum(f: Double): String {
    if (f < 30000) return khz(f)
    val s = String.format(Locale.GERMANY, "%.6f", f / 1000)
    return s.trimEnd('0').let { it + "0".repeat(maxOf(0, 3 - (it.length - it.indexOf(',') - 1))) }
}
fun freqUnit(f: Double) = if (f < 30000) "kHz" else "MHz"
fun freq(f: Double) = "${freqNum(f)} ${freqUnit(f)}"
/** Bandbreite: 500 Hz · 2,7 kHz · 150 kHz */
fun widthName(hz: Int) = if (hz < 1000) "$hz Hz" else "${khz(hz / 1000.0)} kHz"
fun stepName(s: Double) = if (s < 1) "${(s * 1000).roundToInt()} Hz" else "${khz(s)} kHz"

/** mark = Lesezeichen des Empfaengers (statt Sendeplan), mode = Betriebsart dazu */
class Station(val f: Double, val name: String, val lang: String, val land: String, val rank: Int, val mode: String = "", val mark: Boolean = false) {
    val sub get() = listOf(freq(f), lang, land).filter { it.isNotEmpty() }.joinToString(" · ")
}
fun JSONObject.station() = Station(optDouble("f"), optString("n"), optString("l"), optString("c"), optInt("k"), optString("m"), optBoolean("mark"))

class Band(val name: String, val lo: Double, val hi: Double, val start: Double, val mode: String, val step: Double)

/** Farbverlauf des Wasserfalls: dunkelblau – blau – cyan – gelb – weiss */
private val LUT = IntArray(256) { i ->
    val stops = listOf(0f to 0xFF070B14, 0.22f to 0xFF0B2A5B, 0.45f to 0xFF1773C4, 0.65f to 0xFF35D0D8, 0.82f to 0xFFF2D64E, 1f to 0xFFFFFFFF)
    val x = i / 255f
    val k = (1 until stops.size).first { x <= stops[it].first }
    val (x0, c0) = stops[k - 1]; val (x1, c1) = stops[k]
    val t = (x - x0) / (x1 - x0)
    fun ch(s: Int) = (((c0 shr s) and 0xFF) + (((c1 shr s) and 0xFF) - ((c0 shr s) and 0xFF)) * t).roundToInt() and 0xFF
    (0xFF shl 24) or (ch(16) shl 16) or (ch(8) shl 8) or ch(0)
}

/** Bild des Wasserfalls als Ring (neue Zeile oben). Beim Verschieben und Zoomen wandert das alte Bild mit. */
class Waterfall {
    private val dark = 0xFF070B14.toInt()
    var bmp: Bitmap = Bitmap.createBitmap(WF_W, WF_H, Bitmap.Config.ARGB_8888).apply { eraseColor(dark) }
        private set
    private var spare: Bitmap = Bitmap.createBitmap(WF_W, WF_H, Bitmap.Config.ARGB_8888)
    var top by mutableIntStateOf(0)
    var lo by mutableDoubleStateOf(0.0)
    var span by mutableDoubleStateOf(0.0)
    /** gemittelte Zeile fuer die Spektrumkurve, 0..1 */
    var spec = FloatArray(WF_W)
        private set
    private var floor = 0f
    private var peak = 170f
    private val px = IntArray(WF_W)
    private val queue = ArrayDeque<Triple<Double, Double, ByteArray>>()
    private val hist = IntArray(256)
    private val paint = Paint(Paint.FILTER_BITMAP_FLAG)
    val waiting get() = queue.size

    fun add(lo: Double, span: Double, d: ByteArray) { if (d.size == WF_W || d.size == WF_W / 2) queue.addLast(Triple(lo, span, d)); while (queue.size > 40) queue.removeFirst() }
    fun reset() { queue.clear(); bmp.eraseColor(dark); spec.fill(0f); span = 0.0; floor = 0f }

    private fun shift(l: Double, s: Double) {
        val a = ((lo - l) / s * WF_W).toFloat(); val b = a + (span / s * WF_W).toFloat()
        spare.eraseColor(dark)
        val old = spec; spec = FloatArray(WF_W)
        if (b > 0 && a < WF_W) {
            Canvas(spare).drawBitmap(bmp, Rect(0, 0, WF_W, WF_H), RectF(a, 0f, b, WF_H.toFloat()), paint)
            for (i in 0 until WF_W) { val k = ((i - a) * span / s).let { x -> if (x in 0.0..(WF_W - 1.0)) x.toInt() else -1 }; if (k >= 0) spec[i] = old[k] }
        }
        val t = bmp; bmp = spare; spare = t
    }

    /** naechste Zeile zeichnen */
    fun step() {
        val (l, s, d) = queue.removeFirstOrNull() ?: return
        if (span > 0 && (abs(l - lo) > s / 2000 || s != span)) shift(l, s)
        lo = l; span = s
        val w = d.size; val m = WF_W / w
        hist.fill(0)
        for (i in 0 until w) hist[d[i].toInt() and 0xFF]++
        var n = 0; var f = 0; var p = 255
        for (v in 0..255) { n += hist[v]; if (n < w * 0.3) f = v; if (n < w * 0.995) p = v }
        if (floor == 0f) { floor = f.toFloat(); peak = p.toFloat() }
        floor += (f - floor) * 0.05f
        peak += (maxOf(p.toFloat(), floor + 28f) - peak) * 0.05f
        val base = floor - 3f; val k = 1f / (peak + 6f - base).coerceAtLeast(20f)
        for (i in 0 until WF_W) {
            val x = (((d[i / m].toInt() and 0xFF) - base) * k).coerceIn(0f, 1f)
            px[i] = LUT[(x * 255).toInt()]
            spec[i] += (x - spec[i]) * 0.35f
        }
        val row = (top - 1 + WF_H) % WF_H
        bmp.setPixels(px, 0, WF_W, 0, row, WF_W, 1)
        top = row
    }
}

/** laenger nimmt die Cloud nicht am Stueck auf */
const val REC_MAX_MS = 90 * 60_000L
fun clock(ms: Long): String { val s = ms.coerceAtLeast(0) / 1000; return if (s >= 3600) "%d:%02d:%02d".format(s / 3600, s / 60 % 60, s % 60) else "%d:%02d".format(s / 60, s % 60) }

object Radio {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val sp by lazy { App.ctx.getSharedPreferences("radio", Context.MODE_PRIVATE) }
    private val id: String by lazy { sp.getString("id", null) ?: ("handy-" + java.util.UUID.randomUUID().toString().take(12)).also { sp.edit().putString("id", it).apply() } }

    // ---------- eingestellt ----------
    var f by mutableDoubleStateOf(sp.getFloat("f", 6070f).toDouble().let { Math.round(it * 1000) / 1000.0 })
        private set
    var mode by mutableStateOf(sp.getString("m", "am")!!)
        private set
    var step by mutableDoubleStateOf(sp.getFloat("step", 5f).toDouble().let { s -> STEPS.minBy { abs(it - s) } })
        private set
    var zoom by mutableIntStateOf(sp.getInt("z", 8))
        private set
    /** Zoom der jeweils anderen Empfaengerart (KiwiSDR zeigt 30 MHz, OpenWebRX nur 1–10 MHz) */
    private var zoomKiwi = zoom
    private var zoomOw = sp.getInt("zo", 1)
    var cf by mutableDoubleStateOf(f)
        private set
    /** "" = automatisch, sonst Adresse des Empfaengers */
    var host by mutableStateOf(sp.getString("h", "")!!)
        private set
    /** Land („US“) oder Kontinent („k:NA“), in dem Automatik und ⏮ ⏭ bleiben; "" = ueberall, nahe zuerst */
    var region by mutableStateOf(sp.getString("wo", "")!!)
        private set
    var regionName by mutableStateOf(sp.getString("won", "")!!)
        private set
    /** Mittelwellenraster am Ort des Empfaengers: 10 kHz in Amerika, sonst 9 */
    private var mw = sp.getInt("mw", 9)
    /** dasselbe, solange ein Mittelwellensender eingestellt ist, sonst 0: beim Wechsel stellt sich die Schrittweite um */
    private var mwNow = sp.getInt("mwn", 0)
    var squelch by mutableStateOf(sp.getBoolean("sq", true))
        private set

    // ---------- vom Empfaenger ----------
    /** laufender Empfaenger ist ein OpenWebRX: empfaengt nur lo..hi, Pegel nur relativ zum Rauschen */
    var ow by mutableStateOf(false)
        private set
    var lo by mutableDoubleStateOf(0.0)
        private set
    var hi by mutableDoubleStateOf(0.0)
        private set
    var zoomMax by mutableIntStateOf(12)
        private set
    var over by mutableStateOf<Double?>(null)
        private set
    var rssi by mutableStateOf<Double?>(null)
        private set
    var squelchOpen by mutableStateOf(true)
        private set
    var note by mutableStateOf("")
        private set
    var state by mutableStateOf("aus")
        private set
    var err by mutableStateOf("")
        private set
    var rxId by mutableStateOf("")
        private set
    var rxName by mutableStateOf("")
        private set
    var rxInfo by mutableStateOf("")
        private set
    var hasWf by mutableStateOf<Boolean?>(null)
        private set
    var fullSpan by mutableDoubleStateOf(30000.0)
        private set
    val wf = Waterfall()

    // ---------- Listen ----------
    var favs by mutableStateOf<List<Station>>(emptyList())
        private set
    var bands by mutableStateOf<List<Band>>(emptyList())
        private set
    var stations by mutableStateOf<List<Station>>(emptyList())
        private set
    /** Stand der Verzeichnisse: {at, kiwi, ow, todo} */
    var stand by mutableStateOf<JSONObject?>(null)
        private set
    /** zuletzt gehoerte, fest gewaehlte Empfaenger: {u, n, f, m} */
    var recent by mutableStateOf(runCatching { JSONObject().put("list", JSONArray(sp.getString("recent", "[]"))).items() }.getOrDefault(emptyList()))
        private set
    /** Fehler in der Verbindung zur Cloud */
    var problem by mutableStateOf<String?>(null)
    var toast by mutableStateOf<String?>(null)

    // ---------- Betrieb ----------
    /** Wiedergabe gewuenscht (Player spielt oder puffert); setzt der Dienst */
    var on by mutableStateOf(false)
        private set
    /** Oberflaeche ist zu sehen: Wasserfall holen */
    var visible by mutableStateOf(false)
    /** Player neu laden, weil die Cloud einen neuen Strom aufgemacht hat; setzt der Dienst */
    var reload: (() -> Unit)? = null
    /** die Cloud (ab 1.152.0) wechselt Ausschnitt oder Empfaenger selbst: nicht am Rand des Ausschnitts anhalten */
    var free by mutableStateOf(false)
        private set
    /** Sendername und laufender Text aus RDS bzw. DRM */
    var rdsName by mutableStateOf("")
        private set
    var rdsText by mutableStateOf("")
        private set
    var stereo by mutableStateOf(false)
        private set
    /** DRM: null = anderes Verfahren, sonst Rauschabstand in dB, NaN = noch kein Signal erkannt */
    private var drm by mutableStateOf<Double?>(null)
    /** zweite Zeile zum Sender: Titel, Stereo, DRM-Empfang; leer = nichts davon bekannt */
    val rdsLine: String get() = when {
        mode == "drm" -> listOf(drm?.takeIf { !it.isNaN() }?.let { "DRM · Rauschabstand ${it.roundToInt()} dB" } ?: "DRM · noch kein Signal erkannt", rdsText)
        mode == "wfm" && state == "hoert" -> listOf(rdsText, if (stereo) "Stereo" else if (rdsText.isEmpty()) "" else "Mono")
        else -> emptyList()
    }.filter { it.isNotEmpty() }.joinToString(" · ")
    private fun clearRds() { rdsName = ""; rdsText = ""; stereo = false; drm = null }
    private fun takeRds(o: JSONObject) {
        free = o.optBoolean("free")
        if (abs(o.optDouble("f") - f) > 0.01 || o.optString("m") != mode) return               // noch der Sender davor
        val r = o.optJSONObject("rds")
        rdsName = r?.optString("ps") ?: ""; rdsText = r?.optString("rt") ?: ""; stereo = o.optBoolean("stereo")
        drm = if (mode != "drm") null else if (r?.optBoolean("drm") == true) r.optDouble("snr") else Double.NaN
    }
    /** gewaehlte Bandbreite in Hz, 0 = Standard; merkt sich die App je Betriebsart */
    var width by mutableIntStateOf(sp.getInt("bw_$mode", 0))
        private set
    /** Auswahl der Cloud (ab 1.153.0), Standard in Hz und Filterkanten um die Frequenz in kHz; leer bzw. null = nicht bekannt */
    var widths by mutableStateOf<List<Int>>(emptyList())
        private set
    var widthStd by mutableIntStateOf(0)
        private set
    var cut by mutableStateOf<Pair<Double, Double>?>(null)
        private set
    private fun takeWidth(o: JSONObject?) {
        if (o == null || o.optString("m") != mode) { if (o == null) { widths = emptyList(); cut = null }; return }
        val a = o.optJSONArray("opt"); widths = (0 until (a?.length() ?: 0)).map { a!!.optInt(it) }
        widthStd = o.optInt("std")
        cut = o.optJSONArray("cut")?.let { it.optDouble(0) / 1000 to it.optDouble(1) / 1000 }
    }
    private fun fitWidth(old: String) { if (mode != old) { width = sp.getInt("bw_$mode", 0); cut = null } }
    fun pickWidth(hz: Int) { width = hz; sp.edit().putInt("bw_$mode", hz).apply() }
    private var jump = 0
    private var n = 0
    /** laufender Tonstrom; leer = der Player holt ihn sich gleich ueber open() */
    private var url by mutableStateOf("")
    @Volatile private var sent: Req? = null
    private var lastRow = 0L
    private var again by mutableIntStateOf(0)
    private val gate = Mutex()
    private var jobs: Job? = null
    /** Liste fuer „naechster/voriger“ (Lenkrad, Kopfhoerer): woraus zuletzt gewaehlt wurde, sonst die Favoriten */
    private var ring: List<Station> = emptyList()

    val span get() = fullSpan / (1 shl zoom)
    val viewLo get() = cf - span / 2
    val band: Band? get() = bands.firstOrNull { f in it.lo..it.hi }
    val station: Station? get() = stations.filter { it.name.isNotEmpty() && abs(it.f - f) <= if (mode.startsWith("am") || mode == "sam") 1.5 else 0.6 }.maxByOrNull { it.rank * 10 - abs(it.f - f) }
    val title: String get() = rdsName.ifEmpty { station?.name } ?: favs.firstOrNull { it.f == f && it.mode == mode }?.name ?: band?.name ?: freq(f)
    val status: String get() = when {
        problem != null -> problem!!
        !on -> "Angehalten, der Empfänger ist frei"
        state == "fehler" -> err
        note.isNotEmpty() -> note
        state == "hoert" -> rxName + if (!squelchOpen) " · Rauschsperre zu" else ""
        else -> "Verbinde mit " + rxName.ifEmpty { "Empfänger" } + " …"
    }

    /** Dienst: ab jetzt hoeren bzw. Platz am Empfaenger freigeben */
    fun start() {
        if (on) return
        on = true; n = 0; state = "start"; err = ""; problem = null; cf = f; clampView()
        jobs?.cancel()
        jobs = scope.launch {
            launch { sender() }
            launch { poll() }
        }
    }
    fun stop() {
        if (!on) return
        on = false; jobs?.cancel(); url = ""; state = "aus"; rssi = null; over = null; note = ""
        wf.reset()
        scope.launch { gate.withLock { if (!on) runCatching { Api.stop(id) } } }
    }

    /** Ladefaden des Players: einstellen und Adresse des Tonstroms holen (blockiert) -> (Basis, Pfad) */
    fun open(): Pair<String, String> = runBlocking {
        gate.withLock {
            if (!on) throw IOException("angehalten")
            val r = req()
            val u = Api.tune(body(r)).optString("url")
            if (!on) { runCatching { Api.stop(id) }; throw IOException("angehalten") }
            scope.launch { if (u != url) { n = 0; jump = 0 }; sent = r; url = u; problem = null }
            Conn.base() to u
        }
    }

    private data class Req(val f: Double, val m: String, val h: String, val wo: String, val z: Int, val cf: Double, val sq: Boolean, val bw: Int, val again: Int)
    private fun req() = Req(f, mode, host, region, zoom, cf, squelch, width, again)
    private fun body(r: Req = req()) = JSONObject().put("id", id).put("f", r.f).put("m", r.m).put("h", r.h).put("wo", r.wo).put("z", r.z).put("cf", r.cf).put("sq", r.sq).put("bw", r.bw)

    /** Aenderungen an die Cloud schicken (beim Drehen nur den neuesten Stand) */
    private suspend fun sender() {
        snapshotFlow { req() to url }.conflate().collect { (r, u0) ->
            if (u0.isEmpty() || r == sent) return@collect
            sent = r
            try {
                val u = gate.withLock { Api.tune(body(r)).optString("url") }
                problem = null
                if (u.isNotEmpty() && u != url) { url = u; n = 0; jump = 0; reload?.invoke() }
            } catch (e: CancellationException) { throw e } catch (e: Exception) {
                problem = e.text()
                if (e !is AuthException) scope.launch { delay(4000); if (problem != null && on) again++ }
            }
            delay(130)
        }
    }

    /** 1024 = voller Wasserfall, 512 = sparsam, 0 = nur Zustand */
    private fun width() = if (!visible) 0 else if (Conn.atHome) 1024 else when (Prefs.wfAway) { "voll" -> 1024; "aus" -> 0; else -> 512 }

    private suspend fun poll() {
        while (true) {
            if (url.isEmpty()) { delay(200); continue }
            val w = width()
            try {
                val cur = url
                val o = Api.live(id, n, w)
                if (cur != url) continue
                take(o)
            } catch (e: CancellationException) { throw e } catch (e: Exception) { delay(1500) }
            if (w == 0) { var t = 0; while (t++ < (if (visible) 4 else 16) && width() == 0) delay(250) }
        }
    }

    // ---------- Aufnahme auf dem Server ----------
    /** Beginn der laufenden Aufnahme (SystemClock.elapsedRealtime), 0 = keine */
    var recAt by mutableLongStateOf(0L)
        private set
    private var recHold = 0L
    private fun takeRec(r: JSONObject?) {
        val now = android.os.SystemClock.elapsedRealtime()
        if (now < recHold) return                                          // Antwort von vor dem Knopfdruck
        val t = if (r == null) 0L else now - r.optLong("sec") * 1000
        if (r == null || recAt == 0L || abs(t - recAt) > 1500) recAt = t
    }
    /** Aufnahmen auf dem Server, neueste zuerst: {file, n, f, m, rx, at, size, sec, run} */
    var recs by mutableStateOf<List<JSONObject>>(emptyList())
        private set
    suspend fun loadRecs() { recs = Api.recs().items() }
    fun recDone() { recAt = 0 }
    /** Aufnahme starten oder beenden: aufgenommen wird, was hier zu hoeren ist, auch nach Pause oder Schliessen der App */
    fun toggleRec() = job {
        val start = recAt == 0L
        if (start && !on) throw IOException("Erst ▶ drücken, dann aufnehmen")
        val name = rdsName.ifEmpty { station?.name } ?: favs.firstOrNull { it.f == f && it.mode == mode }?.name ?: ""
        recHold = 0
        takeRec(Api.rec(JSONObject().put("id", id).put("on", start).put("n", name)).optJSONObject("rec"))
        recHold = android.os.SystemClock.elapsedRealtime() + 2500
        toast = if (start) "Aufnahme läuft auf dem Server, höchstens 90 Minuten" else "Aufnahme beendet"
    }
    fun recStop(file: String) = job { Api.rec(JSONObject().put("file", file).put("on", false)); delay(1300); loadRecs() }
    fun recDel(file: String) = job { recs = Api.recDel(file).items() }

    private suspend fun take(o: JSONObject) {
        val st = o.optString("state")
        if (st == "aus") { again++; delay(1500); return }                                // Cloud neu gestartet oder Platz verfallen
        val k = o.optInt("n"); n = if (k < n) 0 else k
        val j = o.optInt("jump")
        if (j > jump && o.optString("h") != host && o.optString("wo", region) == region) {
            jump = j; host = o.optString("h"); save()                      // der gewaehlte kann die Frequenz gerade nicht: die Cloud hat weitergeschaltet
        }
        if (o.optString("h") != host || o.optString("wo", region) != region) return   // noch der Stand vor dem Umschalten
        state = st; err = o.optString("err"); note = o.optString("note")
        over = if (o.isNull("over")) null else o.optDouble("over")
        squelchOpen = o.optBoolean("sq_open", true)
        rssi = if (o.isNull("rssi")) null else o.optDouble("rssi")
        takeRec(o.optJSONObject("rec")); takeRds(o); takeWidth(o.optJSONObject("bw"))
        hasWf = if (o.isNull("wf")) null else o.optBoolean("wf")
        val rx = o.optJSONObject("rx")
        if (rx != null) {
            rxName = rx.optString("n"); rxId = rx.optString("u")
            rx.optInt("mw").let { k -> if (k > 0 && st == "hoert") mw = k }
            // weit entfernten Empfaenger fest gewaehlt: dessen Land gilt auch fuer ⏮ ⏭ und spaetere Automatik
            if (host.isNotEmpty() && host == rxId && region.isEmpty() && rx.optInt("km") in 2501..89999 && rx.optString("land").isNotEmpty()) {
                region = rx.optString("land"); regionName = rx.optString("land_n"); save()
            }
            if (st == "hoert") { val s = step; fitMw(); if (s != step) save() }
        }
        rxInfo = rx?.let { listOf(it.optString("loc"), it.optInt("km").let { d -> if (d < 90000) "$d km" else "" }, it.optString("ant")).filter { s -> s.isNotEmpty() }.joinToString(" · ") } ?: ""
        val isOw = o.optBoolean("ow")
        val full = o.optDouble("span", span) * (1 shl o.optInt("z", zoom))
        if (rx != null && st == "hoert") {
            val neu = isOw && ow && abs(o.optDouble("lo", 0.0) - lo) > 1                 // neuer Ausschnitt
            lo = o.optDouble("lo", 0.0); hi = o.optDouble("hi", HF_TOP); zoomMax = o.optInt("zmax", 12)
            if (isOw != ow) { ow = isOw; fullSpan = full; zoom = (if (ow) zoomOw else zoomKiwi).coerceIn(0, zoomMax); cf = f; clampView() }
            else if (neu) { fullSpan = full; cf = f; clampView() }
            if (host.isNotEmpty() && host == rxId) remember(host, rxName)
        }
        if (o.optInt("jump") > jump) {                                                   // Frequenz gibt der Empfaenger vor
            jump = o.optInt("jump"); f = o.optDouble("f", f); mode = o.optString("m", mode); cf = f; fitStep(); clampView(); save()
        }
        fullSpan = full
        val a = o.optJSONArray("rows")
        val now = System.currentTimeMillis()
        if (a != null && a.length() > 0) lastRow = now
        else if (wf.span > 0 && now - lastRow > 6000) wf.reset()                         // steht: kein altes Bild zeigen
        if (a != null) for (i in 0 until a.length()) {
            val r = a.getJSONObject(i)
            wf.add(r.optDouble("lo"), fullSpan / (1 shl r.optInt("z")), Base64.decode(r.optString("d"), Base64.DEFAULT))
        }
    }

    /** Stationsnamen fuer den Ausschnitt; laeuft auch ohne Oberflaeche fuer Anzeige im Auto und Sperrbildschirm */
    private suspend fun names() {
        snapshotFlow { if (on || visible) Triple((cf / span * 4).roundToInt(), zoom, if (ow) rxId + (state == "hoert") else "") else null }.collectLatest {
            if (it == null) return@collectLatest
            while (!Prefs.ready) delay(1000)                                             // Ersteinrichtung
            delay(350)
            while (true) {
                try { stations = stationsIn((cf - span).coerceAtLeast(5.0), cf + span) }
                catch (e: CancellationException) { throw e } catch (_: Exception) {}
                delay(60_000)
            }
        }
    }

    // ======================= Bedienung =======================
    private fun save() = sp.edit().putFloat("f", f.toFloat()).putString("m", mode).putFloat("step", step.toFloat()).putInt("z", zoomKiwi).putInt("zo", zoomOw).putBoolean("sq", squelch).putString("h", host).putString("wo", region).putString("won", regionName).putInt("mw", mw).putInt("mwn", mwNow).apply()

    private val ranged get() = ow && hi > 0 && f in lo..hi                               // 0 = Verbindung wird gerade aufgebaut
    /** einstellbarer Bereich: aeltere Clouds nur der Ausschnitt des Empfaengers */
    private fun limit(x: Double) = if (ow && hi > 0 && !free) x.coerceIn(lo, hi) else x.coerceIn(5.0, if (f > HF_TOP) 2_400_000.0 else HF_TOP)
    private fun clampView() {
        val s = span; val base = if (ranged) lo else 0.0
        if (ranged || (!ow && f <= HF_TOP)) cf = cf.coerceIn(base + s / 2, base + maxOf(s / 2, fullSpan - s / 2))
    }
    fun set(nf: Double, nm: String = mode, nz: Int = zoom) {
        val x = Math.round(nf * 1000) / 1000.0
        val was = f; val old = mode
        f = limit(x); mode = nm
        if (f != was || mode != old) clearRds()
        fitWidth(old)
        zoom = nz.coerceIn(0, zoomMax); fitMw()
        if (ow) zoomOw = zoom else zoomKiwi = zoom
        cf = f
        clampView(); save()
    }
    /** Beliebige Frequenz (eingetippt, Favorit, Band): passt der laufende Empfaenger nicht, sucht die Cloud einen anderen. */
    fun go(nf: Double, nm: String, from: List<Station> = emptyList()) {
        val m = nm.ifEmpty { modeAt(nf) }
        ring = from
        if (if (ow) nf in lo..hi || (free && nf > HF_TOP && f > HF_TOP) else nf <= HF_TOP) { set(nf, m); fitStep(); return }
        host = ""
        connecting()
        val old = mode
        f = Math.round(nf * 1000) / 1000.0; mode = m; cf = f; clearRds(); fitWidth(old)
        fitStep(); save(); again++
    }
    fun go(s: Station, from: List<Station> = emptyList()) = go(s.f, s.mode.ifEmpty { if (s.mark) mode else modeFor(s) }, from)
    fun goBand(b: Band) {
        go(b.start, b.mode); step = STEPS.minBy { abs(it - rasterFor(b.start, b.step)) }
        if (!ow && b.start <= HF_TOP) {                                                  // so weit zoomen, dass das Band ins Bild passt
            var z = 0; while (z < 12 && fullSpan / (1 shl (z + 1)) > (b.hi - b.lo) * 1.05) z++
            set(b.start, b.mode, z); cf = (b.lo + b.hi) / 2; clampView()
        }
        save()
    }
    private fun inMw() = f in 526.0..1710.0 && (mode.startsWith("am") || mode == "sam")
    /** Schrittweite auf Mittelwelle nach dem Ort des Empfaengers; von Hand gewaehlt bleibt sie bis zum naechsten Wechsel */
    private fun fitMw() {
        val k = if (inMw()) mw else 0
        if (k == mwNow) return
        if (k == 10) step = 10.0
        else if (mwNow == 10 && step == 10.0) step = if (k == 9) 9.0 else 5.0
        mwNow = k
    }
    private fun rasterFor(b: Double, s: Double) = if (s == 9.0 && b in 526.0..1710.0) mw.toDouble() else s
    private fun fitStep() {
        if (f > HF_TOP) step = when (mode) { "wfm" -> 100.0; "am" -> 25.0; "nbfm" -> 12.5; else -> 0.5 }
        else if (step > 10) step = if (mode == "lsb" || mode == "usb" || mode == "cw") 0.5 else 5.0
        fitMw()
    }
    private fun connecting(name: String = "") { wf.reset(); rssi = null; over = null; if (on) state = "start"; err = ""; note = ""; rxName = name; rxInfo = ""; rxId = ""; lo = 0.0; hi = 0.0 }
    fun move(dir: Int) {
        val x = f / step; val near = Math.rint(x)
        // erst auf das Raster einrasten, dann weiterlaufen
        val from = if (abs(x - near) < 1e-6) near * step else if (dir > 0) Math.floor(x) * step else Math.ceil(x) * step
        set(from + dir * step)
    }
    /** Ziehen im Wasserfall: Mitte laeuft stufenlos mit, die Frequenz rastet auf das Raster */
    fun drag(center: Double) {
        val c = limit(center); val was = f
        f = Math.round(Math.rint(c / step) * step * 1000) / 1000.0; fitMw(); if (f != was) clearRds()
        cf = c; clampView()
    }
    /** Ende des Ziehens: sitzt fast auf einer Station, dann genau darauf */
    fun settle() { set(f) }
    /** Antippen im Wasserfall: Station in der Naehe, sonst Raster */
    fun tap(x: Double, tol: Double) {
        val s = stations.filter { abs(it.f - x) < tol }.maxByOrNull { it.rank - abs(it.f - x) / tol }
        if (s != null) set(s.f, s.mode.ifEmpty { if (s.mark) mode else modeFor(s) }) else set(Math.rint(x / step) * step)
    }
    fun pickStep(s: Double) { step = s; save() }
    fun pickMode(m: String) { set(f, m) }
    fun toggleSquelch() { squelch = !squelch; save() }

    private fun modeFor(s: Station) = when {
        s.lang.startsWith("Morse") || s.lang.startsWith("Zeitzeichen") -> "cw"
        s.name.contains("Volmet", true) || s.lang.contains("HFDL") || s.lang.startsWith("Fernschreiben") -> "usb"
        mode == "amn" || mode == "sam" -> mode
        else -> "am"
    }
    /** Bei Direkteingabe passende Betriebsart: im Amateurband SSB, sonst bleibt AM bzw. die gewaehlte */
    private fun modeAt(x: Double) = bands.firstOrNull { x in it.lo..it.hi }?.mode ?: if (x > HF_TOP) "nbfm" else if (f > HF_TOP || mode == "drm") "am" else mode

    // ---------- Empfaenger ----------
    /** Land oder Kontinent festlegen und dort automatisch empfangen; "" = wieder ueberall */
    fun pickRegion(wo: String, name: String) { region = wo; regionName = name; connecting(); receiver("") }
    /** fest gewaehlter Empfaenger aus der Liste eines Landes oder Kontinents */
    fun receiverIn(wo: String, name: String, o: JSONObject) { region = wo; regionName = name; receiver(o.optString("u"), o.optString("n")) }
    fun receiver(h: String, name: String = "") {
        if (h != host || state == "fehler") connecting(name)
        host = h; save(); again++
    }
    /** zuletzt gehoerter Empfaenger mit seinem Land; Frequenz und Betriebsart bleiben */
    fun again(o: JSONObject) { region = o.optString("wo"); regionName = o.optString("won"); receiver(o.optString("u"), o.optString("n")) }
    /** voriger/naechster Empfaenger: die Cloud sucht den, der diese Frequenz jetzt auch liefert */
    fun stepReceiver(dir: Int) = job {
        val o = gate.withLock { Api.tune(body().put("step", dir)) }
        if (o.optString("hn").isEmpty()) throw IOException("Dafür braucht es Cloud 1.153.0")
        connecting(o.optString("hn"))
        jump = o.optInt("jump"); host = o.optString("h"); save()
    }
    private fun remember(u: String, n: String) {
        val a = recent.firstOrNull()
        if (a?.optString("u") == u && a.optDouble("f") == f && a.optString("m") == mode) return
        recent = (listOf(JSONObject().put("u", u).put("n", n).put("f", f).put("m", mode).put("wo", region).put("won", regionName)) + recent.filter { it.optString("u") != u }).take(6)
        sp.edit().putString("recent", JSONArray(recent).toString()).apply()
    }
    /** Empfaengerliste im gewaehlten Land oder Kontinent, sonst alle */
    suspend fun regional() = receivers(if (region.startsWith("k:")) "" else region, if (region.startsWith("k:")) region.drop(2) else "")
    suspend fun receivers(land: String = "", kont: String = ""): List<JSONObject> = Api.receivers(f, land, kont, mode, recent.map { it.optString("u") }).let {
        stand = it
        val a = it.optJSONArray("can"); val can = (0 until (a?.length() ?: 0)).map { i -> a!!.optString(i) }
        recentOk = recent.filter { r -> r.optString("u") in can }
        it.items()
    }
    /** davon die, die auch die eingestellte Frequenz koennen */
    var recentOk by mutableStateOf<List<JSONObject>>(emptyList())
        private set
    suspend fun refresh() { stand = Api.refresh() }

    // ---------- Sender und Favoriten ----------
    private fun job(block: suspend () -> Unit) = scope.launch { try { block() } catch (e: CancellationException) { throw e } catch (e: Exception) { toast = e.text() } }

    suspend fun load() {
        val o = Api.info(id)
        if (!on) takeRec(o.optJSONObject("rec"))
        favs = o.optJSONArray("fav").stations()
        bands = o.optJSONArray("bands")?.let { a -> (0 until a.length()).map { a.getJSONArray(it) } }?.map { Band(it.getString(0), it.getDouble(1), it.getDouble(2), it.getDouble(3), it.getString(4), it.getDouble(5)) } ?: emptyList()
    }
    private fun JSONArray?.stations() = if (this == null) emptyList() else (0 until length()).map { getJSONObject(it).station() }
    suspend fun stationsIn(a: Double, b: Double): List<Station> = Api.stations(id, a, b).items().map { it.station() }

    fun isFav() = favs.any { it.f == f && it.mode == mode }
    fun toggleFav() = editFav(JSONObject().put("op", if (isFav()) "del" else "add").put("f", f).put("m", mode).put("n", station?.name ?: freq(f)))
    fun editFav(b: JSONObject) = job { favs = Api.fav(b).optJSONArray("fav").stations() }

    /** naechste/vorige Station auf dem Band: laut Sendeplan bzw. Lesezeichen */
    fun seek(dir: Int) = job {
        val l = (if (dir > 0) stationsIn(f + 1, f + 1500) else stationsIn((f - 1500).coerceAtLeast(5.0), f - 1)).filter { it.rank >= 2 }
        val s = (if (dir > 0) l.firstOrNull() else l.lastOrNull()) ?: throw IOException("Hier ist gerade kein weiterer Sender bekannt")
        go(s)
    }
    /** ⏮ ⏭ im Auto, am Lenkrad und Kopfhoerer: weiter in der zuletzt benutzten Liste, sonst in den Favoriten */
    fun skip(dir: Int) = job {
        if (ring.isEmpty()) { if (favs.isEmpty()) load(); ring = favs }
        if (ring.isEmpty()) throw IOException("Noch keine Favoriten")
        val l = ring
        var i = l.indexOfFirst { abs(it.f - f) < 0.01 && (it.mode.isEmpty() || it.mode == mode) }
        i = if (i < 0) (if (dir > 0) 0 else l.size - 1) else (i + dir + l.size) % l.size
        go(l[i], l)
    }

    init { scope.launch { names() } }
}
