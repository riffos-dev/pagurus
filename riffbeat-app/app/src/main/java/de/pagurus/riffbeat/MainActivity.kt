// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
package de.pagurus.riffbeat

import android.Manifest
import android.graphics.Bitmap
import android.os.Build
import android.os.Bundle
import android.view.KeyEvent
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectVerticalDragGestures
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
import androidx.compose.material.icons.automirrored.rounded.QueueMusic
import androidx.compose.material.icons.automirrored.rounded.VolumeOff
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject

val BG = Color(0xFF070B14)
val CARD = Color(0xFF151C2B)
val ACCENT = Color(0xFF2F9BE0)
val TXT = Color(0xFFF2F6FA)
val SOFT = Color(0xFFA9B6C6)
val RED = Color(0xFFFF7A70)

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
        Offline.resume()
    }

    override fun onStart() { super.onStart(); Deck.connect(this); Deck.startPolling() }
    override fun onStop() { super.onStop(); Deck.stopPolling(); Deck.disconnect() }

    /** Lautstaerketasten stellen das gewaehlte Geraet, solange die App offen ist. */
    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        if (!Deck.local && (keyCode == KeyEvent.KEYCODE_VOLUME_UP || keyCode == KeyEvent.KEYCODE_VOLUME_DOWN)) {
            Deck.step(keyCode == KeyEvent.KEYCODE_VOLUME_UP); return true
        }
        return super.onKeyDown(keyCode, event)
    }
    override fun onKeyUp(keyCode: Int, event: KeyEvent): Boolean =
        if (!Deck.local && (keyCode == KeyEvent.KEYCODE_VOLUME_UP || keyCode == KeyEvent.KEYCODE_VOLUME_DOWN)) true else super.onKeyUp(keyCode, event)
}

/** Kraeftigster Farbton des Covers fuer den Hintergrund; graue Cover behalten RiffBeat-Blau. */
private fun toneOf(b: Bitmap): Color {
    val n = 24
    val px = IntArray(n * n)
    Bitmap.createScaledBitmap(b, n, n, true).getPixels(px, 0, n, 0, 0, n, n)
    val w = FloatArray(24); val hsv = FloatArray(3)
    for (p in px) { android.graphics.Color.colorToHSV(p, hsv); if (hsv[1] > 0.22f && hsv[2] > 0.16f) w[(hsv[0] / 15f).toInt().coerceIn(0, 23)] += hsv[1] * hsv[2] }
    if (w.sum() < n * n * 0.03f) return ACCENT
    return Color.hsv(w.indices.maxBy { w[it] } * 15f + 7.5f, 0.65f, 0.85f)
}

private enum class Tab(val label: String, val icon: ImageVector, val k: String) {
    LIB("Bibliothek", Icons.Rounded.LibraryMusic, "lib"), RADIO("Radio", Icons.Rounded.Radio, "radio"), LOAD("Handy", Icons.Rounded.DownloadDone, "offline")
}

private data class Lvl(val k: String, val id: String = "", val q: String = "", val title: String = "", val sub: String = "", val cover: String = "")

@Composable
private fun Root() {
    var setup by remember { mutableStateOf(!Prefs.ready) }
    if (setup) { SettingsScreen(first = !Prefs.ready) { setup = false }; return }
    var tab by remember { mutableStateOf(Tab.LIB) }
    val stacks = remember { mutableStateMapOf<Tab, List<Lvl>>().apply { Tab.entries.forEach { put(it, listOf(Lvl(it.k, title = it.label))) } } }
    var full by remember { mutableStateOf(false) }
    var pick by remember { mutableStateOf(false) }
    val snack = remember { SnackbarHostState() }
    val now = Deck.now
    val err by Status.flow.collectAsState()
    LaunchedEffect(Deck.toast) { Deck.toast?.let { Deck.toast = null; snack.showSnackbar(it) } }
    LaunchedEffect(err) { err?.let { Status.error = null; snack.showSnackbar(it) } }
    LaunchedEffect(Unit) { Updater.check(false) }

    var tone by remember { mutableStateOf(ACCENT) }
    LaunchedEffect(now.cover) { tone = if (now.cover.isEmpty()) ACCENT else Covers.bitmap(now.cover, 480)?.let(::toneOf) ?: ACCENT }
    val col by animateColorAsState(tone, tween(900), label = "ton")
    val back = Brush.verticalGradient(0f to lerp(BG, col, 0.38f), 0.45f to lerp(BG, col, 0.10f), 1f to BG)

    val stack = stacks[tab]!!
    BackHandler(stack.size > 1 && !full) { stacks[tab] = stack.dropLast(1) }
    BackHandler(full) { full = false }

    Box(Modifier.fillMaxSize().background(BG).background(back)) {
        Column(Modifier.fillMaxSize().statusBarsPadding()) {
            Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp, top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.GraphicEq, null, tint = ACCENT)
                Spacer(Modifier.width(8.dp))
                Column {
                    Text("RiffBeat", fontSize = 20.sp, lineHeight = 22.sp, fontWeight = FontWeight.Bold)
                    ByRiffOS()
                }
                Spacer(Modifier.weight(1f))
                TargetChip { pick = true }
                IconButton({ setup = true }) { BadgedBox({ if (Updater.available != null) Badge() }) { Icon(Icons.Rounded.Settings, "Einstellungen", tint = SOFT) } }
            }
            Deck.offline?.takeIf { tab != Tab.LOAD }?.let { Text("⚠ $it", color = RED, fontSize = 13.sp, modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp)) }
            Box(Modifier.weight(1f)) {
                key(tab, stack.last()) { ListScreen(stack.last(), stack.size > 1, { stacks[tab] = stack.dropLast(1) }) { stacks[tab] = stack + it } }
            }
            if (now.active || !Deck.local) MiniPlayer(now) { full = true }
            NavigationBar(containerColor = Color(0xCC0B101B)) {
                Tab.entries.forEach { t ->
                    NavigationBarItem(tab == t, { if (tab == t) stacks[t] = stacks[t]!!.take(1) else tab = t }, { Icon(t.icon, null) }, label = { Text(t.label) })
                }
            }
        }
        AnimatedVisibility(full, enter = slideInVertically { it }, exit = slideOutVertically { it }) {
            Box(Modifier.fillMaxSize().background(BG).background(back)) { NowScreen(now, { full = false }) { pick = true } }
        }
        SnackbarHost(snack, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = 150.dp))
    }
    if (pick) TargetSheet { pick = false }
}

// ======================= Bausteine =======================
@Composable
private fun ByRiffOS() = Text("by RiffOS", fontSize = 11.sp, lineHeight = 13.sp, color = SOFT)

@Composable
fun Cover(key: String, size: Dp, icon: ImageVector, radius: Int = 8, px: Int = 160, modifier: Modifier = Modifier.size(size)) {
    val bmp by produceState(if (key.isEmpty()) null else Covers.cached(key, px), key) { value = if (key.isEmpty()) null else Covers.bitmap(key, px) }
    Box(modifier.clip(RoundedCornerShape(radius.dp)).background(Color(0xFF1B2437)), contentAlignment = Alignment.Center) {
        val b = bmp
        if (b != null) Image(b.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        else Icon(icon, null, tint = SOFT, modifier = Modifier.size(size * 0.42f))
    }
}

private fun targetIcon(kind: String) = when (kind) {
    PHONE -> Icons.Rounded.Smartphone
    "denon" -> Icons.Rounded.SpeakerGroup
    "cast" -> Icons.Rounded.Cast
    "tafel" -> Icons.Rounded.TabletAndroid
    else -> Icons.Rounded.Speaker
}

@Composable
private fun TargetChip(onClick: () -> Unit) {
    val kind = if (Deck.local) PHONE else Deck.targets.firstOrNull { it.id == Deck.target }?.kind ?: ""
    AssistChip(onClick, { Text(Deck.targetName, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 150.dp)) },
        leadingIcon = { Icon(targetIcon(kind), null, Modifier.size(18.dp), tint = ACCENT) }, trailingIcon = { Icon(Icons.Rounded.ExpandMore, null, Modifier.size(18.dp)) })
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TargetSheet(close: () -> Unit) {
    ModalBottomSheet(close, containerColor = CARD) {
        Text("Wiedergabe auf", fontSize = 18.sp, fontWeight = FontWeight.Bold, modifier = Modifier.padding(horizontal = 24.dp, vertical = 8.dp))
        Column(Modifier.verticalScroll(rememberScrollState()).navigationBarsPadding()) {
            (listOf(Target(PHONE, "Dieses Handy", "", PHONE, true)) + Deck.targets).forEach { t ->
                val sub = when (t.kind) { PHONE -> "Kopfhörer, Bluetooth, Android Auto"; "denon" -> "Receiver"; "cast" -> "Google Cast"; "upnp" -> "Netzwerkplayer"; else -> "Tablet" } +
                    (if (t.bt.isNotEmpty()) " · ${t.bt}" else "") + (if (t.room.isNotEmpty()) " · ${t.room}" else "") + (if (t.on) "" else " · nicht erreichbar")
                ListItem({ Text(t.name) }, Modifier.clickable { Deck.choose(t.id); close() }, supportingContent = { Text(sub, color = SOFT) },
                    leadingContent = { Icon(targetIcon(t.kind), null, tint = if (t.id == Deck.target) ACCENT else SOFT) },
                    trailingContent = { if (t.id == Deck.target) Icon(Icons.Rounded.Check, null, tint = ACCENT) }, colors = ListItemDefaults.colors(containerColor = Color.Transparent))
            }
            Deck.offline?.let { Text("⚠ $it", color = RED, modifier = Modifier.padding(24.dp, 8.dp)) }
        }
    }
}

/** Position laufend mitzaehlen. */
@Composable
private fun rememberPos(now: Now): Long {
    val p by produceState(now.position(), now) { while (true) { value = now.position(); delay(500) } }
    return p
}

@Composable
private fun MiniPlayer(now: Now, open: () -> Unit) {
    val pos = rememberPos(now)
    Column(Modifier.padding(horizontal = 8.dp).clip(RoundedCornerShape(12.dp)).background(Color(0xE61B2437)).clickable(onClick = open)
        .pointerInput(Unit) { detectVerticalDragGestures { _, d -> if (d < -12) open() } }) {
        Row(Modifier.padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Cover(now.cover, 44.dp, if (now.radio) Icons.Rounded.Radio else Icons.Rounded.MusicNote)
            Column(Modifier.weight(1f).padding(horizontal = 12.dp)) {
                Text(now.title.ifEmpty { if (now.power == false) "Ausgeschaltet" else "Nichts ausgewählt" }, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(now.artist.ifEmpty { Deck.targetName }, fontSize = 13.sp, color = SOFT, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (Deck.busy) CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp)
            IconButton({ Deck.toggle() }) { Icon(if (now.playing) Icons.Rounded.Pause else Icons.Rounded.PlayArrow, if (now.playing) "Pause" else "Play", Modifier.size(32.dp)) }
            IconButton({ Deck.next() }, enabled = now.count > 1) { Icon(Icons.Rounded.SkipNext, "Weiter") }
        }
        if (now.dur > 0) Box(Modifier.fillMaxWidth((pos.toFloat() / now.dur).coerceIn(0f, 1f)).height(2.dp).background(ACCENT))
    }
}

fun mmss(ms: Long): String { val s = ms / 1000; return if (s >= 3600) "%d:%02d:%02d".format(s / 3600, s / 60 % 60, s % 60) else "%d:%02d".format(s / 60, s % 60) }

// ======================= Was laeuft =======================
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun NowScreen(now: Now, close: () -> Unit, pick: () -> Unit) {
    var sheet by remember { mutableStateOf<String?>(null) }
    val pos = rememberPos(now)
    var drag by remember { mutableStateOf<Float?>(null) }
    BoxWithConstraints(Modifier.fillMaxSize().systemBarsPadding().pointerInput(Unit) { detectVerticalDragGestures { _, d -> if (d > 28) close() } }) {
        val wide = maxWidth > maxHeight
        val art = if (wide) maxHeight * 0.72f else minOf(maxWidth - 56.dp, maxHeight * 0.44f)
        val picture: @Composable () -> Unit = {
            Cover(now.cover, art, if (now.radio) Icons.Rounded.Radio else Icons.Rounded.MusicNote, 18, 480)
        }
        val controls: @Composable ColumnScope.() -> Unit = {
            Text(now.title.ifEmpty { if (now.power == false) "Ausgeschaltet" else "Nichts ausgewählt" }, fontSize = 24.sp, lineHeight = 29.sp, fontWeight = FontWeight.Bold, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (now.artist.isNotEmpty()) Text(now.artist, fontSize = 18.sp, color = TXT, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text(listOf(now.album, now.src, if (now.count > 1) "${now.index + 1} von ${now.count}" else "").filter { it.isNotEmpty() }.joinToString(" · "), fontSize = 14.sp, color = SOFT, maxLines = 1, overflow = TextOverflow.Ellipsis)
            now.err?.let { Text("⚠ $it", color = RED, fontSize = 14.sp) }
            Spacer(Modifier.height(8.dp))
            if (now.dur > 0) {
                Slider(drag ?: (pos.toFloat() / now.dur).coerceIn(0f, 1f), { drag = it }, onValueChangeFinished = { drag?.let { Deck.seek((it * now.dur).toLong()) }; drag = null })
                Row { Text(mmss(drag?.let { (it * now.dur).toLong() } ?: pos), fontSize = 13.sp, color = SOFT); Spacer(Modifier.weight(1f)); Text(mmss(now.dur), fontSize = 13.sp, color = SOFT) }
            } else if (now.radio && now.playing) Text("● Live", color = RED, fontSize = 13.sp)
            Spacer(Modifier.height(8.dp))
            Row(Modifier.fillMaxWidth(), Arrangement.SpaceEvenly, Alignment.CenterVertically) {
                if (now.shuffle != null) IconButton({ Deck.shuffle() }) { Icon(Icons.Rounded.Shuffle, "Zufall", tint = if (now.shuffle) ACCENT else SOFT) } else Spacer(Modifier.size(48.dp))
                IconButton({ Deck.prev() }, Modifier.size(60.dp), enabled = now.count > 0 || now.src == "HEOS") { Icon(Icons.Rounded.SkipPrevious, "Zurück", Modifier.size(42.dp)) }
                Box(Modifier.size(78.dp).clip(CircleShape).background(ACCENT).clickable { Deck.toggle() }, contentAlignment = Alignment.Center) {
                    if (Deck.busy) CircularProgressIndicator(Modifier.size(70.dp), color = Color.White, strokeWidth = 2.dp)
                    Icon(if (now.playing) Icons.Rounded.Pause else Icons.Rounded.PlayArrow, if (now.playing) "Pause" else "Play", Modifier.size(46.dp), tint = Color.White)
                }
                IconButton({ Deck.next() }, Modifier.size(60.dp), enabled = now.count > 1 || now.src == "HEOS") { Icon(Icons.Rounded.SkipNext, "Weiter", Modifier.size(42.dp)) }
                IconButton({ sheet = "queue" }, enabled = now.count > 0) { Icon(Icons.AutoMirrored.Rounded.QueueMusic, "Warteschlange", tint = SOFT) }
            }
            if (!Deck.local) {
                Spacer(Modifier.height(10.dp))
                var v by remember { mutableStateOf<Float?>(null) }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    IconButton({ Deck.mute() }) { Icon(if (now.mute) Icons.AutoMirrored.Rounded.VolumeOff else Icons.AutoMirrored.Rounded.VolumeUp, "Stumm", tint = if (now.mute) RED else SOFT) }
                    Slider(v ?: (now.vol ?: 0).toFloat(), { v = it }, Modifier.weight(1f), enabled = now.vol != null, valueRange = 0f..now.volMax.coerceAtLeast(1).toFloat(),
                        onValueChangeFinished = { v?.let { Deck.volume(it.toInt()) }; v = null })
                    Text("${v?.toInt() ?: now.vol ?: "–"}", modifier = Modifier.width(40.dp).padding(start = 8.dp), color = SOFT)
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (now.power != null) FilterChip(now.power, { Deck.power() }, { Text(if (now.power) "An" else "Aus") }, leadingIcon = { Icon(Icons.Rounded.PowerSettingsNew, null, Modifier.size(18.dp)) })
                    if (now.inputs) AssistChip({ sheet = "inputs" }, { Text("Eingang") })
                    if (now.power != null) AssistChip({ sheet = "fav" }, { Text("HEOS-Favoriten") })
                }
            }
        }
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(close) { Icon(Icons.Rounded.ExpandMore, "Schließen") }
                Spacer(Modifier.weight(1f)); TargetChip(pick); Spacer(Modifier.width(12.dp))
            }
            if (wide) Row(Modifier.fillMaxSize().padding(horizontal = 24.dp), verticalAlignment = Alignment.CenterVertically) {
                picture(); Spacer(Modifier.width(28.dp)); Column(Modifier.weight(1f).verticalScroll(rememberScrollState()), content = controls)
            } else {
                Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) { picture() }
                Column(Modifier.padding(horizontal = 28.dp).padding(bottom = 20.dp), content = controls)
            }
        }
    }
    sheet?.let { k -> ModalBottomSheet({ sheet = null }, containerColor = CARD) { PickList(k, now) { sheet = null } } }
}

/** Warteschlange, Eingaenge und HEOS-Favoriten des gewaehlten Geraets. */
@Composable
private fun PickList(k: String, now: Now, close: () -> Unit) {
    var items by remember { mutableStateOf<List<JSONObject>?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    val state = rememberLazyListState()
    val local = Deck.local
    LaunchedEffect(k) {
        try {
            items = if (local) Deck.localQueue().mapIndexed { i, (t, a) -> JSONObject().put("id", "$i").put("t", t).put("s", a).put("k", "qpos") }
            else Api.list(k, target = Deck.target, n = 500).items()
            if (k == "queue") state.scrollToItem((now.index - 2).coerceAtLeast(0))
        } catch (e: Exception) { err = e.text() }
    }
    Text(when (k) { "queue" -> "Warteschlange"; "inputs" -> "Eingang"; else -> "HEOS-Favoriten" }, fontSize = 18.sp, fontWeight = FontWeight.Bold, modifier = Modifier.padding(horizontal = 24.dp, vertical = 8.dp))
    err?.let { Text(it, color = RED, modifier = Modifier.padding(24.dp)) }
    if (items == null && err == null) LinearProgressIndicator(Modifier.fillMaxWidth().padding(24.dp))
    if (items?.isEmpty() == true) Text("Nichts da", color = SOFT, modifier = Modifier.padding(24.dp))
    LazyColumn(state = state, contentPadding = WindowInsets.navigationBars.asPaddingValues()) {
        itemsIndexed(items ?: emptyList()) { _, it ->
            val cur = k == "queue" && it.optString("id") == "${now.index}"
            Row(Modifier.fillMaxWidth().clickable { if (k == "queue") Deck.jump(it.optString("id").toInt()) else Deck.play(it.optString("k"), it.optString("id")); close() }.padding(horizontal = 24.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(it.optString("t"), color = if (cur) ACCENT else TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    it.optString("s").takeIf { s -> s.isNotEmpty() }?.let { s -> Text(s, fontSize = 13.sp, color = SOFT, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                }
                if (cur) Icon(Icons.Rounded.GraphicEq, null, tint = ACCENT)
            }
        }
    }
}

// ======================= Listen =======================
/** Geladene Listen, damit „Zurück“ sofort und an derselben Stelle weitergeht. */
private object Cache {
    val items = HashMap<Lvl, List<JSONObject>>()
    val pos = HashMap<Lvl, Int>()
}

private fun kindIcon(k: String) = when (k) {
    "radio" -> Icons.Rounded.Radio
    "random", "shuffle" -> Icons.Rounded.Shuffle
    "albums", "album" -> Icons.Rounded.Album
    "artists", "artist" -> Icons.Rounded.Person
    else -> Icons.Rounded.MusicNote
}

@Composable
private fun ListScreen(l: Lvl, back: Boolean, onBack: () -> Unit, open: (Lvl) -> Unit) {
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    var items by remember { mutableStateOf(Cache.items[l] ?: emptyList()) }
    var loading by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf<String?>(null) }
    var retry by remember { mutableStateOf(0) }
    var query by remember { mutableStateOf(l.q) }
    val list = rememberLazyListState(Cache.pos[l] ?: 0)
    DisposableEffect(l) { onDispose { Cache.pos[l] = list.firstVisibleItemIndex } }
    val offTick = Offline.tick                      // neu zeichnen, wenn ein Titel dazukommt

    LaunchedEffect(l, retry, Offline.groups, Conn.atHome) {
        if (l.k == "offline") {
            items = Offline.groups.map { g -> JSONObject().put("id", g.key).put("t", g.title).put("s", g.sub).put("c", g.cover).put("k", "album") }
            return@LaunchedEffect
        }
        if (Cache.items[l] != null && retry == 0 && l.k !in setOf("radio", "lib")) return@LaunchedEffect
        loading = true; err = null
        try {
            val out = ArrayList<JSONObject>()
            while (true) {
                val r = Api.list(l.k, l.id, l.q, out.size, n = if (l.id == "singles") 500 else 200)
                out += r.items()
                items = out.toList()
                if (r.items().isEmpty() || out.size >= r.optInt("total") || out.size >= 10_000) break
            }
            Cache.items[l] = items
        } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) {
            val g = Offline.get(l.id)
            if (l.k == "album" && g != null) items = listOf(JSONObject().put("id", "shuffle:" + g.key).put("t", "Gemischt").put("k", "shuffle")) +
                g.items.mapIndexed { i, t -> JSONObject().put("id", "${g.key}:$i").put("t", t.optString("t")).put("s", t.optString("a")).put("k", "track") }
            else err = e.text()
        }
        loading = false
    }

    fun tap(o: JSONObject) {
        val id = o.optString("id"); val k = o.optString("k"); val t = o.optString("t")
        when {
            k == "albums" || k == "artists" -> open(Lvl(k, id, title = t))
            k == "album" -> open(Lvl(k, id, title = t, sub = o.optString("s"), cover = o.optString("c")))
            k == "artist" && !id.startsWith("shuffle:") -> open(Lvl(k, id, title = t))
            else -> Deck.play(k, id)
        }
    }

    Column(Modifier.fillMaxSize()) {
        if (back || l.k == "offline") Row(Modifier.fillMaxWidth().padding(start = if (back) 4.dp else 16.dp, end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            if (back) IconButton(onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, "Zurück") }
            Text(if (l.k == "offline") "Auf dem Handy" else l.title, Modifier.weight(1f).padding(vertical = 8.dp), fontSize = 20.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (l.k == "album" && !l.id.startsWith("singles")) LoadButton(l)      // tausende Einzeltitel laedt man nicht aufs Handy
        }
        if (l.k == "lib" || l.k == "search") OutlinedTextField(query, { query = it }, Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp), singleLine = true, shape = RoundedCornerShape(28.dp),
            placeholder = { Text("Künstler, Album oder Titel suchen") }, leadingIcon = { Icon(Icons.Rounded.Search, null) },
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search), keyboardActions = KeyboardActions(onSearch = { focus.clearFocus(); if (query.trim().length >= 2) open(Lvl("search", q = query.trim(), title = "Suche „${query.trim()}“")) }))
        if (l.k == "offline") {
            Offline.error?.let { Text("⚠ $it", color = RED, fontSize = 13.sp, modifier = Modifier.padding(horizontal = 16.dp)) }
            if (items.isEmpty()) Text("Öffne ein Album oder eine Wiedergabeliste und tippe oben auf den Pfeil nach unten. Danach läuft die Musik auch ohne Netz, auch im Auto.", color = SOFT, modifier = Modifier.padding(16.dp))
            else Text("${"%.1f".format(Offline.bytes() / 1e9)} GB belegt", color = SOFT, fontSize = 13.sp, modifier = Modifier.padding(horizontal = 16.dp))
        }
        if (loading && items.isEmpty()) LinearProgressIndicator(Modifier.fillMaxWidth().padding(16.dp))
        err?.let { Column(Modifier.padding(16.dp)) { Text(it, color = RED); TextButton({ retry++ }) { Text("Nochmal versuchen") } } }
        if (!loading && err == null && items.isEmpty() && l.k != "offline") Text("Nichts gefunden", color = SOFT, modifier = Modifier.padding(16.dp))
        val az = l.k == "artists" || l.id == "alphabeticalByName" || l.id == "singles"
        val letters = remember(items) { if (az && items.size > 30) items.withIndex().filter { it.value.optString("k") != "shuffle" }.groupBy { letterOf(it.value.optString("t")) }.map { (c, v) -> c to v.first().index }.sortedBy { it.first } else emptyList() }
        Row(Modifier.weight(1f)) {
            LazyColumn(Modifier.weight(1f).fillMaxHeight(), list, contentPadding = PaddingValues(bottom = 12.dp)) {
                itemsIndexed(items.filter { it.optString("k") != "search" }) { _, o ->
                    val k = o.optString("k")
                    val g = if (k == "album") Offline.get(o.optString("id")) else null
                    Row(Modifier.fillMaxWidth().clickable { tap(o) }.padding(horizontal = 16.dp, vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
                        if (k != "track") { Cover(o.optString("c"), 50.dp, kindIcon(k)); Spacer(Modifier.width(14.dp)) }
                        Column(Modifier.weight(1f).heightIn(min = 40.dp), verticalArrangement = Arrangement.Center) {
                            Text(o.optString("t"), fontSize = 16.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            val s = if (l.k == "offline" && g != null && offTick >= 0 && !g.done) "${g.have} von ${g.items.size} Titeln geladen" else o.optString("s")
                            if (s.isNotEmpty()) Text(s, fontSize = 13.sp, color = SOFT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        if (l.k == "offline") IconButton({ scope.launch { Offline.remove(o.optString("id")) } }) { Icon(Icons.Rounded.DeleteOutline, "Vom Handy löschen", tint = SOFT) }
                        else if (g != null) Icon(Icons.Rounded.DownloadDone, "auf dem Handy", Modifier.size(18.dp), tint = ACCENT)
                    }
                }
            }
            if (letters.size > 1) BoxWithConstraints(Modifier.width(30.dp).fillMaxHeight()) {
                val h = constraints.maxHeight.toFloat()
                fun go(y: Float) { val i = (y / h * letters.size).toInt().coerceIn(0, letters.size - 1); scope.launch { list.scrollToItem(letters[i].second) } }
                Column(Modifier.fillMaxSize().pointerInput(letters) { detectVerticalDragGestures(onDragStart = { go(it.y) }) { c, _ -> go(c.position.y) } }) {
                    letters.forEach { (c, at) -> Box(Modifier.weight(1f).fillMaxWidth().clickable { scope.launch { list.scrollToItem(at) } }, contentAlignment = Alignment.Center) { Text(c, fontSize = 11.sp, color = ACCENT, fontWeight = FontWeight.Bold) } }
                }
            }
        }
    }
}

@Composable
private fun LoadButton(l: Lvl) {
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    val has = Offline.groups.any { it.key == l.id }
    if (busy) CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp)
    else IconButton({
        busy = true
        scope.launch {
            try { if (has) { Offline.remove(l.id); Deck.toast = "Vom Handy gelöscht" } else { Offline.add(l.id, l.title, l.sub, l.cover); Deck.toast = if (Prefs.loadWifiOnly) "Wird im WLAN geladen" else "Wird geladen" } }
            catch (e: Exception) { Deck.toast = e.text() }
            busy = false
        }
    }) { Icon(if (has) Icons.Rounded.DownloadDone else Icons.Rounded.Download, if (has) "Vom Handy löschen" else "Aufs Handy laden", tint = if (has) ACCENT else TXT) }
}

// ======================= Einstellungen =======================
@Composable
private fun Field(v: String, label: String, hint: String = "", secret: Boolean = false, set: (String) -> Unit) =
    OutlinedTextField(v, set, Modifier.fillMaxWidth().padding(vertical = 4.dp), label = { Text(label) }, placeholder = { Text(hint, color = SOFT) }, singleLine = true,
        visualTransformation = if (secret) PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = if (secret) KeyboardType.Password else KeyboardType.Uri, autoCorrectEnabled = false))

@Composable
private fun Head(t: String, sub: String = "") {
    Text(t, fontSize = 17.sp, fontWeight = FontWeight.Bold, modifier = Modifier.padding(top = 20.dp, bottom = 2.dp))
    if (sub.isNotEmpty()) Text(sub, fontSize = 13.sp, color = SOFT, modifier = Modifier.padding(bottom = 4.dp))
}

@Composable
private fun Quality(label: String, v: String, set: (String) -> Unit) {
    Text(label, fontSize = 14.sp, modifier = Modifier.padding(top = 8.dp))
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        listOf("orig" to "Original", "320" to "320", "192" to "192", "128" to "128").forEach { (k, t) -> FilterChip(v == k, { set(k) }, { Text(t) }) }
    }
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
    var qh by remember { mutableStateOf(Prefs.qHome) }
    var qa by remember { mutableStateOf(Prefs.qAway) }
    var ql by remember { mutableStateOf(Prefs.qLoad) }
    var wifi by remember { mutableStateOf(Prefs.loadWifiOnly) }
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
                Conn.reset(); Cache.items.clear(); Deck.startPolling()
                if (msg.all { it.second } && first) done()
            }
        } catch (e: Exception) { msg = listOf(e.text() to false) }
        busy = false
    }

    Column(Modifier.fillMaxSize().background(BG).systemBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 8.dp)) {
            if (!first || Prefs.ready) IconButton(done) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, "Zurück") }
            else { Icon(Icons.Rounded.GraphicEq, null, tint = ACCENT); Spacer(Modifier.width(10.dp)) }
            Column {
                Text(if (first) "RiffBeat verbinden" else "Einstellungen", fontSize = 22.sp, lineHeight = 26.sp, fontWeight = FontWeight.Bold)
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
        msg.forEach { (t, ok) -> Text((if (ok) "✓ " else "⚠ ") + t, color = if (ok) Color(0xFF6FD08C) else RED, modifier = Modifier.padding(top = 4.dp)) }
        Button({ save() }, Modifier.fillMaxWidth().padding(top = 10.dp), enabled = !busy) { Text(if (busy) "Prüfe …" else "Speichern und verbinden") }

        Head("Klangqualität auf dem Handy", "Original ist meist FLAC, die Zahlen sind MP3 in kbit/s")
        Quality("Zu Hause", qh) { qh = it; Prefs.qHome = it }
        Quality("Unterwegs", qa) { qa = it; Prefs.qAway = it }
        Quality("Beim Herunterladen", ql) { ql = it; Prefs.qLoad = it }
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 6.dp)) {
            Text("Nur im WLAN herunterladen", Modifier.weight(1f))
            Switch(wifi, { wifi = it; Prefs.loadWifiOnly = it; Offline.resume() })
        }
        Head("Android Auto", "RiffBeat kommt nicht aus dem Play Store, deshalb einmal freischalten: Android-Auto-Einstellungen öffnen, ganz unten 10-mal auf „Version“ tippen, dann oben rechts ⋮ → Entwicklereinstellungen → „Unbekannte Quellen“ einschalten.")
        Head("RiffBeat by RiffOS", "Version ${BuildConfig.VERSION_NAME} (Beta)")
        Updater.status?.let { Text(it, color = SOFT, fontSize = 14.sp) }
        val rel = Updater.available
        OutlinedButton({ scope.launch { if (rel != null) Updater.install(ctx, rel) else Updater.check(true) } }, Modifier.padding(top = 4.dp, bottom = 24.dp)) {
            Text(if (rel != null) "Version ${rel.version} installieren" else "Nach Update suchen")
        }
    }
}
