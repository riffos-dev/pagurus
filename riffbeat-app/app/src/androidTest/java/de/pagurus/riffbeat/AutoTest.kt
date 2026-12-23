// SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 D.Koch – RiffOS
package de.pagurus.riffbeat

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
 * mit Navidrome: am instrument -e cloud http://10.0.2.2:8080 -e pass … (ohne „cloud“ wird uebersprungen).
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
        Prefs.qHome = arg.getString("q") ?: "192"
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
        Log.i("AutoTest", "$id -> " + r.joinToString { "${it.description.title} (${it.mediaId}, ${if (it.isPlayable) "spielbar" else "Ordner"})" })
        return r
    }

    /** Alben ueber die Kuenstler: „Neue Alben“ zeigt nur vollstaendige LPs, die Testalben haben drei Titel. */
    private fun albums() = kids("letters|artists").flatMap { kids(it.mediaId!!) }.flatMap { kids(it.mediaId!!) }.filter { it.mediaId!!.startsWith("f|album|") }

    private fun wait(what: String, sec: Int = 90, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + sec * 1000
        while (System.currentTimeMillis() < end) { if (ok()) return; Thread.sleep(250) }
        throw AssertionError("Zeitüberschreitung: $what")
    }

    @Test fun browseAndPlay() {
        assertEquals(4, kids(b.root).size)
        val album = albums().first()
        val single = kids(kids("letters|singles").first().mediaId!!)
        assertTrue(single.isNotEmpty() && single.all { it.isPlayable })
        assertTrue(kids("lib").any { it.mediaId == "letters|singles" })
        assertTrue(kids("f|radio|").isNotEmpty())
        // Cover muss ein anderer Prozess (Android Auto) ueber content:// lesen koennen
        ctx.contentResolver.openInputStream(album.description.iconUri!!)!!.use { assertTrue(it.readBytes().size > 500) }

        val tracks = kids(album.mediaId!!)
        val c = MediaController(ctx, b.sessionToken)
        c.transportControls.playFromMediaId(tracks.first { it.isPlayable && it.mediaId!!.startsWith("p|track") }.mediaId, null)
        wait("spielt") { c.playbackState?.state == PlaybackState.STATE_PLAYING && (c.playbackState?.position ?: 0) >= 0 && c.metadata != null }
        assertEquals("Stück 1", c.metadata!!.getString(MediaMetadata.METADATA_KEY_TITLE))
        assertEquals(47_000L, c.metadata!!.getLong(MediaMetadata.METADATA_KEY_DURATION))
        assertEquals(3, c.queue?.size)
        wait("Coverbild") { c.metadata?.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART) != null || c.metadata?.getBitmap(MediaMetadata.METADATA_KEY_ART) != null }

        // Spulen, dann von selbst zum naechsten Titel
        c.transportControls.seekTo(43_000)
        wait("Spulen") { (c.playbackState?.position ?: 0) >= 43_000 || c.metadata?.getString(MediaMetadata.METADATA_KEY_TITLE) == "Stück 2" }
        wait("nächster Titel") { c.metadata?.getString(MediaMetadata.METADATA_KEY_TITLE) == "Stück 2" && c.playbackState?.state == PlaybackState.STATE_PLAYING }
        c.transportControls.pause()
        wait("Pause") { c.playbackState?.state == PlaybackState.STATE_PAUSED }
        assertNotNull(c.playbackState?.customActions?.firstOrNull())          // Zufall

        c.transportControls.playFromSearch("Album Zeta Trio", null)
        wait("Sprachsuche") { c.metadata?.getString(MediaMetadata.METADATA_KEY_ARTIST) == "Zeta Trio" && c.playbackState?.state == PlaybackState.STATE_PLAYING }
        // Medientaste (Lenkrad, Kopfhoerer) kommt vom System
        ins.uiAutomation.executeShellCommand("input keyevent KEYCODE_MEDIA_PAUSE").close()
        wait("Medientaste") { c.playbackState?.state == PlaybackState.STATE_PAUSED }
    }

    /** Unterwegs: Heimadresse tot, Cloud nur hinter dem Vorschalt-Login (-e away … -e gate Name:Passwort). */
    @Test fun awayPlays() {
        val away = arg.getString("away")
        assumeTrue(away != null)
        val home = Prefs.home
        Prefs.home = "http://10.0.2.2:1"; Prefs.away = away!!; Prefs.qAway = "128"
        Prefs.gateUser = arg.getString("gate")!!.substringBefore(':'); Prefs.gatePass = arg.getString("gate")!!.substringAfter(':')
        Conn.reset()
        try {
            val al = albums().last()
            val c = MediaController(ctx, b.sessionToken)
            c.transportControls.playFromMediaId("p|track|" + al.mediaId!!.removePrefix("f|album|") + ":2", null)
            wait("spielt unterwegs") { c.playbackState?.state == PlaybackState.STATE_PLAYING && c.metadata?.getString(MediaMetadata.METADATA_KEY_TITLE) == "Stück 3" }
            c.transportControls.stop()
        } finally { Prefs.home = home; Prefs.away = ""; Prefs.gateUser = ""; Prefs.gatePass = ""; Conn.reset() }
    }

    @Test fun offlinePlays() {
        val al = albums().first()
        val key = al.mediaId!!.removePrefix("f|album|")
        runBlocking {
            Offline.add(key, "Test", "", "")
            wait("Download") { Offline.get(key)?.done == true }
        }
        Prefs.home = "http://10.0.2.2:1"; Conn.reset()                         // Cloud weg
        assertEquals("Test", kids("offline").first().description.title)
        val c = MediaController(ctx, b.sessionToken)
        c.transportControls.playFromMediaId("p|track|$key:1", null)
        wait("spielt ohne Cloud") { c.playbackState?.state == PlaybackState.STATE_PLAYING && c.metadata?.getString(MediaMetadata.METADATA_KEY_TITLE) == "Stück 2" }
        c.transportControls.stop()
        runBlocking { Offline.remove(key) }
        assertEquals(0L, Offline.bytes())
    }
}
