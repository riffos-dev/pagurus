package de.pagurus.tuer

import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import org.json.JSONObject
import kotlin.math.roundToInt

/**
 * Internetradio fuer die Radio-Seite der Haussteuerung (window.TuerApp.radio…).
 * Spielt ueber den Medien-Kanal – ist ein Bluetooth-Lautsprecher verbunden, leitet Android den Ton von selbst dorthin.
 * Klingel: Radio wird leiser, Gespraech (Gegensprechen/Video): Radio pausiert und laeuft danach weiter.
 */
class Radio(private val ctx: Context) {
    private val ui = Handler(Looper.getMainLooper())
    private val p = ctx.getSharedPreferences("radio", Context.MODE_PRIVATE)
    private val am = ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private var player: ExoPlayer? = null
    @Volatile private var zustand = "aus"          // aus | verbindet | laeuft | fehler | ende (Titel zu Ende)
    @Volatile private var titel = ""               // ICY-Titel (laufendes Lied), wenn der Sender ihn schickt
    @Volatile private var fehler = ""
    @Volatile var name: String = p.getString("name", "") ?: ""; private set
    @Volatile var url: String = p.getString("url", "") ?: ""; private set
    private var pausiert = false                    // vom Gespraech angehalten
    private var vonHand = false                     // von der Musik-Fernbedienung angehalten
    private var einmal = false                      // ganzer Titel (Musik-Fernbedienung): am Ende nicht neu verbinden
    private var leise = 1f
    private var versuche = 0

    /** Sender abspielen (auf dem UI-Thread aufrufen) */
    fun spielen(u: String, n: String, nurEinmal: Boolean = false) {
        if (!u.startsWith("http://") && !u.startsWith("https://")) return
        url = u; name = n; titel = ""; fehler = ""; versuche = 0; pausiert = false; vonHand = false; einmal = nurEinmal
        if (!nurEinmal) p.edit().putString("url", u).putString("name", n).apply()
        starten()
    }

    /** Musik-Fernbedienung: anhalten / weiter (Titel laufen an derselben Stelle weiter) */
    fun pause(an: Boolean) {
        val pl = player ?: return
        if (an && zustand != "aus" && !vonHand) { vonHand = true; pl.playWhenReady = false }
        else if (!an && vonHand) { vonHand = false; if (!pausiert) pl.playWhenReady = true }
    }

    private fun starten() {
        val http = DefaultHttpDataSource.Factory().setUserAgent("RiffOS-Tuer/${BuildConfig.VERSION_NAME}")
            .setAllowCrossProtocolRedirects(true).setConnectTimeoutMs(10_000).setReadTimeoutMs(20_000)
        val pl = player ?: ExoPlayer.Builder(ctx).setMediaSourceFactory(DefaultMediaSourceFactory(http)).build().also { x ->
            x.setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA)
                .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), false)
            x.addListener(object : Player.Listener {
                override fun onPlaybackStateChanged(s: Int) {
                    zustand = when (s) {
                        Player.STATE_READY -> { versuche = 0; if (x.playWhenReady) "laeuft" else zustand }
                        Player.STATE_BUFFERING -> "verbindet"
                        Player.STATE_ENDED -> if (einmal) "ende" else { neuVersuch(); "verbindet" }
                        else -> zustand
                    }
                }
                override fun onPlayerError(e: PlaybackException) {
                    fehler = e.errorCodeName.removePrefix("ERROR_CODE_")
                    if (einmal) { zustand = "fehler"; return }
                    neuVersuch()
                }
                override fun onMediaMetadataChanged(m: MediaMetadata) {
                    titel = listOfNotNull(m.artist, m.title).joinToString(" – ").ifEmpty { m.station?.toString() ?: "" }
                }
            })
            player = x
        }
        zustand = "verbindet"
        pl.setMediaItem(MediaItem.fromUri(url))
        pl.volume = leise
        pl.prepare()
        pl.playWhenReady = true
    }

    /** Stream abgebrochen (WLAN weg, Server neu gestartet): bis zu 5 neue Versuche, dann Fehler */
    private fun neuVersuch() {
        if (zustand == "aus") return
        if (++versuche > 5) { zustand = "fehler"; player?.stop(); return }
        zustand = "verbindet"
        ui.postDelayed({ if (zustand != "aus" && !pausiert) starten() }, 2000L * versuche)
    }

    fun stopp() {
        zustand = "aus"; titel = ""; pausiert = false; vonHand = false
        ui.removeCallbacksAndMessages(null)
        player?.stop()
    }

    /** Gespraech beginnt/endet: Radio anhalten und danach weiterspielen */
    fun gespraech(an: Boolean) {
        val pl = player ?: return
        if (an && zustand != "aus" && !pausiert) { pausiert = true; pl.playWhenReady = false }
        else if (!an && pausiert) { pausiert = false; if (einmal) { if (!vonHand) pl.playWhenReady = true } else starten() }
    }

    /** Klingel: 30 s leiser */
    fun ducken() {
        val pl = player ?: return
        leise = 0.2f; pl.volume = leise
        ui.postDelayed({ leise = 1f; player?.volume = 1f }, 30_000)
    }

    fun freigeben() { ui.removeCallbacksAndMessages(null); player?.release(); player = null }

    // ---- Lautstaerke (Medien-Kanal; bei Bluetooth die Lautstaerke des Lautsprechers)
    fun laut(): Int {
        val max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC).coerceAtLeast(1)
        return (am.getStreamVolume(AudioManager.STREAM_MUSIC) * 100f / max).roundToInt()
    }

    fun laut(prozent: Int) {
        val max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
        am.setStreamVolume(AudioManager.STREAM_MUSIC, (max * prozent.coerceIn(0, 100) / 100f).roundToInt(), 0)
    }

    /** Name des verbundenen Bluetooth-Lautsprechers (leer = Tablet-Lautsprecher) */
    fun btAusgang(): String {
        if (Build.VERSION.SDK_INT < 23) return ""
        return try {
            am.getDevices(AudioManager.GET_DEVICES_OUTPUTS).firstOrNull {
                it.type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP || (Build.VERSION.SDK_INT >= 31 && it.type == AudioDeviceInfo.TYPE_BLE_SPEAKER)
            }?.productName?.toString() ?: ""
        } catch (_: Exception) { "" }
    }

    fun json(): String = JSONObject().apply {
        put("state", if ((pausiert || vonHand) && zustand != "aus") "pause" else zustand); put("name", name); put("url", url); put("title", titel)
        put("err", fehler); put("vol", laut()); put("bt", btAusgang())
    }.toString()
}
