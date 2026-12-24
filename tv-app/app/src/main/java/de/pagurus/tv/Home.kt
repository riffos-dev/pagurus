package de.pagurus.tv

import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.DirectionsRun
import androidx.compose.material.icons.rounded.*
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import kotlin.math.roundToInt

/**
 * Gemeinsamer Zustand beider TV-Apps: Geraete, Szenen, Anordnung (Favoriten + Raum-Reihenfolge aus der Cloud,
 * wie Weboberflaeche und Handy-App) und Rollo-Infos (naechster Schritt, Automatik je Rollo).
 */
class TvModel(private val prefs: Prefs, private val scope: CoroutineScope) {
    var devices by mutableStateOf<List<Device>?>(null)
    var scenes by mutableStateOf<List<Scene>>(emptyList())
    var layout by mutableStateOf(prefs.layout)
    /** /api/covers → covers: je Rollo {next, auto, shade, errors}; null = noch nicht geladen oder Cloud zu alt */
    var covers by mutableStateOf<Map<String, JSONObject>>(emptyMap())
    /** Cloud kennt die Automatik je Rollo (ab 1.71.0) */
    var hasAuto by mutableStateOf(false)
    var coversApi by mutableStateOf(true)
    var error by mutableStateOf<String?>(null)
    var updated by mutableStateOf(0L)
    var authLost by mutableStateOf(false)
    /** Cloud bietet Musik fuer den Fernseher (/api/musik/tv, ab 1.118.0) */
    var musik by mutableStateOf(false)
    /** kurze Rueckmeldung unten im Bild (verschwindet nach ein paar Sekunden) */
    var note by mutableStateOf<String?>(null)
    var noteAt by mutableStateOf(0L)
    /** sofort angezeigter Schaltzustand, bis die Cloud ihn bestaetigt */
    var pending by mutableStateOf(mapOf<String, Boolean>())
    var busy by mutableStateOf(setOf<String>())
    private var metaAt = 0L
    private var coversAt = 0L
    /** /api/climates je Geraete-ID: rc (Raumregelung), Verbrauch, Verlauf, Zeitplan */
    var climates by mutableStateOf<Map<String, JSONObject>>(emptyMap())
    /** /api/climate-zones: Ebenen mit gemeinsamem Wunsch */
    var zones by mutableStateOf<List<JSONObject>>(emptyList())
    /** eingestellte Solltemperatur je Anlage bzw. „zone:<Ebene>“, bis die Cloud sie bestaetigt */
    var pendTarget by mutableStateOf(mapOf<String, Double>())
    /** uebrige Einstellungen je Anlage (output, mode, fan …), bis die Cloud sie bestaetigt */
    private var pendClimate by mutableStateOf(mapOf<String, Map<String, Any>>())
    private var climatesAt = 0L
    private val climateLoad = Mutex()
    private val climateSend = Mutex()
    private val climateSeq = mutableMapOf<String, Int>()

    fun api() = Api(prefs.url, prefs.token)

    fun say(t: String) { note = t; noteAt = System.currentTimeMillis() }

    /** Geraete als eigene Kachel (Energiemesser und zusammengefasste Kanaele nicht) */
    val shown: List<Device> get() = devices?.filter { !it.hiddenInList } ?: emptyList()

    fun rooms(list: Collection<Device>): List<String> = sortRooms(list.map { it.room }.toSet(), layout.rooms)

    fun device(id: String): Device? = devices?.let { l -> flat(l).firstOrNull { it.id == id } }

    fun favItems(): List<Pair<String, Any>> = layout.favs.mapNotNull { k ->
        when {
            k.startsWith("dev:") -> device(k.substring(4))?.let { k to it }
            k.startsWith("scene:") -> scenes.firstOrNull { it.id.toString() == k.substring(6) }?.let { k to it }
            else -> null
        }
    }

    fun isOn(d: Device) = pending[d.id] ?: (d.on == true)

    // ---------- Laden ----------
    suspend fun load() {
        try {
            val api = api()
            devices = api.devices()
            error = null
            updated = System.currentTimeMillis()
            val now = System.currentTimeMillis()
            if (now - metaAt > 30_000) {
                metaAt = now
                runCatching { scenes = api.scenes() }
                runCatching { loadLayout(api) }
            }
            val anyCover = devices?.any { it.isCover } == true
            if (anyCover && coversApi && (now - coversAt > 15_000 || devices?.any { it.moving } == true && now - coversAt > 4000)) {
                coversAt = now
                runCatching { loadCovers(api) }
            }
            // im Reiter „Klima“ und im Detailfenster haeufiger (ClimatePoll)
            if (now - climatesAt > 60_000 && devices?.any { it.isClimate } == true) loadClimates(api)
        } catch (e: AuthException) {
            authLost = true
            error = "Anmeldung abgelaufen"
        } catch (e: Exception) {
            error = e.message ?: e.javaClass.simpleName
        }
    }

    private suspend fun loadLayout(api: Api) {
        val l = api.layout()
        layout = l ?: layout.copy(local = true)
        prefs.layout = layout
    }

    suspend fun loadCovers(api: Api = api()) {
        val r = api.covers()
        if (r == null) { coversApi = false; return }
        val c = r.optJSONObject("covers") ?: JSONObject()
        covers = c.keys().asSequence().associateWith { c.getJSONObject(it) }
        // Automatik gibt es, sobald die Cloud das Feld „auto“ liefert (auch null)
        hasAuto = c.keys().asSequence().any { c.getJSONObject(it).has("auto") }
    }

    /** Ein Abruf nach dem anderen – ein aelterer ueberschreibt so nie einen neueren Stand. */
    suspend fun loadClimates(api: Api = api()) = climateLoad.withLock {
        climatesAt = System.currentTimeMillis()
        runCatching {
            api.climates()?.let { a -> climates = (0 until a.length()).map { a.getJSONObject(it) }.associateBy { it.optString("dev") } }
        }
        runCatching { zones = api.climateZones() }
        Unit
    }

    fun refreshSoon(ms: Long = 700) = scope.launch { delay(ms); load() }

    // ---------- Anordnung speichern ----------
    fun saveRooms(r: List<String>) = saveLayout(JSONObject().put("rooms", JSONArray(r))) { it.copy(rooms = r) }
    fun saveFavs(f: List<String>) = saveLayout(JSONObject().put("favs", JSONArray(f))) { it.copy(favs = f) }
    fun toggleFav(key: String) = saveFavs(if (key in layout.favs) layout.favs - key else layout.favs + key)

    private fun saveLayout(part: JSONObject, apply: (Layout) -> Layout) {
        layout = apply(layout); prefs.layout = layout
        scope.launch {
            try {
                val l = api().saveLayout(part)
                if (l != null) { layout = l; prefs.layout = l; metaAt = System.currentTimeMillis() }
                else { layout = layout.copy(local = true); prefs.layout = layout; say("Nur auf diesem Fernseher gespeichert – die Cloud teilt es ab 1.69.0") }
            } catch (e: Exception) {
                say("Nicht in der Cloud gespeichert: " + (e.message ?: e.javaClass.simpleName))
            }
        }
    }

    // ---------- Schalten ----------
    fun act(key: String, done: String? = null, f: suspend (Api) -> String?) = scope.launch {
        busy = busy + key
        try {
            val r = f(api())
            (r ?: done)?.let { say(it) }
        } catch (e: AuthException) {
            authLost = true
        } catch (e: Exception) {
            pending = pending - key
            say("Fehler: " + (e.message ?: e.javaClass.simpleName))
        }
        delay(600)
        load()
        if (devices?.any { it.isCover } == true) runCatching { loadCovers() }
        busy = busy - key
        pending = pending - key
    }

    fun toggle(d: Device) {
        if (d.isPush) { act(d.id, d.pushLabel + ": " + d.name) { it.push(d.id); null }; return }
        val v = !isOn(d)
        pending = pending + (d.id to v)
        act(d.id) { it.setOn(d.id, v); null }
    }

    fun setOn(d: Device, v: Boolean) {
        pending = pending + (d.id to v)
        act(d.id) { it.setOn(d.id, v); null }
    }

    fun brightness(d: Device, b: Int) = act(d.id) { it.brightness(d.id, b.coerceIn(1, 100)); null }

    fun runScene(s: Scene) = act("scene:${s.id}") { a ->
        val e = a.runScene(s.id)
        if (e.isEmpty()) "„${s.name}“ ausgeführt" else e.joinToString("; ")
    }

    /** Ein Rollo fahren: open/close/stop oder Position */
    fun cover(d: Device, action: String, pos: Int? = null) = act(d.id) { a ->
        if (pos != null) a.coverPos(d.id, pos) else a.cover(d.id, action); null
    }

    /** Mehrere Rollos: ueber /api/covers/move (versetzt, Aussperrschutz), sonst einzeln. */
    fun coversMove(list: List<Device>, action: String) = act("covers") { a ->
        val ids = list.filter { it.online && !it.locked }.map { it.id }
        val r = a.coversMove(ids, action)
        if (r == null) { ids.forEach { a.cover(it, action) }; return@act null }
        val skipped = r.optJSONArray("skipped")?.let { s -> (0 until s.length()).map { s.optString(it) } }.orEmpty()
        val queued = r.optJSONArray("queued")?.length() ?: 0
        buildList {
            add(when (action) { "open" -> "Rollos öffnen"; "close" -> "Rollos schließen"; else -> "Rollos gestoppt" })
            if (queued > 0) add("$queued fahren versetzt")
            if (skipped.isNotEmpty()) add("nicht gefahren: " + skipped.joinToString(", "))
        }.joinToString(" · ")
    }

    // ---------- Klima ----------
    private fun targetKey(id: String): String {
        val rc = climates[id]?.optJSONObject("rc")
        return if (rc == null || rc.isNull("zone")) id else "zone:" + rc.optString("zone")
    }

    /** Klimaanlage so, wie sie angezeigt wird: Wunsch der Raumregelung statt Geraete-Soll, dazu noch unbestaetigte Eingaben. */
    fun effective(d: Device): Device {
        if (!d.isClimate) return d
        val rc = climates[d.id]?.optJSONObject("rc")
        val target = pendTarget[targetKey(d.id)] ?: rc?.let { d.num(it, "wish") }
        val set = pendClimate[d.id].orEmpty()
        if (target == null && set.isEmpty()) return d
        val s = JSONObject()
        d.status.keys().forEach { s.put(it, d.status.get(it)) }
        set.forEach { (k, v) -> s.put(k, v) }
        if (target != null) s.put("target_C", target)
        val j = JSONObject()
        d.j.keys().forEach { j.put(it, d.j.get(it)) }
        return Device(j.put("status", s))
    }

    /** Eine Einstellung: on, mode, fan, swing_v, eco … */
    fun climateSet(d: Device, key: String, value: Any) {
        if (key != "display_toggle") pendClimate = pendClimate + (d.id to pendClimate[d.id].orEmpty() + ((if (key == "on") "output" else key) to value))
        climateSend(d.id, { it.climateSet(d.id, JSONObject().put(key, value)) }) { pendClimate = pendClimate - d.id }
    }

    /** −/+ wird sofort angezeigt; mehrere Tastendruecke gehen als ein Befehl raus. */
    fun climateStep(d: Device, dir: Int) {
        val v = climateStep(effective(d).status, dir)
        sendTarget(targetKey(d.id), v) { it.climateSet(d.id, JSONObject().put("target_C", v)) }
    }

    fun zoneStep(name: String, dir: Int) {
        val key = "zone:$name"
        val cur = pendTarget[key] ?: zones.firstOrNull { it.optString("name") == name }?.optDouble("wish")?.takeIf { !it.isNaN() } ?: 20.0
        val v = ((cur + dir * 0.5) * 2).roundToInt() / 2.0
        sendTarget(key, v.coerceIn(16.0, 26.0)) { it.climateZone(name, v.coerceIn(16.0, 26.0)) }
    }

    private fun sendTarget(key: String, v: Double, f: suspend (Api) -> Unit) {
        pendTarget = pendTarget + (key to v)
        climateSend("target:$key", f, wait = 700, latestOnly = true) { pendTarget = pendTarget - key }
    }

    /** Befehle nacheinander senden. Die vorlaeufige Anzeige faellt erst weg, wenn der letzte Befehl durch und neu geladen ist. */
    private fun climateSend(key: String, f: suspend (Api) -> Unit, wait: Long = 0, latestOnly: Boolean = false, done: () -> Unit) {
        val n = (climateSeq[key] ?: 0) + 1
        climateSeq[key] = n
        busy = busy + key
        scope.launch {
            delay(wait)
            climateSend.withLock {
                if (latestOnly && climateSeq[key] != n) return@launch
                try { f(api()) } catch (e: AuthException) { authLost = true } catch (e: Exception) {
                    say("Fehler: " + (e.message ?: e.javaClass.simpleName))
                }
            }
            if (climateSeq[key] != n) return@launch
            load()
            loadClimates()
            if (climateSeq[key] == n) { done(); busy = busy - key }
        }
    }

    fun climateSched(d: Device, s: JSONObject, on: Boolean) = act("sched:${d.id}", "Zeitpunkt " + if (on) "aktiv" else "aus") { a ->
        a.climateSched(d.id, JSONObject().put("id", s.optInt("id")).put("enabled", on).put("days", s.optInt("days"))
            .put("time", s.optString("time")).put("action", s.optJSONObject("action") ?: JSONObject()))
        loadClimates(a)
        null
    }

    fun autoOn(d: Device, on: Boolean) = act("auto:${d.id}", "Automatik ${d.name}: " + if (on) "an" else "aus") { it.autoOn(d.id, on); null }
    fun autoPause(d: Device, on: Boolean) =
        act("auto:${d.id}", if (on) "Automatik ${d.name}: heute pausiert" else "Automatik ${d.name}: Pause beendet") { it.autoPause(d.id, on); null }
    fun autoApply(d: Device) = act("auto:${d.id}") { a -> a.autoApply(d.id).ifEmpty { "${d.name}: fährt" } }
    fun autoAll(on: Boolean) = act("auto:all", "Automatik aller Rollos: " + if (on) "an" else "aus") { it.autoAll(on); null }
}

/** Gespeicherte Reihenfolge zuerst, neue Raeume alphabetisch dahinter, „Ohne Raum“ zuletzt. */
fun sortRooms(keys: Collection<String>, order: List<String>): List<String> {
    val pos = order.withIndex().associate { it.value to it.index }
    return keys.sortedWith(compareBy<String>({ it.isEmpty() }, { pos[it] ?: Int.MAX_VALUE }, { it.lowercase() }))
}

fun roomName(k: String) = k.ifEmpty { "Ohne Raum" }

/** Raumfarbe wie in der Weboberflaeche */
fun roomColor(k: String): Color {
    if (k.isEmpty()) return DIM
    var h = 0; for (c in k) h = (h * 31 + c.code) % 360
    return Color.hsl(h.toFloat(), 0.6f, 0.62f)
}

/** Kacheln eines Raums: Geraete, mehrkanalige als je eine Kachel pro Kanal. */
fun tilesOf(devs: List<Device>): List<Pair<Device, String>> = devs.flatMap { d ->
    if (d.channels.isEmpty()) listOf(d to d.name)
    else listOf(d to "${d.name} · ${d.chLabel}") + d.channels.map { c -> c to (if (c.name.startsWith(d.name)) c.name else "${d.name} · ${chName(c, d)}") }
}

// ---------------------------------------------------------------- Anzeige je Geraet
fun Device.isActive(on: Boolean): Boolean = when {
    isCover -> coverState in setOf("open", "opening") || (coverPos ?: 0) > 0 && coverState != "closed"
    isLock -> status.optInt("state") in setOf(3, 5, 6)
    isSmoke -> status.optBoolean("alarm")
    isClimate -> online && linkOk && status.optBoolean("output", status.optString("mode").let { it.isNotEmpty() && it != "off" })
    contactOpen -> true
    else -> hasOutput && on && online
}

fun activeColor(d: Device): Color = when {
    d.isCover -> BLUE
    d.isClimate -> if (d.status.optString("mode") == "heat") HEAT else BLUE
    d.isLock || d.isSmoke -> RED
    d.contactOpen -> YELLOW
    d.isPush -> BLUE
    else -> LAMP
}

fun devIcon(d: Device, on: Boolean): ImageVector {
    val n = d.name.lowercase(Locale.GERMANY)
    fun has(vararg w: String) = w.any { n.contains(it) }
    val words = n.split(Regex("[^\\p{L}]+")).toSet()
    return when {
        d.isCover -> if (d.isActive(on)) Icons.Rounded.RollerShades else Icons.Rounded.RollerShadesClosed
        d.isClimate -> Icons.Rounded.AcUnit
        d.isLock -> if (d.isActive(on)) Icons.Rounded.LockOpen else Icons.Rounded.Lock
        d.isSmoke -> Icons.Rounded.LocalFireDepartment
        d.isPush || has("tür", "falle", "öffner", "garagentor", "hoftor") || "tor" in words -> Icons.Rounded.DoorFront
        d.isFan || has("ventilator", "lüfter", "luefter") -> Icons.Rounded.Air
        !d.hasOutput && d.channels.isEmpty() -> when {
            d.status.has("contact") -> Icons.Rounded.SensorDoor
            d.status.has("motion") -> Icons.AutoMirrored.Rounded.DirectionsRun
            d.status.has("moisture") -> Icons.Rounded.WaterDamage
            d.temperature != null -> Icons.Rounded.Thermostat
            d.humidity != null -> Icons.Rounded.WaterDrop
            d.power != null -> Icons.Rounded.ElectricMeter
            else -> Icons.Rounded.Sensors
        }
        d.isLight || has("licht", "lampe", "leuchte", "led", "strahler", "spot", "bett") -> Icons.Rounded.Lightbulb
        has("heiz", "warmwasser", "boiler", "therme") -> Icons.Rounded.Whatshot
        has("tv", "fernseh") -> Icons.Rounded.Tv
        has("pumpe", "brunnen", "bewässer") -> Icons.Rounded.WaterDrop
        has("wasch", "trockner", "spül") -> Icons.Rounded.LocalLaundryService
        has("kühl", "gefrier") -> Icons.Rounded.Kitchen
        d.meterOnly -> Icons.Rounded.ElectricMeter
        else -> Icons.Rounded.Power
    }
}

fun sceneIcon(n: String): ImageVector = when {
    n.contains("film", true) || n.contains("kino", true) || n.contains("tv", true) -> Icons.Rounded.Movie
    n.contains("abend", true) || n.contains("nacht", true) || n.contains("schlaf", true) -> Icons.Rounded.Bedtime
    n.equals("aus", true) || n.contains("alles aus", true) -> Icons.Rounded.PowerSettingsNew
    n.contains("morgen", true) || n.contains("tag", true) -> Icons.Rounded.WbSunny
    n.contains("weg", true) || n.contains("urlaub", true) -> Icons.Rounded.DirectionsWalk
    else -> Icons.Rounded.AutoAwesome
}

private val CVS = mapOf("open" to "offen", "closed" to "zu", "opening" to "öffnet …", "closing" to "schließt …",
    "stopped" to "angehalten", "calibrating" to "kalibriert …")

fun fmt(v: Double?, dec: Int, unit: String): String =
    if (v == null) "–" else String.format(Locale.GERMANY, "%.${dec}f", v) + if (unit.isEmpty()) "" else " $unit"

/** Kurzer Zustand fuer die Kachel. */
fun tileState(d: Device, on: Boolean): String {
    val s = d.status
    return when {
        d.isCover -> if (!d.online) "offline" else (CVS[d.coverState] ?: d.coverState.ifEmpty { "–" }) + (d.coverPos?.let { " · $it %" } ?: "")
        d.isClimate -> climateState(d)
        d.isLock -> s.optString("state_txt").ifEmpty { if (d.online) "–" else "schläft" }
        d.isSmoke -> if (s.optBoolean("alarm")) "ALARM" else if (d.online) "ok" else "schläft"
        d.isFan -> if (!d.online) "offline" else if (s.optBoolean("output")) "Stufe " + s.optInt("speed") else "Aus"
        !d.online && !d.isSensor -> "offline"
        d.meterOnly && !s.optBoolean("output") && s.has("output") -> "AUSGELÖST"
        d.meterOnly -> d.power?.let { fmt(it, 0, "W") } ?: "Messung"
        d.isPush -> if (on) "löst aus …" else d.pushLabel
        d.hasOutput -> (if (on) "An" else "Aus") + (d.brightness?.takeIf { on }?.let { " · $it %" } ?: "")
        else -> sensorText(d).ifEmpty { if (d.isSensor) ago(d.lastSeen) else d.model }
    }
}

/** Messwerte einer Kachel (zweite Zeile). */
fun sensorText(d: Device): String = buildList {
    if (!d.isClimate) d.temperature?.let { add(t1(it) + " °C") }
    else d.temperature?.let { add("Raum " + t1(it) + " °C") }
    d.humidity?.let { add("${it.roundToInt()} %") }
    if (d.status.has("contact") && !d.status.isNull("contact")) add(if (d.status.optBoolean("contact")) "offen" else "zu")
    if (d.status.has("motion") && !d.status.isNull("motion")) add(if (d.status.optBoolean("motion")) "Bewegung" else "ruhig")
    if (d.status.has("moisture") && !d.status.isNull("moisture")) add(if (d.status.optBoolean("moisture")) "NASS" else "trocken")
    d.num(d.status, "lux")?.let { add("${it.roundToInt()} lx") }
}.joinToString(" · ")

fun tileSub(d: Device, on: Boolean): String = buildList {
    if (d.hasOutput || d.isCover || d.isClimate) {
        d.power?.takeIf { it >= 0.5 }?.let { add(fmt(it, 0, "W")) }
        if (!d.isClimate) d.temperature?.let { add(t1(it) + " °C") }
        if (d.isClimate) d.temperature?.let { add("Raum " + t1(it) + " °C") }
    } else if (tileState(d, on) != sensorText(d)) {
        sensorText(d).takeIf { it.isNotEmpty() }?.let { add(it) }
    }
    d.battery?.takeIf { it < 25 }?.let { add("Batterie ${it.roundToInt()} %") }
    if (d.locked) add("🔒")
}.joinToString(" · ")

// ---------------------------------------------------------------- Rollo-Automatik (Cloud 1.71.0)
/** Kurzfassung wie in der Weboberflaeche: „▲ 07:30 · ▼ 21:15 · ☀ 30 %“ bzw. „aus“; null = keine Automatik eingerichtet. */
fun autoSummary(a: JSONObject?): String? {
    if (a == null || a.has("error")) return null
    if (!a.optBoolean("enabled")) return "aus"
    val c = a.optJSONObject("cfg") ?: JSONObject()
    val t = a.optJSONObject("today") ?: JSONObject()
    fun on(k: String) = c.optJSONObject(k)?.optBoolean("on") == true
    return buildList {
        if (on("open")) add("▲ " + t.optString("open").ifEmpty { "–" })
        if (on("close")) add("▼ " + t.optString("close").ifEmpty { "–" })
        if (on("shade")) add("☀ " + c.optJSONObject("shade")!!.optInt("pos") + " %")
        if (on("wind")) add("🌬 " + c.optJSONObject("wind")!!.optDouble("kmh").let { if (it.isNaN()) "–" else it.roundToInt().toString() })
        if (on("lock")) add("🚪")
        if (c.optJSONObject("frost")?.optString("mode") == "off") add("❄ aus")
    }.joinToString(" · ").ifEmpty { "an" }
}

/** Hinweise der Automatik (Sturm, Aussperrschutz, pausiert, ruht von Hand, Beschattung …). */
fun autoTags(a: JSONObject?): List<Pair<String, Color>> {
    if (a == null || a.has("error") || !a.optBoolean("enabled")) return emptyList()
    val out = mutableListOf<Pair<String, Color>>()
    val w = a.optJSONObject("wind")
    if (w?.optBoolean("active") == true) out += ("🌬 Sturmschutz" + (w.optDouble("v").takeIf { !it.isNaN() }?.let { " · ${it.roundToInt()} km/h" } ?: "")) to RED
    val lk = a.optJSONObject("lock")?.optJSONArray("open")
    if (lk != null && lk.length() > 0) out += ("🚪 " + (0 until lk.length()).joinToString(", ") { lk.optString(it) } + " offen") to YELLOW
    if (a.optBoolean("paused")) out += "⏸ heute pausiert" to DIM
    if (a.optBoolean("hold")) out += ("✋ ruht " + a.optString("hold_txt")).trim() to DIM
    val sh = a.optJSONObject("shade")
    if (sh?.optBoolean("active") == true && w?.optBoolean("active") != true) out += "☀ Beschattung ${sh.optInt("pos")} %" to YELLOW
    a.optString("pending").takeIf { it.isNotEmpty() && it != "null" }?.let { out += "⏳ $it" to BLUE }
    if (a.optBoolean("loc_missing")) out += "Standort fehlt (Cloud → Einstellungen)" to RED
    return out
}

/** Naechster Schritt (Automatik oder Zeitplan): „heute 21:15 schließen“ */
fun coverNext(info: JSONObject?): String? {
    val n = info?.optJSONObject("next") ?: return null
    val when_ = n.optString("when"); val act = n.optString("act")
    if (when_.isEmpty()) return null
    val name = n.optString("name").takeIf { it.isNotEmpty() && it != "null" && it != "Automatik" }
    return "$when_ $act" + (name?.let { " ($it)" } ?: "")
}

fun raPos(v: Int) = if (v >= 100) "ganz offen" else if (v <= 0) "ganz zu" else "$v % offen"
