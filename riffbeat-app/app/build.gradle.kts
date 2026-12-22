import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Versionsnummer: APP_VERSION in version.properties (Release-Workflow baut bei Aenderung)
val props = Properties().apply { rootProject.file("version.properties").inputStream().use { load(it) } }

android {
    namespace = "de.pagurus.riffbeat"
    compileSdk = 35

    defaultConfig {
        applicationId = "de.pagurus.riffbeat"
        minSdk = 26
        targetSdk = 35
        versionCode = props.getProperty("APP_CODE").toInt()
        versionName = props.getProperty("APP_VERSION")
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    // Derselbe feste Schluessel wie die TV-Apps, damit sich jede Version ueber die alte installieren laesst.
    // Ueberschreibbar per RB_KEYSTORE_FILE / RB_KEYSTORE_PASS / RB_KEY_ALIAS.
    val ks = System.getenv("RB_KEYSTORE_FILE")?.let { file(it) } ?: rootProject.file("../tv-app/signing/pagurus-tv.jks")
    val ksPass = System.getenv("RB_KEYSTORE_PASS") ?: "pagurus-tv"
    signingConfigs {
        create("release") {
            storeFile = ks
            storePassword = ksPass
            keyAlias = System.getenv("RB_KEY_ALIAS") ?: "pagurus"
            keyPassword = ksPass
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.getByName("release")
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
    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.work:work-runtime-ktx:2.9.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-guava:1.9.0")
    implementation("androidx.media3:media3-exoplayer:1.4.1")
    implementation("androidx.media3:media3-exoplayer-hls:1.4.1")
    implementation("androidx.media3:media3-session:1.4.1")

    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
}
