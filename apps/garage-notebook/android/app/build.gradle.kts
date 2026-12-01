plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.garagelab.notebook"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.garagelab.notebook"
        minSdk = 26
        targetSdk = 34
        versionCode = 5
        versionName = "0.4.0"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }
}

// No third-party libraries on purpose: the client only uses Android platform APIs
// (speech, text-to-speech, tones, HTTP). All notebook logic stays on the Python server.
