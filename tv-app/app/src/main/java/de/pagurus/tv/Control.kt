package de.pagurus.tv

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckBox
import androidx.compose.material.icons.rounded.CheckBoxOutlineBlank
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.tv.material3.*
import kotlinx.coroutines.delay

/** Namensanfang der alten Zeitplaene „Rollos nach Sonne“ (TV-App bis 1.2, in der Cloud) */
const val SUN = "TV-Sonne"

private val LIGHT_NAME = Regex("licht|lampe|leuchte|led|spot|strahler|beleuchtung|light|lamp|deckenl|stehl|nachtl|dimm", RegexOption.IGNORE_CASE)

/** Was „Licht“ und „Rollos“ zeigen: Rollos immer, Licht = Dimmer/Lampen oder Name passt – bzw. eigene Auswahl. */
fun lightCandidate(d: Device) = d.switchable || d.isLight || d.isPush
fun defaultPick(d: Device) = d.isCover || d.isPush || d.isLight || (d.switchable && LIGHT_NAME.containsMatchIn(d.name))
fun picked(prefs: Prefs, d: Device): Boolean = prefs.selection?.contains(d.id) ?: defaultPick(d)

/** Alle Geraete inkl. zusammengefasster Kanaele als flache Liste. */
fun flat(list: List<Device>): List<Device> =
    list.filter { !it.j.optBoolean("meter_hidden") }.flatMap { if (it.channels.isEmpty()) listOf(it) else listOf(it) + it.channels }
        .distinctBy { it.id }

// ======================= Auswahl (Licht & Rollos) =======================
@Composable
fun PickerScreen(prefs: Prefs, devices: List<Device>, onDone: () -> Unit) {
    val order = prefs.layout.rooms
    val cands = flat(devices).filter { it.isCover || lightCandidate(it) }
    val pos = sortRooms(cands.map { it.room }.toSet(), order).withIndex().associate { it.value to it.index }
    val sorted = cands.sortedWith(compareBy<Device>({ pos[it.room] ?: 0 }, { it.isCover }, { it.name.lowercase() }))
    var sel by remember { mutableStateOf(sorted.filter { picked(prefs, it) }.map { it.id }.toSet()) }
    val first = remember { FocusRequester() }
    LaunchedEffect(Unit) { delay(100); runCatching { first.requestFocus() } }
    Column(Modifier.fillMaxSize().padding(horizontal = 40.dp, vertical = 22.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Licht & Rollos auswählen", fontSize = 28.sp, fontWeight = FontWeight.Bold, color = TXT)
            Spacer(Modifier.weight(1f))
            Btn("Automatisch") { prefs.selection = null; sel = sorted.filter { defaultPick(it) }.map { it.id }.toSet() }
            Spacer(Modifier.width(12.dp))
            Btn("Fertig", Modifier.focusRequester(first), primary = true) { prefs.selection = sel; onDone() }
        }
        Text("OK = in „Licht“ bzw. „Rollos“ anzeigen / ausblenden. „Räume“ zeigt immer alles.", color = DIM, fontSize = 14.sp)
        Spacer(Modifier.height(12.dp))
        LazyColumn(verticalArrangement = Arrangement.spacedBy(6.dp), contentPadding = PaddingValues(bottom = 32.dp)) {
            items(sorted, key = { it.id }) { d ->
                val on = d.id in sel
                Surface(
                    onClick = { sel = if (on) sel - d.id else sel + d.id },
                    modifier = Modifier.fillMaxWidth(),
                    shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(10.dp)),
                    colors = ClickableSurfaceDefaults.colors(containerColor = CARD, focusedContainerColor = CARD_F,
                        contentColor = TXT, focusedContentColor = TXT),
                    scale = ClickableSurfaceDefaults.scale(focusedScale = 1.01f),
                    border = ClickableSurfaceDefaults.border(focusedBorder = Border(BorderStroke(2.dp, ACCENT))),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(horizontal = 16.dp, vertical = 9.dp)) {
                        Icon(if (on) Icons.Rounded.CheckBox else Icons.Rounded.CheckBoxOutlineBlank, null, tint = if (on) LAMP else DIM, modifier = Modifier.size(22.dp))
                        Spacer(Modifier.width(14.dp))
                        Text(roomName(d.room), fontSize = 15.sp, color = DIM, modifier = Modifier.width(200.dp), maxLines = 1)
                        Text(d.name, fontSize = 17.sp, color = TXT, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(kindOf(d), fontSize = 14.sp, color = DIM)
                    }
                }
            }
        }
    }
}
