---
inclusion: fileMatch
fileMatchPattern: "src/android/**/*.kt"
---

# Android_App conventions

Source: design.md (Technology Stack, Android package constraint, D-9, Repository layout). Only rules stated there are listed.

- Kotlin 2, Jetpack Compose, OkHttp, Moshi, Room.
- Property tests use Kotest property testing. Gradle reads tests from `tests/unit/android` and `tests/properties/android`.
- Package constraint: the Kotlin namespace is `com.example` and the application id is `ai.capme.android`. CAPME code goes under `com.example.capme.*`.
- The app must provide `com.example.MainActivity` and `com.example.ui.call.IncomingCallActivity`, because the vendored sources reference them.
- The vendored `transport/audio/android` directory is an extra source set and compiles unmodified. It changes only in the one task tagged `transport-layer` (D-9).
- The code must pass `./gradlew :app:compileDebugKotlin`.
