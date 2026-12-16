import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Versionsnummer: TUER_VERSION in version.properties (Workflow baut bei Aenderung ein Release)
val props = Properties().apply { rootProject.file("version.properties").inputStream().use { load(it) } }

android {
    namespace = "de.pagurus.tuer"
    compileSdk = 35

    defaultConfig {
        applicationId = "de.pagurus.tuer"
        minSdk = 23
        targetSdk = 35
        versionCode = props.getProperty("TUER_CODE").toInt()
        versionName = props.getProperty("TUER_VERSION")
    }

    // Gleicher fester Schluessel wie TV- und Gast-App (tv-app/signing/pagurus-tv.jks)
    val ks = System.getenv("TV_KEYSTORE_FILE")?.let { file(it) } ?: rootProject.file("../tv-app/signing/pagurus-tv.jks")
    val ksPass = System.getenv("TV_KEYSTORE_PASS") ?: "pagurus-tv"
    signingConfigs {
        if (ks.exists()) {
            create("release") {
                storeFile = ks
                storePassword = ksPass
                keyAlias = System.getenv("TV_KEY_ALIAS") ?: "pagurus"
                keyPassword = ksPass
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.findByName("release") ?: signingConfigs.getByName("debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { buildConfig = true }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    // Internetradio (MP3/AAC/HLS-Streams, Liedtitel aus ICY-Metadaten)
    implementation("androidx.media3:media3-exoplayer:1.4.1")
    implementation("androidx.media3:media3-exoplayer-hls:1.4.1")
}
