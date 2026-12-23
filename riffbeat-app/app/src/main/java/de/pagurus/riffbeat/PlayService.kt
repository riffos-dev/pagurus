// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
@file:androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)

package de.pagurus.riffbeat

import android.app.PendingIntent
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.SystemClock
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.Metadata
import androidx.media3.common.Player
import androidx.media3.database.StandaloneDatabaseProvider
import androidx.media3.datasource.DataSource
import androidx.media3.datasource.DataSpec
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.datasource.HttpDataSource
import androidx.media3.datasource.TransferListener
import androidx.media3.datasource.cache.CacheDataSource
import androidx.media3.datasource.cache.LeastRecentlyUsedCacheEvictor
import androidx.media3.datasource.cache.SimpleCache
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy
import androidx.media3.exoplayer.upstream.LoadErrorHandlingPolicy
import androidx.media3.extractor.DefaultExtractorsFactory
import androidx.media3.extractor.metadata.icy.IcyInfo
import androidx.media3.extractor.metadata.id3.TextInformationFrame
import androidx.media3.extractor.mp3.Mp3Extractor
import androidx.media3.session.CommandButton
import androidx.media3.session.LibraryResult
import androidx.media3.session.MediaConstants
import androidx.media3.session.MediaLibraryService
import androidx.media3.session.MediaSession
import androidx.media3.session.SessionCommand
import androidx.media3.session.SessionResult
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.guava.future
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException

/*
 * Player auf dem Handy. Oberflaeche und Android Auto benutzen denselben Weg: sie schicken einen Eintrag „p|<art>|<id>“,
 * der Dienst macht daraus die Warteschlange. Titel haben die Adresse riffbeat://s/<ID>; welche echte Adresse
 * dahintersteckt (Datei, zu Hause, unterwegs), entscheidet sich erst beim Laden. So ueberlebt die Warteschlange den
 * Wechsel vom WLAN ins Mobilfunknetz.
 */

private const val SHUFFLE = "de.pagurus.riffbeat.SHUFFLE"

class PlayService : MediaLibraryService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var session: MediaLibrarySession? = null
    private lateinit var player: Player
    private val last get() = File(filesDir, "zuletzt.json")

    override fun onCreate() {
        super.onCreate()
        val extractors = DefaultExtractorsFactory().setMp3ExtractorFlags(Mp3Extractor.FLAG_ENABLE_CONSTANT_BITRATE_SEEKING)
        val exo = ExoPlayer.Builder(this)
            .setMediaSourceFactory(DefaultMediaSourceFactory(this, extractors).setDataSourceFactory(RouteSource.Factory(this))
                .setLoadErrorHandlingPolicy(Patience))
            // weit vorausladen: Tunnel und Funkloecher ueberbruecken
            .setLoadControl(DefaultLoadControl.Builder().setBufferDurationsMs(60_000, 600_000, 1500, 3000).setTargetBufferBytes(48 * 1024 * 1024).build())
            .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true)
            .setHandleAudioBecomingNoisy(true)
            .setWakeMode(C.WAKE_MODE_NETWORK)
            .build()
        exo.addListener(Watcher(exo))
        player = KnownLength(exo)
        session = MediaLibrarySession.Builder(this, player, Tree())
            .setSessionActivity(PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            .setCustomLayout(ImmutableList.of(shuffleButton(false)))
            .build()
        scope.launch { while (true) { delay(20_000); if (player.isPlaying) remember() } }
        scope.launch(Dispatchers.IO) { Covers.trim() }
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo) = session

    override fun onTaskRemoved(rootIntent: Intent?) {
        if (!player.playWhenReady || player.mediaItemCount == 0 || player.playbackState == Player.STATE_ENDED) stopSelf()
    }

    override fun onDestroy() {
        remember()
        scope.cancel()
        session?.run { release(); this@PlayService.player.release() }
        session = null
        super.onDestroy()
    }

    private fun shuffleButton(on: Boolean) = CommandButton.Builder()
        .setDisplayName(if (on) "Zufall aus" else "Zufall an").setIconResId(R.drawable.ic_shuffle)
        .setSessionCommand(SessionCommand(SHUFFLE, Bundle.EMPTY)).build()

    /** Warteschlange und Stelle merken, damit „Fortsetzen“ (Auto, Kopfhoerer) nach einem Neustart weitergeht. */
    private fun remember() {
        if (player.mediaItemCount == 0) return
        val items = JSONArray()
        for (i in 0 until player.mediaItemCount) player.getMediaItemAt(i).mediaMetadata.extras?.getString("j")?.let { items.put(JSONObject(it)) }
        val o = JSONObject().put("items", items).put("i", player.currentMediaItemIndex).put("pos", player.currentPosition)
        runCatching { last.writeText(o.toString()) }
    }

    private inner class Watcher(private val exo: ExoPlayer) : Player.Listener {
        private var a = ""
        private var t = ""

        override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
            if (reason != Player.MEDIA_ITEM_TRANSITION_REASON_PLAYLIST_CHANGED) { a = ""; t = "" }
            remember()
        }
        override fun onIsPlayingChanged(isPlaying: Boolean) { if (!isPlaying) remember() }
        override fun onShuffleModeEnabledChanged(on: Boolean) { session?.setCustomLayout(ImmutableList.of(shuffleButton(on))) }

        /** Radio: laufender Song aus dem Stream (ICY bei MP3/AAC, ID3 bei HLS) als Interpretenzeile unter dem Sender. */
        override fun onMetadata(metadata: Metadata) {
            val cur = exo.currentMediaItem ?: return
            if (cur.mediaMetadata.extras?.getBoolean("radio") != true) return
            var song: String? = null
            for (i in 0 until metadata.length()) when (val e = metadata.get(i)) {
                is IcyInfo -> song = e.title?.trim()?.trim('-')?.trim()
                is TextInformationFrame -> {
                    val v = e.values.firstOrNull()?.trim() ?: ""
                    if (e.id == "TPE1") a = v
                    if (e.id == "TIT2") t = v
                    if (e.id == "TPE1" || e.id == "TIT2") song = listOf(a, t).filter { it.isNotEmpty() }.joinToString(" - ")
                }
            }
            if (song == null || song == cur.mediaMetadata.artist?.toString()) return
            exo.replaceMediaItem(exo.currentMediaItemIndex, cur.buildUpon().setMediaMetadata(cur.mediaMetadata.buildUpon().setArtist(song).build()).build())
        }
    }

    // ======================= Bibliothek (Android Auto) und Startbefehle =======================
    private inner class Tree : MediaLibrarySession.Callback {
        private val found = HashMap<String, List<MediaItem>>()

        override fun onConnect(session: MediaSession, controller: MediaSession.ControllerInfo): MediaSession.ConnectionResult {
            val d = super.onConnect(session, controller)
            return MediaSession.ConnectionResult.AcceptedResultBuilder(session)
                .setAvailableSessionCommands(d.availableSessionCommands.buildUpon().add(SessionCommand(SHUFFLE, Bundle.EMPTY)).build())
                .setAvailablePlayerCommands(d.availablePlayerCommands).build()
        }

        override fun onCustomCommand(session: MediaSession, controller: MediaSession.ControllerInfo, customCommand: SessionCommand, args: Bundle): ListenableFuture<SessionResult> {
            if (customCommand.customAction != SHUFFLE) return Futures.immediateFuture(SessionResult(SessionResult.RESULT_ERROR_NOT_SUPPORTED))
            player.shuffleModeEnabled = !player.shuffleModeEnabled
            return Futures.immediateFuture(SessionResult(SessionResult.RESULT_SUCCESS))
        }

        override fun onGetLibraryRoot(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, params: LibraryParams?): ListenableFuture<LibraryResult<MediaItem>> {
            val x = Bundle().apply {
                putInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_BROWSABLE, MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM)
                putInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_PLAYABLE, MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM)
                putBoolean("android.media.browse.SEARCH_SUPPORTED", true)
            }
            return Futures.immediateFuture(LibraryResult.ofItem(folder("root", "RiffBeat"), LibraryParams.Builder().setExtras(x).build()))
        }

        override fun onGetItem(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, mediaId: String): ListenableFuture<LibraryResult<MediaItem>> =
            Futures.immediateFuture(LibraryResult.ofItem(if (mediaId.startsWith("p|")) playable(mediaId, "", "", "") else folder(mediaId, ""), null))

        override fun onGetChildren(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, parentId: String, page: Int, pageSize: Int, params: LibraryParams?): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> =
            scope.future {
                val l = try { children(parentId) } catch (e: Exception) { listOf(folder("leer", e.text())) }
                LibraryResult.ofItemList(cut(l, page, pageSize), params)
            }

        override fun onSearch(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, query: String, params: LibraryParams?): ListenableFuture<LibraryResult<Void>> {
            scope.launch {
                val l = try { entries(Api.list("search", text = query).items()) } catch (e: Exception) { emptyList() }
                found[query] = l
                session.notifySearchResultChanged(browser, query, l.size, params)
            }
            return Futures.immediateFuture(LibraryResult.ofVoid())
        }

        override fun onGetSearchResult(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, query: String, page: Int, pageSize: Int, params: LibraryParams?): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> =
            scope.future {
                val l = found[query] ?: try { entries(Api.list("search", text = query).items()) } catch (e: Exception) { emptyList() }
                LibraryResult.ofItemList(cut(l, page, pageSize), params)
            }

        override fun onSetMediaItems(mediaSession: MediaSession, controller: MediaSession.ControllerInfo, mediaItems: MutableList<MediaItem>, startIndex: Int, startPositionMs: Long): ListenableFuture<MediaSession.MediaItemsWithStartPosition> =
            scope.future {
                val one = mediaItems.firstOrNull() ?: throw IOException("Nichts ausgewählt")
                try {
                    val q = one.requestMetadata.searchQuery
                    val r = if (q != null) spoken(q) else resolve(one.mediaId)
                    val items = r.items().map { track(it) }
                    if (items.isEmpty()) throw IOException("Keine Titel gefunden")
                    Status.error = null
                    MediaSession.MediaItemsWithStartPosition(items, r.optInt("i").coerceIn(0, items.size - 1), C.TIME_UNSET)
                } catch (e: Exception) {
                    Status.error = e.text()
                    throw e
                }
            }

        override fun onAddMediaItems(mediaSession: MediaSession, controller: MediaSession.ControllerInfo, mediaItems: MutableList<MediaItem>): ListenableFuture<MutableList<MediaItem>> =
            scope.future { mediaItems.flatMap { resolve(it.mediaId).items() }.map { track(it) }.toMutableList() }

        override fun onPlaybackResumption(mediaSession: MediaSession, controller: MediaSession.ControllerInfo): ListenableFuture<MediaSession.MediaItemsWithStartPosition> =
            scope.future {
                val o = withContext(Dispatchers.IO) { JSONObject(last.readText()) }
                val l = o.items().map { track(it) }
                if (l.isEmpty()) throw IOException("Nichts zum Fortsetzen")
                val i = o.optInt("i").coerceIn(0, l.size - 1)
                MediaSession.MediaItemsWithStartPosition(l, i, if (o.items()[i].optBoolean("radio")) C.TIME_UNSET else o.optLong("pos"))
            }
    }

    private fun cut(l: List<MediaItem>, page: Int, size: Int): ImmutableList<MediaItem> {
        if (size <= 0 || size == Int.MAX_VALUE) return ImmutableList.copyOf(l)
        val from = (page.toLong() * size).coerceAtMost(l.size.toLong()).toInt()
        return ImmutableList.copyOf(l.subList(from, (from.toLong() + size).coerceAtMost(l.size.toLong()).toInt()))
    }

    private suspend fun all(k: String, id: String = ""): List<JSONObject> {
        val out = ArrayList<JSONObject>()
        while (true) {
            val r = Api.list(k, id, off = out.size, n = 500)
            val add = r.items()
            out += add
            if (add.isEmpty() || out.size >= r.optInt("total") || out.size >= 10_000) return out
        }
    }

    /** Ordner: root | lib | offline | letters|<art> | letter|<art>|<Buchstabe> | f|<art>|<id> */
    private suspend fun children(id: String): List<MediaItem> {
        val p = id.split("|", limit = 3)
        return when (p[0]) {
            "root" -> listOf(folder("lib", "Bibliothek", icon = R.drawable.ic_library), folder("f|albums|playlists", "Listen", icon = R.drawable.ic_list),
                folder("f|radio|", "Radio", icon = R.drawable.ic_radio), folder("offline", "Handy", icon = R.drawable.ic_offline))
            "lib" -> listOf(playable("p|random|", "Zufallsmix", "100 zufällige Titel", ""), folder("f|albums|newest", "Neue Alben"),
                folder("f|albums|frequent", "Oft gehört"), folder("f|albums|recent", "Zuletzt gehört"),
                folder("letters|artists", "Künstler A–Z"), folder("letters|albums", "Alben A–Z")) +
                // gibt es erst ab Cloud 1.122.0
                (if (Api.list("lib").items().any { it.optString("id") == "singles" }) listOf(folder("letters|singles", "Einzeltitel A–Z")) else emptyList())
            "offline" -> Offline.groups.filter { it.have > 0 }.map { folder("off|" + it.key, it.title, it.sub, it.cover) }
                .ifEmpty { listOf(folder("leer", "Noch nichts heruntergeladen")) }
            "off" -> {
                val g = Offline.get(id.removePrefix("off|")) ?: return emptyList()
                listOf(playable("p|shuffle|${g.key}", "Gemischt", "", "")) +
                    g.items.mapIndexed { i, t -> playable("p|track|${g.key}:$i", t.optString("t"), t.optString("a"), t.optString("c")) }
            }
            // lange Listen erst nach Buchstaben teilen: im Auto laesst sich nicht weit scrollen
            "letters" -> az(p[1]).map { letterOf(it.optString("t")) }.distinct().sorted().map { folder("letter|${p[1]}|$it", it) }
            "letter" -> entries(az(p[1]).filter { letterOf(it.optString("t")) == p[2] })
            "f" -> entries(if (p[1] == "albums" && p[2] != "playlists") Api.list(p[1], p[2], n = 100).items() else all(p[1], p[2]))
            else -> emptyList()
        }
    }

    /** Ganze Liste fuer die Buchstabenordner; kurz gemerkt, weil jeder Buchstabe sie wieder braucht. */
    private suspend fun az(kind: String): List<JSONObject> {
        azLast?.let { (k, at, l) -> if (k == kind && SystemClock.elapsedRealtime() - at < 600_000) return l }
        val l = when (kind) {
            "artists" -> all("artists")
            "singles" -> all("album", "singles").filter { it.optString("k") == "track" }
            else -> all("albums", "alphabeticalByName")
        }
        azLast = Triple(kind, SystemClock.elapsedRealtime(), l)
        return l
    }
    private var azLast: Triple<String, Long, List<JSONObject>>? = null

    private fun entries(l: List<JSONObject>): List<MediaItem> = l.mapNotNull { o ->
        val id = o.optString("id"); val k = o.optString("k"); val t = o.optString("t"); val s = o.optString("s"); val c = o.optString("c")
        when (k) {
            "artist" -> if (id.startsWith("shuffle:")) playable("p|artist|" + id.removePrefix("shuffle:"), t, s, c) else folder("f|artist|$id", t, s, c)
            "album" -> folder("f|album|$id", t, s, c)
            "shuffle", "track", "song", "radio" -> playable("p|$k|$id", t, s, c)
            else -> null
        }
    }

    private fun folder(id: String, title: String, sub: String = "", cover: String = "", icon: Int = 0) =
        MediaItem.Builder().setMediaId(id).setMediaMetadata(MediaMetadata.Builder().setTitle(title).setSubtitle(sub.ifEmpty { null })
            .setArtworkUri(if (icon != 0) Uri.parse("android.resource://$packageName/$icon") else Covers.uri(cover))
            .setIsBrowsable(true).setIsPlayable(false).setMediaType(MediaMetadata.MEDIA_TYPE_FOLDER_MIXED).build()).build()

    private fun playable(id: String, title: String, sub: String, cover: String) =
        MediaItem.Builder().setMediaId(id).setMediaMetadata(MediaMetadata.Builder().setTitle(title).setSubtitle(sub.ifEmpty { null }).setArtist(sub.ifEmpty { null })
            .setArtworkUri(Covers.uri(cover)).setIsBrowsable(false).setIsPlayable(true).setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC).build()).build()

    /** „p|<art>|<id>“ -> {items, i}; Heruntergeladenes geht ohne Cloud. */
    private suspend fun resolve(mediaId: String): JSONObject {
        val p = mediaId.split("|", limit = 3)
        if (p.size < 3 || p[0] != "p") throw IOException("Unbekannter Eintrag")
        val (_, k, id) = p
        val key = when (k) { "track" -> id.substringBeforeLast(':'); "shuffle" -> id.removePrefix("shuffle:"); "album" -> id; else -> "" }
        val g = if (key.isEmpty()) null else Offline.get(key)
        if (g != null && g.have > 0) {
            // nur teilweise geladen: den Rest holt der Player aus der Cloud, wenn sie da ist
            return if (k == "shuffle") JSONObject().put("items", JSONArray(g.items.shuffled())).put("i", 0)
            else JSONObject().put("items", JSONArray(g.items)).put("i", if (k == "track") id.substringAfterLast(':').toIntOrNull() ?: 0 else 0)
        }
        return Api.tracks(k, id)
    }

    /** Sprachbefehl „Spiele … auf RiffBeat“ */
    private suspend fun spoken(q: String): JSONObject {
        if (q.isBlank()) return Api.tracks("random", "")
        val l = Api.list("search", text = q).items()
        val hit = l.firstOrNull { it.optString("t").equals(q.trim(), true) } ?: l.firstOrNull() ?: throw IOException("„$q“ nicht gefunden")
        return Api.tracks(hit.optString("k"), hit.optString("id"))
    }

    private fun track(o: JSONObject): MediaItem {
        val radio = o.optBoolean("radio")
        val d = o.optInt("d")
        val x = Bundle().apply { putBoolean("radio", radio); putLong("d", d * 1000L); putString("j", o.toString()) }
        val md = MediaMetadata.Builder().setTitle(o.optString("t")).setArtist(o.optString("a").ifEmpty { null }).setAlbumTitle(o.optString("al").ifEmpty { null })
            .setArtworkUri(Covers.uri(o.optString("c"))).setExtras(x).setIsPlayable(true).setIsBrowsable(false)
            .setMediaType(if (radio) MediaMetadata.MEDIA_TYPE_RADIO_STATION else MediaMetadata.MEDIA_TYPE_MUSIC)
        val id = o.optString("id")
        return MediaItem.Builder().setMediaId((if (radio) "r|" else "s|") + id).setMediaMetadata(md.build())
            .setUri(if (radio) o.optString("u") else "riffbeat://s/" + Uri.encode(id)).build()
    }
}

/** Fehler beim Starten, die der Player selbst nicht kennt (Cloud nicht erreichbar …), fuer die Oberflaeche. */
object Status {
    val flow = kotlinx.coroutines.flow.MutableStateFlow<String?>(null)
    var error: String? get() = flow.value; set(v) { flow.value = v }
}

private val ARTIKEL = Regex("^(the|el|la|los|las|le|les|os|as|o|a)\\s+")      // wie Navidrome (IgnoredArticles)

fun letterOf(t: String): String {
    val k = java.text.Normalizer.normalize(t.lowercase(), java.text.Normalizer.Form.NFD).dropWhile { !it.isLetterOrDigit() }.replace(ARTIKEL, "")
    val c = k.firstOrNull()?.uppercaseChar() ?: '#'
    return if (c in 'A'..'Z') c.toString() else "#"
}

/** Umgewandelte Titel sind am Ende mit etwas Leerlauf aufgefuellt; angezeigt wird die Laenge aus der Bibliothek. */
private class KnownLength(p: Player) : ForwardingPlayer(p) {
    private fun known(): Long = currentMediaItem?.mediaMetadata?.extras?.getLong("d") ?: 0L
    override fun getDuration(): Long = known().takeIf { it > 0 } ?: super.getDuration()
    override fun getContentDuration(): Long = known().takeIf { it > 0 } ?: super.getContentDuration()
    override fun getCurrentPosition(): Long = super.getCurrentPosition().let { p -> known().let { if (it > 0) p.coerceAtMost(it) else p } }
    override fun getContentPosition(): Long = getCurrentPosition()
}

/** Funkloch: bis zu einer halben Stunde weiter versuchen, statt den Titel abzubrechen. Echte Antworten (404, 401) nicht. */
private object Patience : DefaultLoadErrorHandlingPolicy() {
    override fun getMinimumLoadableRetryCount(dataType: Int) = 360
    override fun getRetryDelayMsFor(info: LoadErrorHandlingPolicy.LoadErrorInfo): Long {
        val e = info.exception
        if (e is HttpDataSource.InvalidResponseCodeException && e.responseCode in 400..499) return C.TIME_UNSET
        if (super.getRetryDelayMsFor(info) == C.TIME_UNSET) return C.TIME_UNSET      // Dateiformat kaputt u. ae.
        Conn.reset()
        return (1000L * info.errorCount).coerceAtMost(5000L)
    }
}

// ======================= Datenweg =======================
/** riffbeat://s/<ID> -> Datei auf dem Handy oder Cloud mit Zwischenspeicher; alles andere (Radio) geht direkt. */
private class RouteSource(private val plain: DataSource, private val http: DefaultHttpDataSource, cache: SimpleCache) : DataSource {
    private val cached = CacheDataSource(cache, http, CacheDataSource.FLAG_IGNORE_CACHE_ON_ERROR)
    private var cur: DataSource = plain
    /** Quelle bleibt je Titel gleich („datei“ oder Qualitaet): nach einem Abriss geht es an derselben Byte-Stelle weiter,
     *  das stimmt nur in derselben Datei – auch wenn inzwischen das Netz gewechselt hat. */
    private var fixed: Pair<String, String>? = null

    override fun open(spec: DataSpec): Long {
        if (spec.uri.scheme != "riffbeat") { cur = plain; return plain.open(spec) }
        val id = spec.uri.lastPathSegment ?: throw IOException("Titel fehlt")
        val f = Offline.file(id)
        val old = fixed?.takeIf { it.first == id }?.second
        if (old == "datei" || (old == null && f.exists())) {
            fixed = id to "datei"; cur = plain
            return plain.open(spec.withUri(Uri.fromFile(f)))
        }
        cur = cached
        val base = Conn.base()
        val q = old ?: if (base == Prefs.home) Prefs.qHome else Prefs.qAway
        fixed = id to q
        http.clearAllRequestProperties()
        Conn.headers(base).forEach { (k, v) -> http.setRequestProperty(k, v) }
        return cached.open(spec.buildUpon().setUri(base + Api.streamPath(id, q)).setKey("$id/$q").build())
    }

    override fun read(b: ByteArray, off: Int, len: Int) = cur.read(b, off, len)
    override fun getUri() = cur.uri
    override fun getResponseHeaders() = cur.responseHeaders
    override fun close() = cur.close()
    override fun addTransferListener(l: TransferListener) { plain.addTransferListener(l); cached.addTransferListener(l) }

    class Factory(private val s: PlayService) : DataSource.Factory {
        private val plain = DefaultDataSource.Factory(s, DefaultHttpDataSource.Factory().setAllowCrossProtocolRedirects(true).setUserAgent("RiffBeat/" + BuildConfig.VERSION_NAME))
        override fun createDataSource() = RouteSource(plain.createDataSource(),
            DefaultHttpDataSource.Factory().setConnectTimeoutMs(8000).setReadTimeoutMs(25_000).createDataSource(), cache(s))
    }

    companion object {
        private var c: SimpleCache? = null
        /** Zuletzt Gehoertes (1 GB) muss nicht noch einmal ueber Mobilfunk. Nur eine Instanz je Ordner erlaubt. */
        @Synchronized fun cache(s: PlayService): SimpleCache = c ?: SimpleCache(File(App.ctx.cacheDir, "ton"),
            LeastRecentlyUsedCacheEvictor(1024L * 1024 * 1024), StandaloneDatabaseProvider(App.ctx)).also { c = it }
    }
}
