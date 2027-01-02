// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
package de.pagurus.riffsdr

import android.annotation.SuppressLint
import android.app.Application
import android.content.Context
import android.content.SharedPreferences
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Handler
import android.os.Looper
import android.util.Base64
import androidx.compose.runtime.snapshots.Snapshot
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

class App : Application() {
    override fun onCreate() {
        super.onCreate()
        ctx = this
        // Ohne sichtbare Oberflaeche (Android Auto) meldet Compose Zustandsaenderungen nicht von selbst weiter
        val h = Handler(Looper.getMainLooper())
        val due = java.util.concurrent.atomic.AtomicBoolean()
        Snapshot.registerGlobalWriteObserver { if (due.compareAndSet(false, true)) h.post { due.set(false); Snapshot.sendApplyNotifications() } }
        Conn.watch(this)
    }

    companion object {
        @SuppressLint("StaticFieldLeak")            // Application-Kontext, lebt so lange wie der Prozess
        lateinit var ctx: Context
            private set
    }
}

// ======================= Einstellungen =======================
object Prefs {
    private val sp: SharedPreferences by lazy { App.ctx.getSharedPreferences("riffsdr", Context.MODE_PRIVATE) }
    private fun s(k: String, d: String = "") = sp.getString(k, d)!!
    private fun put(k: String, v: String) = sp.edit().putString(k, v).apply()

    var home: String get() = s("home"); set(v) = put("home", v)
    var away: String get() = s("away"); set(v) = put("away", v)
    /** Vorschalt-Login (Basic) vor der Cloud, nur unterwegs */
    var gateUser: String get() = s("gate_user"); set(v) = put("gate_user", v)
    var gatePass: String get() = s("gate_pass"); set(v) = put("gate_pass", v)
    var user: String get() = s("user", "admin"); set(v) = put("user", v)
    var token: String get() = s("token"); set(v) = put("token", v)
    /** Wasserfall unterwegs: voll | klein | aus */
    var wfAway: String get() = s("wf_away", "klein"); set(v) = put("wf_away", v)
    var updChecked: Long get() = sp.getLong("upd", 0); set(v) = sp.edit().putLong("upd", v).apply()
    val ready get() = home.isNotEmpty() || away.isNotEmpty()

    fun fixHome(v: String): String {
        var u = v.trim().trimEnd('/')
        if (u.isEmpty()) return ""
        if (!u.startsWith("http")) u = "http://$u"
        if (u.startsWith("http://") && URL(u).port == -1) u += ":8080"
        return u
    }

    /** Unterwegs gehen Passwoerter uebers Internet: nur https. */
    fun fixAway(v: String): String {
        val u = v.trim().trimEnd('/')
        if (u.isEmpty()) return ""
        if (u.startsWith("http://")) throw IOException("Die Adresse für unterwegs muss mit https:// beginnen")
        return if (u.startsWith("https://")) u else "https://$u"
    }
}

class AuthException(msg: String) : IOException(msg)

// ======================= Verbindung: zu Hause direkt, sonst ueber die Adresse fuer unterwegs =======================
object Conn {
    @Volatile private var cur: String? = null
    @Volatile private var at = 0L
    /** true = gerade ueber die Heimadresse */
    val atHome get() = cur != null && cur == Prefs.home

    fun reset() { cur = null }

    fun watch(ctx: Context) {
        val cm = ctx.getSystemService(ConnectivityManager::class.java)
        cm.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = reset()
            override fun onLost(network: Network) = reset()
        })
    }

    /** Reines Mobilfunknetz: die Heimadresse gar nicht erst versuchen. */
    private fun mobileOnly(): Boolean {
        val cm = App.ctx.getSystemService(ConnectivityManager::class.java)
        val c = cm.getNetworkCapabilities(cm.activeNetwork ?: return false) ?: return false
        return c.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) && !c.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) &&
            !c.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) && !c.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
    }

    private fun probe(base: String): Boolean = try {
        val c = URL("$base/api/info/public").openConnection() as HttpURLConnection
        c.connectTimeout = 1500; c.readTimeout = 2500
        try { c.responseCode == 200 && JSONObject(c.inputStream.bufferedReader().readText()).has("version") } finally { c.disconnect() }
    } catch (e: Exception) { false }

    /** Adresse, unter der die Cloud gerade erreichbar ist (blockiert, nicht im Hauptthread). */
    @Synchronized
    fun base(): String {
        cur?.let { if (System.currentTimeMillis() - at < 60_000) return it }
        val home = Prefs.home; val away = Prefs.away
        val b = when {
            home.isNotEmpty() && (away.isEmpty() || !mobileOnly()) && probe(home) -> home
            away.isNotEmpty() -> away
            home.isNotEmpty() -> throw IOException("Cloud nicht erreichbar. Für unterwegs fehlt die Adresse in den Einstellungen.")
            else -> throw IOException("Noch keine Cloud eingetragen")
        }
        cur = b; at = System.currentTimeMillis()
        return b
    }

    /** Anmeldung: Cloud ueber ihr Cookie, damit „Authorization“ fuer das Vorschalt-Login frei bleibt. */
    fun headers(base: String, token: String = Prefs.token): Map<String, String> = buildMap {
        put("User-Agent", "RiffSDR/" + BuildConfig.VERSION_NAME)
        if (token.isNotEmpty()) put("Cookie", "hc=$token")
        if (base == Prefs.away && Prefs.gateUser.isNotEmpty())
            put("Authorization", "Basic " + Base64.encodeToString("${Prefs.gateUser}:${Prefs.gatePass}".toByteArray(), Base64.NO_WRAP))
    }
}

// ======================= Cloud-API =======================
object Api {
    private fun enc(v: String) = URLEncoder.encode(v, "UTF-8").replace("+", "%20")

    fun open(base: String, path: String, readMs: Int = 15_000, token: String = Prefs.token): HttpURLConnection {
        val c = URL(base + path).openConnection() as HttpURLConnection
        c.connectTimeout = 7000; c.readTimeout = readMs
        c.instanceFollowRedirects = false               // Anmeldedaten nie an eine andere Adresse mitschicken
        Conn.headers(base, token).forEach { (k, v) -> c.setRequestProperty(k, v) }
        return c
    }

    /** Antwort pruefen; unterscheidet Vorschalt-Login (kein JSON) und Cloud-Login. */
    fun check(c: HttpURLConnection) {
        val code = c.responseCode
        if (code < 300) return
        val txt = runCatching { c.errorStream?.bufferedReader()?.use { it.readText() } }.getOrNull() ?: ""
        val msg = runCatching { JSONObject(txt).optString("detail") }.getOrNull() ?: ""
        if (code == 401) throw AuthException(if (msg.isEmpty()) "Vorschalt-Login für unterwegs stimmt nicht" else msg)
        if (code == 404 && msg == "Not Found") throw IOException("Die Cloud ist zu alt, nötig ist Version 1.151.0 oder neuer")
        throw IOException(msg.ifEmpty { "HTTP $code" })
    }

    private fun once(base: String, path: String, body: JSONObject?, readMs: Int, token: String, verb: String = "POST"): JSONObject {
        val c = open(base, path, readMs, token)
        try {
            c.setRequestProperty("Accept", "application/json")
            if (body != null) {
                c.requestMethod = verb; c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            check(c)
            return JSONObject(c.inputStream.bufferedReader().use { it.readText() })
        } finally { c.disconnect() }
    }

    private suspend fun call(path: String, body: JSONObject? = null, readMs: Int = 15_000, verb: String = "POST"): JSONObject = withContext(Dispatchers.IO) {
        val b = Conn.base()
        try { once(b, path, body, readMs, Prefs.token, verb) }
        catch (e: AuthException) { throw e }
        catch (e: IOException) {
            // Netz gewechselt (WLAN verlassen o. ae.): Weg neu suchen. Befehle nicht doppelt schicken.
            Conn.reset()
            if (body != null) throw e
            val n = Conn.base()
            if (n == b) throw e
            once(n, path, null, readMs, Prefs.token)
        }
    }

    /** An der angegebenen Adresse anmelden; liefert das Token. */
    suspend fun login(base: String, user: String, pass: String): String = withContext(Dispatchers.IO) {
        once(base, "/api/login", JSONObject().put("name", user).put("password", pass), 15_000, "").optString("token")
    }

    /** Pruefen, ob base mit dem Token funktioniert und das Plugin da ist. */
    suspend fun test(base: String, token: String) = withContext(Dispatchers.IO) { once(base, "/api/riffsdr/search?q=", null, 15_000, token) }

    suspend fun info(id: String) = call("/api/riffsdr?v=2&id=$id")
    suspend fun recs() = call("/api/riffsdr/rec")
    suspend fun rec(b: JSONObject) = call("/api/riffsdr/rec", b)
    suspend fun recDel(file: String) = call("/api/riffsdr/rec/$file", JSONObject(), verb = "DELETE")
    suspend fun live(id: String, n: Int, w: Int) = call("/api/riffsdr/live/$id?n=$n&w=$w")
    suspend fun stations(id: String, lo: Double, hi: Double) = call("/api/riffsdr/stations?id=$id&lo=$lo&hi=$hi")
    suspend fun search(q: String) = call("/api/riffsdr/search?q=${enc(q)}", readMs = 25_000)
    suspend fun receivers(f: Double, land: String, kont: String, m: String, u: List<String>) = call("/api/riffsdr/receivers?v=2&f=$f&land=$land&kont=$kont&m=$m&u=" + java.net.URLEncoder.encode(u.joinToString(","), "UTF-8"), readMs = 40_000)
    suspend fun places(f: Double) = call("/api/riffsdr/places?v=2&f=$f", readMs = 40_000)
    suspend fun refresh() = call("/api/riffsdr/refresh", JSONObject(), 60_000)
    suspend fun fav(b: JSONObject) = call("/api/riffsdr/fav", b)
    suspend fun tune(b: JSONObject) = call("/api/riffsdr/tune", b)
    suspend fun stop(id: String) = call("/api/riffsdr/stop", JSONObject().put("id", id))
}

fun JSONObject.items(): List<JSONObject> = optJSONArray("list")?.let { a -> (0 until a.length()).map { a.getJSONObject(it) } } ?: emptyList()
fun Throwable.text(): String = message?.takeIf { it.isNotBlank() } ?: javaClass.simpleName
