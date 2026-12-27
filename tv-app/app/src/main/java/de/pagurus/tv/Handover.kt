package de.pagurus.tv

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Binder
import android.os.Bundle
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.OpenInNew
import androidx.compose.material.icons.rounded.SystemUpdate
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.tv.material3.Text
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * RiffControl ab 2.0.0 = „Pagurus“ (Anzeige, de.pagurus.tv) + „Licht & Rollos“ (de.pagurus.tv.schalten).
 * Das Paket der Anzeige bleibt, damit Anmeldung, Kameras, Klingel und Freigaben erhalten sind. Die letzte Version von
 * „Licht & Rollos“ (1.6.0) reicht ihre Geraeteauswahl ueber [HandoverProvider] weiter und verweist sonst nur auf RiffControl.
 */
object Handover {
    const val NEW = "de.pagurus.tv"
    const val OLD = "de.pagurus.tv.schalten"
    private const val AUTHORITY = "de.pagurus.tv.schalten.handover"
    /** erste Version (versionCode), die RiffControl ist */
    private const val NEW_CODE = 13

    @Suppress("DEPRECATION")
    private fun code(ctx: Context, pkg: String): Int = try { ctx.packageManager.getPackageInfo(pkg, 0).versionCode } catch (e: PackageManager.NameNotFoundException) { 0 }

    fun oldInstalled(ctx: Context) = code(ctx, OLD) > 0
    fun newInstalled(ctx: Context) = code(ctx, NEW) >= NEW_CODE

    /** Beim Start von RiffControl: Auswahl einmalig aus der alten App holen. Kennt sie die Uebergabe noch nicht, spaeter erneut. */
    fun pull(ctx: Context, prefs: Prefs) {
        if (prefs.handover || !oldInstalled(ctx)) return
        val b = runCatching { ctx.contentResolver.call(Uri.parse("content://$AUTHORITY"), "settings", null, null) }.getOrNull() ?: return
        if (prefs.selection == null) b.getStringArrayList("sel")?.let { prefs.selection = it.toSet() }
        if (prefs.token == null) {                                  // hier noch nie angemeldet: Adresse und Benutzer vorbelegen
            b.getString("url")?.let { prefs.url = it }
            b.getString("user")?.let { prefs.user = it }
        }
        prefs.handover = true
    }

    /** Der Fernseher fragt nach, bevor er die App entfernt. */
    fun removeOld(ctx: Context) {
        runCatching { ctx.startActivity(Intent(Intent.ACTION_DELETE, Uri.parse("package:$OLD")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
    }

    fun openNew(ctx: Context) {
        val pm = ctx.packageManager
        (pm.getLeanbackLaunchIntentForPackage(NEW) ?: pm.getLaunchIntentForPackage(NEW))?.let { runCatching { ctx.startActivity(it) } }
    }
}

/** Nur in „Licht & Rollos“: gibt Auswahl, Cloud-Adresse und Benutzer (kein Token) an die gleich signierte RiffControl-App. */
class HandoverProvider : ContentProvider() {
    override fun onCreate() = true
    override fun call(method: String, arg: String?, extras: Bundle?): Bundle? {
        val ctx = context ?: return null
        if (ctx.packageManager.checkSignatures(Binder.getCallingUid(), android.os.Process.myUid()) != PackageManager.SIGNATURE_MATCH)
            throw SecurityException("nur fuer RiffControl")
        if (method != "settings") return null
        val p = Prefs(ctx)
        return Bundle().apply {
            p.selection?.let { putStringArrayList("sel", ArrayList(it)) }
            putString("url", p.url); putString("user", p.user)
        }
    }
    override fun query(uri: Uri, p: Array<out String>?, s: String?, a: Array<out String>?, o: String?) = null
    override fun getType(uri: Uri): String? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, s: String?, a: Array<out String>?) = 0
    override fun update(uri: Uri, v: ContentValues?, s: String?, a: Array<out String>?) = 0
}

private val RIFFCONTROL: AnnotatedString = buildAnnotatedString {
    append("Riff")
    withStyle(SpanStyle(color = ACCENT)) { append("Control") }
}

@Composable
fun RiffControlLogo(size: Int) = Text(RIFFCONTROL, fontSize = size.sp, fontWeight = FontWeight.Bold, color = TXT, maxLines = 1)

/** Einziger Bildschirm der letzten „Licht & Rollos“-Version. */
@Composable
fun MovedScreen(prefs: Prefs) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val scope = rememberCoroutineScope()
    val first = remember { FocusRequester() }
    var there by remember { mutableStateOf(Handover.newInstalled(ctx)) }
    LaunchedEffect(Unit) { while (true) { there = Handover.newInstalled(ctx); delay(1500) } }
    LaunchedEffect(there) { delay(100); runCatching { first.requestFocus() } }
    Column(Modifier.fillMaxSize().padding(60.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        RiffControlLogo(44)
        Text("by RiffOS", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = ACCENT)
        Spacer(Modifier.height(26.dp))
        Text("„Licht & Rollos“ ist jetzt Teil von RiffControl.", fontSize = 24.sp, color = TXT)
        Spacer(Modifier.height(8.dp))
        Text(if (there) "Deine Geräteauswahl wird beim ersten Öffnen übernommen. Danach kannst du diese App dort unter ⚙ entfernen."
            else "RiffControl ist auf diesem Fernseher noch nicht installiert.", fontSize = 16.sp, color = DIM, textAlign = TextAlign.Center)
        Spacer(Modifier.height(26.dp))
        if (there) Btn("RiffControl öffnen", Modifier.focusRequester(first), primary = true, icon = Icons.Rounded.OpenInNew) { Handover.openNew(ctx) }
        else Btn("RiffControl installieren", Modifier.focusRequester(first), primary = true, icon = Icons.Rounded.SystemUpdate) {
            if (!Updater.busy) scope.launch {
                Updater.check(prefs, manual = true)
                Updater.available?.let { Updater.install(ctx, it) }
            }
        }
        if (!there) Updater.status?.let { Spacer(Modifier.height(14.dp)); Text(it, fontSize = 15.sp, color = if (it.startsWith("Fehler")) RED else DIM) }
    }
}
