package de.pagurus.tv

import kotlinx.coroutines.CancellationException

/** Tuer oeffnen, wenn es klingelt: zweimal OK, damit ein versehentlicher Tastendruck nichts ausloest. */
object Door {
    /** So lange gilt das erste OK (ms) */
    const val ARM_MS = 5000L
    const val CONFIRM = "Nochmal OK = öffnen"

    /** Schloesser der Cloud, die sich bedienen lassen; leer = kein Knopf. */
    suspend fun locks(p: Prefs): List<Device> {
        if (!p.doorOpen) return emptyList()
        return try {
            Api(p.url, p.token).devices().filter { it.isLock && !it.locked }.take(3)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            emptyList()
        }
    }

    fun label(l: Device, count: Int) = if (count > 1) "🚪 ${l.name} öffnen" else "🚪 Tür öffnen"

    /** Loest das Oeffnen aus; liefert den Text fuer die Anzeige („Fehler: …“, wenn es nicht ging). */
    suspend fun open(p: Prefs, l: Device): String = try {
        val r = Api(p.url, p.token).unlatch(l.id)
        when {
            r.optString("via") == "opener" -> "Türöffner ausgelöst"
            r.optString("via") == "unlock_opener" -> "Wird aufgeschlossen, dann öffnet die Tür …"
            r.optBoolean("queued") -> "Schloss schläft, öffnet beim Aufwachen …"
            else -> "Öffnen gesendet …"
        }
    } catch (e: CancellationException) {
        throw e
    } catch (e: AuthException) {
        "Fehler: Anmeldung abgelaufen"
    } catch (e: Exception) {
        "Fehler: " + (e.message ?: "Cloud nicht erreichbar")
    }
}
