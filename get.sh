#!/usr/bin/env bash
# Bootstrap installer for macOS and Linux (GitHub / GitLab). Не требует sudo и git.
#
# Установка одной командой (публичный репозиторий):
#   curl -fsSL https://raw.githubusercontent.com/pokaneprishel/espanso-snippets/main/get.sh | bash
set -euo pipefail

DEFAULT_CLONE_URL="https://github.com/pokaneprishel/espanso-snippets.git"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
REPO="${ESPANSO_SNIPPETS_REPO:-}"
CLONE_URL="${ESPANSO_SNIPPETS_URL:-$DEFAULT_CLONE_URL}"
TOKEN="${ESPANSO_SNIPPETS_TOKEN:-}"
BRANCH="${ESPANSO_SNIPPETS_BRANCH:-main}"

if [[ -z "$CLONE_URL" && -n "${ROOT_DIR}" ]]; then
  for name in REPO GITHUB_REPO; do
    if [[ -f "$ROOT_DIR/$name" ]]; then
      REPO="$(grep -v '^[[:space:]]*#' "$ROOT_DIR/$name" | grep -v '^[[:space:]]*$' | head -1 || true)"
      [[ -n "$REPO" ]] && break
    fi
  done
fi

if [[ -z "$CLONE_URL" ]]; then
  if [[ -z "$REPO" ]]; then
    echo "Set ESPANSO_SNIPPETS_URL=<git URL> or ESPANSO_SNIPPETS_REPO=OWNER/REPO."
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

TMP="$(mktemp -d)"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

SRC="$TMP/src"

# Вычисляем URL'ы архива и аутентификацию через Python (безопасное экранирование).
python3 - "$CLONE_URL" "$BRANCH" "$TOKEN" > "$TMP/urls.sh" <<'PY'
import shlex, sys, urllib.parse
url, branch, token = sys.argv[1:4]
p = urllib.parse.urlsplit(url)
out = {}
if p.scheme in ("http", "https") and p.netloc:
    host = (p.hostname or "").lower()
    clean_netloc = p.hostname or ""
    if p.port:
        clean_netloc = f"{clean_netloc}:{p.port}"
    base = f"{p.scheme}://{clean_netloc}"
    clean_url = base + p.path
    path = p.path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    benc = urllib.parse.quote(branch, safe="")
    public = clean_url if clean_url.endswith(".git") else clean_url + ".git"
    out["PUBLIC_CLONE_URL"] = public
    if host == "github.com" or host.endswith(".github.com"):
        out["API_ARCHIVE"] = f"{base}/{path}/archive/refs/heads/{benc}.tar.gz"
        out["WEB_ARCHIVE"] = f"https://codeload.github.com/{path}/tar.gz/refs/heads/{benc}"
        if token:
            out["CLONE_AUTH_URL"] = f"{p.scheme}://x-access-token:{urllib.parse.quote(token, safe='')}@{clean_netloc}{p.path}"
            out["AUTH_HEADER"] = f"Authorization: Bearer {token}"
    else:
        enc_path = urllib.parse.quote(path, safe="")
        out["API_ARCHIVE"] = f"{base}/api/v4/projects/{enc_path}/repository/archive.tar.gz?sha={benc}"
        out["WEB_ARCHIVE"] = f"{base}/{path}/-/archive/{benc}/source-{benc}.tar.gz"
        if token:
            if ":" in token:
                u, pw = token.split(":", 1)
            else:
                u, pw = "oauth2", token
            cred = f"{urllib.parse.quote(u, safe='')}:{urllib.parse.quote(pw, safe='')}"
            out["CLONE_AUTH_URL"] = f"{p.scheme}://{cred}@{clean_netloc}{p.path}"
            out["BASIC_USER"] = u
            out["BASIC_PASS"] = pw
            if ":" not in token:
                out["AUTH_HEADER"] = f"PRIVATE-TOKEN: {token}"
    out.setdefault("CLONE_AUTH_URL", public)
else:
    out["PUBLIC_CLONE_URL"] = url
    out["CLONE_AUTH_URL"] = url
for k, v in out.items():
    print(f"{k}={shlex.quote(str(v))}")
PY
source "$TMP/urls.sh"
PUBLIC_CLONE_URL="${PUBLIC_CLONE_URL:-$CLONE_URL}"

fetched=0
if [[ -n "${API_ARCHIVE:-}" ]]; then
  ARCH="$TMP/src.tar.gz"
  echo "Скачиваем архив: ${PUBLIC_CLONE_URL} (${BRANCH})"
  if [[ -n "${AUTH_HEADER:-}" ]]; then
    curl -fsSL --max-time 90 -H "$AUTH_HEADER" -o "$ARCH" "$API_ARCHIVE" 2>/dev/null && fetched=1
  else
    curl -fsSL --max-time 90 -o "$ARCH" "$API_ARCHIVE" 2>/dev/null && fetched=1
    if [[ "$fetched" != "1" && -n "${WEB_ARCHIVE:-}" ]]; then
      curl -fsSL --max-time 90 -o "$ARCH" "$WEB_ARCHIVE" 2>/dev/null && fetched=1
    fi
  fi

  if [[ "$fetched" == "1" ]]; then
    mkdir -p "$TMP/unpack"
    if tar -xzf "$ARCH" -C "$TMP/unpack" 2>/dev/null; then
      FOUND_INSTALL="$(find "$TMP/unpack" -name install.sh -type f | head -1 || true)"
      if [[ -n "$FOUND_INSTALL" ]]; then
        mv "$(dirname "$FOUND_INSTALL")" "$SRC"
      else
        fetched=0
      fi
    else
      fetched=0
    fi
  fi
fi

if [[ "$fetched" != "1" ]]; then
  if ! command -v git >/dev/null 2>&1; then
    echo "Ошибка: архив скачать не удалось, а git на машине не установлен."
    exit 1
  fi
  echo "Клонируем ${PUBLIC_CLONE_URL} (${BRANCH}) через git"
  GIT_ERR="$TMP/git-err.log"
  if GIT_TERMINAL_PROMPT=0 git clone --depth 1 --branch "$BRANCH" "${CLONE_AUTH_URL}" "$SRC" 2>"$GIT_ERR"; then
    :
  else
    if [[ -n "${BASIC_PASS:-}" ]]; then
      python3 - "$BASIC_PASS" "$GIT_ERR" <<'PY'
import sys
pw, path = sys.argv[1], sys.argv[2]
txt = open(path, encoding="utf-8", errors="replace").read().replace(pw, "***")
sys.stderr.write(txt)
PY
    else
      cat "$GIT_ERR" >&2
    fi
    echo "Ошибка: git clone не удался."
    exit 1
  fi
fi

bash "$SRC/install.sh"
