package de.pagurus.tv

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.tv.material3.*
import kotlinx.coroutines.launch
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.roundToInt

// ======================= Kopfzeile mit Kennzahlen =======================
/** Eine Zeile mit dem Wichtigsten: Strom, Lichter an, offene Fenster, Temperatur außen, offline. */
@Composable
fun StatsLine(m: TvModel) {
    val all = m.devices ?: return
    val top = all.filter { !it.hiddenInList }
    val em = all.filter { it.comp.startsWith("em") && it.online }
    val src = em.ifEmpty { top.filter { !isPv(it) } }
    val pw = src.sumOf { it.power ?: 0.0 }
    val lights = flat(all).filter { !it.isCover && !it.isPush && defaultPick(it) && m.isOn(it) && it.online }
    val open = flat(all).filter { it.contactOpen }
    val out = top.filter { it.temperature != null && isOutdoor(it) }.mapNotNull { it.temperature }
        .ifEmpty { top.mapNotNull { if (it.isClimate) it.num(it.status, "outdoor_C") else null } }
    val off = top.count { !it.online && !it.isSensor && !it.isLock && !it.isSmoke }
    val smoke = top.filter { it.isSmoke && it.status.optBoolean("alarm") }
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
        if (smoke.isNotEmpty()) Pill(Icons.Rounded.LocalFireDepartment, "RAUCHALARM: " + smoke.joinToString { it.name }, RED)
        if (pw > 0 || em.isNotEmpty()) Pill(Icons.Rounded.Bolt, (if (em.isNotEmpty()) "Haus " else "") + w(pw))
        Pill(Icons.Rounded.Lightbulb, if (lights.isEmpty()) "alle Lichter aus" else "${lights.size} Lichter an", if (lights.isEmpty()) DIM else LAMP)
        Pill(Icons.Rounded.SensorDoor, if (open.isEmpty()) "alle Fenster zu" else "${open.size} offen: " + open.joinToString(", ") { it.name },
            if (open.isEmpty()) DIM else YELLOW)
        if (out.isNotEmpty()) Pill(Icons.Rounded.Thermostat, "außen " + t1(out.average()) + " °C", BLUE)
        if (off > 0) Pill(Icons.Rounded.CloudOff, "$off offline", WARN)
    }
}

@Composable
fun Pill(icon: androidx.compose.ui.graphics.vector.ImageVector, text: String, color: Color = DIM) {
    Row(Modifier.clip(RoundedCornerShape(16.dp)).background(CARD).padding(horizontal = 12.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, Modifier.size(16.dp), tint = color)
        Spacer(Modifier.width(6.dp))
        Text(text, fontSize = 14.sp, color = if (color == DIM) TXT else color, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.widthIn(max = 360.dp))
    }
}

private fun w(v: Double) = if (abs(v) >= 1000) String.format(java.util.Locale.GERMANY, "%.2f kW", v / 1000) else "${v.roundToInt()} W"

@Composable
fun Empty(text: String, sub: String = "", action: String? = null, first: FocusRequester? = null, onAction: () -> Unit = {}) {
    Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Text(text, color = TXT, fontSize = 22.sp)
        if (sub.isNotEmpty()) { Spacer(Modifier.height(6.dp)); Text(sub, color = DIM, fontSize = 15.sp) }
        if (action != null) {
            Spacer(Modifier.height(16.dp))
            Btn(action, if (first != null) Modifier.focusRequester(first) else Modifier, primary = true, onClick = onAction)
        }
    }
}

// ======================= Favoriten (Startseite) =======================
@Composable
fun FavoritesScreen(m: TvModel, canSwitch: Boolean, first: FocusRequester, openDetail: (Device) -> Unit, onEdit: () -> Unit) {
    val favs = m.favItems()
    Column(Modifier.fillMaxSize()) {
        StatsLine(m)
        Spacer(Modifier.height(14.dp))
        if (favs.isEmpty()) {
            Empty("Noch keine Favoriten",
                "Favoriten sind dieselben wie in der Cloud und der Handy-App (★). Hier wählen oder mit OK lang auf einer Kachel.",
                "Favoriten auswählen", first, onEdit)
            return@Column
        }
        LazyVerticalGrid(
            columns = GridCells.Adaptive(TILE_W),
            horizontalArrangement = Arrangement.spacedBy(14.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
            contentPadding = PaddingValues(top = 6.dp, bottom = 40.dp, start = 6.dp, end = 6.dp),
        ) {
            items(favs, key = { it.first }) { (k, v) ->
                val mod = if (k == favs.first().first) Modifier.focusRequester(first) else Modifier
                when (v) {
                    is Device -> DeviceTile(v, m, canSwitch, openDetail, mod, showRoom = true)
                    is Scene -> SceneTile(v, m, canSwitch, mod)
                }
            }
            item(key = "edit") {
                Tile(Icons.Rounded.Edit, "Favoriten bearbeiten", "auswählen und sortieren", false, ACCENT, onClick = onEdit)
            }
        }
    }
}

// ======================= Raeume (Reihenfolge aus der Cloud) =======================
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun RoomsScreen(
    m: TvModel, list: List<Device>, canSwitch: Boolean, first: FocusRequester, openDetail: (Device) -> Unit, onSort: () -> Unit,
    showScenes: Boolean, expand: Boolean = true,
) {
    val groups = list.groupBy { it.room }
    val rooms = sortRooms(groups.keys, m.layout.rooms)
    var firstSet = false
    fun Modifier.first(): Modifier = if (!firstSet) { firstSet = true; this.focusRequester(first) } else this
    LazyColumn(verticalArrangement = Arrangement.spacedBy(18.dp), contentPadding = PaddingValues(top = 4.dp, bottom = 48.dp, start = 6.dp, end = 6.dp)) {
        if (showScenes && m.scenes.isNotEmpty()) item(key = "scenes") {
            Column {
                RoomHead("Szenen", ACCENT) {}
                FlowRow(horizontalArrangement = Arrangement.spacedBy(14.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    m.scenes.forEach { s -> SceneTile(s, m, canSwitch, Modifier.first()) }
                }
            }
        }
        rooms.forEach { r ->
            val devs = groups[r].orEmpty().sortedWith(compareBy<Device>({ !it.isPush }, { it.isCover }, { !(it.hasOutput || it.isLight) }, { it.name.lowercase() }))
            item(key = "r:$r") {
                Column {
                    RoomHead(roomName(r), roomColor(r)) {
                        val temps = devs.filter { !isOutdoor(it) || r.isNotEmpty() }.mapNotNull { it.temperature }
                        if (temps.isNotEmpty()) Text(temps.joinToString(" / ") { t1(it) + " °C" }, fontSize = 16.sp, color = BLUE)
                        val ok = { d: Device -> d.online && !d.locked }
                        val lightsOn = flat(devs).filter { !it.isCover && !it.isPush && it.hasOutput && !it.meterOnly && m.isOn(it) && ok(it) &&
                            (defaultPick(it) || BuildConfig.CONTROL) }
                        val covers = devs.filter { it.isCover && ok(it) }
                        if (canSwitch && lightsOn.size > 1) { Spacer(Modifier.width(10.dp)); Btn("Licht aus", icon = Icons.Rounded.LightbulbCircle) {
                            m.act("room:$r", "${roomName(r)}: Licht aus") { a -> lightsOn.forEach { a.setOn(it.id, false) }; null } } }
                        if (canSwitch && covers.size > 1) {
                            Spacer(Modifier.width(8.dp)); Btn("", icon = Icons.Rounded.KeyboardArrowUp) { m.coversMove(covers, "open") }
                            Spacer(Modifier.width(8.dp)); Btn("", icon = Icons.Rounded.KeyboardArrowDown) { m.coversMove(covers, "close") }
                        }
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(14.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                        val tiles = if (expand) tilesOf(devs) else devs.map { it to (if (it.channels.isEmpty()) it.name else "${it.name} · ${it.chLabel}") }
                        tiles.forEach { (d, title) -> DeviceTile(d, m, canSwitch, openDetail, Modifier.first(), title = title, single = true) }
                    }
                }
            }
        }
        item(key = "sort") {
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Btn("Räume sortieren", icon = Icons.Rounded.SwapVert, onClick = onSort)
                Text("OK lang auf einer Kachel: Details und Favorit", fontSize = 13.sp, color = DIM, modifier = Modifier.align(Alignment.CenterVertically))
            }
        }
    }
}

@Composable
fun RoomHead(title: String, color: Color, extra: @Composable RowScope.() -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(bottom = 10.dp).heightIn(min = 40.dp)) {
        Box(Modifier.size(10.dp).clip(CircleShape).background(color))
        Spacer(Modifier.width(10.dp))
        Text(title, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f, fill = false))
        Spacer(Modifier.width(14.dp))
        extra()
    }
}

// ======================= Rollos =======================
@Composable
fun CoversScreen(m: TvModel, covers: List<Device>, canSwitch: Boolean, first: FocusRequester, openDetail: (Device) -> Unit) {
    val order = sortRooms(covers.map { it.room }.toSet(), m.layout.rooms).withIndex().associate { it.value to it.index }
    val list = covers.sortedWith(compareBy<Device>({ order[it.room] ?: 0 }, { it.name.lowercase() }))
    val withAuto = list.filter { m.covers[it.id]?.optJSONObject("auto")?.has("enabled") == true }
    // Alte TV-Zeitplaene „Rollos nach Sonne“ (bis TV-App 1.2) – mit der Automatik je Rollo ueberfluessig
    var sun by remember { mutableStateOf<List<JSONObject>>(emptyList()) }
    var sunReload by remember { mutableStateOf(0) }
    LaunchedEffect(sunReload) { runCatching { sun = m.api().schedules().filter { it.optString("name").startsWith(SUN) } } }
    val movable = list.filter { it.online && !it.locked }

    LazyVerticalGrid(
        columns = GridCells.Fixed(2),
        horizontalArrangement = Arrangement.spacedBy(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
        contentPadding = PaddingValues(top = 4.dp, bottom = 48.dp, start = 6.dp, end = 6.dp),
    ) {
        item(key = "head", span = { GridItemSpan(maxLineSpan) }) {
            Column {
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                    if (canSwitch) {
                        Btn("Alle auf", Modifier.focusRequester(first), icon = Icons.Rounded.KeyboardArrowUp, enabled = movable.isNotEmpty()) { m.coversMove(movable, "open") }
                        Btn("Stopp", icon = Icons.Rounded.Stop, enabled = movable.isNotEmpty()) { m.coversMove(movable, "stop") }
                        Btn("Alle zu", icon = Icons.Rounded.KeyboardArrowDown, enabled = movable.isNotEmpty()) { m.coversMove(movable, "close") }
                        if (withAuto.isNotEmpty()) {
                            Spacer(Modifier.width(14.dp))
                            Btn("Automatik alle an", icon = Icons.Rounded.Schedule) { m.autoAll(true) }
                            Btn("alle aus") { m.autoAll(false) }
                        }
                        if (!m.hasAuto) {
                            Spacer(Modifier.width(14.dp))
                            Btn("Rollos nach Sonne: " + if (sun.isNotEmpty()) "an" else "aus", icon = Icons.Rounded.WbSunny) {
                                m.act("sun") { a ->
                                    if (sun.isNotEmpty()) { sun.forEach { a.deleteSchedule(it.optInt("id")) }; "Rollos nach Sonne aus" }
                                    else {
                                        movable.forEach {
                                            a.saveSchedule("$SUN ▲ ${it.name}", "sunrise", "dev:${it.id}", "on")
                                            a.saveSchedule("$SUN ▼ ${it.name}", "sunset", "dev:${it.id}", "off")
                                        }
                                        "${movable.size} Rollos: auf bei Sonnenaufgang, zu bei Sonnenuntergang"
                                    }.also { sunReload++ }
                                }
                            }
                        } else if (sun.isNotEmpty()) {
                            Spacer(Modifier.width(14.dp))
                            Btn("Alte TV-Sonnen-Zeitpläne löschen (${sun.size})") {
                                m.act("sun") { a -> sun.forEach { a.deleteSchedule(it.optInt("id")) }; sunReload++; "Alte Zeitpläne gelöscht – die Automatik je Rollo übernimmt" }
                            }
                        }
                    } else {
                        Text("Nur Anzeige – Schalten unter ⚙ → „Schalten mit OK“", fontSize = 14.sp, color = DIM)
                    }
                }
                if (m.hasAuto && withAuto.isEmpty()) Text(
                    "Automatik je Rollo (Zeiten, Beschattung, Sturm-, Frost- und Aussperrschutz) richtest du in der Cloud unter Rollos ein – hier siehst und schaltest du sie.",
                    fontSize = 13.sp, color = DIM, modifier = Modifier.padding(top = 8.dp))
            }
        }
        items(list, key = { it.id }) { d -> CoverCard(d, m, canSwitch, if (!canSwitch && d.id == list.first().id) Modifier.focusRequester(first) else Modifier, openDetail) }
    }
}

@Composable
fun CoverCard(d: Device, m: TvModel, canSwitch: Boolean, modifier: Modifier = Modifier, openDetail: (Device) -> Unit) {
    val can = canSwitch && d.online && !d.locked
    // Nur Anzeige: die Karte selbst ist waehlbar (OK = Details), damit die Fernbedienung durch die Liste kommt
    if (!canSwitch) Surface(
        onClick = { openDetail(d) }, modifier = modifier.fillMaxWidth(),
        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(16.dp)),
        colors = ClickableSurfaceDefaults.colors(containerColor = CARD, focusedContainerColor = CARD_F, contentColor = TXT, focusedContentColor = TXT),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.02f),
        border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(2.dp, ACCENT))),
    ) { CoverCardBody(d, m, can, canSwitch) }
    else Box(modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(CARD)) { CoverCardBody(d, m, can, canSwitch) }
}

@Composable
private fun CoverCardBody(d: Device, m: TvModel, can: Boolean, canSwitch: Boolean) {
    Column(Modifier.fillMaxWidth().padding(14.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            val act = d.isActive(true)
            Box(Modifier.size(34.dp).clip(CircleShape).background(if (act) BLUE.copy(alpha = 0.22f) else ICON_BG), contentAlignment = Alignment.Center) {
                Icon(devIcon(d, true), null, tint = if (act) BLUE else ICON_FG, modifier = Modifier.size(20.dp))
            }
            Spacer(Modifier.width(10.dp))
            Column(Modifier.weight(1f)) {
                Text(d.name + if (d.locked) " 🔒" else "", fontSize = 17.sp, fontWeight = FontWeight.SemiBold, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(roomName(d.room), fontSize = 12.sp, color = DIM, maxLines = 1)
            }
            Text(tileState(d, true), fontSize = 16.sp, fontWeight = FontWeight.Bold,
                color = if (!d.online) RED else if (d.moving) LAMP else BLUE, maxLines = 1)
        }
        Spacer(Modifier.height(8.dp))
        CoverControls(d, m, can, compact = true, controls = canSwitch)
    }
}

// ======================= Favoriten bearbeiten =======================
@Composable
fun FavEditScreen(m: TvModel, onDone: () -> Unit) {
    var sel by remember { mutableStateOf(m.layout.favs) }
    val finish = { if (sel != m.layout.favs) m.saveFavs(sel); onDone() }
    androidx.activity.compose.BackHandler { finish() }
    val first = remember { FocusRequester() }
    LaunchedEffect(Unit) { kotlinx.coroutines.delay(100); runCatching { first.requestFocus() } }
    val shown = m.shown
    val scope = rememberCoroutineScope()
    val frs = remember { mutableMapOf<String, FocusRequester>() }
    fun move(i: Int, d: Int) { val j = i + d; if (j in sel.indices) sel = sel.toMutableList().apply { add(j, removeAt(i)) } }
    fun remove(i: Int) {
        val next = sel.getOrNull(i + 1) ?: sel.getOrNull(i - 1)
        sel = sel - sel[i]
        scope.launch { kotlinx.coroutines.delay(60); runCatching { (next?.let { frs[it] } ?: first).requestFocus() } }
    }
    fun label(k: String): Pair<String, String> = when {
        k.startsWith("scene:") -> (m.scenes.firstOrNull { it.id.toString() == k.substring(6) }?.name ?: "Szene") to "Szene"
        else -> m.device(k.substring(4))?.let { it.name to roomName(it.room) } ?: (k.substring(4) to "nicht gefunden")
    }

    Column(Modifier.fillMaxSize().padding(horizontal = 40.dp, vertical = 22.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Favoriten", fontSize = 28.sp, fontWeight = FontWeight.Bold, color = TXT)
            Spacer(Modifier.width(16.dp))
            Text(if (m.layout.local) "nur auf diesem Fernseher (Cloud zu alt)" else "gelten auch in Cloud und Handy-App", fontSize = 14.sp, color = DIM)
            Spacer(Modifier.weight(1f))
            Btn("Fertig", Modifier.focusRequester(first), primary = true, icon = Icons.Rounded.Check, onClick = finish)
            Spacer(Modifier.width(10.dp))
            Btn("Abbrechen", onClick = onDone)
        }
        Spacer(Modifier.height(14.dp))
        Row(Modifier.fillMaxSize(), horizontalArrangement = Arrangement.spacedBy(24.dp)) {
            // links: Reihenfolge
            Column(Modifier.width(400.dp).fillMaxHeight()) {
                Text("Reihenfolge (${sel.size})", fontSize = 15.sp, color = DIM)
                Spacer(Modifier.height(6.dp))
                LazyColumn(verticalArrangement = Arrangement.spacedBy(6.dp), contentPadding = PaddingValues(bottom = 40.dp)) {
                    if (sel.isEmpty()) item { Text("Rechts mit OK hinzufügen.", fontSize = 15.sp, color = DIM) }
                    itemsIndexed(sel, key = { _, k -> k }) { i, k ->
                        val (n, r) = label(k)
                        Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(CARD).padding(horizontal = 12.dp, vertical = 6.dp),
                            verticalAlignment = Alignment.CenterVertically) {
                            Text("${i + 1}.", fontSize = 14.sp, color = DIM, modifier = Modifier.width(28.dp))
                            Column(Modifier.weight(1f)) {
                                Text(n, fontSize = 16.sp, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Text(r, fontSize = 12.sp, color = DIM, maxLines = 1)
                            }
                            Btn("", icon = Icons.Rounded.KeyboardArrowUp) { move(i, -1) }
                            Spacer(Modifier.width(6.dp))
                            Btn("", icon = Icons.Rounded.KeyboardArrowDown) { move(i, 1) }
                            Spacer(Modifier.width(6.dp))
                            Btn("", Modifier.focusRequester(frs.getOrPut(k) { FocusRequester() }), icon = Icons.Rounded.Close) { remove(i) }
                        }
                    }
                }
            }
            // rechts: alles, was Favorit werden kann
            Column(Modifier.weight(1f).fillMaxHeight()) {
                Text("OK = Favorit an/aus", fontSize = 15.sp, color = DIM)
                Spacer(Modifier.height(6.dp))
                val byRoom = shown.groupBy { it.room }
                LazyColumn(verticalArrangement = Arrangement.spacedBy(4.dp), contentPadding = PaddingValues(bottom = 40.dp)) {
                    if (m.scenes.isNotEmpty()) {
                        item(key = "h:scenes") { Text("Szenen", fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = ACCENT, modifier = Modifier.padding(top = 6.dp)) }
                        items(m.scenes, key = { "scene:${it.id}" }) { s ->
                            PickRow("scene:${s.id}", s.name, "Szene", sel) { sel = it }
                        }
                    }
                    sortRooms(byRoom.keys, m.layout.rooms).forEach { r ->
                        item(key = "h:$r") { Text(roomName(r), fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = roomColor(r), modifier = Modifier.padding(top = 10.dp)) }
                        items(byRoom[r].orEmpty().sortedBy { it.name.lowercase() }, key = { "dev:${it.id}" }) { d ->
                            PickRow("dev:${d.id}", d.name, kindOf(d), sel) { sel = it }
                        }
                    }
                }
            }
        }
    }
}

fun kindOf(d: Device) = when {
    d.isCover -> "Rollo"; d.isPush -> "Taster"; d.isClimate -> "Klima"; d.isLock -> "Schloss"; d.isSmoke -> "Rauchmelder"
    d.isLight || d.brightness != null -> "Licht"; d.channels.isNotEmpty() -> "${d.channels.size + 1} Kanäle"
    d.hasOutput -> "Schalter"; d.temperature != null -> "Fühler"; else -> d.model.ifEmpty { "Sensor" }
}

@Composable
fun PickRow(k: String, name: String, kind: String, sel: List<String>, set: (List<String>) -> Unit) {
    val on = k in sel
    Surface(
        onClick = { set(if (on) sel - k else sel + k) },
        modifier = Modifier.fillMaxWidth(),
        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(10.dp)),
        colors = ClickableSurfaceDefaults.colors(containerColor = CARD, focusedContainerColor = CARD_F, contentColor = TXT, focusedContentColor = TXT),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.01f),
        border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(2.dp, ACCENT))),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(horizontal = 14.dp, vertical = 8.dp)) {
            Icon(if (on) Icons.Rounded.Star else Icons.Rounded.StarBorder, null, tint = if (on) LAMP else DIM, modifier = Modifier.size(22.dp))
            Spacer(Modifier.width(12.dp))
            Text(name, fontSize = 16.sp, color = TXT, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(kind, fontSize = 13.sp, color = DIM, maxLines = 1)
        }
    }
}

// ======================= Raeume sortieren =======================
@Composable
fun RoomSortScreen(m: TvModel, onDone: () -> Unit) {
    val all = sortRooms(m.shown.map { it.room }.toSet(), m.layout.rooms)
    var order by remember { mutableStateOf(all) }
    val finish = { if (order != all) m.saveRooms(order.filter { it.isNotEmpty() }); onDone() }
    androidx.activity.compose.BackHandler { finish() }
    val first = remember { FocusRequester() }
    LaunchedEffect(Unit) { kotlinx.coroutines.delay(100); runCatching { first.requestFocus() } }
    Column(Modifier.fillMaxSize().padding(horizontal = 40.dp, vertical = 22.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Räume sortieren", fontSize = 28.sp, fontWeight = FontWeight.Bold, color = TXT)
            Spacer(Modifier.width(16.dp))
            Text(if (m.layout.local) "nur auf diesem Fernseher (Cloud zu alt)" else "Reihenfolge gilt auch in Cloud und Handy-App", fontSize = 14.sp, color = DIM)
            Spacer(Modifier.weight(1f))
            Btn("Fertig", Modifier.focusRequester(first), primary = true, icon = Icons.Rounded.Check, onClick = finish)
            Spacer(Modifier.width(10.dp))
            Btn("Abbrechen", onClick = onDone)
        }
        Spacer(Modifier.height(14.dp))
        LazyColumn(Modifier.width(560.dp), verticalArrangement = Arrangement.spacedBy(6.dp), contentPadding = PaddingValues(bottom = 40.dp)) {
            itemsIndexed(order, key = { _, r -> "r:$r" }) { i, r ->
                Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(CARD).padding(horizontal = 14.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Text("${i + 1}.", fontSize = 15.sp, color = DIM, modifier = Modifier.width(32.dp))
                    Box(Modifier.size(10.dp).clip(CircleShape).background(roomColor(r)))
                    Spacer(Modifier.width(10.dp))
                    Text(roomName(r), fontSize = 18.sp, color = TXT, modifier = Modifier.weight(1f), maxLines = 1)
                    // „Ohne Raum“ bleibt immer unten; Knoepfe bleiben aktiv, damit der Fokus beim Verschieben mitwandert
                    fun mv(d: Int) { val j = i + d; if (r.isNotEmpty() && j in order.indices && order[j].isNotEmpty()) order = order.toMutableList().apply { add(j, removeAt(i)) } }
                    if (r.isNotEmpty()) {
                        Btn("", icon = Icons.Rounded.KeyboardArrowUp) { mv(-1) }
                        Spacer(Modifier.width(6.dp))
                        Btn("", icon = Icons.Rounded.KeyboardArrowDown) { mv(1) }
                    } else Text("bleibt unten", fontSize = 13.sp, color = DIM)
                }
            }
        }
    }
}
