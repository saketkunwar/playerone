#!/bin/bash
# Publish the two Android debug APKs as a GitHub Release, so they can be downloaded without building.
# APKs are git-ignored on purpose (75 MiB of binaries do not belong in the history); a Release holds them instead.
#
#   scripts/release_apks.sh                    # release tag apk-YYYYMMDD from the APKs already built
#   scripts/release_apks.sh v0.1.0-hackathon   # a tag of your choice
#
# Needs the GitHub CLI, logged in once: `gh auth login` (or GH_TOKEN in the environment; never write it in a file).
# Build the APKs first:
#   CAPME:            cd src/android && ./gradlew :app:assembleDebug
#   Garage notebook:  apps/garage-notebook/scripts/build_android.sh
# Both are debug builds signed with the debug key: Android asks to allow installs from this source.
set -euo pipefail

REPO=$(cd "$(dirname "$0")/.." && pwd)
cd "$REPO"
GH=$(command -v gh || echo "$HOME/.local/bin/gh")
TAG=${1:-apk-$(date +%Y%m%d)}
CAPME_APK=$REPO/src/android/app/build/outputs/apk/debug/app-debug.apk
GARAGE_APK=$REPO/apps/garage-notebook/android/app/build/outputs/apk/debug/app-debug.apk

[ -x "$GH" ] || { echo "GitHub CLI not found: install it (https://cli.github.com) or put it in ~/.local/bin" >&2; exit 1; }
"$GH" auth status >/dev/null 2>&1 || { echo "not logged in: run '$GH auth login' once" >&2; exit 1; }
for f in "$CAPME_APK" "$GARAGE_APK"; do
  [ -f "$f" ] || { echo "missing $f: build it first (see the top of this script)" >&2; exit 1; }
done

version() { grep -oE 'versionName *= *"[^"]+"' "$1" | grep -oE '"[^"]+"' | tr -d '"'; }
CAPME_V=$(version "$REPO/src/android/app/build.gradle.kts")
GARAGE_V=$(version "$REPO/apps/garage-notebook/android/app/build.gradle.kts")

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
cp "$CAPME_APK" "$STAGE/capme-android-$CAPME_V-debug.apk"
cp "$GARAGE_APK" "$STAGE/garage-notebook-$GARAGE_V-debug.apk"
( cd "$STAGE" && sha256sum ./*.apk | sed 's#\./##' > SHA256SUMS.txt )

NOTES=$(cat <<EOF
Debug builds of the two Android apps, signed with the debug key.

| File | App | Built |
|---|---|---|
| capme-android-$CAPME_V-debug.apk | CAPME phone client | $(date -r "$CAPME_APK" +%Y-%m-%d) |
| garage-notebook-$GARAGE_V-debug.apk | Garage Lab Notebook | $(date -r "$GARAGE_APK" +%Y-%m-%d) |

Both apps need their backend running and reachable from the phone (for example over Tailscale); see USAGE.md.
Without a backend, use the no-install replay site instead. Check downloads against SHA256SUMS.txt.
EOF
)

if "$GH" release view "$TAG" >/dev/null 2>&1; then
  "$GH" release upload "$TAG" "$STAGE"/*.apk "$STAGE/SHA256SUMS.txt" --clobber
else
  "$GH" release create "$TAG" "$STAGE"/*.apk "$STAGE/SHA256SUMS.txt" --title "Android APKs ($TAG)" --notes "$NOTES"
fi
"$GH" release view "$TAG" --json url --jq .url
