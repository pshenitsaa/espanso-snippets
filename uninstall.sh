#!/usr/bin/env bash
set -euo pipefail

OS="$(uname -s)"

if [[ "$OS" == "Darwin" ]]; then
  agent="$HOME/Library/LaunchAgents/local.espanso.snippets.hotkey.plist"
  launchctl unload "$agent" >/dev/null 2>&1 || true
  rm -f "$agent"
  rm -rf "$HOME/Library/Application Support/Espanso Snippets/app"
  rm -rf "$HOME/Applications/Espanso Snippets.app"
  rm -f "$HOME/.local/bin/espanso-snippets"
elif [[ "$OS" == "Linux" ]]; then
  if command -v gsettings >/dev/null 2>&1; then
    schema="org.gnome.settings-daemon.plugins.media-keys"
    key="/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/espanso-snippets/"
    list="$(gsettings get "$schema" custom-keybindings 2>/dev/null || true)"
    if [[ "$list" == *"espanso-snippets/"* ]]; then
      rest="$(echo "$list" | sed "s|, *'$key'||; s|'$key', *||; s|\['$key'\]|[]|")"
      gsettings set "$schema" custom-keybindings "$rest" >/dev/null 2>&1 || true
    fi
    gsettings reset-recursively "$schema.custom-keybinding:$key" >/dev/null 2>&1 || true

    # Cinnamon: custom-list содержит имена customN, а привязки лежат в
    # org.cinnamon.desktop.keybindings.custom-keybinding по пути /.../custom-keybindings/customN/.
    parent="org.cinnamon.desktop.keybindings"
    kb_schema="org.cinnamon.desktop.keybindings.custom-keybinding"
    base="/org/cinnamon/desktop/keybindings/custom-keybindings"
    list="$(gsettings get "$parent" custom-list 2>/dev/null || true)"
    if [[ -n "$list" ]]; then
      entries=()
      while IFS= read -r entry; do
        [[ -n "$entry" ]] && entries+=("$entry")
      done < <(echo "$list" | tr -d "[]'" | tr ',' '\n' | sed 's/^ *//; s/ *$//' | grep -E '^custom[0-9]+$' || true)
      for entry in ${entries[@]+"${entries[@]}"}; do
        rel="$kb_schema:$base/$entry/"
        cur="$(gsettings get "$rel" command 2>/dev/null || true)"
        name="$(gsettings get "$rel" name 2>/dev/null || true)"
        binding="$(gsettings get "$rel" binding 2>/dev/null || true)"
        if [[ "$cur" == *"espanso-snippets"* || "$name" == *"Espanso Snippets"* || "$binding" == *"<Alt><Shift>e"* ]]; then
          gsettings reset-recursively "$rel" >/dev/null 2>&1 || true
          rest="$(echo "$list" | sed "s|, *'$entry'||; s|'$entry', *||; s|\['$entry'\]|[]|")"
          gsettings set "$parent" custom-list "$rest" >/dev/null 2>&1 || true
          gsettings set "$parent" custom-list "${rest%]}, '__dummy__']" >/dev/null 2>&1 || true
          gsettings set "$parent" custom-list "$rest" >/dev/null 2>&1 || true
        fi
      done
    fi
  fi
  if command -v xfconf-query >/dev/null 2>&1; then
    xfconf-query -c xfce4-keyboard-shortcuts -p "/commands/custom/<Alt><Shift>e" -r >/dev/null 2>&1 || true
    xfconf-query -c xfce4-keyboard-shortcuts -p "/commands/custom/<Alt><Super>e" -r >/dev/null 2>&1 || true
  fi
  if command -v kwriteconfig6 >/dev/null 2>&1; then
    kwriteconfig6 --file kglobalshortcutsrc --group "espanso-snippets.desktop" --key "_launch" --delete >/dev/null 2>&1 || true
  elif command -v kwriteconfig5 >/dev/null 2>&1; then
    kwriteconfig5 --file kglobalshortcutsrc --group "espanso-snippets.desktop" --key "_launch" --delete >/dev/null 2>&1 || true
  fi
  rm -rf "${XDG_DATA_HOME:-$HOME/.local/share}/espanso-snippets"
  rm -f "$HOME/.local/bin/espanso-snippets"
  rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/espanso-snippets.desktop"
else
  echo "Supported systems: macOS and Linux."
  exit 1
fi

echo "Removed espanso-snippets. Espanso config files were left untouched."
