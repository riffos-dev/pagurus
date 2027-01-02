// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
@file:androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)

package de.pagurus.riffsdr

import android.app.PendingIntent
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.os.SystemClock
import androidx.compose.runtime.snapshotFlow
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.ForwardingSimpleBasePlayer
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.datasource.DataSource
import androidx.media3.datasource.DataSpec
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.datasource.HttpDataSource
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.ProgressiveMediaSource
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy
import androidx.media3.exoplayer.upstream.LoadErrorHandlingPolicy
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
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.guava.future
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InterruptedIOException

/*
 * Ton fuer Oberflaeche und Android Auto. Es gibt genau einen Eintrag, den laufenden Empfang (riffsdr://live): Abstimmen
 * aendert nur Radio und die Anzeige, der Strom laeuft weiter. Pause gibt den Platz am Empfaenger frei, Play holt ihn neu.
 */

private const val FAV = "de.pagurus.riffsdr.FAV"
private const val NEXT_RX = "de.pagurus.riffsdr.NEXT_RX"
private const val SEEK = "de.pagurus.riffsdr.SEEK"
private const val REC = "de.pagurus.riffsdr.REC"
const val LIVE = "live"
/** Aufnahme vom Server: a|<Datei> */
val MediaItem?.isRec get() = this?.mediaId?.startsWith("a|") == true

class PlayService : MediaLibraryService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var session: MediaLibrarySession? = null
    private lateinit var exo: ExoPlayer

    override fun onCreate() {
        super.onCreate()
        exo = ExoPlayer.Builder(this)
            .setMediaSourceFactory(ProgressiveMediaSource.Factory({ LiveSource() }).setLoadErrorHandlingPolicy(Patience)
                .setContinueLoadingCheckIntervalBytes(16 * 1024))                         // sonst gilt der Vorrat erst ab 1 MB = 2 Minuten
            // Direktempfang: wenig Vorrat, damit Ton und Wasserfall zusammenpassen und Abstimmen sofort zu hoeren ist
            .setLoadControl(DefaultLoadControl.Builder().setBufferDurationsMs(3000, 10_000, 700, 1500).build())
            .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true)
            .setHandleAudioBecomingNoisy(true)
            .setWakeMode(C.WAKE_MODE_NETWORK)
            .build()
        val w = Watcher()
        exo.addListener(w)
        // vorbereitet, aber nie gestartet: den Platz am Empfaenger nicht festhalten
        scope.launch { var idle = 0; while (true) { delay(10_000); idle = if (Radio.on && !exo.playWhenReady) idle + 1 else 0; if (idle >= 3) { w.stale = true; Radio.stop() } } }
        // nach Aussetzern haengt der Ton hinterher: unhoerbar schneller, bis er wieder zum Wasserfall passt
        scope.launch {
            while (true) {
                delay(3000)
                if (exo.currentMediaItem.isRec) continue
                val b = exo.totalBufferedDuration
                val v = if (b > 5000) 1.05f else if (b < 2500) 1f else exo.playbackParameters.speed
                if (exo.isPlaying && v != exo.playbackParameters.speed) exo.setPlaybackSpeed(v)
            }
        }
        session = MediaLibrarySession.Builder(this, Steer(exo), Tree())
            .setSessionActivity(PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            .setCustomLayout(buttons(false, false))
            .build()
        Radio.reload = { if (exo.playWhenReady) fresh() }
        // Anzeige (Auto, Sperrbildschirm) folgt dem Abstimmen
        scope.launch {
            snapshotFlow { listOf(Radio.title, Radio.rdsText, freq(Radio.f), Radio.mode, Radio.rxName, if (Radio.on && Radio.state != "hoert") Radio.status else "") }.collectLatest { delay(250); show() }
        }
        scope.launch { snapshotFlow { Radio.isFav() to (Radio.recAt > 0) }.collect { (f, r) -> session?.setCustomLayout(buttons(f, r)) } }
        scope.launch { runCatching { if (Prefs.ready && Radio.favs.isEmpty()) Radio.load() } }
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo) = session

    override fun onTaskRemoved(rootIntent: Intent?) { if (!exo.playWhenReady || exo.mediaItemCount == 0) stopSelf() }

    override fun onDestroy() {
        Radio.reload = null
        scope.cancel()
        session?.run { release(); exo.release() }
        session = null
        Radio.stop()
        super.onDestroy()
    }

    // ======================= Wiedergabe =======================
    private fun fresh() { exo.setMediaItem(item()); exo.prepare() }

    private fun item() = MediaItem.Builder().setMediaId(LIVE).setUri("riffsdr://live").setMediaMetadata(meta()).build()

    private fun recItem(file: String): MediaItem {
        val o = Radio.recs.firstOrNull { it.optString("file") == file }
        val f = o?.optDouble("f") ?: 0.0
        return MediaItem.Builder().setMediaId("a|$file").setUri("riffsdr://rec/$file").setMediaMetadata(MediaMetadata.Builder()
            .setTitle(o?.optString("n")?.ifEmpty { null } ?: if (f > 0) freq(f) else file).setArtist(o?.let { recSub(it) } ?: "Aufnahme").setAlbumTitle("RiffSDR Aufnahmen")
            .setIsPlayable(true).setIsBrowsable(false).setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC).build()).build()
    }

    private fun meta(): MediaMetadata {
        val line = "${freq(Radio.f)} · ${MODE_NAMES[Radio.mode] ?: Radio.mode}"
        val t = Radio.title
        return MediaMetadata.Builder().setTitle(t).setArtist(if (Radio.on && Radio.state != "hoert" && Radio.state != "aus") Radio.status else if (Radio.rdsText.isNotEmpty()) Radio.rdsText + " · " + freq(Radio.f) else if (t == freq(Radio.f)) MODE_NAMES[Radio.mode] else line)
            .setAlbumTitle(Radio.rxName.ifEmpty { "RiffSDR" }).setStation(t).setIsPlayable(true).setIsBrowsable(false)
            .setMediaType(MediaMetadata.MEDIA_TYPE_RADIO_STATION).setArtworkData(art(), MediaMetadata.PICTURE_TYPE_FRONT_COVER).build()
    }

    private var artFor = ""
    private var artBytes = ByteArray(0)
    /** Bild fuers Auto: grosse Frequenz ueber dem angedeuteten Wasserfall */
    private fun art(): ByteArray {
        val key = freq(Radio.f) + Radio.mode
        if (key == artFor) return artBytes
        val n = 320
        val b = Bitmap.createBitmap(n, n, Bitmap.Config.ARGB_8888)
        val c = Canvas(b); val p = Paint(Paint.ANTI_ALIAS_FLAG)
        c.drawColor(0xFF0B1224.toInt())
        val h = intArrayOf(18, 30, 22, 52, 92, 60, 26, 38, 20)
        for (i in h.indices) {
            val x = 24f + i * 31f
            p.color = if (i == 4) 0xFFFFC94D.toInt() else 0xFF2F9BE0.toInt()
            c.drawRoundRect(x, 262f - h[i], x + 20f, 262f, 8f, 8f, p)
            for (r in 0..1) { p.alpha = if (r == 0) 130 else 60; c.drawRect(x, 270f + r * 16, x + 20f, 282f + r * 16, p) }
        }
        p.alpha = 255; p.color = 0xFFFFC94D.toInt(); p.typeface = Typeface.DEFAULT_BOLD; p.textAlign = Paint.Align.CENTER
        val t = freqNum(Radio.f); p.textSize = 84f
        p.textSize = (84f * 288f / p.measureText(t)).coerceAtMost(84f)
        c.drawText(t, n / 2f, 104f, p)
        p.color = 0xFFF2F6FA.toInt(); p.textSize = 30f
        c.drawText(freqUnit(Radio.f) + " · " + (MODE_NAMES[Radio.mode] ?: ""), n / 2f, 148f, p)
        artBytes = ByteArrayOutputStream().also { b.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
        b.recycle(); artFor = key
        return artBytes
    }

    private fun show() {
        val cur = exo.currentMediaItem ?: return
        if (cur.isRec) return
        val m = meta()
        if (m != cur.mediaMetadata) exo.replaceMediaItem(exo.currentMediaItemIndex, cur.buildUpon().setMediaMetadata(m).build())
    }

    private inner class Watcher : Player.Listener {
        var stale = false                       // angehalten und Empfaenger frei: beim Weiterhoeren neu laden
        private var quiet = 0L
        override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) { stale = false; if (mediaItem.isRec) exo.setPlaybackSpeed(1f) }
        private var retry: Job? = null

        override fun onPlayWhenReadyChanged(play: Boolean, reason: Int) {
            retry?.cancel()
            if (exo.currentMediaItem.isRec) return                                        // Aufnahme: einfach anhalten und weiterspielen
            if (play) { Radio.start(); if (stale) fresh(); stale = false } else { stale = true; Radio.stop() }
        }
        /** Navi-Ansage oder Anruf hat den Ton uebernommen: danach wieder live statt zeitversetzt */
        override fun onPlaybackSuppressionReasonChanged(reason: Int) {
            if (reason != Player.PLAYBACK_SUPPRESSION_REASON_NONE) quiet = SystemClock.elapsedRealtime()
            else if (exo.currentMediaItem.isRec) quiet = 0
            else if (quiet > 0) { if (SystemClock.elapsedRealtime() - quiet > 3000 && exo.playWhenReady) fresh(); quiet = 0 }
        }
        override fun onPlaybackStateChanged(s: Int) { if (s == Player.STATE_ENDED && exo.playWhenReady && !exo.currentMediaItem.isRec) again(600) }
        override fun onPlayerError(e: PlaybackException) {
            val c = generateSequence<Throwable>(e) { it.cause }.last()
            if (exo.currentMediaItem.isRec) { Radio.toast = "Aufnahme: " + c.text(); return }
            Radio.problem = c.text()
            if (c !is AuthException && exo.playWhenReady) again(2500)
        }
        private fun again(ms: Long) { retry?.cancel(); retry = scope.launch { delay(ms); if (exo.playWhenReady) fresh() } }
    }

    /** ⏮ ⏭ schalten die Station statt den Titel; spulen gibt es beim Direktempfang nicht. */
    private class Steer(private val p: Player) : ForwardingSimpleBasePlayer(p) {
        private val skip = intArrayOf(Player.COMMAND_SEEK_TO_NEXT, Player.COMMAND_SEEK_TO_PREVIOUS, Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM, Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM)
        private val not = intArrayOf(Player.COMMAND_SEEK_FORWARD, Player.COMMAND_SEEK_BACK, Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM, Player.COMMAND_SET_SHUFFLE_MODE, Player.COMMAND_SET_REPEAT_MODE, Player.COMMAND_SET_SPEED_AND_PITCH)
        override fun getState(): State = super.getState().let { if (p.currentMediaItem.isRec) it else it.buildUpon().setAvailableCommands(it.availableCommands.buildUpon().addAll(*skip).removeAll(*not).build()).build() }
        override fun handleSeek(mediaItemIndex: Int, positionMs: Long, seekCommand: Int): ListenableFuture<*> {
            if (p.currentMediaItem.isRec) return super.handleSeek(mediaItemIndex, positionMs, seekCommand)
            when (seekCommand) {
                Player.COMMAND_SEEK_TO_NEXT, Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM -> Radio.skip(1)
                Player.COMMAND_SEEK_TO_PREVIOUS, Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM -> Radio.skip(-1)
            }
            return Futures.immediateVoidFuture()
        }
    }

    // ======================= Bibliothek (Android Auto) und Startbefehle =======================
    private fun button(cmd: String, name: String, icon: Int) = CommandButton.Builder().setDisplayName(name).setIconResId(icon).setSessionCommand(SessionCommand(cmd, Bundle.EMPTY)).build()
    private fun buttons(fav: Boolean, rec: Boolean) = ImmutableList.of(
        button(SEEK, "Nächster Sender auf dem Band", R.drawable.ic_onair),
        button(NEXT_RX, "Anderer Empfänger", R.drawable.ic_antenna),
        button(REC, if (rec) "Aufnahme beenden" else "Aufnehmen", if (rec) R.drawable.ic_stop else R.drawable.ic_rec),
        button(FAV, if (fav) "Aus Favoriten entfernen" else "Zu Favoriten", if (fav) R.drawable.ic_star else R.drawable.ic_star_off))

    private inner class Tree : MediaLibrarySession.Callback {
        override fun onConnect(session: MediaSession, controller: MediaSession.ControllerInfo): MediaSession.ConnectionResult {
            val d = super.onConnect(session, controller)
            val c = d.availableSessionCommands.buildUpon()
            listOf(FAV, NEXT_RX, SEEK, REC).forEach { c.add(SessionCommand(it, Bundle.EMPTY)) }
            return MediaSession.ConnectionResult.AcceptedResultBuilder(session).setAvailableSessionCommands(c.build()).setAvailablePlayerCommands(d.availablePlayerCommands).build()
        }

        override fun onCustomCommand(session: MediaSession, controller: MediaSession.ControllerInfo, customCommand: SessionCommand, args: Bundle): ListenableFuture<SessionResult> {
            when (customCommand.customAction) {
                FAV -> Radio.toggleFav()
                NEXT_RX -> Radio.stepReceiver(1)
                SEEK -> Radio.seek(1)
                REC -> Radio.toggleRec()
                else -> return Futures.immediateFuture(SessionResult(SessionResult.RESULT_ERROR_NOT_SUPPORTED))
            }
            return Futures.immediateFuture(SessionResult(SessionResult.RESULT_SUCCESS))
        }

        override fun onGetLibraryRoot(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, params: LibraryParams?): ListenableFuture<LibraryResult<MediaItem>> {
            val x = Bundle().apply {
                putInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_BROWSABLE, MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM)
                putInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_PLAYABLE, MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM)
                putBoolean("android.media.browse.SEARCH_SUPPORTED", true)
            }
            return Futures.immediateFuture(LibraryResult.ofItem(folder("root", "RiffSDR"), LibraryParams.Builder().setExtras(x).build()))
        }

        override fun onGetItem(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, mediaId: String): ListenableFuture<LibraryResult<MediaItem>> =
            Futures.immediateFuture(LibraryResult.ofItem(if (mediaId.startsWith("p|") || mediaId.startsWith("r|") || mediaId.startsWith("a|")) playable(mediaId, "") else folder(mediaId, ""), null))

        override fun onGetChildren(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, parentId: String, page: Int, pageSize: Int, params: LibraryParams?): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> =
            scope.future {
                val l = try { children(parentId).ifEmpty { listOf(folder("leer", "Gerade nichts bekannt")) } } catch (e: Exception) { listOf(folder("leer", e.text())) }
                LibraryResult.ofItemList(cut(l, page, pageSize), params)
            }

        override fun onSearch(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, query: String, params: LibraryParams?): ListenableFuture<LibraryResult<Void>> {
            scope.launch { session.notifySearchResultChanged(browser, query, hits(query).size, params) }
            return Futures.immediateFuture(LibraryResult.ofVoid())
        }

        override fun onGetSearchResult(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, query: String, page: Int, pageSize: Int, params: LibraryParams?): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> =
            scope.future { LibraryResult.ofItemList(cut(hits(query).map { playable(it, "such") }, page, pageSize), params) }

        override fun onSetMediaItems(mediaSession: MediaSession, controller: MediaSession.ControllerInfo, mediaItems: MutableList<MediaItem>, startIndex: Int, startPositionMs: Long): ListenableFuture<MediaSession.MediaItemsWithStartPosition> =
            scope.future {
                val one = mediaItems.firstOrNull() ?: throw IOException("Nichts ausgewählt")
                val rec = try { choose(one.mediaId, one.requestMetadata.searchQuery) } catch (e: Exception) { Radio.toast = e.text(); throw e }
                if (rec != null) { Radio.stop(); return@future MediaSession.MediaItemsWithStartPosition(listOf(rec), 0, C.TIME_UNSET) }
                Radio.start()
                MediaSession.MediaItemsWithStartPosition(listOf(item()), 0, C.TIME_UNSET)
            }

        override fun onAddMediaItems(mediaSession: MediaSession, controller: MediaSession.ControllerInfo, mediaItems: MutableList<MediaItem>): ListenableFuture<MutableList<MediaItem>> =
            scope.future { mutableListOf(mediaItems.firstOrNull()?.let { choose(it.mediaId, null) } ?: item()) }

        /** „Fortsetzen“ (Auto, Kopfhoerer) nach einem Neustart: zuletzt Gehoertes */
        override fun onPlaybackResumption(mediaSession: MediaSession, controller: MediaSession.ControllerInfo): ListenableFuture<MediaSession.MediaItemsWithStartPosition> {
            if (!Prefs.ready) return Futures.immediateFailedFuture(IOException("Noch keine Cloud eingetragen"))
            return Futures.immediateFuture(MediaSession.MediaItemsWithStartPosition(listOf(item()), 0, C.TIME_UNSET))
        }
    }

    private fun cut(l: List<MediaItem>, page: Int, size: Int): ImmutableList<MediaItem> {
        if (size <= 0 || size == Int.MAX_VALUE) return ImmutableList.copyOf(l)
        val from = (page.toLong() * size).coerceAtMost(l.size.toLong()).toInt()
        return ImmutableList.copyOf(l.subList(from, (from.toLong() + size).coerceAtMost(l.size.toLong()).toInt()))
    }

    /** zuletzt gezeigte Listen: daraus schalten ⏮ ⏭ weiter */
    private val lists = HashMap<String, List<Station>>()

    private suspend fun need() { if (Radio.bands.isEmpty()) Radio.load() }

    /** Ordner: root | fav | bands | band|<Name> | air | air|<Sprache> | rx | rec (unter den Favoriten) */
    private suspend fun children(id: String): List<MediaItem> {
        val arg = id.substringAfter('|', "")
        return when (id.substringBefore('|')) {
            "root" -> listOf(folder("fav", "Favoriten", icon = R.drawable.ic_star), folder("bands", "Bänder", icon = R.drawable.ic_bands),
                folder("air", "Auf Sendung", icon = R.drawable.ic_onair), folder("rx", "Empfänger", icon = R.drawable.ic_antenna))
            "fav" -> { runCatching { Radio.load() }.onFailure { if (Radio.favs.isEmpty()) throw it }; lists["fav"] = Radio.favs; Radio.favs.map { playable(it, "fav") } + folder("rec", "Aufnahmen", "auf dem Server", R.drawable.ic_rec) }
            "bands" -> { need(); Radio.bands.map { b ->
                if (b.start > HF_TOP) playable(Station(b.start, b.name, "", "", 0, b.mode), "") else folder("band|${b.name}", b.name, "${freqNum(b.lo)} – ${freq(b.hi)}") } }
            "band" -> {
                need()
                val b = Radio.bands.firstOrNull { it.name == arg } ?: return emptyList()
                val l = Radio.stationsIn(b.lo, b.hi).filter { it.rank >= 1 && it.name.isNotEmpty() }
                lists[id] = l
                listOf(playable(Station(b.start, "${freq(b.start)} einstellen", "", "", 0, b.mode), "")) + l.map { playable(it, id) }
            }
            "air" -> {
                val l = Radio.stationsIn(148.0, 30000.0).filter { it.rank >= 2 && it.name.isNotEmpty() }
                val by = l.flatMap { s -> s.lang.split(", ").filter { it.isNotEmpty() }.map { it to s } }.groupBy({ it.first }, { it.second })
                if (arg.isEmpty()) by.keys.sortedWith(compareBy({ when (it) { "Deutsch" -> 0; "Englisch" -> 1; else -> 2 } }, { -by[it]!!.size })).take(40)
                    .map { folder("air|$it", it, by[it]!!.size.let { n -> if (n == 1) "1 Sender" else "$n Sender" }) }
                else by[arg].orEmpty().also { lists[id] = it }.map { playable(it, id) }
            }
            "rec" -> { Radio.loadRecs(); Radio.recs.filter { !it.optBoolean("run") }.take(60).map { playable("a|" + it.optString("file"), it.optString("n").ifEmpty { freq(it.optDouble("f")) }, recSub(it)) } }
            "rx" -> listOf(playable("r|", "Automatisch", "bester freier Empfänger " + if (Radio.region.isEmpty()) "in der Nähe" else "in ${Radio.regionName}")) + Radio.regional().take(40).map { o ->
                playable("r|${o.optString("u")}|${o.optString("n")}", o.optString("n"), listOf(o.optString("land"), o.optInt("km").let { if (it < 90000) "$it km" else "" }).filter { it.isNotEmpty() }.joinToString(" · ")) }
            else -> emptyList()
        }
    }

    private suspend fun hits(q: String): List<Station> = try { Api.search(q).items().map { it.station() }.also { lists["such"] = it } } catch (e: Exception) { emptyList() }

    private fun folder(id: String, title: String, sub: String = "", icon: Int = 0) =
        MediaItem.Builder().setMediaId(id).setMediaMetadata(MediaMetadata.Builder().setTitle(title).setSubtitle(sub.ifEmpty { null })
            .setArtworkUri(if (icon != 0) Uri.parse("android.resource://$packageName/$icon") else null)
            .setIsBrowsable(true).setIsPlayable(false).setMediaType(MediaMetadata.MEDIA_TYPE_FOLDER_RADIO_STATIONS).build()).build()

    private fun playable(id: String, title: String, sub: String = "") =
        MediaItem.Builder().setMediaId(id).setMediaMetadata(MediaMetadata.Builder().setTitle(title).setSubtitle(sub.ifEmpty { null }).setArtist(sub.ifEmpty { null })
            .setIsBrowsable(false).setIsPlayable(true).setMediaType(MediaMetadata.MEDIA_TYPE_RADIO_STATION).build()).build()

    private fun playable(s: Station, list: String) = playable("p|${s.f}|${s.mode}|$list", s.name.ifEmpty { freq(s.f) },
        if (s.lang.isEmpty() && s.mode.isNotEmpty()) "${freq(s.f)} · ${MODE_NAMES[s.mode] ?: s.mode}" else s.sub)

    /** Eintrag oder Sprachbefehl einstellen: live | p|<kHz>|<Betriebsart>|<Liste> | r|<Empfaenger>|<Name>; a|<Datei> = Aufnahme, kommt als Eintrag zurueck */
    private suspend fun choose(id: String, spoken: String?): MediaItem? {
        if (spoken != null) {
            if (spoken.isBlank()) return null                                                  // „Spiele RiffSDR“: zuletzt Gehoertes
            val l = Api.search(spoken).items().map { it.station() }
            Radio.go(l.firstOrNull() ?: throw IOException("„$spoken“ nicht gefunden"), l)
            return null
        }
        val p = id.split("|", limit = 4)
        when (p[0]) {
            LIVE -> {}
            "a" -> { if (Radio.recs.none { it.optString("file") == p[1] }) Radio.loadRecs(); return recItem(p[1]) }
            "r" -> Radio.receiver(p[1], p.getOrElse(2) { "" })
            "p" -> {
                val f = p[1].toDouble(); val l = lists[p.getOrElse(3) { "" }].orEmpty()
                val s = l.firstOrNull { it.f == f && it.mode == p[2] }
                if (s != null) Radio.go(s, l) else Radio.go(f, p[2])
            }
            else -> throw IOException("Unbekannter Eintrag")
        }
        return null
    }
}

/** Abriss und Funkloch: weiter versuchen, der naechste Versuch stellt in der Cloud neu ein. Anmeldefehler nicht. */
private object Patience : DefaultLoadErrorHandlingPolicy() {
    override fun getMinimumLoadableRetryCount(dataType: Int) = 100_000
    override fun getRetryDelayMsFor(info: LoadErrorHandlingPolicy.LoadErrorInfo): Long {
        if (generateSequence<Throwable>(info.exception) { it.cause }.any { it is AuthException }) return C.TIME_UNSET
        if (super.getRetryDelayMsFor(info) == C.TIME_UNSET) return C.TIME_UNSET
        if (!Radio.on) return if (info.exception is HttpDataSource.InvalidResponseCodeException || info.errorCount > 20) C.TIME_UNSET else 3000   // Aufnahme
        Conn.reset()
        val m = info.exception.text()
        Radio.scope.launch { if (Radio.on) Radio.problem = m }
        return (700L * info.errorCount).coerceAtMost(5000L)
    }
}

/** riffsdr://live -> in der Cloud einstellen und den Tonstrom oeffnen, zu Hause direkt, unterwegs ueber die https-Adresse */
private class LiveSource(private val http: DefaultHttpDataSource = DefaultHttpDataSource.Factory().setConnectTimeoutMs(8000).setReadTimeoutMs(12_000).createDataSource()) : DataSource by http {
    override fun getResponseHeaders(): Map<String, List<String>> = http.responseHeaders
    override fun open(spec: DataSpec): Long {
        if (spec.uri.host == "rec") {
            val b = Conn.base()
            http.clearAllRequestProperties()
            Conn.headers(b).forEach { (k, v) -> http.setRequestProperty(k, v) }
            return http.open(spec.buildUpon().setUri(Uri.parse(b + "/api/riffsdr/rec/" + spec.uri.lastPathSegment)).build())
        }
        val (base, path) = try { Radio.open() } catch (e: InterruptedException) { throw InterruptedIOException() }
        http.clearAllRequestProperties()
        Conn.headers(base).forEach { (k, v) -> http.setRequestProperty(k, v) }
        return http.open(DataSpec(Uri.parse(base + path)))                                // Direktempfang: immer ab jetzt, nie ab einer Byte-Stelle
    }
}
