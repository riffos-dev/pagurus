@file:androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)

package de.pagurus.tv

import android.content.Context
import android.os.SystemClock
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.media3.common.MediaItem
import androidx.media3.common.Metadata
import androidx.media3.common.Player
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.DefaultAudioSink
import androidx.media3.exoplayer.audio.ForwardingAudioSink
import androidx.media3.exoplayer.audio.TeeAudioProcessor
import androidx.media3.extractor.metadata.icy.IcyInfo
import androidx.media3.extractor.metadata.id3.TextInformationFrame
import java.nio.ByteBuffer
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.sin

/*
 * RiffBeat: Spektrum des laufenden Tons fuer die Anzeige. Der Ton wird nur mitgelesen (TeeAudioProcessor), nicht
 * veraendert. Der AudioTrack puffert bis zu 0,75 s voraus, deshalb haengt an jedem Block seine Abspielzeit; die
 * Anzeige nimmt den Block, der gerade zu hoeren ist.
 */
object Beat {
    const val BANDS = 32
    private const val FFT = 1024
    private const val HIST = 160

    /** nur rechnen, solange die Oberflaeche zu sehen ist */
    @Volatile var active = false

    /** Radio: laufender Song aus dem Stream („Interpret - Titel“) */
    var song by mutableStateOf("")

    private val lock = Any()
    private val times = LongArray(HIST) { Long.MIN_VALUE }
    private val hist = Array(HIST) { FloatArray(BANDS) }
    private var head = 0
    private var posUs = Long.MIN_VALUE
    private var posAt = 0L
    private var running = false

    // ---- nur im Wiedergabe-Thread ----
    private var rate = 48000
    private var channels = 2
    private var pcm16 = true
    private var step = 1
    private var ptsUs = 0L
    private var ptsFrames = 0L
    private val block = FloatArray(FFT)
    private var fill = 0
    private var acc = 0f
    private var accN = 0
    private val re = FloatArray(FFT)
    private val im = FloatArray(FFT)
    private val window = FloatArray(FFT) { (0.5 - 0.5 * cos(2 * PI * it / FFT)).toFloat() }
    private val cosT = FloatArray(FFT / 2) { cos(2 * PI * it / FFT).toFloat() }
    private val sinT = FloatArray(FFT / 2) { sin(2 * PI * it / FFT).toFloat() }
    private var edges = IntArray(BANDS + 1)
    private var ref = 20f

    fun pcmFormat(sampleRate: Int, ch: Int, encoding: Int) {
        rate = sampleRate.coerceAtLeast(8000)
        channels = ch.coerceAtLeast(1)
        pcm16 = encoding == androidx.media3.common.C.ENCODING_PCM_16BIT
        step = Math.round(rate / 48000f).coerceAtLeast(1)          // 96/192 kHz ausduennen
        fill = 0; acc = 0f; accN = 0
        // Baender logarithmisch von 45 Hz bis 15 kHz, jedes mindestens eine FFT-Linie breit
        val hz = rate.toFloat() / step / FFT
        edges[0] = 1
        for (i in 1..BANDS) {
            val f = 45.0 * (15000.0 / 45.0).pow(i / BANDS.toDouble())
            edges[i] = maxOf(edges[i - 1] + 1, (f / hz).toInt()).coerceAtMost(FFT / 2)
        }
    }

    fun pts(us: Long) { if (us != ptsUs) { ptsUs = us; ptsFrames = 0 } }

    fun position(us: Long) = synchronized(lock) {
        if (us != Long.MIN_VALUE) { posUs = us; posAt = SystemClock.elapsedRealtimeNanos() }
    }

    fun running(on: Boolean) = synchronized(lock) { running = on; posAt = SystemClock.elapsedRealtimeNanos() }

    fun clear() {
        fill = 0; acc = 0f; accN = 0
        synchronized(lock) { times.fill(Long.MIN_VALUE); posUs = Long.MIN_VALUE }
    }

    fun feed(b: ByteBuffer) {
        val frames = b.remaining() / (2 * channels)
        if (!active || !pcm16) { ptsFrames += frames; fill = 0; return }
        for (n in 0 until frames) {
            var s = 0f
            for (c in 0 until channels) s += b.short
            acc += s / channels; accN++
            ptsFrames++
            if (accN >= step) {
                block[fill++] = acc / accN / 32768f
                acc = 0f; accN = 0
                if (fill == FFT) { fill = 0; analyse(ptsUs + ptsFrames * 1_000_000L / rate) }
            }
        }
    }

    private fun analyse(endUs: Long) {
        for (i in 0 until FFT) { re[i] = block[i] * window[i]; im[i] = 0f }
        fft()
        synchronized(lock) {
            val out = hist[head]
            var top = -60f
            for (i in 0 until BANDS) {
                var p = 0f
                for (k in edges[i] until maxOf(edges[i + 1], edges[i] + 1)) {
                    if (k < FFT / 2) p = maxOf(p, re[k] * re[k] + im[k] * im[k])
                }
                val db = 10f * log10(p + 1e-6f) + i * 0.7f         // Hoehen etwas anheben, sonst zappelt nur der Bass
                if (db > top) top = db
                out[i] = db
            }
            // Bezugspegel folgt der Musik: leise Stuecke schlagen genauso aus, Stille bleibt Stille
            ref = maxOf(8f, if (top > ref) ref + (top - ref) * 0.5f else ref - 0.05f)
            for (i in 0 until BANDS) out[i] = ((out[i] - ref + 36f) / 36f).coerceIn(0f, 1f)
            times[head] = endUs
            head = (head + 1) % HIST
        }
    }

    private fun fft() {
        var j = 0
        for (i in 1 until FFT) {
            var bit = FFT shr 1
            while (j and bit != 0) { j = j xor bit; bit = bit shr 1 }
            j = j or bit
            if (i < j) { val t = re[i]; re[i] = re[j]; re[j] = t }     // im ist hier ueberall 0
        }
        var len = 2
        while (len <= FFT) {
            val half = len / 2
            val inc = FFT / len
            var i = 0
            while (i < FFT) {
                var k = 0
                for (a in i until i + half) {
                    val b = a + half
                    val tr = re[b] * cosT[k] + im[b] * sinT[k]
                    val ti = im[b] * cosT[k] - re[b] * sinT[k]
                    re[b] = re[a] - tr; im[b] = im[a] - ti
                    re[a] += tr; im[a] += ti
                    k += inc
                }
                i += len
            }
            len = len shl 1
        }
    }

    /** Baender, die gerade zu hoeren sind; false = kein Ton. */
    fun now(out: FloatArray): Boolean = synchronized(lock) {
        if (!running || posUs == Long.MIN_VALUE) return@synchronized false
        val t = posUs + minOf((SystemClock.elapsedRealtimeNanos() - posAt) / 1000, 500_000L)
        var best = -1
        var dist = 120_000L
        for (i in 0 until HIST) {
            if (times[i] == Long.MIN_VALUE) continue
            val d = kotlin.math.abs(times[i] - t)
            if (d < dist) { dist = d; best = i }
        }
        if (best < 0) return@synchronized false
        hist[best].copyInto(out)
        true
    }

    // ---------- Anschluss an ExoPlayer ----------
    fun renderers(ctx: Context) = object : DefaultRenderersFactory(ctx) {
        override fun buildAudioSink(context: Context, enableFloatOutput: Boolean, enableAudioTrackPlaybackParams: Boolean): AudioSink {
            val tee = TeeAudioProcessor(object : TeeAudioProcessor.AudioBufferSink {
                override fun flush(sampleRateHz: Int, channelCount: Int, encoding: Int) = pcmFormat(sampleRateHz, channelCount, encoding)
                override fun handleBuffer(buffer: ByteBuffer) = feed(buffer)
            })
            val sink = DefaultAudioSink.Builder(context)
                .setEnableFloatOutput(enableFloatOutput)
                .setEnableAudioTrackPlaybackParams(enableAudioTrackPlaybackParams)
                .setAudioProcessors(arrayOf(tee))
                .build()
            return object : ForwardingAudioSink(sink) {
                override fun handleBuffer(buffer: ByteBuffer, presentationTimeUs: Long, encodedAccessUnitCount: Int): Boolean {
                    pts(presentationTimeUs)
                    return super.handleBuffer(buffer, presentationTimeUs, encodedAccessUnitCount)
                }
                override fun getCurrentPositionUs(sourceEnded: Boolean): Long =
                    super.getCurrentPositionUs(sourceEnded).also { position(it) }
                override fun play() { super.play(); running(true) }
                override fun pause() { super.pause(); running(false) }
                override fun flush() { super.flush(); clear() }
                override fun reset() { super.reset(); running(false); clear() }
            }
        }
    }

    /** Format und Bitrate des laufenden Titels, z. B. „FLAC · 24 Bit / 96 kHz · 2845 kbit/s“ */
    var format by mutableStateOf("")

    fun formatListener() = object : Player.Listener {
        private val main = android.os.Handler(android.os.Looper.getMainLooper())
        private val sizes = java.util.Collections.synchronizedMap(HashMap<String, Long>())     // Adresse -> Dateigroesse (0 = unbekannt)

        override fun onEvents(player: Player, events: Player.Events) {
            if (events.containsAny(Player.EVENT_TRACKS_CHANGED, Player.EVENT_TIMELINE_CHANGED, Player.EVENT_PLAYBACK_STATE_CHANGED, Player.EVENT_MEDIA_ITEM_TRANSITION)) update(player)
        }

        private fun update(player: Player) {
            val g = player.currentTracks.groups.firstOrNull { it.type == androidx.media3.common.C.TRACK_TYPE_AUDIO && it.isSelected }
            val i = g?.let { t -> (0 until t.length).firstOrNull { t.isTrackSelected(it) } }
            if (g == null || i == null) { format = ""; return }
            val f = g.getTrackFormat(i)
            val mime = f.sampleMimeType ?: ""
            val name = when {
                "flac" in mime -> "FLAC"
                "mpeg" in mime -> "MP3"
                "mp4a" in mime -> "AAC"
                "alac" in mime -> "ALAC"
                "opus" in mime -> "Opus"
                "vorbis" in mime -> "Ogg Vorbis"
                "raw" in mime -> "WAV"
                else -> mime.substringAfter('/').uppercase()
            }
            val bits = if (name in setOf("FLAC", "ALAC", "WAV")) when (f.pcmEncoding) {
                androidx.media3.common.C.ENCODING_PCM_16BIT -> 16
                androidx.media3.common.C.ENCODING_PCM_24BIT -> 24
                androidx.media3.common.C.ENCODING_PCM_32BIT -> 32
                else -> 0
            } else 0
            val khz = if (f.sampleRate > 0) (if (f.sampleRate % 1000 == 0) "${f.sampleRate / 1000}" else "${f.sampleRate / 100 / 10.0}".replace('.', ',')) + " kHz" else ""
            // FLAC nennt keine Bitrate: aus Dateigroesse und Laufzeit
            var rate = if (f.bitrate > 0) f.bitrate / 1000 else 0
            val url = player.currentMediaItem?.localConfiguration?.uri?.toString() ?: ""
            val dur = player.duration
            if (rate == 0 && dur > 0 && url.startsWith("http")) {
                val size = sizes[url]
                if (size == null) {
                    sizes[url] = 0
                    Thread {
                        val n = sizeOf(url)
                        sizes[url] = n
                        if (n > 0) main.post { if (player.currentMediaItem?.localConfiguration?.uri?.toString() == url) update(player) }
                    }.start()
                } else if (size > 0) rate = (size * 8 / dur).toInt()
            }
            format = listOf(name, listOf(if (bits > 0) "$bits Bit" else "", khz).filter { it.isNotEmpty() }.joinToString(" / "),
                if (rate > 0) "$rate kbit/s" else "").filter { it.isNotEmpty() }.joinToString("  ·  ")
        }

        /** Dateigroesse ueber ein Byte Range-Abruf (Content-Range: bytes 0-0/<Groesse>) */
        private fun sizeOf(url: String): Long = runCatching {
            val c = java.net.URL(url).openConnection() as java.net.HttpURLConnection
            c.connectTimeout = 5000; c.readTimeout = 8000
            c.setRequestProperty("Range", "bytes=0-0")
            try {
                if (c.responseCode == 206) c.getHeaderField("Content-Range")?.substringAfterLast('/')?.toLongOrNull() ?: 0L else 0L
            } finally { c.disconnect() }
        }.getOrDefault(0L)
    }

    /** Songtitel, den der Sender im Stream mitschickt (ICY bei MP3/AAC, ID3 bei HLS). */
    fun songListener() = object : Player.Listener {
        private var a = ""
        private var t = ""
        override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) { song = ""; a = ""; t = "" }
        override fun onMetadata(metadata: Metadata) {
            for (i in 0 until metadata.length()) {
                when (val e = metadata.get(i)) {
                    is IcyInfo -> e.title?.let { song = it.trim().trim('-').trim() }
                    is TextInformationFrame -> {
                        val v = e.values.firstOrNull()?.trim() ?: ""
                        if (e.id == "TPE1") a = v
                        if (e.id == "TIT2") t = v
                        if (e.id == "TPE1" || e.id == "TIT2") song = listOf(a, t).filter { it.isNotEmpty() }.joinToString(" - ")
                    }
                }
            }
        }
    }
}
