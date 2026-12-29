#!/usr/bin/env bash
# Bootstrap installer for macOS and Linux (GitHub or GitLab).
# Usage:
#   curl -fsSL https://gitlab.example.com/OWNER/REPO/-/raw/main/get.sh | bash
#   ESPANSO_SNIPPETS_REPO=OWNER/REPO curl -fsSL <raw get.sh URL> | bash
#   ESPANSO_SNIPPETS_URL=https://gitlab.example.com/OWNER/REPO.git curl -fsSL <raw get.sh URL> | bash
set -euo pipefail

# Адрес репозитория по умолчанию: сотрудникам достаточно одной команды из README.
# Можно переопределить через ESPANSO_SNIPPETS_URL или ESPANSO_SNIPPETS_REPO.
DEFAULT_CLONE_URL="https://gitlab.com/sprnthost-ru-group/espanso-snippets-sph.git"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
REPO="${ESPANSO_SNIPPETS_REPO:-}"
CLONE_URL="${ESPANSO_SNIPPETS_URL:-$DEFAULT_CLONE_URL}"

if [[ -z "$REPO" && -z "$CLONE_URL" && -n "${ROOT_DIR}" ]]; then
  for name in GITHUB_REPO REPO; do
    if [[ -f "$ROOT_DIR/$name" ]]; then
      REPO="$(grep -v '^[[:space:]]*#' "$ROOT_DIR/$name" | grep -v '^[[:space:]]*$' | head -1 || true)"
      [[ -n "$REPO" ]] && break
    fi
  done
fi

if [[ -z "$CLONE_URL" ]]; then
  if [[ -z "$REPO" ]]; then
    echo "Set ESPANSO_SNIPPETS_URL=<git clone URL> or ESPANSO_SNIPPETS_REPO=OWNER/REPO."
    exit 1
  fi
  if [[ "$REPO" == *://* || "$REPO" == git@* ]]; then
    CLONE_URL="$REPO"
  elif [[ "$REPO" == *.*/* ]]; then
    CLONE_URL="https://${REPO}"
    [[ "$CLONE_URL" == *.git ]] || CLONE_URL="${CLONE_URL}.git"
  else
    CLONE_URL="https://github.com/${REPO}.git"
  fi
fi

BRANCH="${ESPANSO_SNIPPETS_BRANCH:-main}"
TMP="$(mktemp -d)"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

echo "Cloning ${CLONE_URL} (${BRANCH})"
git clone --depth 1 --branch "$BRANCH" "$CLONE_URL" "$TMP/src"
bash "$TMP/src/install.sh"
