plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// GitHub Actions gives every build a higher run number. Android only accepts an update over an installed app if
// (1) the new APK is signed with the SAME key and (2) its versionCode is HIGHER. Both are handled here.
val runNumber = (System.getenv("GITHUB_RUN_NUMBER") ?: "0").toIntOrNull() ?: 0

android {
    namespace = "com.example.pcremote"
    compileSdk = 34

    signingConfigs {
        // One fixed key kept in the repo (android/keystore). Without it every CI build is signed with a fresh random
        // debug key, and Android refuses to update the app ("conflicts with an existing package").
        create("shared") {
            storeFile = file("../keystore/pcremote.jks")
            storePassword = "pcremote-mvp"
            keyAlias = "pcremote"
            keyPassword = "pcremote-mvp"
        }
    }

    defaultConfig {
        applicationId = "com.example.pcremote2"   // different from the old app, so both can be installed and neither sees the other's saved data
        minSdk = 24
        targetSdk = 34
        versionCode = 100 + runNumber
        versionName = "0.17.$runNumber"
    }
    buildTypes {
        getByName("debug") { signingConfig = signingConfigs.getByName("shared") }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    // QR decoding for the pairing scanner (pure Java, no Google Play services needed). The camera itself is the platform's own.
    implementation("com.google.zxing:core:3.5.3")
}
