plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
    id("pl.droidsonroids.pitest")
}

// Repo root relative to this module (src/android/app -> repo root).
val repoRoot = rootProject.projectDir.resolve("../..").canonicalFile

android {
    namespace = "com.example"
    compileSdk = 36

    defaultConfig {
        applicationId = "ai.capme.android"
        minSdk = 29
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    buildTypes {
        // The default backend address is not secret. Debug builds read it from the Gradle property
        // `capmeDefaultAddress` (gradle.properties or -PcapmeDefaultAddress=...); release builds have none.
        // The bearer token is never a build input.
        getByName("debug") {
            val address = (project.findProperty("capmeDefaultAddress") as String?).orEmpty().trim()
            require(address.isEmpty() || address.startsWith("https://")) { "capmeDefaultAddress must start with https://" }
            val escaped = address.replace("\\", "\\\\").replace("\"", "\\\"")
            buildConfigField("String", "CAPME_DEFAULT_ADDRESS", "\"$escaped\"")
        }
        getByName("release") {
            buildConfigField("String", "CAPME_DEFAULT_ADDRESS", "\"\"")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    sourceSets {
        getByName("main") {
            // Vendored audio transport compiles unmodified as an extra source set.
            kotlin.directories.add(repoRoot.resolve("transport/audio/android").path)
        }
        getByName("test") {
            kotlin.directories.add(repoRoot.resolve("tests/unit/android").path)
            kotlin.directories.add(repoRoot.resolve("tests/properties/android").path)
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
    val composeBom = platform("androidx.compose:compose-bom:2025.12.01")
    implementation(composeBom)
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.11.0")
    implementation("androidx.core:core-ktx:1.17.0")
    // Needed by vendored transport sources (OkHttp, Retrofit, Moshi, coroutines, org.webrtc).
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.squareup.moshi:moshi:1.15.2")
    // Includes KotlinJsonAdapterFactory (reflection); kotlin-reflect comes transitively.
    implementation("com.squareup.moshi:moshi-kotlin:1.15.2")
    implementation("com.squareup.retrofit2:retrofit:2.11.0")
    implementation("com.squareup.retrofit2:converter-moshi:2.11.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    // Provides the org.webrtc package imported by BridgeRtcClient.kt.
    implementation("io.getstream:stream-webrtc-android:1.3.10")
    // Activity Recognition Transition API (task 24.1).
    implementation("com.google.android.gms:play-services-location:21.3.0")
    testImplementation("io.kotest:kotest-runner-junit5:5.9.1")
    testImplementation("io.kotest:kotest-assertions-core:5.9.1")
    testImplementation("io.kotest:kotest-property:5.9.1")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
    // Compose UI tests inside the app process (task 34.2); `adb shell input` is refused on the test phone.
    androidTestImplementation(composeBom)
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    // Registers the plain ComponentActivity that createAndroidComposeRule<ComponentActivity>() starts.
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}
