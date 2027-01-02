// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
package de.pagurus.riffsdr

import android.content.ComponentName
import android.media.MediaMetadata
import android.media.browse.MediaBrowser
import android.media.session.MediaController
import android.media.session.PlaybackState
import android.util.Log
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Bedient den Dienst so wie Android Auto: ueber android.media.browse/-session, ohne die Oberflaeche. Braucht eine Cloud
 * mit RiffSDR-Plugin: am instrument -e cloud http://10.0.2.2:8080 -e pass … (ohne „cloud“ wird uebersprungen).
 * Unterwegs zusaetzlich -e away https://… -e gate Name:Passwort.
 */
@RunWith(AndroidJUnit4::class)
class AutoTest {
    private val ins = InstrumentationRegistry.getInstrumentation()
    private val ctx = ins.targetContext
    private val arg = InstrumentationRegistry.getArguments()
    private lateinit var b: MediaBrowser

    @Before fun login() {
        val cloud = arg.getString("cloud")
        assumeTrue(cloud != null)
        Prefs.home = cloud!!
        Prefs.token = runBlocking { Api.login(cloud, "admin", arg.getString("pass")!!) }
        Conn.reset()
        val l = CountDownLatch(1)
        ins.runOnMainSync {
            b = MediaBrowser(ctx, ComponentName(ctx, PlayService::class.java), object : MediaBrowser.ConnectionCallback() {
                override fun onConnected() = l.countDown()
            }, null)
            b.connect()
        }
        assertTrue("Dienst verbindet nicht", l.await(60, TimeUnit.SECONDS))
    }

    private fun kids(id: String): List<MediaBrowser.MediaItem> {
        val l = CountDownLatch(1)
        var r: List<MediaBrowser.MediaItem> = emptyList()
        val cb = object : MediaBrowser.SubscriptionCallback() {
            override fun onChildrenLoaded(parentId: String, children: MutableList<MediaBrowser.MediaItem>) { r = children; l.countDown() }
            override fun onError(parentId: String) { l.countDown() }
        }
        ins.runOnMainSync { b.subscribe(id, cb) }
        assertTrue("$id lädt nicht", l.await(60, TimeUnit.SECONDS))
        ins.runOnMainSync { b.unsubscribe(id) }
        Log.i("AutoTest", "$id -> ${r.size}: " + r.take(12).joinToString { "${it.description.title} / ${it.description.subtitle} (${it.mediaId}, ${if (it.isPlayable) "spielbar" else "Ordner"})" })
        return r
    }

    private fun wait(what: String, sec: Int = 90, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + sec * 1000
        while (System.currentTimeMillis() < end) { if (ok()) { Log.i("AutoTest", "ok: $what"); return }; Thread.sleep(250) }
        throw AssertionError("Zeitüberschreitung: $what")
    }

    private fun MediaController.title() = metadata?.getString(MediaMetadata.METADATA_KEY_TITLE)
    private fun MediaController.plays() = playbackState?.state == PlaybackState.STATE_PLAYING
    private fun MediaController.log(t: String) = Log.i("AutoTest", "$t: ${title()} | ${metadata?.getString(MediaMetadata.METADATA_KEY_ARTIST)} | ${metadata?.getString(MediaMetadata.METADATA_KEY_ALBUM)} | ${playbackState?.state} ${playbackState?.position}")

    @Test fun browseAndPlay() {
        assertEquals(4, kids(b.root).size)
        val fav = kids("fav").filter { it.isPlayable }
        assertTrue(fav.size > 1)
        val bands = kids("bands")
        assertTrue(bands.any { it.isBrowsable } && bands.any { it.isPlayable })
        assertTrue(kids("air").first().description.title == "Deutsch")
        assertTrue(kids("air|Englisch").isNotEmpty())
        assertTrue(kids("rx").size > 1)
        val band = kids("band|49 m Rundfunk")
        assertTrue(band.size > 2)

        val c = MediaController(ctx, b.sessionToken)
        c.transportControls.playFromMediaId(fav[0].mediaId, null)
        wait("spielt Favorit 1") { c.plays() && c.title() == fav[0].description.title && Radio.state == "hoert" }
        wait("Position läuft") { (c.playbackState?.position ?: 0) > 1500 }
        c.log("Favorit 1")
        wait("Bild") { c.metadata?.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART) != null || c.metadata?.getBitmap(MediaMetadata.METADATA_KEY_ART) != null || c.metadata?.getBitmap(MediaMetadata.METADATA_KEY_DISPLAY_ICON) != null }
        val a = c.playbackState!!.actions
        assertTrue("⏮ ⏭ fehlen", a and PlaybackState.ACTION_SKIP_TO_NEXT != 0L && a and PlaybackState.ACTION_SKIP_TO_PREVIOUS != 0L)
        assertEquals(4, c.playbackState!!.customActions.size)

        // Lenkrad: naechster Favorit, ohne dass der Ton neu anlaeuft
        val pos = c.playbackState!!.position
        c.transportControls.skipToNext()
        wait("⏭ Favorit 2") { Math.abs(Radio.f - fav[1].mediaId!!.split("|")[1].toDouble()) < 0.01 && c.metadata?.getString(MediaMetadata.METADATA_KEY_ARTIST)?.startsWith(freq(Radio.f)) == true }
        c.log("Favorit 2")
        assertTrue("Ton ist neu angelaufen", c.plays() && c.playbackState!!.position >= pos)
        c.transportControls.skipToPrevious()
        wait("⏮ Favorit 1") { c.title() == fav[0].description.title }

        // Pause gibt den Empfaenger frei, Play geht live weiter
        c.transportControls.pause()
        wait("Pause") { c.playbackState?.state == PlaybackState.STATE_PAUSED && !Radio.on }
        assertNotNull(c.metadata)
        Thread.sleep(2000)
        assertEquals("aus", runBlocking { Api.live(ctx.getSharedPreferences("radio", 0).getString("id", "")!!, 0, 0) }.optString("state"))
        c.transportControls.play()
        wait("weiter nach Pause") { c.plays() && Radio.state == "hoert" && (c.playbackState?.position ?: 0) > 500 }

        // aus der Bandliste, dann ⏭ in derselben Liste
        c.transportControls.playFromMediaId(band[1].mediaId, null)
        wait("Sender aus dem Band") { c.plays() && c.title() == band[1].description.title }
        c.transportControls.skipToNext()
        wait("⏭ im Band") { Math.abs(Radio.f - band[2].mediaId!!.split("|")[1].toDouble()) < 0.01 }

        // Knoepfe: Favorit an und aus
        val star = { c.playbackState!!.customActions.last() }
        val n = Radio.favs.size
        c.transportControls.sendCustomAction(star(), null)
        wait("Favorit an") { Radio.favs.size == n + 1 && star().name.startsWith("Aus") }
        c.transportControls.sendCustomAction(star(), null)
        wait("Favorit aus") { Radio.favs.size == n && star().name.startsWith("Zu") }

        c.transportControls.playFromSearch("Shannon Volmet", null)
        wait("Sprachbefehl") { c.plays() && Radio.f == 5505.0 && Radio.mode == "usb" }
        // Medientaste (Lenkrad, Kopfhoerer) kommt vom System
        ins.uiAutomation.executeShellCommand("input keyevent KEYCODE_MEDIA_PAUSE").close()
        wait("Medientaste") { c.playbackState?.state == PlaybackState.STATE_PAUSED }
        c.transportControls.stop()
    }

    /** Aufnehmen, nach Pause laeuft sie weiter, beenden, anhoeren mit Spulen, zurueck zum Direktempfang, loeschen */
    @Test fun record() {
        val c = MediaController(ctx, b.sessionToken)
        c.transportControls.playFromMediaId(kids("fav").first { it.isPlayable }.mediaId, null)
        wait("spielt") { c.plays() && Radio.state == "hoert" }
        val knob = { c.playbackState!!.customActions.first { it.name.startsWith("Auf") && it.name != "Aus" && it.action.endsWith("REC") } }
        assertEquals("Aufnehmen", knob().name.toString())
        c.transportControls.sendCustomAction(knob(), null)
        wait("Aufnahme läuft") { Radio.recAt > 0 && knob().name == "Aufnahme beenden" }
        c.transportControls.pause()
        wait("Pause") { !Radio.on }
        Thread.sleep(6000)
        runBlocking { Radio.loadRecs() }
        val r = Radio.recs.first()
        assertTrue("endet mit der Pause: $r", r.optBoolean("run") && r.optInt("sec") >= 5)
        c.transportControls.sendCustomAction(knob(), null)
        wait("beendet") { Radio.recAt == 0L }
        Thread.sleep(1500)
        val l = kids("rec")
        assertEquals("a|" + r.optString("file"), l[0].mediaId)
        c.transportControls.playFromMediaId(l[0].mediaId, null)
        wait("Aufnahme spielt") { c.plays() && c.title() == l[0].description.title && (c.playbackState?.position ?: 0) > 700 && !Radio.on }
        c.log("Aufnahme")
        assertTrue("Spulen fehlt", c.playbackState!!.actions and PlaybackState.ACTION_SEEK_TO != 0L)
        c.transportControls.pause()
        wait("angehalten") { c.playbackState?.state == PlaybackState.STATE_PAUSED }
        c.transportControls.seekTo(4000)
        wait("gespult") { (c.playbackState?.position ?: 0) in 3500..5000 }
        c.transportControls.play()
        wait("bis zum Ende") { !c.plays() && !Radio.on && (c.playbackState?.position ?: 0) > 5000 }
        c.transportControls.playFromMediaId(kids("fav").first { it.isPlayable }.mediaId, null)
        wait("wieder live") { c.plays() && Radio.on && Radio.state == "hoert" }
        ins.runOnMainSync { Radio.recDel(r.optString("file")) }
        wait("gelöscht") { Radio.recs.none { it.optString("file") == r.optString("file") } }
        c.transportControls.stop()
    }

    /** UKW ueber einen echten OpenWebRX-Empfaenger (-e ukw 1) und zurueck auf Kurzwelle */
    @Test fun ukwPlays() {
        assumeTrue(arg.getString("ukw") != null)
        val c = MediaController(ctx, b.sessionToken)
        c.transportControls.playFromSearch("98 MHz", null)
        wait("UKW") { c.plays() && Radio.ow && Radio.state == "hoert" && Radio.mode == "wfm" && (c.playbackState?.position ?: 0) > 1000 }
        c.log("UKW")
        // Empfaenger wechseln: Frequenz und Betriebsart bleiben, der neue ist auch wirklich eingestellt
        val before = Radio.rxId
        ins.runOnMainSync { Radio.stepReceiver(1) }
        wait("anderer Empfänger") { Radio.state == "hoert" && Radio.rxId.isNotEmpty() && Radio.rxId != before && Radio.host == Radio.rxId }
        assertEquals(98000.0, Radio.f, 0.01); assertEquals("wfm", Radio.mode)
        assertTrue("98 MHz nicht im Bereich ${Radio.lo}–${Radio.hi}", 98000.0 in Radio.lo..Radio.hi)
        // Bandbreite: Auswahl kommt von der Cloud, Filterkanten folgen
        wait("Auswahl der Bandbreite") { Radio.widths.contains(100000) }
        ins.runOnMainSync { Radio.pickWidth(100000) }
        wait("Bandbreite 100 kHz") { Radio.cut == -50.0 to 50.0 }
        ins.runOnMainSync { Radio.pickWidth(0) }
        c.transportControls.playFromMediaId(kids("fav")[0].mediaId, null)
        wait("zurück auf Kurzwelle") { c.plays() && !Radio.ow && Radio.state == "hoert" && Radio.f < 30000 }
        c.transportControls.pause()
    }

    /** Unterwegs: Heimadresse tot, Cloud nur hinter dem Vorschalt-Login. */
    @Test fun awayPlays() {
        val away = arg.getString("away")
        assumeTrue(away != null)
        val home = Prefs.home
        Prefs.home = "http://10.0.2.2:1"; Prefs.away = away!!
        Prefs.gateUser = arg.getString("gate")!!.substringBefore(':'); Prefs.gatePass = arg.getString("gate")!!.substringAfter(':')
        Conn.reset()
        try {
            val c = MediaController(ctx, b.sessionToken)
            c.transportControls.playFromMediaId(kids("fav")[0].mediaId, null)
            wait("spielt unterwegs") { c.plays() && Radio.state == "hoert" && (c.playbackState?.position ?: 0) > 1000 }
            assertFalse(Conn.atHome)
            c.transportControls.pause()
        } finally { Prefs.home = home; Prefs.away = ""; Prefs.gateUser = ""; Prefs.gatePass = ""; Conn.reset() }
    }
}
