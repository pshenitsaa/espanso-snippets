#!/usr/bin/env bash
# Bootstrap installer for macOS and Linux.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/OWNER/REPO/main/get.sh | bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
REPO="${ESPANSO_SNIPPETS_REPO:-}"

if [[ -z "$REPO" && -n "${ROOT_DIR}" && -f "$ROOT_DIR/GITHUB_REPO" ]]; then
  REPO="$(grep -v '^[[:space:]]*#' "$ROOT_DIR/GITHUB_REPO" | grep -v '^[[:space:]]*$' | head -1 || true)"
fi

if [[ -z "$REPO" ]]; then
  echo "Set ESPANSO_SNIPPETS_REPO=owner/repo or put owner/repo into GITHUB_REPO."
  exit 1
fi

BRANCH="${ESPANSO_SNIPPETS_BRANCH:-main}"
TMP="$(mktemp -d)"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

echo "Cloning https://github.com/${REPO}.git (${BRANCH})"
git clone --depth 1 --branch "$BRANCH" "https://github.com/${REPO}.git" "$TMP/src"
bash "$TMP/src/install.sh"
