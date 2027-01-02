// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
package de.pagurus.riffsdr

import android.Manifest
import android.content.ComponentName
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.List
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.media3.common.MediaItem
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import com.google.common.util.concurrent.ListenableFuture
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

val BG = Color(0xFF070B14)
val CARD = Color(0xFF151C2B)
val ACCENT = Color(0xFF2F9BE0)
val TXT = Color(0xFFF2F6FA)
val SOFT = Color(0xFFA9B6C6)
val RED = Color(0xFFFF7A70)
val LAMP = Color(0xFFFFC94D)
val GREEN = Color(0xFF6FD08C)

fun recSub(o: JSONObject): String = listOf(java.text.SimpleDateFormat("dd.MM. HH:mm", Locale.GERMANY).format(java.util.Date(o.optLong("at") * 1000)), if (o.optBoolean("run")) "läuft" else clock(o.optLong("sec") * 1000),
    if (o.optString("n").isEmpty()) "" else freq(o.optDouble("f")), o.optString("band"), o.optString("rx")).filter { it.isNotEmpty() }.joinToString(" · ")
fun recName(o: JSONObject): String = o.optString("n").ifEmpty { freq(o.optDouble("f")) }
/** Log einer Aufnahme: {t: Sekunde, f, m, n, rx, land} */
fun recLog(o: JSONObject): List<JSONObject> = o.optJSONArray("log").let { a -> (0 until (a?.length() ?: 0)).map { a!!.getJSONObject(it) } }
private fun logSub(o: JSONObject) = listOf(if (o.optString("n").isEmpty()) "" else freq(o.optDouble("f")), MODE_NAMES[o.optString("m")] ?: "", o.optString("rx"), o.optString("land")).filter { it.isNotEmpty() }.joinToString(" · ")
private fun recHit(o: JSONObject, q: String): Boolean {
    val t = (listOf(recName(o), recSub(o), freq(o.optDouble("f")), MODE_NAMES[o.optString("m")] ?: "", o.optString("land")) + recLog(o).map { recName(it) + " " + logSub(it) }).joinToString(" ").lowercase()
    return q.lowercase().split(" ").all { it in t }
}

/** Verbindung der Oberflaeche zum Dienst: nur starten und anhalten, abgestimmt wird ueber Radio */
object Deck {
    private var fut: ListenableFuture<MediaController>? = null
    private var ctl: MediaController? = null
    private var want = false

    fun connect(a: ComponentActivity) {
        if (fut != null) return
        val f = MediaController.Builder(a.applicationContext, SessionToken(a, ComponentName(a, PlayService::class.java))).buildAsync()
        fut = f
        f.addListener({ ctl = runCatching { f.get() }.getOrNull(); if (ctl == null) fut = null; if (want) play() }, a.mainExecutor)
    }
    /** Beim Verlassen der App trennen, sonst haelt sie den Dienst am Leben. */
    fun disconnect() { fut?.let { MediaController.releaseFuture(it) }; fut = null; ctl = null; want = false }

    fun play() {
        val c = ctl
        if (c == null || !c.isConnected) { want = true; return }
        want = false
        if (Radio.on) return
        if (c.mediaItemCount == 0 || c.currentMediaItem.isRec || c.playbackState == MediaController.STATE_IDLE) { c.setMediaItem(MediaItem.Builder().setMediaId(LIVE).build()); c.prepare() }
        c.play()
    }
    fun toggle() { if (Radio.on) ctl?.pause() else play() }

    // Aufnahmen vom Server: derselbe Player, der Direktempfang haelt dafuer an
    val rec: MediaController? get() = ctl?.takeIf { it.isConnected && it.currentMediaItem.isRec }
    fun playRec(file: String, at: Long = -1) {
        val c = ctl?.takeIf { it.isConnected } ?: return
        if (at >= 0) {                                                                  // ab einer Stelle aus dem Log
            if (c.currentMediaItem?.mediaId == "a|$file" && c.playbackState != MediaController.STATE_IDLE) c.seekTo(at)
            else { c.setMediaItem(MediaItem.Builder().setMediaId("a|$file").build(), at); c.prepare() }
            c.play(); return
        }
        if (c.currentMediaItem?.mediaId == "a|$file") { if (c.playbackState == MediaController.STATE_ENDED) c.seekTo(0); if (c.playbackState == MediaController.STATE_IDLE) c.prepare(); if (c.isPlaying) c.pause() else c.play(); return }
        c.setMediaItem(MediaItem.Builder().setMediaId("a|$file").build()); c.prepare(); c.play()
    }
}

class MainActivity : ComponentActivity() {
    private val ask = registerForActivityResult(ActivityResultContracts.RequestPermission()) {}

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(SystemBarStyle.dark(0), SystemBarStyle.dark(0))
        if (Build.VERSION.SDK_INT >= 33) ask.launch(Manifest.permission.POST_NOTIFICATIONS)
        setContent {
            MaterialTheme(darkColorScheme(primary = ACCENT, onPrimary = Color.White, background = BG, surface = BG, surfaceContainer = CARD, surfaceContainerLow = CARD,
                surfaceContainerHigh = CARD, surfaceContainerHighest = Color(0xFF243047), secondaryContainer = Color(0xFF1E3A56), onSecondaryContainer = TXT,
                onSurface = TXT, onBackground = TXT, onSurfaceVariant = SOFT)) { CompositionLocalProvider(LocalContentColor provides TXT) { Root() } }
        }
    }

    override fun onStart() { super.onStart(); Radio.visible = true; Deck.connect(this) }
    override fun onStop() { super.onStop(); Radio.visible = false; Deck.disconnect() }
}

private enum class Tab(val label: String, val icon: ImageVector) {
    RX("Empfang", Icons.Rounded.GraphicEq), FAV("Favoriten", Icons.Rounded.Star), AIR("Sender", Icons.Rounded.Radio),
    BAND("Bänder", Icons.AutoMirrored.Rounded.List), ANT("Empfänger", Icons.Rounded.SettingsInputAntenna)
}

@Composable
private fun Root() {
    var setup by remember { mutableStateOf(!Prefs.ready) }
    if (setup) { SettingsScreen(first = !Prefs.ready) { setup = false }; return }
    var tab by remember { mutableStateOf(Tab.RX) }
    var typing by remember { mutableStateOf(false) }
    val snack = remember { SnackbarHostState() }
    LaunchedEffect(Radio.toast) { Radio.toast?.let { Radio.toast = null; snack.showSnackbar(it) } }
    LaunchedEffect(Unit) { Updater.check(false) }
    LaunchedEffect(Unit) {
        while (true) try { Radio.load(); if (!Radio.on) Radio.problem = null; break } catch (e: CancellationException) { throw e } catch (e: Exception) { Radio.problem = e.text(); delay(5000) }
    }
    // Wasserfall gleichmaessig laufen lassen
    LaunchedEffect(Unit) {
        while (true) {
            val q = Radio.wf.waiting
            if (q > 0) Radio.wf.step()
            delay(if (q > 12) 20L else if (q > 5) 55L else 85L)
        }
    }
    BackHandler(tab != Tab.RX) { tab = Tab.RX }
    val done = { tab = Tab.RX; Deck.play() }

    BoxWithConstraints(Modifier.fillMaxSize().background(BG)) {
        val wide = maxWidth > maxHeight
        val nav: @Composable () -> Unit = {
            NavigationBar(containerColor = Color(0xFF0B101B)) {
                Tab.entries.forEach { t -> NavigationBarItem(tab == t, { tab = t }, { Icon(t.icon, null) }, label = { Text(t.label, fontSize = 11.sp, maxLines = 1) }) }
            }
        }
        val page: @Composable (Modifier) -> Unit = { m ->
            Box(m) {
                when (tab) {
                    Tab.RX -> Scope(Modifier.fillMaxSize().padding(horizontal = if (wide) 0.dp else 8.dp))
                    Tab.FAV -> FavScreen(done)
                    Tab.AIR -> AirScreen(done)
                    Tab.BAND -> BandScreen(done)
                    Tab.ANT -> ReceiverScreen(done)
                }
            }
        }
        if (wide) Row(Modifier.fillMaxSize().statusBarsPadding().displayCutoutPadding()) {
            NavigationRail(containerColor = Color(0xFF0B101B)) { Tab.entries.forEach { t -> NavigationRailItem(tab == t, { tab = t }, { Icon(t.icon, t.label) }) } }
            page(Modifier.weight(1f).fillMaxHeight().padding(8.dp))
            Column(Modifier.width(320.dp).fillMaxHeight().verticalScroll(rememberScrollState()).navigationBarsPadding()) {
                TopBar { setup = true }; Head { typing = true }; Controls(); Chips(); ReceiverRow { tab = Tab.ANT }
            }
        } else Column(Modifier.fillMaxSize().statusBarsPadding()) {
            TopBar { setup = true }
            Head { typing = true }
            page(Modifier.weight(1f).fillMaxWidth())
            if (tab == Tab.RX) { ReceiverRow { tab = Tab.ANT }; Chips() }
            Controls()
            nav()
        }
        SnackbarHost(snack, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = 160.dp))
    }
    if (typing) FreqDialog({ typing = false }) { typing = false; Radio.go(it, ""); done() }
}

// ======================= Kopf =======================
@Composable
private fun ByRiffOS() = Text("by RiffOS", fontSize = 11.sp, lineHeight = 13.sp, color = SOFT)

@Composable
private fun TopBar(settings: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Column {
            Text("RiffSDR", fontSize = 20.sp, lineHeight = 22.sp, fontWeight = FontWeight.Bold)
            ByRiffOS()
        }
        Spacer(Modifier.weight(1f))
        IconButton({ Radio.toggleFav() }) { Icon(if (Radio.isFav()) Icons.Rounded.Star else Icons.Rounded.StarBorder, "Favorit", tint = if (Radio.isFav()) LAMP else SOFT) }
        IconButton(settings) { BadgedBox({ if (Updater.available != null) Badge() }) { Icon(Icons.Rounded.Settings, "Einstellungen", tint = SOFT) } }
    }
}

@Composable
private fun Head(type: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Row(Modifier.weight(1f).clickable(onClick = type), verticalAlignment = Alignment.Bottom) {
                val t = freqNum(Radio.f)
                Text(t, fontSize = if (t.length > 8) 32.sp else 42.sp, lineHeight = 46.sp, fontWeight = FontWeight.Bold, color = LAMP, maxLines = 1)
                Text(" " + freqUnit(Radio.f), fontSize = 16.sp, color = SOFT, modifier = Modifier.padding(bottom = 7.dp))
            }
            SMeter(Radio.rssi, Radio.over)
        }
        val st = Radio.station
        Text(Radio.title, fontSize = 18.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(Radio.rdsLine.ifEmpty { null } ?: st?.let { listOf(it.lang, it.land, if (it.mark) "Lesezeichen des Empfängers" else "laut Sendeplan").filter { x -> x.isNotEmpty() }.joinToString(" · ") } ?: Radio.band?.name?.takeIf { it != Radio.title } ?: " ",
            fontSize = 13.sp, color = SOFT, maxLines = 1, overflow = TextOverflow.Ellipsis)
        val bad = Radio.problem != null || Radio.state == "fehler"
        Text((if (bad) "⚠ " else "") + Radio.status, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(bottom = 6.dp),
            color = if (bad) RED else if (!Radio.on) SOFT else if (Radio.state == "hoert" && Radio.note.isEmpty()) GREEN else LAMP)
    }
}

/** dBm -> S-Stufe (Kurzwelle: S9 = -73 dBm, 6 dB je Stufe) */
private fun sUnits(dbm: Double): String =
    if (dbm >= -73) "S9" + (((dbm + 73) / 10).roundToInt() * 10).let { if (it > 0) "+$it" else "" }
    else "S" + (9 + (dbm + 73) / 6).roundToInt().coerceIn(0, 9)

@Composable
private fun SMeter(dbm: Double?, over: Double?) {
    // S0 (-127 dBm) bis S9+60 (-13 dBm), S9 bei 47 %; OpenWebRX: dB ueber dem Rauschen
    val x = dbm?.let { ((it + 127) / 114).toFloat().coerceIn(0f, 1f) } ?: over?.let { (it / 60).toFloat().coerceIn(0f, 1f) } ?: 0f
    Column(Modifier.width(118.dp)) {
        Row(verticalAlignment = Alignment.Bottom) {
            Text(dbm?.let { sUnits(it) } ?: over?.let { "${maxOf(0, it.roundToInt())} dB" } ?: "S –", fontSize = 16.sp, fontWeight = FontWeight.Bold)
            Spacer(Modifier.weight(1f))
            Text(dbm?.let { "${it.roundToInt()} dBm" } ?: if (over != null) "ü. Rauschen" else "", fontSize = 11.sp, color = SOFT, maxLines = 1)
        }
        Canvas(Modifier.fillMaxWidth().height(10.dp).clip(RoundedCornerShape(3.dp)).background(Color(0xFF1A2430))) {
            val n = 24; val w = size.width / n
            for (i in 0 until n) if (i < x * n) drawRect(if (i < n * 0.47f) GREEN else RED, Offset(i * w, 0f), Size(w - 2f, size.height))
        }
    }
}

// ======================= Spektrum + Wasserfall =======================
@Composable
private fun Scope(modifier: Modifier) {
    val tm = rememberTextMeasurer(64)
    val s = Radio
    Box(modifier.clip(RoundedCornerShape(12.dp)).background(Color(0xFF070B14)).clipToBounds()
        .pointerInput(Unit) { detectTapGestures { o -> Radio.tap(Radio.viewLo + o.x / size.width * Radio.span, Radio.span * 14.dp.toPx() / size.width) } }
        .pointerInput(Unit) {
            // ein Finger zieht die Frequenz, zwei Finger zoomen in Stufen
            awaitEachGesture {
                awaitFirstDown(requireUnconsumed = false)
                var center = Radio.f; var moved = 0f; var pinch = 1f; var two = false
                while (true) {
                    val e = awaitPointerEvent()
                    val on = e.changes.filter { it.pressed }
                    if (on.isEmpty()) break
                    if (on.size >= 2) {
                        two = true
                        val a = on[0]; val b = on[1]
                        val d0 = abs(a.previousPosition.x - b.previousPosition.x); val d1 = abs(a.position.x - b.position.x)
                        if (d0 > 20 && d1 > 20) pinch *= d1 / d0
                        if (pinch > 1.6f) { Radio.set(Radio.f, nz = Radio.zoom + 1); pinch = 1f } else if (pinch < 0.62f) { Radio.set(Radio.f, nz = Radio.zoom - 1); pinch = 1f }
                        on.forEach { it.consume() }
                    } else if (!two) {
                        val dx = on[0].position.x - on[0].previousPosition.x
                        moved += dx
                        if (abs(moved) > viewConfiguration.touchSlop || on[0].isConsumed) {
                            center -= dx / size.width * Radio.span
                            Radio.drag(center)
                            on[0].consume()
                        }
                    }
                }
                if (!two && abs(moved) > viewConfiguration.touchSlop) Radio.settle()
            }
        }) {
        // Zwei Ebenen: Der Wasserfall laeuft 12-mal je Sekunde, Schrift und Skala nur bei Aenderungen
        Canvas(Modifier.fillMaxSize().graphicsLayer { }) {
            val top = s.wf.top                                     // liest den Zustand: neue Zeile -> neu zeichnen
            val w = size.width
            val labelH = 34.dp.toPx(); val specH = size.height * 0.25f; val scaleH = 20.dp.toPx()
            val y0 = labelH + specH + scaleH
            if (s.wf.span > 0) {
                // Bild liegt an seiner eigenen Frequenz und wandert beim Ziehen mit
                val x0 = ((s.wf.lo - s.viewLo) / s.span * w).toFloat(); val ww = (s.wf.span / s.span * w).toFloat()
                val img = s.wf.bmp.asImageBitmap()
                val h = size.height - y0; val a = WF_H - top; val ha = h * a / WF_H
                drawImage(img, IntOffset(0, top), IntSize(WF_W, a), IntOffset(x0.roundToInt(), y0.toInt()), IntSize(ww.toInt() + 1, ha.toInt() + 1), filterQuality = FilterQuality.Low)
                if (top > 0) drawImage(img, IntOffset(0, 0), IntSize(WF_W, top), IntOffset(x0.roundToInt(), (y0 + ha).toInt()), IntSize(ww.toInt() + 1, (h - ha).toInt() + 1), filterQuality = FilterQuality.Low)
                val base = labelH + specH; val sp = s.wf.spec
                val path = Path().apply {
                    moveTo(x0, base)
                    for (i in 0 until WF_W step 4) lineTo(x0 + i * ww / WF_W, base - maxOf(sp[i], sp[i + 1], maxOf(sp[i + 2], sp[i + 3])) * specH * 0.95f)
                    lineTo(x0 + ww, base); close()
                }
                drawPath(path, Brush.verticalGradient(listOf(Color(0xCC35D0D8), Color(0x331773C4)), labelH, base))
            }
        }
        Canvas(Modifier.fillMaxSize().graphicsLayer { }) {
            val w = size.width
            val labelH = 34.dp.toPx(); val specH = size.height * 0.25f; val scaleH = 20.dp.toPx()
            val lo = s.viewLo; val sp = s.span
            val base = labelH + specH
            fun x(f: Double) = ((f - lo) / sp * w).toFloat()
            drawRect(Color(0xFF101823), Offset(0f, base), Size(w, scaleH))
            val most = w / 64.dp.toPx()
            val step = listOf(0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0, 200.0, 500.0, 1000.0, 2000.0, 5000.0, 10000.0).first { sp / it <= most || it == 10000.0 }
            var t = Math.ceil(lo / step) * step
            while (t < lo + sp) {
                val px = x(t)
                drawLine(Color(0x33FFFFFF), Offset(px, labelH), Offset(px, base + 5.dp.toPx()), 1f)
                val l = tm.measure(freqNum(Math.round(t * 1000) / 1000.0), TextStyle(fontSize = 11.sp, color = SOFT))
                if (px - l.size.width / 2 > 0 && px + l.size.width / 2 < w) drawText(l, topLeft = Offset(px - l.size.width / 2, base + 3.dp.toPx()))
                t += step
            }
            // Stationsnamen, zwei Zeilen, wichtigste zuerst
            val used = arrayOf(mutableListOf<ClosedFloatingPointRange<Float>>(), mutableListOf())
            for (q in s.stations.sortedByDescending { it.rank }) {
                if (q.f < lo || q.f > lo + sp) continue
                val l = tm.measure(q.name, TextStyle(fontSize = 11.sp, color = if (q.rank >= 3) TXT else SOFT), maxLines = 1)
                val px = x(q.f)
                val a0 = (px - l.size.width / 2).coerceIn(4.dp.toPx(), maxOf(4.dp.toPx(), w - l.size.width - 4.dp.toPx())); val b0 = a0 + l.size.width + 8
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
        val off = s.on && s.wf.span <= 0 && s.state == "hoert" && !Conn.atHome && Prefs.wfAway == "aus"
        if (s.wf.span <= 0) Text(
            when { !s.on -> "▶ drücken zum Hören"; off -> "Wasserfall ist unterwegs aus, der Ton läuft"; s.state == "fehler" || s.problem != null -> "Kein Empfang"
                s.hasWf == false -> "Dieser Empfänger hat gerade keinen Wasserfall frei, der Ton läuft"; s.state == "hoert" -> "Wasserfall wird verbunden"; else -> "Verbinde …" },
            color = SOFT, fontSize = 15.sp, textAlign = androidx.compose.ui.text.style.TextAlign.Center, modifier = Modifier.align(Alignment.Center).padding(top = 90.dp, start = 24.dp, end = 24.dp))
        Column(Modifier.align(Alignment.BottomEnd).padding(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            ZoomBtn(Icons.Rounded.Add, "Größer", s.zoom < s.zoomMax) { s.set(s.f, nz = s.zoom + 1) }
            ZoomBtn(Icons.Rounded.Remove, "Kleiner", s.zoom > 0) { s.set(s.f, nz = s.zoom - 1) }
        }
    }
}

@Composable
private fun ZoomBtn(icon: ImageVector, label: String, on: Boolean, click: () -> Unit) =
    FilledIconButton(click, Modifier.size(42.dp), enabled = on, colors = IconButtonDefaults.filledIconButtonColors(containerColor = Color(0xAA151C2B), contentColor = TXT, disabledContainerColor = Color(0x55151C2B), disabledContentColor = SOFT)) { Icon(icon, label) }

// ======================= Bedienung =======================
@Composable
private fun Controls() {
    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp), Arrangement.SpaceEvenly, Alignment.CenterVertically) {
        IconButton({ Radio.seek(-1); Deck.play() }, Modifier.size(54.dp)) { Icon(Icons.Rounded.SkipPrevious, "Voriger Sender", Modifier.size(36.dp)) }
        IconButton({ Radio.move(-1) }, Modifier.size(54.dp)) { Icon(Icons.Rounded.ChevronLeft, "Frequenz runter", Modifier.size(38.dp)) }
        Box(Modifier.size(66.dp).clip(CircleShape).background(ACCENT).clickable { Deck.toggle() }, contentAlignment = Alignment.Center) {
            if (Radio.on && Radio.state != "hoert" && Radio.state != "fehler") CircularProgressIndicator(Modifier.size(60.dp), color = Color.White, strokeWidth = 2.dp)
            Icon(if (Radio.on) Icons.Rounded.Pause else Icons.Rounded.PlayArrow, if (Radio.on) "Pause" else "Play", Modifier.size(40.dp), tint = Color.White)
        }
        IconButton({ Radio.move(1) }, Modifier.size(54.dp)) { Icon(Icons.Rounded.ChevronRight, "Frequenz rauf", Modifier.size(38.dp)) }
        IconButton({ Radio.seek(1); Deck.play() }, Modifier.size(54.dp)) { Icon(Icons.Rounded.SkipNext, "Nächster Sender", Modifier.size(36.dp)) }
    }
}

private fun modeHint(k: String) = when (k) {
    "am" -> "Rundfunk"; "amn" -> "bei Störungen vom Nachbarsender"; "sam" -> "weniger Schwund"; "lsb" -> "Amateurfunk unter 10 MHz"
    "usb" -> "Amateurfunk über 10 MHz, Flug- und Seefunk"; "cw" -> "Morse"; "wfm" -> "UKW 87,5–108 MHz"; "drm" -> "digitaler Rundfunk auf Kurzwelle"; else -> "CB, 2 m, 70 cm, PMR"
}

@Composable
private fun Chips() {
    var sheet by remember { mutableStateOf("") }
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp), Arrangement.spacedBy(8.dp)) {
        RecChip()
        AssistChip({ sheet = "mode" }, { Text(MODE_NAMES[Radio.mode] ?: Radio.mode) }, trailingIcon = { Icon(Icons.Rounded.ExpandMore, null, Modifier.size(18.dp)) })
        AssistChip({ sheet = "step" }, { Text("Raster " + stepName(Radio.step)) }, trailingIcon = { Icon(Icons.Rounded.ExpandMore, null, Modifier.size(18.dp)) })
        if (Radio.widths.isNotEmpty()) AssistChip({ sheet = "width" }, { Text("Breite " + widthName(if (Radio.width > 0) Radio.width else Radio.widthStd)) }, trailingIcon = { Icon(Icons.Rounded.ExpandMore, null, Modifier.size(18.dp)) })
        if (Radio.ow && Radio.mode == "nbfm") FilterChip(Radio.squelch, { Radio.toggleSquelch() }, { Text("Rauschsperre") })
        AssistChip({ sheet = "rec" }, { Text("Aufnahmen") }, leadingIcon = { Icon(Icons.Rounded.LibraryMusic, null, Modifier.size(18.dp)) })
    }
    if (sheet == "rec") { RecSheet { sheet = "" }; return }
    if (sheet.isNotEmpty()) Sheet(when (sheet) { "mode" -> "Betriebsart"; "width" -> "Bandbreite für ${MODE_NAMES[Radio.mode]}"; else -> "Raster" }, { sheet = "" }) {
        if (sheet == "mode") MODE_NAMES.filter { (it.key != "wfm" || Radio.ow) && (it.key != "drm" || Radio.free) }.forEach { (k, v) -> Line(v, modeHint(k), k == Radio.mode) { Radio.pickMode(k); sheet = "" } }
        else if (sheet == "width") {
            Info("Schmaler: weniger Störungen vom Nachbarsender. Breiter: vollerer Klang.")
            Line("Standard", widthName(Radio.widthStd), Radio.width == 0) { Radio.pickWidth(0); sheet = "" }
            Radio.widths.forEach { Line(widthName(it), "", it == Radio.width) { Radio.pickWidth(it); sheet = "" } }
        }
        else STEPS.forEach { Line(stepName(it), "", it == Radio.step) { Radio.pickStep(it); sheet = "" } }
    }
}

/** ● startet die Aufnahme auf dem Server; laeuft eine, zeigt der Knopf die Zeit und beendet sie */
@Composable
private fun RecChip() {
    var now by remember { mutableLongStateOf(android.os.SystemClock.elapsedRealtime()) }
    LaunchedEffect(Radio.recAt) { while (Radio.recAt > 0) { now = android.os.SystemClock.elapsedRealtime(); if (now - Radio.recAt > REC_MAX_MS + 3000) Radio.recDone(); delay(500) } }
    val on = Radio.recAt > 0
    FilterChip(on, { Radio.toggleRec() }, { Text(if (on) "Stopp " + clock(now - Radio.recAt) else "Aufnehmen") },
        leadingIcon = { Icon(if (on) Icons.Rounded.Stop else Icons.Rounded.FiberManualRecord, null, Modifier.size(18.dp), tint = RED) })
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun RecSheet(close: () -> Unit) {
    var err by remember { mutableStateOf<String?>(null) }
    var ready by remember { mutableStateOf(false) }
    var kill by remember { mutableStateOf<JSONObject?>(null) }
    var cur by remember { mutableStateOf("") }
    var plays by remember { mutableStateOf(false) }
    var pos by remember { mutableLongStateOf(0L) }
    var dur by remember { mutableLongStateOf(0L) }
    var drag by remember { mutableStateOf<Float?>(null) }
    var q by remember { mutableStateOf("") }
    var open by remember { mutableStateOf<JSONObject?>(null) }                          // Aufnahme, deren Log offen ist
    LaunchedEffect(Unit) { try { Radio.loadRecs(); ready = true } catch (e: CancellationException) { throw e } catch (e: Exception) { err = e.text() } }
    LaunchedEffect(Unit) { while (true) { val c = Deck.rec; cur = c?.currentMediaItem?.mediaId?.drop(2) ?: ""; plays = c?.isPlaying == true; pos = c?.currentPosition ?: 0; dur = (c?.duration ?: 0).coerceAtLeast(0); delay(300) } }
    Sheet("Aufnahmen", close) {
        err?.let { Info(it, true) }
        if (ready && Radio.recs.isEmpty()) Info("Noch keine Aufnahme. „Aufnehmen“ speichert den Ton auf dem Server, höchstens 90 Minuten, auch wenn die App geschlossen wird.")
        else if (!ready && err == null) Info("Lade …")
        if (ready && Radio.recs.size > 3) OutlinedTextField(q, { q = it }, Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp), singleLine = true, placeholder = { Text("Suchen: Sender, Frequenz, Band, Datum …") })
        val hits = Radio.recs.filter { q.isBlank() || recHit(it, q.trim()) }
        if (ready && hits.isEmpty() && q.isNotBlank()) Info("Nichts gefunden")
        if (ready) hits.forEach { o ->
            val file = o.optString("file"); val run = o.optBoolean("run")
            Line(o.optString("n").ifEmpty { freq(o.optDouble("f")) }, recSub(o) + if (run) ", antippen beendet" else "", false, more = if (run) null else ({ open = o }),
                icon = if (run) Icons.Rounded.Stop else if (file == cur && plays) Icons.Rounded.Pause else Icons.Rounded.PlayArrow) { if (run) Radio.recStop(file) else Deck.playRec(file) }
            if (file == cur && dur > 0) Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(clock(drag?.let { (it * dur).toLong() } ?: pos), fontSize = 13.sp, color = SOFT)
                Slider(drag ?: (pos.toFloat() / dur).coerceIn(0f, 1f), { drag = it }, Modifier.weight(1f).padding(horizontal = 10.dp), onValueChangeFinished = { drag?.let { Deck.rec?.seekTo((it * dur).toLong()) }; drag = null })
                Text(clock(dur), fontSize = 13.sp, color = SOFT)
            }
        }
    }
    open?.let { o ->
        Sheet(recName(o), { open = null }) {
            val log = recLog(o)
            Info(recSub(o))
            if (log.isEmpty()) Info("Zu dieser Aufnahme gibt es kein Log.") else Info("Log, antippen spielt ab dieser Stelle:")
            log.forEach { Line(clock(it.optLong("t") * 1000) + "  " + recName(it), logSub(it), icon = Icons.Rounded.PlayArrow) { Deck.playRec(o.optString("file"), it.optLong("t") * 1000); open = null } }
            Line("Löschen", "endgültig vom Server", icon = Icons.Rounded.Delete) { open = null; kill = o }
        }
    }
    kill?.let { o ->
        AlertDialog({ kill = null }, containerColor = CARD, title = { Text("Aufnahme löschen?") }, text = { Text(o.optString("n").ifEmpty { freq(o.optDouble("f")) } + "\n" + recSub(o)) },
            confirmButton = { TextButton({ val f = o.optString("file"); if (f == cur) Deck.rec?.run { stop(); clearMediaItems() }; Radio.recDel(f); kill = null }) { Text("Löschen", color = RED) } },
            dismissButton = { TextButton({ kill = null }) { Text("Behalten") } })
    }
}

@Composable
private fun ReceiverRow(open: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton({ Radio.stepReceiver(-1); Deck.play() }) { Icon(Icons.Rounded.ChevronLeft, "Voriger Empfänger", tint = SOFT) }
        Column(Modifier.weight(1f).clip(RoundedCornerShape(10.dp)).background(CARD).clickable(onClick = open).padding(horizontal = 12.dp, vertical = 5.dp)) {
            Text(Radio.rxName.ifEmpty { "Empfänger wählen" }, fontSize = 14.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(listOf(if (Radio.host.isEmpty()) "Automatisch" + (if (Radio.region.isEmpty()) "" else " in ${Radio.regionName}") else "", Radio.rxInfo).filter { it.isNotEmpty() }.joinToString(" · ").ifEmpty { " " }, fontSize = 12.sp, color = SOFT, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        IconButton({ Radio.stepReceiver(1); Deck.play() }) { Icon(Icons.Rounded.ChevronRight, "Nächster Empfänger", tint = SOFT) }
    }
}

// ======================= Listen =======================
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun Sheet(title: String, close: () -> Unit, content: @Composable ColumnScope.() -> Unit) = ModalBottomSheet(close, containerColor = CARD) {
    Text(title, fontSize = 18.sp, fontWeight = FontWeight.Bold, modifier = Modifier.padding(horizontal = 24.dp, vertical = 8.dp))
    Column(Modifier.verticalScroll(rememberScrollState()).navigationBarsPadding(), content = content)
}

@Composable
private fun Line(t: String, sub: String = "", on: Boolean = false, more: (() -> Unit)? = null, icon: ImageVector? = null, click: () -> Unit) =
    Row(Modifier.fillMaxWidth().clickable(onClick = click).padding(start = 20.dp, end = 8.dp).heightIn(min = 56.dp).padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        if (icon != null) { Icon(icon, null, tint = ACCENT); Spacer(Modifier.width(14.dp)) }
        Column(Modifier.weight(1f)) {
            Text(t, fontSize = 16.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, color = if (on) LAMP else TXT)
            if (sub.isNotEmpty()) Text(sub, fontSize = 13.sp, color = SOFT, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        if (on) Icon(Icons.Rounded.Check, null, tint = LAMP, modifier = Modifier.padding(horizontal = 8.dp))
        if (more != null) IconButton(more) { Icon(Icons.Rounded.MoreVert, "Mehr", tint = SOFT) }
    }

@Composable
private fun Info(t: String, bad: Boolean = false) = Text(t, color = if (bad) RED else SOFT, fontSize = 14.sp, modifier = Modifier.padding(horizontal = 20.dp, vertical = 10.dp))

@Composable
private fun FavScreen(done: () -> Unit) {
    var menu by remember { mutableStateOf<Station?>(null) }
    LazyColumn(Modifier.fillMaxSize()) {
        if (Radio.favs.isEmpty()) item { Info("Noch keine Favoriten. Einstellen und oben auf ☆ tippen. Sie gelten auch am Fernseher.") }
        itemsIndexed(Radio.favs) { _, x -> Line(x.name, "${freq(x.f)} · ${MODE_NAMES[x.mode]}", x.f == Radio.f && x.mode == Radio.mode, more = { menu = x }) { Radio.go(x, Radio.favs); done() } }
    }
    menu?.let { x ->
        fun edit(op: String, d: Int = 0) { Radio.editFav(JSONObject().put("op", op).put("f", x.f).put("m", x.mode).put("d", d)); menu = null }
        Sheet(x.name, { menu = null }) {
            Line("Nach oben", icon = Icons.Rounded.ArrowUpward) { edit("move", -1) }
            Line("Nach unten", icon = Icons.Rounded.ArrowDownward) { edit("move", 1) }
            Line("Aus Favoriten entfernen", "auch am Fernseher", icon = Icons.Rounded.Delete) { edit("del") }
        }
    }
}

@Composable
private fun BandScreen(done: () -> Unit) = LazyColumn(Modifier.fillMaxSize()) {
    itemsIndexed(Radio.bands) { _, b -> Line(b.name, "${freqNum(b.lo)} – ${freq(b.hi)} · ${MODE_NAMES[b.mode]}", Radio.f in b.lo..b.hi) { Radio.goBand(b); done() } }
}

@Composable
private fun AirScreen(done: () -> Unit) {
    var q by remember { mutableStateOf("") }
    var list by remember { mutableStateOf<List<Station>?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    val focus = LocalFocusManager.current
    val marks = Radio.f > HF_TOP
    LaunchedEffect(q) {
        err = null
        try {
            if (q.isNotBlank()) { delay(350); list = Api.search(q).items().map { it.station() } }
            else { list = null; list = Radio.stationsIn(if (marks) Radio.lo else maxOf(148.0, Radio.f - 1500), if (marks) Radio.hi else Radio.f + 1500).filter { it.rank >= 2 } }
        } catch (e: CancellationException) { throw e } catch (e: Exception) { err = e.text() }
    }
    Column(Modifier.fillMaxSize()) {
        OutlinedTextField(q, { q = it }, Modifier.fillMaxWidth().padding(horizontal = 16.dp), placeholder = { Text("Sender oder Frequenz suchen", color = SOFT) }, singleLine = true,
            leadingIcon = { Icon(Icons.Rounded.Search, null, tint = SOFT) }, trailingIcon = { if (q.isNotEmpty()) IconButton({ q = "" }) { Icon(Icons.Rounded.Close, "Leeren") } },
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search, autoCorrectEnabled = false), keyboardActions = KeyboardActions { focus.clearFocus() })
        Info(if (q.isNotBlank()) "Gefunden auf allen Bändern" else if (marks) "Lesezeichen des Empfängers" else "Jetzt auf Sendung laut Sendeplan (EiBi), ±1500 kHz")
        val l = list
        if (l == null || err != null) Info(err ?: "Lade …", err != null)
        else if (l.isEmpty()) Info(if (q.isNotBlank()) "Nichts gefunden" else "Hier ist gerade nichts bekannt")
        else {
            val ls = rememberLazyListState()
            LaunchedEffect(l) { if (q.isBlank()) ls.scrollToItem(((l.indices.minByOrNull { abs(l[it].f - Radio.f) } ?: 0) - 2).coerceAtLeast(0)) else ls.scrollToItem(0) }
            LazyColumn(Modifier.fillMaxSize(), state = ls) { itemsIndexed(l) { _, x -> Line(x.name.ifEmpty { freq(x.f) }, x.sub, abs(x.f - Radio.f) <= 1.5) { Radio.go(x, l); done() } } }
        }
    }
}

/** Wo in der Empfaengerliste: Start, Kontinente, Laender eines Kontinents, Empfaenger dort */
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
    return "Stand $t Uhr · ${o.optInt("kiwi")} Kurzwelle, ${o.optInt("ow")} UKW u. a." + if (todo > 0) " · frage noch $todo ab" else ""
}

private fun rxSub(o: JSONObject) = "${o.optString("land").let { if (it.isEmpty()) "" else "$it · " }}${o.optInt("km").let { if (it < 90000) "$it km · " else "" }}" +
    (o.optJSONArray("band")?.let { "${it.optString(0)} (${freqNum(it.optDouble(1))} – ${freq(it.optDouble(2))})" } ?: "Rauschabstand ${o.optInt("snr")} dB · ${o.optInt("users")}/${o.optInt("max")} belegt")

@Composable
private fun ReceiverScreen(done: () -> Unit) {
    var ort by remember { mutableStateOf<Ort>(Ort.Start) }
    var list by remember { mutableStateOf<List<JSONObject>?>(null) }
    var places by remember { mutableStateOf<List<JSONObject>?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var fresh by remember { mutableIntStateOf(0) }
    val f = remember { Radio.f }
    LaunchedEffect(ort, reload) {
        err = null
        try {
            when (val o = ort) {
                Ort.Start -> {
                    list = null
                    if (reload > fresh) { fresh = reload; Radio.refresh(); places = null }
                    list = Radio.regional()
                    // neue Empfaenger fragt die Cloud im Hintergrund ab: Liste nachziehen, bis sie fertig ist
                    var n = 0
                    while ((Radio.stand?.optInt("todo") ?: 0) > 0 && n++ < 40) { delay(3000); val x = Radio.regional(); if (x.size != list?.size) list = x }
                }
                Ort.Welt -> if (places == null) places = Api.places(f).items()
                is Ort.Liste -> { list = null; list = Radio.receivers(o.land, o.kont) }
                else -> {}
            }
        } catch (e: CancellationException) { throw e } catch (e: Exception) { err = e.text() }
    }
    val back = { when (val o = ort) { Ort.Start -> {}; Ort.Welt -> ort = Ort.Start; is Ort.Kontinent -> ort = Ort.Welt; is Ort.Liste -> ort = o.back } }
    BackHandler(ort != Ort.Start) { back() }
    val pick = { o: JSONObject -> Radio.receiver(o.optString("u"), o.optString("n")); done() }
    Column(Modifier.fillMaxSize()) {
        if (ort != Ort.Start) Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(back) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, "Zurück") }
            Text(when (val o = ort) { is Ort.Kontinent -> o.k.optString("n"); is Ort.Liste -> o.name; else -> "Kontinent wählen" }, fontSize = 18.sp, fontWeight = FontWeight.Bold)
        }
        err?.let { Info(it, true) }
        key(ort) {
            LazyColumn(Modifier.fillMaxSize()) {
                when (val o = ort) {
                    Ort.Start -> {
                        item { Info("Empfänger für ${freq(f)}") }
                        val here = Radio.region.isNotEmpty()                              // auf ein Land oder einen Kontinent festgelegt
                        item { Line(if (here) "Automatisch in ${Radio.regionName}" else "Automatisch", if (here) "bester freier Empfänger dort, bei Ausfall der nächste dort" else "bester freier Empfänger in der Nähe, bei Ausfall der nächste", Radio.host.isEmpty(), icon = Icons.Rounded.AutoAwesome) { Radio.receiver(""); done() } }
                        item { Line("Nach Land oder Kontinent …", if (here) "jetzt: ${Radio.regionName}" else "Empfänger weltweit", icon = Icons.Rounded.Public) { ort = Ort.Welt } }
                        if (here) item { Line("Alle Länder", "nicht mehr nur ${Radio.regionName}, sondern wieder in der Nähe", icon = Icons.Rounded.Close) { Radio.pickRegion("", ""); done() } }
                        item { Line("Liste aktualisieren", standText(Radio.stand), icon = Icons.Rounded.Refresh) { reload++ } }
                        itemsIndexed(Radio.recentOk.filter { it.optString("u") != Radio.host }.take(4)) { _, x ->
                            Line(x.optString("n"), "zuletzt gehört, kann auch ${freq(f)}", icon = Icons.Rounded.History) { Radio.again(x); done() } }
                        val l = list
                        if (l == null) { if (err == null) item { Info("Lade …") } } else itemsIndexed(l) { _, x -> Line(x.optString("n"), rxSub(x), x.optString("u") == Radio.host) { pick(x) } }
                    }
                    Ort.Welt -> {
                        val p = places
                        if (p == null) { if (err == null) item { Info("Lade …") } } else if (p.isEmpty()) item { Info("Kein freier Empfänger für ${freq(f)}") }
                        else itemsIndexed(p) { _, x -> Line(x.optString("n"), "${x.optInt("count")} frei · ${x.optJSONArray("lands")?.length() ?: 0} Länder") { ort = Ort.Kontinent(x) } }
                    }
                    is Ort.Kontinent -> {
                        val ls = o.k.optJSONArray("lands").let { a -> (0 until (a?.length() ?: 0)).map { a!!.getJSONObject(it) } }
                        item { Line("Alle in ${o.k.optString("n")}", "${o.k.optInt("count")} frei, beste zuerst") { ort = Ort.Liste(o.k.optString("n"), "", o.k.optString("id"), o) } }
                        itemsIndexed(ls) { _, x -> Line(x.optString("n"), "${x.optInt("count")} frei") { ort = Ort.Liste(x.optString("n"), x.optString("id"), "", o) } }
                    }
                    is Ort.Liste -> {
                        val l = list
                        if (l == null) { if (err == null) item { Info("Lade …") } } else if (l.isEmpty()) item { Info("Gerade ist hier kein Empfänger frei") }
                        else {
                            item { Line("Automatisch in ${o.name}", "bester freier Empfänger dort, bei Ausfall der nächste dort", Radio.host.isEmpty() && Radio.region == o.wo, icon = Icons.Rounded.AutoAwesome) { Radio.pickRegion(o.wo, o.name); done() } }
                            itemsIndexed(l) { _, x -> Line(x.optString("n"), rxSub(x), x.optString("u") == Radio.host) { Radio.receiverIn(o.wo, o.name, x); done() } }
                        }
                    }
                }
            }
        }
    }
}

/** Frequenz eintippen, in kHz oder MHz */
@Composable
private fun FreqDialog(close: () -> Unit, ok: (Double) -> Unit) {
    var t by remember { mutableStateOf("") }
    val fr = remember { FocusRequester() }
    LaunchedEffect(Unit) { delay(150); runCatching { fr.requestFocus() } }
    val v = t.replace(',', '.').toDoubleOrNull()
    val asKhz = v?.takeIf { it in 5.0..2_400_000.0 }
    val asMhz = v?.times(1000)?.takeIf { it in 100.0..2_400_000.0 }
    AlertDialog(close, containerColor = CARD, title = { Text("Frequenz") }, text = {
        Column {
            OutlinedTextField(t, { x -> if (x.length < 12) t = x.filter { it.isDigit() || it == ',' || it == '.' } }, Modifier.fillMaxWidth().focusRequester(fr), singleLine = true,
                textStyle = TextStyle(fontSize = 28.sp, color = LAMP, fontWeight = FontWeight.Bold), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal, imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions { (asKhz?.takeIf { it >= 148 } ?: asMhz)?.let(ok) })
            Text("z. B. 6070 kHz, 7130,5 kHz oder 145,5 MHz", fontSize = 13.sp, color = SOFT, modifier = Modifier.padding(top = 6.dp))
        }
    }, confirmButton = {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button({ asKhz?.let(ok) }, enabled = asKhz != null) { Text("kHz") }
            Button({ asMhz?.let(ok) }, enabled = asMhz != null) { Text("MHz") }
        }
    }, dismissButton = { TextButton(close) { Text("Abbrechen") } })
}

// ======================= Einstellungen =======================
@Composable
private fun Field(v: String, label: String, hint: String = "", secret: Boolean = false, set: (String) -> Unit) =
    OutlinedTextField(v, set, Modifier.fillMaxWidth().padding(vertical = 4.dp), label = { Text(label) }, placeholder = { Text(hint, color = SOFT) }, singleLine = true,
        visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = if (secret) KeyboardType.Password else KeyboardType.Uri, autoCorrectEnabled = false))

@Composable
private fun Head(t: String, sub: String = "") {
    Text(t, fontSize = 17.sp, fontWeight = FontWeight.Bold, modifier = Modifier.padding(top = 20.dp, bottom = 2.dp))
    if (sub.isNotEmpty()) Text(sub, fontSize = 13.sp, color = SOFT, modifier = Modifier.padding(bottom = 4.dp))
}

@Composable
private fun SettingsScreen(first: Boolean, done: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var home by remember { mutableStateOf(Prefs.home) }
    var away by remember { mutableStateOf(Prefs.away) }
    var gu by remember { mutableStateOf(Prefs.gateUser) }
    var gp by remember { mutableStateOf(Prefs.gatePass) }
    var user by remember { mutableStateOf(Prefs.user) }
    var pass by remember { mutableStateOf("") }
    var msg by remember { mutableStateOf<List<Pair<String, Boolean>>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    var wa by remember { mutableStateOf(Prefs.wfAway) }
    if (!first) BackHandler { done() }

    fun save() = scope.launch {
        busy = true; msg = emptyList()
        try {
            val h = Prefs.fixHome(home); val a = Prefs.fixAway(away)
            if (h.isEmpty() && a.isEmpty()) throw java.io.IOException("Mindestens eine Adresse eintragen")
            // Vorschalt-Login vor dem Test merken, Conn.headers braucht es
            Prefs.away = a; Prefs.gateUser = gu.trim(); Prefs.gatePass = gp
            var token = if (pass.isEmpty() && user.trim() == Prefs.user) Prefs.token else ""
            var ok = false
            for ((name, base) in listOf("Zu Hause" to h, "Unterwegs" to a)) {
                if (base.isEmpty()) continue
                msg = msg + try {
                    if (token.isEmpty()) token = Api.login(base, user.trim(), pass)
                    Api.test(base, token); ok = true
                    "$name: verbunden" to true
                } catch (e: Exception) { "$name: ${e.text()}" to false }
            }
            if (ok) {
                Prefs.home = h; Prefs.user = user.trim(); Prefs.token = token; home = h; away = a; pass = ""
                Conn.reset(); Radio.problem = null
                if (msg.all { it.second } && first) done()
            }
        } catch (e: Exception) { msg = listOf(e.text() to false) }
        busy = false
    }

    Column(Modifier.fillMaxSize().background(BG).systemBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 8.dp)) {
            if (!first || Prefs.ready) IconButton(done) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, "Zurück") }
            else { Icon(Icons.Rounded.GraphicEq, null, tint = LAMP); Spacer(Modifier.width(10.dp)) }
            Column {
                Text(if (first) "RiffSDR verbinden" else "Einstellungen", fontSize = 22.sp, lineHeight = 26.sp, fontWeight = FontWeight.Bold)
                if (first) ByRiffOS()
            }
        }
        Head("Zu Hause", "Adresse der Cloud im WLAN")
        Field(home, "Adresse zu Hause", "192.168.x.x:8080") { home = it }
        Head("Unterwegs", "Verschlüsselt übers Internet, ohne VPN. Leer lassen, wenn nicht gewünscht.")
        Field(away, "Adresse unterwegs", "https://name.example:8443") { away = it }
        Field(gu, "Vorschalt-Login: Name") { gu = it }
        Field(gp, "Vorschalt-Login: Passwort", secret = true) { gp = it }
        Head("Cloud-Login")
        Field(user, "Benutzer") { user = it }
        Field(pass, if (Prefs.token.isEmpty()) "Passwort" else "Passwort (leer = angemeldet bleiben)", secret = true) { pass = it }
        msg.forEach { (t, ok) -> Text((if (ok) "✓ " else "⚠ ") + t, color = if (ok) GREEN else RED, modifier = Modifier.padding(top = 4.dp)) }
        Button({ save() }, Modifier.fillMaxWidth().padding(top = 10.dp), enabled = !busy) { Text(if (busy) "Prüfe …" else "Speichern und verbinden") }

        Head("Wasserfall unterwegs", "Der Ton braucht rund 30 MB je Stunde, der Wasserfall kommt nur bei offener App dazu. Zu Hause läuft er immer voll.")
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("voll" to "Voll", "klein" to "Sparsam", "aus" to "Aus").forEach { (k, t) -> FilterChip(wa == k, { wa = k; Prefs.wfAway = k }, { Text(t) }) }
        }
        Head("Android Auto", "RiffSDR kommt nicht aus dem Play Store, deshalb einmal freischalten: Android-Auto-Einstellungen öffnen, ganz unten 10-mal auf „Version“ tippen, dann oben rechts ⋮ → Entwicklereinstellungen → „Unbekannte Quellen“ einschalten.")
        Head("RiffSDR by RiffOS", "Version ${BuildConfig.VERSION_NAME} (Beta)")
        Updater.status?.let { Text(it, color = SOFT, fontSize = 14.sp) }
        val rel = Updater.available
        OutlinedButton({ scope.launch { if (rel != null) Updater.install(ctx, rel) else Updater.check(true) } }, Modifier.padding(top = 4.dp, bottom = 24.dp)) {
            Text(if (rel != null) "Version ${rel.version} installieren" else "Nach Update suchen")
        }
    }
}
