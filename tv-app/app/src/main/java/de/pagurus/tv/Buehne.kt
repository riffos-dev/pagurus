package de.pagurus.tv

import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.LinearGradient
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.SweepGradient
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.Radio
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntSize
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
/**
 * Malt den Hintergrund klein (320×180) im Rechen-Thread; der Fernseher zieht nur noch ein einziges Bild gross.
 * Sechs durchscheinende Ebenen in voller Aufloesung schafft die Grafik des Streamers nicht fluessig, und weich soll es
 * ohnehin sein.
 */
private class BgPainter {
    private val w = 320
    private val h = 180
    private val buf = Array(3) { Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888) }
    private var n = 0
    private var cur: Bitmap? = null
    private var old: Bitmap? = null
    private var mix = 1f
    private val p = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val path = android.graphics.Path()
    private val dst = RectF(-w * 0.1f, -h * 0.1f - (w - h) * 0.6f, w * 1.1f, h * 1.1f + (w - h) * 0.6f)       // quadratisch, mittig

    fun paint(soft: Bitmap?, pal: Pal, mo: Motion, stage: Float, dt: Float): Bitmap {
        if (soft !== cur) { old = cur; cur = soft; mix = 0f }
        mix = (mix + dt / 1.2f).coerceAtMost(1f)
        if (mix >= 1f) old = null
        val out = buf[n]
        n = (n + 1) % buf.size
        val c = android.graphics.Canvas(out)
        val dark = Color(0xFF070B14)
        val t = mo.t
        p.alpha = 255
        p.shader = LinearGradient(0f, 0f, w.toFloat(), h.toFloat(),
            intArrayOf(lerp(dark, pal.a, 0.32f).toArgb(), lerp(dark, pal.b, 0.16f).toArgb(), lerp(dark, pal.b, 0.34f).toArgb()), null, Shader.TileMode.CLAMP)
        c.drawRect(0f, 0f, w.toFloat(), h.toFloat(), p)
        p.shader = null
        old?.let { p.alpha = (140 * (1f - mix)).toInt(); c.drawBitmap(it, null, dst, p) }
        cur?.let { p.alpha = (140 * mix).toInt(); c.drawBitmap(it, null, dst, p) }
        p.alpha = 255
        c.drawColor(0x73060A12)                                                  // Text muss lesbar bleiben
        fun spot(col: Color, x: Float, y: Float, r: Float, a: Float, from: Float = 0f) {
            p.shader = RadialGradient(x * w, y * h, r * w, intArrayOf(col.copy(alpha = a.coerceIn(0f, 1f)).toArgb(), col.copy(alpha = 0f).toArgb()),
                floatArrayOf(from, 1f), Shader.TileMode.CLAMP)
            c.drawCircle(x * w, y * h, r * w, p)
        }
        spot(pal.a, 0.16f + 0.05f * sin(t * 0.21f), 0.10f + 0.06f * cos(t * 0.17f), 0.42f, 0.30f + 0.28f * mo.bass)
        spot(pal.b, 0.88f + 0.05f * cos(t * 0.19f), 0.72f + 0.07f * sin(t * 0.23f), 0.46f, 0.30f + 0.24f * mo.mid)
        for (l in 0..2) {
            val col = when (l) { 0 -> pal.a; 1 -> pal.b; else -> pal.c }
            val level = when (l) { 0 -> mo.bass; 1 -> mo.mid; else -> mo.high }
            val y0 = 0.76f + l * 0.06f
            val speed = when (l) { 0 -> 1.0f; 1 -> -0.7f; else -> 0.5f }
            val amp = h * (0.030f + 0.060f * level)
            val base = h * (y0 - 0.05f * level)
            path.rewind()
            path.moveTo(0f, h.toFloat())
            for (i in 0..64) {
                val x = i / 64f
                path.lineTo(x * w, base + amp * sin(x * (5.0f + l * 1.7f) + t * speed + l * 1.3f) +
                    amp * 0.45f * sin(x * (11.0f + l * 2.3f) - t * speed * 1.4f))
            }
            path.lineTo(w.toFloat(), h.toFloat())
            path.close()
            p.shader = LinearGradient(0f, h * (y0 - 0.14f), 0f, h.toFloat(), col.copy(alpha = 0.42f).toArgb(), col.copy(alpha = 0.06f).toArgb(), Shader.TileMode.CLAMP)
            c.drawPath(path, p)
        }
        // Leuchten hinter der Platte (nur auf der Buehne)
        if (stage > 0.01f) spot(pal.a, 0.28f, 0.5f, 0.262f + 0.02f * mo.bass, (0.20f + 0.45f * mo.bass) * stage, 0.72f)
        p.shader = null
        return out
    }
}

@Composable
private fun RiffBackground(cover: Bitmap?, target: Pal, pal: Pal, mo: Motion, stage: () -> Float) {
    val soft by produceState<Bitmap?>(null, cover) { value = cover?.let { withContext(Dispatchers.Default) { softOf(it) } } }
    val painter = remember { BgPainter() }
    var img by remember { mutableStateOf<ImageBitmap?>(null) }
    val palNow by rememberUpdatedState(pal)
    val playing = Musik.playing
    LaunchedEffect(playing, soft, target) {
        val start = withFrameNanos { it }
        var last = start - 33_000_000L
        while (true) {
            var n = 0L
            withFrameNanos { n = it }
            if (n - last < 30_000_000L) continue                                // rund 30 Bilder/s genuegen
            val dt = ((n - last) / 1e9f).coerceAtMost(0.1f)
            val b = withContext(Dispatchers.Default) { painter.paint(soft, palNow, mo, stage(), dt) }
            img = b.asImageBitmap()
            last = n
            if (!playing && n - start > 4_000_000_000L) break
        }
    }
    Canvas(Modifier.fillMaxSize().background(Color(0xFF070B14))) {
        img?.let { drawImage(it, dstSize = IntSize(size.width.toInt() + 1, size.height.toInt() + 1), blendMode = BlendMode.Src) }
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
            val dir = when (k) { KeyEvent.KEYCODE_DPAD_LEFT -> -1; KeyEvent.KEYCODE_DPAD_RIGHT -> 1; else -> 0 }
            if (e.action == KeyEvent.ACTION_DOWN) {
                if (e.repeatCount == 0) down = k
                else if (dir != 0 && down == k) Musik.scrubStep(dir, e.repeatCount)      // halten = spulen
                return@h true
            }
            if (e.action == KeyEvent.ACTION_UP && Musik.scrub >= 0) { Musik.scrubEnd(); down = 0; return@h true }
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
    // Loslassen verpasst (z. B. Fernbedienung weg): trotzdem an die gewaehlte Stelle springen
    LaunchedEffect(Musik.scrub) { if (Musik.scrub >= 0) { delay(1500); Musik.scrubEnd() } }
    // Liste zu Ende oder Fehler -> zurueck zur Auswahl
    LaunchedEffect(Musik.ended, Musik.error) { if (Musik.ended || Musik.error != null) stage = false }
    val view = LocalView.current
    val awake = stage && Musik.playing
    DisposableEffect(awake) { view.keepScreenOn = awake; onDispose { view.keepScreenOn = false } }

    val f by animateFloatAsState(if (stage) 1f else 0f, tween(700), label = "stage")
    Box(Modifier.fillMaxSize()) {
        RiffBackground(cover, target, pal, mo) { f }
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
    val scrub = Musik.scrub
    LaunchedEffect(scrub < 0) { if (scrub < 0) Musik.ctl?.let { pos = it.currentPosition } }
    val shown = if (scrub >= 0) scrub else pos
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
            val song = if (Musik.radio) Musik.song() else ""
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
            if (Beat.format.isNotEmpty()) {
                Spacer(Modifier.height(12.dp))
                Text(Beat.format, fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.background(lerp(pal.a, Color.Black, 0.35f).copy(alpha = 0.55f), RoundedCornerShape(8.dp)).padding(horizontal = 12.dp, vertical = 5.dp))
            }
            if (!Musik.radio && dur > 0) {
                Spacer(Modifier.height(24.dp))
                Box(Modifier.fillMaxWidth().height(5.dp).clip(RoundedCornerShape(3.dp)).background(Color(0x33FFFFFF))) {
                    Box(Modifier.fillMaxWidth((shown.toFloat() / dur).coerceIn(0f, 1f)).fillMaxHeight()
                        .background(Brush.horizontalGradient(listOf(pal.b, lerp(pal.a, Color.White, 0.2f)))))
                }
                Spacer(Modifier.height(6.dp))
                Row(Modifier.fillMaxWidth()) {
                    Text(fmt(shown), fontSize = if (scrub >= 0) 34.sp else 14.sp, fontWeight = if (scrub >= 0) FontWeight.Bold else FontWeight.Normal,
                        color = if (scrub >= 0) Color.White else Color(0xB3FFFFFF)); Spacer(Modifier.weight(1f))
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
        Text(if (Musik.radio) "OK: Pause   ·   Hoch/Runter: zur Auswahl" else "OK: Pause   ·   Links/Rechts: Titel, halten: spulen   ·   Hoch/Runter: zur Auswahl",
            fontSize = 13.sp, color = Color(0xB3FFFFFF), modifier = Modifier.align(Alignment.BottomEnd).graphicsLayer { alpha = hintA })
    }
}

/** Lichtring: 32 Baender, links und rechts gespiegelt, Bass unten. */
@Composable
private fun Ring(pal: Pal, mo: Motion) {
    Canvas(Modifier.fillMaxSize()) {
        mo.tick
        val o = center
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

/** Fertiges Bild der Schallplatte (Rillen, Cover als Etikett, Loch); gedreht wird nur noch das Bild. */
private fun discOf(cover: Bitmap?, d: Int): Bitmap {
    val out = Bitmap.createBitmap(d, d, Bitmap.Config.ARGB_8888)
    val c = android.graphics.Canvas(out)
    val p = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    val m = d / 2f
    p.color = 0xFF0B0C10.toInt()
    c.drawCircle(m, m, m - 1f, p)
    p.style = Paint.Style.STROKE
    p.strokeWidth = d / 372f
    var g = m * 0.98f
    var i = 0
    while (g > m * 0.33f) {
        p.color = if (i % 9 == 0) 0x1AFFFFFF else 0x09FFFFFF
        c.drawCircle(m, m, g, p)
        g -= d / 124f; i++
    }
    p.style = Paint.Style.FILL
    val r = m * 0.30f
    p.color = 0xFF26303A.toInt()
    if (cover != null) {
        val s = minOf(cover.width, cover.height).toFloat()                       // mittig quadratisch
        p.color = 0xFFFFFFFF.toInt()
        p.shader = BitmapShader(cover, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP).apply {
            setLocalMatrix(Matrix().apply {
                setTranslate(-cover.width / 2f, -cover.height / 2f); postScale(2 * r / s, 2 * r / s); postTranslate(m, m)
            })
        }
    }
    c.drawCircle(m, m, r, p)
    p.shader = null
    if (cover != null) { p.color = 0xFF0B0C10.toInt(); c.drawCircle(m, m, d * 0.011f, p) }
    return out
}

/** Glanz auf der Platte, dreht sich nicht mit. */
private fun sheenOf(d: Int): Bitmap {
    val out = Bitmap.createBitmap(d, d, Bitmap.Config.ARGB_8888)
    val p = Paint(Paint.ANTI_ALIAS_FLAG)
    val z = 0x00FFFFFF
    p.shader = SweepGradient(d / 2f, d / 2f, intArrayOf(z, 0x21FFFFFF, z, z, 0x1AFFFFFF, z, z), floatArrayOf(0f, 0.08f, 0.16f, 0.5f, 0.58f, 0.66f, 1f))
    android.graphics.Canvas(out).drawCircle(d / 2f, d / 2f, d / 2f - 1f, p)
    return out
}

@Composable
private fun Disc(cover: Bitmap?, mo: Motion) {
    val px = with(LocalDensity.current) { 372.dp.roundToPx() }
    val disc by produceState<ImageBitmap?>(null, cover, px) { value = withContext(Dispatchers.Default) { discOf(cover, px).asImageBitmap() } }
    val sheen = remember(px) { sheenOf(px / 2).asImageBitmap() }
    Box(Modifier.size(372.dp), contentAlignment = Alignment.Center) {
        Box(Modifier.fillMaxSize().graphicsLayer { mo.tick; rotationZ = mo.angle }) {
            Crossfade(disc, animationSpec = tween(900), label = "platte") { d ->
                if (d != null) Image(d, null, Modifier.fillMaxSize())
            }
        }
        if (cover == null) Icon(if (Musik.radio) Icons.Rounded.Radio else Icons.Rounded.MusicNote, null, tint = ICON_FG, modifier = Modifier.size(52.dp))
        Image(sheen, null, Modifier.fillMaxSize())
    }
}
