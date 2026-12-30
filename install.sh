#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
OS="$(uname -s)"
HOTKEY=0
for arg in "$@"; do
  if [[ "$arg" == "--hotkey" ]]; then HOTKEY=1; fi
done

need() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "Need $1 in PATH."
    exit 1
  }
}

need python3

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

# Виртуальное окружение без sudo (--system-site-packages позволяет на Linux
# использовать системный python3-gi, если он уже установлен).
VENV_FLAGS=(--system-site-packages)
if ! python3 -m venv "${VENV_FLAGS[@]}" "$DEST/.venv" 2>/dev/null; then
  echo "Системный venv без ensurepip — ставлю pip напрямую в venv (без sudo)..."
  rm -rf "$DEST/.venv"
  if ! python3 -m venv --without-pip "${VENV_FLAGS[@]}" "$DEST/.venv"; then
    echo "python3 не смог создать виртуальное окружение. Нужен Python 3.9+ с модулем venv."
    exit 1
  fi
  GET_PIP="$DEST/get-pip.py"
  python3 - "$GET_PIP" <<'PY'
import sys, urllib.request
req = urllib.request.Request("https://bootstrap.pypa.io/get-pip.py", headers={"User-Agent": "espanso-snippets-installer"})
with urllib.request.urlopen(req, timeout=60) as resp:
    open(sys.argv[1], "wb").write(resp.read())
PY
  "$DEST/.venv/bin/python" "$GET_PIP" --no-warn-script-location
  rm -f "$GET_PIP"
fi

"$DEST/.venv/bin/python" -m pip install -r "$DEST/requirements.txt"

if [[ "$OS" == "Linux" ]]; then
  # Без sudo нельзя поставить системный WebKitGTK. Если его нет (или явно просят Qt через
  # ESPANSO_SNIPPETS_GUI=qt) — используем Qt6/QtWebEngine wheel-пакетами внутри venv, без sudo.
  if [[ "${ESPANSO_SNIPPETS_GUI:-}" == "qt" ]]; then
    "$DEST/.venv/bin/python" -m pip install "pywebview[qt]>=6.0"
  elif ! "$DEST/.venv/bin/python" -c "import webview.platforms.gtk" >/dev/null 2>&1; then
    echo "Системный WebKitGTK не найден — ставлю Qt6 backend в venv (без sudo)..."
    "$DEST/.venv/bin/python" -m pip install "pywebview[qt]>=6.0"
  fi
fi

LAUNCHER="$DEST/launch.sh"
cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
set -euo pipefail
DEST="$DEST"
PORT=17865
PYTHON="\$DEST/.venv/bin/python"
SERVER="\$DEST/server.py"
ACTION="focus"
if [[ "\${1:-}" == "--restart" ]]; then
  shift
  pkill -f "\$SERVER" >/dev/null 2>&1 || true
  sleep 1
fi
if [[ "\${1:-}" == "--quick" ]]; then ACTION="quick"; fi

if [[ "\${1:-}" == "--hotkey-listener" ]]; then
  exec "\$PYTHON" "\$SERVER" --hotkey-listener
fi

URL="http://127.0.0.1:\${PORT}/api/window/\${ACTION}"

# Если приложение уже запущено, POST поднимет нужное окно и новый процесс не нужен.
# ProxyHandler({}) гарантирует, что запрос к 127.0.0.1 не уйдёт на корпоративный прокси.
if "\$PYTHON" -c 'import sys, urllib.request; urllib.request.build_opener(urllib.request.ProxyHandler({})).open(urllib.request.Request(sys.argv[1], data=b"{}", method="POST"), timeout=0.6).read()' "\$URL" >/dev/null 2>&1; then
  exit 0
fi

# Не даём server.log расти бесконечно при перезапусках.
if [[ -f "\$DEST/server.log" ]] && [[ "\$(wc -c < "\$DEST/server.log")" -gt 5242880 ]]; then
  mv -f "\$DEST/server.log" "\$DEST/server.log.old"
fi

exec "\$PYTHON" "\$SERVER" --port "\$PORT" "\$@" >> "\$DEST/server.log" 2>&1
EOF
chmod +x "$LAUNCHER" "$DEST/run.sh" "$DEST/server.py" "$DEST/install.sh" "$DEST/uninstall.sh" "$DEST/get.sh"
ln -sfn "$LAUNCHER" "$HOME/.local/bin/espanso-snippets"

install_linux_hotkey() {
  local cmd="$HOME/.local/bin/espanso-snippets --quick"
  local desktop="${XDG_CURRENT_DESKTOP:-}"
  local kw
  # Убираем старые привязки предыдущих установок (в т.ч. с Super).
  if command -v gsettings >/dev/null 2>&1; then
    gsettings reset-recursively "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/espanso-snippets/" >/dev/null 2>&1 || true
    gsettings reset-recursively "org.cinnamon.desktop.keybindings.custom-keybinding:/org/cinnamon/desktop/keybindings/custom-keybindings/espanso-snippets/" >/dev/null 2>&1 || true
  fi

  # Cinnamon использует собственную схему: org.cinnamon.desktop.keybindings
  # со списком custom-list (элементы вида custom0, custom1, ...) и релоцируемой
  # схемой org.cinnamon.desktop.keybindings.custom-keybinding (binding имеет тип as).
  if command -v gsettings >/dev/null 2>&1 && [[ "$desktop" == *Cinnamon* ]] \
     && gsettings list-schemas 2>/dev/null | grep -qx "org.cinnamon.desktop.keybindings"; then
    local parent="org.cinnamon.desktop.keybindings"
    local kb_schema="org.cinnamon.desktop.keybindings.custom-keybinding"
    local base="/org/cinnamon/desktop/keybindings/custom-keybindings"
    local list entry found="" cur name binding n
    list="$(gsettings get "$parent" custom-list 2>/dev/null || echo '[]')"
    # Убираем служебный __dummy__, которым Cinnamon обновляет список.
    list="$(echo "$list" | sed "s|, *'__dummy__'||; s|'__dummy__', *||; s|\['__dummy__'\]|[]|")"
    local entries=()
    while IFS= read -r entry; do
      [[ -n "$entry" ]] && entries+=("$entry")
    done < <(echo "$list" | tr -d "[]'" | tr ',' '\n' | sed 's/^ *//; s/ *$//' | grep -v '^__dummy__$' || true)
    for entry in ${entries[@]+"${entries[@]}"}; do
      [[ "$entry" =~ ^custom[0-9]+$ ]] || continue
      cur="$(gsettings get "$kb_schema:$base/$entry/" command 2>/dev/null || true)"
      name="$(gsettings get "$kb_schema:$base/$entry/" name 2>/dev/null || true)"
      binding="$(gsettings get "$kb_schema:$base/$entry/" binding 2>/dev/null || true)"
      if [[ "$cur" == *"espanso-snippets"* && "$cur" == *"--quick"* ]] \
         || [[ "$name" == *"Espanso Snippets"* ]] \
         || [[ "$binding" == *"<Alt><Shift>e"* ]]; then
        found="$entry"
        break
      fi
    done
    if [[ -z "$found" ]]; then
      n=0
      while [[ " ${entries[*]+"${entries[*]}"} " == *" custom$n "* ]]; do n=$((n + 1)); done
      found="custom$n"
      if [[ "$list" == "[]" || "$list" == "@as []" ]]; then
        list="['$found']"
      else
        list="${list%]}, '$found']"
      fi
      gsettings set "$parent" custom-list "$list" 2>/dev/null || return 1
    fi
    local rel="$kb_schema:$base/$found/"
    gsettings set "$rel" name "Espanso Snippets" 2>/dev/null || return 1
    gsettings set "$rel" command "$cmd" 2>/dev/null || return 1
    gsettings set "$rel" binding "['<Alt><Shift>e']" 2>/dev/null || return 1
    # Cinnamon перечитывает привязки только при изменении custom-list:
    # дёргаем его через __dummy__, как делает системный аплет клавиатуры.
    local base_list
    base_list="$(gsettings get "$parent" custom-list 2>/dev/null || echo "['$found']")"
    base_list="$(echo "$base_list" | sed "s|, *'__dummy__'||; s|'__dummy__', *||; s|\['__dummy__'\]|[]|")"
    gsettings set "$parent" custom-list "$base_list" 2>/dev/null || true
    local with_dummy
    if [[ "$base_list" == "[]" || "$base_list" == "@as []" ]]; then
      with_dummy="['__dummy__']"
    else
      with_dummy="${base_list%]}, '__dummy__']"
    fi
    gsettings set "$parent" custom-list "$with_dummy" 2>/dev/null || true
    gsettings set "$parent" custom-list "$base_list" 2>/dev/null || true
    echo "Горячая клавиша: Alt+Shift+E (Cinnamon: $found)"
    return 0
  fi

  local schema="org.gnome.settings-daemon.plugins.media-keys"
  local key="/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/espanso-snippets/"
  local list
  if command -v gsettings >/dev/null 2>&1 && [[ "$desktop" == *GNOME* || "$desktop" == *Unity* ]]; then
    list="$(gsettings get "$schema" custom-keybindings 2>/dev/null || echo '[]')"
    if [[ "$list" != *"espanso-snippets/"* ]]; then
      if [[ "$list" == "[]" ]]; then
        gsettings set "$schema" custom-keybindings "['$key']" 2>/dev/null || return 1
      else
        gsettings set "$schema" custom-keybindings "${list%]}, '$key']" 2>/dev/null || return 1
      fi
    fi
    gsettings set "$schema.custom-keybinding:$key" name "Espanso Snippets" 2>/dev/null || return 1
    gsettings set "$schema.custom-keybinding:$key" command "$cmd" 2>/dev/null || return 1
    gsettings set "$schema.custom-keybinding:$key" binding "<Alt><Shift>e" 2>/dev/null || return 1
    echo "Горячая клавиша: Alt+Shift+E"
  elif command -v xfconf-query >/dev/null 2>&1 && [[ "$desktop" == *XFCE* ]]; then
    xfconf-query -c xfce4-keyboard-shortcuts -p "/commands/custom/<Alt><Super>e" -r >/dev/null 2>&1 || true
    xfconf-query -c xfce4-keyboard-shortcuts -p "/commands/custom/<Alt><Shift>e" -n -t string -s "$cmd" >/dev/null 2>&1 || return 1
    echo "Горячая клавиша: Alt+Shift+E"
  elif command -v kwriteconfig6 >/dev/null 2>&1 || command -v kwriteconfig5 >/dev/null 2>&1; then
    kw="$(command -v kwriteconfig6 || command -v kwriteconfig5)"
    "$kw" --file kglobalshortcutsrc --group "espanso-snippets.desktop" --key "_launch" "Alt+Shift+E,none,Espanso Snippets" >/dev/null 2>&1 || return 1
    echo "Горячая клавиша: Alt+Shift+E"
  else
    echo "Горячая клавиша работает, пока окно открыто; для системной привязки назначьте '$cmd' в настройках WM."
  fi
}

install_macos_hotkey_agent() {
  local agent="$HOME/Library/LaunchAgents/local.espanso.snippets.hotkey.plist"
  mkdir -p "$HOME/Library/LaunchAgents"
  cat > "$agent" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>local.espanso.snippets.hotkey</string>
  <key>ProgramArguments</key>
  <array>
    <string>$LAUNCHER</string>
    <string>--hotkey-listener</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
</dict>
</plist>
EOF
  launchctl unload "$agent" >/dev/null 2>&1 || true
  launchctl load "$agent" >/dev/null 2>&1 || true
  echo "Включён фоновый слушатель ⌥⌘E (запускается при логине, без окна и Dock-иконки)."
}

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
  <string>2.10</string>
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
exec "$LAUNCHER" "\$@"
EOF
  chmod +x "$APP_DIR/Contents/MacOS/EspansoSnippets"
  echo "Installed. Open Espanso Snippets from Spotlight, or run: espanso-snippets"
  echo "If the command is not found, add ~/.local/bin to PATH."
  echo "Горячая клавиша ⌥⌘E поднимает окно, пока приложение запущено."
  echo "Чтобы ⌥⌘E работала даже при закрытом окне: ./install.sh --hotkey"
  if [[ "$HOTKEY" == "1" ]]; then
    install_macos_hotkey_agent
  fi
else
  mkdir -p "${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  cat > "${XDG_DATA_HOME:-$HOME/.local/share}/applications/espanso-snippets.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Espanso Snippets
Comment=Editor for Espanso snippets
Exec="$LAUNCHER"
Icon=$DEST/static/icon.png
Terminal=false
Categories=Utility;
EOF
  echo "Installed. Run espanso-snippets or open Espanso Snippets from the app menu."
  echo "If the command is not found, add ~/.local/bin to PATH."
  install_linux_hotkey || true
fi

# Завершаем старый запущенный экземпляр из $DEST, чтобы клик по иконке открыл свежий код,
# а не «поднял» старое окно (или зависшее окно со старой логикой).
pkill -f "$DEST/server.py" >/dev/null 2>&1 || true
