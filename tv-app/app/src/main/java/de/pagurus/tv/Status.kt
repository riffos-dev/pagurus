package de.pagurus.tv

import android.graphics.Bitmap
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.tv.material3.*
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

private val PV_NAME = Regex("\\bpv\\b|solar|balkonkraftwerk|wechselrichter|inverter|photovoltaik", RegexOption.IGNORE_CASE)
private val OUT_NAME = Regex("außen|aussen|garten|terrasse|balkon|draußen|outdoor|wetter", RegexOption.IGNORE_CASE)

fun isPv(d: Device) = PV_NAME.containsMatchIn(d.name) || PV_NAME.containsMatchIn(d.room)
fun isOutdoor(d: Device) = OUT_NAME.containsMatchIn(d.name) || OUT_NAME.containsMatchIn(d.room)

private fun w(v: Double) = if (abs(v) >= 1000) String.format(Locale.GERMANY, "%.2f kW", v / 1000) else "${v.roundToInt()} W"
private fun kwh(wh: Double) = if (wh >= 1000) String.format(Locale.GERMANY, "%.1f kWh", wh / 1000) else "${wh.roundToInt()} Wh"
private fun todayOf(d: Device) =
    if (d.channels.isNotEmpty()) (listOf(d) + d.channels).sumOf { it.todayWh } else d.meter?.optDouble("today_wh") ?: d.todayWh

private class Tile(val label: String, val value: String, val sub: String, val color: Color)

// ======================= Uebersicht =======================
@Composable
fun Overview(list: List<Device>) {
    val top = list.filter { !it.hiddenInList }
    val all = flat(list)
    val pv = top.filter { isPv(it) && it.power != null }
    val cons = top.filter { !isPv(it) && (it.hasPower || it.meter != null || it.channels.any { c -> c.hasPower }) }
    val temps = top.filter { it.temperature != null }
    val outT = temps.filter { isOutdoor(it) }
    val inT = temps.filter { !isOutdoor(it) }
    val outdoorClimate = top.mapNotNull { if (it.isClimate) it.num(it.status, "outdoor_C") else null }
    val hum = top.filter { it.humidity != null && !isOutdoor(it) }
    val lightsOn = all.filter { !it.isCover && defaultPick(it) && it.on == true }
    val open = all.filter { it.contactOpen }
    val offline = top.filter { !it.online && !it.isSensor }

    val tiles = buildList {
        val now = cons.sumOf { it.power ?: 0.0 }
        add(Tile("Strom jetzt", w(now), "${cons.size} Messstellen", if (now > 3000) RED else if (now > 1000) YELLOW else GREEN))
        add(Tile("Strom heute", kwh(cons.sumOf { todayOf(it) }), cons.maxByOrNull { it.power ?: 0.0 }?.takeIf { (it.power ?: 0.0) > 5 }
            ?.let { "größter: ${it.name} ${w(it.power!!)}" } ?: "", BLUE))
        if (pv.isNotEmpty()) {
            val p = pv.sumOf { abs(it.power ?: 0.0) }
            add(Tile("PV jetzt", w(p), pv.joinToString(", ") { it.name }, if (p > 50) YELLOW else DIM))
            add(Tile("PV heute", kwh(pv.sumOf { todayOf(it) }), if (now > 0) "Eigenanteil jetzt ${(minOf(p, now) / now * 100).roundToInt()} %" else "", YELLOW))
        }
        val outV = outT.mapNotNull { it.temperature }.ifEmpty { outdoorClimate }
        if (outV.isNotEmpty()) add(Tile("Außen", t1(outV.average()) + " °C",
            outT.firstOrNull()?.humidity?.let { "${it.roundToInt()} % Luftfeuchte" } ?: "", BLUE))
        if (inT.isNotEmpty()) {
            val v = inT.mapNotNull { it.temperature }
            val lo = inT.minByOrNull { it.temperature!! }!!
            val hi = inT.maxByOrNull { it.temperature!! }!!
            add(Tile("Innen Ø", t1(v.average()) + " °C", "${lo.room.ifEmpty { lo.name }} ${t1(lo.temperature!!)} · ${hi.room.ifEmpty { hi.name }} ${t1(hi.temperature!!)}", GREEN))
        }
        if (hum.isNotEmpty()) {
            val v = hum.mapNotNull { it.humidity }
            val hi = hum.maxByOrNull { it.humidity!! }!!
            add(Tile("Luftfeuchte Ø", "${v.average().roundToInt()} %", "höchste: ${hi.room.ifEmpty { hi.name }} ${hi.humidity!!.roundToInt()} %",
                if (v.max() > 65) YELLOW else BLUE))
        }
        add(Tile("Lichter an", "${lightsOn.size}", lightsOn.joinToString(", ") { it.name }.ifEmpty { "alle aus" }, if (lightsOn.isEmpty()) DIM else YELLOW))
        add(Tile("Fenster/Türen offen", "${open.size}", open.joinToString(", ") { it.name }.ifEmpty { "alle zu" }, if (open.isEmpty()) GREEN else RED))
        if (offline.isNotEmpty()) add(Tile("Offline", "${offline.size}", offline.joinToString(", ") { it.name }, RED))
    }

    LazyVerticalGrid(
        columns = GridCells.Adaptive(270.dp),
        horizontalArrangement = Arrangement.spacedBy(14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
        contentPadding = PaddingValues(bottom = 32.dp, top = 4.dp),
    ) {
        items(tiles, key = { it.label }) { t ->
            Card(
                onClick = {},
                modifier = Modifier.fillMaxWidth().height(170.dp),
                shape = CardDefaults.shape(RoundedCornerShape(14.dp)),
                colors = CardDefaults.colors(containerColor = CARD, focusedContainerColor = CARD_F),
                scale = CardDefaults.scale(focusedScale = 1.04f),
            ) {
                Column(Modifier.fillMaxSize().padding(16.dp)) {
                    Text(t.label, fontSize = 16.sp, color = DIM, maxLines = 1)
                    Spacer(Modifier.weight(1f))
                    Text(t.value, fontSize = 46.sp, fontWeight = FontWeight.Bold, color = t.color, maxLines = 1)
                    Spacer(Modifier.weight(1f))
                    Text(t.sub, fontSize = 13.sp, color = DIM, maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
}

// ======================= Kamera =======================
/** Live-Bild (Schnappschuss je Sekunde). Modus: Kamera-Index, -1 = abwechselnd (alle 10 s), -2 = beide nebeneinander. */
@Composable
fun CameraScreen(prefs: Prefs, bell: Boolean, onClose: () -> Unit) {
    var all by remember { mutableStateOf(prefs.cams.filter { it.ok }) }
    LaunchedEffect(Unit) { all = Camera.all(prefs).ifEmpty { all } }
    val cams = all.withIndex().toList()
    var mode by remember { mutableStateOf(if (bell) 0 else prefs.camMode) }
    if (mode >= cams.size) mode = 0
    var rot by remember { mutableStateOf(0) }
    LaunchedEffect(mode) { if (mode == -1) while (true) { delay(10_000); rot++ } }
    LaunchedEffect(Unit) { delay(if (bell) 90_000L else 10 * 60_000L); onClose() }
    val showing = when (mode) {
        -2 -> cams.map { it.index }
        -1 -> if (cams.isEmpty()) emptyList() else listOf(cams[rot % cams.size].index)
        else -> listOf(mode)
    }
    Box(Modifier.fillMaxSize().background(Color.Black)) {
        Row(Modifier.fillMaxSize(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            showing.forEach { i -> cams.getOrNull(i)?.value?.let { c -> key(c.key) { CamView(c, Modifier.weight(1f).fillMaxHeight()) } } }
        }
        if (cams.isEmpty()) Text("Keine Kamera eingestellt – ⚙ → Kameras", fontSize = 22.sp, color = DIM, modifier = Modifier.align(Alignment.Center))
        Row(Modifier.align(Alignment.TopEnd).padding(20.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val btn: @Composable (Int, String) -> Unit = { m, label ->
                if (m == mode) Button(onClick = {}) { Text(label) }
                else OutlinedButton(onClick = { mode = m; prefs.camMode = m; rot = 0 }) { Text(label) }
            }
            cams.forEach { btn(it.index, it.value.name) }
            if (cams.size > 1) { btn(-1, "Abwechselnd"); btn(-2, "Beide") }
            OutlinedButton(onClick = onClose) { Text("Schließen") }
        }
        if (bell) DoorButtons(prefs, Modifier.align(Alignment.BottomEnd).padding(20.dp))
    }
}

/** „Tuer oeffnen“ in der App selbst (falls die Einblendung ueber anderen Apps nicht erlaubt ist). */
@Composable
private fun DoorButtons(prefs: Prefs, modifier: Modifier) {
    var locks by remember { mutableStateOf<List<Device>>(emptyList()) }
    var armed by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var msg by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val first = remember { FocusRequester() }
    LaunchedEffect(Unit) {
        locks = Door.locks(prefs)
        delay(150)
        if (locks.isNotEmpty()) runCatching { first.requestFocus() }
    }
    LaunchedEffect(armed) { if (armed != null) { delay(Door.ARM_MS); armed = null } }
    Column(modifier, horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        msg?.let { Text(it, fontSize = 18.sp, color = TXT, modifier = Modifier.background(Color(0xAA000000), RoundedCornerShape(8.dp)).padding(horizontal = 12.dp, vertical = 6.dp)) }
        locks.forEachIndexed { i, l ->
            Button(modifier = if (i == 0) Modifier.focusRequester(first) else Modifier, onClick = {
                if (busy) return@Button
                if (armed != l.id) { armed = l.id; return@Button }
                armed = null; busy = true; msg = "Öffnen wird gesendet …"
                scope.launch { msg = Door.open(prefs, l); busy = false }
            }) { Text(if (armed == l.id) Door.CONFIRM else Door.label(l, locks.size)) }
        }
    }
}

@Composable
private fun CamView(cam: Cam, modifier: Modifier) {
    var bmp by remember { mutableStateOf<Bitmap?>(null) }
    var msg by remember { mutableStateOf("wird geladen …") }
    LaunchedEffect(cam.key) {
        while (true) {
            try {
                bmp = Camera.snapshot(cam)
                msg = ""
            } catch (e: Exception) {
                msg = e.message ?: "nicht erreichbar"
            }
            delay(1000)
        }
    }
    Box(modifier) {
        bmp?.let { Image(it.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Fit) }
        Row(Modifier.align(Alignment.BottomStart).padding(20.dp).background(Color(0xAA000000), RoundedCornerShape(8.dp))
            .padding(horizontal = 12.dp, vertical = 6.dp)) {
            Text(cam.name, fontSize = 20.sp, color = TXT, fontWeight = FontWeight.Bold)
            if (msg.isNotEmpty()) { Spacer(Modifier.width(12.dp)); Text(msg, fontSize = 15.sp, color = YELLOW) }
        }
    }
}

// ======================= Klingel einrichten =======================
private const val BELL_RULE = "TV-Klingel"
private const val BELL_HOOK = "TV-Klingel (URL)"

/**
 * Legt in der Cloud die Regeln an, die beim Klingeln eine Meldung „Es klingelt“ erzeugen:
 * Taste am Shelly-Eingang (Ereignis single_push) und zusaetzlich eine URL fuer Geraete ausserhalb der Cloud.
 */
@Composable
fun BellScreen(prefs: Prefs, devices: List<Device>, onDone: () -> Unit) {
    val cands = devices.filter { !it.hiddenInList }
        .sortedWith(compareBy<Device> { !it.name.contains("klingel", true) }.thenBy { it.room.lowercase() }.thenBy { it.name.lowercase() })
    var sel by remember { mutableStateOf(prefs.bellDev.ifEmpty { cands.firstOrNull { it.name.contains("klingel", true) }?.id ?: "" }) }
    var input by remember { mutableStateOf(0) }
    var msg by remember { mutableStateOf<String?>(null) }
    var hook by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) {
        runCatching {
            val r = Api(prefs.url, prefs.token).rules()
            hook = r.firstOrNull { it.optString("name") == BELL_HOOK }?.optString("hook_url")
            r.firstOrNull { it.optString("name") == BELL_RULE }?.optJSONObject("trig")?.let { t ->
                if (t.optString("dev").isNotEmpty()) sel = t.optString("dev")
                t.optString("comp").removePrefix("input:").toIntOrNull()?.let { input = it }
            }
        }
    }

    Column(Modifier.fillMaxSize().padding(horizontal = 48.dp, vertical = 24.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Klingel einrichten", fontSize = 28.sp, fontWeight = FontWeight.Bold, color = TXT)
            Spacer(Modifier.weight(1f))
            Text("Eingang:", color = DIM, fontSize = 16.sp)
            Spacer(Modifier.width(8.dp))
            (0..3).forEach { n ->
                val on = n == input
                if (on) Button(onClick = {}) { Text("${n + 1}") } else OutlinedButton(onClick = { input = n }) { Text("${n + 1}") }
                Spacer(Modifier.width(6.dp))
            }
            Spacer(Modifier.width(18.dp))
            Button(enabled = sel.isNotEmpty(), onClick = {
                msg = "Speichere …"
                scope.launch {
                    try {
                        val api = Api(prefs.url, prefs.token)
                        val rules = api.rules()
                        val act = JSONArray().put(JSONObject().put("type", "notify").put("title", "Klingel").put("text", "$BELL_MARK an der Tür"))
                        val trig = JSONObject().put("type", "event").put("dev", sel).put("comp", "input:$input").put("event", "single_push")
                        api.saveRule(rules.firstOrNull { it.optString("name") == BELL_RULE }?.optInt("id"), BELL_RULE, trig, act)
                        if (rules.none { it.optString("name") == BELL_HOOK }) api.saveRule(null, BELL_HOOK, JSONObject().put("type", "webhook"), act)
                        hook = api.rules().firstOrNull { it.optString("name") == BELL_HOOK }?.optString("hook_url")
                        prefs.bellDev = sel
                        msg = "Gespeichert. Klingeln an Eingang ${input + 1} blendet jetzt auf allen Fernsehern das Kamerabild ein."
                    } catch (e: Exception) {
                        msg = "Fehler: " + (e.message ?: e.javaClass.simpleName) + " (Regeln anlegen braucht die Rolle admin)"
                    }
                }
            }) { Text("Speichern") }
            Spacer(Modifier.width(12.dp))
            OutlinedButton(onClick = onDone) { Text("Zurück") }
        }
        Text("Gerät mit dem Klingeltaster wählen (Shelly-Eingang als Taster). " +
            (hook?.let { "Alternativ diese Adresse als Aktion am Shelly eintragen: $it" } ?: ""), color = DIM, fontSize = 14.sp)
        msg?.let { Text(it, color = if (it.startsWith("Fehler")) RED else GREEN, fontSize = 15.sp) }
        Spacer(Modifier.height(12.dp))
        LazyColumn(verticalArrangement = Arrangement.spacedBy(6.dp), contentPadding = PaddingValues(bottom = 32.dp)) {
            items(cands, key = { it.id }) { d ->
                val on = d.id == sel
                Surface(
                    onClick = { sel = d.id },
                    modifier = Modifier.fillMaxWidth(),
                    shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(10.dp)),
                    colors = ClickableSurfaceDefaults.colors(containerColor = CARD, focusedContainerColor = CARD_F,
                        contentColor = TXT, focusedContentColor = TXT),
                    scale = ClickableSurfaceDefaults.scale(focusedScale = 1.01f),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp)) {
                        Text(if (on) "◉" else "○", fontSize = 22.sp, color = if (on) YELLOW else DIM)
                        Spacer(Modifier.width(14.dp))
                        Text(d.room.ifEmpty { "Ohne Raum" }, fontSize = 15.sp, color = DIM, modifier = Modifier.width(200.dp), maxLines = 1)
                        Text(d.name, fontSize = 17.sp, color = TXT, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(d.model.ifEmpty { d.comp }, fontSize = 14.sp, color = DIM, maxLines = 1)
                    }
                }
            }
        }
    }
}
