package de.pagurus.tv

import android.content.Context
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.focus.focusRestorer
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.tv.material3.*
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

// ---------- Farben (RiffOS, wie Handy-App und Cloud) ----------
internal val BG = Color(0xFF0F1419)
internal val CARD = Color(0xFF1A2129)
internal val CARD_ON = Color(0xFF1E2A33)
internal val CARD_F = Color(0xFF283642)
internal val TXT = Color(0xFFECEFF1)
internal val DIM = Color(0xFF8A96A3)
internal val GREEN = Color(0xFF3FB950)
internal val ACCENT = Color(0xFF2F9BE0)
internal val BLUE = Color(0xFF4EA8F0)
internal val YELLOW = Color(0xFFF0B429)
internal val LAMP = Color(0xFFF2C14E)
internal val RED = Color(0xFFF85149)
internal val WARN = Color(0xFFD29922)
internal val ICON_BG = Color(0xFF26303A)
internal val ICON_FG = Color(0xFFB8C2CC)

class Prefs(ctx: Context) {
    private val p = ctx.getSharedPreferences("pagurus", Context.MODE_PRIVATE)
    var url: String
        get() = p.getString("url", "http://192.168.4.102:8080")!!
        set(v) = p.edit().putString("url", v).apply()
    var user: String
        get() = p.getString("user", "admin")!!
        set(v) = p.edit().putString("user", v).apply()
    var token: String?
        get() = p.getString("token", null)
        set(v) = p.edit().putString("token", v).apply()
    var keepOn: Boolean
        get() = p.getBoolean("keepOn", true)
        set(v) = p.edit().putBoolean("keepOn", v).apply()
    var allowSwitch: Boolean
        get() = p.getBoolean("allowSwitch", true)
        set(v) = p.edit().putBoolean("allowSwitch", v).apply()
    /** Auswahl fuer „Licht“ und „Rollos“: null = noch nicht gewaehlt (automatisch) */
    var selection: Set<String>?
        get() = if (p.contains("sel")) p.getStringSet("sel", emptySet())!!.toSet() else null
        set(v) = if (v == null) p.edit().remove("sel").apply() else p.edit().putStringSet("sel", v).apply()
    /** Einstellungen der frueheren App „Licht & Rollos“ sind uebernommen (Handover.kt) */
    var handover: Boolean
        get() = p.getBoolean("handover", false)
        set(v) = p.edit().putBoolean("handover", v).apply()
    /** zuletzt gewaehlter Reiter: fav, rooms, light, covers, climate, overview, temps */
    var tabKey: String
        get() = p.getString("tabKey", "fav")!!
        set(v) = p.edit().putString("tabKey", v).apply()
    /** Anordnung (Favoriten, Raum-Reihenfolge) – Kopie aus der Cloud bzw. lokal, wenn die Cloud zu alt ist */
    var layout: Layout
        get() = try { Layout.of(org.json.JSONObject(p.getString("layout", "{}")!!), p.getBoolean("layout_local", false)) } catch (e: Exception) { Layout() }
        set(v) = p.edit().putString("layout", v.json().toString()).putBoolean("layout_local", v.local).apply()
    /** letzte Suche nach einer neuen Version (ms) */
    var updChecked: Long
        get() = p.getLong("updChecked", 0L)
        set(v) = p.edit().putLong("updChecked", v).apply()
    /** Kameras (Reolink: Schnappschuss ueber /cgi-bin/api.cgi?cmd=Snap); Kamera 1 = Klingel-Kamera */
    var cams: List<Cam>
        get() = runCatching {
            val a = org.json.JSONArray(p.getString("cams", "[]"))
            (0 until a.length()).map { Cam(a.getJSONObject(it)) }
        }.getOrDefault(emptyList())
        set(v) = p.edit().putString("cams", org.json.JSONArray(v.map { it.json() }).toString()).apply()
    fun cam(i: Int): Cam = cams.getOrNull(i) ?: Cam("Kamera ${i + 1}", "", "", "")
    fun setCam(i: Int, c: Cam) {
        val l = (0..maxOf(i, cams.size - 1)).map { cam(it) }.toMutableList()
        l[i] = c
        cams = l
    }
    /** Kameraansicht: Index der Kamera, -1 = abwechselnd, -2 = beide */
    var camMode: Int
        get() = p.getInt("camMode", 0)
        set(v) = p.edit().putInt("camMode", v).apply()
    /** Meldungen (Waschmaschine fertig, Fenster offen …) und Klingel ueber allen Apps einblenden */
    var notify: Boolean
        get() = p.getBoolean("notify", true)
        set(v) = p.edit().putBoolean("notify", v).apply()
    /** Beim Klingeln den Knopf „Tuer oeffnen“ anbieten */
    var doorOpen: Boolean
        get() = p.getBoolean("doorOpen", true)
        set(v) = p.edit().putBoolean("doorOpen", v).apply()
    /** Geraete-ID der Klingel (Shelly-Eingang), "" = keine */
    var bellDev: String
        get() = p.getString("bellDev", "")!!
        set(v) = p.edit().putString("bellDev", v).apply()
    /** Einstellungen per adb setzen: am start -n de.pagurus.tv/.MainActivity --es cam1_host 192.168.0.11 --es cam1_user … --es cam1_pass … */
    fun applyExtras(i: android.content.Intent?) {
        val e = i?.extras ?: return
        for (n in 1..2) {
            val k = "cam$n"
            if (listOf("_host", "_user", "_pass", "_name").none { e.containsKey(k + it) }) continue
            val c = cam(n - 1)
            setCam(n - 1, Cam(e.getString(k + "_name") ?: c.name, e.getString(k + "_host")?.trim() ?: c.host,
                e.getString(k + "_user")?.trim() ?: c.user, e.getString(k + "_pass") ?: c.pass))
        }
        e.getString("url")?.let { url = it.trim() }
        if (e.containsKey("notify")) notify = e.getString("notify") != "0" && e.getString("notify") != "false"
    }
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = Prefs(this)
        prefs.applyExtras(intent)
        applyKeepOn(prefs.keepOn)
        if (HOME_APP) { Handover.pull(this, prefs); AlertService.start(this) }
        setContent {
            MaterialTheme(colorScheme = darkColorScheme(background = BG, surface = BG, onSurface = TXT, primary = ACCENT)) {
                Box(Modifier.fillMaxSize().background(BG)) {
                    if (BuildConfig.CONTROL) MovedScreen(prefs) else App(prefs, { applyKeepOn(it) })
                }
            }
        }
    }

    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        Prefs(this).applyExtras(intent)
        if (HOME_APP) AlertService.start(this)
    }

    /** RiffBeat-Buehne: Tasten zuerst an RiffKeys (ohne Buehne reicht der Handler alles durch) */
    @android.annotation.SuppressLint("RestrictedApi")
    override fun dispatchKeyEvent(event: android.view.KeyEvent): Boolean = RiffKeys.on(event) || super.dispatchKeyEvent(event)

    private fun applyKeepOn(on: Boolean) {
        if (on) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }
}

/** Eigenstaendige Player (RiffBeat, RiffSDR, RiffStream): ohne Geraete, Kameras und Meldungen */
val PLAYER_APP = BuildConfig.MUSIK || BuildConfig.SDR || BuildConfig.STREAM
/** RiffControl (de.pagurus.tv): Haus anzeigen und schalten, Kameras, Meldungen, Klingel */
val HOME_APP = !PLAYER_APP && !BuildConfig.CONTROL

enum class Scr { MAIN, SETTINGS, PICKER, BELL, CAMERA, FAVS, ROOMS }

/** Darf die App schalten? (⚙ → „Schalten mit OK“, Standard an) */
fun canSwitch(prefs: Prefs) = prefs.allowSwitch

@Composable
fun App(prefs: Prefs, onKeepOn: (Boolean) -> Unit, model: TvModel? = null, startTab: String? = null, poll: Boolean = true) {
    val scope = rememberCoroutineScope()
    val m = model ?: remember { TvModel(prefs, scope) }
    var scr by remember { mutableStateOf(if (prefs.token == null && model == null) Scr.SETTINGS else Scr.MAIN) }
    var camBell by remember { mutableStateOf(false) }
    var detail by remember { mutableStateOf<String?>(null) }
    var settingsMsg by remember { mutableStateOf<String?>(null) }
    val ctx = androidx.compose.ui.platform.LocalContext.current

    // Geraete laufend holen (Rollos in Fahrt: schneller)
    LaunchedEffect(scr == Scr.SETTINGS, poll) {
        if (scr == Scr.SETTINGS || !poll) return@LaunchedEffect
        m.authLost = false
        while (true) {
            m.load()
            if (m.authLost) { settingsMsg = "Anmeldung abgelaufen"; scr = Scr.SETTINGS; return@LaunchedEffect }
            delay(if (m.devices?.any { it.moving } == true) 1500 else if (BuildConfig.SDR || BuildConfig.STREAM) 60_000 else if (BuildConfig.MUSIK) 5000 else 3000)
        }
    }
    // Neue Version? (hoechstens alle 6 Stunden nachsehen)
    LaunchedEffect(poll) {
        if (!poll) return@LaunchedEffect
        delay(4000)
        if (System.currentTimeMillis() - prefs.updChecked > 6 * 3600_000L) Updater.check(prefs)
    }

    // Meldungen in der App, falls der Dienst nicht ueber anderen Apps einblenden darf
    var banner by remember { mutableStateOf<Alert?>(null) }
    LaunchedEffect(Unit) {
        AlertBus.flow.collect { a ->
            banner = a
            if (a.isBell && HOME_APP) { camBell = true; scr = Scr.CAMERA }
        }
    }
    LaunchedEffect(banner) { if (banner != null) { delay(15_000); banner = null } }

    val back = { scr = Scr.MAIN }
    Box(Modifier.fillMaxSize()) {
        when (scr) {
            Scr.SETTINGS -> {
                BackHandler(enabled = prefs.token != null) { scr = Scr.MAIN }
                SettingsScreen(prefs, settingsMsg ?: m.error.takeIf { prefs.token == null }, onKeepOn,
                    onPick = if (HOME_APP) ({ scr = Scr.PICKER }) else null,
                    onBell = if (HOME_APP) ({ scr = Scr.BELL }) else null,
                    onFavs = { scr = Scr.FAVS }, onRooms = { scr = Scr.ROOMS },
                ) { settingsMsg = null; m.error = null; scr = Scr.MAIN }
            }
            Scr.PICKER -> m.devices?.let { BackHandler(onBack = back); PickerScreen(prefs, it, back) } ?: run { scr = Scr.MAIN }
            Scr.BELL -> m.devices?.let { BackHandler(onBack = back); BellScreen(prefs, it, back) } ?: run { scr = Scr.MAIN }
            Scr.CAMERA -> { BackHandler { scr = Scr.MAIN; camBell = false }; CameraScreen(prefs, camBell) { scr = Scr.MAIN; camBell = false } }
            Scr.FAVS -> FavEditScreen(m, back)
            Scr.ROOMS -> RoomSortScreen(m, back)
            Scr.MAIN -> if (BuildConfig.STREAM) StreamScreen(prefs, m) { scr = Scr.SETTINGS } else if (BuildConfig.SDR) SdrScreen(prefs, m) { scr = Scr.SETTINGS } else if (BuildConfig.MUSIK) RiffBeatScreen(prefs, m) { scr = Scr.SETTINGS } else MainScreen(prefs, m, startTab,
                onSettings = { scr = Scr.SETTINGS }, onCamera = { scr = Scr.CAMERA },
                onFavs = { scr = Scr.FAVS }, onRooms = { scr = Scr.ROOMS }, openDetail = { detail = it.id })
        }
        detail?.let { DeviceDialog(it, m, canSwitch(prefs)) { detail = null } }

        // kurze Rueckmeldung unten
        var noteVisible by remember { mutableStateOf(false) }
        LaunchedEffect(m.noteAt) { if (m.noteAt > 0) { noteVisible = true; delay(4500); noteVisible = false } }
        val note = m.note
        if (noteVisible && note != null && detail == null) {
            Text(note, color = if (note.startsWith("Fehler")) RED else TXT, fontSize = 17.sp,
                modifier = Modifier.align(Alignment.BottomCenter).padding(bottom = 28.dp)
                    .background(CARD_F.copy(alpha = 0.97f), RoundedCornerShape(12.dp)).padding(horizontal = 20.dp, vertical = 10.dp))
        }
        banner?.let { a ->
            Column(Modifier.align(Alignment.TopEnd).padding(top = 90.dp, end = 48.dp).width(480.dp)
                .background(CARD.copy(alpha = 0.97f), RoundedCornerShape(16.dp)).border(2.dp, if (a.isBell) YELLOW else GREEN, RoundedCornerShape(16.dp))
                .padding(horizontal = 20.dp, vertical = 14.dp)) {
                Text(if (a.isBell) "🔔 Klingel" else a.name.ifEmpty { "RiffControl" }, color = if (a.isBell) YELLOW else GREEN, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                Text(a.text, color = TXT, fontSize = 20.sp)
            }
        }
    }
}

// ======================= Hauptansicht =======================
@OptIn(ExperimentalComposeUiApi::class)
@Composable
fun MainScreen(
    prefs: Prefs, m: TvModel, startTab: String?,
    onSettings: () -> Unit, onCamera: () -> Unit, onFavs: () -> Unit, onRooms: () -> Unit, openDetail: (Device) -> Unit,
) {
    val canSw = canSwitch(prefs)
    val list = m.devices
    // „Räume“ zeigt alles, „Licht“ und „Rollos“ nur die Auswahl (⚙ → Licht & Rollos auswählen)
    val roomDevs = list?.filter { !it.hiddenInList }
    val lights = list?.let { l -> flat(l).filter { !it.isCover && lightCandidate(it) && picked(prefs, it) } }.orEmpty()
    val covers = list?.let { l -> flat(l).filter { it.isCover && picked(prefs, it) } }.orEmpty()
    val climates = list?.filter { it.isClimate && !it.hiddenInList }.orEmpty()
    val tabs = buildList {
        add("fav" to "Favoriten"); add("rooms" to "Räume")
        if (lights.isNotEmpty() || m.scenes.isNotEmpty()) add("light" to "Licht")
        if (covers.isNotEmpty()) add("covers" to "Rollos")
        if (climates.isNotEmpty()) add("climate" to "Klima")
        add("overview" to "Übersicht"); add("temps" to "Temperatur")
    }
    var tab by remember { mutableStateOf(startTab ?: prefs.tabKey) }
    val cur = if (tabs.any { it.first == tab }) tab else "fav"
    val idx = tabs.indexOfFirst { it.first == cur }
    val tabFr = remember { FocusRequester() }
    val first = remember { FocusRequester() }
    val scope = rememberCoroutineScope()
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) { while (true) { now = System.currentTimeMillis(); delay(1000) } }
    // Beim Oeffnen: Fokus auf die erste Kachel (sonst auf den Reiter)
    LaunchedEffect(Unit) {
        snapshotFlow { m.devices != null }.first { it }
        delay(250)
        runCatching { first.requestFocus() }.onFailure { runCatching { tabFr.requestFocus() } }
    }
    // Zurueck: erst zu den Favoriten, dann beendet die App
    BackHandler(enabled = cur != "fav") {
        tab = "fav"; prefs.tabKey = "fav"
        scope.launch { delay(60); runCatching { tabFr.requestFocus() } }
    }

    Column(Modifier.fillMaxSize().padding(horizontal = 40.dp, vertical = 20.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column {
                RiffControlLogo(if (tabs.size > 5) 20 else 24)
                Text("by RiffOS", fontSize = 11.sp, fontWeight = FontWeight.SemiBold, color = ACCENT)
            }
            val tight = tabs.size > 5          // ab sechs Reitern: sonst bleibt rechts kein Platz fuer Uhr und Knoepfe
            val full = tabs.size > 6
            Spacer(Modifier.width(if (tight) 14.dp else 24.dp))
            TabRow(selectedTabIndex = idx.coerceAtLeast(0), modifier = Modifier.focusRestorer { tabFr }) {
                tabs.forEachIndexed { i, (k, label) ->
                    Tab(selected = i == idx, onFocus = { tab = k; prefs.tabKey = k },
                        modifier = if (i == idx) Modifier.focusRequester(tabFr) else Modifier) {
                        Text(label, fontSize = if (full) 14.sp else 16.sp, modifier = Modifier.padding(horizontal = if (full) 6.dp else if (tight) 8.dp else 12.dp, vertical = 6.dp))
                    }
                }
            }
            Spacer(Modifier.weight(1f))
            if (!tight) m.error?.let {
                Text("⚠ $it", color = RED, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 220.dp))
                Spacer(Modifier.width(12.dp))
            }
            Updater.available?.let { u ->
                Btn(if (tight) "" else "Update ${u.version}", icon = Icons.Rounded.SystemUpdate, primary = true, onClick = onSettings)
                Spacer(Modifier.width(10.dp))
            }
            Text(SimpleDateFormat("HH:mm", Locale.GERMANY).format(Date(now)), fontSize = if (full) 22.sp else 26.sp, color = TXT)
            Spacer(Modifier.width(if (full) 10.dp else 14.dp))
            Btn("", icon = Icons.Rounded.Videocam, onClick = onCamera); Spacer(Modifier.width(8.dp))
            Btn("", icon = Icons.Rounded.Settings, onClick = onSettings)
        }
        // viele Reiter: die Stoerung steht unter der Kopfzeile, oben ist kein Platz
        if (tabs.size > 5) m.error?.let { Text("⚠ $it", color = RED, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis) }
        Spacer(Modifier.height(14.dp))
        Box(Modifier.weight(1f).fillMaxWidth()) {
            if (cur == "musik") {
                MusikScreen(prefs, m, first)
            } else if (list == null || roomDevs == null) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Text(m.error ?: "Lade Geräte …", color = DIM, fontSize = 22.sp) }
            } else when (cur) {
                "fav" -> FavoritesScreen(m, canSw, first, openDetail, onFavs)
                "rooms" -> RoomsScreen(m, roomDevs, canSw, first, openDetail, onRooms, showScenes = canSw)
                "light" -> RoomsScreen(m, lights, canSw, first, openDetail, onRooms, showScenes = canSw, expand = false)
                "covers" -> CoversScreen(m, covers, canSw, first, openDetail)
                "climate" -> ClimateScreen(m, climates, canSw, first, openDetail)
                "overview" -> Overview(list)
                else -> TempGrid(list.filter { it.temperature != null && !it.hiddenInList }, m.layout.rooms)
            }
        }
    }
}

@Composable
fun TempGrid(list: List<Device>, roomOrder: List<String> = emptyList()) {
    if (list.isEmpty()) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Text("Keine Temperaturfühler gefunden", color = DIM, fontSize = 22.sp) }
        return
    }
    val pos = sortRooms(list.map { it.room }.toSet(), roomOrder).withIndex().associate { it.value to it.index }
    val sorted = list.sortedWith(compareBy<Device> { pos[it.room] ?: 0 }.thenBy { it.name.lowercase() })
    LazyVerticalGrid(
        columns = GridCells.Adaptive(250.dp),
        horizontalArrangement = Arrangement.spacedBy(14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
        contentPadding = PaddingValues(bottom = 32.dp, top = 4.dp),
    ) {
        items(sorted, key = { it.id }) { d ->
            val t = d.temperature!!
            val col = when { t < 16 -> BLUE; t < 19 -> Color(0xFF7FC8F8); t <= 23.5 -> GREEN; t <= 26 -> YELLOW; else -> RED }
            Card(
                onClick = {},
                modifier = Modifier.fillMaxWidth().height(190.dp),
                shape = CardDefaults.shape(RoundedCornerShape(14.dp)),
                colors = CardDefaults.colors(containerColor = CARD, focusedContainerColor = CARD_F),
                scale = CardDefaults.scale(focusedScale = 1.04f),
            ) {
                Column(Modifier.fillMaxSize().padding(16.dp)) {
                    Text(d.room.ifEmpty { "Ohne Raum" }, fontSize = 14.sp, color = DIM, maxLines = 1)
                    Text(d.name, fontSize = 17.sp, fontWeight = FontWeight.SemiBold, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Spacer(Modifier.weight(1f))
                    Row(verticalAlignment = Alignment.Bottom) {
                        Text(t1(t), fontSize = 52.sp, fontWeight = FontWeight.Bold, color = if (d.online || d.isSensor) col else DIM)
                        Text(" °C", fontSize = 22.sp, color = DIM, modifier = Modifier.padding(bottom = 8.dp))
                        Spacer(Modifier.weight(1f))
                        d.humidity?.let { Text("${it.roundToInt()} %", fontSize = 24.sp, color = BLUE, modifier = Modifier.padding(bottom = 6.dp)) }
                    }
                    val extra = buildList {
                        if (d.isClimate) {
                            d.num(d.status, "target_C")?.let { add("Soll " + t1(it) + " °C") }
                            d.num(d.status, "outdoor_C")?.let { add("außen " + t1(it) + " °C") }
                        }
                        d.battery?.let { add("Batterie ${it.roundToInt()} %") }
                        if (d.isSensor) add(ago(d.lastSeen))
                        else if (!d.online) add("offline")
                    }
                    Text(extra.joinToString(" · "), fontSize = 13.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

// ---------- Texte ----------
private val CVS = mapOf("open" to "offen", "closed" to "geschlossen", "opening" to "öffnet …", "closing" to "schließt …",
    "stopped" to "angehalten", "calibrating" to "kalibriert …")

fun t1(v: Double) = String.format(Locale.GERMANY, "%.1f", v)

fun ago(ts: Double): String {
    if (ts <= 0) return "nie"
    val s = (System.currentTimeMillis() / 1000.0 - ts).toLong()
    return when {
        s < 90 -> "gerade eben"
        s < 3600 -> "vor ${s / 60} min"
        s < 86400 -> "vor ${s / 3600} h"
        else -> "vor ${s / 86400} d"
    }
}

fun chName(c: Device, b: Device): String {
    val p = b.name + " · "
    return if (c.name.startsWith(p)) c.name.substring(p.length) else c.name
}

fun stateOf(d: Device): Pair<String, Color> {
    val s = d.status
    return when {
        d.isCover -> {
            val pos = d.num(s, "current_pos")
            (CVS[s.optString("state")] ?: s.optString("state", "–")) + (pos?.let { " · ${it.roundToInt()} %" } ?: "") to BLUE
        }
        d.isClimate -> {
            climateState(d) to if (!d.linkOk) RED else if (d.isActive(true)) activeColor(d) else DIM
        }
        d.isLock -> s.optString("state_txt", "–") to when (s.optInt("state")) { 1 -> GREEN; 3, 5, 6 -> YELLOW; 254 -> RED; else -> TXT }
        d.isFan -> (if (s.has("output")) (if (s.optBoolean("output")) "Stufe " + s.optInt("speed") else "AUS") else "Ventilator") to
            if (s.optBoolean("output")) GREEN else DIM
        s.optBoolean("meter_only") && !s.optBoolean("output") -> "AUSGELÖST" to RED
        d.hasOutput -> {
            val on = s.optBoolean("output")
            val bri = if (on && s.has("brightness")) " · ${s.optInt("brightness")} %" else ""
            (if (on) "AN$bri" else "AUS") to if (on) GREEN else DIM
        }
        else -> "" to TXT
    }
}

fun valuesOf(d: Device): String {
    val s = d.status
    val out = mutableListOf<String>()
    d.power?.let { out += String.format(Locale.GERMANY, "%.1f W", it) }
    if (d.hasPower || d.meter != null) {
        val wh = if (d.channels.isNotEmpty()) (listOf(d) + d.channels).sumOf { it.todayWh } else d.meter?.optDouble("today_wh") ?: d.todayWh
        out += if (wh >= 1000) String.format(Locale.GERMANY, "heute %.2f kWh", wh / 1000) else "heute ${wh.roundToInt()} Wh"
    }
    if (!d.isClimate) d.temperature?.let { out += t1(it) + " °C" }
    if (d.isClimate) {
        d.temperature?.let { out += "Raum " + t1(it) + " °C" }
        if (d.num(s, "ext_temperature_C") != null) d.num(s, "current_C")?.let { out += "am Gerät " + t1(it) + " °C" }
        d.num(s, "outdoor_C")?.let { out += "außen " + t1(it) + " °C" }
    }
    d.humidity?.let { out += "${it.roundToInt()} %rF" }
    d.num(s, "lux")?.let { out += "${it.roundToInt()} lx" }
    if (s.has("contact") && !s.isNull("contact")) out += if (s.optBoolean("contact")) "offen" else "zu"
    if (s.has("motion") && !s.isNull("motion")) out += if (s.optBoolean("motion")) "Bewegung" else "ruhig"
    if (s.has("moisture") && !s.isNull("moisture")) out += if (s.optBoolean("moisture")) "NASS" else "trocken"
    d.battery?.let { out += "Batt. ${it.roundToInt()} %" }
    if (d.isSensor) out += ago(d.lastSeen)
    if (!d.online && !d.isSensor) out.add(0, "offline")
    return out.joinToString(" · ")
}


// ======================= Einstellungen =======================
@Composable
fun SettingsScreen(
    prefs: Prefs, initialError: String?, onKeepOn: (Boolean) -> Unit, onPick: (() -> Unit)?, onBell: (() -> Unit)? = null,
    onFavs: () -> Unit, onRooms: () -> Unit, onDone: () -> Unit,
) {
    var url by remember { mutableStateOf(prefs.url) }
    var user by remember { mutableStateOf(prefs.user) }
    var pw by remember { mutableStateOf("") }
    var keepOn by remember { mutableStateOf(prefs.keepOn) }
    var allowSw by remember { mutableStateOf(prefs.allowSwitch) }
    var msg by remember { mutableStateOf(initialError) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val first = remember { FocusRequester() }
    LaunchedEffect(Unit) { delay(80); runCatching { first.requestFocus() } }
    val loggedIn = prefs.token != null
    @Composable fun KeepOnBtn() = Btn("Bildschirm anlassen: " + if (keepOn) "an" else "aus") { keepOn = !keepOn; prefs.keepOn = keepOn; onKeepOn(keepOn) }

    Row(Modifier.fillMaxSize().padding(horizontal = 40.dp, vertical = 22.dp), horizontalArrangement = Arrangement.spacedBy(40.dp, Alignment.CenterHorizontally)) {
        Column(Modifier.width(520.dp).fillMaxHeight().verticalScroll(rememberScrollState())) {
            if (HOME_APP) RiffControlLogo(28)
            else Text(if (BuildConfig.STREAM) "RiffStream" else if (BuildConfig.SDR) "RiffSDR" else "RiffBeat", fontSize = 28.sp, fontWeight = FontWeight.Bold, color = TXT)
            Text("by RiffOS", fontSize = 12.sp, fontWeight = FontWeight.SemiBold, color = ACCENT)
            Spacer(Modifier.height(16.dp))
            if (loggedIn) {
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Btn("Zurück", Modifier.focusRequester(first), primary = true, icon = Icons.Rounded.ArrowBack, onClick = onDone)
                    if (!PLAYER_APP) {
                        Btn("Favoriten …", icon = Icons.Rounded.Star, onClick = onFavs)
                        Btn("Räume sortieren …", icon = Icons.Rounded.SwapVert, onClick = onRooms)
                    }
                }
                Spacer(Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (onPick != null) Btn("Licht & Rollos auswählen …", icon = Icons.Rounded.Checklist, onClick = onPick)
                    if (!HOME_APP) KeepOnBtn()
                }
                if (HOME_APP) {
                    Spacer(Modifier.height(10.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Btn("Schalten mit OK: " + if (allowSw) "an" else "aus") { allowSw = !allowSw; prefs.allowSwitch = allowSw }
                        KeepOnBtn()
                    }
                    if (prefs.handover && Handover.oldInstalled(ctx)) {
                        Spacer(Modifier.height(10.dp))
                        Btn("Alte App „Licht & Rollos“ entfernen", icon = Icons.Rounded.Delete) { Handover.removeOld(ctx) }
                    }
                }
                Spacer(Modifier.height(22.dp))
            }
            Field("Adresse der Cloud", url, { url = it }, KeyboardType.Uri, if (loggedIn) Modifier else Modifier.focusRequester(first))
            Field("Benutzer", user, { user = it })
            Field("Passwort", pw, { pw = it }, KeyboardType.Password, password = true)
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                Btn("Anmelden", primary = !loggedIn) {
                    if (busy) return@Btn
                    busy = true; msg = "Verbinde …"
                    scope.launch {
                        try {
                            val tok = Api(url, null).login(user.trim(), pw)
                            Api(url, tok).devices()                 // Probe
                            prefs.url = url.trim(); prefs.user = user.trim(); prefs.token = tok
                            msg = null
                            onDone()
                        } catch (e: Exception) {
                            msg = "Fehler: " + (e.message ?: e.javaClass.simpleName)
                        } finally {
                            busy = false
                        }
                    }
                }
            }
            msg?.let { Spacer(Modifier.height(12.dp)); Text(it, color = if (it.startsWith("Fehler") || it.contains("abgelaufen")) RED else DIM, fontSize = 16.sp) }
            Spacer(Modifier.height(22.dp))
            UpdateBox(prefs)
        }
        if (HOME_APP) AlertSettings(prefs, onBell)
    }
}

/** Version + Aktualisieren (pagurus.dakonet.de/release/tv/, ersatzweise GitHub-Release tv-…). */
@Composable
fun UpdateBox(prefs: Prefs) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val scope = rememberCoroutineScope()
    val u = Updater.available
    Text("Version ${BuildConfig.VERSION_NAME} Beta" + (u?.let { " · neu: ${it.version}" } ?: ""), color = if (u != null) LAMP else DIM, fontSize = 14.sp)
    Spacer(Modifier.height(8.dp))
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        if (u != null) Btn("Jetzt aktualisieren", primary = true, icon = Icons.Rounded.SystemUpdate) {
            if (!Updater.busy) scope.launch { Updater.install(ctx, u) }
        }
        Btn("Nach Update suchen", icon = Icons.Rounded.Refresh) { if (!Updater.busy) scope.launch { Updater.check(prefs, manual = true) } }
    }
    Updater.status?.let { Spacer(Modifier.height(8.dp)); Text(it, color = if (it.startsWith("Fehler")) RED else DIM, fontSize = 14.sp) }
}


/** Rechte Spalte von RiffControl: Kamera, Einblendungen, Klingel. */
@Composable
fun AlertSettings(prefs: Prefs, onBell: (() -> Unit)?) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    var camIdx by remember { mutableStateOf(0) }
    var name by remember(camIdx) { mutableStateOf(prefs.cam(camIdx).name) }
    var host by remember(camIdx) { mutableStateOf(prefs.cam(camIdx).host) }
    var cu by remember(camIdx) { mutableStateOf(prefs.cam(camIdx).user) }
    var cp by remember(camIdx) { mutableStateOf(prefs.cam(camIdx).pass) }
    var notify by remember { mutableStateOf(prefs.notify) }
    var door by remember { mutableStateOf(prefs.doorOpen) }
    var msg by remember { mutableStateOf<String?>(null) }
    val overlayOk = android.os.Build.VERSION.SDK_INT < 23 || android.provider.Settings.canDrawOverlays(ctx)
    val save = { prefs.setCam(camIdx, Cam(name.trim().ifEmpty { "Kamera ${camIdx + 1}" }, host.trim(), cu.trim(), cp)) }
    Column(Modifier.width(520.dp).fillMaxHeight().verticalScroll(rememberScrollState())) {
        Text("Kameras & Meldungen", fontSize = 28.sp, fontWeight = FontWeight.Bold, color = TXT)
        Spacer(Modifier.height(12.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            (0..1).forEach { i ->
                val label = prefs.cam(i).name.ifEmpty { "Kamera ${i + 1}" } + if (i == 0) " 🔔" else ""
                if (i == camIdx) Button(onClick = {}) { Text(label) } else OutlinedButton(onClick = { camIdx = i; msg = null }) { Text(label) }
            }
        }
        Text("Kamera 1 erscheint beim Klingeln.", color = DIM, fontSize = 13.sp)
        Spacer(Modifier.height(10.dp))
        Field("Name", name, { name = it })
        Field("IP der Reolink (oder volle Bild-Adresse)", host, { host = it }, KeyboardType.Uri)
        Field("Benutzer", cu, { cu = it })
        Field("Passwort", cp, { cp = it }, KeyboardType.Password, password = true)
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Button(onClick = { save(); msg = "${name.ifEmpty { "Kamera" }} gespeichert" }) { Text("Speichern") }
            OutlinedButton(onClick = {
                save()
                AlertService.start(ctx, AlertService.ACTION_TEST_BELL)
                msg = if (overlayOk) "Test: Klingel wird eingeblendet" else "Test läuft – Einblenden über anderen Apps ist nicht erlaubt"
            }) { Text("Klingel testen") }
        }
        Spacer(Modifier.height(16.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedButton(onClick = {
                notify = !notify; prefs.notify = notify
                if (notify) AlertService.start(ctx) else AlertService.stop(ctx)
            }) { Text("Meldungen einblenden: " + if (notify) "an" else "aus") }
            if (onBell != null) OutlinedButton(onClick = onBell) { Text("Klingel einrichten …") }
        }
        Spacer(Modifier.height(10.dp))
        OutlinedButton(onClick = { door = !door; prefs.doorOpen = door }) { Text("Tür öffnen beim Klingeln: " + if (door) "an" else "aus") }
        Spacer(Modifier.height(10.dp))
        Text(
            if (overlayOk) "Einblenden über anderen Apps: erlaubt"
            else "Einblenden über anderen Apps: nicht erlaubt – Meldungen erscheinen nur in dieser App.\n" +
                "Freigeben: adb shell appops set de.pagurus.tv SYSTEM_ALERT_WINDOW allow",
            color = if (overlayOk) DIM else YELLOW, fontSize = 13.sp,
        )
        msg?.let { Spacer(Modifier.height(10.dp)); Text(it, color = DIM, fontSize = 15.sp) }
    }
}

@Composable
fun Field(
    label: String, value: String, onChange: (String) -> Unit,
    type: KeyboardType = KeyboardType.Text, modifier: Modifier = Modifier, password: Boolean = false,
) {
    Text(label, color = DIM, fontSize = 14.sp)
    TvInput(value, onChange, modifier.fillMaxWidth().padding(top = 4.dp, bottom = 14.dp), type, password)
}

/**
 * Eingabefeld fuer die Fernbedienung: Die Pfeiltasten springen einfach darueber, erst OK oeffnet Tastatur und Eingabe.
 * (Ein blankes BasicTextField oeffnet die Tastatur schon beim Darueberspringen und haelt die Pfeiltasten fest.)
 * Hoch/Runter, „Weiter“ und Zurueck verlassen die Eingabe wieder. onAction: Taste unten rechts auf der Tastatur.
 */
@Composable
fun TvInput(
    value: String, onChange: (String) -> Unit, modifier: Modifier = Modifier, type: KeyboardType = KeyboardType.Text,
    password: Boolean = false, startEditing: Boolean = false, action: ImeAction = ImeAction.Next, onAction: (() -> Unit)? = null,
) {
    var editing by remember { mutableStateOf(startEditing) }
    var typing by remember { mutableStateOf(false) }                            // Textfeld hat den Fokus wirklich
    val box = remember { FocusRequester() }
    val text = remember { FocusRequester() }
    val fm = androidx.compose.ui.platform.LocalFocusManager.current
    val kb = androidx.compose.ui.platform.LocalSoftwareKeyboardController.current
    fun leave(dir: androidx.compose.ui.focus.FocusDirection? = null) {
        kb?.hide()
        runCatching { box.requestFocus() }                                      // erst auf den Rahmen, von dort weiter
        editing = false
        if (dir != null) fm.moveFocus(dir)
    }
    LaunchedEffect(editing) {
        if (editing) { delay(60); runCatching { text.requestFocus() }; kb?.show() }
    }
    BackHandler(enabled = editing) { leave() }
    Surface(
        onClick = { editing = true },
        modifier = modifier.focusRequester(box),
        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(10.dp)),
        colors = ClickableSurfaceDefaults.colors(containerColor = CARD, focusedContainerColor = CARD_F, contentColor = TXT, focusedContentColor = TXT),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1f),
        border = ClickableSurfaceDefaults.border(
            border = Border(BorderStroke(2.dp, if (typing) GREEN else CARD_F), shape = RoundedCornerShape(10.dp)),
            focusedBorder = Border(BorderStroke(2.dp, if (typing) GREEN else ACCENT), shape = RoundedCornerShape(10.dp))),
    ) {
        BasicTextField(
            value = value, onValueChange = onChange, singleLine = true,
            textStyle = TextStyle(color = TXT, fontSize = 20.sp),
            cursorBrush = SolidColor(GREEN),
            keyboardOptions = KeyboardOptions(keyboardType = type, imeAction = action),
            keyboardActions = androidx.compose.foundation.text.KeyboardActions(onAny = {
                if (onAction != null) { leave(); onAction() } else leave(androidx.compose.ui.focus.FocusDirection.Down)
            }),
            visualTransformation = if (password) PasswordVisualTransformation() else VisualTransformation.None,
            modifier = Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 12.dp)
                .focusRequester(text)
                .focusProperties { canFocus = editing }
                .onFocusChanged {
                    if (typing && !it.isFocused) editing = false
                    typing = it.isFocused
                }
                .onPreviewKeyEvent { e ->
                    val n = e.nativeKeyEvent
                    val dir = when (n.keyCode) {
                        android.view.KeyEvent.KEYCODE_DPAD_UP -> androidx.compose.ui.focus.FocusDirection.Up
                        android.view.KeyEvent.KEYCODE_DPAD_DOWN -> androidx.compose.ui.focus.FocusDirection.Down
                        else -> null
                    }
                    if (dir != null && n.action == android.view.KeyEvent.ACTION_DOWN) leave(dir)
                    dir != null
                },
        )
    }
}
