# Device-Admin-Receiver wird per Name aus dem Manifest/adb angesprochen
-keep class de.pagurus.tuer.AdminReceiver
# JavaScript-Schnittstelle der Webseite (window.TuerApp)
-keepclassmembers class de.pagurus.tuer.JsBridge { @android.webkit.JavascriptInterface <methods>; }
