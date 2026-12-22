package de.pagurus.tv

import android.content.ComponentName
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.blur
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.session.MediaController
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import androidx.media3.session.SessionToken
import androidx.tv.material3.*
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executor

/*
 * Musik auf dem Fernseher selbst: Die App spielt Navidrome-Titel (Originaldatei, z. B. FLAC) und Radio mit ExoPlayer
 * ab, die Cloud liefert nur Listen und Adressen (/api/musik/tv/…, ab Cloud 1.118.0). Der Player laeuft in einem
 * Media-Dienst weiter, auch wenn die App im Hintergrund ist; Play/Pause der Fernbedienung wirkt ueber die MediaSession.
 */

// ======================= Dienst =======================
class MusikService : MediaSessionService() {
    private var session: MediaSession? = null

    override fun onCreate() {
        super.onCreate()
        val player = ExoPlayer.Builder(this)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true)
            .setHandleAudioBecomingNoisy(true)
            .build()
        session = MediaSession.Builder(this, player).build()
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaSession? = session

    override fun onTaskRemoved(rootIntent: android.content.Intent?) {
        val p = session?.player
        if (p == null || !p.playWhenReady || p.mediaItemCount == 0) stopSelf()
    }

    override fun onDestroy() {
        session?.run { player.release(); release() }
        session = null
        super.onDestroy()
    }
}

// ======================= Steuerung (aus der Oberflaeche) =======================
object Musik {
    var ctl by mutableStateOf<MediaController?>(null)
    var playing by mutableStateOf(false)
    var title by mutableStateOf("")
    var artist by mutableStateOf("")
    var album by mutableStateOf("")
    var img by mutableStateOf("")
    var radio by mutableStateOf(false)
    var index by mutableStateOf(0)
    var count by mutableStateOf(0)
    var error by mutableStateOf<String?>(null)
    /** die naechsten Titel der Warteschlange (Titel, Kuenstler) */
    var upcoming by mutableStateOf<List<Pair<String, String>>>(emptyList())
    private var connecting = false

    private val main = Executor { Handler(Looper.getMainLooper()).post(it) }

    fun connect(ctx: Context) {
        if (ctl != null || connecting) return
        connecting = true
        val app = ctx.applicationContext
        val f = MediaController.Builder(app, SessionToken(app, ComponentName(app, MusikService::class.java))).buildAsync()
        f.addListener({
            connecting = false
            val c = runCatching { f.get() }.getOrNull() ?: return@addListener
            c.addListener(object : Player.Listener {
                override fun onEvents(player: Player, events: Player.Events) = sync()
                override fun onPlayerError(e: androidx.media3.common.PlaybackException) {
                    error = "Wiedergabe: " + (e.errorCodeName.removePrefix("ERROR_CODE_"))
                }
            })
            ctl = c
            sync()
        }, main)
    }

    fun sync() {
        val c = ctl ?: return
        playing = c.isPlaying || (c.playWhenReady && c.playbackState == Player.STATE_BUFFERING)
        val m = c.mediaMetadata
        title = m.title?.toString() ?: ""
        artist = m.artist?.toString() ?: ""
        album = m.albumTitle?.toString() ?: ""
        img = m.artworkUri?.toString() ?: ""
        radio = m.extras?.getBoolean("radio") == true
        index = c.currentMediaItemIndex
        count = c.mediaItemCount
        upcoming = (index + 1 until minOf(count, index + 7)).map { i ->
            val md = c.getMediaItemAt(i).mediaMetadata
            (md.title?.toString() ?: "") to (md.artist?.toString() ?: "")
        }
        if (c.isPlaying) error = null
    }

    fun play(tracks: JSONObject) {
        val c = ctl ?: run { error = "Player startet noch – gleich nochmal"; return }
        val arr = tracks.optJSONArray("items") ?: return
        val items = (0 until arr.length()).map { i ->
            val t = arr.getJSONObject(i)
            val md = MediaMetadata.Builder()
                .setTitle(t.optString("t")).setArtist(t.optString("a")).setAlbumTitle(t.optString("al"))
                .setExtras(android.os.Bundle().apply { putBoolean("radio", t.optBoolean("radio")) })
            t.optString("img").takeIf { it.isNotEmpty() }?.let { md.setArtworkUri(Uri.parse(it)) }
            MediaItem.Builder().setUri(t.optString("u")).setMediaId(t.optString("id", "$i")).setMediaMetadata(md.build()).build()
        }
        if (items.isEmpty()) { error = "Keine Titel"; return }
        error = null
        c.setMediaItems(items, tracks.optInt("i", 0).coerceIn(0, items.size - 1), 0L)
        c.repeatMode = Player.REPEAT_MODE_OFF
        c.prepare()
        c.play()
    }

    fun toggle() { ctl?.let { if (it.isPlaying) it.pause() else { if (it.playbackState == Player.STATE_IDLE) it.prepare(); it.play() } } }
    fun next() { ctl?.let { if (it.hasNextMediaItem()) it.seekToNextMediaItem() } }
    fun prev() { ctl?.let { if (it.currentPosition > 5000 || !it.hasPreviousMediaItem()) it.seekTo(0) else it.seekToPreviousMediaItem() } }
    fun stop() { ctl?.let { it.stop(); it.clearMediaItems() } }
    fun seekBy(ms: Long) { ctl?.let { if (!radio && it.duration > 0) it.seekTo((it.currentPosition + ms).coerceIn(0, it.duration - 1000)) } }
}

// ======================= Bilder (Cover, Senderlogos) =======================
private val imgCache = object : LinkedHashMap<String, Bitmap>(64, 0.75f, true) {
    override fun removeEldestEntry(e: MutableMap.MutableEntry<String, Bitmap>?) = size > 60
}

private suspend fun loadBitmap(url: String, token: String?): Bitmap? = withContext(Dispatchers.IO) {
    synchronized(imgCache) { imgCache[url] }?.let { return@withContext it }
    runCatching {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 5000; c.readTimeout = 10000
        if (!token.isNullOrEmpty() && url.contains("/api/")) c.setRequestProperty("Authorization", "Bearer $token")
        c.instanceFollowRedirects = true
        val b = c.inputStream.use { BitmapFactory.decodeStream(it) }
        c.disconnect()
        b?.also { synchronized(imgCache) { imgCache[url] = it } }
    }.getOrNull()
}

@Composable
private fun NetImage(url: String, token: String?, size: androidx.compose.ui.unit.Dp, icon: ImageVector, radius: Int = 10) {
    val bmp by produceState<Bitmap?>(null, url) { value = if (url.isEmpty()) null else loadBitmap(url, token) }
    Box(Modifier.size(size).clip(RoundedCornerShape(radius.dp)).background(ICON_BG), contentAlignment = Alignment.Center) {
        val b = bmp
        if (b != null) Image(b.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        else Icon(icon, null, tint = ICON_FG, modifier = Modifier.size(size * 0.45f))
    }
}

// ======================= Oberflaeche =======================
private data class Lvl(val k: String, val id: String = "", val q: String = "", val title: String = "")

private fun kindIcon(k: String): ImageVector = when (k) {
    "radio", "radiolist" -> Icons.Rounded.Radio
    "random", "shuffle" -> Icons.Rounded.Shuffle
    "albums", "album" -> Icons.Rounded.Album
    "artists", "artist" -> Icons.Rounded.Person
    "search" -> Icons.Rounded.Search
    "track", "song" -> Icons.Rounded.MusicNote
    else -> Icons.Rounded.LibraryMusic
}

@Composable
fun MusikScreen(prefs: Prefs, m: TvModel, first: FocusRequester) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) { Musik.connect(ctx) }
    // Position laufend fuer den Balken
    var pos by remember { mutableStateOf(0L) }
    var dur by remember { mutableStateOf(0L) }
    LaunchedEffect(Unit) {
        while (true) {
            Musik.ctl?.let { pos = it.currentPosition; dur = it.duration.coerceAtLeast(0) }
            delay(500)
        }
    }

    // Start: Bibliothek + Radio als zwei Einstiege
    var stack by remember { mutableStateOf(listOf(Lvl("home", title = "Musik"))) }
    var items by remember { mutableStateOf<List<JSONObject>>(emptyList()) }
    var loading by remember { mutableStateOf(false) }
    var msg by remember { mutableStateOf<String?>(null) }
    var searching by remember { mutableStateOf(false) }
    var total by remember { mutableStateOf(0) }
    val cur = stack.last()
    val listState = rememberLazyListState()
    /** Eintrag, der den Fokus bekommt (Start, Ruecksprung in eine Liste, Buchstabensprung) */
    var target by remember { mutableStateOf(0) }
    // Schon geladene Listen und die zuletzt gewaehlte Stelle, damit „Zurück“ dort weitermacht
    val cache = remember { mutableMapOf<Lvl, List<JSONObject>>() }
    val posOf = remember { mutableMapOf<Lvl, Int>() }

    suspend fun focusItem(i: Int) {
        target = i.coerceIn(0, maxOf(0, items.size - 1))
        listState.scrollToItem(target)
        delay(80)
        runCatching { first.requestFocus() }
    }

    // Liste holen: erste Seite sofort zeigen, die uebrigen Seiten im Hintergrund anhaengen (Kuenstler/Alben A–Z)
    LaunchedEffect(cur) {
        msg = null
        loading = false
        if (cur.k == "home") {
            cache.clear()
            total = 2
            items = listOf(
                JSONObject().put("id", "lib").put("t", "Bibliothek").put("s", "Navidrome: Alben, Künstler, Listen").put("k", "lib"),
                JSONObject().put("id", "radio").put("t", "Radio").put("s", "Sender der Cloud").put("k", "radiolist"),
            )
            focusItem(posOf[cur] ?: 0)
            return@LaunchedEffect
        }
        var list = cache[cur] ?: emptyList()
        if (list.isNotEmpty()) { items = list; total = list.size; focusItem(posOf[cur] ?: 0) }
        loading = true
        var shown = list.isNotEmpty()
        var tries = 0
        while (true) {
            try {
                val r = m.api().musikList(cur.k, cur.id, cur.q, list.size)
                val a = r.optJSONArray("items")
                val add = if (a == null) emptyList() else (0 until a.length()).map { a.getJSONObject(it) }
                tries = 0
                list = list + add
                cache[cur] = list
                items = list
                total = r.optInt("total", list.size)
                if (!shown) {
                    shown = true
                    r.optString("msg").takeIf { it.isNotEmpty() }?.let { msg = it }
                    if (list.isEmpty() && msg == null) msg = "Nichts gefunden"
                    focusItem(0)
                }
                if (add.isEmpty() || list.size >= total || list.size >= 10_000) break
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e                                         // andere Liste geoeffnet
            } catch (e: Exception) {
                if (shown && ++tries < 4) { delay(1500); continue }
                if (!shown) items = emptyList()
                msg = "Fehler: " + (e.message ?: e.javaClass.simpleName)
                break
            }
        }
        loading = false
    }

    // Buchstabenleiste fuer die alphabetischen Listen: Buchstabe -> erster Eintrag
    val letters = remember(items, cur) {
        if (cur.k == "artists" || (cur.k == "albums" && cur.id == "alphabeticalByName")) letterIndex(items) else emptyList()
    }

    fun open(l: Lvl) { stack = stack + l }
    fun playSel(k: String, id: String) = scope.launch {
        try {
            Musik.play(m.api().musikTracks(k, id))
        } catch (e: Exception) {
            Musik.error = "Fehler: " + (e.message ?: e.javaClass.simpleName)
        }
    }
    fun tap(i: Int, it: JSONObject) {
        posOf[cur] = i
        val id = it.optString("id"); val k = it.optString("k"); val t = it.optString("t")
        when (k) {
            "lib" -> open(Lvl("lib", title = "Bibliothek"))
            "radiolist" -> open(Lvl("radio", title = "Radio"))
            "radio" -> playSel("radio", id)
            "random" -> playSel("random", "")
            "albums" -> open(Lvl("albums", id, title = t))
            "artists" -> open(Lvl("artists", title = t))
            "search" -> searching = true
            "artist" -> if (id.startsWith("shuffle:")) playSel("artist", id.removePrefix("shuffle:")) else open(Lvl("artist", id, title = t))
            "album" -> open(Lvl("album", id, title = t))
            "shuffle" -> playSel("shuffle", id)
            "track" -> playSel("track", id)
            "song" -> playSel("song", id)
        }
    }
    BackHandler(enabled = stack.size > 1 || searching) {
        if (searching) searching = false else stack = stack.dropLast(1)
    }

    Row(Modifier.fillMaxSize()) {
        // ---------- links: was laeuft (Cover neben dem Titel, Tasten darunter in voller Breite) ----------
        Column(Modifier.weight(1.3f).fillMaxHeight().padding(end = 32.dp)) {
            // etwas nach unten gerueckt; mit „Als Naechstes“ weniger, damit alles Platz hat
            Spacer(Modifier.height(if (Musik.upcoming.isEmpty()) 44.dp else 12.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                NetImage(Musik.img, prefs.token, if (Musik.upcoming.isEmpty()) 250.dp else 190.dp, if (Musik.radio) Icons.Rounded.Radio else Icons.Rounded.MusicNote, 16)
                Spacer(Modifier.width(24.dp))
                Column(Modifier.weight(1f)) {
                    Text(Musik.title.ifEmpty { "Nichts ausgewählt" }, fontSize = 28.sp, fontWeight = FontWeight.Bold, color = TXT,
                        maxLines = 3, overflow = TextOverflow.Ellipsis, lineHeight = 33.sp)
                    Spacer(Modifier.height(4.dp))
                    if (Musik.artist.isNotEmpty()) Text(Musik.artist, fontSize = 21.sp, color = TXT, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    if (Musik.album.isNotEmpty() && !Musik.radio)
                        Text(Musik.album, fontSize = 17.sp, color = DIM, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    if (Musik.count > 1) { Spacer(Modifier.height(6.dp)); Text("Titel ${Musik.index + 1} von ${Musik.count}", fontSize = 15.sp, color = ACCENT, maxLines = 1) }
                }
            }
            Spacer(Modifier.height(16.dp))
            if (!Musik.radio && dur > 0) {
                Box(Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(3.dp)).background(Color(0xFF2E3A42))) {
                    Box(Modifier.fillMaxWidth((pos.toFloat() / dur).coerceIn(0f, 1f)).fillMaxHeight().background(ACCENT))
                }
                Spacer(Modifier.height(4.dp))
                Row(Modifier.fillMaxWidth()) {
                    Text(fmt(pos), fontSize = 14.sp, color = DIM); Spacer(Modifier.weight(1f)); Text(fmt(dur), fontSize = 14.sp, color = DIM)
                }
            } else if (Musik.radio && Musik.playing) {
                Text("● Live", fontSize = 14.sp, color = RED)
            }
            Spacer(Modifier.height(12.dp))
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Btn("", icon = Icons.Rounded.SkipPrevious, enabled = !Musik.radio && Musik.count > 0) { Musik.prev() }
                Btn("", icon = Icons.Rounded.FastRewind, enabled = !Musik.radio && dur > 0) { Musik.seekBy(-15_000) }
                Btn(if (Musik.playing) "Pause" else "Play", icon = if (Musik.playing) Icons.Rounded.Pause else Icons.Rounded.PlayArrow,
                    primary = true, enabled = Musik.count > 0) { Musik.toggle() }
                Btn("", icon = Icons.Rounded.FastForward, enabled = !Musik.radio && dur > 0) { Musik.seekBy(30_000) }
                Btn("", icon = Icons.Rounded.SkipNext, enabled = !Musik.radio && Musik.index + 1 < Musik.count) { Musik.next() }
                Btn("", icon = Icons.Rounded.Stop, enabled = Musik.count > 0) { Musik.stop() }
            }
            Musik.error?.let { Spacer(Modifier.height(10.dp)); Text("⚠ $it", color = RED, fontSize = 14.sp, maxLines = 2) }
            // Als Naechstes: die folgenden Titel der Warteschlange
            if (Musik.upcoming.isNotEmpty()) {
                Spacer(Modifier.height(18.dp))
                Text("Als Nächstes", fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = DIM)
                Spacer(Modifier.height(6.dp))
                Column {
                    Musik.upcoming.take(3).forEachIndexed { i, (t, a) ->
                        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 3.dp)) {
                            Text("${Musik.index + i + 2}", fontSize = 14.sp, color = DIM, modifier = Modifier.width(34.dp))
                            Text(t, fontSize = 16.sp, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                            if (a.isNotEmpty()) Text("  ·  $a", fontSize = 14.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
            }
            Spacer(Modifier.weight(1f))
            if (Musik.upcoming.isEmpty()) Text("Lautstärke: mit der Fernbedienung", fontSize = 12.sp, color = DIM)
        }

        // ---------- rechts: Auswahl ----------
        Column(Modifier.weight(1f).fillMaxHeight()) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (stack.size > 1) {
                    Btn("Zurück", icon = Icons.Rounded.ArrowBack) { stack = stack.dropLast(1) }
                    Spacer(Modifier.width(14.dp))
                }
                Text(cur.title, fontSize = 22.sp, fontWeight = FontWeight.Bold, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (loading) { Spacer(Modifier.width(12.dp)); Text(if (items.size in 1 until total) "lädt … ${items.size}" else "lädt …", color = DIM, fontSize = 15.sp) }
            }
            Spacer(Modifier.height(10.dp))
            if (searching) {
                SearchBox { q -> searching = false; if (q.length >= 2) open(Lvl("search", q = q, title = "Suche „$q“")) }
                Spacer(Modifier.height(10.dp))
            }
            msg?.let { Text(it, color = if (it.startsWith("Fehler")) RED else DIM, fontSize = 16.sp); Spacer(Modifier.height(8.dp)) }
            Row(Modifier.fillMaxSize()) {
            LazyColumn(state = listState, modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp), contentPadding = PaddingValues(bottom = 32.dp)) {
                itemsIndexed(items, key = { i, it -> "$i:" + it.optString("id") }) { i, it ->
                    val c = it.optString("c")
                    val k = it.optString("k")
                    Surface(
                        onClick = { tap(i, it) },
                        modifier = Modifier.fillMaxWidth().let { mm -> if (i == target) mm.focusRequester(first) else mm },
                        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(10.dp)),
                        colors = ClickableSurfaceDefaults.colors(containerColor = CARD.copy(alpha = 0.72f), focusedContainerColor = CARD_F.copy(alpha = 0.92f),
                            contentColor = TXT, focusedContentColor = TXT),
                        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.01f),
                        border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(2.dp, ACCENT))),
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(horizontal = 12.dp, vertical = 7.dp)) {
                            if (c.isNotEmpty()) NetImage(coverUrl(prefs, c), prefs.token, 48.dp, kindIcon(k), 6)
                            else Box(Modifier.size(48.dp).clip(RoundedCornerShape(6.dp)).background(ICON_BG), contentAlignment = Alignment.Center) {
                                Icon(kindIcon(k), null, tint = ICON_FG, modifier = Modifier.size(24.dp))
                            }
                            Spacer(Modifier.width(14.dp))
                            Column(Modifier.weight(1f)) {
                                Text(it.optString("t"), fontSize = 18.sp, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                it.optString("s").takeIf { s -> s.isNotEmpty() }?.let { s ->
                                    Text(s, fontSize = 14.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                            }
                            if (k in setOf("track", "song", "radio", "random", "shuffle")) Icon(Icons.Rounded.PlayArrow, null, tint = DIM)
                            else Icon(Icons.Rounded.ChevronRight, null, tint = DIM)
                        }
                    }
                }
            }
            if (letters.size > 1) {
                Spacer(Modifier.width(8.dp))
                LazyColumn(Modifier.width(44.dp), verticalArrangement = Arrangement.spacedBy(3.dp), contentPadding = PaddingValues(bottom = 32.dp)) {
                    itemsIndexed(letters, key = { _, l -> l.first }) { _, (ch, at) ->
                        Surface(
                            onClick = { scope.launch { focusItem(at) } },
                            modifier = Modifier.fillMaxWidth(),
                            shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(8.dp)),
                            colors = ClickableSurfaceDefaults.colors(containerColor = CARD.copy(alpha = 0.5f), focusedContainerColor = ACCENT,
                                contentColor = TXT, focusedContentColor = TXT),
                            scale = ClickableSurfaceDefaults.scale(focusedScale = 1.05f),
                        ) {
                            Box(Modifier.fillMaxWidth().padding(vertical = 5.dp), contentAlignment = Alignment.Center) {
                                Text(ch, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                            }
                        }
                    }
                }
            }
            }
        }
    }
}

private val ARTIKEL = Regex("^(the|el|la|los|las|le|les|os|as|o|a)\\s+")      // wie Navidrome (IgnoredArticles)

private fun letterOf(t: String): String {
    val k = java.text.Normalizer.normalize(t.lowercase(), java.text.Normalizer.Form.NFD)
        .dropWhile { !it.isLetterOrDigit() }.replace(ARTIKEL, "")
    val c = k.firstOrNull()?.uppercaseChar() ?: '#'
    return if (c in 'A'..'Z') c.toString() else "#"
}

/** Erster Eintrag je Buchstabe; einzelne falsch einsortierte Eintraege zaehlen nicht (Nachbar muss passen). */
private fun letterIndex(items: List<JSONObject>): List<Pair<String, Int>> {
    val l = items.map { letterOf(it.optString("t")) }
    return l.distinct().sorted().map { ch ->
        val i = l.indices.firstOrNull { l[it] == ch && l.getOrNull(it + 1) == ch } ?: l.indexOf(ch)
        ch to i
    }
}

/** Hintergrund: Cover des laufenden Titels gross, unscharf und abgedunkelt; ohne Cover ein ruhiger Verlauf. */
@Composable
private fun RiffBackground(prefs: Prefs) {
    val url = Musik.img
    val bmp by produceState<Bitmap?>(null, url) { value = if (url.isEmpty()) null else loadBitmap(url, prefs.token) }
    Box(Modifier.fillMaxSize().background(
        androidx.compose.ui.graphics.Brush.linearGradient(listOf(Color(0xFF0D2A4A), Color(0xFF162447), Color(0xFF3A1C5C)))
    )) {
        // Lichtflecken (RiffOS-Blau oben links, Violett unten rechts, Tuerkis Mitte unten)
        Box(Modifier.fillMaxSize().background(androidx.compose.ui.graphics.Brush.radialGradient(
            listOf(Color(0x662F9BE0), Color(0x002F9BE0)), center = androidx.compose.ui.geometry.Offset(250f, 120f), radius = 900f)))
        Box(Modifier.fillMaxSize().background(androidx.compose.ui.graphics.Brush.radialGradient(
            listOf(Color(0x66B04BD8), Color(0x00B04BD8)), center = androidx.compose.ui.geometry.Offset(1750f, 950f), radius = 1000f)))
        Box(Modifier.fillMaxSize().background(androidx.compose.ui.graphics.Brush.radialGradient(
            listOf(Color(0x3326C6B0), Color(0x0026C6B0)), center = androidx.compose.ui.geometry.Offset(950f, 1150f), radius = 800f)))
        androidx.compose.animation.Crossfade(bmp, animationSpec = androidx.compose.animation.core.tween(900), label = "bg") { b ->
            if (b != null) Image(b.asImageBitmap(), null, contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize().graphicsLayer { scaleX = 1.25f; scaleY = 1.25f; alpha = 0.8f }
                    .blur(60.dp, androidx.compose.ui.draw.BlurredEdgeTreatment.Rectangle))
        }
        // Nur ueber einem Cover abdunkeln (Lesbarkeit) – der eigene Verlauf ist dunkel genug
        if (bmp != null) Box(Modifier.fillMaxSize().background(androidx.compose.ui.graphics.Brush.horizontalGradient(
            listOf(Color(0xB30A0F16), Color(0x800A0F16), Color(0xA60A0F16)))))
        Waves(Musik.playing)
    }
}

/** Klangwellen im unteren Drittel; bewegen sich, solange Musik laeuft. */
@Composable
private fun Waves(playing: Boolean) {
    var t by remember { mutableStateOf(0f) }
    LaunchedEffect(playing) {
        if (!playing) return@LaunchedEffect
        var last = withFrameNanos { it }
        while (true) withFrameNanos { n ->
            if (n - last > 30_000_000L) { t += (n - last) / 1e9f; last = n }      // rund 30 Bilder/s genuegen
        }
    }
    val path = remember { androidx.compose.ui.graphics.Path() }
    androidx.compose.foundation.Canvas(Modifier.fillMaxSize()) {
        val layers = listOf(
            Triple(Color(0xFF2F9BE0), 0.74f, 1.0f), Triple(Color(0xFFB04BD8), 0.80f, -0.7f), Triple(Color(0xFF26C6B0), 0.87f, 0.5f))
        layers.forEachIndexed { l, (c, y0, speed) ->
            path.reset()
            val amp = size.height * (0.055f - l * 0.010f)
            val steps = 64
            path.moveTo(0f, size.height)
            for (i in 0..steps) {
                val x = i / steps.toFloat()
                val y = size.height * y0 +
                    amp * kotlin.math.sin(x * (5.0f + l * 1.7f) + t * speed + l * 1.3f) +
                    amp * 0.45f * kotlin.math.sin(x * (11.0f + l * 2.3f) - t * speed * 1.4f)
                path.lineTo(x * size.width, y)
            }
            path.lineTo(size.width, size.height)
            path.close()
            drawPath(path, androidx.compose.ui.graphics.Brush.verticalGradient(
                listOf(c.copy(alpha = 0.38f), c.copy(alpha = 0.05f)), startY = size.height * (y0 - 0.06f), endY = size.height))
        }
    }
}

/** RiffBeat: eigene App nur fuer Musik (Flavor riffbeat). */
@Composable
fun RiffBeatScreen(prefs: Prefs, m: TvModel, onSettings: () -> Unit) {
    val first = remember { FocusRequester() }
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) { while (true) { now = System.currentTimeMillis(); delay(1000) } }
    LaunchedEffect(Unit) { delay(400); runCatching { first.requestFocus() } }
    Box(Modifier.fillMaxSize()) {
    RiffBackground(prefs)
    Column(Modifier.fillMaxSize().padding(horizontal = 40.dp, vertical = 20.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.GraphicEq, null, tint = ACCENT, modifier = Modifier.size(30.dp))
            Spacer(Modifier.width(10.dp))
            Column {
                Text("RiffBeat", fontSize = 26.sp, fontWeight = FontWeight.Bold, color = TXT, maxLines = 1)
                Text("RiffOS", fontSize = 11.sp, fontWeight = FontWeight.SemiBold, color = ACCENT)
            }
            Spacer(Modifier.weight(1f))
            Updater.available?.let { u ->
                Btn("Update ${u.version}", icon = Icons.Rounded.SystemUpdate, primary = true, onClick = onSettings)
                Spacer(Modifier.width(10.dp))
            }
            Text(java.text.SimpleDateFormat("HH:mm", java.util.Locale.GERMANY).format(java.util.Date(now)), fontSize = 26.sp, color = TXT)
            Spacer(Modifier.width(14.dp))
            Btn("", icon = Icons.Rounded.Settings, onClick = onSettings)
        }
        Spacer(Modifier.height(14.dp))
        Box(Modifier.weight(1f).fillMaxWidth()) { MusikScreen(prefs, m, first) }
    }
    }
}

@Composable
private fun SearchBox(onDone: (String) -> Unit) {
    var q by remember { mutableStateOf("") }
    val fr = remember { FocusRequester() }
    var focused by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { delay(80); runCatching { fr.requestFocus() } }
    Row(verticalAlignment = Alignment.CenterVertically) {
        BasicTextField(q, { q = it }, singleLine = true,
            textStyle = TextStyle(color = TXT, fontSize = 20.sp), cursorBrush = SolidColor(ACCENT),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { onDone(q.trim()) }),
            modifier = Modifier.weight(1f).focusRequester(fr).onFocusChanged { focused = it.isFocused }
                .background(CARD, RoundedCornerShape(10.dp))
                .let { if (focused) it.background(CARD_F, RoundedCornerShape(10.dp)) else it }
                .padding(horizontal = 16.dp, vertical = 12.dp))
        Spacer(Modifier.width(12.dp))
        Btn("Suchen", icon = Icons.Rounded.Search, primary = true) { onDone(q.trim()) }
    }
}

private fun coverUrl(prefs: Prefs, key: String): String {
    val b = prefs.url.trim().trimEnd('/').let { if (it.startsWith("http")) it else "http://$it" }
    return "$b/api/musik/tv/cover.jpg?s=120&k=" + java.net.URLEncoder.encode(key, "UTF-8")
}

private fun fmt(ms: Long): String {
    val s = ms / 1000
    return if (s >= 3600) "%d:%02d:%02d".format(s / 3600, s % 3600 / 60, s % 60) else "%d:%02d".format(s / 60, s % 60)
}
