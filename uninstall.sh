#!/usr/bin/env bash
set -euo pipefail

OS="$(uname -s)"

if [[ "$OS" == "Darwin" ]]; then
  rm -rf "$HOME/Library/Application Support/Espanso Snippets/app"
  rm -rf "$HOME/Applications/Espanso Snippets.app"
  rm -f "$HOME/.local/bin/espanso-snippets"
elif [[ "$OS" == "Linux" ]]; then
  rm -rf "${XDG_DATA_HOME:-$HOME/.local/share}/espanso-snippets"
  rm -f "$HOME/.local/bin/espanso-snippets"
  rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/espanso-snippets.desktop"
else
  echo "Supported systems: macOS and Linux."
  exit 1
fi

echo "Removed espanso-snippets. Espanso config files were left untouched."
