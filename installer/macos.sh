#!/usr/bin/env bash
# Builds a .dmg from pc/dist/<Exe>.app.   installer/macos.sh <Exe> "<App name>" <version> <build> <arch>
set -euo pipefail
EXE=$1 NAME=$2 VER=$3 BUILD=$4 ARCH=$5
ROOT=$(cd "$(dirname "$0")/.." && pwd); OUT=$ROOT/out; W=$(mktemp -d); mkdir -p "$OUT" "$W/dmg"
APP="$W/dmg/$NAME.app"; ditto "$ROOT/pc/dist/$EXE.app" "$APP"; cp "$ROOT/pc/dist/PCMCP" "$APP/Contents/MacOS/PCMCP"
[ "$EXE" != PCPilot ] || cp "$ROOT/pc/dist/pilot" "$APP/Contents/MacOS/pilot"
P="$APP/Contents/Info.plist"; pb() { /usr/libexec/PlistBuddy -c "$1" "$P"; }
pb "Set :CFBundleShortVersionString $VER.$BUILD"
pb "Add :NSAppleEventsUsageDescription string '$NAME uses this for the window list and the volume.'" || true
pb "Add :LSMinimumSystemVersion string 11.0" 2>/dev/null || true
codesign --force --deep -s - "$APP"          # signed for this machine type only (no paid Apple certificate), see the text file
codesign --verify --deep "$APP"
ln -s /Applications "$W/dmg/Applications"
cat > "$W/dmg/READ ME FIRST.txt" <<T
1. Drag "$NAME" into Applications.
2. Open it. macOS says it cannot check the app, because it is not signed with a paid Apple certificate:
   System Settings > Privacy & Security > scroll down > "Open Anyway".
3. Allow "$NAME" under Privacy & Security > Screen Recording AND > Accessibility, then start it again.
   Without them it cannot see the screen or press keys. After an update macOS may ask for both again.
T
[ "$EXE" != PCPilot ] || cat >> "$W/dmg/READ ME FIRST.txt" <<T
4. For the command "pilot" in the Terminal, run this once:
   sudo mkdir -p /usr/local/bin && sudo ln -sf "/Applications/$NAME.app/Contents/MacOS/pilot" /usr/local/bin/pilot
T
hdiutil create -volname "$NAME" -srcfolder "$W/dmg" -ov -format UDZO "$OUT/$EXE-$VER-macos-$ARCH.dmg"
