plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("pl.droidsonroids.pitest")
}

// Repo root relative to this module (src/android/app -> repo root).
val repoRoot = rootProject.projectDir.resolve("../..").canonicalFile

android {
    namespace = "com.example"
    compileSdk = 34

    defaultConfig {
        applicationId = "ai.capme.android"
        minSdk = 29
        targetSdk = 34
        versionCode = 1
        versionName = "0.1.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildFeatures {
        compose = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    sourceSets {
        getByName("main") {
            // Vendored audio transport compiles unmodified as an extra source set.
            kotlin.srcDir(repoRoot.resolve("transport/audio/android"))
        }
        getByName("test") {
            kotlin.srcDir(repoRoot.resolve("tests/unit/android"))
            kotlin.srcDir(repoRoot.resolve("tests/properties/android"))
        }
    }

    testOptions {
        unitTests.all { it.useJUnitPlatform() }
    }
}

kotlin {
    jvmToolchain(17)
}

pitest {
    targetClasses.set(listOf("com.example.capme.*"))
    pitestVersion.set("1.16.1")
    junit5PluginVersion.set("1.2.1")
    threads.set(2)
    outputFormats.set(listOf("XML", "HTML"))
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.09.00")
    implementation(composeBom)
    implementation("androidx.compose.ui:ui:1.7.0")
    implementation("androidx.compose.material3:material3:1.3.0")
    implementation("androidx.activity:activity-compose:1.9.2")
    implementation("androidx.core:core-ktx:1.13.1")

    // Needed by vendored transport sources.
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.squareup.moshi:moshi:1.15.1")
    implementation("com.squareup.moshi:moshi-kotlin:1.15.1")
    implementation("com.squareup.retrofit2:retrofit:2.11.0")
    implementation("com.squareup.retrofit2:converter-moshi:2.11.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.2")
    implementation("io.getstream:stream-webrtc-android:1.1.3")

    testImplementation("io.kotest:kotest-runner-junit5:5.9.1")
    testImplementation("io.kotest:kotest-assertions-core:5.9.1")
    testImplementation("io.kotest:kotest-property:5.9.1")
}
