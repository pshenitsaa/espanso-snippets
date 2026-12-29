#!/usr/bin/env bash
# Bootstrap installer for macOS and Linux (GitLab / GitHub). Не требует sudo.
#
# Public-репозиторий — одна команда:
#   curl -fsSL https://gitlab.com/sprnthost-ru-group/espanso-snippets-sph/-/raw/main/get.sh | bash
#
# Private-репозиторий (токен с правом read_repository: PAT glpat-... или deploy token USER:PASS):
#   ESPANSO_SNIPPETS_TOKEN="<token>" \
#     curl -fsSL <raw-URL-get.sh> | bash
set -euo pipefail

DEFAULT_CLONE_URL="https://gitlab.com/sprnthost-ru-group/espanso-snippets-sph.git"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
REPO="${ESPANSO_SNIPPETS_REPO:-}"
CLONE_URL="${ESPANSO_SNIPPETS_URL:-$DEFAULT_CLONE_URL}"
TOKEN="${ESPANSO_SNIPPETS_TOKEN:-}"
TOKEN_USER="${ESPANSO_SNIPPETS_TOKEN_USER:-}"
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
python3 - "$CLONE_URL" "$BRANCH" "$TOKEN" "$TOKEN_USER" > "$TMP/urls.sh" <<'PY'
import shlex, sys, urllib.parse
url, branch, token, token_user = sys.argv[1:5]
p = urllib.parse.urlsplit(url)
out = {}
if p.scheme in ("http", "https") and p.netloc:
    clean_netloc = p.hostname or ""
    if p.port:
        clean_netloc = f"{clean_netloc}:{p.port}"
    base = f"{p.scheme}://{clean_netloc}"
    clean_url = base + p.path
    path = p.path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    enc_path = urllib.parse.quote(path, safe="")
    benc = urllib.parse.quote(branch, safe="")
    out["PUBLIC_CLONE_URL"] = clean_url if clean_url.endswith(".git") else clean_url + ".git"
    out["API_ARCHIVE"] = f"{base}/api/v4/projects/{enc_path}/repository/archive.tar.gz?sha={benc}"
    out["WEB_ARCHIVE"] = f"{base}/{path}/-/archive/{benc}/source-{benc}.tar.gz"
    if token:
        if ":" in token:
            u, pw = token.split(":", 1)
        else:
            u, pw = (token_user or "oauth2"), token
        cred = f"{urllib.parse.quote(u, safe='')}:{urllib.parse.quote(pw, safe='')}"
        out["CLONE_AUTH_URL"] = f"{p.scheme}://{cred}@{clean_netloc}{p.path}"
        out["BASIC_USER"] = u
        out["BASIC_PASS"] = pw
    else:
        out["CLONE_AUTH_URL"] = clean_url if clean_url.endswith(".git") else clean_url + ".git"
else:
    out["PUBLIC_CLONE_URL"] = url
    out["CLONE_AUTH_URL"] = url
out["PAT_HEADER"] = token if token and ":" not in token else ""
for k, v in out.items():
    print(f"{k}={shlex.quote(str(v))}")
PY
source "$TMP/urls.sh"
PUBLIC_CLONE_URL="${PUBLIC_CLONE_URL:-$CLONE_URL}"

fetched=0
if [[ -n "${API_ARCHIVE:-}" ]]; then
  ARCH="$TMP/src.tar.gz"
  echo "Скачиваем архив: ${PUBLIC_CLONE_URL} (${BRANCH})"
  if [[ -n "${PAT_HEADER:-}" ]]; then
    # PAT: надёжнее всего API v4 с заголовком PRIVATE-TOKEN
    curl -fsSL --max-time 90 -H "PRIVATE-TOKEN: ${PAT_HEADER}" -o "$ARCH" "$API_ARCHIVE" 2>/dev/null && fetched=1
  elif [[ -z "$TOKEN" ]]; then
    # Публичный репозиторий: сначала архив по HTTP без git
    curl -fsSL --max-time 90 -o "$ARCH" "$API_ARCHIVE" 2>/dev/null && fetched=1
    if [[ "$fetched" != "1" && -n "${WEB_ARCHIVE:-}" ]]; then
      curl -fsSL --max-time 90 -o "$ARCH" "$WEB_ARCHIVE" 2>/dev/null && fetched=1
    fi
  elif [[ -n "${BASIC_USER:-}" ]]; then
    # Deploy token: попробуем HTTP Basic на веб-архиве, дальше ниже — git clone
    if [[ -n "${WEB_ARCHIVE:-}" ]]; then
      curl -fsSL --max-time 90 -u "${BASIC_USER}:${BASIC_PASS}" -o "$ARCH" "$WEB_ARCHIVE" 2>/dev/null && fetched=1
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
    echo "Если репозиторий приватный — проверьте токен (ESPANSO_SNIPPETS_TOKEN) или используйте публичный архив."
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
    echo "Ошибка: git clone не удался. Проверьте токен/доступ к репозиторию."
    exit 1
  fi
fi

bash "$SRC/install.sh"
