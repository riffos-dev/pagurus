package de.pagurus.tv

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.tv.material3.*
import kotlinx.coroutines.delay

val TILE_W = 196.dp
val TILE_H = 124.dp

/** Eine Kachel (Geraet oder Szene). OK = onClick, OK lang = onLongClick (Details). */
@Composable
fun Tile(
    icon: ImageVector, name: String, state: String, active: Boolean, activeColor: Color, modifier: Modifier = Modifier,
    sub: String = "", warn: Boolean = false, busy: Boolean = false, dim: Boolean = false,
    onClick: () -> Unit, onLongClick: (() -> Unit)? = null,
) {
    Surface(
        onClick = onClick,
        onLongClick = onLongClick,
        modifier = modifier.size(TILE_W, TILE_H),
        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(14.dp)),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = if (active) CARD_ON else CARD, focusedContainerColor = CARD_F,
            contentColor = TXT, focusedContentColor = TXT, pressedContainerColor = CARD_F,
        ),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.07f),
        border = ClickableSurfaceDefaults.border(
            border = if (active) Border(BorderStroke(1.dp, activeColor.copy(alpha = 0.4f))) else Border.None,
            focusedBorder = Border(BorderStroke(2.dp, if (active) activeColor else ACCENT)),
        ),
    ) {
        Column(Modifier.fillMaxSize().padding(horizontal = 12.dp, vertical = 10.dp).alpha(if (dim) 0.55f else 1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(34.dp).clip(CircleShape).background(if (active) activeColor.copy(alpha = 0.22f) else ICON_BG),
                    contentAlignment = Alignment.Center) {
                    Icon(icon, null, tint = if (active) activeColor else if (warn) WARN else ICON_FG, modifier = Modifier.size(20.dp))
                }
                Spacer(Modifier.weight(1f))
                if (busy) Text("…", color = DIM, fontSize = 16.sp)
            }
            Spacer(Modifier.weight(1f))
            Text(name, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis,
                lineHeight = 17.sp, color = TXT)
            Text(state, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis,
                color = if (warn) WARN else if (active) activeColor else DIM)
            if (sub.isNotEmpty()) Text(sub, fontSize = 11.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

/** Was OK auf einer Geraete-Kachel tut: schalten (wenn erlaubt und einfach) – sonst Details. */
fun tileAction(d: Device, canSwitch: Boolean, single: Boolean = false): Boolean =
    canSwitch && d.online && !d.locked && (single || d.channels.isEmpty()) && !d.isCover && !d.isClimate && !d.isLock &&
        (d.isPush || (d.hasOutput && !d.meterOnly && !d.isFan))

@Composable
fun DeviceTile(
    dev: Device, m: TvModel, canSwitch: Boolean, openDetail: (Device) -> Unit, modifier: Modifier = Modifier,
    title: String = dev.name, showRoom: Boolean = false, single: Boolean = false,
) {
    val d = m.effective(dev)
    val on = m.isOn(d)
    val group = d.channels.isNotEmpty() && !single
    val state = if (group) {
        val all = listOf(d) + d.channels
        val n = all.count { m.isOn(it) && it.online }
        if (!d.online) "offline" else "$n von ${all.size} an"
    } else tileState(d, on)
    val active = if (group) (listOf(d) + d.channels).any { m.isOn(it) && it.online } else d.isActive(on)
    val warn = (!d.online && !d.isSensor && !d.isLock && !d.isSmoke) || (d.isSmoke && d.status.optBoolean("alarm")) ||
        (d.status.has("moisture") && d.status.optBoolean("moisture"))
    val auto = if (d.isCover) autoSummary(m.covers[d.id]?.optJSONObject("auto"))?.let { "Automatik: $it" } else null
    val sub = listOfNotNull(if (showRoom && d.room.isNotEmpty()) d.room else null, auto ?: tileSub(d, on).ifEmpty { null }).joinToString(" · ")
    Tile(
        icon = devIcon(d, on), name = title, state = state, active = active, activeColor = activeColor(d), modifier = modifier,
        sub = sub, warn = warn, busy = d.id in m.busy, dim = !d.online && !d.isSensor,
        onClick = { if (tileAction(d, canSwitch, single)) m.toggle(d) else openDetail(d) },
        onLongClick = { openDetail(d) },
    )
}

@Composable
fun SceneTile(s: Scene, m: TvModel, canSwitch: Boolean, modifier: Modifier = Modifier) {
    Tile(
        icon = sceneIcon(s.name), name = s.name, state = "Szene · ${s.actions.length()} Geräte", active = false, activeColor = ACCENT,
        modifier = modifier, busy = "scene:${s.id}" in m.busy,
        onClick = { if (canSwitch) m.runScene(s) else m.say("Schalten mit OK ist aus – ⚙ Einstellungen") },
        onLongClick = { m.toggleFav("scene:${s.id}"); m.say(if ("scene:${s.id}" in m.layout.favs) "★ ${s.name} ist Favorit" else "${s.name} kein Favorit mehr") },
    )
}

/** Knopf fuer Fernbedienung (OK). */
@Composable
fun Btn(label: String, modifier: Modifier = Modifier, primary: Boolean = false, enabled: Boolean = true, icon: ImageVector? = null,
        onClick: () -> Unit) {
    val content: @Composable RowScope.() -> Unit = {
        if (icon != null) { Icon(icon, null, Modifier.size(18.dp)); if (label.isNotEmpty()) Spacer(Modifier.width(6.dp)) }
        if (label.isNotEmpty()) Text(label, fontSize = 15.sp, maxLines = 1)
    }
    val pad = PaddingValues(horizontal = if (label.isEmpty()) 10.dp else 16.dp, vertical = 6.dp)
    if (primary) Button(onClick = onClick, enabled = enabled, modifier = modifier.height(40.dp), contentPadding = pad, content = content)
    else OutlinedButton(onClick = onClick, enabled = enabled, modifier = modifier.height(40.dp), contentPadding = pad, content = content)
}

@Composable
fun PosBar(pos: Int, moving: Boolean, modifier: Modifier = Modifier) {
    Box(modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(3.dp)).background(Color(0xFF2E3A42))) {
        Box(Modifier.fillMaxWidth(pos.coerceIn(0, 100) / 100f).fillMaxHeight().background(if (moving) LAMP else BLUE))
    }
}

// ======================= Details eines Geraets =======================
/**
 * Fenster mit allem, was ein Geraet kann: Rollo fahren (+ Automatik), Dimmen, Kanaele, Werte, Favorit.
 * Eigenes Fenster (Dialog): der Fokus bleibt darin, Zurueck schliesst, danach steht der Fokus wieder auf der Kachel.
 */
@Composable
fun DeviceDialog(id: String, m: TvModel, canSwitch: Boolean, onClose: () -> Unit) {
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        DeviceDetail(id, m, canSwitch, onClose)
    }
}

@Composable
fun DeviceDetail(id: String, m: TvModel, canSwitch: Boolean, onClose: () -> Unit) {
    val d = m.device(id)?.let { m.effective(it) } ?: run { LaunchedEffect(Unit) { onClose() }; return }
    val first = remember { FocusRequester() }
    LaunchedEffect(Unit) { delay(80); runCatching { first.requestFocus() } }
    var firstUsed = false
    fun Modifier.firstFocus(ok: Boolean = true): Modifier = if (!firstUsed && ok) { firstUsed = true; this.focusRequester(first) } else this
    val on = m.isOn(d)
    val can = canSwitch && d.online && !d.locked
    val key = "dev:" + d.id
    val isFav = key in m.layout.favs

    run {
        Column(Modifier.width(660.dp).heightIn(max = 500.dp).clip(RoundedCornerShape(20.dp)).background(CARD)
            .verticalScroll(rememberScrollState()).padding(26.dp)) {
            // Kopf
            Row(verticalAlignment = Alignment.CenterVertically) {
                val ac = activeColor(d)
                val act = d.isActive(on)
                Box(Modifier.size(52.dp).clip(CircleShape).background(if (act) ac.copy(alpha = 0.22f) else ICON_BG), contentAlignment = Alignment.Center) {
                    Icon(devIcon(d, on), null, tint = if (act) ac else ICON_FG, modifier = Modifier.size(30.dp))
                }
                Spacer(Modifier.width(16.dp))
                Column(Modifier.weight(1f)) {
                    Text(d.name + if (d.locked) " 🔒" else "", fontSize = 24.sp, fontWeight = FontWeight.Bold, color = TXT,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(listOf(roomName(d.room), d.model).filter { it.isNotEmpty() }.joinToString(" · "), fontSize = 14.sp, color = DIM, maxLines = 1)
                }
                Spacer(Modifier.width(12.dp))
                val (st, col) = stateOf(d)
                Text(if (d.channels.isEmpty()) tileState(d, on) else st, fontSize = 20.sp, fontWeight = FontWeight.Bold,
                    color = if (!d.online && !d.isSensor) RED else if (d.isActive(on)) activeColor(d) else col, maxLines = 1)
            }
            val vals = valuesOf(d)
            if (vals.isNotEmpty()) { Spacer(Modifier.height(8.dp)); Text(vals, fontSize = 15.sp, color = DIM) }
            Spacer(Modifier.height(16.dp))

            when {
                d.isCover -> CoverControls(d, m, can, Modifier.firstFocus(can), controls = canSwitch)
                d.isClimate -> {     // „gesperrt“ betrifft nur Ein/Aus
                    val ok = canSwitch && d.online && d.linkOk
                    ClimateControls(d, m, ok, Modifier.firstFocus(ok))
                }
                d.channels.isNotEmpty() -> {
                    (listOf(d to d.chLabel) + d.channels.map { it to chName(it, d) }).forEach { (c, label) ->
                        val con = m.isOn(c)
                        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 4.dp)) {
                            Text(label, fontSize = 17.sp, color = TXT, modifier = Modifier.weight(1f))
                            Text(tileState(c, con), fontSize = 16.sp, color = if (con) LAMP else DIM, fontWeight = FontWeight.Bold)
                            Spacer(Modifier.width(14.dp))
                            Btn(if (con) "Aus" else "An", Modifier.firstFocus(can && c.online), primary = !con, enabled = can && c.online) { m.setOn(c, !con) }
                        }
                    }
                }
                d.isPush -> Btn(d.pushLabel, Modifier.firstFocus(can), primary = true, enabled = can, icon = Icons.Rounded.DoorFront) { m.toggle(d) }
                d.hasOutput && !d.meterOnly && !d.isClimate && !d.isLock -> {
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Btn("An", Modifier.firstFocus(can), primary = !on, enabled = can) { m.setOn(d, true) }
                        Btn("Aus", primary = on, enabled = can) { m.setOn(d, false) }
                    }
                    d.brightness?.let { b ->
                        Spacer(Modifier.height(12.dp))
                        Text("Helligkeit: ${if (on) "$b %" else "aus"}", fontSize = 15.sp, color = DIM)
                        Spacer(Modifier.height(6.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Btn("", enabled = can, icon = Icons.Rounded.Remove) { m.brightness(d, (if (on) b else 0) - 10) }
                            Btn("", enabled = can, icon = Icons.Rounded.Add) { m.brightness(d, (if (on) b else 0) + 10) }
                            listOf(10, 30, 50, 75, 100).forEach { v -> Btn("$v %", enabled = can) { m.brightness(d, v) } }
                        }
                    }
                }
            }
            if (!canSwitch && (d.hasOutput || d.isCover || d.isPush)) {
                Spacer(Modifier.height(10.dp))
                Text("Schalten ist in dieser App aus – ⚙ → „Schalten mit OK“", fontSize = 14.sp, color = WARN)
            } else if (d.locked) {
                Spacer(Modifier.height(10.dp))
                Text(if (d.isClimate) "🔒 Ein/Aus ist in der Cloud gesperrt" else "🔒 In der Cloud gesperrt – nur Anzeige", fontSize = 14.sp, color = DIM)
            }
            // Rueckmeldung der letzten Aktion
            m.note?.takeIf { System.currentTimeMillis() - m.noteAt < 8000 }?.let {
                Spacer(Modifier.height(10.dp)); Text(it, fontSize = 14.sp, color = if (it.startsWith("Fehler")) RED else LAMP)
            }
            Spacer(Modifier.height(18.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Btn(if (isFav) "Favorit entfernen" else "Als Favorit", Modifier.firstFocus(),
                    icon = if (isFav) Icons.Rounded.Star else Icons.Rounded.StarBorder) { m.toggleFav(key) }
                Btn("Schließen", icon = Icons.Rounded.Close, onClick = onClose)
            }
        }
    }
}

/** Rollo fahren + Automatik je Rollo (Cloud 1.71.0). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun CoverControls(d: Device, m: TvModel, can: Boolean, firstMod: Modifier = Modifier, compact: Boolean = false, controls: Boolean = true) {
    val pos = d.coverPos
    val info = m.covers[d.id]
    if (pos != null) { PosBar(pos, d.moving); Spacer(Modifier.height(10.dp)) }
    if (controls) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Btn("Auf", firstMod, enabled = can, icon = Icons.Rounded.KeyboardArrowUp) { m.cover(d, "open") }
        Btn("Stopp", enabled = can, icon = Icons.Rounded.Stop) { m.cover(d, "stop") }
        Btn("Zu", enabled = can, icon = Icons.Rounded.KeyboardArrowDown) { m.cover(d, "close") }
        if (!compact && (d.status.optBoolean("pos_control") || pos != null)) listOf(25, 50, 75).forEach { v ->
            Btn("$v %", enabled = can) { m.cover(d, "pos", v) }
        }
        if (compact && (d.status.optBoolean("pos_control") || pos != null)) Btn("50 %", enabled = can) { m.cover(d, "pos", 50) }
    }
    info?.optJSONArray("errors")?.let { e -> if (e.length() > 0) {
        Spacer(Modifier.height(6.dp)); Text("⚠ " + (0 until e.length()).joinToString(", ") { e.optString(it) }, fontSize = 13.sp, color = RED)
    } }
    AutoBlock(d, m, can, compact, controls)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AutoBlock(d: Device, m: TvModel, can: Boolean, compact: Boolean, controls: Boolean = true) {
    val info = m.covers[d.id]
    val a = info?.optJSONObject("auto")?.takeIf { !it.has("error") }
    val next = coverNext(info)
    Spacer(Modifier.height(if (compact) 8.dp else 14.dp))
    if (a == null) {
        if (next != null) Text("Nächster Schritt: $next", fontSize = 13.sp, color = DIM)
        if (m.hasAuto && !compact) Text("Automatik je Rollo einrichten: Cloud → Rollos → „＋ Automatik einrichten“", fontSize = 13.sp, color = DIM)
        return
    }
    val en = a.optBoolean("enabled")
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text("Automatik", fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = if (en) GREEN else DIM)
        Spacer(Modifier.width(10.dp))
        Text(autoSummary(a) ?: "", fontSize = 14.sp, color = TXT, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
    if (en) {
        val tgt = if (a.isNull("target")) null else a.optInt("target")
        val now = listOfNotNull(
            when (a.optString("phase")) { "wind" -> "Sturmschutz"; "shade" -> "Beschattung"; else -> when (a.optString("base")) {
                "open" -> "Tag (offen)"; "close" -> "Nacht (zu)"; else -> null } },
            tgt?.let { "soll " + raPos(it) + if (a.optString("target_why") == "Aussperrschutz") " (Aussperrschutz)" else "" },
        ).joinToString(" · ")
        if (now.isNotEmpty() && !compact) Text("Jetzt: $now", fontSize = 13.sp, color = DIM)
        next?.let { Text("Nächster Schritt: $it", fontSize = 13.sp, color = DIM, maxLines = 1, overflow = TextOverflow.Ellipsis) }
        val tags = autoTags(a)
        if (tags.isNotEmpty()) Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.padding(top = 2.dp)) {
            tags.forEach { (t, c) -> Text(t, fontSize = 13.sp, color = c, maxLines = 1) }
        }
    }
    Spacer(Modifier.height(8.dp))
    if (!controls) return
    // Knoepfe bleiben waehrend der Anfrage aktiv (sonst verliert die Fernbedienung den Fokus) – doppelt druecken wird ignoriert
    val busy = "auto:${d.id}" in m.busy
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Btn(if (en) "Automatik aus" else "Automatik an", enabled = can, primary = !en) { if (!busy) m.autoOn(d, !en) }
        if (en) Btn(if (a.optBoolean("paused")) "Pause beenden" else "Heute pausieren", enabled = can) {
            if (!busy) m.autoPause(d, !a.optBoolean("paused"))
        }
        if (en && !a.isNull("target")) Btn("Jetzt so fahren", enabled = can) { if (!busy) m.autoApply(d) }
    }
}
