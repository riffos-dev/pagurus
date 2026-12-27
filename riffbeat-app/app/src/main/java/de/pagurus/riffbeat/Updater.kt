// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
package de.pagurus.riffbeat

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
import java.security.MessageDigest

/**
 * Selbst aktualisieren: zuerst vom Update-Server (riffbeat.json), nur wenn der nicht antwortet aus den
 * GitHub-Releases riffbeat-app-<Version>. Android fragt vor dem Installieren.
 */
object Updater {
    private const val API = "https://api.github.com/repos/riffos-dev/pagurus"
    private const val MIRROR = "https://pagurus.dakonet.de/release/"
    private const val PREFIX = "riffbeat-app-"
    private val TAG = Regex("^refs/tags/$PREFIX(\\d+(?:\\.\\d+)*)$")

    class Rel(val version: String, val url: String, val sha256: String)

    var available by mutableStateOf<Rel?>(null)
    var status by mutableStateOf<String?>(null)
    private var busy = false

    private fun key(v: String) = v.split('.').map { it.toIntOrNull() ?: 0 }.let { l -> List(3) { l.getOrElse(it) { 0 } } }
    fun newer(a: String, b: String): Boolean = key(a).zip(key(b)).firstOrNull { (x, y) -> x != y }?.let { (x, y) -> x > y } ?: false

    private fun conn(url: String) = (URL(url).openConnection() as HttpURLConnection).apply {
        connectTimeout = 8000; readTimeout = 30_000
        setRequestProperty("User-Agent", "RiffBeat")
        if (responseCode >= 400) throw IOException("${URL(url).host}: HTTP $responseCode")
    }
    private fun get(url: String) = conn(url).let { c -> try { c.inputStream.bufferedReader().readText() } finally { c.disconnect() } }

    suspend fun check(manual: Boolean) {
        if (busy || (!manual && System.currentTimeMillis() - Prefs.updChecked < 86_400_000L)) return
        busy = true
        if (manual) status = "Suche …"
        try {
            available = withContext(Dispatchers.IO) {
                val m = try { JSONObject(get(MIRROR + "riffbeat.json")) } catch (e: Exception) { null }
                if (m != null) {
                    val v = m.getString("versionName")
                    return@withContext if (newer(v, BuildConfig.VERSION_NAME))
                        Rel(v, MIRROR + m.getString("apk"), m.getString("sha256").lowercase()) else null
                }
                val refs = JSONArray(get("$API/git/matching-refs/tags/$PREFIX"))
                val best = (0 until refs.length()).mapNotNull { TAG.find(refs.getJSONObject(it).optString("ref"))?.groupValues?.get(1) }
                    .maxWithOrNull { a, b -> if (newer(a, b)) 1 else if (newer(b, a)) -1 else 0 }
                if (best == null || !newer(best, BuildConfig.VERSION_NAME)) null else {
                    val a = JSONObject(get("$API/releases/tags/$PREFIX$best")).getJSONArray("assets")
                    (0 until a.length()).map { a.getJSONObject(it) }.firstOrNull { it.optString("name").endsWith(".apk") }
                        ?.let { Rel(best, it.getString("browser_download_url"), it.optString("digest").removePrefix("sha256:").lowercase()) }
                }
            }
            Prefs.updChecked = System.currentTimeMillis()
            status = available?.let { "Version ${it.version} ist da" } ?: if (manual) "Aktuell, keine neuere Version" else null
        } catch (e: Exception) { if (manual) status = "Fehler: " + e.text() } finally { busy = false }
    }

    suspend fun install(ctx: Context, rel: Rel) {
        if (busy) return
        if (!ctx.packageManager.canRequestPackageInstalls()) {
            status = "Bitte „Unbekannte Apps installieren“ für RiffBeat erlauben, dann nochmal tippen."
            ctx.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + ctx.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            return
        }
        busy = true
        status = "Lade Version ${rel.version} …"
        try {
            withContext(Dispatchers.IO) {
                val f = File(ctx.cacheDir, "update.apk")
                val md = MessageDigest.getInstance("SHA-256")
                val c = conn(rel.url)
                try { c.inputStream.use { i -> f.outputStream().use { o ->
                    val b = ByteArray(64 * 1024)
                    while (true) { val n = i.read(b); if (n < 0) break; md.update(b, 0, n); o.write(b, 0, n) }
                } } } finally { c.disconnect() }
                if (rel.sha256.isNotEmpty() && md.digest().joinToString("") { "%02x".format(it) } != rel.sha256) { f.delete(); throw IOException("Prüfsumme stimmt nicht, Update verworfen") }
                val pi = ctx.packageManager.packageInstaller
                val id = pi.createSession(PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply { setAppPackageName(ctx.packageName) })
                pi.openSession(id).use { s ->
                    s.openWrite("app.apk", 0, f.length()).use { o -> f.inputStream().use { it.copyTo(o) }; s.fsync(o) }
                    val fl = PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
                    s.commit(PendingIntent.getBroadcast(ctx, id, Intent(ctx, UpdateReceiver::class.java).setPackage(ctx.packageName), fl).intentSender)
                }
                f.delete()
            }
            status = "Bitte „Aktualisieren“ bestätigen"
        } catch (e: Exception) { status = "Fehler: " + e.text() } finally { busy = false }
    }
}

class UpdateReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                @Suppress("DEPRECATION")
                val i = if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java) else intent.getParcelableExtra(Intent.EXTRA_INTENT)
                i?.let { ctx.startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
            }
            PackageInstaller.STATUS_SUCCESS -> Updater.status = "Aktualisiert"
            else -> Updater.status = "Fehler: " + (intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "Installation abgebrochen")
        }
    }
}
