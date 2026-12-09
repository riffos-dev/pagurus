package de.pagurus.tuer

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.os.SystemClock
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress
import kotlin.concurrent.thread
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * Gegensprechen mit der Sprechstelle an der Haustuer (Pagurus OS Intercom, ESP32 Audio Kit) per UDP.
 * Protokoll wie esp32/src/sprech_a1s.h: 16 kHz, 16 Bit mono, 20-ms-Pakete.
 *   "PGH" Hallo (jede Sekunde), "PGK" Antwort, "PGA" seq(u16 LE) + PCM in beide Richtungen.
 * Wechselsprechen: solange ptt gedrueckt ist, geht das Tablet-Mikrofon raus und die Wiedergabe ist stumm.
 */
class Sprech(private val ctx: Context, private val cfg: Config) {
    @Volatile var ptt = false
    @Volatile private var laeuft = false
    @Volatile var ackAt = 0L; private set
    @Volatile var rxAt = 0L; private set
    @Volatile var rxPk = 0; private set
    @Volatile var txPk = 0; private set
    @Volatile var pegelRein = 0; private set
    @Volatile var pegelRaus = 0; private set
    private var sock: DatagramSocket? = null
    private var ziel: InetSocketAddress? = null
    private var lautVorher = -1

    fun mikroErlaubt() = ctx.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    @Synchronized fun start(ip: String, port: Int) {
        val neu = InetSocketAddress(ip, port)
        if (laeuft && neu == ziel) return
        stop()
        val s = DatagramSocket().apply { soTimeout = 300 }
        sock = s; ziel = neu; laeuft = true
        ackAt = 0; rxAt = 0; rxPk = 0; txPk = 0
        try {                                          // Lautstaerke fuers Gespraech (Medien-Kanal)
            val am = ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager
            val max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
            lautVorher = am.getStreamVolume(AudioManager.STREAM_MUSIC)
            am.setStreamVolume(AudioManager.STREAM_MUSIC, (max * cfg.sprechLaut / 100f).roundToInt().coerceIn(0, max), 0)
        } catch (_: Exception) { }
        thread(name = "sprech-rx") { empfang(s, neu) }
        thread(name = "sprech-tx") { senden(s, neu) }
    }

    @Synchronized fun stop() {
        laeuft = false; ptt = false
        sock?.close(); sock = null; ziel = null
        if (lautVorher >= 0) try {
            (ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager).setStreamVolume(AudioManager.STREAM_MUSIC, lautVorher, 0)
        } catch (_: Exception) { }
        lautVorher = -1
    }

    fun aktiv() = laeuft

    fun zustand(): String {
        val t = SystemClock.elapsedRealtime()
        return "{\"on\":$laeuft,\"ok\":${laeuft && t - ackAt < 3000},\"rx\":${laeuft && t - rxAt < 400}," +
            "\"ptt\":$ptt,\"mic\":${mikroErlaubt()},\"rx_pkts\":$rxPk,\"tx_pkts\":$txPk,\"in\":$pegelRein,\"out\":$pegelRaus}"
    }

    private fun empfang(s: DatagramSocket, z: InetSocketAddress) {
        val min = AudioTrack.getMinBufferSize(RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val track = AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setAudioFormat(AudioFormat.Builder().setSampleRate(RATE).setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
            .setBufferSizeInBytes(maxOf(min, RATE * 2 / 4))          // 250 ms
            .setTransferMode(AudioTrack.MODE_STREAM).build()
        val buf = ByteArray(1500)
        val pk = DatagramPacket(buf, buf.size)
        var spielt = false
        try {
            track.play()
            while (laeuft) {
                try { pk.length = buf.size; s.receive(pk) } catch (_: java.net.SocketTimeoutException) { continue }
                if (pk.address != z.address) continue
                val n = pk.length
                if (n >= 3 && buf[0] == 'P'.code.toByte() && buf[1] == 'G'.code.toByte()) {
                    val now = SystemClock.elapsedRealtime()
                    when (buf[2]) {
                        'K'.code.toByte() -> ackAt = now
                        'A'.code.toByte() -> if (n > 5) {
                            ackAt = now; rxAt = now; rxPk++
                            pegelRein = pegel(buf, 5, n - 5)
                            if (ptt) { if (spielt) { track.pause(); track.flush(); spielt = false } }
                            else {
                                if (!spielt) { track.play(); spielt = true }
                                track.write(buf, 5, n - 5)
                            }
                        }
                    }
                }
            }
        } catch (_: Exception) {
        } finally {
            try { track.stop() } catch (_: Exception) { }
            track.release()
        }
    }

    @SuppressLint("MissingPermission")
    private fun senden(s: DatagramSocket, z: InetSocketAddress) {
        var rec: AudioRecord? = null
        var seq = 0
        var hallo = 0L
        val pcm = ShortArray(FRAME)
        val pk = ByteArray(5 + FRAME * 2)
        val hi = "PGH".toByteArray()
        try {
            while (laeuft) {
                val now = SystemClock.elapsedRealtime()
                if (now - hallo >= 1000) { hallo = now; s.send(DatagramPacket(hi, hi.size, z)) }
                if (ptt && mikroErlaubt()) {
                    val r = rec ?: AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, RATE, AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT, maxOf(AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO,
                            AudioFormat.ENCODING_PCM_16BIT), FRAME * 2 * 8)).also { rec = it }
                    if (r.recordingState != AudioRecord.RECORDSTATE_RECORDING) r.startRecording()
                    val n = r.read(pcm, 0, FRAME)
                    if (n <= 0) { Thread.sleep(10); continue }
                    pk[0] = 'P'.code.toByte(); pk[1] = 'G'.code.toByte(); pk[2] = 'A'.code.toByte()
                    pk[3] = (seq and 0xFF).toByte(); pk[4] = ((seq shr 8) and 0xFF).toByte(); seq++
                    var spitze = 0
                    for (i in 0 until n) {
                        val v = pcm[i].toInt()
                        pk[5 + 2 * i] = (v and 0xFF).toByte(); pk[6 + 2 * i] = ((v shr 8) and 0xFF).toByte()
                        if (abs(v) > spitze) spitze = abs(v)
                    }
                    pegelRaus = spitze * 100 / 32767
                    s.send(DatagramPacket(pk, 5 + n * 2, z)); txPk++
                } else {
                    rec?.let { if (it.recordingState == AudioRecord.RECORDSTATE_RECORDING) it.stop() }
                    pegelRaus = 0
                    Thread.sleep(20)
                }
            }
        } catch (_: Exception) {
        } finally {
            try { rec?.stop() } catch (_: Exception) { }
            rec?.release()
        }
    }

    private fun pegel(b: ByteArray, o: Int, n: Int): Int {
        var m = 0
        var i = o
        while (i + 1 < o + n) { val v = abs(((b[i + 1].toInt() shl 8) or (b[i].toInt() and 0xFF)).toShort().toInt()); if (v > m) m = v; i += 8 }
        return m * 100 / 32767
    }

    companion object { const val RATE = 16000; const val FRAME = 320 }
}
