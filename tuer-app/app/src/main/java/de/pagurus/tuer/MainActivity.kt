package de.pagurus.tuer

import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import kotlin.math.roundToInt

/**
 * Tuerspion fuer ein Android-Tablet: zeigt die Seite /wd/<tafel>/tuer der Pagurus Cloud im Vollbild.
 * Die Seite meldet sich ueber window.TuerApp: hell()/dunkel() (Bildschirm), klingel() (Ton + hell), admin().
 * Der Bildschirm bleibt immer an (Device Owner: STAY_ON_WHILE_PLUGGED_IN) und wird nur gedimmt –
 * so reagiert die Seite sofort auf die Klingel, ohne dass Android sie schlafen legt.
 */
class MainActivity : Activity() {
    private lateinit var cfg: Config
    private lateinit var web: WebView
    private lateinit var info: TextView
    private val ui = Handler(Looper.getMainLooper())
    private var kioskPause = false
    private var geladen = false
    private var fehlgeschlagen = false   // Ladefehler der aktuellen Seite (Fehlerseite zaehlt nicht als geladen)
    private var wake: PowerManager.WakeLock? = null
    lateinit var sprech: Sprech
    lateinit var radio: Radio
    private var proxy: LokalProxy? = null      // 127.0.0.1 -> Cloud, damit Kamera/Mikrofon (Video-Sprechen) erlaubt sind

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON or WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
            or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        cfg = Config(this)
        cfg.ausIntent(intent)
        sprech = Sprech(this, cfg)
        radio = Radio(this)
        mikro()
        WebView.setWebContentsDebuggingEnabled(false)
        web = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#0A0E12"))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false
            settings.cacheMode = android.webkit.WebSettings.LOAD_NO_CACHE
            addJavascriptInterface(JsBridge(this@MainActivity), "TuerApp")
            webChromeClient = object : WebChromeClient() {
                /** Kamera/Mikrofon fuer das Video-Gegensprechen: nur fuer die eigene Seite (Weiterleiter oder Cloud) */
                override fun onPermissionRequest(req: PermissionRequest) {
                    val h = req.origin?.host ?: ""
                    val ok = h == "127.0.0.1" || h == try { java.net.URL(cfg.cloud).host } catch (_: Exception) { "" }
                    runOnUiThread {
                        if (!ok) { req.deny(); return@runOnUiThread }
                        mikro()
                        val r = req.resources.filter { it == PermissionRequest.RESOURCE_VIDEO_CAPTURE || it == PermissionRequest.RESOURCE_AUDIO_CAPTURE }
                        if (r.isEmpty()) req.deny() else req.grant(r.toTypedArray())
                    }
                }
            }
            webViewClient = object : WebViewClient() {
                override fun onReceivedError(v: WebView, r: WebResourceRequest, e: WebResourceError) {
                    if (r.isForMainFrame) fehler("Cloud nicht erreichbar (${e.description}) – neuer Versuch in 10 s")
                }
                override fun onReceivedHttpError(v: WebView, r: WebResourceRequest, res: WebResourceResponse) {
                    if (!r.isForMainFrame) return          // z. B. 404 "Unbekannte Wandtafel" (noch nicht gebunden): nicht als geladen werten
                    fehler(if (res.statusCode == 404) "Wandtafel unbekannt – in der Cloud eine Tafel an dieses Gerät (feste IP) binden. Neuer Versuch in 10 s"
                           else "Cloud antwortet mit HTTP ${res.statusCode} – neuer Versuch in 10 s")
                }
                override fun onPageFinished(v: WebView, url: String) {
                    if (fehlgeschlagen || url.startsWith("data:") || url.startsWith("about:")) return
                    geladen = true; info.visibility = View.GONE
                }
                override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest) = !eigeneSeite(r.url.toString())
            }
        }
        info = TextView(this).apply {
            setTextColor(Color.parseColor("#E5534B")); textSize = 16f; setPadding(32, 24, 32, 24)
            setBackgroundColor(Color.parseColor("#E6000000")); visibility = View.GONE
            setOnClickListener { adminFragen() }
        }
        val root = android.widget.FrameLayout(this)
        root.addView(web)
        root.addView(info, android.widget.FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM))
        setContentView(root)
        helligkeit(cfg.hell)
        if (cfg.eingerichtet) laden() else einrichten()
        ui.postDelayed(object : Runnable {          // Waechter: Seite haengt oder Cloud war weg
            override fun run() { if (!geladen && cfg.eingerichtet) laden(); ui.postDelayed(this, 10_000) }
        }, 10_000)
        netzBeobachten()
    }

    /** Sobald das WLAN (wieder) da ist und die Seite fehlt: sofort neu laden statt auf den Waechter zu warten */
    private fun netzBeobachten() {
        if (Build.VERSION.SDK_INT < 24) return
        try {
            val cm = getSystemService(CONNECTIVITY_SERVICE) as android.net.ConnectivityManager
            cm.registerDefaultNetworkCallback(object : android.net.ConnectivityManager.NetworkCallback() {
                override fun onAvailable(n: android.net.Network) {
                    ui.postDelayed({ if (!geladen && cfg.eingerichtet) laden() }, 1500)
                }
            })
        } catch (_: Exception) { }
    }

    /** Mikrofon fuers Gegensprechen: als Device Owner still erlauben, sonst einmal fragen */
    fun mikro() {
        if (sprech.mikroErlaubt() && kameraErlaubt()) return
        if (Kiosk.mikroErlauben(this) && Kiosk.kameraErlauben(this)) return
        try { requestPermissions(arrayOf(android.Manifest.permission.RECORD_AUDIO, android.Manifest.permission.CAMERA), 7) } catch (_: Exception) { }
    }

    fun kameraErlaubt() = Build.VERSION.SDK_INT < 23 ||
        checkSelfPermission(android.Manifest.permission.CAMERA) == android.content.pm.PackageManager.PERMISSION_GRANTED

    override fun onDestroy() {
        sprech.stop()
        radio.freigeben()
        proxy?.stop()
        anruf(false)
        super.onDestroy()
    }

    fun laden() { geladen = false; fehlgeschlagen = false; web.loadUrl(seite()) }

    /** Adresse der Tuer-Seite: ueber den lokalen Weiterleiter (sicherer Kontext), sonst direkt */
    private fun seite(): String {
        val p = proxy
        if (p == null || p.ziel != cfg.cloud) {
            p?.stop()
            proxy = try { LokalProxy(cfg.cloud).takeIf { it.start() } } catch (_: Exception) { null }
        }
        return proxy?.let { cfg.url().replaceFirst(cfg.cloud, it.basis()) } ?: cfg.url()
    }

    private fun eigeneSeite(u: String) = u.startsWith(cfg.cloud) || (proxy?.let { u.startsWith(it.basis()) } ?: false)

    // ---- Video-Gegensprechen: Lautsprecher, Kommunikationsmodus, Lautstaerke
    private var altModus = -1
    fun anruf(an: Boolean) {
        try {
            val am = getSystemService(Context.AUDIO_SERVICE) as AudioManager
            radio.gespraech(an)
            if (an) {
                if (altModus < 0) altModus = am.mode
                am.mode = AudioManager.MODE_IN_COMMUNICATION
                @Suppress("DEPRECATION") am.isSpeakerphoneOn = true
                val max = am.getStreamMaxVolume(AudioManager.STREAM_VOICE_CALL)
                am.setStreamVolume(AudioManager.STREAM_VOICE_CALL, (max * cfg.sprechLaut / 100f).roundToInt().coerceIn(1, max), 0)
                helligkeit(cfg.hell)
            } else if (altModus >= 0) {
                am.mode = altModus; altModus = -1
            }
        } catch (_: Exception) { }
    }

    private fun fehler(t: String) {
        geladen = false
        fehlgeschlagen = true
        info.text = "$t\n${cfg.url()}"
        info.visibility = View.VISIBLE
        helligkeit(cfg.hell)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (cfg.ausIntent(intent)) laden()
    }

    override fun onResume() {
        super.onResume()
        ui.removeCallbacks(btZurueck)
        vollbild()
        web.onResume()
        if (cfg.kiosk && !kioskPause && cfg.eingerichtet) Kiosk.an(this)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) vollbild()
    }

    @Suppress("DEPRECATION")
    private fun vollbild() {
        window.decorView.systemUiVisibility = (View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or View.SYSTEM_UI_FLAG_FULLSCREEN
            or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_LAYOUT_STABLE
            or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN)
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.keyCode == KeyEvent.KEYCODE_BACK) return true      // nie beenden
        return super.dispatchKeyEvent(event)
    }

    // ---- Bildschirm
    fun helligkeit(prozent: Int) {
        val lp = window.attributes
        lp.screenBrightness = if (prozent <= 0) 0.004f else prozent / 100f
        window.attributes = lp
    }

    /** Klingel: Bildschirm sicher an (falls Android ihn doch abgeschaltet hat), hell, Ton */
    @SuppressLint("WakelockTimeout")
    @Suppress("DEPRECATION")
    fun klingel() {
        helligkeit(cfg.hell)
        radio.ducken()
        try {
            val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
            if (!pm.isInteractive) {
                wake?.let { if (it.isHeld) it.release() }
                wake = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP, "tuer:klingel")
                    .apply { acquire(15_000) }
            }
        } catch (_: Exception) { }
        gong()
    }

    private var player: MediaPlayer? = null
    private var gongBis = 0L

    /** Tuergong ueber den Wecker-Kanal (klingelt auch, wenn Medien stumm sind), Lautstaerke aus den Einstellungen */
    fun gong() {
        val jetzt = System.currentTimeMillis()
        if (jetzt < gongBis) return                    // laeuft schon (doppelte Meldung)
        gongBis = jetzt + 3000L * cfg.gongs
        try {
            val am = getSystemService(Context.AUDIO_SERVICE) as AudioManager
            val max = am.getStreamMaxVolume(AudioManager.STREAM_ALARM)
            am.setStreamVolume(AudioManager.STREAM_ALARM, (max * cfg.laut / 100f).roundToInt().coerceIn(0, max), 0)
        } catch (_: Exception) { }
        try {
            player?.release()
            var rest = cfg.gongs
            player = MediaPlayer().apply {
                setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
                val fd = resources.openRawResourceFd(R.raw.gong)
                setDataSource(fd.fileDescriptor, fd.startOffset, fd.length); fd.close()
                setOnCompletionListener { mp -> if (--rest > 0) mp.start() else { mp.release(); player = null } }
                prepare(); start()
            }
        } catch (_: Exception) { }
    }

    // ---- Einrichtung / Admin
    private fun feld(hint: String, wert: String, typ: Int = InputType.TYPE_CLASS_TEXT) = EditText(this).apply {
        this.hint = hint; setText(wert); inputType = typ; setSingleLine()
    }

    private fun spalte(vararg v: View) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL; setPadding(48, 16, 48, 0)
        v.forEach { addView(it) }
    }

    private fun label(t: String) = TextView(this).apply { text = t; setPadding(0, 18, 0, 0) }

    fun einrichten() {
        val c = feld("http://192.168.4.102:8080", cfg.cloud, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI)
        val k = feld("-", cfg.key)
        val p = feld("5555", cfg.pin, InputType.TYPE_CLASS_NUMBER)
        val h = feld("100", cfg.hell.toString(), InputType.TYPE_CLASS_NUMBER)
        val d = feld("1", cfg.dunkel.toString(), InputType.TYPE_CLASS_NUMBER)
        val l = feld("80", cfg.laut.toString(), InputType.TYPE_CLASS_NUMBER)
        val g = feld("2", cfg.gongs.toString(), InputType.TYPE_CLASS_NUMBER)
        val sl = feld("90", cfg.sprechLaut.toString(), InputType.TYPE_CLASS_NUMBER)
        AlertDialog.Builder(this)
            .setTitle("Türspion einrichten")
            .setView(android.widget.ScrollView(this).apply { addView(spalte(
                label("Adresse der Pagurus Cloud"), c,
                label("Schlüssel der Wandtafel („-“, wenn die Tafel an dieses Tablet gebunden ist)"), k,
                label("Admin-PIN (5× auf die Uhr tippen)"), p,
                label("Helligkeit hell / gedimmt in %"), h, d,
                label("Klingel: Lautstärke in % und Anzahl Gongs"), l, g,
                label("Gegensprechen: Lautstärke in %"), sl)) })
            .setCancelable(cfg.eingerichtet)
            .setPositiveButton("Speichern") { _, _ ->
                cfg.cloud = c.text.toString(); cfg.key = k.text.toString(); cfg.pin = p.text.toString()
                h.text.toString().toIntOrNull()?.let { cfg.hell = it }
                d.text.toString().toIntOrNull()?.let { cfg.dunkel = it }
                l.text.toString().toIntOrNull()?.let { cfg.laut = it }
                g.text.toString().toIntOrNull()?.let { cfg.gongs = it }
                sl.text.toString().toIntOrNull()?.let { cfg.sprechLaut = it }
                cfg.eingerichtet = true
                helligkeit(cfg.hell)
                laden()
                if (cfg.kiosk && !kioskPause) Kiosk.an(this)
            }
            .show()
    }

    fun btKoppeln() = BtKoppeln(this).zeigen()

    /** Lautsprecher koppeln ueber die Bluetooth-Einstellungen von Android (Koppel-Dialog funktioniert dort);
     *  nach 5 Minuten kommt die Tuer-Seite von selbst zurueck. */
    private val btZurueck = Runnable {
        try { startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT or Intent.FLAG_ACTIVITY_NEW_TASK)) } catch (_: Exception) { }
    }
    fun btEinstellungen() {
        Kiosk.btErlauben(this)
        if (Kiosk.btEinstellungen(this)) { ui.removeCallbacks(btZurueck); ui.postDelayed(btZurueck, 5 * 60_000L) }
        else btKoppeln()
    }

    fun adminFragen() {
        val p = feld("PIN", "", InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_VARIATION_PASSWORD)
        AlertDialog.Builder(this).setTitle("Admin-PIN").setView(spalte(p))
            .setPositiveButton("OK") { _, _ -> if (p.text.toString() == cfg.pin) adminMenue() }
            .setNegativeButton("Abbrechen", null).show()
    }

    private fun adminMenue() {
        val owner = Kiosk.istOwner(this)
        val punkte = arrayOf(
            "Einstellungen (Cloud, Tafel, Helligkeit)",
            "Seite neu laden",
            "Klingelton testen",
            if (kioskPause || !cfg.kiosk) "Kiosk wieder einschalten" else "Kiosk beenden",
            "Android-Einstellungen öffnen",
            "Bluetooth-Lautsprecher koppeln (Radio)",
            "Bluetooth-Liste der App (Ersatz)",
            "Kiosk dauerhaft aus (Device Owner entfernen)",
            "Info")
        AlertDialog.Builder(this).setTitle("Türspion ${BuildConfig.VERSION_NAME} Beta" + if (owner) "" else " · kein Device Owner")
            .setItems(punkte) { _, i ->
                when (i) {
                    0 -> einrichten()
                    1 -> laden()
                    2 -> { gongBis = 0; gong() }
                    3 -> if (kioskPause || !cfg.kiosk) { cfg.kiosk = true; kioskPause = false; Kiosk.an(this) }
                         else { kioskPause = true; Kiosk.aus(this) }
                    4 -> { kioskPause = true; Kiosk.aus(this)
                           try { startActivity(Intent(Settings.ACTION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } catch (_: Exception) { } }
                    5 -> btEinstellungen()
                    6 -> btKoppeln()
                    7 -> { cfg.kiosk = false; kioskPause = true; Kiosk.ownerEntfernen(this) }
                    8 -> AlertDialog.Builder(this).setTitle("Info").setMessage(
                        "Version ${BuildConfig.VERSION_NAME} (RiffOS Beta)\nSeite: ${cfg.url()}\nDevice Owner: ${if (owner) "ja" else "nein"}\n" +
                        "Mikrofon (Gegensprechen): ${if (sprech.mikroErlaubt()) "erlaubt" else "nicht erlaubt"}\n" +
                        "Kamera (Video-Sprechen): ${if (kameraErlaubt()) "erlaubt" else "nicht erlaubt"}\n" +
                        "Weiterleiter: ${proxy?.basis() ?: "aus"}\n" +
                        "Radio: ${radio.name.ifEmpty { "–" }} · Ausgang: ${radio.btAusgang().ifEmpty { "Tablet-Lautsprecher" }}\n\n" +
                        "Kiosk einrichten (einmalig, ohne Google-Konto auf dem Tablet):\n" +
                        "adb shell dpm set-device-owner de.pagurus.tuer/.AdminReceiver").setPositiveButton("OK", null).show()
                }
            }.show()
    }
}

/** window.TuerApp fuer tuer.html */
class JsBridge(private val a: MainActivity) {
    private val cfg = Config(a)
    @JavascriptInterface fun hell() = a.runOnUiThread { a.helligkeit(cfg.hell) }
    @JavascriptInterface fun dunkel() = a.runOnUiThread { a.helligkeit(cfg.dunkel) }
    /** eingestellte Helligkeit „gedimmt“ in % (die Seite legt nur bei 0 % eine schwarze Abdeckung drueber) */
    @JavascriptInterface fun dimPct(): Int = cfg.dunkel
    @JavascriptInterface fun klingel(name: String) = a.runOnUiThread { a.klingel() }
    @JavascriptInterface fun admin() = a.runOnUiThread { a.adminFragen() }
    @JavascriptInterface fun version(): String = BuildConfig.VERSION_NAME
    /** Gegensprechen: Verbindung zur Sprechstelle auf/zu (on = false beendet) */
    @JavascriptInterface fun talk(ip: String, port: Int, on: Boolean) {
        if (on && ip.isNotEmpty()) { try { a.sprech.start(ip, port) } catch (_: Exception) { } } else a.sprech.stop()
        a.runOnUiThread { a.radio.gespraech(on && ip.isNotEmpty()) }
    }
    /** Sprechtaste gedrueckt/losgelassen */
    @JavascriptInterface fun ptt(down: Boolean) {
        if (down && !a.sprech.mikroErlaubt()) a.runOnUiThread { a.mikro() }
        a.sprech.ptt = down
    }
    @JavascriptInterface fun talkState(): String = a.sprech.zustand()
    /** Video-Gegensprechen laeuft (true) / beendet (false) */
    @JavascriptInterface fun anruf(on: Boolean) = a.runOnUiThread { a.anruf(on) }
    /** Internetradio: Sender abspielen / stoppen, Lautstaerke 0..100, Zustand als JSON (state,name,url,title,err,vol,bt) */
    @JavascriptInterface fun radio(url: String, name: String) = a.runOnUiThread { a.radio.spielen(url, name) }
    /** Musik-Fernbedienung: einen ganzen Titel spielen (am Ende Zustand „ende“, kein Neuverbinden), anhalten/weiter */
    @JavascriptInterface fun radioOnce(url: String, name: String) = a.runOnUiThread { a.radio.spielen(url, name, true) }
    @JavascriptInterface fun radioPause(on: Boolean) = a.runOnUiThread { a.radio.pause(on) }
    @JavascriptInterface fun radioStop() = a.runOnUiThread { a.radio.stopp() }
    @JavascriptInterface fun radioVol(pct: Int) = a.runOnUiThread { a.radio.laut(pct) }
    @JavascriptInterface fun radioState(): String = a.radio.json()
    /** Bluetooth-Lautsprecher koppeln (Dialog der App, Kiosk bleibt an) */
    @JavascriptInterface fun bt() = a.runOnUiThread { a.btEinstellungen() }
}
