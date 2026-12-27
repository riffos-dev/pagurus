package de.pagurus.tv

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * Selbst aktualisieren: fragt zuerst den Update-Server https://pagurus.dakonet.de/release/tv/ (tv.json, riffbeat.json,
 * riffsdr.json, riffstream.json, gespiegelt aus den GitHub-Releases), ist der nicht erreichbar, direkt das (oeffentliche)
 * GitHub-Repo riffos-dev/pagurus nach dem neuesten Release tv-<Version> (RiffControl), tv-riffbeat-…, tv-riffsdr-… bzw. tv-riffstream-….
 * Die fruehere App „Licht & Rollos“ laedt hierueber RiffControl nach (TARGET). Laedt die APK, prueft die SHA-256 (vom Update-Server) und uebergibt sie dem
 * Paketinstaller. Der Fernseher fragt einmal „Installieren?“ – mit OK bestaetigen.
 * Beim ersten Mal muss „Unbekannte Apps installieren“ fuer diese App erlaubt sein
 * (oder per adb: appops set <paket> REQUEST_INSTALL_PACKAGES allow).
 */
object Updater {
    private const val API = "https://api.github.com/repos/riffos-dev/pagurus"
    private const val MIRROR = "https://pagurus.dakonet.de/release/tv/"
    private val KEY = if (BuildConfig.STREAM) "riffstream" else if (BuildConfig.SDR) "riffsdr" else if (BuildConfig.MUSIK) "riffbeat" else "tv"
    private val PREFIX = if (BuildConfig.STREAM) "tv-riffstream-" else if (BuildConfig.SDR) "tv-riffsdr-" else if (BuildConfig.MUSIK) "tv-riffbeat-" else "tv-"
    private val TAG = Regex("^refs/tags/" + Regex.escape(PREFIX) + "(\\d+(?:\\.\\d+)*)$")

    /** Paket, das aktualisiert wird, und dessen Version; „Licht & Rollos“ holt RiffControl. */
    private val TARGET = if (BuildConfig.CONTROL) Handover.NEW else BuildConfig.APPLICATION_ID
    private val HAVE = if (BuildConfig.CONTROL) "0" else BuildConfig.VERSION_NAME

    class Rel(val version: String, val url: String, val size: Long, val sha256: String = "")

    var available by mutableStateOf<Rel?>(null)
    var status by mutableStateOf<String?>(null)
    var busy by mutableStateOf(false)

    fun newer(a: String, b: String): Boolean {
        val x = a.split('.').map { it.toIntOrNull() ?: 0 }
        val y = b.split('.').map { it.toIntOrNull() ?: 0 }
        for (i in 0 until maxOf(x.size, y.size)) {
            val d = x.getOrElse(i) { 0 } - y.getOrElse(i) { 0 }
            if (d != 0) return d > 0
        }
        return false
    }

    private fun get(url: String): String {
        val c = URL(url).openConnection() as HttpURLConnection
        try {
            c.connectTimeout = 8000; c.readTimeout = 15000
            c.setRequestProperty("Accept", "application/vnd.github+json")
            c.setRequestProperty("User-Agent", "Pagurus-TV")
            if (c.responseCode >= 400) throw IOException("${URL(url).host}: HTTP ${c.responseCode}")
            return c.inputStream.bufferedReader().use { it.readText() }
        } finally { c.disconnect() }
    }

    /** Neueste Version suchen; setzt [available]. */
    suspend fun check(prefs: Prefs, manual: Boolean = false) {
        if (busy) return
        busy = true
        if (manual) status = "Suche …"
        try {
            val rel = withContext(Dispatchers.IO) {
                // 1. Update-Server; nur wenn der nicht antwortet: GitHub
                val m = try { JSONObject(get(MIRROR + "$KEY.json")) } catch (e: Exception) { null }
                if (m != null) {
                    val v = m.getString("versionName")
                    return@withContext if (newer(v, HAVE))
                        Rel(v, MIRROR + m.getString("apk"), m.optLong("size"), m.optString("sha256").lowercase()) else null
                }
                val refs = JSONArray(get("$API/git/matching-refs/tags/$PREFIX"))
                val vers = (0 until refs.length()).mapNotNull { TAG.find(refs.getJSONObject(it).optString("ref"))?.groupValues?.get(1) }
                val best = vers.maxWithOrNull { a, b -> if (newer(a, b)) 1 else if (newer(b, a)) -1 else 0 } ?: return@withContext null
                if (!newer(best, HAVE)) return@withContext null
                val r = JSONObject(get("$API/releases/tags/$PREFIX$best"))
                val assets = r.optJSONArray("assets") ?: JSONArray()
                (0 until assets.length()).map { assets.getJSONObject(it) }.firstOrNull { it.optString("name").endsWith(".apk") }
                    ?.let { Rel(best, it.optString("browser_download_url"), it.optLong("size")) }
            }
            available = rel
            prefs.updChecked = System.currentTimeMillis()
            status = if (rel != null) "Version ${rel.version} ist da" else if (manual) "Aktuell – keine neuere Version" else status
        } catch (e: Exception) {
            if (manual) status = "Fehler: " + (e.message ?: e.javaClass.simpleName)
        } finally {
            busy = false
        }
    }

    /** APK laden und installieren (der Fernseher fragt nach). */
    suspend fun install(ctx: Context, rel: Rel) {
        if (busy) return
        if (Build.VERSION.SDK_INT >= 26 && !ctx.packageManager.canRequestPackageInstalls()) {
            status = "Bitte „Unbekannte Apps installieren“ für diese App erlauben, dann nochmal „Jetzt aktualisieren“."
            try {
                ctx.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + ctx.packageName))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            } catch (e: Exception) {
                status = "Fehler: Installieren aus dieser App ist nicht erlaubt. Am PC: adb shell appops set ${ctx.packageName} REQUEST_INSTALL_PACKAGES allow"
            }
            return
        }
        busy = true
        try {
            val f = File(ctx.cacheDir, "update.apk")
            withContext(Dispatchers.IO) {
                val c = URL(rel.url).openConnection() as HttpURLConnection
                try {
                    c.connectTimeout = 10000; c.readTimeout = 30000
                    c.setRequestProperty("User-Agent", "Pagurus-TV")
                    c.instanceFollowRedirects = true
                    if (c.responseCode >= 400) throw IOException("Download: HTTP ${c.responseCode}")
                    val total = c.contentLengthLong.takeIf { it > 0 } ?: rel.size
                    c.inputStream.use { inp ->
                        f.outputStream().use { out ->
                            val buf = ByteArray(64 * 1024); var n: Int; var done = 0L; var last = -1
                            while (inp.read(buf).also { n = it } >= 0) {
                                out.write(buf, 0, n); done += n
                                val pct = if (total > 0) (done * 100 / total).toInt() else -1
                                if (pct != last && pct % 10 == 0) { last = pct; status = "Lade Version ${rel.version} … $pct %" }
                            }
                        }
                    }
                } finally { c.disconnect() }
                if (rel.sha256.isNotEmpty()) {
                    val md = java.security.MessageDigest.getInstance("SHA-256")
                    f.inputStream().use { inp -> val b = ByteArray(64 * 1024); var n: Int; while (inp.read(b).also { n = it } >= 0) md.update(b, 0, n) }
                    if (md.digest().joinToString("") { "%02x".format(it) } != rel.sha256) { f.delete(); throw IOException("Prüfsumme stimmt nicht – Update verworfen") }
                }
                status = "Installiere …"
                val pi = ctx.packageManager.packageInstaller
                val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
                params.setAppPackageName(TARGET)
                val id = pi.createSession(params)
                pi.openSession(id).use { s ->
                    s.openWrite("app.apk", 0, f.length()).use { out -> f.inputStream().use { it.copyTo(out) }; s.fsync(out) }
                    val flags = PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
                    val pend = PendingIntent.getBroadcast(ctx, id, Intent(ctx, UpdateReceiver::class.java).setPackage(ctx.packageName), flags)
                    s.commit(pend.intentSender)
                }
            }
            status = "Bitte am Fernseher „Installieren“ bestätigen"
        } catch (e: Exception) {
            status = "Fehler: " + (e.message ?: e.javaClass.simpleName)
        } finally {
            busy = false
        }
    }
}

/** Rueckmeldung des Paketinstallers: Bestaetigung anzeigen bzw. Ergebnis merken. */
class UpdateReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                @Suppress("DEPRECATION")
                val confirm = if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                else intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)
                confirm?.let { ctx.startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
            }
            PackageInstaller.STATUS_SUCCESS -> Updater.status = "Aktualisiert"
            else -> Updater.status = "Fehler: " + (intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "Installation abgebrochen")
        }
    }
}
