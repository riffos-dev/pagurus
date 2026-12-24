package de.pagurus.tv

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.tv.material3.*
import kotlinx.coroutines.delay
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.roundToInt

/** Klimaanlagen wie im Bereich „Klima“ der Cloud: Ebenen, Karten, Details mit Verlauf und Zeitplan. */

internal val HEAT = Color(0xFFE8833A)

private val MODES = listOf("cool" to "Kühlen", "heat" to "Heizen", "dry" to "Entfeuchten", "fan" to "Lüften", "auto" to "Automatik")
private val EXTRAS = listOf("swing_v" to "Swing ↕", "swing_h" to "Swing ↔", "eco" to "Eco", "turbo" to "Turbo", "mute" to "Leise",
    "sleep" to "Nacht", "display" to "Anzeige")
/** Aeltere TCL-Firmware meldet nicht, was sie kann – dann gilt diese Liste (wie in der Cloud). */
private val EXTRAS_TCL = listOf("swing_v", "swing_h", "eco", "turbo", "mute", "display")
private val FANS_TCL = listOf("auto" to "Auto", "low" to "1", "low_mid" to "2", "mid" to "3", "mid_high" to "4", "high" to "5")
private val DAYS = listOf("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")

private fun JSONArray?.strings(): List<String>? = this?.let { a -> (0 until a.length()).map { a.optString(it) } }
private fun JSONArray?.objects(): List<JSONObject> = this?.let { a -> (0 until a.length()).mapNotNull { a.optJSONObject(it) } }.orEmpty()
private fun JSONObject.dbl(k: String): Double? = if (isNull(k)) null else optDouble(k).takeIf { !it.isNaN() }
private fun JSONObject.str(k: String): String = if (isNull(k)) "" else optString(k)

fun modeName(m: String) = MODES.firstOrNull { it.first == m }?.second ?: m.ifEmpty { "–" }
private fun modeIcon(m: String): ImageVector = when (m) {
    "cool" -> Icons.Rounded.AcUnit; "heat" -> Icons.Rounded.Whatshot; "dry" -> Icons.Rounded.WaterDrop
    "fan" -> Icons.Rounded.Air; else -> Icons.Rounded.Autorenew
}
private fun modeColor(m: String) = if (m == "heat") HEAT else BLUE

fun climateModes(s: JSONObject): List<Pair<String, String>> {
    val can = s.optJSONArray("modes").strings()
    return MODES.filter { can == null || it.first in can }
}

fun climateFans(s: JSONObject): List<Pair<String, String>> {
    val fans = s.optJSONArray("fans").strings() ?: return FANS_TCL
    var n = 0
    return fans.map { it to if (it == "auto") "Auto" else (++n).toString() }
}

/** Zusatzfunktionen als Umschalter; „Anzeige“ nur, wenn die Anlage ihren Zustand meldet. */
fun climateExtras(s: JSONObject): List<Pair<String, String>> {
    val can = s.optJSONArray("extras").strings() ?: EXTRAS_TCL
    return EXTRAS.filter { (k, _) -> k in can && (k != "display" || s.opt("display") is Boolean) }
}

/** Naechste Solltemperatur in den Schritten und Grenzen der Anlage. */
fun climateStep(s: JSONObject, dir: Int): Double {
    val st = s.dbl("step_C")?.takeIf { it > 0 } ?: 1.0
    val v = Math.round(((s.dbl("target_C") ?: 24.0) + dir * st) / st) * st
    return v.coerceIn(s.dbl("min_C") ?: 16.0, s.dbl("max_C") ?: 31.0)
}

/** 22 °C bzw. 22,5 °C */
fun deg(v: Double?): String = if (v == null) "–" else (if (v % 1.0 == 0.0) v.roundToInt().toString() else t1(v)) + " °C"

private fun kwh(wh: Double) = if (wh >= 1000) String.format(Locale.GERMANY, "%.2f kWh", wh / 1000) else "${wh.roundToInt()} Wh"

val Device.linkOk get() = !status.has("link") || status.optBoolean("link", true)
/** Pause durch die Cloud (Fenster offen): Grund oder null */
val Device.windowPause: String?
    get() = j.optJSONObject("winopen")?.takeIf { it.optBoolean("paused") }?.let { it.str("reason").ifEmpty { "Fenster offen" } }

/** „Heizen · 22 °C“, „Aus“, „Pausiert“ … */
fun climateState(d: Device): String {
    val s = d.status
    return when {
        !d.online -> "offline"
        !d.linkOk -> "Klimagerät antwortet nicht"
        d.windowPause != null -> "Pausiert"
        s.has("output") && !s.optBoolean("output") || s.optString("mode") == "off" -> "Aus"
        else -> modeName(s.optString("mode")) + (s.dbl("target_C")?.let { " · " + deg(it) } ?: "")
    }
}

fun daysText(mask: Int): String = when (mask and 127) {
    127 -> "täglich"; 31 -> "Mo–Fr"; 96 -> "Sa, So"
    else -> DAYS.filterIndexed { i, _ -> (mask shr i) and 1 == 1 }.joinToString(", ")
}

private fun schedAction(a: JSONObject, s: JSONObject): String = if (!a.optBoolean("on")) "Aus" else buildList {
    add(if (a.str("mode").isEmpty()) "Ein" else modeName(a.str("mode")))
    a.dbl("target_C")?.let { add(deg(it)) }
    a.str("fan").takeIf { it.isNotEmpty() }?.let { f -> add("Lüfter " + (climateFans(s).firstOrNull { it.first == f }?.second ?: f)) }
}.joinToString(" · ")

private fun sunText(t: String): String = when {
    t.startsWith("sunrise") -> "Sonnenaufgang " + t.removePrefix("sunrise")
    t.startsWith("sunset") -> "Sonnenuntergang " + t.removePrefix("sunset")
    else -> t
}.trim()

/** Holt Verlauf, Raumregelung und Ebenen, solange der Bereich offen ist. */
@Composable
private fun ClimatePoll(m: TvModel) {
    LaunchedEffect(m) { while (true) { m.loadClimates(); delay(15_000) } }
}

/**
 * Auswahl-Knopf. Anders als Btn(primary = …) bleibt es beim Umschalten derselbe Knopf –
 * sonst verliert die Fernbedienung den Fokus, sobald sich der Zustand aendert.
 */
@Composable
fun Choice(label: String, selected: Boolean, modifier: Modifier = Modifier, enabled: Boolean = true, icon: ImageVector? = null,
           color: Color = ACCENT, onClick: () -> Unit) {
    Surface(
        onClick = onClick, enabled = enabled, modifier = modifier.height(40.dp),
        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(20.dp)),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = if (selected) color.copy(alpha = 0.28f) else ICON_BG, contentColor = if (selected) TXT else ICON_FG,
            focusedContainerColor = TXT, focusedContentColor = BG, pressedContainerColor = TXT, pressedContentColor = BG,
            disabledContainerColor = ICON_BG.copy(alpha = 0.5f), disabledContentColor = DIM,
        ),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.05f),
        border = ClickableSurfaceDefaults.border(
            border = if (selected) Border(BorderStroke(1.5.dp, color)) else Border.None,
            focusedBorder = if (selected) Border(BorderStroke(2.5.dp, color)) else Border.None),
    ) {
        Row(Modifier.fillMaxHeight().padding(horizontal = if (label.isEmpty()) 11.dp else 15.dp), verticalAlignment = Alignment.CenterVertically) {
            if (icon != null) { Icon(icon, null, Modifier.size(18.dp)); if (label.isNotEmpty()) Spacer(Modifier.width(6.dp)) }
            if (label.isNotEmpty()) Text(label, fontSize = 15.sp, maxLines = 1)
        }
    }
}

// ======================= Reiter Klima =======================
@Composable
fun ClimateScreen(m: TvModel, list: List<Device>, canSwitch: Boolean, first: FocusRequester, openDetail: (Device) -> Unit) {
    ClimatePoll(m)
    val order = sortRooms(list.map { it.room }.toSet(), m.layout.rooms).withIndex().associate { it.value to it.index }
    val sorted = list.sortedWith(compareBy<Device>({ order[it.room] ?: 0 }, { it.name.lowercase() }))
    // Die Ebenen kommen erst nach den Karten – dann wieder nach oben, sonst bleiben sie ausserhalb des Bildes
    val grid = rememberLazyGridState()
    LaunchedEffect(m.zones.isNotEmpty()) { if (m.zones.isNotEmpty() && grid.firstVisibleItemIndex <= m.zones.size) grid.scrollToItem(0) }
    LazyVerticalGrid(
        state = grid,
        columns = GridCells.Fixed(2),
        horizontalArrangement = Arrangement.spacedBy(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
        contentPadding = PaddingValues(top = 4.dp, bottom = 48.dp, start = 6.dp, end = 6.dp),
    ) {
        if (!canSwitch) item(key = "hint", span = { GridItemSpan(maxLineSpan) }) {
            Text("Nur Anzeige – Schalten unter ⚙ → „Schalten mit OK“", fontSize = 14.sp, color = DIM)
        }
        items(m.zones, key = { "z:" + it.optString("name") }, span = { GridItemSpan(maxLineSpan) }) { ZoneCard(it, m, canSwitch) }
        items(sorted, key = { it.id }) { d ->
            ClimateCard(m.effective(d), m, canSwitch, if (d.id == sorted.first().id) Modifier.focusRequester(first) else Modifier) { openDetail(d) }
        }
    }
}

/** Ebene: gemeinsamer Wunsch mehrerer Anlagen (Raumregelung der Cloud). */
@Composable
private fun ZoneCard(z: JSONObject, m: TvModel, canSwitch: Boolean) {
    val name = z.optString("name")
    val wish = m.pendTarget["zone:$name"] ?: z.dbl("wish")
    val names = z.optJSONArray("members").strings().orEmpty().map { m.device(it)?.name ?: it }
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(CARD).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text("Ebene $name", fontSize = 17.sp, fontWeight = FontWeight.SemiBold, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text("Anlagen: " + names.joinToString(", "), fontSize = 13.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
            val sens = z.optJSONArray("sensors").objects()
            if (sens.isNotEmpty()) Text(sens.joinToString(" · ") {
                it.optString("label").substringBefore(" · ") + " " + (it.dbl("value")?.let { v -> t1(v) + " °C" } ?: "–") },
                fontSize = 12.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Spacer(Modifier.width(16.dp))
        (z.dbl("avg") ?: z.dbl("room"))?.let {
            Column(horizontalAlignment = Alignment.End) {
                Text("Raum", fontSize = 12.sp, color = DIM); Text(t1(it) + " °C", fontSize = 20.sp, color = TXT)
            }
            Spacer(Modifier.width(22.dp))
        }
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text("Wunsch", fontSize = 12.sp, color = DIM)
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (canSwitch) Choice("", false, icon = Icons.Rounded.Remove) { m.zoneStep(name, -1) }
                Text(deg(wish), fontSize = 24.sp, fontWeight = FontWeight.Bold, color = TXT, textAlign = TextAlign.Center, maxLines = 1,
                    modifier = Modifier.width(110.dp))
                if (canSwitch) Choice("", false, icon = Icons.Rounded.Add) { m.zoneStep(name, 1) }
            }
        }
    }
}

@Composable
private fun ClimateCard(d: Device, m: TvModel, canSwitch: Boolean, first: Modifier, open: () -> Unit) {
    // Nur Anzeige: die Karte selbst ist waehlbar (OK = Details), damit die Fernbedienung durch die Liste kommt
    if (!canSwitch || !d.online || !d.linkOk) Surface(
        onClick = open, modifier = first.fillMaxWidth(),
        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(16.dp)),
        colors = ClickableSurfaceDefaults.colors(containerColor = CARD, focusedContainerColor = CARD_F, contentColor = TXT, focusedContentColor = TXT),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.02f),
        border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(2.dp, ACCENT))),
    ) { Column(Modifier.padding(14.dp)) { CardHead(d, m) } }
    else Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(CARD).padding(14.dp)) {
        CardHead(d, m)
        Spacer(Modifier.height(10.dp))
        TargetRow(d, m, first) {
            Spacer(Modifier.weight(1f))
            Choice("Mehr", false, icon = Icons.Rounded.Tune, onClick = open)
        }
        Spacer(Modifier.height(10.dp))
        ModeRow(d, m, short = true)
    }
}

@Composable
private fun CardHead(d: Device, m: TvModel) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        val act = d.isActive(true)
        val col = activeColor(d)
        Box(Modifier.size(38.dp).clip(CircleShape).background(if (act) col.copy(alpha = 0.22f) else ICON_BG), contentAlignment = Alignment.Center) {
            Icon(devIcon(d, true), null, tint = if (act) col else ICON_FG, modifier = Modifier.size(22.dp))
        }
        Spacer(Modifier.width(10.dp))
        Column(Modifier.weight(1f)) {
            Text(d.name + if (d.locked) " 🔒" else "", fontSize = 17.sp, fontWeight = FontWeight.SemiBold, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(roomName(d.room), fontSize = 12.sp, color = DIM, maxLines = 1)
        }
        Spacer(Modifier.width(8.dp))
        Text(climateState(d) + if (d.id in m.busy) " …" else "", fontSize = 16.sp, fontWeight = FontWeight.Bold, maxLines = 1,
            color = if (!d.online || !d.linkOk) RED else if (d.windowPause != null) YELLOW else if (act) col else DIM)
    }
    Spacer(Modifier.height(6.dp))
    Text(climateValues(d, m), fontSize = 13.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
    ClimateHints(d, m)
}

private fun climateValues(d: Device, m: TvModel): String = buildList {
    val s = d.status
    (s.dbl("ext_temperature_C") ?: s.dbl("current_C"))?.let { add("Raum " + t1(it) + " °C") }
    s.dbl("ext_humidity")?.let { add("${it.roundToInt()} %") }
    s.dbl("outdoor_C")?.let { add("außen " + t1(it) + " °C") }
    d.meter?.takeIf { it.optBoolean("online") }?.dbl("apower")?.let { add(fmt(it, 0, "W")) }
    m.climates[d.id]?.optJSONObject("e_today")?.dbl("wh")?.let { add("heute " + kwh(it)) }
}.joinToString(" · ").ifEmpty { "–" }

/** Fenster-Pause und Raumregelung. */
@Composable
private fun ClimateHints(d: Device, m: TvModel) {
    d.windowPause?.let { Text("Pause: $it", fontSize = 13.sp, color = YELLOW, maxLines = 1, overflow = TextOverflow.Ellipsis) }
    m.climates[d.id]?.optJSONObject("rc")?.let { rc ->
        val zone = rc.str("zone"); val info = rc.str("info")
        Text((if (zone.isEmpty()) "Raumregelung" else "Ebene $zone") + ": Raum " + (rc.dbl("room")?.let { t1(it) + " °C" } ?: "?") +
            " → Gerät " + deg(rc.dbl("dev_tgt")) + if (info.isEmpty()) "" else " · $info",
            fontSize = 13.sp, color = if (info.isEmpty()) DIM else YELLOW, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** Ein/Aus und Solltemperatur. „Gesperrt“ sperrt bei Klimaanlagen nur Ein/Aus (wie in der Cloud). */
@Composable
private fun TargetRow(d: Device, m: TvModel, first: Modifier = Modifier, extra: @Composable RowScope.() -> Unit = {}) {
    val on = d.status.optBoolean("output")
    Row(verticalAlignment = Alignment.CenterVertically) {
        Choice(if (on) "An" else "Aus", on, if (d.locked) Modifier else first, enabled = !d.locked, icon = Icons.Rounded.PowerSettingsNew,
            color = activeColor(d)) { m.climateSet(d, "on", !on) }
        Spacer(Modifier.width(14.dp))
        Choice("", false, if (d.locked) first else Modifier, icon = Icons.Rounded.Remove) { m.climateStep(d, -1) }
        Text(deg(d.status.dbl("target_C")), fontSize = 24.sp, fontWeight = FontWeight.Bold, color = TXT, textAlign = TextAlign.Center, maxLines = 1,
            modifier = Modifier.width(104.dp))
        Choice("", false, icon = Icons.Rounded.Add) { m.climateStep(d, 1) }
        extra()
    }
}

/** Betriebsart; short = nur Symbole, die gewaehlte mit Text (Karte). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ModeRow(d: Device, m: TvModel, short: Boolean) {
    val cur = d.status.optString("mode")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        climateModes(d.status).forEach { (k, label) ->
            Choice(if (short && k != cur) "" else label, k == cur, icon = modeIcon(k), color = modeColor(k)) { if (k != cur) m.climateSet(d, "mode", k) }
        }
    }
}

// ======================= Details (Fenster) =======================
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ClimateControls(d: Device, m: TvModel, can: Boolean, first: Modifier) {
    ClimatePoll(m)
    val s = d.status
    ClimateHints(d, m)
    if (can) {
        Spacer(Modifier.height(8.dp))
        TargetRow(d, m, first)
        Label("Betriebsart")
        ModeRow(d, m, short = false)
        Label("Lüfter")
        val fan = s.optString("fan")
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            climateFans(s).forEach { (k, l) -> Choice(l, k == fan) { if (k != fan) m.climateSet(d, "fan", k) } }
        }
        val toggles = climateExtras(s)
        val displayKey = s.opt("display") !is Boolean && "display" in s.optJSONArray("extras").strings().orEmpty()
        if (toggles.isNotEmpty() || displayKey) {
            Label("Zusatzfunktionen")
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                toggles.forEach { (k, l) -> val v = s.optBoolean(k); Choice(l, v) { m.climateSet(d, k, !v) } }
                if (displayKey) Choice("Anzeige am Gerät", false) { m.climateSet(d, "display_toggle", true) }
            }
        }
    }
    val c = m.climates[d.id] ?: return
    Label("Letzte 24 Stunden")
    ScrollStop {
        ClimateChart(c.optJSONArray("series"))
        val t = c.optJSONObject("today")
        Text(buildList {
            t?.dbl("on_m")?.let { add("heute an " + String.format(Locale.GERMANY, "%.1f h", it)) }
            c.optJSONObject("e_today")?.let { e -> add("heute " + kwh(e.optDouble("wh", 0.0)) + String.format(Locale.GERMANY, " (%.2f €)", e.optDouble("cost", 0.0))) }
            c.optJSONObject("e_30")?.let { e -> add("30 Tage " + kwh(e.optDouble("wh", 0.0)) + String.format(Locale.GERMANY, " (%.2f €)", e.optDouble("cost", 0.0))) }
        }.joinToString(" · "), fontSize = 13.sp, color = DIM)
    }
    Label("Zeitplan")
    val sched = c.optJSONArray("sched").objects()
    if (sched.isEmpty()) Text("Kein Zeitplan – anlegen in der Cloud unter Klima.", fontSize = 13.sp, color = DIM)
    sched.forEach { x ->
        val en = x.optBoolean("enabled")
        val time = x.str("time"); val today = x.str("today")
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 3.dp)) {
            Text(today.ifEmpty { sunText(time) }, fontSize = 17.sp, fontWeight = FontWeight.Bold, color = if (en) TXT else DIM, modifier = Modifier.widthIn(min = 64.dp).padding(end = 12.dp))
            Column(Modifier.weight(1f)) {
                Text(schedAction(x.optJSONObject("action") ?: JSONObject(), s), fontSize = 15.sp, color = if (en) TXT else DIM, maxLines = 1)
                Text(daysText(x.optInt("days")) + if (time.startsWith("sun") && today.isNotEmpty()) " · " + sunText(time) else "",
                    fontSize = 12.sp, color = DIM, maxLines = 1)
            }
            if (can) Choice(if (en) "aktiv" else "aus", en, color = GREEN) { m.climateSched(d, x, !en) }
            else Text(if (en) "aktiv" else "aus", fontSize = 14.sp, color = if (en) GREEN else DIM)
        }
    }
}

@Composable
private fun Label(t: String) {
    Text(t, fontSize = 14.sp, color = DIM, modifier = Modifier.padding(top = 14.dp, bottom = 6.dp))
}

/** Haltepunkt fuer das Steuerkreuz: Bereiche ohne Knopf lassen sich so ins Bild holen. */
@Composable
private fun ScrollStop(content: @Composable ColumnScope.() -> Unit) {
    var f by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().onFocusChanged { f = it.isFocused }.border(2.dp, if (f) ACCENT else Color.Transparent, RoundedCornerShape(10.dp))
        .focusable().padding(6.dp), content = content)
}

/** Verlauf wie in der Cloud: Raum, Soll, Ausblasluft; Balken unten = Heizen/Kuehlen. */
@Composable
private fun ClimateChart(series: JSONArray?) {
    val rows = series?.let { a -> (0 until a.length()).mapNotNull { a.optJSONArray(it) } }.orEmpty()
    fun v(r: JSONArray, i: Int) = if (r.isNull(i)) null else r.optDouble(i).takeIf { !it.isNaN() }
    val temps = rows.flatMap { r -> listOfNotNull(v(r, 1), v(r, 2), v(r, 3)) }
    if (temps.isEmpty()) { Text("Noch keine Aufzeichnung.", fontSize = 13.sp, color = DIM); return }
    var lo = floor(temps.min() - 1); var hi = ceil(temps.max() + 1)
    if (hi - lo < 6) { hi += 3; lo -= 3 }
    val t1 = System.currentTimeMillis() / 1000.0; val t0 = t1 - 86400
    Row(Modifier.fillMaxWidth().height(120.dp)) {
        Column(Modifier.fillMaxHeight().width(34.dp), verticalArrangement = Arrangement.SpaceBetween) {
            Text("${hi.roundToInt()}°", fontSize = 11.sp, color = DIM); Text("${lo.roundToInt()}°", fontSize = 11.sp, color = DIM, modifier = Modifier.padding(bottom = 8.dp))
        }
        Canvas(Modifier.weight(1f).fillMaxHeight()) {
            val bot = size.height - 12.dp.toPx()
            fun x(t: Double) = ((t - t0) / 86400 * size.width).toFloat()
            fun y(c: Double) = (bot * (1 - (c - lo) / (hi - lo))).toFloat()
            var g = ceil(lo / 5) * 5
            while (g <= hi) { drawLine(Color(0xFF2A333C), Offset(0f, y(g)), Offset(size.width, y(g))); g += 5 }
            fun line(i: Int, col: Color, dash: Boolean = false) {
                val p = Path(); var prev: Double? = null
                rows.forEach { r ->
                    val c = v(r, i); val t = r.optDouble(0)
                    if (c == null) { prev = null; return@forEach }
                    val pr = prev
                    if (pr == null || t - pr > 900) p.moveTo(x(t), y(c)) else p.lineTo(x(t), y(c))
                    prev = t
                }
                drawPath(p, col, style = Stroke(1.6.dp.toPx(), pathEffect = if (dash) PathEffect.dashPathEffect(floatArrayOf(10f, 8f)) else null))
            }
            line(3, HEAT.copy(alpha = 0.7f)); line(2, DIM, dash = true); line(1, TXT)
            val bw = size.width / 288 + 0.6f
            rows.forEach { r ->
                if (r.optInt(4) == 1) drawRect(when (r.optString(6)) { "heat" -> HEAT; "cool" -> BLUE; else -> DIM },
                    Offset(x(r.optDouble(0)), bot + 4.dp.toPx()), Size(bw, (if (r.optInt(5) == 1) 7.dp else 4.dp).toPx()))
            }
        }
    }
    Row(Modifier.padding(start = 34.dp).fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        listOf("−24 h", "−18 h", "−12 h", "−6 h", "jetzt").forEach { Text(it, fontSize = 11.sp, color = DIM) }
    }
    Text("weiß Raum · gestrichelt Soll" + (if (rows.any { v(it, 3) != null }) " · orange Ausblasluft" else "") + " · Balken unten: orange Heizen, blau Kühlen", fontSize = 11.sp, color = DIM)
}
