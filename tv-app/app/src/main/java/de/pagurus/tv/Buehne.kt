package de.pagurus.tv

import android.graphics.Bitmap
import android.os.SystemClock
import android.view.KeyEvent
import androidx.compose.animation.Crossfade
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.Radio
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.tv.material3.Icon
import androidx.tv.material3.Text
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

/*
 * RiffBeat-Optik: Farben aus dem Cover, Hintergrund mit Wellen im Takt und die „Buehne“ (Vollbild mit drehender Platte
 * und Lichtring). Bewegte Werte werden nur beim Zeichnen gelesen, damit nichts neu aufgebaut werden muss.
 */

// ======================= Farben aus dem Cover =======================
data class Pal(val a: Color, val b: Color, val c: Color)

private val PAL_RIFF = Pal(Color(0xFF2F9BE0), Color(0xFFB04BD8), Color(0xFF26C6B0))

/** Drei kraeftige Farbtoene des Covers; graue Cover behalten die RiffBeat-Farben. */
private fun paletteOf(bmp: Bitmap): Pal {
    val n = 32
    val px = IntArray(n * n)
    Bitmap.createScaledBitmap(bmp, n, n, true).getPixels(px, 0, n, 0, 0, n, n)
    val bins = 24
    val w = FloatArray(bins)
    val sat = FloatArray(bins)
    val hsv = FloatArray(3)
    for (p in px) {
        android.graphics.Color.colorToHSV(p, hsv)
        if (hsv[1] < 0.22f || hsv[2] < 0.16f) continue
        val i = (hsv[0] / 360f * bins).toInt().coerceIn(0, bins - 1)
        val g = hsv[1] * hsv[2]
        w[i] += g; sat[i] += g * hsv[1]
    }
    val sum = w.sum()
    if (sum < n * n * 0.03f) return PAL_RIFF
    fun col(i: Int, shift: Float = 0f): Color {
        val s = if (w[i] > 0) sat[i] / w[i] else 0.6f
        return Color.hsv(((i + 0.5f) * 360f / bins + shift + 360f) % 360f, (s * 1.15f).coerceIn(0.5f, 0.85f), 0.92f)
    }
    fun far(i: Int, j: Int) = kotlin.math.abs(i - j).let { minOf(it, bins - it) } >= 3
    val order = w.indices.sortedByDescending { w[it] }
    val a = order[0]
    val b = order.firstOrNull { far(it, a) && w[it] > sum * 0.04f }
    val c = order.firstOrNull { far(it, a) && (b == null || far(it, b)) && w[it] > sum * 0.03f && it != b }
    return Pal(col(a), if (b != null) col(b) else col(a, 40f), if (c != null) col(c) else col(b ?: a, -40f))
}

/** Weichgezeichnetes kleines Bild; das Hochskalieren macht den Rest (geht auf jedem Android, kostet beim Zeichnen nichts). */
private fun softOf(bmp: Bitmap): Bitmap {
    val n = 48
    var p = IntArray(n * n)
    Bitmap.createScaledBitmap(bmp, n, n, true).getPixels(p, 0, n, 0, 0, n, n)
    val r = 4
    repeat(3) {
        for (horizontal in listOf(true, false)) {
            val q = IntArray(n * n)
            for (y in 0 until n) for (x in 0 until n) {
                var cr = 0; var cg = 0; var cb = 0
                for (d in -r..r) {
                    val c = if (horizontal) p[y * n + (x + d).coerceIn(0, n - 1)] else p[(y + d).coerceIn(0, n - 1) * n + x]
                    cr += c shr 16 and 255; cg += c shr 8 and 255; cb += c and 255
                }
                val m = 2 * r + 1
                q[y * n + x] = (255 shl 24) or (cr / m shl 16) or (cg / m shl 8) or (cb / m)
            }
            p = q
        }
    }
    return Bitmap.createBitmap(p, n, n, Bitmap.Config.ARGB_8888)
}

// ======================= Bewegung =======================
/** Geglaettete Pegel, Zeit und Plattenwinkel; tick zaehlt je Bild hoch. */
class Motion {
    val v = FloatArray(Beat.BANDS)
    private val raw = FloatArray(Beat.BANDS)
    var tick by mutableIntStateOf(0)
    var t = 0f
    var angle = 0f
    private var spin = 0f
    var bass = 0f
    var mid = 0f
    var high = 0f

    fun step(dt: Float, playing: Boolean) {
        val on = playing && Beat.now(raw)
        for (i in v.indices) {
            val z = if (on) raw[i] else 0f
            v[i] += (z - v[i]) * minOf(1f, dt * if (z > v[i]) 26f else 7f)
        }
        bass = avg(0, 5); mid = avg(6, 18); high = avg(19, 31)
        spin += ((if (playing) 1f else 0f) - spin) * minOf(1f, dt * 1.6f)       // Platte laeuft an und aus
        angle = (angle + spin * dt * 72f) % 360f                                // 12 U/min
        t += dt * (0.25f + 0.75f * spin)
        tick++
    }

    private fun avg(from: Int, to: Int): Float { var s = 0f; for (i in from..to) s += v[i]; return s / (to - from + 1) }
}

@Composable
private fun rememberMotion(fast: Boolean): Motion {
    val mo = remember { Motion() }
    DisposableEffect(Unit) { Beat.active = true; onDispose { Beat.active = false } }
    val playing = Musik.playing
    LaunchedEffect(playing, fast) {
        var last = withFrameNanos { it }
        val until = last + 4_000_000_000L                                       // nach Pause noch ausschwingen
        while (true) {
            var n = 0L
            withFrameNanos { n = it }
            if (!fast && n - last < 30_000_000L) continue                       // neben der Liste genuegen rund 30 Bilder/s
            mo.step(((n - last) / 1e9f).coerceAtMost(0.1f), playing)
            last = n
            if (!playing && n > until) break
        }
    }
    return mo
}

// ======================= Hintergrund =======================
@Composable
private fun RiffBackground(cover: Bitmap?, pal: Pal, mo: Motion) {
    val soft by produceState<Bitmap?>(null, cover) { value = cover?.let { withContext(Dispatchers.Default) { softOf(it) } } }
    val dark = Color(0xFF070B14)
    Box(Modifier.fillMaxSize().background(Brush.linearGradient(
        listOf(lerp(dark, pal.a, 0.32f), lerp(dark, pal.b, 0.16f), lerp(dark, pal.b, 0.34f))))) {
        Crossfade(soft, animationSpec = tween(1200), label = "bg") { b ->
            if (b != null) Image(b.asImageBitmap(), null, contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize().graphicsLayer { scaleX = 1.2f; scaleY = 1.2f; alpha = 0.55f })
        }
        // leicht abdunkeln, damit Text lesbar bleibt; die Lichter und Wellen liegen darueber
        Box(Modifier.fillMaxSize().background(Color(0x73060A12)))
        val path = remember { Path() }
        Canvas(Modifier.fillMaxSize()) {
            mo.tick
            val w = size.width; val h = size.height; val t = mo.t
            fun spot(c: Color, x: Float, y: Float, r: Float, a: Float) = Offset(x * w, y * h).let { o ->
                drawCircle(Brush.radialGradient(listOf(c.copy(alpha = a), c.copy(alpha = 0f)), o, r * w), r * w, o)
            }
            spot(pal.a, 0.16f + 0.05f * sin(t * 0.21f), 0.10f + 0.06f * cos(t * 0.17f), 0.42f, 0.30f + 0.28f * mo.bass)
            spot(pal.b, 0.88f + 0.05f * cos(t * 0.19f), 0.72f + 0.07f * sin(t * 0.23f), 0.46f, 0.30f + 0.24f * mo.mid)
            for (l in 0..2) {
                val c = when (l) { 0 -> pal.a; 1 -> pal.b; else -> pal.c }
                val level = when (l) { 0 -> mo.bass; 1 -> mo.mid; else -> mo.high }
                val y0 = 0.76f + l * 0.06f
                val speed = when (l) { 0 -> 1.0f; 1 -> -0.7f; else -> 0.5f }
                val amp = h * (0.030f + 0.060f * level)
                val base = h * (y0 - 0.05f * level)
                path.reset()
                path.moveTo(0f, h)
                for (i in 0..64) {
                    val x = i / 64f
                    path.lineTo(x * w, base + amp * sin(x * (5.0f + l * 1.7f) + t * speed + l * 1.3f) +
                        amp * 0.45f * sin(x * (11.0f + l * 2.3f) - t * speed * 1.4f))
                }
                path.lineTo(w, h)
                path.close()
                drawPath(path, Brush.verticalGradient(listOf(c.copy(alpha = 0.42f), c.copy(alpha = 0.06f)), startY = h * (y0 - 0.14f), endY = h))
            }
        }
    }
}

// ======================= Buehne =======================
/** Tasten der Fernbedienung, bevor die Oberflaeche sie bekommt (gesetzt, solange RiffBeat zu sehen ist). */
object RiffKeys {
    var handler: ((KeyEvent) -> Boolean)? = null
    fun on(e: KeyEvent): Boolean = handler?.invoke(e) == true
}

private const val STAGE_AFTER_MS = 60_000L

/** Hintergrund + Inhalt + Buehne. content bekommt eine Funktion, die die Buehne oeffnet. */
@Composable
fun RiffStageHost(prefs: Prefs, content: @Composable (openStage: () -> Unit) -> Unit) {
    var stage by remember { mutableStateOf(false) }
    var lastKey by remember { mutableLongStateOf(SystemClock.elapsedRealtime()) }
    val cover by produceState<Bitmap?>(null, Musik.img) {
        value = if (Musik.img.isEmpty()) null else loadBitmap(Musik.img, prefs.token)
    }
    val target by produceState(PAL_RIFF, cover) { value = cover?.let { b -> withContext(Dispatchers.Default) { paletteOf(b) } } ?: PAL_RIFF }
    val a by animateColorAsState(target.a, tween(1500), label = "a")
    val b by animateColorAsState(target.b, tween(1500), label = "b")
    val c by animateColorAsState(target.c, tween(1500), label = "c")
    val pal = Pal(a, b, c)
    val mo = rememberMotion(stage)

    DisposableEffect(Unit) {
        var down = 0
        val h: (KeyEvent) -> Boolean = h@{ e ->
            lastKey = SystemClock.elapsedRealtime()
            if (!stage) return@h false
            val k = e.keyCode
            val mine = k in setOf(KeyEvent.KEYCODE_BACK, KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN, KeyEvent.KEYCODE_DPAD_LEFT,
                KeyEvent.KEYCODE_DPAD_RIGHT, KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER)
            if (!mine) return@h false
            if (e.action == KeyEvent.ACTION_DOWN) { if (e.repeatCount == 0) down = k; return@h true }
            if (e.action == KeyEvent.ACTION_UP && down == k) when (k) {
                KeyEvent.KEYCODE_BACK, KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN -> stage = false
                KeyEvent.KEYCODE_DPAD_LEFT -> if (!Musik.radio) Musik.prev()
                KeyEvent.KEYCODE_DPAD_RIGHT -> if (!Musik.radio) Musik.next()
                else -> Musik.toggle()
            }
            down = 0
            true
        }
        RiffKeys.handler = h
        onDispose { if (RiffKeys.handler === h) RiffKeys.handler = null }
    }
    // Musik laeuft und niemand drueckt eine Taste -> Buehne
    LaunchedEffect(Unit) {
        while (true) {
            delay(2000)
            if (!stage && Musik.playing && Musik.count > 0 && SystemClock.elapsedRealtime() - lastKey > STAGE_AFTER_MS) stage = true
            if (stage && Musik.count == 0) stage = false
        }
    }
    val view = LocalView.current
    val awake = stage && Musik.playing
    DisposableEffect(awake) { view.keepScreenOn = awake; onDispose { view.keepScreenOn = false } }

    val f by animateFloatAsState(if (stage) 1f else 0f, tween(700), label = "stage")
    Box(Modifier.fillMaxSize()) {
        RiffBackground(cover, pal, mo)
        Box(Modifier.fillMaxSize().graphicsLayer { alpha = 1f - f }) {
            content { if (Musik.count > 0) stage = true }
        }
        if (stage || f > 0.01f) Box(Modifier.fillMaxSize().graphicsLayer { alpha = f; scaleX = 0.94f + 0.06f * f; scaleY = 0.94f + 0.06f * f }) {
            Stage(cover, pal, mo, lastKey)
        }
    }
}

@Composable
private fun Stage(cover: Bitmap?, pal: Pal, mo: Motion, lastKey: Long) {
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    var pos by remember { mutableLongStateOf(0L) }
    var dur by remember { mutableLongStateOf(0L) }
    LaunchedEffect(Unit) {
        while (true) {
            now = System.currentTimeMillis()
            Musik.ctl?.let { pos = it.currentPosition; dur = it.duration.coerceAtLeast(0) }
            delay(500)
        }
    }
    var hint by remember { mutableStateOf(true) }
    LaunchedEffect(lastKey) { hint = true; delay(6000); hint = false }
    val hintA by animateFloatAsState(if (hint) 1f else 0f, tween(800), label = "hint")

    // langsam wandern lassen, damit sich nichts einbrennt
    Row(Modifier.fillMaxSize().graphicsLayer {
        mo.tick
        translationX = 8.dp.toPx() * sin(mo.t * 0.035f); translationY = 6.dp.toPx() * cos(mo.t * 0.027f)
    }.padding(start = 24.dp, end = 56.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(490.dp), contentAlignment = Alignment.Center) {
            Ring(pal, mo)
            Disc(cover, mo)
        }
        Spacer(Modifier.width(30.dp))
        Column(Modifier.weight(1f)) {
            val song = if (Musik.radio) Beat.song else ""
            val cut = song.indexOf(" - ")
            val title = if (song.isEmpty()) Musik.title else if (cut > 0) song.substring(cut + 3) else song
            val artist = if (song.isEmpty()) Musik.artist else if (cut > 0) song.substring(0, cut) else ""
            val top = if (Musik.radio) "●  LIVE  ·  " + Musik.title else if (Musik.count > 1) "TITEL ${Musik.index + 1} VON ${Musik.count}" else "ES LÄUFT"
            Text(top, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = lerp(pal.a, Color.White, 0.35f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(10.dp))
            Crossfade(title to artist, animationSpec = tween(600), label = "titel") { (t, ar) ->
                Column {
                    Text(t, fontSize = 38.sp, lineHeight = 44.sp, fontWeight = FontWeight.Bold, color = Color.White, maxLines = 3, overflow = TextOverflow.Ellipsis)
                    if (ar.isNotEmpty()) {
                        Spacer(Modifier.height(8.dp))
                        Text(ar, fontSize = 24.sp, lineHeight = 29.sp, color = Color(0xE6FFFFFF), maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
            if (!Musik.radio && Musik.album.isNotEmpty()) {
                Spacer(Modifier.height(4.dp))
                Text(Musik.album, fontSize = 17.sp, color = Color(0xB3FFFFFF), maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (!Musik.radio && dur > 0) {
                Spacer(Modifier.height(24.dp))
                Box(Modifier.fillMaxWidth().height(5.dp).clip(RoundedCornerShape(3.dp)).background(Color(0x33FFFFFF))) {
                    Box(Modifier.fillMaxWidth((pos.toFloat() / dur).coerceIn(0f, 1f)).fillMaxHeight()
                        .background(Brush.horizontalGradient(listOf(pal.b, lerp(pal.a, Color.White, 0.2f)))))
                }
                Spacer(Modifier.height(6.dp))
                Row(Modifier.fillMaxWidth()) {
                    Text(fmt(pos), fontSize = 14.sp, color = Color(0xB3FFFFFF)); Spacer(Modifier.weight(1f))
                    Text(fmt(dur), fontSize = 14.sp, color = Color(0xB3FFFFFF))
                }
            }
            Musik.upcoming.firstOrNull()?.let { (t, _) ->
                Spacer(Modifier.height(18.dp))
                Text("Als Nächstes:  $t", fontSize = 15.sp, color = Color(0x99FFFFFF), maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
    }
    Box(Modifier.fillMaxSize().padding(horizontal = 40.dp, vertical = 24.dp)) {
        Text(java.text.SimpleDateFormat("HH:mm", java.util.Locale.GERMANY).format(java.util.Date(now)),
            fontSize = 22.sp, color = Color(0xB3FFFFFF), modifier = Modifier.align(Alignment.TopEnd))
        Text(if (Musik.radio) "OK: Pause   ·   Hoch/Runter: zur Auswahl" else "OK: Pause   ·   Links/Rechts: Titel   ·   Hoch/Runter: zur Auswahl",
            fontSize = 13.sp, color = Color(0xB3FFFFFF), modifier = Modifier.align(Alignment.BottomEnd).graphicsLayer { alpha = hintA })
    }
}

/** Lichtring: 32 Baender, links und rechts gespiegelt, Bass unten. */
@Composable
private fun Ring(pal: Pal, mo: Motion) {
    Canvas(Modifier.fillMaxSize()) {
        mo.tick
        val o = center
        val glow = size.minDimension * (0.46f + 0.04f * mo.bass)
        drawCircle(Brush.radialGradient(0.70f to pal.a.copy(alpha = 0.20f + 0.45f * mo.bass), 1f to pal.a.copy(alpha = 0f), center = o, radius = glow), glow, o)
        val r0 = 196.dp.toPx()
        val len = 42.dp.toPx()
        val sw = 7.dp.toPx()
        for (i in 0 until Beat.BANDS) {
            val x = i / (Beat.BANDS - 1f)
            val col = lerp(pal.a, pal.b, x)
            val c = lerp(col, Color.White, 0.25f * mo.v[i])
            val l = 2.dp.toPx() + len * mo.v[i]
            val w = PI.toFloat() * (i + 0.5f) / Beat.BANDS
            for (side in intArrayOf(-1, 1)) {
                val dx = side * sin(w); val dy = cos(w)
                drawLine(c.copy(alpha = 0.55f + 0.45f * mo.v[i]), Offset(o.x + dx * r0, o.y + dy * r0), Offset(o.x + dx * (r0 + l), o.y + dy * (r0 + l)), sw, StrokeCap.Round)
            }
        }
    }
}

/** Schallplatte mit dem Cover als Etikett; der Glanz dreht sich nicht mit. */
@Composable
private fun Disc(cover: Bitmap?, mo: Motion) {
    Box(Modifier.size(372.dp), contentAlignment = Alignment.Center) {
        // eigene Ebene: die Platte wird einmal gezeichnet und danach nur noch gedreht
        Box(Modifier.fillMaxSize().graphicsLayer { mo.tick; rotationZ = mo.angle; compositingStrategy = CompositingStrategy.Offscreen },
            contentAlignment = Alignment.Center) {
            Canvas(Modifier.fillMaxSize()) {
                val r = size.minDimension / 2
                drawCircle(Color(0xFF0B0C10), r)
                var g = r * 0.985f
                var i = 0
                while (g > r * 0.62f) {
                    drawCircle(Color.White.copy(alpha = if (i % 9 == 0) 0.10f else 0.035f), g, style = Stroke(1.dp.toPx()))
                    g -= 3.dp.toPx(); i++
                }
            }
            Crossfade(cover, animationSpec = tween(900), label = "label", modifier = Modifier.size(228.dp).clip(CircleShape)) { b ->
                Box(Modifier.fillMaxSize().background(Color(0xFF26303A)), contentAlignment = Alignment.Center) {
                    if (b != null) Image(b.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
                    else Icon(if (Musik.radio) Icons.Rounded.Radio else Icons.Rounded.MusicNote, null, tint = ICON_FG, modifier = Modifier.size(90.dp))
                }
            }
            Box(Modifier.size(16.dp).clip(CircleShape).background(Color(0xFF0B0C10)))
        }
        Canvas(Modifier.fillMaxSize()) {
            val s = Color.White
            drawCircle(Brush.sweepGradient(
                0.00f to s.copy(alpha = 0f), 0.08f to s.copy(alpha = 0.13f), 0.16f to s.copy(alpha = 0f),
                0.50f to s.copy(alpha = 0f), 0.58f to s.copy(alpha = 0.10f), 0.66f to s.copy(alpha = 0f), 1f to s.copy(alpha = 0f)))
        }
    }
}
