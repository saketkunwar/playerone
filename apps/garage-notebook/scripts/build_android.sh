#!/usr/bin/env bash
# Build the debug APK from this folder, offline, with the Gradle cache and the debug key kept in this folder.
#   scripts/build_android.sh            build only
#   scripts/build_android.sh install    build, then install on the phone that adb lists
# Keep using the same .android-home/debug.keystore: a different key cannot update the installed app.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
export JAVA_HOME=/home/mutagen/android/jdk-17.0.21+9
export ANDROID_HOME=/home/mutagen/android/sdk ANDROID_SDK_ROOT=/home/mutagen/android/sdk
export GRADLE_USER_HOME="$here/.gradle-home" ANDROID_USER_HOME="$here/.android-home"
cd "$here/android"
/home/mutagen/.gradle/wrapper/dists/gradle-8.2-bin/gradle-8.2/bin/gradle --offline --no-daemon :app:assembleDebug
apk="$here/android/app/build/outputs/apk/debug/app-debug.apk"
echo "Built $apk"
if [ "${1:-}" = "install" ]; then
  /home/mutagen/android/sdk/platform-tools/adb install -r "$apk"
fi
