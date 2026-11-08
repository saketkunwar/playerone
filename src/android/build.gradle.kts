// Version pins (resolved against Gradle 9.3.1):
//  - AGP 9.1.1: newest AGP line whose minimum Gradle is 9.3.1 (9.2+ needs Gradle 9.4.1+).
//    AGP 9 has built-in Kotlin, so org.jetbrains.kotlin.android is NOT applied.
//  - Kotlin / Compose compiler plugin 2.2.21: AGP 9.1 depends on KGP 2.2.10 at runtime.
plugins {
    id("com.android.application") version "9.1.1" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.2.21" apply false
    id("pl.droidsonroids.pitest") version "0.3.0" apply false
}
