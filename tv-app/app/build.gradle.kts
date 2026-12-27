import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Versionsnummer: TV_VERSION in version.properties (Release-Workflow baut bei Aenderung)
val props = Properties().apply { rootProject.file("version.properties").inputStream().use { load(it) } }
val tvVersion: String = props.getProperty("TV_VERSION")
val tvCode: Int = props.getProperty("TV_CODE").toInt()
val ctrlVersion: String = props.getProperty("CTRL_VERSION")
val ctrlCode: Int = props.getProperty("CTRL_CODE").toInt()
val rbVersion: String = props.getProperty("RB_VERSION")
val rbCode: Int = props.getProperty("RB_CODE").toInt()
val sdrVersion: String = props.getProperty("SDR_VERSION")
val sdrCode: Int = props.getProperty("SDR_CODE").toInt()
val rsVersion: String = props.getProperty("RS_VERSION")
val rsCode: Int = props.getProperty("RS_CODE").toInt()

android {
    namespace = "de.pagurus.tv"
    compileSdk = 35

    defaultConfig {
        applicationId = "de.pagurus.tv"
        minSdk = 23
        targetSdk = 35
        buildConfigField("boolean", "SDR", "false")
        buildConfigField("boolean", "STREAM", "false")
    }

    // Apps aus einem Code: "status" = RiffControl, "control" = letzte Version von "Licht & Rollos" (verweist auf RiffControl)
    flavorDimensions += "app"
    productFlavors {
        create("status") {
            dimension = "app"
            applicationId = "de.pagurus.tv"
            versionCode = tvCode
            versionName = tvVersion
            buildConfigField("boolean", "CONTROL", "false")
            buildConfigField("boolean", "MUSIK", "false")
        }
        create("control") {
            dimension = "app"
            applicationId = "de.pagurus.tv.schalten"
            versionCode = ctrlCode
            versionName = ctrlVersion
            buildConfigField("boolean", "CONTROL", "true")
            buildConfigField("boolean", "MUSIK", "false")
        }
        // RiffBeat: nur der Musik-Player (spielt auf dem Fernseher selbst)
        create("riffbeat") {
            dimension = "app"
            applicationId = "de.pagurus.tv.riffbeat"
            versionCode = rbCode
            versionName = rbVersion
            buildConfigField("boolean", "CONTROL", "false")
            buildConfigField("boolean", "MUSIK", "true")
        }
        // RiffSDR: Kurzwelle ueber oeffentliche Empfaenger (Cloud-Plugin RIFFSDR)
        create("riffsdr") {
            dimension = "app"
            applicationId = "de.pagurus.tv.riffsdr"
            versionCode = sdrCode
            versionName = sdrVersion
            buildConfigField("boolean", "CONTROL", "false")
            buildConfigField("boolean", "MUSIK", "false")
            buildConfigField("boolean", "SDR", "true")
        }
        // RiffStream: Videos aus einem Ordner als Fernsehprogramm (Cloud-Plugin RIFFSTREAM)
        create("riffstream") {
            dimension = "app"
            applicationId = "de.pagurus.tv.riffstream"
            versionCode = rsCode
            versionName = rsVersion
            buildConfigField("boolean", "CONTROL", "false")
            buildConfigField("boolean", "MUSIK", "false")
            buildConfigField("boolean", "STREAM", "true")
        }
    }

    // Fester Signierschluessel (signing/pagurus-tv.jks), damit sich jede Version ueber die alte installieren
    // laesst. Ueberschreibbar per TV_KEYSTORE_FILE / TV_KEYSTORE_PASS / TV_KEY_ALIAS.
    val ks = System.getenv("TV_KEYSTORE_FILE")?.let { file(it) } ?: rootProject.file("signing/pagurus-tv.jks")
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
    buildFeatures { compose = true; buildConfig = true }
}

dependencies {
    val bom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(bom)
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.tv:tv-material:1.0.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("androidx.media3:media3-exoplayer:1.4.1")
    implementation("androidx.media3:media3-session:1.4.1")
}
