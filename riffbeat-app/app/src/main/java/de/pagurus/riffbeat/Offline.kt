// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
package de.pagurus.riffbeat

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.os.ParcelFileDescriptor
import android.util.LruCache
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.app.NotificationCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileNotFoundException
import java.io.IOException
import java.security.MessageDigest
import kotlin.coroutines.coroutineContext

/*
 * Alben und Wiedergabelisten auf dem Handy: laufen im Funkloch und ohne Cloud, auch in Android Auto. Jeder Titel liegt
 * einmal unter files/musik/<Titel-ID>, das Verzeichnis (offline.json) haelt die Listen mit ihren Titeln.
 */
object Offline {
    /** key = Album-ID bzw. pl:<ID>, wie in den Listen der Cloud */
    class Group(val key: String, val title: String, val sub: String, val cover: String, val items: List<JSONObject>) {
        val have get() = items.count { file(it.optString("id")).exists() }
        val done get() = have == items.size
        fun json(): JSONObject = JSONObject().put("key", key).put("t", title).put("s", sub).put("c", cover).put("items", JSONArray(items))
    }

    var groups by mutableStateOf<List<Group>>(emptyList())
        private set
    /** zaehlt hoch, wenn eine Datei dazukommt (Anzeige „3 von 12“) */
    var tick by mutableStateOf(0)
    var error by mutableStateOf<String?>(null)

    private val dir get() = File(App.ctx.filesDir, "musik").apply { mkdirs() }
    private val index get() = File(App.ctx.filesDir, "offline.json")

    private fun safe(id: String) = id.map { if (it.isLetterOrDigit() || it == '-' || it == '_') it else '_' }.joinToString("")
    fun file(id: String) = File(dir, safe(id))
    fun has(key: String) = groups.any { it.key == key }
    fun get(key: String) = groups.firstOrNull { it.key == key }
    fun bytes() = dir.listFiles()?.sumOf { it.length() } ?: 0L

    fun load() {
        groups = runCatching {
            val a = JSONArray(index.readText())
            (0 until a.length()).map { a.getJSONObject(it) }.map { Group(it.getString("key"), it.optString("t"), it.optString("s"), it.optString("c"), it.items()) }
        }.getOrDefault(emptyList())
    }

    @Synchronized
    private fun save(l: List<Group>) {
        val t = File(index.path + ".neu")
        t.writeText(JSONArray(l.map { it.json() }).toString())
        t.renameTo(index)
        groups = l
    }

    suspend fun add(key: String, title: String, sub: String, cover: String) {
        val items = Api.tracks("album", key).items()
        if (items.isEmpty()) throw IOException("Keine Titel")
        withContext(Dispatchers.IO) { save(groups.filter { it.key != key } + Group(key, title, sub, cover, items)) }
        start()
    }

    suspend fun remove(key: String) = withContext(Dispatchers.IO) {
        val rest = groups.filter { it.key != key }
        save(rest)
        val keep = rest.flatMap { g -> g.items.map { safe(it.optString("id")) } }.toSet()
        dir.listFiles()?.forEach { if (it.name.removeSuffix(".teil") !in keep) it.delete() }
        tick++
    }

    fun start(replace: Boolean = false) {
        error = null
        val net = if (Prefs.loadWifiOnly) NetworkType.UNMETERED else NetworkType.CONNECTED
        val r = OneTimeWorkRequestBuilder<LoadWorker>().setConstraints(Constraints.Builder().setRequiredNetworkType(net).build()).build()
        // Ein laufender Auftrag nimmt neue Listen von selbst mit; nur neu starten, wenn sich die Bedingung aendert
        WorkManager.getInstance(App.ctx).enqueueUniqueWork("laden", if (replace) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.APPEND_OR_REPLACE, r)
    }

    fun resume() { if (groups.any { !it.done }) start(replace = true) }

    internal fun missing(): JSONObject? = groups.firstNotNullOfOrNull { g -> g.items.firstOrNull { !file(it.optString("id")).exists() } }

    internal suspend fun fetch(id: String) = withContext(Dispatchers.IO) {
        val part = File(dir, safe(id) + ".teil")
        val c = Api.open(Conn.base(), Api.streamPath(id, Prefs.qLoad), 60_000)
        try {
            Api.check(c)
            val want = c.contentLengthLong
            c.inputStream.use { inp -> part.outputStream().use { out ->
                val b = ByteArray(64 * 1024)
                while (true) { coroutineContext.ensureActive(); val n = inp.read(b); if (n < 0) break; out.write(b, 0, n) }
            } }
            if (want > 0 && part.length() != want) throw IOException("Download unvollständig")
            if (!part.renameTo(file(id))) throw IOException("Speichern fehlgeschlagen")
        } finally { c.disconnect(); part.delete() }
    }
}

class LoadWorker(ctx: Context, p: WorkerParameters) : CoroutineWorker(ctx, p) {
    override suspend fun getForegroundInfo(): ForegroundInfo {
        val nm = applicationContext.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("laden", "Herunterladen", NotificationManager.IMPORTANCE_LOW))
        val n = NotificationCompat.Builder(applicationContext, "laden").setSmallIcon(R.drawable.ic_offline)
            .setContentTitle("Musik wird aufs Handy geladen").setOngoing(true).build()
        return if (Build.VERSION.SDK_INT >= 29) ForegroundInfo(7, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC) else ForegroundInfo(7, n)
    }

    override suspend fun doWork(): Result {
        runCatching { setForeground(getForegroundInfo()) }       // aus dem Hintergrund nicht erlaubt: dann ohne Benachrichtigung
        try {
            for (g in Offline.groups) if (g.cover.isNotEmpty()) runCatching { withContext(Dispatchers.IO) { Covers.keep(g.cover) } }
            while (true) {
                val s = Offline.missing() ?: return Result.success()
                Offline.fetch(s.optString("id"))
                Offline.tick++
            }
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            Conn.reset()
            Offline.error = "Herunterladen: " + e.text()
            return if (runAttemptCount < 8) Result.retry() else Result.failure()
        }
    }
}

// ======================= Cover =======================
object Covers {
    private val mem = object : LruCache<String, Bitmap>(24 * 1024) { override fun sizeOf(k: String, v: Bitmap) = v.byteCount / 1024 }
    private const val BIG = 480
    private val cacheDir get() = File(App.ctx.cacheDir, "cover").apply { mkdirs() }
    private val keepDir get() = File(App.ctx.filesDir, "cover").apply { mkdirs() }

    private fun name(key: String, size: Int) = MessageDigest.getInstance("SHA-256").digest("$key/$size".toByteArray()).joinToString("") { "%02x".format(it) }

    fun uri(key: String): Uri? = if (key.isEmpty()) null else Uri.Builder().scheme("content").authority("de.pagurus.riffbeat.cover").appendPath(key).build()

    /** Datei mit dem Cover (blockiert, laedt bei Bedarf). */
    fun file(key: String, size: Int): File {
        File(keepDir, name(key, BIG)).let { if (it.exists()) return it }
        val f = File(cacheDir, name(key, size))
        if (f.exists()) return f
        val c = Api.open(Conn.base(), Api.coverPath(key, size))
        val t = File.createTempFile("bild", null, cacheDir)
        try {
            Api.check(c)
            c.inputStream.use { i -> t.outputStream().use { i.copyTo(it) } }
            t.renameTo(f)
        } finally { c.disconnect(); t.delete() }
        return f
    }

    fun keep(key: String) { val f = File(keepDir, name(key, BIG)); if (!f.exists()) file(key, BIG).copyTo(f, true) }

    fun cached(key: String, size: Int): Bitmap? = mem.get("$key/$size")

    suspend fun bitmap(key: String, size: Int): Bitmap? = withContext(Dispatchers.IO) {
        cached(key, size) ?: runCatching { BitmapFactory.decodeFile(file(key, size).path) }.getOrNull()?.also { mem.put("$key/$size", it) }
    }

    /** Alte Cover wegraeumen, damit der Zwischenspeicher nicht endlos waechst. */
    fun trim() {
        val l = cacheDir.listFiles()?.sortedBy { it.lastModified() } ?: return
        var sum = l.sumOf { it.length() }
        for (f in l) { if (sum < 60_000_000) break; sum -= f.length(); f.delete() }
    }
}

/** Reicht Cover an Android Auto und den Sperrbildschirm weiter: content://de.pagurus.riffbeat.cover/<Schluessel> */
class CoverProvider : ContentProvider() {
    override fun onCreate() = true
    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        val key = uri.lastPathSegment ?: throw FileNotFoundException()
        if (mode != "r") throw FileNotFoundException("nur lesen")
        val f = try { Covers.file(key, 480) } catch (e: Exception) { throw FileNotFoundException(e.text()) }
        return ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY)
    }
    override fun getType(uri: Uri) = "image/jpeg"
    override fun query(u: Uri, p: Array<out String>?, s: String?, a: Array<out String>?, o: String?) = null
    override fun insert(u: Uri, v: ContentValues?) = null
    override fun delete(u: Uri, s: String?, a: Array<out String>?) = 0
    override fun update(u: Uri, v: ContentValues?, s: String?, a: Array<out String>?) = 0
}
