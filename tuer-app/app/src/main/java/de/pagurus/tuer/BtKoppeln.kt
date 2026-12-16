package de.pagurus.tuer

import android.annotation.SuppressLint
import android.app.AlertDialog
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothClass
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.widget.ArrayAdapter
import android.widget.Toast

/**
 * Bluetooth-Lautsprecher fuers Radio koppeln, ohne den Kiosk zu verlassen:
 * zeigt gekoppelte und gefundene Geraete, Antippen = koppeln bzw. verbinden.
 * Rechte (Geraete in der Naehe) erteilt sich die App als Device Owner selbst.
 */
@SuppressLint("MissingPermission")
class BtKoppeln(private val a: MainActivity) {
    private val ui = Handler(Looper.getMainLooper())
    private val bt: BluetoothAdapter? = (a.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager)?.adapter
    private val gefunden = LinkedHashMap<String, BluetoothDevice>()
    private var dlg: AlertDialog? = null
    private var adapter: ArrayAdapter<String>? = null
    private var liste = listOf<BluetoothDevice>()
    private var a2dp: BluetoothProfile? = null
    private var status = ""
    private var kopf: android.widget.TextView? = null

    private val rx = object : BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) {
            when (i.action) {
                BluetoothDevice.ACTION_FOUND -> {
                    val d: BluetoothDevice? = if (Build.VERSION.SDK_INT >= 33)
                        i.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE, BluetoothDevice::class.java)
                        else @Suppress("DEPRECATION") i.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE)
                    if (d != null && !d.name.isNullOrBlank()) gefunden[d.address] = d
                }
                BluetoothAdapter.ACTION_DISCOVERY_FINISHED -> status = "Suche beendet – „Neu suchen“ für einen weiteren Durchgang"
                BluetoothDevice.ACTION_BOND_STATE_CHANGED -> {
                    val s = i.getIntExtra(BluetoothDevice.EXTRA_BOND_STATE, -1)
                    if (s == BluetoothDevice.BOND_BONDED) {
                        val d: BluetoothDevice? = if (Build.VERSION.SDK_INT >= 33)
                            i.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE, BluetoothDevice::class.java)
                            else @Suppress("DEPRECATION") i.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE)
                        if (d != null) ui.postDelayed({ if (!verbunden(d)) verbinden(d); neu() }, 1500)
                    }
                    status = when (s) { BluetoothDevice.BOND_BONDING -> "Kopple …"; BluetoothDevice.BOND_BONDED -> "Gekoppelt – verbinde …"; else -> "Koppeln abgebrochen" }
                }
                BluetoothAdapter.ACTION_STATE_CHANGED -> if (bt?.isEnabled == true) suchen()
            }
            neu()
        }
    }

    fun zeigen() {
        if (bt == null) { Toast.makeText(a, "Dieses Tablet hat kein Bluetooth", Toast.LENGTH_LONG).show(); return }
        Kiosk.btErlauben(a)
        if (!rechte()) {
            if (Build.VERSION.SDK_INT >= 31) try {
                a.requestPermissions(arrayOf(android.Manifest.permission.BLUETOOTH_SCAN, android.Manifest.permission.BLUETOOTH_CONNECT), 8)
            } catch (_: Exception) { }
            Toast.makeText(a, "Bluetooth-Recht fehlt – bitte erlauben und noch einmal tippen", Toast.LENGTH_LONG).show()
            return
        }
        val f = IntentFilter().apply {
            addAction(BluetoothDevice.ACTION_FOUND); addAction(BluetoothAdapter.ACTION_DISCOVERY_FINISHED)
            addAction(BluetoothDevice.ACTION_BOND_STATE_CHANGED); addAction(BluetoothAdapter.ACTION_STATE_CHANGED)
        }
        if (Build.VERSION.SDK_INT >= 33) a.registerReceiver(rx, f, Context.RECEIVER_EXPORTED) else a.registerReceiver(rx, f)
        try {
            bt.getProfileProxy(a, object : BluetoothProfile.ServiceListener {
                override fun onServiceConnected(p: Int, proxy: BluetoothProfile) { a2dp = proxy; neu() }
                override fun onServiceDisconnected(p: Int) { a2dp = null }
            }, BluetoothProfile.A2DP)
        } catch (_: Exception) { }
        adapter = ArrayAdapter(a, android.R.layout.simple_list_item_1, mutableListOf<String>())
        kopf = android.widget.TextView(a).apply { textSize = 18f; setPadding(48, 36, 48, 12) }
        dlg = AlertDialog.Builder(a).setCustomTitle(kopf)
            .setAdapter(adapter) { _, _ -> }
            .setPositiveButton("Fertig", null)
            .setNeutralButton("Neu suchen", null)
            .setOnDismissListener { ende() }
            .create()
        dlg!!.setOnShowListener {
            dlg!!.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener { suchen() }
            dlg!!.listView.setOnItemClickListener { _, _, pos, _ -> liste.getOrNull(pos)?.let { tippen(it) } }
        }
        dlg!!.show()
        if (!bt.isEnabled) {
            status = "Schalte Bluetooth ein …"
            @Suppress("DEPRECATION") val ok = try { bt.enable() } catch (_: Exception) { false }
            if (!ok) status = "Bluetooth ist aus – im Admin-Menü „Bluetooth-Einstellungen“ einschalten"
        } else suchen()
        neu()
    }

    private fun rechte() = Build.VERSION.SDK_INT < 31 ||
        (a.checkSelfPermission(android.Manifest.permission.BLUETOOTH_SCAN) == android.content.pm.PackageManager.PERMISSION_GRANTED &&
         a.checkSelfPermission(android.Manifest.permission.BLUETOOTH_CONNECT) == android.content.pm.PackageManager.PERMISSION_GRANTED)

    private fun suchen() {
        try { bt?.cancelDiscovery(); if (bt?.startDiscovery() == true) status = "Suche Geräte … Lautsprecher in den Koppelmodus bringen" } catch (_: Exception) { }
        neu()
    }

    private fun verbunden(d: BluetoothDevice) = try { a2dp?.getConnectionState(d) == BluetoothProfile.STATE_CONNECTED } catch (_: Exception) { false }

    private fun audio(d: BluetoothDevice) = try { d.bluetoothClass?.majorDeviceClass == BluetoothClass.Device.Major.AUDIO_VIDEO } catch (_: Exception) { false }

    private fun neu() = ui.post {
        val ad = adapter ?: return@post
        val gek = (bt?.bondedDevices ?: emptySet()).sortedWith(compareBy({ !verbunden(it) }, { !audio(it) }, { it.name ?: "" }))
        val neu = gefunden.values.filter { g -> gek.none { it.address == g.address } }.sortedWith(compareBy({ !audio(it) }, { it.name ?: "" }))
        liste = gek + neu
        ad.clear()
        ad.addAll(liste.map { d ->
            val n = d.name ?: d.address
            when {
                d.bondState == BluetoothDevice.BOND_BONDED && verbunden(d) -> "🔊  $n  ·  verbunden"
                d.bondState == BluetoothDevice.BOND_BONDED -> "🔗  $n  ·  gekoppelt – tippen zum Verbinden"
                d.bondState == BluetoothDevice.BOND_BONDING -> "⏳  $n  ·  kopple …"
                else -> (if (audio(d)) "🎵  " else "•  ") + "$n  ·  tippen zum Koppeln"
            }
        })
        ad.notifyDataSetChanged()
        kopf?.text = "Bluetooth-Lautsprecher" + if (status.isNotEmpty()) "\n$status" else ""
    }

    private fun tippen(d: BluetoothDevice) {
        try { bt?.cancelDiscovery() } catch (_: Exception) { }
        if (d.bondState != BluetoothDevice.BOND_BONDED) {
            status = if (d.createBond()) "Kopple mit ${d.name} …" else "Koppeln nicht möglich"
        } else if (!verbunden(d)) {
            // Verbinden ist bei Android eine System-Funktion; die meisten Lautsprecher verbinden sich nach dem
            // Einschalten von selbst mit dem zuletzt gekoppelten Geraet. Versuch ueber die (versteckte) A2DP-Methode:
            status = if (verbinden(d)) "Verbinde mit ${d.name} …" else "Lautsprecher aus- und wieder einschalten – er verbindet sich dann selbst"
        } else status = "${d.name} ist verbunden – Radio spielt dort"
        neu()
    }

    private fun verbinden(d: BluetoothDevice) =
        try { a2dp?.javaClass?.getMethod("connect", BluetoothDevice::class.java)?.invoke(a2dp, d) == true } catch (_: Exception) { false }

    private fun ende() {
        try { bt?.cancelDiscovery() } catch (_: Exception) { }
        try { a.unregisterReceiver(rx) } catch (_: Exception) { }
        try { a2dp?.let { bt?.closeProfileProxy(BluetoothProfile.A2DP, it) } } catch (_: Exception) { }
        a2dp = null; dlg = null; adapter = null; kopf = null
    }
}
