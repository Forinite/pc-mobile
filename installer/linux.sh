#!/usr/bin/env bash
# Builds a .deb and a .tar.gz (with install.sh) from pc/dist/<Exe>.   installer/linux.sh <Exe> "<App name>" <version> <build>
set -euo pipefail
EXE=$1 NAME=$2 VER=$3 BUILD=$4
PKG=$(echo "$EXE" | tr '[:upper:]' '[:lower:]')
ROOT=$(cd "$(dirname "$0")/.." && pwd); OUT=$ROOT/out; W=$(mktemp -d); mkdir -p "$OUT"

desktop() { printf '[Desktop Entry]\nType=Application\nName=%s\nExec="%s"\nIcon=%s\nCategories=Utility;\nStartupWMClass=%s\n' "$NAME" "$1" "$2" "$EXE"; }

D=$W/deb; mkdir -p "$D/DEBIAN" "$D/opt/$PKG" "$D/usr/bin" "$D/usr/share/applications" "$D/usr/share/icons/hicolor/512x512/apps"
cp -a "$ROOT/pc/dist/$EXE/." "$D/opt/$PKG/"; cp "$ROOT/pc/dist/PCMCP" "$D/opt/$PKG/"
ln -s "/opt/$PKG/$EXE" "$D/usr/bin/$PKG"
if [ "$EXE" = PCPilot ]; then cp "$ROOT/pc/dist/pilot" "$D/opt/$PKG/"; ln -s "/opt/$PKG/pilot" "$D/usr/bin/pilot"; fi      # the terminal command
cp "$ROOT/assets/icon-512.png" "$D/usr/share/icons/hicolor/512x512/apps/$PKG.png"
desktop "/opt/$PKG/$EXE" "$PKG" > "$D/usr/share/applications/$PKG.desktop"
cat > "$D/DEBIAN/control" <<C
Package: $PKG
Version: $VER.$BUILD
Architecture: amd64
Maintainer: Forinite <noreply@github.com>
Section: utils
Priority: optional
Depends: libc6, libx11-6, xclip
Recommends: wmctrl, xdotool, git
Description: $NAME
 Control this computer from your phone. Needs an X11 (Xorg) session.
C
chmod -R go-w "$D"
dpkg-deb --root-owner-group --build "$D" "$OUT/$EXE-$VER-linux-amd64.deb"

T=$W/$PKG; mkdir -p "$T/app"; cp -a "$ROOT/pc/dist/$EXE/." "$T/app/"; cp "$ROOT/pc/dist/PCMCP" "$T/app/"; cp "$ROOT/assets/icon-512.png" "$T/app/icon.png"
if [ "$EXE" = PCPilot ]; then cp "$ROOT/pc/dist/pilot" "$T/app/"; fi
cat > "$T/install.sh" <<I
#!/usr/bin/env bash
# Installs $NAME for the current user (no root needed). Remove it again with:  ./install.sh --remove
set -e
DIR="\$HOME/.local/opt/$PKG"; BIN="\$HOME/.local/bin/$PKG"; DSK="\$HOME/.local/share/applications/$PKG.desktop"
if [ "\${1:-}" = "--remove" ]; then [ "\$(readlink "\$HOME/.local/bin/pilot")" = "\$DIR/pilot" ] && rm -f "\$HOME/.local/bin/pilot"; rm -rf "\$DIR"; rm -f "\$BIN" "\$DSK" "\$HOME/.config/autostart/$PKG.desktop"; echo "Removed (your settings were kept)."; exit 0; fi
cd "\$(dirname "\$0")"
rm -rf "\$DIR"; mkdir -p "\$DIR" "\$(dirname "\$BIN")" "\$(dirname "\$DSK")"
cp -a app/. "\$DIR/"; ln -sf "\$DIR/$EXE" "\$BIN"
if [ -x "\$DIR/pilot" ]; then
  P="\$HOME/.local/bin/pilot"
  if [ ! -e "\$P" ] || [ "\$(readlink "\$P")" = "\$DIR/pilot" ]; then ln -sf "\$DIR/pilot" "\$P"; else echo "Note: \$P exists already and was left alone."; fi
fi
printf '[Desktop Entry]\nType=Application\nName=$NAME\nExec="%s"\nIcon=%s\nCategories=Utility;\n' "\$DIR/$EXE" "\$DIR/icon.png" > "\$DSK"
command -v xclip >/dev/null || echo "Note: install xclip for copy and paste (your package manager has it)."
command -v wmctrl >/dev/null || echo "Note: install wmctrl and xdotool for the window commands."
echo "Installed. Start it from the applications menu, or run: $PKG"
I
chmod +x "$T/install.sh"
tar -C "$W" -czf "$OUT/$EXE-$VER-linux-x86_64.tar.gz" "$PKG"
