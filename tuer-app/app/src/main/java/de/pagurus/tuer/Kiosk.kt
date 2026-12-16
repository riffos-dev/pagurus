package de.pagurus.tuer

import android.app.Activity
import android.app.admin.DevicePolicyManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import android.provider.Settings



/**
 * Kiosk ohne Root: die App wird per adb zum Device Owner gemacht
 *   adb shell dpm set-device-owner de.pagurus.tuer/.AdminReceiver
 * Dann darf sie sich selbst festpinnen (Lock Task), ist fester Startbildschirm und haelt den Bildschirm an.
 */
object Kiosk {
    fun admin(ctx: Context) = ComponentName(ctx, AdminReceiver::class.java)
    private fun dpm(ctx: Context) = ctx.getSystemService(Context.DEVICE_POLICY_SERVICE) as DevicePolicyManager
    fun istOwner(ctx: Context) = dpm(ctx).isDeviceOwnerApp(ctx.packageName)

    /** Richtet alles ein und pinnt die App fest. Ohne Device Owner passiert nichts. */
    fun an(a: Activity) {
        if (!istOwner(a)) return
        val d = dpm(a); val adm = admin(a)
        try {
            d.setLockTaskPackages(adm, arrayOf(a.packageName))
            val home = IntentFilter(Intent.ACTION_MAIN).apply {
                addCategory(Intent.CATEGORY_HOME); addCategory(Intent.CATEGORY_DEFAULT)
            }
            d.addPersistentPreferredActivity(adm, home, ComponentName(a, MainActivity::class.java))
            if (Build.VERSION.SDK_INT >= 23) {
                d.setKeyguardDisabled(adm, true)
                d.setStatusBarDisabled(adm, true)
            }
            if (Build.VERSION.SDK_INT >= 28) d.setLockTaskFeatures(adm, DevicePolicyManager.LOCK_TASK_FEATURE_NONE)
            // Bildschirm bleibt an, solange Strom anliegt (AC | USB | Wireless)
            d.setGlobalSetting(adm, Settings.Global.STAY_ON_WHILE_PLUGGED_IN, "7")
        } catch (_: Exception) { }
        try { a.startLockTask() } catch (_: Exception) { }
    }

    /** Mikrofon fuers Gegensprechen: als Device Owner ohne Rueckfrage erlauben. true = erlaubt. */
    fun mikroErlauben(ctx: Context): Boolean {
        if (Build.VERSION.SDK_INT < 23 || !istOwner(ctx)) return false
        return try {
            dpm(ctx).setPermissionGrantState(admin(ctx), ctx.packageName, android.Manifest.permission.RECORD_AUDIO,
                DevicePolicyManager.PERMISSION_GRANT_STATE_GRANTED)
        } catch (_: Exception) { false }
    }

    /** Kamera fuers Video-Gegensprechen zwischen den Tablets: als Device Owner ohne Rueckfrage erlauben. */
    fun kameraErlauben(ctx: Context): Boolean {
        if (Build.VERSION.SDK_INT < 23 || !istOwner(ctx)) return false
        return try {
            dpm(ctx).setPermissionGrantState(admin(ctx), ctx.packageName, android.Manifest.permission.CAMERA,
                DevicePolicyManager.PERMISSION_GRANT_STATE_GRANTED)
        } catch (_: Exception) { false }
    }

    /** Bluetooth (Geraete in der Naehe) fuers Koppeln des Radio-Lautsprechers: als Device Owner still erlauben. */
    fun btErlauben(ctx: Context) {
        if (Build.VERSION.SDK_INT < 23 || !istOwner(ctx)) return
        val rechte = if (Build.VERSION.SDK_INT >= 31) arrayOf(android.Manifest.permission.BLUETOOTH_SCAN, android.Manifest.permission.BLUETOOTH_CONNECT)
                     else arrayOf(android.Manifest.permission.ACCESS_FINE_LOCATION)     // bis Android 11 braucht die Suche den Standort
        for (r in rechte) try {
            dpm(ctx).setPermissionGrantState(admin(ctx), ctx.packageName, r, DevicePolicyManager.PERMISSION_GRANT_STATE_GRANTED)
        } catch (_: Exception) { }
    }

    /**
     * Bluetooth-Einstellungen von Android im Kiosk oeffnen: deren Paket (und das Bluetooth-Paket mit dem
     * Koppel-Dialog) kurz fuer Lock Task freigeben. Beim Zurueckkehren setzt an() die Liste wieder auf die App allein.
     * Eigenes Koppeln aus der App scheitert, weil Android den Bestaetigungsdialog im Kiosk nicht zeigen kann.
     */
    fun btEinstellungen(a: Activity): Boolean {
        val i = Intent(Settings.ACTION_BLUETOOTH_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        val pkg = try { i.resolveActivity(a.packageManager)?.packageName } catch (_: Exception) { null } ?: return false
        if (istOwner(a)) try {
            val pm = a.packageManager
            val frei = listOf(a.packageName, pkg, "com.android.settings", "com.android.bluetooth", "com.google.android.bluetooth")
                .distinct().filter { it == a.packageName || try { pm.getPackageInfo(it, 0); true } catch (_: Exception) { false } }
            dpm(a).setLockTaskPackages(admin(a), frei.toTypedArray())
        } catch (_: Exception) { }
        return try { a.startActivity(i); true } catch (_: Exception) { false }
    }

    /** Kiosk verlassen (Admin-Menue): Lock Task aus, Startbildschirm wieder frei waehlbar. */
    fun aus(a: Activity) {
        try { a.stopLockTask() } catch (_: Exception) { }
        if (!istOwner(a)) return
        val d = dpm(a); val adm = admin(a)
        try {
            d.clearPackagePersistentPreferredActivities(adm, a.packageName)
            if (Build.VERSION.SDK_INT >= 23) { d.setStatusBarDisabled(adm, false); d.setKeyguardDisabled(adm, false) }
        } catch (_: Exception) { }
    }

    /** Device Owner ganz abgeben – danach laesst sich die App normal deinstallieren. */
    @Suppress("DEPRECATION")
    fun ownerEntfernen(a: Activity) {
        aus(a)
        try {
            if (Build.VERSION.SDK_INT >= 23) dpm(a).setGlobalSetting(admin(a), Settings.Global.STAY_ON_WHILE_PLUGGED_IN, "0")
            dpm(a).clearDeviceOwnerApp(a.packageName)
        } catch (_: Exception) { }
    }
}
