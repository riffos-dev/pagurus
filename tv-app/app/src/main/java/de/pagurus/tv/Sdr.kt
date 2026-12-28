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
 * RiffSDR: Kurzwelle (0–30 MHz) ueber oeffentliche KiwiSDR-Empfaenger. Empfangen wird in der Cloud (Plugin RIFFSDR,
 * riffsdr.py): Sie liefert Ton als MP3, Wasserfall-Zeilen, S-Meter und Stationsnamen. Die App bedient und zeigt an.
 * Beim Verlassen der App wird der Platz am Empfaenger sofort frei.
 */

private val MODE_NAMES = linkedMapOf("am" to "AM", "amn" to "AM schmal", "sam" to "AM synchron", "lsb" to "LSB", "usb" to "USB", "cw" to "CW", "nbfm" to "FM")
/** Sonderfall unter den Empfaengern: der WebSDR der Universitaet Twente als Originalseite im Fernseher (TwenteView) */
private const val TWENTE = "twente"
private const val TWENTE_URL = "http://websdr.ewi.utwente.nl:8901/"
private const val TWENTE_SPAN = 29160.0
private val TWENTE_MODES = mapOf("am" to "AM", "amn" to "AMN", "sam" to "AMSYNC", "lsb" to "LSB", "usb" to "USB", "cw" to "CW", "nbfm" to "FM")
private val STEPS = listOf(0.01, 0.1, 0.5, 1.0, 5.0, 9.0, 10.0, 100.0)
private val SDR_BG = Color(0xFF070B14)
private const val WF_W = 1024
private const val WF_H = 240

internal fun khz(f: Double): String {
    val s = String.format(Locale.GERMANY, "%.2f", f)
    return if (s.endsWith("0") && !s.endsWith(",00")) s.dropLast(1) else s.removeSuffix(",00")
}

private fun stepName(s: Double) = if (s < 1) "${(s * 1000).roundToInt()} Hz" else "${s.roundToInt()} kHz"

/** dBm -> S-Stufe (Kurzwelle: S9 = -73 dBm, 6 dB je Stufe) */
private fun sUnits(dbm: Double): String =
    if (dbm >= -73) "S9" + (((dbm + 73) / 10).roundToInt() * 10).let { if (it > 0) "+$it" else "" }
    else "S" + (9 + (dbm + 73) / 6).roundToInt().coerceIn(0, 9)

class Station(val f: Double, val name: String, val lang: String, val land: String, val rank: Int)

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

/** Zustand und Verbindung zur Cloud */
class SdrModel(ctx: Context, private val m: TvModel, private val scope: CoroutineScope) {
    private val sp = ctx.getSharedPreferences("riffsdr", Context.MODE_PRIVATE)
    private val id: String = sp.getString("id", null) ?: ("tv-" + java.util.UUID.randomUUID().toString().take(12)).also { sp.edit().putString("id", it).apply() }
    var f by mutableDoubleStateOf(sp.getFloat("f", 6070f).toDouble().let { (it * 1000).roundToInt() / 1000.0 })
    var mode by mutableStateOf(sp.getString("m", "am")!!)
    var step by mutableDoubleStateOf(sp.getFloat("step", 5f).toDouble().let { s -> STEPS.minBy { abs(it - s) } })
    var zoom by mutableIntStateOf(sp.getInt("z", 7))
    var cf by mutableDoubleStateOf(f)
    /** "" = automatisch, sonst Adresse des Empfaengers */
    var host by mutableStateOf(sp.getString("h", "")!!)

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
    val twente get() = host == TWENTE
    private var lastRow = 0L
    var problem by mutableStateOf<String?>(null)
    private var n = 0
    private var url = ""
    private var nextRx = false
    private var again by mutableIntStateOf(0)
    private var player: ExoPlayer? = null

    val span get() = fullSpan / (1 shl zoom)
    fun viewLo() = if (wf.span > 0) wf.lo else cf - span / 2
    fun viewSpan() = if (wf.span > 0) wf.span else span
    val station: Station? get() = stations.filter { abs(it.f - f) <= if (mode.startsWith("am") || mode == "sam") 1.5 else 0.6 }.maxByOrNull { it.rank * 10 - abs(it.f - f) }

    private data class Req(val f: Double, val m: String, val h: String, val z: Int, val cf: Double, val again: Int)

    fun set(nf: Double, nm: String = mode, nz: Int = zoom, center: Boolean = false) {
        f = ((nf * 1000).roundToInt() / 1000.0).coerceIn(5.0, 32000.0)
        mode = nm
        zoom = nz.coerceIn(0, 12)
        val s = span
        if (center || f < cf - s * 0.4 || f > cf + s * 0.4) cf = f
        cf = cf.coerceIn(s / 2, maxOf(s / 2, fullSpan - s / 2))
        save()
    }
    fun move(dir: Int, repeat: Int = 0) {
        val s = step * if (repeat < 12) 1 else if (repeat < 40) 3 else 10
        val x = f / step
        val near = Math.rint(x)
        // erst auf das Raster einrasten, dann weiterlaufen
        val from = if (abs(x - near) < 1e-6) near * step else if (dir > 0) Math.floor(x) * step else Math.ceil(x) * step
        set(from + dir * s)
    }
    fun pickStep(s: Double) { step = s; save() }
    fun receiver(h: String) { if (h != host) { wf.reset(); rssi = null; state = "start"; err = ""; rxName = ""; rxInfo = "" }; host = h; if (h.isEmpty()) nextRx = false; save(); again++ }
    fun otherReceiver() { if (twente) receiver(""); host = ""; nextRx = true; save(); again++ }
    private fun save() = sp.edit().putFloat("f", f.toFloat()).putString("m", mode).putFloat("step", step.toFloat()).putInt("z", zoom).putString("h", host).apply()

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

    /** Aenderungen an die Cloud schicken (beim Drehen nur den neuesten Stand) */
    suspend fun sender() {
        snapshotFlow { Req(f, mode, host, zoom, cf, again) }.conflate().collect { r ->
            if (player == null) return@collect
            if (r.h == TWENTE) {                                   // laeuft ohne die Cloud: dort alles freigeben
                fullSpan = TWENTE_SPAN
                if (url.isNotEmpty()) { url = ""; player?.stop(); runCatching { m.api().sdrStop(id) } }
                problem = null
                return@collect
            }
            try {
                val b = JSONObject().put("id", id).put("f", r.f).put("m", r.m).put("h", r.h).put("z", r.z).put("cf", r.cf)
                if (nextRx) { b.put("next", true); nextRx = false }
                val o = m.api().sdrTune(b)
                problem = null
                val u = o.optString("url")
                if (u.isNotEmpty() && u != url) {
                    url = u; n = 0; wf.reset()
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
                if (twente) continue
                val st = o.optString("state")
                if (st == "aus") { url = ""; again++; delay(1000); continue }           // Cloud neu gestartet
                if (o.optInt("n") < n) n = 0 else n = o.optInt("n")
                state = st; err = o.optString("err")
                rssi = if (o.isNull("rssi")) null else o.optDouble("rssi")
                hasWf = if (o.isNull("wf")) null else o.optBoolean("wf")
                val rx = o.optJSONObject("rx")
                rxName = rx?.optString("n") ?: ""
                rxInfo = rx?.let { listOf(it.optString("loc"), it.optInt("km").let { k -> if (k < 90000) "$k km" else "" }, it.optString("ant")).filter { s -> s.isNotEmpty() }.joinToString(" · ") } ?: ""
                fullSpan = o.optDouble("span", span) * (1 shl o.optInt("z", zoom))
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
        list(m.api().sdrStations(lo, hi).optJSONArray("list")).map { Station(it.optDouble("f"), it.optString("n"), it.optString("l"), it.optString("c"), it.optInt("k")) }
    suspend fun receivers(land: String = "", kont: String = ""): List<JSONObject> = list(m.api().sdrReceivers(f, land, kont).optJSONArray("list"))
    suspend fun places(): List<JSONObject> = list(m.api().sdrPlaces(f)?.optJSONArray("list"))

    fun isFav() = favs.any { it.optDouble("f") == f && it.optString("m") == mode }
    fun toggleFav() = scope.launch {
        try {
            val b = JSONObject().put("op", if (isFav()) "del" else "add").put("f", f).put("m", mode).put("n", station?.name ?: "${khz(f)} kHz")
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
    fun tuneTo(s: Station) = set(s.f, modeFor(s))
    private fun modeFor(s: Station) = when {
        s.lang.startsWith("Morse") || s.lang.startsWith("Zeitzeichen") -> "cw"
        s.name.contains("Volmet", true) || s.lang.contains("HFDL") || s.lang.startsWith("Fernschreiben") -> "usb"
        mode == "amn" || mode == "sam" -> mode
        else -> "am"
    }
    private fun list(a: JSONArray?) = if (a == null) emptyList() else (0 until a.length()).map { a.getJSONObject(it) }
}

private enum class Pane { NONE, FREQ, MODE, STEP, FAV, BAND, STATIONS, RX }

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
            if (s.twente && s.running) TwenteView(s, Modifier.fillMaxSize().padding(3.dp).clip(RoundedCornerShape(10.dp)))
        }
        Spacer(Modifier.height(10.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(7.dp), verticalAlignment = Alignment.CenterVertically) {
            Btn("Frequenz") { typed = ""; pane = Pane.FREQ }
            Btn(when (s.mode) { "amn" -> "AM-N"; "sam" -> "SAM"; else -> MODE_NAMES[s.mode] ?: s.mode }) { pane = Pane.MODE }
            Btn(stepName(s.step)) { pane = Pane.STEP }
            Btn("", icon = Icons.Rounded.ZoomOut, enabled = s.zoom > 0) { s.set(s.f, nz = s.zoom - 1, center = true) }
            Btn("", icon = Icons.Rounded.ZoomIn, enabled = s.zoom < 12) { s.set(s.f, nz = s.zoom + 1, center = true) }
            Btn("", icon = if (s.isFav()) Icons.Rounded.Star else Icons.Rounded.StarBorder) { s.toggleFav() }
            Btn("Favoriten") { pane = Pane.FAV }
            Btn("Sender") { pane = Pane.STATIONS }
            Btn("Bänder") { pane = Pane.BAND }
            Btn("", icon = Icons.Rounded.SettingsInputAntenna) { pane = Pane.RX }
            Btn("", icon = if (s.paused) Icons.Rounded.PlayArrow else Icons.Rounded.Pause) { togglePause(s, ctx) }
        }
    }

    val close = { pane = Pane.NONE; scope.launch { delay(60); runCatching { first.requestFocus() } }; Unit }
    when (pane) {
        Pane.NONE -> {}
        Pane.FREQ -> FreqDialog(typed, close) { f -> s.set(f, guessMode(f, s), center = true); close() }
        Pane.MODE -> ListDialog("Betriebsart", MODE_NAMES.map { (k, v) -> Entry(v, modeHint(k), k == s.mode) }, close) { s.set(s.f, MODE_NAMES.keys.elementAt(it)); close() }
        Pane.STEP -> ListDialog("Schrittweite", STEPS.map { Entry(stepName(it), "", it == s.step) }, close) { s.pickStep(STEPS[it]); close() }
        Pane.FAV -> ListDialog("Favoriten", s.favs.map { Entry(it.optString("n"), "${khz(it.optDouble("f"))} kHz · ${MODE_NAMES[it.optString("m")]}", it.optDouble("f") == s.f) }, close,
            hint = "Eintrag löschen: einstellen und ☆ drücken") { val x = s.favs[it]; s.set(x.optDouble("f"), x.optString("m"), center = true); close() }
        Pane.BAND -> ListDialog("Bänder", s.bands.map { Entry(it.getString(0), "${khz(it.getDouble(1))} – ${khz(it.getDouble(2))} kHz", s.f in it.getDouble(1)..it.getDouble(2)) }, close) {
            val b = s.bands[it]
            s.pickStep(b.getDouble(5))
            // so weit zoomen, dass das Band gut ins Bild passt
            var z = 0; while (z < 12 && s.fullSpan / (1 shl (z + 1)) > (b.getDouble(2) - b.getDouble(1)) * 1.05) z++
            s.set(b.getDouble(3), b.getString(4), z, true); s.cf = ((b.getDouble(1) + b.getDouble(2)) / 2).coerceAtLeast(s.span / 2)
            close()
        }
        Pane.STATIONS -> StationsDialog(s, close)
        Pane.RX -> ReceiverDialog(s, close)
    }
}

private fun togglePause(s: SdrModel, ctx: Context) { if (s.paused) s.start(ctx) else { s.stop(); s.paused = true } }

private fun modeHint(k: String) = when (k) {
    "am" -> "Rundfunk"; "amn" -> "bei Störungen vom Nachbarsender"; "sam" -> "weniger Schwund"; "lsb" -> "Amateurfunk unter 10 MHz"
    "usb" -> "Amateurfunk über 10 MHz, Flug- und Seefunk"; "cw" -> "Morse"; else -> "CB, 10 m"
}

/** Bei Direkteingabe passende Betriebsart: im Amateurband SSB, sonst bleibt AM bzw. die gewaehlte */
private fun guessMode(f: Double, s: SdrModel): String {
    val b = s.bands.firstOrNull { f in it.getDouble(1)..it.getDouble(2) }
    return b?.getString(4) ?: s.mode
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
                Text(khz(s.f), fontSize = 46.sp, fontWeight = FontWeight.Bold, color = LAMP, maxLines = 1)
                Text(" kHz", fontSize = 18.sp, color = DIM, modifier = Modifier.padding(bottom = 8.dp))
            }
        }
        Column(Modifier.weight(1f).padding(end = 16.dp)) {
            val st = s.station
            Text(st?.name ?: (s.bands.firstOrNull { s.f in it.getDouble(1)..it.getDouble(2) }?.getString(0) ?: " "), fontSize = 21.sp, fontWeight = FontWeight.SemiBold,
                color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(st?.let { listOf(it.lang, it.land, "laut Sendeplan").filter { x -> x.isNotEmpty() }.joinToString(" · ") } ?: (MODE_NAMES[s.mode] ?: ""),
                fontSize = 13.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
            val p = s.problem
            val (txt, col) = when {
                s.paused -> "Angehalten – der Empfänger ist freigegeben" to DIM
                p != null -> "⚠ $p" to RED
                s.state == "fehler" -> "⚠ ${s.err}" to RED
                s.state == "hoert" -> s.rxName to GREEN
                else -> ("Verbinde mit " + s.rxName.ifEmpty { "Empfänger" } + " …") to YELLOW
            }
            Text(txt, fontSize = 13.sp, color = col, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        SMeter(s.rssi)
        Spacer(Modifier.width(16.dp))
        Updater.available?.let { u -> Btn("Update ${u.version}", icon = Icons.Rounded.SystemUpdate, primary = true, onClick = onSettings); Spacer(Modifier.width(8.dp)) }
        Text(java.text.SimpleDateFormat("HH:mm", Locale.GERMANY).format(java.util.Date(now)), fontSize = 24.sp, color = TXT)
        Spacer(Modifier.width(10.dp))
        Btn("", icon = Icons.Rounded.Settings, onClick = onSettings)
    }
}

@Composable
private fun SMeter(dbm: Double?) {
    // S0 (-127 dBm) bis S9+60 (-13 dBm), S9 bei 47 %
    val x = dbm?.let { ((it + 127) / 114).toFloat().coerceIn(0f, 1f) } ?: 0f
    Column(Modifier.width(150.dp)) {
        Row {
            Text(dbm?.let { sUnits(it) } ?: "S –", fontSize = 18.sp, fontWeight = FontWeight.Bold, color = TXT)
            Spacer(Modifier.weight(1f))
            Text(dbm?.let { "${it.roundToInt()} dBm" } ?: "", fontSize = 13.sp, color = DIM)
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
        if (s.twente) return@Box                                    // darueber liegt die Seite von Twente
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
                val l = tm.measure(khz(t), TextStyle(fontSize = 11.sp, color = DIM))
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
            val (fa, fb) = when (s.mode) { "lsb" -> -2.7 to -0.3; "usb" -> 0.3 to 2.7; "cw" -> -0.2 to 0.2; "amn" -> -2.5 to 2.5; "nbfm" -> -6.0 to 6.0; else -> -4.9 to 4.9 }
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

// ======================= WebSDR Twente =======================
/** Die Originalseite im Fernseher. Sie bleibt, wie sie ist; die App stellt nur Frequenz, Betriebsart und Zoom ein,
 *  schiebt den Wasserfall ins Bild und liest das S-Meter. */
@android.annotation.SuppressLint("SetJavaScriptEnabled")
@Composable
private fun TwenteView(s: SdrModel, modifier: Modifier) {
    var web by remember { mutableStateOf<android.webkit.WebView?>(null) }
    var ready by remember { mutableStateOf(false) }
    androidx.compose.ui.viewinterop.AndroidView(modifier = modifier, factory = { c ->
        android.webkit.WebView(c).apply {
            isFocusable = false; isFocusableInTouchMode = false
            descendantFocusability = android.view.ViewGroup.FOCUS_BLOCK_DESCENDANTS
            isVerticalScrollBarEnabled = false; isHorizontalScrollBarEnabled = false
            setBackgroundColor(0xFF070B14.toInt())
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false
            webViewClient = object : android.webkit.WebViewClient() {
                // nur Twente selbst laden, das spart Speicher
                override fun shouldInterceptRequest(v: android.webkit.WebView, q: android.webkit.WebResourceRequest): android.webkit.WebResourceResponse? =
                    if (q.url.host?.endsWith("utwente.nl") != false) null
                    else android.webkit.WebResourceResponse("text/plain", "utf-8", java.io.ByteArrayInputStream(ByteArray(0)))
                override fun shouldOverrideUrlLoading(v: android.webkit.WebView, q: android.webkit.WebResourceRequest) = q.url.host?.endsWith("utwente.nl") != true
                override fun onReceivedError(v: android.webkit.WebView, q: android.webkit.WebResourceRequest, e: android.webkit.WebResourceError) {
                    if (q.isForMainFrame) { s.state = "fehler"; s.err = "Twente nicht erreichbar"; v.postDelayed({ v.loadUrl(TWENTE_URL) }, 15_000) }
                }
                override fun onRenderProcessGone(v: android.webkit.WebView, d: android.webkit.RenderProcessGoneDetail): Boolean {
                    web = null
                    s.receiver("")                                  // zu wenig Speicher: zurueck zur Automatik
                    return true
                }
            }
            loadUrl(TWENTE_URL)
            web = this
        }
    }, onRelease = { web = null; it.stopLoading(); it.loadUrl("about:blank"); it.destroy() })

    LaunchedEffect(web) {
        ready = false
        while (web != null) {
            web?.evaluateJavascript(TWENTE_POLL) { v ->
                // "bereit|dBm|Pufferwerte der Seite" (alle 20 s ins Protokoll: Sprünge stehen als erste Zahl nach dem zweiten "/")
                val a = v.trim('"').split("|")
                if (a.size == 3 && a[0] == "1") {
                    if (a[2].isNotEmpty()) android.util.Log.i("RiffSDR", "Twente Ton: ${a[2]}")
                    ready = true
                    s.rxName = "WebSDR Twente"; s.rxInfo = "Enschede · Mini-Whip auf 20 m Höhe"
                    s.rssi = a[1].toDoubleOrNull()?.takeIf { it.isFinite() }     // solange das Feld leer ist: "NaN"
                    if (s.f > TWENTE_SPAN) { s.state = "fehler"; s.err = "Twente empfängt nur bis 29160 kHz" }
                    else { s.state = "hoert"; s.err = "" }
                } else if (s.state != "fehler") { s.state = "verbinde"; s.rxName = "WebSDR Twente" }
            }
            delay(500)
        }
    }
    LaunchedEffect(web, ready) {
        if (!ready) return@LaunchedEffect
        snapshotFlow { listOf(s.f, TWENTE_MODES[s.mode] ?: "AM", s.zoom.coerceAtMost(10), s.cf) }.conflate().collect { (f, m, z, cf) ->
            web?.evaluateJavascript("(function(){try{if(window.rsM!='$m'){set_mode('$m');rsM='$m'};setfreqb($f);" +
                "var v='$z/$cf';if(window.rsV!=v){rsV=v;wfset_freq(0,$z,$cf)}}catch(e){}})()", null)
            delay(130)
        }
    }
}

/** Seite einrichten (einmal), Wasserfall auf Rahmenhoehe und im Bild halten, S-Meter lesen.
 *  waterfallheight() wirkt erst, wenn die Seite ihre Wasserfaelle geladen hat (waitingforwaterfalls), darum bei jeder Abfrage pruefen. */
private const val TWENTE_POLL = "(function(){try{" +
    "if(typeof setfreqb!='function'||!window.waterfallapplet||!waterfallapplet[0]||!waterfallapplet[0].setzoom||window.waitingforwaterfalls>0)return '0||';" +
    "var g=function(i){return document.getElementById(i)},z=innerWidth/1026;" +
    "if(!window.rsI){rsI=1;document.documentElement.style.zoom=z;document.body.style.margin='0';document.documentElement.style.overflow='hidden';" +
    "document.documentElement.style.background=document.body.style.background='#000';if(g('wf-speed-med'))g('wf-speed-med').click()}" +
    "var b=g('audiostartbutton');if(b&&getComputedStyle(b).display!='none'){var k=b.querySelector('input');if(k)k.click()}" +
    "var w=g('waterfalls'),c=g('wfcdiv0');" +
    "if(w&&c&&c.offsetHeight>0){var h=Math.ceil(innerHeight/z)-(w.offsetHeight-c.offsetHeight);" +
    "if(h>50&&Math.abs(h-c.offsetHeight)>2)waterfallheight(h);c.style.background='#000'}" +
    "if(w)w.scrollIntoView({block:'end',inline:'start'});" +
    // Grosser Tonpuffer der Seite (0,5 statt 0,125 s): Bluetooth und Fernseher holen den Ton stossweise, mit dem kleinen
    // springt die Seite sonst staendig zurueck und spielt Stuecke doppelt, das klingt wie Echo
    "if(window.soundapplet&&soundapplet.setdelay1&&window.rsB!==soundapplet&&typeof set_buffer1=='function'){set_buffer1(true);rsB=soundapplet}" +
    // Sendernamen unter der Skala nachladen, falls die Seite sie nicht geholt hat
    "window.rsN=(window.rsN||0)+1;if(rsN<60&&rsN%20==10&&window.labelsavailable&&window.labels&&!labels.length&&typeof fetchlabels=='function')fetchlabels(0);" +
    "var d=g('soundappletdebug');" +
    "return '1|'+parseFloat(g('numericalsmeter').textContent)+'|'+(d&&rsN%40==20?d.innerHTML.replace(/<br>/g,' / ').replace(/[^0-9a-zA-Z .,\\/-]/g,''):'')}catch(e){return '0||'}})()"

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
private fun ColumnScope.Entries(items: List<Entry>, first: Int = items.indexOfFirst { it.on }, onPick: (Int) -> Unit) {
    val start = first.coerceAtLeast(0)
    val ls = rememberLazyListState(initialFirstVisibleItemIndex = maxOf(0, start - 2))
    val fr = remember { FocusRequester() }
    LaunchedEffect(items.isNotEmpty()) { delay(120); runCatching { fr.requestFocus() } }
    LazyColumn(state = ls, modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp), contentPadding = PaddingValues(4.dp)) {
        itemsIndexed(items) { i, e ->
            Surface(onClick = { onPick(i) }, modifier = Modifier.fillMaxWidth().then(if (i == start) Modifier.focusRequester(fr) else Modifier),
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
        try { list = s.stations(maxOf(148.0, s.f - 1500), s.f + 1500).filter { it.rank >= 2 } } catch (e: Exception) { err = e.message }
    }
    Panel("Jetzt auf Sendung (laut Sendeplan)", onClose) {
        val l = list
        if (l == null) Text(err ?: "Lade …", color = if (err != null) RED else DIM, fontSize = 16.sp)
        else {
            if (l.isEmpty()) Text("In diesem Bereich steht gerade nichts im Sendeplan", color = DIM, fontSize = 16.sp)
            val near = l.indices.minByOrNull { abs(l[it].f - s.f) } ?: 0
            Entries(l.map { Entry(it.name, listOf("${khz(it.f)} kHz", it.lang, it.land).filter { x -> x.isNotEmpty() }.joinToString(" · "), abs(it.f - s.f) <= 1.5) }, near) { s.tuneTo(l[it]); onClose() }
        }
        Text("Quelle: EiBi, ±1500 kHz um die eingestellte Frequenz", color = DIM, fontSize = 12.sp)
    }
}

/** Wo im Empfaengerfenster: Start, Kontinente, Laender eines Kontinents, Empfaenger dort */
private sealed interface Ort {
    data object Start : Ort
    data object Welt : Ort
    data class Kontinent(val k: JSONObject) : Ort
    data class Liste(val name: String, val land: String, val kont: String, val back: Ort) : Ort
}

private fun rxEntry(o: JSONObject, s: SdrModel) = Entry(o.optString("n"),
    "${o.optString("land").let { if (it.isEmpty()) "" else "$it · " }}${o.optInt("km")} km · Rauschabstand ${o.optInt("snr")} dB · ${o.optInt("users")}/${o.optInt("max")} belegt",
    o.optString("u") == s.host)

@Composable
private fun ReceiverDialog(s: SdrModel, onClose: () -> Unit) {
    var ort by remember { mutableStateOf<Ort>(Ort.Start) }
    var list by remember { mutableStateOf<List<JSONObject>?>(null) }
    var places by remember { mutableStateOf<List<JSONObject>?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(ort) {
        err = null
        try {
            when (val o = ort) {
                Ort.Start -> { list = null; list = s.receivers() }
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
                    if (s.rxInfo.isNotEmpty()) Text("Gerade: " + s.rxInfo, color = DIM, fontSize = 13.sp, maxLines = 2)
                    Spacer(Modifier.height(6.dp))
                    val l = list
                    if (l == null) wait()
                    else Entries(listOf(Entry("Automatisch", "bester freier Empfänger in der Nähe, bei Ausfall der nächste", s.host.isEmpty()),
                        Entry("Nach Land oder Kontinent …", "Empfänger weltweit, z. B. USA, Japan oder Australien"),
                        Entry("WebSDR Twente", "Universität Twente, Enschede · Originalseite, bis 29160 kHz, Ton direkt am Fernseher", s.twente),
                        Entry("Anderen automatisch wählen", "den jetzigen eine halbe Stunde auslassen")) + l.map { rxEntry(it, s) }) {
                        when (it) {
                            0 -> s.receiver(""); 1 -> { ort = Ort.Welt; return@Entries }
                            2 -> s.receiver(TWENTE); 3 -> s.otherReceiver(); else -> s.receiver(l[it - 4].optString("u"))
                        }
                        onClose()
                    }
                }
                Ort.Welt -> {
                    val p = places
                    if (p == null) wait()
                    else if (p.isEmpty()) Text("Kein freier Empfänger für ${khz(s.f)} kHz, oder die Cloud ist älter als 1.129.0.", color = DIM, fontSize = 16.sp)
                    else Entries(p.map { Entry(it.optString("n"), "${it.optInt("count")} frei für ${khz(s.f)} kHz · ${it.optJSONArray("lands")?.length() ?: 0} Länder") }) { ort = Ort.Kontinent(p[it]) }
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
                    else Entries(l.map { rxEntry(it, s) }) { s.receiver(l[it].optString("u")); onClose() }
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
    val ok = v != null && v in 5.0..32000.0
    fun put(c: Char) { if (c == ',' && (t.contains(',') || t.isEmpty())) return; if (t.length < 8) t += c }
    Panel("Frequenz in kHz", onClose, 360) {
        Text(t.ifEmpty { "–" } + " kHz", fontSize = 34.sp, fontWeight = FontWeight.Bold, color = if (ok || t.isEmpty()) LAMP else RED)
        Text("5 bis 32000 kHz, z. B. 6070 oder 7130,5", fontSize = 13.sp, color = DIM)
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
            Button(onClick = { if (ok) onDone(v!!) }, modifier = Modifier.width(292.dp).height(46.dp).then(if (start.isNotEmpty()) Modifier.focusRequester(fr) else Modifier)) {
                Text("Einstellen", fontSize = 18.sp, modifier = Modifier.fillMaxWidth(), textAlign = androidx.compose.ui.text.style.TextAlign.Center)
            }
        }
    }
}
