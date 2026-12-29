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
  schema="org.gnome.settings-daemon.plugins.media-keys"
  key="/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/espanso-snippets/"
  if command -v gsettings >/dev/null 2>&1; then
    list="$(gsettings get "$schema" custom-keybindings 2>/dev/null || true)"
    if [[ "$list" == *"espanso-snippets/"* ]]; then
      rest="$(echo "$list" | sed "s|, *'$key'||; s|'$key', *||; s|\['$key'\]|[]|")"
      gsettings set "$schema" custom-keybindings "$rest" >/dev/null 2>&1 || true
    fi
    gsettings reset-recursively "$schema.custom-keybinding:$key" >/dev/null 2>&1 || true
  fi
  if command -v xfconf-query >/dev/null 2>&1; then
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
