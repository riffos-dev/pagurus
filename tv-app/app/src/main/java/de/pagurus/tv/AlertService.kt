package de.pagurus.tv

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import android.provider.Settings
import android.util.TypedValue
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow

/** Meldungen fuer die geoeffnete App, falls keine Einblendung ueber anderen Apps erlaubt ist. */
object AlertBus {
    private val _flow = MutableSharedFlow<Alert>(extraBufferCapacity = 16)
    val flow: SharedFlow<Alert> = _flow
    fun emit(a: Alert) { _flow.tryEmit(a) }
}

/** Meldungsarten, die nicht eingeblendet werden. */
private val QUIET = setOf("online", "offline", "info", "update")

/**
 * Laeuft im Hintergrund (Vordergrunddienst), holt Meldungen der Cloud per Long-Polling und blendet sie
 * ueber allen Apps ein: Klingel mit Kamerabild, sonst kurze Meldung (z. B. „Waschmaschine fertig“).
 * Einblenden braucht die Berechtigung „Ueber anderen Apps einblenden“
 * (adb shell appops set de.pagurus.tv SYSTEM_ALERT_WINDOW allow).
 */
class AlertService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var loop: Job? = null
    private var lastBell = 0L
    private lateinit var prefs: Prefs
    private lateinit var wm: WindowManager

    private var toastBox: LinearLayout? = null
    private var camView: View? = null
    private var camImage: ImageView? = null
    private var camText: TextView? = null
    private var camJob: Job? = null
    private var camUntil = 0L
    private var camPanel: LinearLayout? = null
    private var doorText: TextView? = null
    private var doorJob: Job? = null         // Schloss suchen, Rueckmeldung nach dem Oeffnen
    private var doorBusy = false
    private var bellTest = false             // „Klingel testen“: der Knopf oeffnet nichts

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        wm = getSystemService(WINDOW_SERVICE) as WindowManager
        val nm = getSystemService(NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(NotificationChannel(CH, "RiffControl Meldungen", NotificationManager.IMPORTANCE_MIN))
        }
        foreground()
    }

    /**
     * Nach jedem startForegroundService() noetig. Laeuft der Dienst schon, aber nicht im Vordergrund (TCL), kommt onCreate nicht mehr –
     * sonst beendet Android die App nach rund 30 s (ForegroundServiceDidNotStartInTimeException).
     */
    private fun foreground() {
        val n = (if (Build.VERSION.SDK_INT >= 26) Notification.Builder(this, CH) else @Suppress("DEPRECATION") Notification.Builder(this))
            .setContentTitle("RiffControl").setContentText("Meldungen und Klingel")
            .setSmallIcon(R.mipmap.ic_launcher).setOngoing(true).build()
        runCatching {
            if (Build.VERSION.SDK_INT >= 34) startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
            else startForeground(1, n)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        foreground()
        if (intent?.action == ACTION_TEST_BELL) { scope.launch { showBell(null, test = true) }; return START_STICKY }
        if (intent?.action == ACTION_TEST_TOAST) { showToast("RiffControl", "Test-Meldung"); return START_STICKY }
        if (prefs.token == null || !prefs.notify) { stopSelf(); return START_NOT_STICKY }
        if (loop?.isActive != true) loop = scope.launch { launch { pollCams() }; poll() }
        return START_STICKY
    }

    override fun onDestroy() {
        scope.cancel()
        runCatching { toastBox?.let { wm.removeView(it) } }
        runCatching { camView?.let { wm.removeView(it) } }
        super.onDestroy()
    }

    private suspend fun poll() {
        var last = -1L
        var fails = 0
        while (scope.isActive) {
            try {
                val api = Api(prefs.url, prefs.token)
                if (last < 0) last = api.alertsWait(Long.MAX_VALUE / 2, 0).second   // nur neue Meldungen
                val (list, l) = api.alertsWait(last, 25)
                last = maxOf(last, l)
                fails = 0
                val now = System.currentTimeMillis() / 1000.0
                for (a in list) {
                    if (a.kind in QUIET || now - a.ts > 120) continue
                    if (a.isBell) showBell(null)
                    else showToast(title(a), a.text)
                }
            } catch (e: AuthException) {
                delay(60_000)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                fails++
                delay(minOf(60_000L, 3_000L * fails))
            }
        }
    }

    /** Klingel/Bewegung aus der Kamera-Verwaltung der Cloud (falls vorhanden). */
    private suspend fun pollCams() {
        var seq = -1L
        while (scope.isActive) {
            try {
                val api = Api(prefs.url, prefs.token)
                if (seq < 0) seq = (api.cameraEvents(Long.MAX_VALUE / 2, 0) ?: run { delay(600_000); null })?.second ?: continue
                val r = api.cameraEvents(seq, 25)
                if (r == null) { seq = -1; delay(600_000); continue }
                seq = r.second               // springt nach Cloud-Neustart zurueck – einfach uebernehmen
                val now = System.currentTimeMillis() / 1000.0
                for (e in r.first) {
                    if (e.optString("kind") != "ring" || now - e.optDouble("ts", now) > 120) continue
                    val ids = e.optJSONArray("cams")?.let { a -> (0 until a.length()).map { a.optString(it) } }.orEmpty()
                    val cams = api.cameras()
                    val order = ids.mapNotNull { id -> cams.firstOrNull { it.cloudId == id } }.ifEmpty { cams }
                    showBell(order)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                delay(10_000)
            }
        }
    }

    private fun title(a: Alert) = when (a.kind) {
        "finished" -> "Fertig"
        "reminder" -> "Erinnerung"
        "window" -> "Fenster"
        "fridge" -> "Kühlschrank"
        "lock" -> "Schloss"
        "battery" -> "Batterie"
        "heating" -> "Heizung"
        else -> if (a.name.isNotEmpty() && a.name != "cloud") a.name else "RiffControl"
    }

    private fun canOverlay() = Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(this)

    private fun lp(w: Int, h: Int, grav: Int) = WindowManager.LayoutParams(
        w, h,
        if (Build.VERSION.SDK_INT >= 26) WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        else @Suppress("DEPRECATION") WindowManager.LayoutParams.TYPE_PHONE,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
        PixelFormat.TRANSLUCENT,
    ).apply { gravity = grav; x = dp(32); y = dp(32) }

    private fun dp(v: Int) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    private fun bg(color: Int) = GradientDrawable().apply { setColor(color); cornerRadius = dp(16).toFloat() }

    private fun tv(text: String, sp: Float, color: Int, bold: Boolean = false) = TextView(this).apply {
        this.text = text
        setTextSize(TypedValue.COMPLEX_UNIT_SP, sp)
        setTextColor(color)
        if (bold) typeface = Typeface.DEFAULT_BOLD
    }

    // ---------- kurze Meldung ----------
    fun showToast(title: String, text: String) {
        if (!canOverlay()) { AlertBus.emit(fake(title, text)); return }
        val box = toastBox ?: LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            toastBox = this
            wm.addView(this, lp(dp(520), WindowManager.LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.END))
        }
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = bg(0xF01A2228.toInt())
            setPadding(dp(20), dp(14), dp(20), dp(16))
            addView(tv(title, 15f, 0xFF4CC38A.toInt(), true))
            addView(tv(text, 20f, 0xFFECEFF1.toInt()))
        }
        box.addView(card, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            .apply { bottomMargin = dp(12) })
        scope.launch {
            delay(15_000)
            box.removeView(card)
            if (box.childCount == 0 && toastBox === box) { runCatching { wm.removeView(box) }; toastBox = null }
        }
    }

    // ---------- Klingel mit Kamerabild ----------
    /** cams = Kameras in Reihenfolge (Cloud-Klingel); null = alle bekannten, direkt eingetragene Kamera 1 zuerst. */
    suspend fun showBell(cams: List<Cam>?, test: Boolean = false) {
        val list = cams ?: run {
            val all = Camera.all(prefs)
            val first = prefs.cam(0).takeIf { it.ok }
            (listOfNotNull(first) + all.filter { it.key != first?.key }).filter { it.ok }
        }
        if (!canOverlay()) { AlertBus.emit(fake("Klingel", "$BELL_MARK!")); return }
        lastBell = System.currentTimeMillis()
        camUntil = lastBell + 60_000
        bellTest = test && (camView == null || bellTest)     // echtes Klingeln waehrend des Tests zaehlt
        if (camView == null) {
            val w = (resources.displayMetrics.widthPixels * 0.55).toInt()
            val img = ImageView(this).apply { scaleType = ImageView.ScaleType.FIT_CENTER; setBackgroundColor(Color.BLACK) }
            val head = tv("🔔 $BELL_MARK", 24f, 0xFFF0B429.toInt(), true)
            val sub = tv(if (list.isNotEmpty()) "Kamera wird geladen …" else "Keine Kamera eingestellt", 14f, 0xFF8A9AA5.toInt())
            val panel = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                background = bg(0xF00F1418.toInt())
                setPadding(dp(16), dp(12), dp(16), dp(16))
                addView(head)
                addView(sub)
                if (list.isNotEmpty()) addView(img, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, (w - dp(32)) * 9 / 16)
                    .apply { topMargin = dp(10) })
            }
            val root = BellRoot(this).apply { addView(panel) }
            wm.addView(root, lp(w, WindowManager.LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.END))
            camView = root; camImage = img; camText = sub; camPanel = panel
            addDoor(root)
        }
        if (camJob?.isActive == true) return
        camJob = scope.launch {
            val start = System.currentTimeMillis()
            while (System.currentTimeMillis() < camUntil) {
                if (list.isNotEmpty()) {
                    // mehrere Kameras: alle 8 s wechseln
                    val cam = list[(((System.currentTimeMillis() - start) / 8000) % list.size).toInt()]
                    try {
                        val b = Camera.snapshot(cam)
                        camImage?.setImageBitmap(b)
                        camText?.text = cam.name + " · " + java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.GERMANY).format(java.util.Date())
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        camText?.text = cam.name + ": " + (e.message ?: "nicht erreichbar")
                    }
                }
                delay(1000)
            }
            closeBell()
        }
    }

    private fun closeBell() {
        val job = camJob
        runCatching { camView?.let { wm.removeView(it) } }
        camView = null; camImage = null; camText = null; camPanel = null; doorText = null
        camJob = null
        doorBusy = false
        doorJob?.cancel(); doorJob = null
        job?.cancel()
    }

    // ---------- Tuer oeffnen ----------
    /** Nimmt die Fernbedienung an, sobald es einen Knopf gibt. Zurueck schliesst die Einblendung. */
    private inner class BellRoot(ctx: Context) : FrameLayout(ctx) {
        var readyAt = Long.MAX_VALUE
        override fun dispatchKeyEvent(e: KeyEvent): Boolean {
            val ok = e.keyCode == KeyEvent.KEYCODE_DPAD_CENTER || e.keyCode == KeyEvent.KEYCODE_ENTER ||
                e.keyCode == KeyEvent.KEYCODE_NUMPAD_ENTER
            // Tastendruck galt noch dem Film oder Menue darunter
            if (ok && SystemClock.uptimeMillis() < readyAt) return true
            if (e.keyCode == KeyEvent.KEYCODE_BACK) {
                if (e.action == KeyEvent.ACTION_UP && !e.isCanceled) closeBell()
                return true
            }
            return super.dispatchKeyEvent(e)
        }
    }

    /** Knoepfe unter dem Kamerabild; ohne Schloss in der Cloud bleibt die Einblendung wie bisher ohne Bedienung. */
    private fun addDoor(root: BellRoot) {
        doorJob = scope.launch {
            val locks = Door.locks(prefs)
            val panel = camPanel
            if (locks.isEmpty() || panel == null || camView !== root) return@launch
            val state = tv("", 18f, 0xFFECEFF1.toInt()).apply { visibility = View.GONE }
            val row = LinearLayout(this@AlertService).apply { orientation = LinearLayout.HORIZONTAL }
            locks.forEach { l -> row.addView(doorButton(l, locks.size), btnLp()) }
            row.addView(button("Schließen") { closeBell() }, btnLp())
            panel.addView(state)
            panel.addView(row)
            doorText = state
            val p = root.layoutParams as WindowManager.LayoutParams
            p.flags = WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
            root.readyAt = SystemClock.uptimeMillis() + 800
            wm.updateViewLayout(root, p)
            row.getChildAt(0).requestFocus()
        }
    }

    private fun btnLp() = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        .apply { topMargin = dp(12); rightMargin = dp(12) }

    private fun button(text: String, onClick: (TextView) -> Unit) = tv(text, 20f, 0xFFECEFF1.toInt(), true).apply {
        setPadding(dp(22), dp(12), dp(22), dp(12))
        isFocusable = true
        isClickable = true
        background = StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_focused), bg(0xFF2F9BE0.toInt()))
            addState(intArrayOf(), bg(0xFF283642.toInt()))
        }
        setOnClickListener { onClick(this) }
    }

    private fun doorButton(l: Device, count: Int): TextView {
        val label = Door.label(l, count)
        var armedAt = 0L
        return button(label) { b ->
            if (doorBusy) return@button
            val now = SystemClock.uptimeMillis()
            if (now - armedAt > Door.ARM_MS) {
                armedAt = now
                b.text = Door.CONFIRM
                camUntil = maxOf(camUntil, System.currentTimeMillis() + Door.ARM_MS + 1000)
                b.postDelayed({ if (armedAt == now) { armedAt = 0L; b.text = label } }, Door.ARM_MS)
                return@button
            }
            armedAt = 0L
            b.text = label
            openDoor(l)
        }
    }

    private fun openDoor(l: Device) {
        if (bellTest) { say("Test: Die Tür bleibt zu."); return }
        doorBusy = true
        say("Öffnen wird gesendet …")
        doorJob?.cancel()
        doorJob = scope.launch {
            val txt = Door.open(prefs, l)
            doorBusy = false
            say(txt)
            if (txt.startsWith("Fehler")) return@launch
            camUntil = maxOf(camUntil, System.currentTimeMillis() + 20_000)
            // Tuersensor des Schlosses (3 = offen): zeigt, ob wirklich jemand hereingekommen ist
            while (true) {
                delay(1500)
                val d = runCatching { Api(prefs.url, prefs.token).devices().firstOrNull { it.id == l.id } }.getOrNull() ?: continue
                if (d.status.optInt("door") == 3) {
                    say("Tür ist offen")
                    camUntil = minOf(camUntil, System.currentTimeMillis() + 8_000)
                    return@launch
                }
            }
        }
    }

    private fun say(text: String) {
        doorText?.apply {
            this.text = text
            setTextColor(if (text.startsWith("Fehler")) 0xFFF85149.toInt() else 0xFF4CC38A.toInt())
            visibility = View.VISIBLE
        }
    }

    private fun fake(title: String, text: String) = Alert(org.json.JSONObject().put("id", 0).put("ts", System.currentTimeMillis() / 1000.0)
        .put("kind", "rule").put("name", title).put("text", text))

    companion object {
        private const val CH = "pagurus_alerts"
        const val ACTION_TEST_BELL = "de.pagurus.tv.TEST_BELL"
        const val ACTION_TEST_TOAST = "de.pagurus.tv.TEST_TOAST"

        fun start(ctx: Context, action: String? = null) {
            if (!HOME_APP) return
            val p = Prefs(ctx)
            if (action == null && (p.token == null || !p.notify)) return
            val i = Intent(ctx, AlertService::class.java).setAction(action)
            // Aus der offenen App normal starten: Der TCL verweigert startForeground zeitweise, dann faellt so nur die Meldung weg.
            if (ctx is android.app.Activity && runCatching { ctx.startService(i) }.isSuccess) return
            runCatching {
                if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i) else ctx.startService(i)
            }
        }

        fun stop(ctx: Context) { ctx.stopService(Intent(ctx, AlertService::class.java)) }
    }
}

/** Startet den Meldungsdienst nach dem Einschalten und nach einem Update. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) { AlertService.start(ctx) }
}
