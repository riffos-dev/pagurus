package de.pagurus.tuer

import java.io.InputStream
import java.io.OutputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.URL
import kotlin.concurrent.thread

/**
 * Kleiner Weiterleiter 127.0.0.1:<port> -> Pagurus Cloud (http).
 *
 * Warum: Kamera und Mikrofon (Video-Gegensprechen per WebRTC) gibt die WebView nur Seiten aus einem sicheren
 * Kontext. Die Cloud laeuft im Heimnetz ohne HTTPS; http://127.0.0.1 gilt dagegen als sicher. Die Seite kommt
 * also ueber diesen Weiterleiter, alles andere bleibt gleich: Die Cloud sieht weiterhin die IP des Tablets
 * (Bindung der Wandtafel per IP funktioniert), Long-Polling und POST gehen unveraendert durch.
 *
 * Jede Verbindung: Kopfzeilen lesen, Host auf die Cloud umschreiben, "Connection: close" erzwingen,
 * dann beide Richtungen durchreichen, bis die Cloud schliesst.
 */
class LokalProxy(val ziel: String) {
    private val url = URL(ziel)
    private val host = url.host
    private val port = if (url.port > 0) url.port else 80
    private var server: ServerSocket? = null
    @Volatile var lokalPort = 0
        private set

    val aktiv get() = lokalPort > 0
    fun basis() = "http://127.0.0.1:$lokalPort"

    fun start(): Boolean {
        if (url.protocol != "http") return false            // https ist schon sicher – kein Umweg noetig
        for (p in 8780..8789) {
            try {
                val s = ServerSocket()
                s.reuseAddress = true
                s.bind(InetSocketAddress(InetAddress.getByName("127.0.0.1"), p), 32)
                server = s; lokalPort = p
                break
            } catch (_: Exception) { }
        }
        val s = server ?: return false
        thread(name = "proxy-accept", isDaemon = true) {
            while (!s.isClosed) {
                val c = try { s.accept() } catch (_: Exception) { break }
                thread(name = "proxy-conn", isDaemon = true) { verbindung(c) }
            }
        }
        return true
    }

    fun stop() {
        try { server?.close() } catch (_: Exception) { }
        server = null; lokalPort = 0
    }

    private fun verbindung(c: Socket) {
        var cloud: Socket? = null
        try {
            c.soTimeout = 15_000
            val ein = c.getInputStream()
            val kopf = kopfLesen(ein) ?: return
            c.soTimeout = 0
            val zeilen = kopf.first.split("\r\n").filter { it.isNotEmpty() }
            if (zeilen.isEmpty()) return
            val neu = StringBuilder(zeilen[0]).append("\r\n")
            for (z in zeilen.drop(1)) {
                val k = z.substringBefore(':').trim().lowercase()
                if (k == "host" || k == "connection" || k == "keep-alive" || k == "proxy-connection") continue
                neu.append(z).append("\r\n")
            }
            neu.append("Host: ").append(host).append(if (port != 80) ":$port" else "").append("\r\n")
            neu.append("Connection: close\r\n\r\n")
            val z = Socket()
            z.connect(InetSocketAddress(host, port), 8_000)
            cloud = z
            val zaus = z.getOutputStream()
            zaus.write(neu.toString().toByteArray(Charsets.ISO_8859_1))
            if (kopf.second.isNotEmpty()) zaus.write(kopf.second)       // schon gelesener Teil des Inhalts (POST)
            zaus.flush()
            // Tablet -> Cloud (Rest des POST-Inhalts) nebenher, Cloud -> Tablet bis die Cloud schliesst
            thread(isDaemon = true) { kopieren(ein, zaus); try { z.shutdownOutput() } catch (_: Exception) { } }
            kopieren(z.getInputStream(), c.getOutputStream())
        } catch (_: Exception) {
            if (cloud == null) try {
                c.getOutputStream().write(("HTTP/1.1 502 Bad Gateway\r\nContent-Type: text/plain; charset=utf-8\r\n" +
                    "Connection: close\r\n\r\nCloud nicht erreichbar").toByteArray())
            } catch (_: Exception) { }
        } finally {
            try { cloud?.close() } catch (_: Exception) { }
            try { c.close() } catch (_: Exception) { }
        }
    }

    /** Liest bis zur Leerzeile. Rueckgabe: Kopf (ohne Leerzeile) und bereits mitgelesene Bytes danach. */
    private fun kopfLesen(ein: InputStream): Pair<String, ByteArray>? {
        val buf = ByteArray(16384)
        var n = 0
        while (n < buf.size) {
            val r = ein.read(buf, n, buf.size - n)
            if (r <= 0) return null
            n += r
            for (i in maxOf(0, n - r - 3) until n - 3) {
                if (buf[i] == 13.toByte() && buf[i + 1] == 10.toByte() && buf[i + 2] == 13.toByte() && buf[i + 3] == 10.toByte()) {
                    return String(buf, 0, i, Charsets.ISO_8859_1) to buf.copyOfRange(i + 4, n)
                }
            }
        }
        return null
    }

    private fun kopieren(i: InputStream, o: OutputStream) {
        val b = ByteArray(16384)
        try {
            while (true) {
                val n = i.read(b)
                if (n < 0) break
                o.write(b, 0, n); o.flush()
            }
        } catch (_: Exception) { }
    }
}
