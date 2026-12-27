package de.pagurus.tv

import android.content.Context
import android.net.Uri
import android.os.SystemClock
import android.view.KeyEvent
import android.view.SurfaceView
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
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
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.Tracks
import androidx.media3.common.VideoSize
import androidx.media3.exoplayer.ExoPlayer
import androidx.tv.material3.*
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

/*
 * RiffStream: eigenes Fernsehprogramm aus einem Videoordner. Das Programm macht die Cloud (Plugin RIFFSTREAM,
 * riffstream.py): Sender, Sendungen und Zeiten. Die App rechnet nur aus, wo die laufende Sendung gerade steht, und spielt
 * die Datei ab dort. Kann der Fernseher Ton oder Bild nicht, holt sie dieselbe Stelle umgewandelt (?m=a bzw. ?m=v).
 */

class Show(o: JSONObject) {
    val s = o.optDouble("s"); val d = o.optDouble("d")
    val title: String = o.optString("t"); val sub: String = o.optString("sub")
    val mode: String = o.optString("m"); val url: String = o.optString("u")
    val end get() = s + d
}

class Sender(o: JSONObject) {
    val id: String = o.optString("id"); val nr = o.optInt("nr"); val name: String = o.optString("n")
    val shows: List<Show> = o.optJSONArray("items").let { a -> (0 until (a?.length() ?: 0)).map { Show(a!!.getJSONObject(it)) } }
}

private const val LATE = 15.0                    // so viele Sekunden zu spaet: Sendung trotzdem von vorn
private const val MAX_LAG = 5 * 3600.0           // weiter zurueck haelt die Cloud das Programm nicht vor

private fun hm(t: Double): String = SimpleDateFormat("HH:mm", Locale.GERMANY).format(Date((t * 1000).toLong()))

class StreamModel(ctx: Context, private val m: TvModel, private val scope: CoroutineScope) {
    private val sp = ctx.getSharedPreferences("riffstream", Context.MODE_PRIVATE)
    var senders by mutableStateOf<List<Sender>?>(null)
    var curId by mutableStateOf(sp.getString("ch", null))
    var show by mutableStateOf<Show?>(null)
    var problem by mutableStateOf<String?>(null)
    /** Hinweis der Cloud, z. B. Ordner fehlt */
    var hint by mutableStateOf("")
    var paused by mutableStateOf(false)
    var buffering by mutableStateOf(false)
    var aspect by mutableFloatStateOf(16f / 9f)
    /** Rueckstand zum laufenden Programm in Sekunden (nach Pause oder Zurueckspulen) */
    var lag by mutableDoubleStateOf(0.0)
    /** wird bei jedem Senderwechsel und Sendungsbeginn erhoeht: Einblendung zeigen */
    var bannerAt by mutableIntStateOf(0)
    var player by mutableStateOf<ExoPlayer?>(null)
    private var clock = System.currentTimeMillis() / 1000.0 - SystemClock.elapsedRealtime() / 1000.0
    private var base = 0.0                                    // Stelle in der Sendung, an der der umgewandelte Strom beginnt
    private var mode = ""
    private var pausedAt = 0.0
    private val forced = HashMap<String, String>()            // Sendung -> noetige Umwandlung, vom Fernseher gelernt
    private var retry: Job? = null

    /** Uhr der Cloud */
    fun now() = clock + SystemClock.elapsedRealtime() / 1000.0
    val sender: Sender? get() = senders?.let { l -> l.firstOrNull { it.id == curId } ?: l.firstOrNull() }
    fun at(c: Sender?, t: Double) = c?.shows?.lastOrNull { it.s <= t && t < it.end }
    fun after(c: Sender?, x: Show?) = c?.shows?.firstOrNull { x != null && it.s >= x.end - 0.5 }
    /** Stelle in der Sendung (s) */
    fun pos() = base + (player?.currentPosition ?: 0L) / 1000.0
    private fun key(x: Show) = x.url.split("/").getOrElse(2) { x.url }

    suspend fun load() {
        try {
            val o = m.api().streamProgramme()
            clock = o.optDouble("now") - SystemClock.elapsedRealtime() / 1000.0
            val a = o.optJSONArray("channels")
            senders = (0 until (a?.length() ?: 0)).map { Sender(a!!.getJSONObject(it)) }
            hint = o.optString("err").ifEmpty { if (o.optInt("todo") > 0) "Die Cloud liest gerade ${o.optInt("todo")} Videos ein …" else "Noch keine Videos im Ordner ${o.optString("folder")}" }
            problem = null
        } catch (e: kotlinx.coroutines.CancellationException) { throw e }
        catch (e: Exception) { problem = e.message ?: e.javaClass.simpleName }
    }

    suspend fun poll() {
        while (true) {
            load()
            if (player != null && !paused && show == null) tune()
            delay(if (senders.isNullOrEmpty() || problem != null) 5000 else 60_000)
        }
    }

    fun start(ctx: Context) {
        if (player != null) return
        player = ExoPlayer.Builder(ctx)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MOVIE).build(), true)
            .setHandleAudioBecomingNoisy(true)
            .build().also { p ->
                p.trackSelectionParameters = p.trackSelectionParameters.buildUpon().setPreferredAudioLanguage("de").build()
                p.addListener(object : Player.Listener {
                    override fun onPlaybackStateChanged(s: Int) {
                        buffering = s == Player.STATE_BUFFERING
                        if (s == Player.STATE_READY) problem = null
                        if (s == Player.STATE_ENDED) ended()
                    }
                    override fun onPlayerError(error: PlaybackException) = failed(error)
                    override fun onVideoSizeChanged(v: VideoSize) { if (v.width > 0 && v.height > 0) aspect = v.width * v.pixelWidthHeightRatio / v.height }
                    override fun onTracksChanged(t: Tracks) {
                        // Ton oder Bild, das dieser Fernseher nicht kann, meldet der Player nicht als Fehler
                        if (t.containsType(C.TRACK_TYPE_VIDEO) && !t.isTypeSupported(C.TRACK_TYPE_VIDEO, true)) convert("v")
                        else if (t.containsType(C.TRACK_TYPE_AUDIO) && !t.isTypeSupported(C.TRACK_TYPE_AUDIO, true)) convert("a")
                    }
                })
            }
        paused = false; lag = 0.0; show = null
        tune()
    }

    fun stop() { retry?.cancel(); player?.release(); player = null; show = null; paused = false }

    /** Zur Stelle now() − lag im Programm des Senders */
    fun tune(banner: Boolean = true) {
        val p = player ?: return
        val c = sender ?: return
        val t = now() - lag
        val x = at(c, t)
        if (x == null) {                                       // Programm noch nicht da: poll() versucht es wieder
            p.stop(); show = null
            return
        }
        play(x, t - x.s, banner)
    }

    private fun play(x: Show, from: Double, banner: Boolean) {
        val p = player ?: return
        retry?.cancel()
        val md = forced[key(x)] ?: x.mode
        val pos = from.coerceIn(0.0, maxOf(0.0, x.d - 1))
        if (md == "-") { skip(x, banner); return }
        val same = show?.url == x.url && mode == md && md.isEmpty() && p.playbackState != Player.STATE_IDLE && p.playbackState != Player.STATE_ENDED
        show = x; mode = md; paused = false
        if (same) { p.seekTo((pos * 1000).toLong()) }
        else {
            aspect = 16f / 9f
            val u = m.api().full(x.url)
            if (md.isEmpty()) { base = 0.0; p.setMediaItem(MediaItem.fromUri(Uri.parse(u)), (pos * 1000).toLong()) }
            else { base = pos; p.setMediaItem(MediaItem.fromUri(Uri.parse("$u?m=$md&t=${String.format(Locale.US, "%.1f", pos)}"))) }
            p.prepare()
        }
        p.play()
        if (banner) bannerAt++
    }

    /** Sendung laesst sich gar nicht abspielen: Hinweis, bis die naechste beginnt */
    private fun skip(x: Show, banner: Boolean) {
        player?.stop(); show = x; paused = false
        problem = "Diese Sendung lässt sich nicht abspielen"
        if (banner) bannerAt++
        retry = scope.launch { while (now() - lag < x.end) delay(1000); problem = null; next(x) }
    }

    private fun next(x: Show) {
        val n = after(sender, x)
        if (n == null) { show = null; scope.launch { load(); tune() }; return }
        val late = now() - lag - n.s
        play(n, if (late < LATE) 0.0 else late, true)
    }

    private fun ended() {
        val x = show ?: return
        // Der umgewandelte Strom endet auch, wenn die Cloud neu startet: dann an derselben Stelle weiter
        if (now() - lag < x.end - 20) { again(); return }
        next(x)
    }

    private fun again() { retry?.cancel(); retry = scope.launch { delay(3000); if (player != null && !paused) { load(); show = null; tune(false) } } }

    private fun failed(e: PlaybackException) {
        when (e.errorCode) {
            in 2000..2999 -> { problem = "Keine Verbindung zum Video, neuer Versuch …"; again() }       // Netz oder Datei
            else -> convert(if (e.errorCode in 5000..5999) "a" else "v")                                 // Ton bzw. Decoder/Format
        }
    }

    private fun convert(want: String) {
        val x = show ?: return
        forced[key(x)] = when (mode) { "" -> want; "a" -> "v"; else -> "-" }
        val from = now() - lag - x.s
        scope.launch { if (show === x) play(x, from, false) }     // nicht mitten im Rueckruf des Players
    }

    fun pick(c: Sender) {
        curId = c.id; sp.edit().putString("ch", c.id).apply()
        lag = 0.0; problem = null
        tune()
    }
    fun zap(dir: Int) {
        val l = senders?.takeIf { it.isNotEmpty() } ?: return
        val i = l.indexOf(sender)
        pick(l[(i + dir + l.size) % l.size])
    }
    fun number(n: Int): Boolean { pick(senders?.firstOrNull { it.nr == n } ?: return false); return true }

    fun togglePause() {
        val p = player ?: return
        if (show == null) return
        if (!paused) { paused = true; pausedAt = now(); p.pause(); retry?.cancel() }
        else {
            lag += now() - pausedAt
            paused = false
            if (lag > MAX_LAG) live()
            else if (mode.isEmpty() && p.playbackState == Player.STATE_READY) p.play()
            else tune(false)                                       // Strom ist inzwischen abgelaufen
        }
        bannerAt++
    }
    /** spulen: zurueck beliebig (bis 5 h), vor hoechstens bis zum laufenden Programm */
    fun jump(sec: Double) {
        if (paused) togglePause()
        val l = (lag - sec).coerceIn(0.0, MAX_LAG)
        if (l == lag) { bannerAt++; return }
        val old = lag
        lag = l
        if (at(sender, now() - lag) == null) lag = old             // davor gibt es kein Programm
        tune()
    }
    fun live() { lag = 0.0; paused = false; tune() }
}

@Composable
fun StreamScreen(prefs: Prefs, m: TvModel, onSettings: () -> Unit) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val scope = rememberCoroutineScope()
    val s = remember { StreamModel(ctx, m, scope) }
    var guide by remember { mutableStateOf(false) }
    var banner by remember { mutableStateOf(false) }
    var typed by remember { mutableStateOf("") }
    val fr = remember { FocusRequester() }
    val life = androidx.lifecycle.compose.LocalLifecycleOwner.current

    DisposableEffect(life) {
        val o = LifecycleEventObserver { _, e -> if (e == Lifecycle.Event.ON_START) s.start(ctx) else if (e == Lifecycle.Event.ON_STOP) s.stop() }
        life.lifecycle.addObserver(o)
        onDispose { life.lifecycle.removeObserver(o); s.stop() }
    }
    val view = androidx.compose.ui.platform.LocalView.current
    DisposableEffect(s.paused, s.show != null) { view.keepScreenOn = !s.paused && s.show != null; onDispose { view.keepScreenOn = false } }
    LaunchedEffect(Unit) { s.poll() }
    LaunchedEffect(s.bannerAt, s.paused) { if (s.bannerAt > 0) { banner = true; if (!s.paused) { delay(5000); banner = false } } }
    LaunchedEffect(typed) { if (typed.isNotEmpty()) { delay(1500); typed.toIntOrNull()?.let { s.number(it) }; typed = "" } }
    LaunchedEffect(guide) { if (!guide) { delay(60); runCatching { fr.requestFocus() } } }

    DisposableEffect(Unit) {
        val h: (KeyEvent) -> Boolean = h@{ e ->
            val k = e.keyCode
            val down = e.action == KeyEvent.ACTION_DOWN
            val once = down && e.repeatCount == 0
            // gilt immer, auch bei offener Programmuebersicht
            when (k) {
                KeyEvent.KEYCODE_CHANNEL_UP -> { if (once) s.zap(1); return@h true }
                KeyEvent.KEYCODE_CHANNEL_DOWN -> { if (once) s.zap(-1); return@h true }
                KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> { if (once) s.togglePause(); return@h true }
                KeyEvent.KEYCODE_MEDIA_PLAY -> { if (once && s.paused) s.togglePause(); return@h true }
                KeyEvent.KEYCODE_MEDIA_PAUSE -> { if (once && !s.paused) s.togglePause(); return@h true }
                KeyEvent.KEYCODE_MEDIA_REWIND -> { if (once) s.jump(-30.0); return@h true }
                KeyEvent.KEYCODE_MEDIA_FAST_FORWARD -> { if (once) s.jump(30.0); return@h true }
            }
            if (k in KeyEvent.KEYCODE_0..KeyEvent.KEYCODE_9) { if (once && typed.length < 3) typed += "${k - KeyEvent.KEYCODE_0}"; return@h true }
            if (guide || s.sender == null) return@h false
            when (k) {
                KeyEvent.KEYCODE_DPAD_UP -> { if (once) s.zap(1); true }
                KeyEvent.KEYCODE_DPAD_DOWN -> { if (once) s.zap(-1); true }
                KeyEvent.KEYCODE_DPAD_LEFT -> { if (down && e.repeatCount % 5 == 0) s.jump(-30.0); true }
                KeyEvent.KEYCODE_DPAD_RIGHT -> { if (down && e.repeatCount % 5 == 0) s.jump(30.0); true }
                KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER, KeyEvent.KEYCODE_MENU, KeyEvent.KEYCODE_GUIDE, KeyEvent.KEYCODE_INFO ->
                    { if (e.action == KeyEvent.ACTION_UP) guide = true; true }
                else -> false
            }
        }
        RiffKeys.handler = h
        onDispose { if (RiffKeys.handler === h) RiffKeys.handler = null }
    }

    Box(Modifier.fillMaxSize().background(Color.Black).focusRequester(fr).focusable()) {
        val p = s.player
        if (p != null) BoxWithConstraints(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            val wide = s.aspect > maxWidth / maxHeight
            AndroidView(factory = { SurfaceView(it) }, update = { p.setVideoSurfaceView(it) },
                modifier = (if (wide) Modifier.fillMaxWidth() else Modifier.fillMaxHeight()).aspectRatio(s.aspect, matchHeightConstraintsFirst = !wide))
        }
        if (s.show == null || s.problem != null) Empty(s, onSettings)
        else if (s.buffering && !banner) Text("Lade …", color = TXT, fontSize = 16.sp, modifier = Modifier.align(Alignment.Center)
            .background(Color(0xAA070B14), RoundedCornerShape(8.dp)).padding(horizontal = 14.dp, vertical = 6.dp))
        if (banner && !guide && s.show != null) Banner(s, Modifier.align(Alignment.BottomCenter))
        if (typed.isNotEmpty()) Text(typed, color = LAMP, fontSize = 54.sp, fontWeight = FontWeight.Bold, modifier = Modifier.align(Alignment.TopEnd).padding(40.dp)
            .background(Color(0xCC070B14), RoundedCornerShape(12.dp)).padding(horizontal = 24.dp, vertical = 6.dp))
        if (guide) { BackHandler { guide = false }; Guide(s, onSettings) { guide = false } }
    }
}

/** Kein Bild: warum nicht */
@Composable
private fun BoxScope.Empty(s: StreamModel, onSettings: () -> Unit) {
    val none = s.senders != null && s.senders!!.isEmpty()
    val fr = remember { FocusRequester() }
    Column(Modifier.align(Alignment.Center).width(620.dp).background(Color(0xCC070B14), RoundedCornerShape(16.dp)).padding(28.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Text("RiffStream", fontSize = 30.sp, fontWeight = FontWeight.Bold, color = TXT)
        Spacer(Modifier.height(8.dp))
        Text(s.problem ?: if (s.senders == null) "Verbinde mit der Cloud …" else if (none) s.hint else "Programm wird geladen …", fontSize = 18.sp, color = if (s.problem != null) YELLOW else DIM)
        if (s.sender == null) {
            Spacer(Modifier.height(18.dp))
            Btn("Einstellungen", Modifier.focusRequester(fr), icon = Icons.Rounded.Settings, onClick = onSettings)
            LaunchedEffect(Unit) { delay(200); runCatching { fr.requestFocus() } }
        }
    }
}

@Composable
private fun rememberNow(s: StreamModel): Double {
    var t by remember { mutableDoubleStateOf(s.now()) }
    LaunchedEffect(Unit) { while (true) { t = s.now(); delay(1000) } }
    return t
}

@Composable
private fun Bar(x: Float, modifier: Modifier = Modifier) = Box(modifier.fillMaxWidth().height(5.dp).clip(RoundedCornerShape(3.dp)).background(Color(0xFF2E3A42))) {
    Box(Modifier.fillMaxWidth(x.coerceIn(0f, 1f)).fillMaxHeight().background(LAMP))
}

/** Einblendung wie beim Fernsehen: Sender, Sendung, Fortschritt, was danach kommt */
@Composable
private fun Banner(s: StreamModel, modifier: Modifier) {
    val now = rememberNow(s)
    val c = s.sender ?: return
    val x = s.show ?: return
    val n = s.after(c, x)
    Box(modifier.fillMaxWidth().background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xF0070B14)))).padding(start = 48.dp, end = 48.dp, top = 70.dp, bottom = 30.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("${c.nr}", fontSize = 46.sp, fontWeight = FontWeight.Bold, color = LAMP, modifier = Modifier.widthIn(min = 70.dp))
            Column(Modifier.weight(1f)) {
                Text(c.name, fontSize = 15.sp, color = DIM, maxLines = 1)
                Text(x.title, fontSize = 26.sp, fontWeight = FontWeight.SemiBold, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (x.sub.isNotEmpty()) Text(x.sub, fontSize = 15.sp, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Spacer(Modifier.height(8.dp))
                Bar(((if (s.paused) s.pos() else now - s.lag - x.s) / x.d).toFloat())
                Spacer(Modifier.height(6.dp))
                Row {
                    Text("${hm(x.s)} – ${hm(x.end)}", fontSize = 14.sp, color = DIM)
                    Spacer(Modifier.weight(1f))
                    if (n != null) Text("Danach: ${n.title}${if (n.title == x.title && n.sub.isNotEmpty()) " · ${n.sub}" else ""}", fontSize = 14.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 460.dp))
                }
            }
            Spacer(Modifier.width(28.dp))
            Column(horizontalAlignment = Alignment.End) {
                Text(hm(now), fontSize = 28.sp, color = TXT)
                val late = (s.lag / 60).roundToInt()
                Text(when { s.paused -> "Pause"; s.lag < 1 -> "live"; late < 1 -> "${s.lag.roundToInt()} s zurück"; else -> "$late min zurück" },
                    fontSize = 14.sp, color = if (s.lag < 1 && !s.paused) GREEN else YELLOW)
            }
        }
    }
}

/** Programmuebersicht: links die Sender, rechts was dort laeuft und kommt */
@Composable
private fun Guide(s: StreamModel, onSettings: () -> Unit, onClose: () -> Unit) {
    val now = rememberNow(s)
    val l = s.senders ?: return
    val start = l.indexOf(s.sender).coerceAtLeast(0)
    var sel by remember { mutableIntStateOf(start) }
    val ls = rememberLazyListState(initialFirstVisibleItemIndex = maxOf(0, start - 2))
    val fr = remember { FocusRequester() }
    LaunchedEffect(Unit) { delay(120); runCatching { fr.requestFocus() } }
    Column(Modifier.fillMaxSize().background(Color(0xE6070B14)).padding(horizontal = 40.dp, vertical = 24.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column {
                Text("RiffStream", fontSize = 26.sp, fontWeight = FontWeight.Bold, color = TXT)
                Text("by RiffOS", fontSize = 11.sp, fontWeight = FontWeight.SemiBold, color = ACCENT)
            }
            Spacer(Modifier.weight(1f))
            if (s.lag >= 1) { Btn("Zurück zu live", icon = Icons.Rounded.LiveTv, primary = true) { s.live(); onClose() }; Spacer(Modifier.width(10.dp)) }
            Updater.available?.let { u -> Btn("Update ${u.version}", icon = Icons.Rounded.SystemUpdate, onClick = onSettings); Spacer(Modifier.width(10.dp)) }
            Btn("", icon = Icons.Rounded.Settings, onClick = onSettings)
            Spacer(Modifier.width(18.dp))
            Text(hm(now), fontSize = 26.sp, color = TXT)
        }
        Spacer(Modifier.height(16.dp))
        Row(Modifier.weight(1f)) {
            LazyColumn(state = ls, modifier = Modifier.weight(1f).fillMaxHeight(), verticalArrangement = Arrangement.spacedBy(8.dp), contentPadding = PaddingValues(4.dp)) {
                itemsIndexed(l, key = { _, c -> c.id }) { i, c ->
                    val x = s.at(c, now)
                    Surface(onClick = { if (c.id != s.sender?.id) s.pick(c); onClose() },
                        modifier = Modifier.fillMaxWidth().then(if (i == start) Modifier.focusRequester(fr) else Modifier).onFocusChanged { if (it.isFocused) sel = i },
                        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(12.dp)),
                        colors = ClickableSurfaceDefaults.colors(containerColor = if (c.id == s.sender?.id) CARD_ON else CARD, focusedContainerColor = CARD_F, contentColor = TXT, focusedContentColor = TXT),
                        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.01f),
                        border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(2.dp, ACCENT), shape = RoundedCornerShape(12.dp)))) {
                        Row(Modifier.padding(horizontal = 16.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text("${c.nr}", fontSize = 26.sp, fontWeight = FontWeight.Bold, color = LAMP, modifier = Modifier.width(48.dp))
                            Column(Modifier.weight(1f)) {
                                Text(c.name, fontSize = 18.sp, fontWeight = FontWeight.SemiBold, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Text(x?.let { "bis ${hm(it.end)} · ${it.title}" } ?: "–", fontSize = 14.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                if (x != null) { Spacer(Modifier.height(6.dp)); Bar(((now - x.s) / x.d).toFloat()) }
                            }
                        }
                    }
                }
            }
            Spacer(Modifier.width(28.dp))
            Column(Modifier.weight(1.15f).fillMaxHeight()) {
                val c = l.getOrNull(sel)
                Text(c?.name ?: "", fontSize = 20.sp, fontWeight = FontWeight.Bold, color = TXT)
                Spacer(Modifier.height(8.dp))
                c?.shows?.filter { it.end > now }?.take(8)?.forEach { x ->
                    val on = x.s <= now
                    Row(Modifier.padding(vertical = 4.dp)) {
                        Text(hm(x.s), fontSize = 16.sp, color = if (on) LAMP else DIM, modifier = Modifier.width(66.dp))
                        Column {
                            Text(x.title, fontSize = 16.sp, color = if (on) LAMP else TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            if (x.sub.isNotEmpty()) Text(x.sub, fontSize = 12.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
            }
        }
        Text("OK Sender wählen   ·   im Bild: ▲ ▼ Sender, ◀ ▶ 30 Sekunden zurück/vor, OK diese Übersicht", fontSize = 12.sp, color = DIM)
    }
}
