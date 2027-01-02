package de.pagurus.tv

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

class AuthException : IOException("Anmeldung erforderlich")

/** Zugriff auf die Pagurus Cloud (FastAPI, Bearer-Token aus /api/login). */
class Api(base: String, private val token: String?) {
    private val base = base.trim().trimEnd('/').let { if (it.startsWith("http")) it else "http://$it" }

    private suspend fun call(path: String, method: String = "GET", body: JSONObject? = null, readMs: Int = 10000): String =
        withContext(Dispatchers.IO) {
            val c = URL(base + path).openConnection() as HttpURLConnection
            try {
                c.requestMethod = method
                c.connectTimeout = 5000
                c.readTimeout = readMs
                c.setRequestProperty("Accept", "application/json")
                if (!token.isNullOrEmpty()) c.setRequestProperty("Authorization", "Bearer $token")
                if (body != null) {
                    c.doOutput = true
                    c.setRequestProperty("Content-Type", "application/json")
                    c.outputStream.use { it.write(body.toString().toByteArray()) }
                }
                val code = c.responseCode
                if (code == 401) throw AuthException()
                val txt = (if (code >= 400) c.errorStream else c.inputStream)?.bufferedReader()?.use { it.readText() } ?: ""
                if (code >= 400) {
                    val msg = runCatching { JSONObject(txt).optString("detail") }.getOrNull()
                    throw IOException(if (msg.isNullOrEmpty()) "HTTP $code" else msg)
                }
                txt
            } finally {
                c.disconnect()
            }
        }

    /** Liefert das Token (oder "" wenn die Cloud ohne Benutzer laeuft). */
    suspend fun login(name: String, password: String): String {
        val r = JSONObject(call("/api/login", "POST", JSONObject().put("name", name).put("password", password)))
        return r.optString("token", "")
    }

    suspend fun devices(): List<Device> {
        val arr = JSONArray(call("/api/devices"))
        // Kameras (comp camera:0) zeigen die Apps ueber 📷, nicht als Geraet
        return (0 until arr.length()).map { Device(arr.getJSONObject(it)) }.filter { !it.comp.startsWith("camera:") }
    }

    private fun sw(id: String) = "/api/devices/" + java.net.URLEncoder.encode(id, "UTF-8").replace("+", "%20") + "/switch"

    /** Umschalten (Rollladen: Auf/Stopp/Zu im Wechsel). */
    suspend fun toggle(id: String) { call(sw(id), "POST", JSONObject()) }
    /** Taster/Tueroeffner kurz ausloesen (Dauer stellt die Cloud ein). */
    suspend fun push(id: String) {
        call("/api/devices/" + java.net.URLEncoder.encode(id, "UTF-8").replace("+", "%20") + "/push", "POST", JSONObject())
    }
    suspend fun setOn(id: String, on: Boolean) { call(sw(id), "POST", JSONObject().put("on", on)) }
    suspend fun brightness(id: String, b: Int) { call(sw(id), "POST", JSONObject().put("brightness", b)) }
    /** action: open / stop / close */
    suspend fun cover(id: String, action: String) { call(sw(id), "POST", JSONObject().put("cover", action)) }
    suspend fun coverPos(id: String, pos: Int) { call(sw(id), "POST", JSONObject().put("pos", pos)) }

    // ---------- RiffSDR (Cloud-Plugin riffsdr.py) ----------
    fun full(path: String) = base + path
    suspend fun sdrInfo() = JSONObject(call("/api/riffsdr?v=2"))
    suspend fun sdrTune(b: JSONObject) = JSONObject(call("/api/riffsdr/tune", "POST", b, 30000))
    suspend fun sdrLive(id: String, n: Int) = JSONObject(call("/api/riffsdr/live/$id?n=$n"))
    suspend fun sdrStations(id: String, lo: Double, hi: Double) = JSONObject(call("/api/riffsdr/stations?id=$id&lo=$lo&hi=$hi", readMs = 30000))
    suspend fun sdrReceivers(f: Double, land: String = "", kont: String = "", m: String = "", u: List<String> = emptyList()) =
        JSONObject(call("/api/riffsdr/receivers?v=2&f=$f&land=$land&kont=$kont&m=$m&u=" + java.net.URLEncoder.encode(u.joinToString(","), "UTF-8"), readMs = 30000))
    /** Kontinente und Länder mit freien Empfängern; null bei Cloud vor 1.129.0 */
    suspend fun sdrPlaces(f: Double) = callOrNull("/api/riffsdr/places?v=2&f=$f")?.let { JSONObject(it) }
    /** Verzeichnisse neu laden; null = Cloud zu alt */
    suspend fun sdrRefresh() = JSONObject(call("/api/riffsdr/refresh", "POST", JSONObject(), 60000))
    suspend fun sdrFav(b: JSONObject) = JSONObject(call("/api/riffsdr/fav", "POST", b))
    /** Aufnahmen auf dem Server (ab Cloud 1.151.0) */
    suspend fun sdrRecs() = JSONObject(call("/api/riffsdr/rec"))
    suspend fun sdrRec(b: JSONObject) = JSONObject(call("/api/riffsdr/rec", "POST", b))
    suspend fun sdrRecDel(file: String) = JSONObject(call("/api/riffsdr/rec/$file", "DELETE"))
    fun auth(): Map<String, String> = if (token.isNullOrEmpty()) emptyMap() else mapOf("Authorization" to "Bearer $token")
    suspend fun sdrStop(id: String) { call("/api/riffsdr/stop", "POST", JSONObject().put("id", id)) }

    // ---------- RiffTV (Cloud-Plugin riffstream.py) ----------
    /** Sender mit Sendungen: 6 h zurueck (Pause, Zurueckspulen) und 8 h voraus */
    suspend fun streamProgramme() = JSONObject(call("/api/riffstream?h=8&back=6", readMs = 20000))

    /** Wie call(), aber null, wenn die Cloud den Endpunkt nicht kennt (aeltere Version). */
    private suspend fun callOrNull(path: String, method: String = "GET", body: JSONObject? = null): String? =
        try { call(path, method, body) } catch (e: AuthException) { throw e } catch (e: IOException) {
            if (e.message == "HTTP 404" || e.message == "HTTP 405" || e.message == "Not Found" || e.message == "Method Not Allowed") null else throw e
        }

    private fun enc(id: String) = java.net.URLEncoder.encode(id, "UTF-8").replace("+", "%20")

    // ---------- Anordnung: Raum-Reihenfolge + Favoriten (Cloud ab 1.69.0, fuer den ganzen Haushalt) ----------
    /** null = Cloud zu alt (dann merkt sich die App die Anordnung selbst). */
    suspend fun layout(): Layout? = callOrNull("/api/layout")?.let { Layout.of(JSONObject(it)) }
    /** Nur die uebergebenen Teile („rooms“ und/oder „favs“) speichern. null = Cloud zu alt. */
    suspend fun saveLayout(part: JSONObject): Layout? = callOrNull("/api/layout", "POST", part)?.let { Layout.of(JSONObject(it)) }

    // ---------- Rollos (Rubrik Rollos, Automatik je Rollo ab Cloud 1.71.0) ----------
    /** /api/covers: je Rollo naechster Schritt, Beschattung, Fehler und Automatik; null = Cloud zu alt. */
    suspend fun covers(): JSONObject? = callOrNull("/api/covers")?.let { JSONObject(it) }
    /** Mehrere Rollos (versetzt, mit Aussperrschutz): action open/close/stop/pos. null = Cloud zu alt. */
    suspend fun coversMove(ids: List<String>, action: String, pos: Int? = null): JSONObject? {
        val b = JSONObject().put("ids", JSONArray(ids)).put("action", action)
        if (pos != null) b.put("pos", pos)
        return callOrNull("/api/covers/move", "POST", b)?.let { JSONObject(it) }
    }
    suspend fun autoOn(dev: String, on: Boolean) { call("/api/rolloauto/${enc(dev)}/on", "POST", JSONObject().put("on", on)) }
    suspend fun autoPause(dev: String, on: Boolean) { call("/api/rolloauto/${enc(dev)}/pause", "POST", JSONObject().put("on", on)) }
    /** „Jetzt so fahren“: Rollo auf die Soll-Position der Automatik; liefert den Text der Cloud. */
    suspend fun autoApply(dev: String): String =
        JSONObject(call("/api/rolloauto/${enc(dev)}/apply", "POST", JSONObject())).optString("result")
    suspend fun autoAll(on: Boolean) { call("/api/rolloauto-all", "POST", JSONObject().put("on", on)) }

    // ---------- Klimaanlagen (wie Bereich „Klima“ der Cloud) ----------
    /** Zustand, Raumregelung, Verbrauch, Verlauf und Zeitplan je Anlage; null = Cloud zu alt. */
    suspend fun climates(): JSONArray? = callOrNull("/api/climates")?.let { JSONArray(it) }
    /** Ebenen: gemeinsamer Wunsch mehrerer Anlagen */
    suspend fun climateZones(): List<JSONObject> {
        val a = callOrNull("/api/climate-zones")?.let { JSONObject(it).optJSONArray("zones") } ?: return emptyList()
        return (0 until a.length()).map { a.getJSONObject(it) }
    }
    /** on, mode, target_C, fan, swing_v … Die Cloud antwortet erst, wenn das Klimageraet bestaetigt hat. */
    suspend fun climateSet(id: String, p: JSONObject) { call("/api/devices/${enc(id)}/climate", "POST", p, 40000) }
    suspend fun climateZone(name: String, wish: Double) { call("/api/climate-zones/${enc(name)}", "POST", JSONObject().put("wish", wish)) }
    /** Zeitpunkt speichern (Rolle admin) */
    suspend fun climateSched(id: String, s: JSONObject) { call("/api/climates/${enc(id)}/sched", "POST", s) }

    // ---------- Musik auf dem Fernseher (Cloud ab 1.118.0) ----------
    private fun q(v: String) = java.net.URLEncoder.encode(v, "UTF-8")
    /** Liste wie an der Fernbedienung: k = lib|radio|artists|albums|artist|album|search */
    suspend fun musikList(k: String, id: String = "", text: String = "", off: Int = 0): JSONObject =
        JSONObject(call("/api/musik/tv/list?k=${q(k)}&id=${q(id)}&q=${q(text)}&o=$off"))
    /** Titel mit Stream-Adressen: {items:[{t,a,al,d,u,img,radio?}], i} */
    suspend fun musikTracks(k: String, id: String): JSONObject = JSONObject(call("/api/musik/tv/tracks?k=${q(k)}&id=${q(id)}"))
    /** Kennt die Cloud die TV-Musik? (404 = zu alt oder Musik abgeschaltet) */
    suspend fun musikOk(): Boolean = callOrNull("/api/musik/tv/list?k=lib") != null

    // ---------- Szenen ----------
    suspend fun scenes(): List<Scene> {
        val arr = JSONArray(call("/api/scenes"))
        return (0 until arr.length()).map { Scene(arr.getJSONObject(it)) }
    }
    /** Szene ausfuehren; liefert die Fehler der Cloud (leer = alles geschaltet). */
    suspend fun runScene(id: Int): List<String> {
        val r = runCatching { JSONObject(call("/api/scenes/$id/run", "POST", JSONObject())) }.getOrElse { if (it is IOException) throw it else JSONObject() }
        val a = r.optJSONArray("errors") ?: return emptyList()
        return (0 until a.length()).map { a.optString(it) }.filter { it.isNotEmpty() }
    }
    /** Szene anlegen/ueberschreiben (Rolle admin). actions: [{target:"dev:ID", mode:"on"|"off"|"pos:NN"}] */
    suspend fun saveScene(id: Int?, name: String, sort: Int, actions: JSONArray) {
        val b = JSONObject().put("name", name).put("sort", sort).put("actions", actions)
        if (id != null) b.put("id", id)
        call("/api/scenes", "POST", b)
    }

    // ---------- Zeitplaene (Rollos nach Sonne) ----------
    suspend fun schedules(): List<JSONObject> {
        val arr = JSONArray(call("/api/schedules"))
        return (0 until arr.length()).map { arr.getJSONObject(it) }
    }
    suspend fun saveSchedule(name: String, time: String, target: String, action: String) {
        call("/api/schedules", "POST", JSONObject().put("name", name).put("enabled", true).put("days", 127)
            .put("time", time).put("target", target).put("action", action))
    }
    suspend fun deleteSchedule(id: Int) { call("/api/schedules/$id", "DELETE") }

    // ---------- Regeln (Klingel) ----------
    suspend fun rules(): List<JSONObject> {
        val arr = JSONArray(call("/api/rules"))
        return (0 until arr.length()).map { arr.getJSONObject(it) }
    }
    suspend fun saveRule(id: Int?, name: String, trig: JSONObject, action: JSONArray) {
        val b = JSONObject().put("name", name).put("enabled", true).put("trig", trig).put("action", action)
        if (id != null) b.put("id", id)
        call("/api/rules", "POST", b)
    }
    suspend fun deleteRule(id: Int) { call("/api/rules/$id", "DELETE") }

    // ---------- Kameras (Pagurus Cloud, falls vorhanden) ----------
    /** Kameras der Cloud; leer, wenn die Cloud (noch) keine Kameras kennt. */
    suspend fun cameras(): List<Cam> {
        val arr = try { JSONArray(call("/api/cameras")) } catch (e: AuthException) { throw e } catch (e: IOException) { return emptyList() }
        return (0 until arr.length()).map { arr.getJSONObject(it) }.map { j ->
            val id = j.optString("id")
            val snap = j.optString("snap").ifEmpty { "/api/cameras/$id/snap.jpg" }
            Cam(j.optString("name").ifEmpty { id }, j.optString("host"), "", "", id, if (snap.startsWith("http")) snap else base + snap, token)
        }
    }

    /** Kamera-Ereignisse der Cloud (kind ring/motion); null, wenn es den Endpunkt nicht gibt. */
    suspend fun cameraEvents(after: Long, timeout: Int = 25): Pair<List<JSONObject>, Long>? {
        val txt = try { callLong("/api/cameras/events/wait?after=$after&timeout=$timeout", (timeout + 10) * 1000) }
        catch (e: AuthException) { throw e } catch (e: IOException) { if (e.message == "HTTP 404") return null else throw e }
        val r = JSONObject(txt)
        val arr = r.optJSONArray("events") ?: JSONArray()
        return (0 until arr.length()).map { arr.getJSONObject(it) } to r.optLong("seq", after)
    }

    // ---------- Tuerschloss ----------
    /** „Oeffnen“ wie am Tablet: die Cloud nimmt den Tueroeffner und schliesst vorher auf, falls abgeschlossen ist. */
    suspend fun unlatch(id: String): JSONObject =
        JSONObject(call("/api/locks/${enc(id)}/action", "POST", JSONObject().put("action", "unlatch")))

    // ---------- Meldungen ----------
    /** Long-Polling: Meldungen mit id > after; liefert (Meldungen, hoechste id). */
    suspend fun alertsWait(after: Long, timeout: Int = 25): Pair<List<Alert>, Long> {
        val r = JSONObject(callLong("/api/alerts/wait?after=$after&timeout=$timeout", (timeout + 10) * 1000))
        val arr = r.optJSONArray("alerts") ?: JSONArray()
        return (0 until arr.length()).map { Alert(arr.getJSONObject(it)) } to r.optLong("last", after)
    }

    private suspend fun callLong(path: String, readMs: Int): String = withContext(Dispatchers.IO) {
        val c = URL(base + path).openConnection() as HttpURLConnection
        try {
            c.connectTimeout = 5000
            c.readTimeout = readMs
            c.setRequestProperty("Accept", "application/json")
            if (!token.isNullOrEmpty()) c.setRequestProperty("Authorization", "Bearer $token")
            val code = c.responseCode
            if (code == 401) throw AuthException()
            if (code >= 400) throw IOException("HTTP $code")
            c.inputStream.bufferedReader().use { it.readText() }
        } finally {
            c.disconnect()
        }
    }
}

/** Anordnung aus /api/layout: Reihenfolge der Raeume und Favoriten („dev:<id>“ / „scene:<id>“). */
data class Layout(val rooms: List<String> = emptyList(), val favs: List<String> = emptyList(), val local: Boolean = false) {
    fun json(): JSONObject = JSONObject().put("rooms", JSONArray(rooms)).put("favs", JSONArray(favs))
    companion object {
        fun of(o: JSONObject, local: Boolean = false): Layout {
            fun l(k: String) = o.optJSONArray(k)?.let { a -> (0 until a.length()).map { a.optString(it) }.filter { it.isNotEmpty() } } ?: emptyList()
            return Layout(l("rooms"), l("favs"), local)
        }
    }
}

class Scene(j: JSONObject) {
    val id = j.optInt("id")
    val name: String = j.optString("name")
    val sort = j.optInt("sort")
    val actions: JSONArray = j.optJSONArray("actions") ?: JSONArray()
}

/** Eine Meldung aus /api/alerts (Tabelle alerts + Geraetename). */
class Alert(j: JSONObject) {
    val id = j.optLong("id")
    val ts = j.optDouble("ts", 0.0)
    val dev: String = j.optString("dev")
    val kind: String = j.optString("kind")
    val text: String = j.optString("text")
    val name: String = j.optString("name").let { if (it == "null") "" else it }
    val isBell get() = text.contains(BELL_MARK)
}

/** Text der Cloud-Regel, an dem die Apps das Klingeln erkennen. */
const val BELL_MARK = "Es klingelt"

/** Eine Zeile aus /api/devices (dev_row in pagurus_cloud.py). */
class Device(val j: JSONObject) {
    val id: String = j.optString("id")
    val name: String = j.optString("name").ifEmpty { id }
    val room: String = j.optString("room")
    val online = j.optBoolean("online")
    val comp: String = j.optString("comp")
    val model: String = j.optString("model").let { if (it == "null") "" else it }
    val lastSeen = j.optDouble("last_seen", 0.0)
    val status: JSONObject = j.optJSONObject("status") ?: JSONObject()
    val locked = j.optBoolean("locked")
    /** Taster/Tueroeffner: Sekunden (0 = normaler Schalter) */
    val push = j.optDouble("push", 0.0).takeIf { !it.isNaN() } ?: 0.0
    val pushLabel: String = j.optString("push_label", "Öffnen")
    val isPush get() = push > 0
    val hiddenInList = j.optBoolean("meter_hidden") || j.has("combined_into")
    val channels: List<Device> = j.optJSONArray("channels")?.let { a -> (0 until a.length()).map { Device(a.getJSONObject(it)) } } ?: emptyList()
    val chLabel: String = j.optString("ch_label", "Kanal 1")
    val todayWh = j.optDouble("today_wh", 0.0)
    val meter: JSONObject? = j.optJSONObject("meter")

    val combinedInto: String = j.optString("combined_into").let { if (it == "null") "" else it }
    val isCover get() = comp.startsWith("cover:")
    val isSmoke get() = comp.startsWith("smoke:")
    val meterOnly get() = status.optBoolean("meter_only")
    val coverState: String get() = status.optString("state")
    val isClimate get() = comp.startsWith("climate:")
    val isSensor get() = comp == "sensor:0"
    val isLock get() = comp == "lock:0"
    val isFan get() = comp.startsWith("fan:")
    val isPm1 get() = comp.startsWith("pm1:")
    val hasOutput get() = status.has("output")
    val hasPower get() = status.has("apower")

    /** Temperatur im Geraet (Elektronik) – wird nicht angezeigt. */
    private val chipTemp get() = hasOutput || hasPower || isCover || isPm1 || isClimate

    fun num(o: JSONObject?, k: String): Double? =
        if (o != null && o.has(k) && !o.isNull(k)) o.optDouble(k).takeIf { !it.isNaN() } else null

    val temperature: Double?
        get() = when {
            isClimate -> num(status, "ext_temperature_C") ?: num(status, "current_C")   // Raumfuehler vor Geraetefuehler
            chipTemp -> null
            else -> num(status.optJSONObject("temperature"), "tC")
        }
    val humidity: Double?
        get() = num(status.optJSONObject("humidity"), "rh") ?: if (isClimate) num(status, "ext_humidity") else null
    val battery: Double? get() = num(status, "battery")
    val power: Double?
        get() = if (channels.isNotEmpty()) (listOf(this) + channels).sumOf { num(it.status, "apower") ?: 0.0 }
        else num(status, "apower") ?: meter?.let { num(it, "apower") }
    val isLight get() = comp.startsWith("light:") || comp.startsWith("cct:") || status.has("brightness")
    val switchable get() = hasOutput && !isClimate && !isLock && !isFan && !isCover && !status.optBoolean("meter_only")
    val moving get() = isCover && status.optString("state") in setOf("opening", "closing", "calibrating")
    val coverPos: Int? get() = num(status, "current_pos")?.toInt()
    val brightness: Int? get() = if (status.has("brightness")) status.optInt("brightness") else null
    val on: Boolean? get() = if (hasOutput) status.optBoolean("output") else null
    /** Fenster-/Tuerkontakt offen */
    val contactOpen get() = status.has("contact") && !status.isNull("contact") && status.optBoolean("contact")
}
