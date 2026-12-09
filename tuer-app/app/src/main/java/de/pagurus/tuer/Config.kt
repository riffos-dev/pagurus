package de.pagurus.tuer

import android.content.Context
import android.content.Intent

/** Einstellungen (SharedPreferences). Im Admin-Menue oder per adb-Intent setzbar. */
class Config(ctx: Context) {
    private val p = ctx.getSharedPreferences("tuer", Context.MODE_PRIVATE)

    /** Adresse der Pagurus Cloud, z. B. http://192.168.4.102:8080 */
    var cloud: String
        get() = p.getString("cloud", CLOUD)!!
        set(v) = p.edit().putString("cloud", v.trim().trimEnd('/').ifEmpty { CLOUD }).apply()
    /** Schluessel der Wandtafel; "-" = Tafel ist an die IP dieses Tablets gebunden */
    var key: String
        get() = p.getString("key", "-")!!
        set(v) = p.edit().putString("key", v.trim().ifEmpty { "-" }).apply()
    /** PIN fuer das Admin-Menue (nicht die Tuer-PIN, die steht in der Cloud) */
    var pin: String
        get() = p.getString("pin", "5555")!!
        set(v) = p.edit().putString("pin", v.trim().ifEmpty { "5555" }).apply()
    /** Helligkeit hell/gedimmt in Prozent */
    var hell: Int
        get() = p.getInt("hell", 100)
        set(v) = p.edit().putInt("hell", v.coerceIn(5, 100)).apply()
    var dunkel: Int
        get() = p.getInt("dunkel", 1)
        set(v) = p.edit().putInt("dunkel", v.coerceIn(0, 100)).apply()
    /** Klingel: Lautstaerke (Wecker-Kanal) in Prozent und wie oft der Gong ertoent */
    var laut: Int
        get() = p.getInt("laut", 80)
        set(v) = p.edit().putInt("laut", v.coerceIn(0, 100)).apply()
    var gongs: Int
        get() = p.getInt("gongs", 2)
        set(v) = p.edit().putInt("gongs", v.coerceIn(1, 5)).apply()
    /** Gegensprechen: Lautstaerke (Medien-Kanal) in Prozent, solange ein Gespraech laeuft */
    var sprechLaut: Int
        get() = p.getInt("sprechlaut", 90)
        set(v) = p.edit().putInt("sprechlaut", v.coerceIn(0, 100)).apply()
    var kiosk: Boolean
        get() = p.getBoolean("kiosk", true)
        set(v) = p.edit().putBoolean("kiosk", v).apply()
    var eingerichtet: Boolean
        get() = p.getBoolean("eingerichtet", false)
        set(v) = p.edit().putBoolean("eingerichtet", v).apply()

    fun url() = "$cloud/wd/${java.net.URLEncoder.encode(key, "UTF-8")}/tuer"

    /** adb shell am start -n de.pagurus.tuer/.MainActivity --es cloud "http://…" --es key "-" … */
    fun ausIntent(i: Intent?): Boolean {
        val e = i?.extras ?: return false
        var g = false
        e.getString("cloud")?.let { cloud = it; g = true }
        e.getString("key")?.let { key = it; g = true }
        e.getString("pin")?.let { pin = it; g = true }
        e.getString("hell")?.toIntOrNull()?.let { hell = it; g = true }
        e.getString("dunkel")?.toIntOrNull()?.let { dunkel = it; g = true }
        e.getString("laut")?.toIntOrNull()?.let { laut = it; g = true }
        e.getString("gongs")?.toIntOrNull()?.let { gongs = it; g = true }
        e.getString("sprechlaut")?.toIntOrNull()?.let { sprechLaut = it; g = true }
        e.getString("kiosk")?.let { kiosk = it != "0" && it != "false"; g = true }
        if (g) eingerichtet = true
        return g
    }

    companion object { const val CLOUD = "http://192.168.4.102:8080" }
}
