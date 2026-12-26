#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
OS="$(uname -s)"

need() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "Need $1 in PATH."
    exit 1
  }
}

need python3
need curl
if ! python3 -m venv --help >/dev/null 2>&1; then
  echo "python3 cannot create a virtual environment."
  echo "On Debian/Ubuntu install it with: sudo apt install python3-venv python3-pip"
  exit 1
fi

if [[ "$OS" == "Darwin" ]]; then
  DEST="$HOME/Library/Application Support/Espanso Snippets/app"
  APP_DIR="$HOME/Applications/Espanso Snippets.app"
elif [[ "$OS" == "Linux" ]]; then
  DEST="${XDG_DATA_HOME:-$HOME/.local/share}/espanso-snippets"
  APP_DIR=""
else
  echo "Supported systems: macOS and Linux."
  exit 1
fi

mkdir -p "$DEST" "$HOME/.local/bin"
if command -v rsync >/dev/null 2>&1; then
  rsync -a --delete \
    --exclude '.venv' \
    --exclude '__pycache__' \
    --exclude '.git' \
    "$ROOT/" "$DEST/"
else
  rm -rf "$DEST"
  mkdir -p "$DEST"
  tar -C "$ROOT" --exclude '.venv' --exclude '__pycache__' --exclude '.git' -cf - . | tar -C "$DEST" -xf -
fi

python3 -m venv "$DEST/.venv"
"$DEST/.venv/bin/pip" install -r "$DEST/requirements.txt"

LAUNCHER="$DEST/launch.sh"
cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
set -euo pipefail
DEST="$DEST"
PORT=17865
URL="http://127.0.0.1:\${PORT}/"
if ! curl -fsS "\$URL" >/dev/null 2>&1; then
  nohup "\$DEST/.venv/bin/python" "\$DEST/server.py" --port "\$PORT" --no-browser >/tmp/espanso-snippets.log 2>&1 &
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    if curl -fsS "\$URL" >/dev/null 2>&1; then
      break
    fi
    sleep 0.2
  done
fi
if [[ "\${1:-}" == "--no-open" ]]; then
  "\$DEST/.venv/bin/python" "\$DEST/server.py" --port "\$PORT"
  exit 0
fi
if command -v open >/dev/null 2>&1; then
  open "\$URL"
elif command -v xdg-open >/dev/null 2>&1; then
  xdg-open "\$URL"
else
  echo "Open \$URL"
fi
EOF
chmod +x "$LAUNCHER" "$DEST/run.sh" "$DEST/server.py" "$DEST/install.sh" "$DEST/uninstall.sh" "$DEST/get.sh"
ln -sfn "$LAUNCHER" "$HOME/.local/bin/espanso-snippets"

if [[ "$OS" == "Darwin" ]]; then
  mkdir -p "$HOME/Applications" "$APP_DIR/Contents/MacOS"
  cat > "$APP_DIR/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>Espanso Snippets</string>
  <key>CFBundleDisplayName</key>
  <string>Espanso Snippets</string>
  <key>CFBundleIdentifier</key>
  <string>local.espanso.snippets</string>
  <key>CFBundleVersion</key>
  <string>1.1</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleExecutable</key>
  <string>EspansoSnippets</string>
  <key>LSMinimumSystemVersion</key>
  <string>11.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
</dict>
</plist>
PLIST
  mkdir -p "$APP_DIR/Contents/Resources"
  if [[ -f "$DEST/static/AppIcon.icns" ]]; then
    cp "$DEST/static/AppIcon.icns" "$APP_DIR/Contents/Resources/AppIcon.icns"
  fi
  cat > "$APP_DIR/Contents/MacOS/EspansoSnippets" <<EOF
#!/usr/bin/env bash
exec "$LAUNCHER"
EOF
  chmod +x "$APP_DIR/Contents/MacOS/EspansoSnippets"
  echo "Installed. Open Espanso Snippets from Spotlight, or run: espanso-snippets"
  echo "If the command is not found, add ~/.local/bin to PATH."
else
  mkdir -p "${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  cat > "${XDG_DATA_HOME:-$HOME/.local/share}/applications/espanso-snippets.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Espanso Snippets
Comment=Terminal-style editor for Espanso snippets
Exec=$LAUNCHER
Icon=$DEST/static/icon.png
Terminal=false
Categories=Utility;
EOF
  echo "Installed. Run espanso-snippets or open Espanso Snippets from the app menu."
  echo "If the command is not found, add ~/.local/bin to PATH."
fi
