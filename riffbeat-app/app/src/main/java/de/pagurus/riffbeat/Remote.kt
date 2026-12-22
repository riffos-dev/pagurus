// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
package de.pagurus.riffbeat

import android.content.ComponentName
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.concurrent.Executor

/** Was gerade laeuft, egal wo. */
data class Now(
    val title: String = "", val artist: String = "", val album: String = "", val cover: String = "", val src: String = "",
    val playing: Boolean = false, val active: Boolean = false, val radio: Boolean = false,
    val dur: Long = 0, val pos: Long = 0, val at: Long = 0, val index: Int = 0, val count: Int = 0,
    val vol: Int? = null, val volMax: Int = 100, val mute: Boolean = false, val power: Boolean? = null,
    val inputs: Boolean = false, val shuffle: Boolean? = null, val err: String? = null,
) {
    fun position(): Long = (if (playing && at > 0) pos + SystemClock.elapsedRealtime() - at else pos).let { if (dur > 0) it.coerceIn(0, dur) else it }
}

data class Target(val id: String, val name: String, val room: String, val kind: String, val on: Boolean, val bt: String = "")

/** Ein Ort zum Abspielen: dieses Handy (MediaController) oder ein Geraet zu Hause (ueber die Cloud). */
object Deck {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    var target by mutableStateOf(Prefs.target)
        private set
    var targets by mutableStateOf<List<Target>>(emptyList())
    var now by mutableStateOf(Now())
        private set
    /** Meldung unten im Bild */
    var toast by mutableStateOf<String?>(null)
    var busy by mutableStateOf(false)
    /** Verbindungsfehler der Fernbedienung */
    var offline by mutableStateOf<String?>(null)
    val local get() = target == PHONE
    val targetName get() = if (local) "Dieses Handy" else targets.firstOrNull { it.id == target }?.name ?: "Gerät"

    private var ctl: MediaController? = null
    private var connecting = false
    private var poll: Job? = null
    private var hash = ""
    private val main = Executor { Handler(Looper.getMainLooper()).post(it) }

    // ---------- dieses Handy ----------
    fun connect(ctx: Context) {
        if (ctl != null || connecting) return
        connecting = true
        val f = MediaController.Builder(ctx.applicationContext, SessionToken(ctx, ComponentName(ctx, PlayService::class.java)))
            .setListener(object : MediaController.Listener {
                override fun onDisconnected(controller: MediaController) { ctl = null; if (local) now = Now() }
            }).buildAsync()
        f.addListener({
            connecting = false
            val c = runCatching { f.get() }.getOrNull() ?: return@addListener
            c.addListener(object : Player.Listener {
                override fun onEvents(player: Player, events: Player.Events) = sync()
                override fun onPlayerError(e: PlaybackException) {
                    val m = generateSequence<Throwable>(e) { it.cause }.last()
                    toast = "Wiedergabe: " + if (m === e) e.errorCodeName.removePrefix("ERROR_CODE_") else m.text()
                }
            })
            ctl = c
            sync()
        }, main)
    }

    /** Beim Verlassen der App trennen, sonst haelt sie den Dienst am Leben. */
    fun disconnect() { ctl?.release(); ctl = null }

    private fun sync() {
        val c = ctl ?: return
        if (!local) return
        val m = c.mediaMetadata
        val radio = m.extras?.getBoolean("radio") == true
        val waiting = c.playWhenReady && c.playbackState == Player.STATE_BUFFERING
        now = Now(title = m.title?.toString() ?: "", artist = m.artist?.toString() ?: "", album = if (radio) "" else m.albumTitle?.toString() ?: "",
            cover = m.artworkUri?.lastPathSegment ?: "", src = if (radio) "Radio" else "", playing = c.isPlaying || waiting, active = c.mediaItemCount > 0, radio = radio,
            dur = m.extras?.getLong("d") ?: 0L, pos = c.currentPosition, at = if (c.isPlaying) SystemClock.elapsedRealtime() else 0,
            index = c.currentMediaItemIndex, count = c.mediaItemCount, shuffle = c.shuffleModeEnabled)
    }

    /** Warteschlange des Handys: (Titel, Interpret) */
    fun localQueue(): List<Pair<String, String>> = ctl?.let { c -> (0 until c.mediaItemCount).map { i ->
        c.getMediaItemAt(i).mediaMetadata.let { (it.title?.toString() ?: "") to (it.artist?.toString() ?: "") } } } ?: emptyList()

    // ---------- Geraete zu Hause ----------
    fun choose(id: String) {
        target = id; Prefs.target = id; hash = ""; offline = null
        now = Now()
        if (local) sync()
        startPolling()
    }

    fun startPolling() {
        poll?.cancel()
        poll = scope.launch {
            while (true) {
                if (!Prefs.ready) { delay(1000); continue }
                val t = target
                try {
                    // Handy als Ziel: nur ab und zu die Geraeteliste auffrischen
                    val s = Api.state(if (local) "" else t, hash, if (local || hash.isEmpty()) 0 else 20)
                    if (t != target) continue
                    take(s)
                    offline = null
                    if (local) delay(30_000)
                } catch (e: kotlinx.coroutines.CancellationException) {
                    throw e
                } catch (e: Exception) {
                    offline = e.text()
                    delay(4000)
                }
            }
        }
    }

    fun stopPolling() { poll?.cancel(); hash = "" }

    private fun take(s: JSONObject) {
        s.optJSONArray("targets")?.let { a ->
            targets = (0 until a.length()).map { a.getJSONObject(it) }.map {
                Target(it.optString("id"), it.optString("n"), it.optString("r"), it.optString("k"), it.optBoolean("on"), it.optString("bt")) }
        }
        if (local) return
        hash = s.optString("h")
        if (s.optString("sel") != target) { toast = "Das Gerät gibt es in der Cloud nicht mehr"; choose(PHONE); return }
        val n = s.optJSONObject("now") ?: return
        val st = n.optString("state")
        now = Now(title = n.optString("t"), artist = n.optString("a"), album = n.optString("al"), cover = n.optString("cover"), src = n.optString("src"),
            playing = st == "play", active = st in setOf("play", "pause") || n.optString("t").isNotEmpty(), radio = n.optString("src") == "Radio",
            dur = n.optLong("d") * 1000, pos = n.optLong("pos") * 1000, at = SystemClock.elapsedRealtime(), index = n.optInt("i", 1) - 1, count = n.optInt("n"),
            vol = if (n.isNull("vol")) null else n.optDouble("vol").toInt(), volMax = n.optInt("vmax", 100), mute = n.optBoolean("mute"),
            power = if (target.startsWith("denon-")) n.optBoolean("power") else null, inputs = (n.optJSONArray("inputs")?.length() ?: 0) > 0,
            err = n.optString("err").ifEmpty { null })
    }

    private fun act(a: String, v: Any? = null, i: Int? = null, shuffle: Boolean = false) = scope.launch {
        val t = target
        busy = true
        try { val s = Api.act(t, a, v, i, shuffle); if (t == target) take(s) }
        catch (e: Exception) { toast = e.text() }
        busy = false
    }

    // ---------- Bedienung, gleich fuer beide ----------
    /** Listeneintrag starten (k, id wie in den Listen der Cloud). */
    fun play(k: String, id: String) {
        if (local) {
            val c = ctl ?: run { toast = "Player startet noch, gleich nochmal"; return }
            Status.error = null
            c.setMediaItem(MediaItem.Builder().setMediaId("p|$k|$id").build())
            c.prepare(); c.play()
            return
        }
        when (k) {
            "track" -> act("album", id.substringBeforeLast(':'), id.substringAfterLast(':').toIntOrNull() ?: 0)
            "shuffle" -> act("album", id.removePrefix("shuffle:"), shuffle = true)
            "artist" -> act("artist", id.removePrefix("shuffle:"))
            else -> act(k, id)                        // random, song, radio, fav, input, qpos
        }
    }

    fun toggle() {
        if (!local) { act(if (now.playing) "pause" else "play"); return }
        val c = ctl ?: return
        if (c.isPlaying || (c.playWhenReady && c.playbackState == Player.STATE_BUFFERING)) c.pause() else {
            if (c.playbackState == Player.STATE_IDLE) c.prepare()
            if (c.playbackState == Player.STATE_ENDED) c.seekTo(0, 0L)
            c.play()
        }
    }
    fun next() { if (local) ctl?.seekToNext() else act("next") }
    fun prev() { if (local) ctl?.seekToPrevious() else act("prev") }
    fun seek(ms: Long) { now = now.copy(pos = ms, at = SystemClock.elapsedRealtime()); if (local) ctl?.seekTo(ms) else act("seek", ms / 1000) }
    fun shuffle() { ctl?.let { it.shuffleModeEnabled = !it.shuffleModeEnabled } }
    fun jump(i: Int) { if (local) ctl?.let { it.seekTo(i, 0L); it.play() } else act("qpos", i) }
    fun volume(v: Int) { now = now.copy(vol = v); act("vol", v) }
    fun step(up: Boolean) { act("step", if (up) 1 else -1) }
    fun mute() { act("mute", if (now.mute) 0 else 1) }
    fun power() { act("power", !(now.power ?: false)) }
}
