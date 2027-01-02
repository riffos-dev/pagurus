package de.pagurus.tv

import android.content.Context
import android.graphics.Bitmap
import android.net.Uri
import android.util.Base64
import android.view.KeyEvent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.key.onKeyEvent
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.tv.material3.*
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.conflate
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

/*
 * RiffSDR: Kurzwelle (KiwiSDR, 0–30 MHz) und UKW/VHF/UHF (OpenWebRX) ueber oeffentliche Empfaenger. Empfangen wird in der Cloud (Plugin RIFFSDR,
 * riffsdr.py): Sie liefert Ton als MP3, Wasserfall-Zeilen, S-Meter und Stationsnamen. Die App bedient und zeigt an.
 * Beim Verlassen der App wird der Platz am Empfaenger sofort frei.
 */

private val MODE_NAMES = linkedMapOf("am" to "AM", "amn" to "AM schmal", "sam" to "AM synchron", "lsb" to "LSB", "usb" to "USB", "cw" to "CW", "nbfm" to "FM", "wfm" to "FM Rundfunk", "drm" to "DRM digital")
private val STEPS = listOf(0.01, 0.1, 0.5, 1.0, 5.0, 9.0, 10.0, 12.5, 25.0, 100.0)
private val SDR_BG = Color(0xFF070B14)
private const val WF_W = 1024
private const val WF_H = 240

internal fun khz(f: Double): String {
    val s = String.format(Locale.GERMANY, "%.2f", f)
    return if (s.endsWith("0") && !s.endsWith(",00")) s.dropLast(1) else s.removeSuffix(",00")
}

/** ab 30 MHz in MHz, mindestens drei Stellen: 145,500 · 446,00625 */
internal fun freqNum(f: Double): String {
    if (f < 30000) return khz(f)
    val s = String.format(Locale.GERMANY, "%.6f", f / 1000)
    return s.trimEnd('0').let { it + "0".repeat(maxOf(0, 3 - (it.length - it.indexOf(',') - 1))) }
}
internal fun freqUnit(f: Double) = if (f < 30000) "kHz" else "MHz"
internal fun freq(f: Double) = "${freqNum(f)} ${freqUnit(f)}"
private const val HF_TOP = 32000.0

/** Bandbreite: 500 Hz · 2,7 kHz · 150 kHz */
private fun widthName(hz: Int) = if (hz < 1000) "$hz Hz" else "${khz(hz / 1000.0)} kHz"

private fun stepName(s: Double) = if (s < 1) "${(s * 1000).roundToInt()} Hz" else "${khz(s)} kHz"

/** dBm -> S-Stufe (Kurzwelle: S9 = -73 dBm, 6 dB je Stufe) */
private fun sUnits(dbm: Double): String =
    if (dbm >= -73) "S9" + (((dbm + 73) / 10).roundToInt() * 10).let { if (it > 0) "+$it" else "" }
    else "S" + (9 + (dbm + 73) / 6).roundToInt().coerceIn(0, 9)

/** mark = Lesezeichen des Empfaengers (statt Sendeplan), mode = Betriebsart dazu */
class Station(val f: Double, val name: String, val lang: String, val land: String, val rank: Int, val mode: String = "", val mark: Boolean = false)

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

/** Bild des Wasserfalls als Ring: neue Zeile oben, ohne das ganze Bild zu verschieben. */
class Waterfall {
    val bmp: Bitmap = Bitmap.createBitmap(WF_W, WF_H, Bitmap.Config.ARGB_8888).apply { eraseColor(0xFF070B14.toInt()) }
    var top by mutableIntStateOf(0)
    var lo by mutableDoubleStateOf(0.0)
    var span by mutableDoubleStateOf(0.0)
    /** gemittelte Zeile fuer die Spektrumkurve, 0..1 */
    val spec = FloatArray(WF_W)
    private var floor = 100f
    private var peak = 170f
    private val px = IntArray(WF_W)
    private val queue = ArrayDeque<Triple<Double, Double, ByteArray>>()
    private var hist = IntArray(256)

    fun add(lo: Double, span: Double, d: ByteArray) { if (d.size >= WF_W) queue.addLast(Triple(lo, span, d)); while (queue.size > 40) queue.removeFirst() }
    fun reset() { queue.clear(); bmp.eraseColor(0xFF070B14.toInt()); spec.fill(0f); span = 0.0 }
    val waiting get() = queue.size

    /** naechste Zeile zeichnen */
    fun step() {
        val (l, s, d) = queue.removeFirstOrNull() ?: return
        if (abs(l - lo) > s / 2000 || s != span) {            // anderer Ausschnitt: neu anfangen
            bmp.eraseColor(0xFF070B14.toInt()); spec.fill(0f)
            lo = l; span = s
            floor = 0f
        }
        hist.fill(0)
        for (i in 0 until WF_W) hist[d[i].toInt() and 0xFF]++
        var n = 0; var f = 0; var p = 255
        for (v in 0..255) { n += hist[v]; if (n < WF_W * 0.3) f = v; if (n < WF_W * 0.995) p = v }
        if (floor == 0f) { floor = f.toFloat(); peak = p.toFloat() }
        floor += (f - floor) * 0.05f
        peak += (maxOf(p.toFloat(), floor + 28f) - peak) * 0.05f
        val base = floor - 3f; val k = 1f / (peak + 6f - base).coerceAtLeast(20f)
        for (i in 0 until WF_W) {
            val x = (((d[i].toInt() and 0xFF) - base) * k).coerceIn(0f, 1f)
            px[i] = LUT[(x * 255).toInt()]
            spec[i] += (x - spec[i]) * 0.35f
        }
        val row = (top - 1 + WF_H) % WF_H
        bmp.setPixels(px, 0, WF_W, 0, row, WF_W, 1)
        top = row
    }
}

/** laenger nimmt die Cloud nicht am Stueck auf */
private const val REC_MAX_MS = 90 * 60_000L
private fun clock(ms: Long): String { val s = ms.coerceAtLeast(0) / 1000; return if (s >= 3600) "%d:%02d:%02d".format(s / 3600, s / 60 % 60, s % 60) else "%d:%02d".format(s / 60, s % 60) }

/** Zustand und Verbindung zur Cloud */
class SdrModel(ctx: Context, private val m: TvModel, private val scope: CoroutineScope) {
    private val sp = ctx.getSharedPreferences("riffsdr", Context.MODE_PRIVATE)
    private val id: String = sp.getString("id", null) ?: ("tv-" + java.util.UUID.randomUUID().toString().take(12)).also { sp.edit().putString("id", it).apply() }
    var f by mutableDoubleStateOf(sp.getFloat("f", 6070f).toDouble().let { (it * 1000).roundToInt() / 1000.0 })
    var mode by mutableStateOf(sp.getString("m", "am")!!)
    var step by mutableDoubleStateOf(sp.getFloat("step", 5f).toDouble().let { s -> STEPS.minBy { abs(it - s) } })
    var zoom by mutableIntStateOf(sp.getInt("z", 7))
    /** Zoom der jeweils anderen Empfaengerart (KiwiSDR zeigt 30 MHz, OpenWebRX nur 1–10 MHz) */
    private var zoomKiwi = zoom
    private var zoomOw = sp.getInt("zo", 1)
    var cf by mutableDoubleStateOf(f)
    /** "" = automatisch, sonst Adresse des Empfaengers */
    var host by mutableStateOf(sp.getString("h", "")!!.let { if (it == "twente") "" else it })
    /** Land („US“) oder Kontinent („k:NA“), in dem Automatik und ⏮ ⏭ bleiben; "" = ueberall, nahe zuerst */
    var region by mutableStateOf(sp.getString("wo", "")!!)
    var regionName by mutableStateOf(sp.getString("won", "")!!)
    /** Mittelwellenraster am Ort des Empfaengers: 10 kHz in Amerika, sonst 9 */
    private var mw = sp.getInt("mw", 9)
    /** dasselbe, solange ein Mittelwellensender eingestellt ist, sonst 0: beim Wechsel stellt sich die Schrittweite um */
    private var mwNow = sp.getInt("mwn", 0)
    /** laufender Empfaenger ist ein OpenWebRX: empfaengt nur lo..hi, Pegel nur relativ zum Rauschen */
    var ow by mutableStateOf(false)
    var lo by mutableDoubleStateOf(0.0)
    var hi by mutableDoubleStateOf(0.0)
    var zoomMax by mutableIntStateOf(12)
    var over by mutableStateOf<Double?>(null)
    var squelch by mutableStateOf(sp.getBoolean("sq", true))
    var squelchOpen by mutableStateOf(true)
    var note by mutableStateOf("")
    var rxId by mutableStateOf("")
    private var jump = 0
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
    /** zuletzt gehoerte, fest gewaehlte Empfaenger: {u, n, f, m} */
    var recent by mutableStateOf<List<JSONObject>>(runCatching { list(JSONArray(sp.getString("recent", "[]"))) }.getOrDefault(emptyList()))

    var state by mutableStateOf("start")
    var err by mutableStateOf("")
    var rssi by mutableStateOf<Double?>(null)
    var rxName by mutableStateOf("")
    var rxInfo by mutableStateOf("")
    var hasWf by mutableStateOf<Boolean?>(null)
    var fullSpan by mutableDoubleStateOf(30000.0)
    val wf = Waterfall()
    var favs by mutableStateOf<List<JSONObject>>(emptyList())
    var bands by mutableStateOf<List<JSONArray>>(emptyList())
    var stations by mutableStateOf<List<Station>>(emptyList())
    var paused by mutableStateOf(false)
    /** App ist sichtbar und nicht angehalten */
    var running by mutableStateOf(false)
    private var lastRow = 0L
    var problem by mutableStateOf<String?>(null)
    private var n = 0
    private var url = ""
    private var again by mutableIntStateOf(0)
    private var player: ExoPlayer? = null

    val span get() = fullSpan / (1 shl zoom)
    fun viewLo() = if (wf.span > 0) wf.lo else cf - span / 2
    fun viewSpan() = if (wf.span > 0) wf.span else span
    val station: Station? get() = stations.filter { abs(it.f - f) <= if (mode.startsWith("am") || mode == "sam") 1.5 else 0.6 }.maxByOrNull { it.rank * 10 - abs(it.f - f) }

    private data class Req(val f: Double, val m: String, val h: String, val wo: String, val z: Int, val cf: Double, val sq: Boolean, val bw: Int, val again: Int)

    fun set(nf: Double, nm: String = mode, nz: Int = zoom, center: Boolean = false) {
        val x = Math.round(nf * 1000) / 1000.0
        val was = f; val old = mode
        f = if (ow && hi > 0 && !free) x.coerceIn(lo, hi) else x.coerceIn(5.0, if (f > HF_TOP) 2_400_000.0 else HF_TOP)
        mode = nm
        if (f != was || mode != old) clearRds()
        fitWidth(old)
        val ranged = ow && hi > 0 && f in lo..hi                         // 0 = Verbindung wird gerade aufgebaut
        if (ow && hi > 0 && !ranged) { wf.reset(); cf = f }              // ueber den Rand: neuer Ausschnitt kommt gleich
        zoom = nz.coerceIn(0, zoomMax); fitMw()
        if (ow) zoomOw = zoom else zoomKiwi = zoom
        val s = span
        if (center || f < cf - s * 0.4 || f > cf + s * 0.4) cf = f
        val base = if (ranged) lo else 0.0
        if (ranged || (!ow && f <= HF_TOP)) cf = cf.coerceIn(base + s / 2, base + maxOf(s / 2, fullSpan - s / 2))
        save()
    }
    /** Beliebige Frequenz (eingetippt, Favorit, Band): passt der laufende Empfaenger nicht, sucht die Cloud einen anderen. */
    fun go(nf: Double, nm: String, nz: Int = zoom) {
        val fits = if (ow) nf in lo..hi || (free && nf > HF_TOP && f > HF_TOP) else nf <= HF_TOP
        if (fits) { set(nf, nm, nz, true); if (f > HF_TOP) fitStep(); return }
        if (host.isNotEmpty()) { host = "" }
        connecting()
        val old = mode
        f = Math.round(nf * 1000) / 1000.0; mode = nm; cf = f; clearRds(); fitWidth(old)
        fitStep()
        save(); again++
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
    private fun connecting(name: String = "") { wf.reset(); rssi = null; over = null; state = "start"; err = ""; note = ""; rxName = name; rxInfo = ""; rxId = ""; lo = 0.0; hi = 0.0 }
    fun move(dir: Int, repeat: Int = 0) {
        val s = step * if (repeat < 12) 1 else if (repeat < 40) 3 else 10
        val x = f / step
        val near = Math.rint(x)
        // erst auf das Raster einrasten, dann weiterlaufen
        val from = if (abs(x - near) < 1e-6) near * step else if (dir > 0) Math.floor(x) * step else Math.ceil(x) * step
        set(from + dir * s)
    }
    fun pickBand(start: Double, s: Double) { step = rasterFor(start, s); save() }
    fun pickStep(s: Double) { step = s; save() }
    /** Land oder Kontinent festlegen und dort automatisch empfangen; "" = wieder ueberall */
    fun pickRegion(wo: String, name: String) { region = wo; regionName = name; connecting(); receiver("") }
    /** fest gewaehlter Empfaenger aus der Liste eines Landes oder Kontinents */
    fun receiverIn(wo: String, name: String, o: JSONObject) { region = wo; regionName = name; receiver(o.optString("u"), o.optString("n")) }
    fun receiver(h: String, name: String = "") {
        if (h != host || state == "fehler") connecting(name)
        host = h
        if (h.isEmpty() && ow && f <= HF_TOP) cf = f
        save(); again++
    }
    /** zuletzt gehoerter Empfaenger mit seinem Land; Frequenz und Betriebsart bleiben */
    fun again(o: JSONObject) { region = o.optString("wo"); regionName = o.optString("won"); receiver(o.optString("u"), o.optString("n")) }
    /** voriger/naechster Empfaenger: die Cloud sucht den, der diese Frequenz jetzt auch liefert */
    fun stepReceiver(dir: Int) = scope.launch {
        if (player == null) return@launch
        try {
            val o = m.api().sdrTune(body().put("step", dir))
            if (o.optString("hn").isEmpty()) throw java.io.IOException("Dafür braucht es Cloud 1.153.0")
            connecting(o.optString("hn"))
            jump = o.optInt("jump"); host = o.optString("h"); save()
        } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { problem = e.message; delay(4000); if (problem == e.message) problem = null }
    }
    fun toggleSquelch() { squelch = !squelch; save() }
    private fun remember(u: String, n: String) {
        val a = recent.firstOrNull()
        if (a?.optString("u") == u && a.optDouble("f") == f && a.optString("m") == mode) return
        recent = (listOf(JSONObject().put("u", u).put("n", n).put("f", f).put("m", mode).put("wo", region).put("won", regionName)) + recent.filter { it.optString("u") != u }).take(6)
        sp.edit().putString("recent", JSONArray(recent).toString()).apply()
    }
    private fun save() = sp.edit().putFloat("f", f.toFloat()).putString("m", mode).putFloat("step", step.toFloat()).putInt("z", zoomKiwi).putInt("zo", zoomOw).putBoolean("sq", squelch).putString("h", host).putString("wo", region).putString("won", regionName).putInt("mw", mw).putInt("mwn", mwNow).apply()

    fun start(ctx: Context) {
        if (player != null) return
        val lc = DefaultLoadControl.Builder().setBufferDurationsMs(1500, 6000, 500, 1000).build()
        player = ExoPlayer.Builder(ctx).setLoadControl(lc)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true)
            .build().also { p ->
                p.addListener(object : Player.Listener {
                    override fun onPlayerError(error: PlaybackException) { scope.launch { delay(1500); url = ""; again++ } }
                    override fun onPlaybackStateChanged(s: Int) { if (s == Player.STATE_ENDED) scope.launch { delay(500); url = ""; again++ } }
                })
            }
        paused = false; running = true
        url = ""; n = 0; cf = f
        again++
    }
    /** App verlassen oder Pause: Ton aus und Platz am Empfaenger freigeben */
    fun stop() {
        player?.release(); player = null; running = false
        url = ""; state = "aus"; rssi = null
        @OptIn(kotlinx.coroutines.DelicateCoroutinesApi::class)
        kotlinx.coroutines.GlobalScope.launch { runCatching { m.api().sdrStop(id) } }
    }

    // ---------- Aufnahme auf dem Server ----------
    /** Beginn der laufenden Aufnahme (SystemClock.elapsedRealtime), 0 = keine */
    var recAt by mutableLongStateOf(0L)
    private var recHold = 0L
    private fun takeRec(r: JSONObject?) {
        val now = android.os.SystemClock.elapsedRealtime()
        if (now < recHold) return                                          // Antwort von vor dem Knopfdruck
        val t = if (r == null) 0L else now - r.optLong("sec") * 1000
        if (r == null || recAt == 0L || abs(t - recAt) > 1500) recAt = t
    }
    /** Aufnahme starten oder beenden: aufgenommen wird, was hier zu hoeren ist, auch nach dem Verlassen der App */
    fun toggleRec() = scope.launch {
        try {
            val on = recAt == 0L
            if (on && player == null) return@launch
            val now = android.os.SystemClock.elapsedRealtime()
            recHold = 0
            val name = rdsName.ifEmpty { station?.name } ?: favs.firstOrNull { it.optDouble("f") == f && it.optString("m") == mode }?.optString("n") ?: ""
            takeRec(m.api().sdrRec(JSONObject().put("id", id).put("on", on).put("n", name)).optJSONObject("rec"))
            recHold = now + 2500
            problem = null
        } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { problem = e.message; delay(5000); if (problem == e.message) problem = null }
    }
    suspend fun recs(): List<JSONObject> = list(m.api().sdrRecs().optJSONArray("list"))
    suspend fun recDel(file: String): List<JSONObject> = list(m.api().sdrRecDel(file).optJSONArray("list"))
    suspend fun recStop(file: String) { m.api().sdrRec(JSONObject().put("file", file).put("on", false)); delay(1300) }
    fun recUrl(file: String) = m.api().full("/api/riffsdr/rec/$file")
    fun auth() = m.api().auth()
    /** Live-Ton stumm, solange eine Aufnahme laeuft */
    fun mute(on: Boolean) { player?.volume = if (on) 0f else 1f }

    private fun req() = Req(f, mode, host, region, zoom, cf, squelch, width, again)
    private fun body(r: Req = req()) = JSONObject().put("id", id).put("f", r.f).put("m", r.m).put("h", r.h).put("wo", r.wo).put("z", r.z).put("cf", r.cf).put("sq", r.sq).put("bw", r.bw)

    /** Aenderungen an die Cloud schicken (beim Drehen nur den neuesten Stand) */
    suspend fun sender() {
        snapshotFlow { req() }.conflate().collect { r ->
            if (player == null) return@collect
            try {
                val o = m.api().sdrTune(body(r))
                problem = null
                val u = o.optString("url")
                if (u.isNotEmpty() && u != url) {
                    url = u; n = 0; jump = 0; wf.reset()
                    player?.run { setMediaItem(MediaItem.fromUri(Uri.parse(m.api().full(u)))); prepare(); play() }
                }
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                problem = e.message ?: e.javaClass.simpleName
                scope.launch { delay(5000); if (problem != null) again++ }
            }
            delay(130)
        }
    }

    suspend fun poll() {
        while (true) {
            if (player == null || url.isEmpty()) { delay(300); continue }
            try {
                val o = m.api().sdrLive(id, n)
                if (url.isEmpty()) continue
                val st = o.optString("state")
                if (st == "aus") { url = ""; again++; delay(1000); continue }           // Cloud neu gestartet
                if (o.optInt("n") < n) n = 0 else n = o.optInt("n")
                val j = o.optInt("jump")
                if (j > jump && o.optString("h") != host && o.optString("wo", region) == region) {
                    jump = j; host = o.optString("h"); save()                    // der gewaehlte kann die Frequenz gerade nicht: die Cloud hat weitergeschaltet
                }
                if (o.optString("h") != host || o.optString("wo", region) != region) continue   // noch der Stand vor dem Umschalten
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
                val isOw = o.optBoolean("ow")
                val server = o.optDouble("span", span) * (1 shl o.optInt("z", zoom))
                if (rx != null && st == "hoert") {
                    if (isOw && ow && abs(o.optDouble("lo", 0.0) - lo) > 1) cf = f               // neuer Ausschnitt
                    lo = o.optDouble("lo", 0.0); hi = o.optDouble("hi", HF_TOP); zoomMax = o.optInt("zmax", 12)
                    if (isOw != ow) { ow = isOw; fullSpan = server; zoom = (if (ow) zoomOw else zoomKiwi).coerceIn(0, zoomMax); cf = f }
                }
                if (o.optInt("jump") > jump) {                                          // Frequenz gibt der Empfaenger vor
                    jump = o.optInt("jump"); f = o.optDouble("f", f); mode = o.optString("m", mode); cf = f; fitStep(); save()
                }
                if (st == "hoert" && host.isNotEmpty() && host == rxId) remember(host, rxName)
                rxInfo = rx?.let { listOf(it.optString("loc"), it.optInt("km").let { k -> if (k < 90000) "$k km" else "" }, it.optString("ant")).filter { s -> s.isNotEmpty() }.joinToString(" · ") } ?: ""
                fullSpan = server
                val a = o.optJSONArray("rows")
                val now = System.currentTimeMillis()
                if (a != null && a.length() > 0) lastRow = now
                else if (wf.span > 0 && now - lastRow > 4000) wf.reset()                // steht: kein altes Bild zeigen
                if (a != null) for (i in 0 until a.length()) {
                    val r = a.getJSONObject(i)
                    wf.add(r.optDouble("lo"), fullSpan / (1 shl r.optInt("z")), Base64.decode(r.optString("d"), Base64.DEFAULT))
                }
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                delay(1500)
            }
        }
    }

    suspend fun load() {
        while (true) {
            try {
                val o = m.api().sdrInfo()
                favs = list(o.optJSONArray("fav"))
                o.optJSONArray("bands")?.let { a -> bands = (0 until a.length()).map { a.getJSONArray(it) } }
                return
            } catch (e: kotlinx.coroutines.CancellationException) { throw e }
            catch (e: Exception) { problem = e.message; delay(5000) }
        }
    }
    suspend fun stations(lo: Double, hi: Double): List<Station> =
        list(m.api().sdrStations(id, lo, hi).optJSONArray("list")).map { Station(it.optDouble("f"), it.optString("n"), it.optString("l"), it.optString("c"), it.optInt("k"), it.optString("m"), it.optBoolean("mark")) }
    /** Stand der Verzeichnisse: {at, kiwi, ow, todo} */
    var stand by mutableStateOf<JSONObject?>(null)
    /** Empfaengerliste im gewaehlten Land oder Kontinent, sonst alle */
    suspend fun regional() = receivers(if (region.startsWith("k:")) "" else region, if (region.startsWith("k:")) region.drop(2) else "")
    suspend fun receivers(land: String = "", kont: String = ""): List<JSONObject> = m.api().sdrReceivers(f, land, kont, mode, recent.map { it.optString("u") }).let {
        stand = it
        recentOk = list(JSONArray(recent)).filter { r -> val a = it.optJSONArray("can"); a != null && (0 until a.length()).any { i -> a.optString(i) == r.optString("u") } }
        list(it.optJSONArray("list"))
    }
    /** davon die, die auch die eingestellte Frequenz koennen */
    var recentOk by mutableStateOf<List<JSONObject>>(emptyList())
        private set
    suspend fun refresh() { stand = m.api().sdrRefresh() }
    suspend fun places(): List<JSONObject> = list(m.api().sdrPlaces(f)?.optJSONArray("list"))

    fun isFav() = favs.any { it.optDouble("f") == f && it.optString("m") == mode }
    fun toggleFav() = scope.launch {
        try {
            val b = JSONObject().put("op", if (isFav()) "del" else "add").put("f", f).put("m", mode).put("n", rdsName.ifEmpty { station?.name } ?: freq(f))
            favs = list(m.api().sdrFav(b).optJSONArray("fav"))
        } catch (e: Exception) { problem = e.message }
    }
    /** naechste/vorige Station laut Sendeplan */
    fun seek(dir: Int) = scope.launch {
        try {
            val near = if (dir > 0) f + 1.0 to f + 1500 else f - 1500 to f - 1.0
            val l = stations(near.first.coerceAtLeast(5.0), near.second).filter { it.rank >= 2 }.ifEmpty { return@launch }
            tuneTo(if (dir > 0) l.first() else l.last())
        } catch (e: Exception) { problem = e.message }
    }
    fun tuneTo(s: Station) = set(s.f, s.mode.ifEmpty { if (s.mark) mode else modeFor(s) })
    private fun modeFor(s: Station) = when {
        s.lang.startsWith("Morse") || s.lang.startsWith("Zeitzeichen") -> "cw"
        s.name.contains("Volmet", true) || s.lang.contains("HFDL") || s.lang.startsWith("Fernschreiben") -> "usb"
        mode == "amn" || mode == "sam" -> mode
        else -> "am"
    }
    private fun list(a: JSONArray?) = if (a == null) emptyList() else (0 until a.length()).map { a.getJSONObject(it) }
}

private enum class Pane { NONE, FREQ, MODE, STEP, WIDTH, FAV, BAND, STATIONS, RX, REC }

@Composable
fun SdrScreen(prefs: Prefs, m: TvModel, onSettings: () -> Unit) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val scope = rememberCoroutineScope()
    val s = remember { SdrModel(ctx, m, scope) }
    var pane by remember { mutableStateOf(Pane.NONE) }
    var typed by remember { mutableStateOf("") }
    val first = remember { FocusRequester() }
    val life = androidx.lifecycle.compose.LocalLifecycleOwner.current

    DisposableEffect(life) {
        val o = LifecycleEventObserver { _, e -> if (e == Lifecycle.Event.ON_START) s.start(ctx) else if (e == Lifecycle.Event.ON_STOP) s.stop() }
        life.lifecycle.addObserver(o)
        onDispose { life.lifecycle.removeObserver(o); s.stop() }
    }
    // Beim Hoeren kein Bildschirmschoner: der wuerde die App anhalten und damit den Ton
    val view = androidx.compose.ui.platform.LocalView.current
    DisposableEffect(s.paused) { view.keepScreenOn = !s.paused; onDispose { view.keepScreenOn = false } }
    LaunchedEffect(Unit) { s.load() }
    LaunchedEffect(Unit) { s.sender() }
    LaunchedEffect(Unit) { s.poll() }
    LaunchedEffect(Unit) { delay(300); runCatching { first.requestFocus() } }
    // Wasserfall gleichmaessig laufen lassen
    LaunchedEffect(Unit) {
        while (true) {
            if (s.wf.waiting > 0) s.wf.step()
            delay(if (s.wf.waiting > 12) 20L else if (s.wf.waiting > 5) 55L else 85L)
        }
    }
    // Stationsnamen fuer den Ausschnitt
    LaunchedEffect(s.cf, s.zoom) {
        delay(400)
        while (true) {
            runCatching { s.stations = s.stations((s.cf - s.span * 0.6).coerceAtLeast(5.0), s.cf + s.span * 0.6) }
            delay(60_000)
        }
    }
    // Tasten, die ueberall gelten: Ziffern, Programm +/-, Play/Pause
    DisposableEffect(Unit) {
        val h: (KeyEvent) -> Boolean = { e ->
            val k = e.keyCode
            val down = e.action == KeyEvent.ACTION_DOWN
            when {
                k in KeyEvent.KEYCODE_0..KeyEvent.KEYCODE_9 && pane == Pane.NONE -> { if (down) { typed = "${k - KeyEvent.KEYCODE_0}"; pane = Pane.FREQ }; true }
                k == KeyEvent.KEYCODE_CHANNEL_UP -> { if (down && e.repeatCount == 0) s.seek(1); true }
                k == KeyEvent.KEYCODE_CHANNEL_DOWN -> { if (down && e.repeatCount == 0) s.seek(-1); true }
                k == KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE || k == KeyEvent.KEYCODE_MEDIA_PLAY || k == KeyEvent.KEYCODE_MEDIA_PAUSE -> { if (down && e.repeatCount == 0) togglePause(s, ctx); true }
                else -> false
            }
        }
        RiffKeys.handler = h
        onDispose { if (RiffKeys.handler === h) RiffKeys.handler = null }
    }

    Column(Modifier.fillMaxSize().background(SDR_BG).padding(horizontal = 36.dp, vertical = 18.dp)) {
        Head(s, onSettings)
        Spacer(Modifier.height(8.dp))
        Box(Modifier.weight(1f).fillMaxWidth()) {
            Scope(s, Modifier.fillMaxSize(), first)
        }
        Spacer(Modifier.height(8.dp))
        // Empfaenger: ein Druck auf ◀ oder ▶ nimmt den vorigen/naechsten, die Mitte oeffnet die Liste
        Row(horizontalArrangement = Arrangement.spacedBy(7.dp), verticalAlignment = Alignment.CenterVertically) {
            Btn("", icon = Icons.Rounded.SkipPrevious) { s.stepReceiver(-1) }
            Surface(onClick = { pane = Pane.RX }, modifier = Modifier.weight(1f).height(40.dp), shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(20.dp)),
                colors = ClickableSurfaceDefaults.colors(containerColor = Color(0xFF101823), focusedContainerColor = CARD_F, contentColor = TXT, focusedContentColor = TXT),
                scale = ClickableSurfaceDefaults.scale(focusedScale = 1f), border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(2.dp, ACCENT)))) {
                Row(Modifier.fillMaxSize().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.SettingsInputAntenna, null, Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(listOf(s.rxName.ifEmpty { "Empfänger" }, s.rxInfo.removeSuffix("OpenWebRX").removeSuffix(" · ")).filter { it.isNotEmpty() }.joinToString(" · "),
                        fontSize = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            Btn("", icon = Icons.Rounded.SkipNext) { s.stepReceiver(1) }
            Btn("Automatisch" + if (s.region.isEmpty()) "" else " · " + s.regionName.let { if (it.length > 18) it.take(17) + "…" else it }, icon = if (s.host.isEmpty()) Icons.Rounded.Check else null) { s.receiver("") }
            if (s.ow && s.mode == "nbfm") Btn("Rauschsperre", icon = if (s.squelch) Icons.Rounded.Check else null) { s.toggleSquelch() }
            RecBtn(s)
            Btn("", icon = Icons.Rounded.LibraryMusic) { pane = Pane.REC }
            Btn("", icon = if (s.paused) Icons.Rounded.PlayArrow else Icons.Rounded.Pause) { togglePause(s, ctx) }
        }
        Spacer(Modifier.height(7.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(7.dp), verticalAlignment = Alignment.CenterVertically) {
            Btn("Frequenz") { typed = ""; pane = Pane.FREQ }
            Btn(when (s.mode) { "amn" -> "AM-N"; "sam" -> "SAM"; "wfm" -> "UKW"; "drm" -> "DRM"; else -> MODE_NAMES[s.mode] ?: s.mode }) { pane = Pane.MODE }
            Btn(stepName(s.step)) { pane = Pane.STEP }
            if (s.widths.isNotEmpty()) Btn("Breite " + widthName(if (s.width > 0) s.width else s.widthStd)) { pane = Pane.WIDTH }
            Btn("", icon = Icons.Rounded.ZoomOut, enabled = s.zoom > 0) { s.set(s.f, nz = s.zoom - 1, center = true) }
            Btn("", icon = Icons.Rounded.ZoomIn, enabled = s.zoom < s.zoomMax) { s.set(s.f, nz = s.zoom + 1, center = true) }
            Btn("", icon = if (s.isFav()) Icons.Rounded.Star else Icons.Rounded.StarBorder) { s.toggleFav() }
            Btn("Favoriten") { pane = Pane.FAV }
            Btn("Sender") { pane = Pane.STATIONS }
            Btn("Bänder") { pane = Pane.BAND }
        }
    }

    val close = { pane = Pane.NONE; scope.launch { delay(60); runCatching { first.requestFocus() } }; Unit }
    when (pane) {
        Pane.NONE -> {}
        Pane.FREQ -> FreqDialog(typed, close) { f -> s.go(f, guessMode(f, s)); close() }
        Pane.MODE -> {
            val l = MODE_NAMES.filter { (it.key != "wfm" || s.ow) && (it.key != "drm" || s.free) }.toList()
            ListDialog("Betriebsart", l.map { (k, v) -> Entry(v, modeHint(k), k == s.mode) }, close) { s.set(s.f, l[it].first); close() }
        }
        Pane.STEP -> ListDialog("Schrittweite", STEPS.map { Entry(stepName(it), "", it == s.step) }, close) { s.pickStep(STEPS[it]); close() }
        Pane.WIDTH -> ListDialog("Bandbreite für ${MODE_NAMES[s.mode]}", listOf(Entry("Standard", widthName(s.widthStd), s.width == 0)) + s.widths.map { Entry(widthName(it), "", it == s.width) }, close,
            hint = "Schmaler: weniger Störungen vom Nachbarsender. Breiter: vollerer Klang.") { s.pickWidth(if (it == 0) 0 else s.widths[it - 1]); close() }
        Pane.FAV -> ListDialog("Favoriten", s.favs.map { Entry(it.optString("n"), "${freq(it.optDouble("f"))} · ${MODE_NAMES[it.optString("m")]}", it.optDouble("f") == s.f) }, close,
            hint = "Eintrag löschen: einstellen und ☆ drücken") { val x = s.favs[it]; s.go(x.optDouble("f"), x.optString("m")); close() }
        Pane.BAND -> ListDialog("Bänder", s.bands.map { Entry(it.getString(0), "${freqNum(it.getDouble(1))} – ${freq(it.getDouble(2))}", s.f in it.getDouble(1)..it.getDouble(2)) }, close) {
            val b = s.bands[it]
            s.pickBand(b.getDouble(3), b.getDouble(5))
            if (s.ow || b.getDouble(3) > HF_TOP) { s.go(b.getDouble(3), b.getString(4)); close(); return@ListDialog }
            // so weit zoomen, dass das Band gut ins Bild passt
            var z = 0; while (z < 12 && s.fullSpan / (1 shl (z + 1)) > (b.getDouble(2) - b.getDouble(1)) * 1.05) z++
            s.set(b.getDouble(3), b.getString(4), z, true); s.cf = ((b.getDouble(1) + b.getDouble(2)) / 2).coerceAtLeast(s.span / 2)
            close()
        }
        Pane.STATIONS -> StationsDialog(s, close)
        Pane.RX -> ReceiverDialog(s, close)
        Pane.REC -> RecDialog(s, close)
    }
}

private fun togglePause(s: SdrModel, ctx: Context) { if (s.paused) s.start(ctx) else { s.stop(); s.paused = true } }

private fun modeHint(k: String) = when (k) {
    "am" -> "Rundfunk"; "amn" -> "bei Störungen vom Nachbarsender"; "sam" -> "weniger Schwund"; "lsb" -> "Amateurfunk unter 10 MHz"
    "usb" -> "Amateurfunk über 10 MHz, Flug- und Seefunk"; "cw" -> "Morse"; "wfm" -> "UKW 87,5–108 MHz"; "drm" -> "digitaler Rundfunk auf Kurzwelle"; else -> "CB, 2 m, 70 cm, PMR"
}

/** Bei Direkteingabe passende Betriebsart: im Amateurband SSB, sonst bleibt AM bzw. die gewaehlte */
private fun guessMode(f: Double, s: SdrModel): String {
    val b = s.bands.firstOrNull { f in it.getDouble(1)..it.getDouble(2) }
    return b?.getString(4) ?: if (f > HF_TOP) "nbfm" else if (s.f > HF_TOP || s.mode == "drm") "am" else s.mode
}

// ======================= Kopf: Frequenz, Station, S-Meter =======================
@Composable
private fun Head(s: SdrModel, onSettings: () -> Unit) {
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) { while (true) { now = System.currentTimeMillis(); delay(1000) } }
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.height(84.dp)) {
        Column(Modifier.width(118.dp)) {
            Text("RiffSDR", fontSize = 24.sp, fontWeight = FontWeight.Bold, color = TXT, maxLines = 1)
            Text("by RiffOS", fontSize = 11.sp, fontWeight = FontWeight.SemiBold, color = ACCENT)
        }
        Column(Modifier.width(252.dp)) {
            Row(verticalAlignment = Alignment.Bottom) {
                Text(freqNum(s.f), fontSize = if (freqNum(s.f).length > 7) 38.sp else 46.sp, fontWeight = FontWeight.Bold, color = LAMP, maxLines = 1)
                Text(" " + freqUnit(s.f), fontSize = 18.sp, color = DIM, modifier = Modifier.padding(bottom = 8.dp))
            }
        }
        Column(Modifier.weight(1f).padding(end = 16.dp)) {
            val st = s.station
            Text(s.rdsName.ifEmpty { st?.name } ?: (s.bands.firstOrNull { s.f in it.getDouble(1)..it.getDouble(2) }?.getString(0) ?: " "), fontSize = 21.sp, fontWeight = FontWeight.SemiBold,
                color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(s.rdsLine.ifEmpty { null } ?: st?.let { listOf(it.lang, it.land, if (it.mark) "Lesezeichen des Empfängers" else "laut Sendeplan").filter { x -> x.isNotEmpty() }.joinToString(" · ") } ?: (MODE_NAMES[s.mode] ?: ""),
                fontSize = 13.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
            val p = s.problem
            val (txt, col) = when {
                s.paused -> "Angehalten – der Empfänger ist freigegeben" to DIM
                p != null -> "⚠ $p" to RED
                s.state == "fehler" -> "⚠ ${s.err}" to RED
                s.note.isNotEmpty() -> s.note to YELLOW
                s.state == "hoert" -> (s.rxName + if (!s.squelchOpen) " · Rauschsperre zu" else "") to GREEN
                else -> ("Verbinde mit " + s.rxName.ifEmpty { "Empfänger" } + " …") to YELLOW
            }
            Text(txt, fontSize = 13.sp, color = col, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        SMeter(s.rssi, s.over)
        Spacer(Modifier.width(16.dp))
        Updater.available?.let { u -> Btn("Update ${u.version}", icon = Icons.Rounded.SystemUpdate, primary = true, onClick = onSettings); Spacer(Modifier.width(8.dp)) }
        Text(java.text.SimpleDateFormat("HH:mm", Locale.GERMANY).format(java.util.Date(now)), fontSize = 24.sp, color = TXT)
        Spacer(Modifier.width(10.dp))
        Btn("", icon = Icons.Rounded.Settings, onClick = onSettings)
    }
}

@Composable
private fun SMeter(dbm: Double?, over: Double?) {
    // S0 (-127 dBm) bis S9+60 (-13 dBm), S9 bei 47 %
    val x = dbm?.let { ((it + 127) / 114).toFloat().coerceIn(0f, 1f) } ?: over?.let { (it / 60).toFloat().coerceIn(0f, 1f) } ?: 0f       // OpenWebRX: dB ueber dem Rauschen
    Column(Modifier.width(150.dp)) {
        Row {
            Text(dbm?.let { sUnits(it) } ?: over?.let { "${maxOf(0, it.roundToInt())} dB" } ?: "S –", fontSize = 18.sp, fontWeight = FontWeight.Bold, color = TXT)
            Spacer(Modifier.weight(1f))
            Text(dbm?.let { "${it.roundToInt()} dBm" } ?: if (over != null) "über Rauschen" else "", fontSize = 13.sp, color = DIM)
        }
        Spacer(Modifier.height(4.dp))
        Canvas(Modifier.fillMaxWidth().height(12.dp).clip(RoundedCornerShape(3.dp)).background(Color(0xFF1A2430))) {
            val n = 30
            val w = size.width / n
            for (i in 0 until n) if (i < x * n) drawRect(if (i < n * 0.47f) GREEN else RED, Offset(i * w, 0f), Size(w - 2f, size.height))
        }
    }
}

// ======================= Spektrum + Wasserfall =======================
@Composable
private fun Scope(s: SdrModel, modifier: Modifier, fr: FocusRequester) {
    var focus by remember { mutableStateOf(false) }
    val tm = rememberTextMeasurer(64)
    val img = remember { s.wf.bmp.asImageBitmap() }
    Box(modifier.clip(RoundedCornerShape(12.dp)).border(BorderStroke(2.dp, if (focus) ACCENT else Color(0xFF1E2A36)), RoundedCornerShape(12.dp))
        .focusRequester(fr).onFocusChanged { focus = it.isFocused }
        .onKeyEvent { e ->
            val n = e.nativeKeyEvent
            val dir = when (n.keyCode) { KeyEvent.KEYCODE_DPAD_LEFT -> -1; KeyEvent.KEYCODE_DPAD_RIGHT -> 1; else -> 0 }
            if (dir != 0) { if (n.action == KeyEvent.ACTION_DOWN) s.move(dir, n.repeatCount); true }
            else if (n.keyCode == KeyEvent.KEYCODE_DPAD_CENTER || n.keyCode == KeyEvent.KEYCODE_ENTER) { if (n.action == KeyEvent.ACTION_UP) s.seek(1); true }
            else false
        }.focusable()) {
        // Zwei Ebenen: Der Wasserfall laeuft 12-mal je Sekunde, Schrift und Skala nur bei Aenderungen
        Canvas(Modifier.fillMaxSize().graphicsLayer { }) {
            val top = s.wf.top                                     // liest den Zustand: neue Zeile -> neu zeichnen
            val w = size.width
            val labelH = 34.dp.toPx(); val specH = size.height * 0.27f; val scaleH = 20.dp.toPx()
            val y0 = labelH + specH + scaleH
            // Wasserfall (Ringbild in zwei Teilen)
            val h = size.height - y0
            val a = WF_H - top
            val ha = h * a / WF_H
            if (s.wf.span > 0) {
                drawImage(img, IntOffset(0, top), IntSize(WF_W, a), IntOffset(0, y0.toInt()), IntSize(w.toInt() + 1, ha.toInt() + 1), filterQuality = FilterQuality.Low)
                if (top > 0) drawImage(img, IntOffset(0, 0), IntSize(WF_W, top), IntOffset(0, (y0 + ha).toInt()), IntSize(w.toInt() + 1, (h - ha).toInt() + 1), filterQuality = FilterQuality.Low)
            }
            // Spektrum
            val base = labelH + specH
            if (s.wf.span > 0) {
                val path = androidx.compose.ui.graphics.Path().apply {
                    moveTo(0f, base)
                    for (i in 0 until WF_W step 2) lineTo(i * w / WF_W, base - maxOf(s.wf.spec[i], s.wf.spec[i + 1]) * specH * 0.95f)
                    lineTo(w, base); close()
                }
                drawPath(path, androidx.compose.ui.graphics.Brush.verticalGradient(listOf(Color(0xCC35D0D8), Color(0x331773C4)), labelH, base))
            }
        }
        Canvas(Modifier.fillMaxSize().graphicsLayer { }) {
            val w = size.width
            val labelH = 34.dp.toPx(); val specH = size.height * 0.27f; val scaleH = 20.dp.toPx()
            val lo = s.viewLo(); val sp = s.viewSpan()
            val base = labelH + specH
            fun x(f: Double) = ((f - lo) / sp * w).toFloat()
            // Skala
            drawRect(Color(0xFF101823), Offset(0f, base), Size(w, scaleH))
            val step = listOf(0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0, 200.0, 500.0, 1000.0, 2000.0, 5000.0).first { sp / it <= 11 }
            var t = Math.ceil(lo / step) * step
            while (t < lo + sp) {
                val px = x(t)
                drawLine(Color(0x33FFFFFF), Offset(px, labelH), Offset(px, base + 5.dp.toPx()), 1f)
                val l = tm.measure(freqNum(t), TextStyle(fontSize = 11.sp, color = DIM))
                if (px - l.size.width / 2 > 0 && px + l.size.width / 2 < w) drawText(l, topLeft = Offset(px - l.size.width / 2, base + 4.dp.toPx()))
                t += step
            }
            // Stationsnamen, zwei Zeilen, wichtigste zuerst
            val used = arrayOf(mutableListOf<ClosedFloatingPointRange<Float>>(), mutableListOf())
            for (q in s.stations.sortedByDescending { it.rank }) {
                if (q.f < lo || q.f > lo + sp) continue
                val l = tm.measure(q.name, TextStyle(fontSize = 11.sp, color = if (q.rank >= 3) TXT else DIM), maxLines = 1)
                val px = x(q.f)
                val a0 = (px - l.size.width / 2).coerceIn(8.dp.toPx(), maxOf(8.dp.toPx(), w - l.size.width - 8.dp.toPx())); val b0 = a0 + l.size.width + 8
                val row = used.indices.firstOrNull { r -> used[r].none { it.start < b0 && it.endInclusive > a0 } } ?: continue
                used[row].add(a0..b0)
                drawText(l, topLeft = Offset(a0, 2.dp.toPx() + row * 15.dp.toPx()))
                drawLine(Color(0x66ECEFF1), Offset(px, (row + 1) * 16.dp.toPx()), Offset(px, labelH + 6.dp.toPx()), 1.5f)
            }
            // eingestellte Frequenz mit Filterbreite
            val (fa, fb) = s.cut ?: when (s.mode) { "lsb" -> -2.7 to -0.3; "usb" -> 0.3 to 2.7; "cw" -> -0.2 to 0.2; "amn" -> -2.5 to 2.5; "nbfm" -> -6.0 to 6.0; "wfm" -> -75.0 to 75.0; "drm" -> -5.0 to 5.0; else -> -4.9 to 4.9 }
            drawRect(LAMP.copy(alpha = 0.16f), Offset(x(s.f + fa), labelH), Size((x(s.f + fb) - x(s.f + fa)).coerceAtLeast(2f), size.height - labelH))
            drawLine(LAMP, Offset(x(s.f), labelH), Offset(x(s.f), size.height), 2.5f)
        }
        if (s.wf.span <= 0) Text(
            when { s.paused -> "Angehalten"; s.state == "fehler" || s.problem != null -> "Kein Empfang"; s.hasWf == false -> "Dieser Empfänger hat gerade keinen Wasserfall frei – der Ton läuft"; s.state == "hoert" -> "Wasserfall wird verbunden – der Ton läuft"; else -> "Verbinde …" },
            color = DIM, fontSize = 18.sp, modifier = Modifier.align(Alignment.Center).padding(top = 60.dp))
        if (focus) Text("◀ ▶ Frequenz   ·   OK nächster Sender   ·   ▼ Tasten", color = TXT, fontSize = 12.sp,
            modifier = Modifier.align(Alignment.BottomEnd).padding(8.dp).background(Color(0xAA070B14), RoundedCornerShape(6.dp)).padding(horizontal = 8.dp, vertical = 3.dp))
    }
}

// ======================= Fenster =======================
private class Entry(val t: String, val sub: String = "", val on: Boolean = false)

@Composable
private fun Panel(title: String, onClose: () -> Unit, width: Int = 520, content: @Composable ColumnScope.() -> Unit) {
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize().padding(vertical = 24.dp, horizontal = 36.dp), contentAlignment = Alignment.CenterEnd) {
            Column(Modifier.width(width.dp).fillMaxHeight().background(CARD.copy(alpha = 0.97f), RoundedCornerShape(16.dp)).padding(20.dp)) {
                Text(title, fontSize = 22.sp, fontWeight = FontWeight.Bold, color = TXT)
                Spacer(Modifier.height(10.dp))
                content()
            }
        }
    }
}

@Composable
private fun ColumnScope.Entries(items: List<Entry>, first: Int = items.indexOfFirst { it.on }, onLong: ((Int) -> Unit)? = null, onPick: (Int) -> Unit) {
    val start = first.coerceAtLeast(0)
    val ls = rememberLazyListState(initialFirstVisibleItemIndex = maxOf(0, start - 2))
    val fr = remember { FocusRequester() }
    LaunchedEffect(items.isNotEmpty()) { delay(120); runCatching { fr.requestFocus() } }
    LazyColumn(state = ls, modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp), contentPadding = PaddingValues(4.dp)) {
        itemsIndexed(items) { i, e ->
            Surface(onClick = { onPick(i) }, onLongClick = onLong?.let { { it(i) } }, modifier = Modifier.fillMaxWidth().then(if (i == start) Modifier.focusRequester(fr) else Modifier),
                shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(10.dp)),
                colors = ClickableSurfaceDefaults.colors(containerColor = if (e.on) CARD_ON else BG, focusedContainerColor = CARD_F, contentColor = TXT, focusedContentColor = TXT),
                scale = ClickableSurfaceDefaults.scale(focusedScale = 1.01f),
                border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(2.dp, ACCENT)))) {
                Row(Modifier.padding(horizontal = 14.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(e.t, fontSize = 17.sp, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (e.sub.isNotEmpty()) Text(e.sub, fontSize = 13.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    if (e.on) Icon(Icons.Rounded.Check, null, tint = ACCENT, modifier = Modifier.size(20.dp))
                }
            }
        }
    }
}

@Composable
private fun ListDialog(title: String, items: List<Entry>, onClose: () -> Unit, hint: String = "", onPick: (Int) -> Unit) = Panel(title, onClose) {
    if (items.isEmpty()) Text("Noch nichts eingetragen", color = DIM, fontSize = 16.sp)
    Entries(items, onPick = onPick)
    if (hint.isNotEmpty()) Text(hint, color = DIM, fontSize = 12.sp)
}

@Composable
private fun StationsDialog(s: SdrModel, onClose: () -> Unit) {
    var list by remember { mutableStateOf<List<Station>?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(Unit) {
        try { list = s.stations(maxOf(148.0, if (s.ow && s.f > HF_TOP) s.lo else s.f - 1500), if (s.ow && s.f > HF_TOP) s.hi else s.f + 1500).filter { it.rank >= 2 } } catch (e: Exception) { err = e.message }
    }
    val marks = s.f > HF_TOP
    Panel(if (marks) "Lesezeichen des Empfängers" else "Jetzt auf Sendung (laut Sendeplan)", onClose) {
        val l = list
        if (l == null) Text(err ?: "Lade …", color = if (err != null) RED else DIM, fontSize = 16.sp)
        else {
            if (l.isEmpty()) Text(if (marks) "Dieser Empfänger hat hier keine Lesezeichen" else "In diesem Bereich steht gerade nichts im Sendeplan", color = DIM, fontSize = 16.sp)
            val near = l.indices.minByOrNull { abs(l[it].f - s.f) } ?: 0
            Entries(l.map { Entry(it.name, listOf(freq(it.f), it.lang, it.land).filter { x -> x.isNotEmpty() }.joinToString(" · "), abs(it.f - s.f) <= 1.5) }, near) { s.tuneTo(l[it]); onClose() }
        }
        if (!marks) Text("Quelle: EiBi, ±1500 kHz um die eingestellte Frequenz", color = DIM, fontSize = 12.sp)
    }
}

/** ● startet die Aufnahme auf dem Server, mit Laufzeit beendet der Knopf sie */
@Composable
private fun RecBtn(s: SdrModel) {
    var now by remember { mutableLongStateOf(android.os.SystemClock.elapsedRealtime()) }
    LaunchedEffect(s.recAt) { while (s.recAt > 0) { now = android.os.SystemClock.elapsedRealtime(); if (now - s.recAt > REC_MAX_MS + 3000) s.recAt = 0; delay(500) } }
    val on = s.recAt > 0                                                    // ein Knopf fuer beides, sonst springt der Fokus weg
    Btn(if (on) "Stopp " + clock(now - s.recAt) else "", icon = if (on) Icons.Rounded.Stop else Icons.Rounded.FiberManualRecord, enabled = on || !s.paused) { s.toggleRec() }
}

/** Aufnahmen vom Server anhoeren (OK an/aus, ◀ ▶ springt), lang OK zeigt das Log: was wann ueber welchen Empfaenger lief */
@Composable
private fun RecDialog(s: SdrModel, onClose: () -> Unit) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val scope = rememberCoroutineScope()
    var list by remember { mutableStateOf<List<JSONObject>?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var cur by remember { mutableStateOf("") }
    var kill by remember { mutableStateOf<JSONObject?>(null) }             // Aufnahme, deren Log offen ist
    var sure by remember { mutableStateOf(false) }
    var pos by remember { mutableLongStateOf(0L) }
    var dur by remember { mutableLongStateOf(0L) }
    var plays by remember { mutableStateOf(false) }
    val p = remember {
        val http = androidx.media3.datasource.DefaultHttpDataSource.Factory().setDefaultRequestProperties(s.auth())
        ExoPlayer.Builder(ctx).setMediaSourceFactory(androidx.media3.exoplayer.source.DefaultMediaSourceFactory(ctx).setDataSourceFactory(http)).build()
    }
    DisposableEffect(Unit) {
        p.addListener(object : Player.Listener { override fun onPlayerError(error: PlaybackException) { err = "Die Aufnahme lässt sich nicht abspielen"; cur = "" } })
        onDispose { p.release(); s.mute(false) }
    }
    LaunchedEffect(Unit) { try { list = s.recs() } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { err = e.message } }
    LaunchedEffect(Unit) { while (true) { pos = p.currentPosition; dur = p.duration.coerceAtLeast(0); plays = p.isPlaying; s.mute(p.playWhenReady && cur.isNotEmpty() && p.playbackState != Player.STATE_ENDED); delay(300) } }
    fun work(f: suspend () -> Unit) = scope.launch { try { err = null; f() } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { err = e.message } }
    fun start(file: String, at: Long = 0) { err = null; cur = file; p.setMediaItem(MediaItem.fromUri(s.recUrl(file)), at); p.prepare(); p.play() }
    fun logSub(o: JSONObject) = listOf(if (o.optString("n").isEmpty()) "" else freq(o.optDouble("f")), MODE_NAMES[o.optString("m")] ?: "", o.optString("rx"), o.optString("land")).filter { it.isNotEmpty() }.joinToString(" · ")
    fun name(o: JSONObject) = o.optString("n").ifEmpty { freq(o.optDouble("f")) }
    fun toggle() { if (p.playbackState == Player.STATE_ENDED) { p.seekTo(0); p.play() } else if (p.playWhenReady) p.pause() else p.play() }
    val day = remember { java.text.SimpleDateFormat("dd.MM. HH:mm", Locale.GERMANY) }
    Panel("Aufnahmen", { if (kill != null) kill = null else onClose() }, 620) {
        Column(Modifier.weight(1f).onPreviewKeyEvent { e ->
            val k = e.nativeKeyEvent
            val jump = when (k.keyCode) { KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_MEDIA_REWIND -> -30_000L; KeyEvent.KEYCODE_DPAD_RIGHT, KeyEvent.KEYCODE_MEDIA_FAST_FORWARD -> 30_000L; else -> 0L }
            when {
                kill != null || cur.isEmpty() -> false
                jump != 0L -> { if (k.action == KeyEvent.ACTION_DOWN) p.seekTo((p.currentPosition + jump).coerceIn(0, maxOf(0, p.duration - 1000))); true }
                k.keyCode == KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE || k.keyCode == KeyEvent.KEYCODE_MEDIA_PLAY || k.keyCode == KeyEvent.KEYCODE_MEDIA_PAUSE -> { if (k.action == KeyEvent.ACTION_DOWN && k.repeatCount == 0) toggle(); true }
                else -> false
            }
        }) {
            err?.let { Text(it, color = RED, fontSize = 15.sp) }
            val l = list; val x = kill
            androidx.compose.runtime.key(x != null, sure) {
                if (x != null) {
                    val log = x.optJSONArray("log").let { a -> (0 until (a?.length() ?: 0)).map { a!!.getJSONObject(it) } }
                    val file = x.optString("file")
                    Text("„${name(x)}“ vom ${day.format(java.util.Date(x.optLong("at") * 1000))}", color = TXT, fontSize = 17.sp)
                    Text(if (log.isEmpty()) "Zu dieser Aufnahme gibt es kein Log" else "Log: OK spielt ab dieser Stelle", color = DIM, fontSize = 13.sp)
                    Spacer(Modifier.height(8.dp))
                    Entries(log.map { Entry(clock(it.optLong("t") * 1000) + "  " + name(it), logSub(it)) } +
                        (if (sure) listOf(Entry("Doch behalten"), Entry("Wirklich löschen", "endgültig vom Server")) else listOf(Entry("Zurück"), Entry("Löschen …"))), if (sure) log.size else 0) {
                        when {
                            it < log.size -> { kill = null; start(file, log[it].optLong("t") * 1000) }
                            it == log.size -> if (sure) sure = false else kill = null
                            !sure -> sure = true
                            else -> { kill = null; work { if (cur == file) { p.stop(); cur = "" }; list = s.recDel(file) } }
                        }
                    }
                } else if (l == null) { if (err == null) Text("Lade …", color = DIM, fontSize = 16.sp) }
                else if (l.isEmpty()) Text("Noch keine Aufnahme. Der Knopf ● unter dem Wasserfall nimmt auf, höchstens 90 Minuten.", color = DIM, fontSize = 16.sp)
                else {
                    Entries(l.map { o ->
                        val run = o.optBoolean("run"); val on = o.optString("file") == cur
                        Entry((if (run) "● " else "") + name(o),
                            if (on) (if (plays) "▶ " else "Pause ") + clock(pos) + " / " + clock(dur)
                            else listOf(day.format(java.util.Date(o.optLong("at") * 1000)), if (run) "läuft, OK beendet" else clock(o.optLong("sec") * 1000), if (o.optString("n").isEmpty()) "" else freq(o.optDouble("f")), o.optString("band"), o.optString("rx")).filter { it.isNotEmpty() }.joinToString(" · "), on)
                    }, onLong = { if (!l[it].optBoolean("run")) { sure = false; kill = l[it] } }) {
                        val o = l[it]; val file = o.optString("file")
                        when {
                            o.optBoolean("run") -> work { s.recStop(file); list = s.recs() }
                            file == cur -> toggle()
                            else -> start(file)
                        }
                    }
                }
            }
        }
        if (kill == null && !list.isNullOrEmpty()) Text("OK anhören und anhalten · ◀ ▶ 30 Sekunden · OK lang drücken: Log und löschen", color = DIM, fontSize = 12.sp)
    }
}

/** Wo im Empfaengerfenster: Start, Kontinente, Laender eines Kontinents, Empfaenger dort */
private sealed interface Ort {
    data object Start : Ort
    data object Welt : Ort
    data class Kontinent(val k: JSONObject) : Ort
    data class Liste(val name: String, val land: String, val kont: String, val back: Ort) : Ort { val wo get() = land.ifEmpty { "k:$kont" } }
}

private fun standText(o: JSONObject?): String {
    if (o == null || o.optLong("at") == 0L) return "Verzeichnisse neu laden"
    val t = java.text.SimpleDateFormat("HH:mm", Locale.GERMANY).format(java.util.Date(o.optLong("at") * 1000))
    val todo = o.optInt("todo")
    return "Stand $t Uhr · ${o.optInt("kiwi")} Kurzwelle, ${o.optInt("ow")} UKW/2 m/70 cm u. a." + if (todo > 0) " · frage noch $todo ab" else ""
}

private fun rxEntry(o: JSONObject, s: SdrModel) = Entry(o.optString("n"),
    "${o.optString("land").let { if (it.isEmpty()) "" else "$it · " }}${o.optInt("km").let { if (it < 90000) "$it km · " else "" }}" +
        (o.optJSONArray("band")?.let { "${it.optString(0)} (${freqNum(it.optDouble(1))} – ${freq(it.optDouble(2))})" }
            ?: "Rauschabstand ${o.optInt("snr")} dB · ${o.optInt("users")}/${o.optInt("max")} belegt"),
    o.optString("u") == s.host)

@Composable
private fun ReceiverDialog(s: SdrModel, onClose: () -> Unit) {
    var ort by remember { mutableStateOf<Ort>(Ort.Start) }
    var list by remember { mutableStateOf<List<JSONObject>?>(null) }
    var places by remember { mutableStateOf<List<JSONObject>?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }                     // „Liste aktualisieren“ gedrueckt
    var done by remember { mutableIntStateOf(0) }
    val fresh = done > 0
    LaunchedEffect(ort, reload) {
        err = null
        try {
            when (val o = ort) {
                Ort.Start -> {
                    list = null
                    if (reload > done) { done = reload; s.refresh(); places = null }
                    list = s.regional()
                    // neue Empfaenger fragt die Cloud im Hintergrund ab: Liste nachziehen, bis sie fertig ist
                    var n = 0
                    while ((s.stand?.optInt("todo") ?: 0) > 0 && n++ < 40) { delay(3000); val x = s.regional(); if (x.size != list?.size) list = x }
                }
                Ort.Welt -> if (places == null) places = s.places()
                is Ort.Liste -> { list = null; list = s.receivers(o.land, o.kont) }
                else -> {}
            }
        } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { err = e.message }
    }
    val back = { when (val o = ort) { Ort.Start -> onClose(); Ort.Welt -> ort = Ort.Start; is Ort.Kontinent -> ort = Ort.Welt; is Ort.Liste -> ort = o.back } }
    val wait: @Composable () -> Unit = { Text(err ?: "Lade …", color = if (err != null) RED else DIM, fontSize = 16.sp) }
    val title = when (val o = ort) { Ort.Start -> "Empfänger"; Ort.Welt -> "Kontinent wählen"; is Ort.Kontinent -> o.k.optString("n"); is Ort.Liste -> o.name }
    Panel(title, back, 620) {
        androidx.compose.runtime.key(ort) {
            when (val o = ort) {
                Ort.Start -> {
                    Text("Für ${freq(s.f)}" + (if (s.rxInfo.isNotEmpty()) " · gerade: " + s.rxInfo else ""), color = DIM, fontSize = 13.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Spacer(Modifier.height(6.dp))
                    val l = list
                    if (l == null) wait()
                    else {
                        val rec = s.recentOk.filter { it.optString("u") != s.host }.take(4)
                        val here = s.region.isNotEmpty()                 // auf ein Land oder einen Kontinent festgelegt
                        val fix = listOfNotNull(
                            Entry(if (here) "Automatisch in ${s.regionName}" else "Automatisch", if (here) "bester freier Empfänger dort, bei Ausfall der nächste dort" else "bester freier Empfänger in der Nähe, bei Ausfall der nächste", s.host.isEmpty()),
                            Entry("Liste aktualisieren", standText(s.stand)),
                            Entry("Nach Land oder Kontinent …", if (here) "jetzt: ${s.regionName}" else "Empfänger weltweit, z. B. USA, Japan oder Australien"),
                            if (here) Entry("Alle Länder", "nicht mehr nur ${s.regionName}, sondern wieder in der Nähe") else null)
                        val top = fix +
                            rec.map { Entry("↺ " + it.optString("n"), "zuletzt gehört, kann auch ${freq(s.f)}") }
                        val all = top + l.map { rxEntry(it, s) }
                        Entries(all, if (fresh) 1 else all.indexOfFirst { it.on }) {
                            when {
                                it == 0 -> s.receiver("")
                                it == 1 -> { reload++; return@Entries }
                                it == 2 -> { ort = Ort.Welt; return@Entries }
                                it < fix.size -> s.pickRegion("", "")
                                it < top.size -> s.again(rec[it - fix.size])
                                else -> l[it - top.size].let { o -> s.receiver(o.optString("u"), o.optString("n")) }
                            }
                            onClose()
                        }
                    }
                }
                Ort.Welt -> {
                    val p = places
                    if (p == null) wait()
                    else if (p.isEmpty()) Text("Kein freier Empfänger für ${freq(s.f)}.", color = DIM, fontSize = 16.sp)
                    else Entries(p.map { Entry(it.optString("n"), "${it.optInt("count")} frei für ${freq(s.f)} · ${it.optJSONArray("lands")?.length() ?: 0} Länder") }) { ort = Ort.Kontinent(p[it]) }
                }
                is Ort.Kontinent -> {
                    val ls = o.k.optJSONArray("lands").let { a -> (0 until (a?.length() ?: 0)).map { a!!.getJSONObject(it) } }
                    Entries(listOf(Entry("Alle in ${o.k.optString("n")}", "${o.k.optInt("count")} frei, beste zuerst")) +
                        ls.map { Entry(it.optString("n"), "${it.optInt("count")} frei") }) {
                        ort = if (it == 0) Ort.Liste(o.k.optString("n"), "", o.k.optString("id"), o)
                        else Ort.Liste(ls[it - 1].optString("n"), ls[it - 1].optString("id"), "", o)
                    }
                }
                is Ort.Liste -> {
                    val l = list
                    if (l == null) wait()
                    else if (l.isEmpty()) Text("Gerade ist hier kein Empfänger frei.", color = DIM, fontSize = 16.sp)
                    else Entries(listOf(Entry("Automatisch in ${o.name}", "bester freier Empfänger dort, bei Ausfall der nächste dort", s.host.isEmpty() && s.region == o.wo)) + l.map { rxEntry(it, s) }) {
                        if (it == 0) s.pickRegion(o.wo, o.name) else s.receiverIn(o.wo, o.name, l[it - 1])
                        onClose()
                    }
                }
            }
        }
    }
}

/** Frequenz eintippen: Zifferntasten der Fernbedienung oder Tastenfeld im Bild */
@Composable
private fun FreqDialog(start: String, onClose: () -> Unit, onDone: (Double) -> Unit) {
    var t by remember { mutableStateOf(start) }
    val fr = remember { FocusRequester() }
    LaunchedEffect(Unit) { delay(120); runCatching { fr.requestFocus() } }
    val v = t.replace(',', '.').toDoubleOrNull()
    val asKhz = v?.takeIf { it in 5.0..2_400_000.0 }
    val asMhz = v?.times(1000)?.takeIf { it in 100.0..2_400_000.0 }
    fun put(c: Char) { if (c == ',' && (t.contains(',') || t.isEmpty())) return; if (t.length < 9) t += c }
    Panel("Frequenz", onClose, 360) {
        Text(t.ifEmpty { "–" }, fontSize = 34.sp, fontWeight = FontWeight.Bold, color = LAMP)
        Text("z. B. 6070 kHz, 7130,5 kHz oder 145,5 MHz", fontSize = 13.sp, color = DIM)
        Spacer(Modifier.height(14.dp))
        Column(Modifier.onKeyEvent { e ->
            val n = e.nativeKeyEvent
            if (n.keyCode in KeyEvent.KEYCODE_0..KeyEvent.KEYCODE_9) { if (n.action == KeyEvent.ACTION_DOWN) put('0' + (n.keyCode - KeyEvent.KEYCODE_0)); true } else false
        }, verticalArrangement = Arrangement.spacedBy(8.dp)) {
            for (row in listOf("123", "456", "789", ",0<")) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (c in row) Button(onClick = { if (c == '<') t = t.dropLast(1) else put(c) }, modifier = Modifier.width(92.dp).height(46.dp)
                    .then(if (c == '5' && start.isEmpty()) Modifier.focusRequester(fr) else Modifier)) {
                    Text(if (c == '<') "⌫" else "$c", fontSize = 20.sp, modifier = Modifier.fillMaxWidth(), textAlign = androidx.compose.ui.text.style.TextAlign.Center)
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for ((name, x) in listOf("kHz" to asKhz, "MHz" to asMhz)) Button(onClick = { if (x != null) onDone(x) }, modifier = Modifier.width(142.dp).height(46.dp)
                    .then(if (start.isNotEmpty() && name == "kHz") Modifier.focusRequester(fr) else Modifier)) {
                    Text(name, fontSize = 18.sp, modifier = Modifier.fillMaxWidth(), textAlign = androidx.compose.ui.text.style.TextAlign.Center)
                }
            }
        }
    }
}
