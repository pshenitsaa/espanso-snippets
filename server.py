#!/usr/bin/env python3
"""Local editor for Espanso match files. Binds to localhost only."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import ipaddress
import os
import plistlib
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import DoubleQuotedScalarString, LiteralScalarString

APP_NAME = "Espanso Snippets"
DEFAULT_PORT = 17865
STATIC_DIR = Path(__file__).resolve().parent / "static"
BACKUP_KEEP = 30

# Проверка обновлений и само-обновление из приложения (без sudo и без git у пользователя).
UPDATE_REPO = "pshenitsaa/espanso-snippets"
UPDATE_BRANCH = "main"
UPDATE_RAW = f"https://raw.githubusercontent.com/{UPDATE_REPO}/{UPDATE_BRANCH}"
UPDATE_CHECK_FILES = (
    "VERSION",
    "server.py",
    "install.sh",
    "get.sh",
    "requirements.txt",
    "static/app.js",
    "static/app.css",
    "static/index.html",
    "static/quick.js",
    "static/quick.css",
    "static/quick.html",
)
UPDATE_CACHE_TTL = 1800  # 30 минут
UPDATE_STATE: dict[str, Any] = {"ts": 0.0, "result": {"update_available": False, "current": "", "latest": "", "files": []}}
UPDATE_STARTED = False
UPDATE_STARTED_TS = 0.0

# Старые версии Espanso (например 2.1.4-beta из snap) не имеют подкоманды `stats`.
STATS_UNSUPPORTED_MARKERS = (
    "wasn't recognized",
    "was not recognized",
    "unrecognized subcommand",
    "unknown subcommand",
    "did you mean 'status'",
)

KNOWN_MATCH_KEYS = {
    "trigger",
    "triggers",
    "regex",
    "replace",
    "markdown",
    "html",
    "image_path",
    "form",
    "form_fields",
    "vars",
    "label",
    "search_terms",
    "word",
    "left_word",
    "right_word",
    "propagate_case",
    "uppercase_style",
    "force_mode",
    "comment",
}


def yaml_engine() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    y.indent(mapping=2, sequence=4, offset=2)
    y.default_flow_style = False
    return y


YAML_RT = yaml_engine()


def now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def which_espanso() -> str | None:
    found = shutil.which("espanso")
    if found:
        return found
    for candidate in (
        Path.home() / ".local" / "bin" / "espanso",
        Path("/usr/local/bin/espanso"),
        Path("/opt/homebrew/bin/espanso"),
        Path("/usr/bin/espanso"),
        Path("/opt/espanso/espanso"),
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def run_espanso(args: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
    exe = which_espanso()
    if not exe:
        raise FileNotFoundError("espanso не найден в PATH")
    # НЕ используем PIPE для stdout/stderr: `espanso start`/`restart` запускают фоновый демон,
    # который наследует дескрипторы pipe. Тогда subprocess.run ждёт закрытия pipe до таймаута,
    # хотя сам CLI уже завершился. С temp-файлами ждём только прямой процесс CLI.
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        proc = subprocess.run(
            [exe, *args],
            stdin=subprocess.DEVNULL,
            stdout=out_f,
            stderr=err_f,
            timeout=timeout,
            check=False,
            start_new_session=True,
        )
        out_f.seek(0)
        err_f.seek(0)
        stdout = out_f.read().decode("utf-8", errors="replace")
        stderr = err_f.read().decode("utf-8", errors="replace")
    return subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)


def is_espanso_running() -> bool:
    try:
        proc = run_espanso(["status"], timeout=5.0)
    except Exception:  # noqa: BLE001
        return False
    out = f"{proc.stdout or ''}\n{proc.stderr or ''}".lower()
    # "not running" тоже содержит подстроку "running" — проверяем обе фразы.
    return "running" in out and "not running" not in out


def detect_config_dir() -> Path:
    env = os.environ.get("ESPANSO_CONFIG_DIR")
    if env:
        return Path(env).expanduser().resolve()
    try:
        proc = run_espanso(["path"])
        for line in proc.stdout.splitlines():
            if line.lower().startswith("config:"):
                return Path(line.split(":", 1)[1].strip()).expanduser().resolve()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    xdg = os.environ.get("XDG_CONFIG_HOME")
    candidates = []
    if sys.platform == "darwin":
        candidates.append(Path.home() / ".config" / "espanso")
        candidates.append(Path.home() / "Library" / "Application Support" / "espanso")
    else:
        if xdg:
            candidates.append(Path(xdg) / "espanso")
        candidates.append(Path.home() / ".config" / "espanso")
    for path in candidates:
        if path.exists():
            return path.resolve()
    return candidates[0].resolve()


def app_data_dir() -> Path:
    if sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        state = os.environ.get("XDG_STATE_HOME")
        base = Path(state) if state else Path.home() / ".local" / "state"
        root = base / "espanso-snippets"
    root.mkdir(parents=True, exist_ok=True)
    return root


def app_version() -> str:
    try:
        return (Path(__file__).resolve().parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _http_get_bytes(url: str, timeout: float = 8.0) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": "EspansoSnippets-Updater"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return resp.read(2_000_000)
    except Exception:  # noqa: BLE001
        return None


def check_for_updates(force: bool = False) -> dict[str, Any]:
    """Сравнивает локальные файлы приложения с main на GitHub.

    Сеть недоступна -> просто не показываем кнопку (без пугающей ошибки).
    """
    global UPDATE_STATE
    now = time.time()
    if not force and UPDATE_STATE["ts"] and now - UPDATE_STATE["ts"] < UPDATE_STATE.get("ttl", UPDATE_CACHE_TTL):
        return dict(UPDATE_STATE["result"])
    root = Path(__file__).resolve().parent
    current = app_version()
    latest = current
    changed: list[str] = []
    for name in UPDATE_CHECK_FILES:
        remote = _http_get_bytes(f"{UPDATE_RAW}/{name}", timeout=6.0)
        if remote is None:
            if name == "VERSION":
                continue  # VERSION может отсутствовать в старых установках
            result = {"update_available": False, "current": current, "latest": latest, "files": []}
            UPDATE_STATE = {"ts": now, "ttl": 300, "result": result}
            return dict(result)
        if name == "VERSION":
            latest = remote.decode("utf-8", errors="replace").strip() or current
        try:
            local = (root / name).read_bytes()
        except OSError:
            local = b""
        if hashlib.sha256(remote).hexdigest() != hashlib.sha256(local).hexdigest():
            changed.append(name)
    result = {"update_available": bool(changed), "current": current, "latest": latest, "files": changed}
    UPDATE_STATE = {"ts": now, "ttl": UPDATE_CACHE_TTL, "result": result}
    return dict(result)


def start_update() -> dict[str, Any]:
    """Запускает обновление отдельным отсоединённым процессом (get.sh | bash), без sudo/git."""
    global UPDATE_STARTED, UPDATE_STARTED_TS
    if UPDATE_STARTED and time.time() - UPDATE_STARTED_TS < 180:
        return {"started": True, "message": "Обновление уже запущено"}
    info = check_for_updates()
    if not info["update_available"]:
        return {"started": False, "message": "Установлена последняя версия"}
    UPDATE_STARTED = True
    UPDATE_STARTED_TS = time.time()
    log_path = app_data_dir() / "update.log"
    script = tempfile.NamedTemporaryFile(
        mode="w", prefix="espanso-snippets-update-", suffix=".sh", delete=False, encoding="utf-8"
    )
    script.write(
        "#!/usr/bin/env bash\n"
        "set -e\n"
        f'LOG="{log_path}"\n'
        'mkdir -p "$(dirname "$LOG")"\n'
        'exec >> "$LOG" 2>&1\n'
        "echo \"=== $(date) update start ===\"\n"
        "sleep 1\n"
        'TMP="$(mktemp -d)"\n'
        'trap \'rm -rf "$TMP"\' EXIT\n'
        f'curl -fsSL --max-time 60 -o "$TMP/get.sh" "{UPDATE_RAW}/get.sh"\n'
        'bash "$TMP/get.sh"\n'
        "sleep 1\n"
        'nohup "$HOME/.local/bin/espanso-snippets" --restart >/dev/null 2>&1 &\n'
        'echo "=== $(date) update done ==="\n'
        'rm -f "$0"\n'
    )
    script.close()
    os.chmod(script.name, 0o700)
    try:
        subprocess.Popen(
            ["bash", script.name],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except Exception as exc:  # noqa: BLE001
        UPDATE_STARTED = False
        UPDATE_STARTED_TS = 0.0
        raise RuntimeError(f"Не удалось запустить обновление: {exc}") from exc
    return {"started": True, "message": "Обновление запущено", "latest": info.get("latest", "")}


def backup_root() -> Path:
    root = app_data_dir() / "backups"
    root.mkdir(parents=True, exist_ok=True)
    return root


def tags_path() -> Path:
    return app_data_dir() / "tags.json"


def tag_meta_path() -> Path:
    return app_data_dir() / "tag-meta.json"


COMMAND_TYPES = ("bash", "sql", "php", "python", "node")


def commands_path() -> Path:
    return app_data_dir() / "commands.json"


def normalize_command(raw: Any) -> dict[str, Any] | None:
    data = raw if isinstance(raw, dict) else {}
    title = str(data.get("title") or "").strip()
    body = str(data.get("command") or "").strip()
    if not title and not body:
        return None
    kind = str(data.get("type") or "bash").strip().lower()
    if kind not in COMMAND_TYPES:
        kind = "bash"
    try:
        count = max(0, int(data.get("count") or 0))
    except (TypeError, ValueError):
        count = 0
    return {
        "id": str(data.get("id") or uuid.uuid4().hex[:12]),
        "type": kind,
        "title": title or body.splitlines()[0][:60],
        "command": body,
        "description": str(data.get("description") or "").strip(),
        "count": count,
        "created": str(data.get("created") or datetime.now(timezone.utc).isoformat(timespec="seconds")),
    }


def load_commands() -> list[dict[str, Any]]:
    data = load_json_file(commands_path(), {"items": []})
    raw = data.get("items") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        return []
    return [item for entry in raw if (item := normalize_command(entry)) is not None]


def save_commands(items: list[dict[str, Any]]) -> None:
    save_json_file(commands_path(), {"items": items})


def sorted_commands(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(items, key=lambda item: (-int(item.get("count") or 0), str(item.get("title") or "").lower()))


TAG_COLORS = ("red", "orange", "yellow", "green", "blue", "purple", "pink", "gray")


def themes_path() -> Path:
    return app_data_dir() / "themes.json"


def theme_catalog_path() -> Path:
    return app_data_dir() / "theme-catalog.json"


TERMINAL_THEME_REPO = "lysyi3m/macos-terminal-themes"
TERMINAL_THEME_API = f"https://api.github.com/repos/{TERMINAL_THEME_REPO}/contents/themes?ref=master"
TERMINAL_THEME_RAW = f"https://raw.githubusercontent.com/{TERMINAL_THEME_REPO}/master/themes/"


STATS_PERIODS = {"today", "week", "month", "year", "all"}


def load_plain_yaml(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return CommentedMap()
    data = YAML_RT.load(text)
    if data is None:
        return CommentedMap()
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: ожидался YAML-объект")
    return data


def config_yaml_files(config_dir: Path) -> list[Path]:
    folder = config_dir / "config"
    if not folder.exists():
        return []
    return sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")])


def stats_recording_enabled(config_dir: Path) -> bool:
    enabled = False
    for path in config_yaml_files(config_dir):
        try:
            data = load_plain_yaml(path)
        except Exception:
            continue
        stats = data.get("stats") if isinstance(data, dict) else None
        if isinstance(stats, dict) and "enabled" in stats:
            enabled = bool(stats.get("enabled"))
    return enabled


def enable_stats_recording(config_dir: Path) -> Path:
    path = config_dir / "config" / "default.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = load_plain_yaml(path) if path.exists() else CommentedMap()
    stats = data.get("stats")
    if not isinstance(stats, dict):
        stats = CommentedMap()
        data["stats"] = stats
    stats["enabled"] = True
    if path.exists():
        backup_file(path, "config/default.yml")
    dump_yaml_file(path, data)
    return path


def parse_stats_output(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw or "No statistics recorded yet" in raw:
        return {"total": 0, "unique": 0, "top": []}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"espanso stats вернул не JSON: {raw[:200]}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("espanso stats вернул неожиданный JSON")
    top = data.get("top") if isinstance(data.get("top"), list) else []
    items = []
    for row in top:
        if not isinstance(row, dict):
            continue
        trigger = str(row.get("trigger") or "")
        try:
            count = int(row.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
        if trigger:
            items.append({"trigger": trigger, "count": count})
    return {
        "total": int(data.get("total") or 0),
        "unique": int(data.get("unique") or 0),
        "top": items,
    }


def match_stats_to_snippets(items: list[dict[str, Any]], snippets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_trigger: dict[str, list[dict[str, Any]]] = {}
    for snip in snippets:
        for trig in snip.get("all_triggers") or []:
            by_trigger.setdefault(trig, []).append(snip)
        regex = snip.get("regex")
        if regex:
            by_trigger.setdefault(str(regex), []).append(snip)
    ranked = []
    for index, item in enumerate(items, start=1):
        matches = by_trigger.get(item["trigger"]) or []
        first = matches[0] if matches else None
        ranked.append(
            {
                "rank": index,
                "trigger": item["trigger"],
                "count": item["count"],
                "file": first["file"] if first else "",
                "index": first["index"] if first else None,
                "preview": first.get("preview") if first else "",
                "label": first.get("label") if first else "",
                "package": bool(first.get("package")) if first else False,
                "tags": list(first.get("tags") or []) if first else [],
                "matches": [
                    {"file": snip["file"], "index": snip["index"], "preview": snip.get("preview") or ""}
                    for snip in matches
                ],
            }
        )
    return ranked


def load_json_file(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def save_json_file(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def tag_key(file_id: str, triggers: list[str]) -> str:
    return file_id + "\0" + "\0".join(triggers)


def normalize_tags(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace("\n", ",").split(",")]
    elif isinstance(raw, list):
        parts = [str(p).strip() for p in raw]
    else:
        return []
    tags: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not part or part in seen:
            continue
        seen.add(part)
        tags.append(part)
    return tags


def load_tags() -> dict[str, list[str]]:
    data = load_json_file(tags_path(), {})
    if not isinstance(data, dict):
        return {}
    out: dict[str, list[str]] = {}
    for key, value in data.items():
        out[str(key)] = normalize_tags(value)
    return out


def save_tags(data: dict[str, list[str]]) -> None:
    save_json_file(tags_path(), data)


def default_tag_color(name: str) -> str:
    if not name:
        return "gray"
    return TAG_COLORS[sum(ord(ch) for ch in name) % len(TAG_COLORS)]


def normalize_tag_meta(raw: Any, name: str = "") -> dict[str, str]:
    data = raw if isinstance(raw, dict) else {}
    color = str(data.get("color") or "").strip().lower()
    if color not in TAG_COLORS:
        color = default_tag_color(name)
    symbol = str(data.get("symbol") or "").strip()
    if len(symbol) > 8:
        symbol = symbol[:8]
    return {"color": color, "symbol": symbol}


def load_tag_meta() -> dict[str, dict[str, str]]:
    data = load_json_file(tag_meta_path(), {})
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for key, value in data.items():
        name = str(key).strip()
        if name:
            out[name] = normalize_tag_meta(value, name)
    return out


def save_tag_meta(data: dict[str, dict[str, str]]) -> None:
    save_json_file(tag_meta_path(), data)


def ensure_tag_meta(names: list[str], incoming: Any = None) -> dict[str, dict[str, str]]:
    meta = load_tag_meta()
    extra = incoming if isinstance(incoming, dict) else {}
    changed = False
    for name in names:
        if name in extra:
            meta[name] = normalize_tag_meta(extra.get(name), name)
            changed = True
        elif name not in meta:
            meta[name] = normalize_tag_meta({}, name)
            changed = True
    if changed:
        save_tag_meta(meta)
    return meta


def vars_text(vars_: Any) -> str:
    chunks: list[str] = []
    if not isinstance(vars_, list):
        return ""
    for item in vars_:
        if not isinstance(item, dict):
            continue
        chunks.append(str(item.get("name") or ""))
        chunks.append(str(item.get("type") or ""))
        params = item.get("params") or {}
        if isinstance(params, dict):
            chunks.append(json.dumps(params, ensure_ascii=False))
    return " ".join(chunks)


def snippet_name(snip: dict[str, Any]) -> str:
    return " ".join(
        [
            " ".join(snip.get("all_triggers") or []),
            snip.get("label") or "",
            snip.get("regex") or "",
        ]
    )


def snippet_body(snip: dict[str, Any]) -> str:
    return " ".join(
        [
            snip.get("replace") or "",
            snip.get("markdown") or "",
            snip.get("html") or "",
            snip.get("form") or "",
            snip.get("image_path") or "",
            vars_text(snip.get("vars")),
        ]
    )


def fold_search(value: str) -> str:
    return " ".join(str(value or "").lower().replace("ё", "е").split())


def bare_trigger(value: str) -> str:
    return fold_search(value).lstrip(":;#@/")


def word_hit(hay: str, token: str) -> bool:
    if not token or not hay:
        return False
    return re.search(rf"(^|[^\w]){re.escape(token)}([^\w]|$)", hay) is not None


def snippet_search_fields(snip: dict[str, Any]) -> dict[str, str]:
    tag_names = list(snip.get("tags") or [])
    meta = load_tag_meta()
    symbols = " ".join((meta.get(name) or {}).get("symbol") or "" for name in tag_names)
    triggers = [fold_search(item) for item in (snip.get("all_triggers") or []) if item]
    return {
        "triggers": triggers,
        "bares": [bare_trigger(item) for item in triggers],
        "label": fold_search(snip.get("label") or ""),
        "regex": fold_search(snip.get("regex") or ""),
        "tags": fold_search(" ".join([*tag_names, symbols])),
        "body": fold_search(snippet_body(snip)),
        "extra": fold_search(" ".join(snip.get("search_terms") or [])),
        "file": fold_search(snip.get("file") or ""),
    }


def token_score(token: str, fields: dict[str, str], scope: str) -> int:
    raw = fold_search(token)
    if not raw:
        return 1
    forced = ""
    needle = raw
    if raw.startswith("tag:"):
        forced, needle = "tags", raw[4:]
    elif raw.startswith("name:"):
        forced, needle = "name", raw[5:]
    elif raw.startswith("body:"):
        forced, needle = "body", raw[5:]
    needle = fold_search(needle)
    bare = bare_trigger(needle)
    if not needle:
        return 0
    use = forced or scope or "all"
    score = 0
    triggers = list(fields["triggers"])
    bares = list(fields["bares"])
    if use in {"all", "name"}:
        if needle in triggers or bare in bares:
            score = max(score, 120)
        elif any(item.startswith(needle) or item_bare.startswith(bare) for item, item_bare in zip(triggers, bares)):
            score = max(score, 95)
        elif any(word_hit(item, needle) or (bare and word_hit(item_bare, bare)) for item, item_bare in zip(triggers, bares)):
            score = max(score, 78)
        elif len(bare) >= 3 and any(needle in item or bare in item_bare for item, item_bare in zip(triggers, bares)):
            score = max(score, 70)
        if needle and needle in fields["label"]:
            score = max(score, 70 if word_hit(fields["label"], needle) else 58)
        if needle and needle in fields["regex"]:
            score = max(score, 64)
        if needle and needle in fields["extra"]:
            score = max(score, 52)
    if use in {"all", "tags"} and needle and needle in fields["tags"]:
        score = max(score, 80 if needle in fields["tags"].split() else 62)
    if use in {"all", "body"} and needle:
        if word_hit(fields["body"], needle) or (bare and bare != needle and word_hit(fields["body"], bare)):
            score = max(score, 48)
        elif len(needle) >= 4 and needle in fields["body"]:
            score = max(score, 18)
    if use == "all" and (("." in needle) or ("/" in needle)) and needle in fields["file"]:
        score = max(score, 40)
    return score


def snippet_score(snip: dict[str, Any], query: str, scope: str) -> int:
    tokens = [part for part in fold_search(query).split() if part]
    if not tokens:
        return 1
    fields = snippet_search_fields(snip)
    total = 0
    for token in tokens:
        score = token_score(token, fields, scope or "all")
        if score <= 0:
            return 0
        total += score
    # Prefer shorter exact trigger hits over long accidental matches.
    trigger_len = min((len(bare_trigger(item)) for item in (snip.get("all_triggers") or []) if item), default=99)
    return total * 1000 - trigger_len


def matches_query(snip: dict[str, Any], query: str, scope: str) -> bool:
    return snippet_score(snip, query, scope) > 0


def normalize_theme(data: Any, fallback_name: str = "custom") -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("Тема должна быть JSON-объектом")
    colors = data.get("theme_colors") or data.get("variables") or data.get("colors") or data
    if not isinstance(colors, dict):
        raise ValueError("В теме нет цветовой палитры")
    name = str(data.get("name") or fallback_name)
    return {"name": name, "colors": colors, "source": data.get("source") or ""}


def rgb_floats_to_hex(raw: Any) -> str:
    if isinstance(raw, bytes):
        text = raw.decode("ascii", "ignore")
    else:
        text = str(raw or "")
    parts = [p for p in text.replace("\x00", " ").split() if p]
    if len(parts) < 3:
        raise ValueError("Не удалось прочитать цвет темы")
    rgb = [max(0, min(255, round(float(part) * 255))) for part in parts[:3]]
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def nscolor_to_hex(value: Any) -> str:
    if isinstance(value, str) and value.startswith("#"):
        return value
    if not isinstance(value, (bytes, bytearray)):
        raise ValueError("Неизвестный формат цвета Terminal")
    payload = plistlib.loads(bytes(value))
    objects = payload.get("$objects") if isinstance(payload, dict) else None
    if not isinstance(objects, list):
        raise ValueError("Не удалось разобрать цвет Terminal")
    for item in objects:
        if isinstance(item, dict) and "NSRGB" in item:
            return rgb_floats_to_hex(item["NSRGB"])
        if isinstance(item, dict) and "NSWhite" in item:
            white = item["NSWhite"]
            if isinstance(white, bytes):
                white = white.decode("ascii", "ignore")
            level = max(0, min(255, round(float(str(white).split()[0]) * 255)))
            return "#{:02x}{:02x}{:02x}".format(level, level, level)
    raise ValueError("В теме Terminal нет RGB-цвета")


def is_neutral_hex(color: str) -> bool:
    hex_color = color.lstrip("#")
    if len(hex_color) != 6:
        return True
    rgb = [int(hex_color[i : i + 2], 16) for i in (0, 2, 4)]
    return max(rgb) - min(rgb) < 28


def mix_hex(left: str, right: str, amount: float) -> str:
    def parts(color: str) -> tuple[int, int, int]:
        hex_color = color.lstrip("#")
        return int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)

    a = parts(left)
    b = parts(right)
    mixed = [round(x + (y - x) * amount) for x, y in zip(a, b)]
    return "#{:02x}{:02x}{:02x}".format(*mixed)


def parse_terminal_theme(raw: bytes, fallback_name: str = "terminal") -> dict[str, Any]:
    data = plistlib.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Файл .terminal повреждён")
    mapping = {
        "background": "BackgroundColor",
        "foreground": "TextColor",
        "black": "ANSIBlackColor",
        "red": "ANSIRedColor",
        "green": "ANSIGreenColor",
        "brown": "ANSIYellowColor",
        "blue": "ANSIBlueColor",
        "magenta": "ANSIMagentaColor",
        "cyan": "ANSICyanColor",
        "white": "ANSIWhiteColor",
        "light_black": "ANSIBrightBlackColor",
        "light_red": "ANSIBrightRedColor",
        "light_green": "ANSIBrightGreenColor",
        "light_brown": "ANSIBrightYellowColor",
        "light_blue": "ANSIBrightBlueColor",
        "light_magenta": "ANSIBrightMagentaColor",
        "light_cyan": "ANSIBrightCyanColor",
        "light_white": "ANSIBrightWhiteColor",
        "selection": "SelectionColor",
        "cursor": "CursorColor",
    }
    colors: dict[str, str] = {}
    for dest, source in mapping.items():
        if source in data:
            colors[dest] = nscolor_to_hex(data[source])
    if "background" not in colors or "foreground" not in colors:
        raise ValueError("В теме Terminal нет фона или цвета текста")
    colors["panel"] = mix_hex(colors["background"], colors["foreground"], 0.06)
    colors["titlebar"] = colors["panel"]
    colors["inputBg"] = mix_hex(colors["background"], colors["foreground"], 0.1)
    accent_candidates = [colors.get("cursor"), colors.get("blue"), colors.get("green"), colors.get("cyan"), colors["foreground"]]
    colors["accent"] = next((color for color in accent_candidates if color and not is_neutral_hex(color)), colors["foreground"])
    colors["muted"] = colors.get("light_black") or mix_hex(colors["foreground"], colors["background"], 0.35)
    colors["line"] = colors.get("selection") or colors["muted"]
    name = str(data.get("name") or fallback_name)
    return {"name": name, "colors": colors}


def canonicalize_theme_url(url: str) -> str:
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    path = unquote(parsed.path)
    if host in {"github.com", "www.github.com"} and "/blob/" in path:
        # /owner/repo/blob/branch/path -> raw.githubusercontent.com/owner/repo/branch/path
        parts = path.lstrip("/").split("/")
        if len(parts) >= 5 and parts[2] == "blob":
            owner, repo, _blob, branch = parts[:4]
            rest = "/".join(parts[4:])
            return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{quote(rest)}"
    return url.strip()


def _is_public_http_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if parsed.username or parsed.password:
        return False
    if host in {"localhost"} or host.endswith(".local"):
        return False
    allowed_hosts = {"raw.githubusercontent.com", "api.github.com", "github.com"}
    if host in allowed_hosts or host.endswith(".githubusercontent.com"):
        return True
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
            or not ip.is_global
        ):
            return False
    return True


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        if not _is_public_http_url(newurl):
            raise urllib.error.URLError("Недопустимый адрес перенаправления")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_url(url: str, limit: int = 400_000) -> bytes:
    if not _is_public_http_url(url):
        raise ValueError("Разрешены только публичные https-ссылки")
    req = urllib.request.Request(url, headers={"User-Agent": "espanso-snippets/1.3", "Accept": "*/*"})
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    try:
        with opener.open(req, timeout=12) as resp:
            final = resp.geturl()
            if not _is_public_http_url(final):
                raise ValueError("Недопустимый адрес перенаправления")
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = resp.read(min(65536, limit - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise ValueError("Файл темы слишком большой")
                chunks.append(chunk)
            return b"".join(chunks)
    except urllib.error.URLError as exc:
        raise ValueError(f"Не удалось загрузить тему: {exc}") from exc


def fetch_remote_theme(url: str) -> dict[str, Any]:
    url = canonicalize_theme_url(url)
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Нужен http или https URL")
    raw = download_url(url)
    path = unquote(parsed.path).lower()
    if path.endswith(".terminal") or raw.lstrip().startswith(b"<?xml") or raw.lstrip().startswith(b"bplist"):
        theme = parse_terminal_theme(raw, fallback_name=Path(unquote(parsed.path)).stem or "terminal")
        theme["source"] = url
        return theme
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("По ссылке должен быть JSON или файл .terminal") from exc
    theme = normalize_theme(data, fallback_name=Path(unquote(parsed.path)).stem or "remote")
    theme["source"] = url
    return theme


def load_terminal_theme_catalog(force: bool = False) -> list[dict[str, str]]:
    cached = load_json_file(theme_catalog_path(), {})
    now = time.time()
    if (
        not force
        and isinstance(cached, dict)
        and isinstance(cached.get("themes"), list)
        and now - float(cached.get("fetched_at") or 0) < 86400
    ):
        return [item for item in cached["themes"] if isinstance(item, dict) and item.get("name") and item.get("url")]
    raw = download_url(TERMINAL_THEME_API, limit=800_000)
    try:
        listing = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Не удалось получить список тем Terminal") from exc
    themes: list[dict[str, str]] = []
    if isinstance(listing, list):
        for item in listing:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            if not name.endswith(".terminal"):
                continue
            themes.append(
                {
                    "name": Path(name).stem,
                    "url": str(item.get("download_url") or (TERMINAL_THEME_RAW + quote(name))),
                }
            )
    themes.sort(key=lambda item: item["name"].lower())
    save_json_file(theme_catalog_path(), {"fetched_at": now, "themes": themes, "source": TERMINAL_THEME_REPO})
    return themes


def to_plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): to_plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_plain(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def is_package_rel(rel: str) -> bool:
    return rel.replace("\\", "/").startswith("packages/")


def match_dir(config_dir: Path) -> Path:
    return (config_dir / "match").resolve()


def safe_match_path(config_dir: Path, rel: str) -> Path:
    rel = rel.replace("\\", "/").lstrip("/")
    if not rel or ".." in Path(rel).parts:
        raise ValueError("Некорректный путь к файлу")
    if not (rel.endswith(".yml") or rel.endswith(".yaml")):
        raise ValueError("Нужен YAML-файл")
    root = match_dir(config_dir)
    logical = (root / rel)
    # Логическая проверка пути внутри match/ (без resolve): разрешаем symlink-пакеты,
    # которые указывают наружу (например /mnt/packages/...), как это делает сам Espanso.
    try:
        logical.resolve().relative_to(root.resolve())  # обычный путь внутри match
    except Exception:
        # Если это symlink внутри match/ (распространённый корпоративный сценарий),
        # доверяем логическому пути и открываем реальную цель.
        try:
            logical.relative_to(root)
        except Exception:
            raise ValueError("Путь вне папки match")
        if not logical.is_symlink() and not any(p.is_symlink() for p in logical.parents):
            raise ValueError("Путь вне папки match")
    return logical.resolve()


def _iter_match_yaml_files(root: Path):
    """Yield (logical_path_under_root, real_file_path).

    rglob() не заходит в symlink-директории (типичный кейс: packages/<name> -> /mnt/...).
    Поэтому обходим вручную и разворачиваем symlink-папки, сохраняя логический путь
    внутри match/ (важно для UI/ID и совместимости с Espanso).
    """
    if not root.exists():
        return
    seen: set[str] = set()
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for path in entries:
            try:
                real = path.resolve()
            except OSError:
                real = path
            key = str(real)
            try:
                if path.is_dir():
                    if key in seen:
                        continue
                    seen.add(key)
                    stack.append(path)
                    continue
            except OSError:
                continue
            if not path.is_file():
                continue
            yield path, real


def list_match_files(config_dir: Path) -> list[dict[str, Any]]:
    root = match_dir(config_dir)
    files: list[dict[str, Any]] = []
    if not root.exists():
        return files
    for path, _real in sorted(_iter_match_yaml_files(root), key=lambda item: item[0].relative_to(root).as_posix()):
        if path.suffix not in {".yml", ".yaml"}:
            continue
        rel = path.relative_to(root).as_posix()
        # Espanso игнорирует файлы с "_" и скрытые (dot-файлы и dot-каталоги).
        if path.name.startswith("_") or any(part.startswith(".") for part in rel.split("/")):
            continue
        files.append(
            {
                "id": rel,
                "name": path.name,
                "package": is_package_rel(rel),
                "label": package_label(rel) if is_package_rel(rel) else rel,
            }
        )
    return files


def package_label(rel: str) -> str:
    parts = rel.split("/")
    if len(parts) >= 2:
        return parts[1]
    return rel


def load_yaml_file(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        data = CommentedMap()
        data["matches"] = CommentedSeq()
        return data
    data = YAML_RT.load(text)
    if data is None:
        data = CommentedMap()
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: ожидался YAML-объект")
    if "matches" not in data or data["matches"] is None:
        data["matches"] = CommentedSeq()
    if not isinstance(data["matches"], list):
        raise ValueError(f"{path.name}: поле matches должно быть списком")
    return data


def dump_yaml_file(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        YAML_RT.dump(data, fh)
    tmp.replace(path)


def backup_file(path: Path, rel: str) -> None:
    if not path.exists():
        return
    dest_dir = backup_root() / rel.replace("/", "__")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{now_stamp()}.yml"
    shutil.copy2(path, dest)
    backups = sorted(dest_dir.glob("*.yml"))
    for old in backups[:-BACKUP_KEEP]:
        old.unlink(missing_ok=True)


def content_kind(match: dict[str, Any]) -> str:
    for key in ("replace", "markdown", "html", "form", "image_path"):
        if key in match and match.get(key) not in (None, ""):
            return key
    return "replace"


def triggers_of(match: dict[str, Any]) -> list[str]:
    if match.get("triggers"):
        return [str(t) for t in match["triggers"]]
    if match.get("trigger") not in (None, ""):
        return [str(match["trigger"])]
    if match.get("regex") not in (None, ""):
        return [str(match["regex"])]
    return []


def preview_text(match: dict[str, Any]) -> str:
    for key in ("replace", "markdown", "html", "form", "image_path"):
        value = match.get(key)
        if value:
            text = str(value).strip().replace("\n", " ")
            return text[:180]
    if match.get("label"):
        return str(match["label"])
    return ""


def serialize_match(match: Any, file_id: str, index: int) -> dict[str, Any]:
    plain = to_plain(match) if isinstance(match, dict) else {}
    extra = {k: v for k, v in plain.items() if k not in KNOWN_MATCH_KEYS}
    vars_ = plain.get("vars") or []
    has_form = bool(plain.get("form")) or any(
        isinstance(v, dict) and v.get("type") == "form" for v in vars_
    )
    has_choice = any(isinstance(v, dict) and v.get("type") == "choice" for v in vars_)
    return {
        "file": file_id,
        "index": index,
        "package": is_package_rel(file_id),
        "trigger": plain.get("trigger"),
        "triggers": plain.get("triggers"),
        "regex": plain.get("regex"),
        "replace": plain.get("replace"),
        "markdown": plain.get("markdown"),
        "html": plain.get("html"),
        "image_path": plain.get("image_path"),
        "form": plain.get("form"),
        "form_fields": plain.get("form_fields"),
        "vars": vars_,
        "label": plain.get("label") or "",
        "search_terms": plain.get("search_terms") or [],
        "word": bool(plain.get("word")),
        "left_word": bool(plain.get("left_word")),
        "right_word": bool(plain.get("right_word")),
        "propagate_case": bool(plain.get("propagate_case")),
        "uppercase_style": plain.get("uppercase_style") or "",
        "force_mode": plain.get("force_mode") or "",
        "comment": plain.get("comment") or "",
        "kind": content_kind(plain),
        "preview": preview_text(plain),
        "all_triggers": triggers_of(plain),
        "has_vars": bool(vars_),
        "has_form": has_form,
        "has_choice": has_choice,
        "extra": extra,
        "tags": [],
    }


def collect_snippets(config_dir: Path) -> list[dict[str, Any]]:
    snippets: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    stored_tags = load_tags()
    for info in list_match_files(config_dir):
        path = safe_match_path(config_dir, info["id"])
        try:
            data = load_yaml_file(path)
        except Exception as exc:  # noqa: BLE001
            errors.append({"file": info["id"], "error": str(exc)})
            continue
        for index, match in enumerate(data.get("matches") or []):
            if not isinstance(match, dict):
                continue
            item = serialize_match(match, info["id"], index)
            item["tags"] = stored_tags.get(tag_key(info["id"], item["all_triggers"]), [])
            snippets.append(item)
    return snippets, errors  # type: ignore[return-value]


def as_yaml_string(value: str, original: Any = None) -> Any:
    if "\n" in value:
        return LiteralScalarString(value)
    if isinstance(original, DoubleQuotedScalarString):
        return DoubleQuotedScalarString(value)
    if isinstance(original, LiteralScalarString) and "\n" not in value:
        return value
    return value


def set_or_delete(mapping: CommentedMap, key: str, value: Any) -> None:
    if value in (None, "", [], {}):
        if key in mapping:
            del mapping[key]
        return
    mapping[key] = value


def apply_bool(mapping: CommentedMap, key: str, value: Any) -> None:
    if value:
        mapping[key] = True
    elif key in mapping:
        del mapping[key]


def vars_from_payload(vars_payload: Any) -> CommentedSeq:
    seq = CommentedSeq()
    if not isinstance(vars_payload, list):
        return seq
    for item in vars_payload:
        if not isinstance(item, dict) or not item.get("name") or not item.get("type"):
            continue
        node = CommentedMap()
        node["name"] = str(item["name"])
        node["type"] = str(item["type"])
        params = item.get("params")
        if isinstance(params, dict) and params:
            pnode = CommentedMap()
            for pk, pv in params.items():
                if pk == "fields" and isinstance(pv, dict):
                    fields = CommentedMap()
                    for fname, fval in pv.items():
                        if isinstance(fval, dict) and fval:
                            fields[str(fname)] = to_commented(fval)
                        else:
                            fields[str(fname)] = None
                    pnode["fields"] = fields
                elif pk == "values" and isinstance(pv, list):
                    values = CommentedSeq()
                    for choice in pv:
                        if not isinstance(choice, dict):
                            continue
                        cnode = CommentedMap()
                        if choice.get("label") not in (None, ""):
                            cnode["label"] = str(choice["label"])
                        cid = choice.get("id")
                        if cid is None:
                            cid = choice.get("label") or ""
                        cnode["id"] = as_yaml_string(str(cid))
                        values.append(cnode)
                    pnode["values"] = values
                elif isinstance(pv, str):
                    pnode[str(pk)] = as_yaml_string(pv)
                else:
                    pnode[str(pk)] = to_commented(pv)
            node["params"] = pnode
        seq.append(node)
    return seq


def to_commented(value: Any) -> Any:
    if isinstance(value, dict):
        node = CommentedMap()
        for k, v in value.items():
            node[str(k)] = to_commented(v)
        return node
    if isinstance(value, list):
        seq = CommentedSeq()
        for item in value:
            seq.append(to_commented(item))
        return seq
    if isinstance(value, str):
        return as_yaml_string(value)
    return value


def apply_payload(match: CommentedMap, payload: dict[str, Any]) -> None:
    triggers = payload.get("triggers")
    trigger = payload.get("trigger")
    regex = payload.get("regex")
    cleaned_triggers = []
    if isinstance(triggers, list):
        cleaned_triggers = [str(t).strip() for t in triggers if str(t).strip()]
    elif isinstance(trigger, str) and trigger.strip():
        cleaned_triggers = [trigger.strip()]

    if regex and str(regex).strip() and not cleaned_triggers:
        set_or_delete(match, "regex", str(regex).strip())
        if "trigger" in match:
            del match["trigger"]
        if "triggers" in match:
            del match["triggers"]
    else:
        if "regex" in match and not (regex and str(regex).strip()):
            del match["regex"]
        elif regex and str(regex).strip():
            match["regex"] = str(regex).strip()
        if len(cleaned_triggers) > 1:
            seq = CommentedSeq()
            for item in cleaned_triggers:
                seq.append(item)
            match["triggers"] = seq
            if "trigger" in match:
                del match["trigger"]
        elif len(cleaned_triggers) == 1:
            match["trigger"] = cleaned_triggers[0]
            if "triggers" in match:
                del match["triggers"]
        else:
            raise ValueError("Нужен триггер или regex")

    kind = payload.get("kind") or "replace"
    for key in ("replace", "markdown", "html", "form", "image_path"):
        if key == kind:
            value = payload.get(key)
            if value is None:
                value = payload.get("content") or ""
            match[key] = as_yaml_string(str(value), match.get(key))
        elif key in match and key != kind:
            del match[key]

    if kind == "form":
        fields = payload.get("form_fields")
        if isinstance(fields, dict) and fields:
            match["form_fields"] = to_commented(fields)
        elif "form_fields" in match and not fields:
            del match["form_fields"]
    elif "form_fields" in match and kind != "form":
        del match["form_fields"]

    set_or_delete(match, "label", (payload.get("label") or "").strip())
    terms = payload.get("search_terms") or []
    if isinstance(terms, str):
        terms = [t.strip() for t in terms.split(",") if t.strip()]
    else:
        terms = [str(t).strip() for t in terms if str(t).strip()]
    if terms:
        seq = CommentedSeq()
        for term in terms:
            seq.append(term)
        match["search_terms"] = seq
    elif "search_terms" in match:
        del match["search_terms"]

    apply_bool(match, "word", payload.get("word"))
    apply_bool(match, "left_word", payload.get("left_word"))
    apply_bool(match, "right_word", payload.get("right_word"))
    apply_bool(match, "propagate_case", payload.get("propagate_case"))
    set_or_delete(match, "uppercase_style", payload.get("uppercase_style") or "")
    set_or_delete(match, "force_mode", payload.get("force_mode") or "")
    set_or_delete(match, "comment", (payload.get("comment") or "").strip())

    vars_payload = payload.get("vars")
    if vars_payload:
        match["vars"] = vars_from_payload(vars_payload)
    elif "vars" in match:
        del match["vars"]


def new_match_node(payload: dict[str, Any]) -> CommentedMap:
    node = CommentedMap()
    apply_payload(node, payload)
    return node


def find_duplicates(snippets: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for snip in snippets:
        for trig in snip["all_triggers"]:
            buckets.setdefault(trig, []).append(
                {"file": snip["file"], "index": snip["index"], "trigger": trig}
            )
    return {k: v for k, v in buckets.items() if len(v) > 1}


class Store:
    def __init__(self, config_dir: Path):
        self.config_dir = config_dir
        self.lock = threading.Lock()
        self.usage_path = app_data_dir() / "usage.json"
        self._stats_supported: bool | None = None

    def _local_usage(self) -> dict[str, int]:
        try:
            data = json.loads(self.usage_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): max(0, int(v)) for k, v in data.items()}
        except (OSError, ValueError, TypeError):
            pass
        return {}

    def record_usage(self, triggers: list[str]) -> dict[str, int]:
        """Учитываем копирования из приложения, чтобы рейтинг работал даже без espanso stats."""
        with self.lock:
            counts = self._local_usage()
            for trig in triggers:
                trig = str(trig or "").strip()
                if trig:
                    counts[trig] = counts.get(trig, 0) + 1
            tmp = self.usage_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(counts, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.usage_path)
            return counts

    def combined_usage(self) -> dict[str, int]:
        counts = dict(self._local_usage())
        for trig, cnt in self._usage_counts().items():
            counts[trig] = counts.get(trig, 0) + cnt
        return counts

    def status(self) -> dict[str, Any]:
        running = is_espanso_running()
        version = None
        try:
            proc = run_espanso(["--version"])
            version = (proc.stdout or proc.stderr).strip()
        except Exception:
            version = None
        snippets, errors = collect_snippets(self.config_dir)
        return {
            "app_version": app_version(),
            "server_pid": os.getpid(),
            "config_dir": str(self.config_dir),
            "match_dir": str(match_dir(self.config_dir)),
            "espanso_found": bool(which_espanso()),
            "espanso_running": running,
            "espanso_version": version,
            "files": list_match_files(self.config_dir),
            "snippet_count": len(snippets),
            "errors": errors,
            "duplicates": find_duplicates(snippets),
            "stats_enabled": stats_recording_enabled(self.config_dir),
        }

    def snippets(self, query: str = "", file_id: str = "", scope: str = "all", tag: str = "") -> dict[str, Any]:
        snippets, errors = collect_snippets(self.config_dir)
        if file_id:
            snippets = [s for s in snippets if s["file"] == file_id]
        if tag:
            snippets = [s for s in snippets if tag in (s.get("tags") or [])]
        if query.strip():
            ranked = []
            for snip in snippets:
                score = snippet_score(snip, query, scope or "all")
                if score > 0:
                    ranked.append((score, snip))
            ranked.sort(key=lambda item: (-item[0], fold_search(item[1].get("trigger") or ""), item[1].get("file") or ""))
            snippets = [snip for _score, snip in ranked]
        all_tags = sorted({tag for snip in collect_snippets(self.config_dir)[0] for tag in snip.get("tags") or []})
        meta = ensure_tag_meta(all_tags)
        return {
            "snippets": snippets,
            "errors": errors,
            "duplicates": find_duplicates(collect_snippets(self.config_dir)[0]),
            "tags": all_tags,
            "tag_meta": {name: meta.get(name) or normalize_tag_meta({}, name) for name in all_tags},
        }

    def get_snippet(self, file_id: str, index: int) -> dict[str, Any]:
        path = safe_match_path(self.config_dir, file_id)
        data = load_yaml_file(path)
        matches = data["matches"]
        if index < 0 or index >= len(matches):
            raise IndexError("Сниппет не найден")
        item = serialize_match(matches[index], file_id, index)
        item["tags"] = load_tags().get(tag_key(file_id, item["all_triggers"]), [])
        meta = ensure_tag_meta(item["tags"])
        item["tag_meta"] = {name: meta.get(name) or normalize_tag_meta({}, name) for name in item["tags"]}
        return item

    def save_snippet(self, payload: dict[str, Any]) -> dict[str, Any]:
        file_id = payload.get("file")
        if not file_id:
            raise ValueError("Не указан файл")
        path = safe_match_path(self.config_dir, file_id)
        with self.lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                data = load_yaml_file(path)
            else:
                data = CommentedMap()
                data["matches"] = CommentedSeq()
            matches = data["matches"]
            index = payload.get("index")
            if index is None:
                matches.append(new_match_node(payload))
                index = len(matches) - 1
            else:
                index = int(index)
                if index < 0 or index >= len(matches):
                    raise IndexError("Сниппет не найден")
                expected = payload.get("expected_triggers")
                current = triggers_of(to_plain(matches[index]))
                if expected is not None and list(expected) != current:
                    raise RuntimeError("Файл изменился снаружи. Обновите список и попробуйте снова.")
                if not isinstance(matches[index], dict):
                    matches[index] = CommentedMap()
                apply_payload(matches[index], payload)
            backup_file(path, file_id)
            dump_yaml_file(path, data)
            saved = serialize_match(matches[index], file_id, index)
            tags = load_tags()
            old_triggers = payload.get("expected_triggers") or []
            if old_triggers:
                tags.pop(tag_key(file_id, list(old_triggers)), None)
            move_from = payload.get("_move_from_key")
            if move_from:
                tags.pop(str(move_from), None)
            new_tags = normalize_tags(payload.get("tags"))
            key = tag_key(file_id, saved["all_triggers"])
            if new_tags:
                tags[key] = new_tags
            else:
                tags.pop(key, None)
            save_tags(tags)
            saved["tags"] = new_tags
            saved["tag_meta"] = ensure_tag_meta(new_tags, payload.get("tag_meta"))
        reload = self._auto_reload_after_change()
        saved["espanso_reload_ok"] = bool(reload.get("ok"))
        saved["espanso_reload_error"] = str(reload.get("stderr") or "") if not reload.get("ok") else ""
        return saved

    def set_snippet_tags(self, file_id: str, index: int, raw_tags: Any, tag_meta: Any = None) -> dict[str, Any]:
        path = safe_match_path(self.config_dir, file_id)
        with self.lock:
            data = load_yaml_file(path)
            matches = data["matches"]
            if index < 0 or index >= len(matches):
                raise IndexError("Сниппет не найден")
            item = serialize_match(matches[index], file_id, index)
            new_tags = normalize_tags(raw_tags)
            tags = load_tags()
            key = tag_key(file_id, item["all_triggers"])
            if new_tags:
                tags[key] = new_tags
            else:
                tags.pop(key, None)
            save_tags(tags)
            item["tags"] = new_tags
            item["tag_meta"] = ensure_tag_meta(new_tags, tag_meta)
            return item

    def delete_snippet(self, file_id: str, index: int, expected: list[str] | None) -> dict[str, Any]:
        path = safe_match_path(self.config_dir, file_id)
        with self.lock:
            data = load_yaml_file(path)
            matches = data["matches"]
            if index < 0 or index >= len(matches):
                raise IndexError("Сниппет не найден")
            current = triggers_of(to_plain(matches[index]))
            if expected is not None and list(expected) != current:
                raise RuntimeError("Файл изменился снаружи. Обновите список и попробуйте снова.")
            backup_file(path, file_id)
            del matches[index]
            dump_yaml_file(path, data)
            tags = load_tags()
            tags.pop(tag_key(file_id, current), None)
            save_tags(tags)
        return self._auto_reload_after_change()

    def create_file(self, rel: str) -> dict[str, Any]:
        if not rel.endswith(".yml") and not rel.endswith(".yaml"):
            rel = rel + ".yml"
        path = safe_match_path(self.config_dir, rel)
        if path.exists():
            raise FileExistsError("Такой файл уже есть")
        path.parent.mkdir(parents=True, exist_ok=True)
        data = CommentedMap()
        data["matches"] = CommentedSeq()
        dump_yaml_file(path, data)
        reload = self._auto_reload_after_change()
        return {
            "id": rel,
            "espanso_reload_ok": bool(reload.get("ok")),
            "espanso_reload_error": str(reload.get("stderr") or "") if not reload.get("ok") else "",
        }

    @staticmethod
    def _stats_unsupported(output: str) -> bool:
        low = (output or "").lower()
        return any(marker in low for marker in STATS_UNSUPPORTED_MARKERS)

    def _usage_counts(self) -> dict[str, int]:
        now = time.time()
        if getattr(self, "_usage_ts", 0) and now - self._usage_ts < 30:
            return getattr(self, "_usage_counts_cache", {})
        counts: dict[str, int] = {}
        if self._stats_supported is not False:
            try:
                proc = run_espanso(["stats", "--json", "--period", "all", "--count", "100"])
                output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
                if self._stats_unsupported(output):
                    self._stats_supported = False
                elif proc.returncode == 0:
                    self._stats_supported = True
                    for row in parse_stats_output(proc.stdout or proc.stderr or "")["top"]:
                        counts[row["trigger"]] = row["count"]
            except Exception:  # noqa: BLE001
                pass
        self._usage_ts = now
        self._usage_counts_cache = counts
        return counts

    def quick(self, query: str = "", limit: int = 30) -> dict[str, Any]:
        """Компактный список для палитры ⌥⌘E с учётом частоты раскрытий."""
        snippets, _errors = collect_snippets(self.config_dir)
        counts = self.combined_usage()
        q = (query or "").strip()
        ranked: list[tuple[int, int, str, dict[str, Any]]] = []
        for snip in snippets:
            if q:
                score = snippet_score(snip, q, "all")
                if score <= 0:
                    continue
            else:
                score = 1
            count = max((counts.get(t, 0) for t in (snip.get("all_triggers") or [])), default=0)
            if snip.get("regex"):
                count = max(count, counts.get(str(snip["regex"]), 0))
            trig = (snip.get("trigger") or (snip.get("all_triggers") or [""])[0] or "").lower()
            ranked.append((score, count, trig, snip))
        # Без запроса — чистый рейтинг популярности, при запросе — релевантность, затем частота.
        ranked.sort(key=lambda item: (-item[0], -item[1], item[2]) if q else (-item[1], item[2]))
        limit = max(1, min(int(limit or 30), 100))
        items = []
        for score, count, _trig, snip in ranked[:limit]:
            items.append(
                {
                    "file": snip["file"],
                    "index": snip["index"],
                    "trigger": snip.get("trigger") or (snip.get("all_triggers") or [""])[0] or "",
                    "all_triggers": snip.get("all_triggers") or [],
                    "label": snip.get("label") or "",
                    "preview": snip.get("preview") or "",
                    "tags": snip.get("tags") or [],
                    "kind": snip.get("kind") or "",
                    "count": count,
                    "package": bool(snip.get("package")),
                    "has_vars": bool(snip.get("has_vars")),
                }
            )
        return {"items": items, "query": q}

    def stats(self, period: str = "all", count: int = 20) -> dict[str, Any]:
        period = period if period in STATS_PERIODS else "all"
        count = max(1, min(int(count or 20), 100))
        enabled = stats_recording_enabled(self.config_dir)
        parsed = {"total": 0, "unique": 0, "top": []}
        error = ""
        stats_supported = self._stats_supported is not False
        if stats_supported:
            try:
                proc = run_espanso(["stats", "--json", "--period", period, "--count", str(count)])
                output = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
                if self._stats_unsupported(output):
                    # Старые версии Espanso не знают подкоманду stats: рейтинг работает
                    # по раскрытиям через приложение, без ошибки в интерфейсе.
                    self._stats_supported = False
                    stats_supported = False
                elif proc.returncode != 0 and "No statistics recorded yet" not in output:
                    error = (proc.stderr or proc.stdout or "espanso stats failed").strip().splitlines()[0][:300]
                else:
                    self._stats_supported = True
                    parsed = parse_stats_output(proc.stdout or proc.stderr or "")
            except FileNotFoundError as exc:
                error = str(exc)
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
        snippets, _errors = collect_snippets(self.config_dir)
        espanso_counts = {row["trigger"]: row["count"] for row in parsed["top"]}
        local_counts = self._local_usage()
        merged = dict(espanso_counts)
        for trig, cnt in local_counts.items():
            merged[trig] = merged.get(trig, 0) + cnt
        top_items = [{"trigger": trig, "count": cnt} for trig, cnt in merged.items() if cnt > 0]
        top_items.sort(key=lambda row: (-row["count"], fold_search(row["trigger"])))
        local_total = sum(local_counts.values())
        return {
            "enabled": enabled,
            "period": period,
            "count": count,
            "total": int(parsed["total"]) + local_total,
            "unique": len(merged),
            "top": match_stats_to_snippets(top_items[:count], snippets),
            "error": error,
            "stats_supported": stats_supported,
        }

    def enable_stats(self) -> dict[str, Any]:
        with self.lock:
            path = enable_stats_recording(self.config_dir)
        reload = self.reload_espanso()
        return {
            "ok": True,
            "enabled": stats_recording_enabled(self.config_dir),
            "file": str(path),
            "reload": reload,
        }

    def _auto_reload_after_change(self) -> dict[str, Any]:
        """Espanso на Linux часто не ловит атомарную замену файла и новые файлы без перезапуска."""
        if os.environ.get("ESPANSO_SNIPPETS_NO_AUTO_RESTART") == "1" or not which_espanso():
            return {"ok": True, "skipped": True}
        return self.reload_espanso()

    def reload_espanso(self) -> dict[str, Any]:
        outputs: list[str] = []
        try:
            proc = run_espanso(["restart"], timeout=20.0)
            outputs.extend([proc.stdout, proc.stderr])
        except FileNotFoundError as exc:
            return {"ok": False, "stdout": "", "stderr": str(exc)}
        except Exception as exc:  # noqa: BLE001
            outputs.append(f"restart error: {exc}")

        time.sleep(0.4)
        running = is_espanso_running()
        if not running:
            # Демон мог не подняться после stop или быть запущен через systemd user service.
            try:
                proc = run_espanso(["start"], timeout=20.0)
                outputs.extend([proc.stdout, proc.stderr])
            except Exception as exc:  # noqa: BLE001
                outputs.append(f"start error: {exc}")
            time.sleep(0.6)
            running = is_espanso_running()

        if not running and sys.platform.startswith("linux") and shutil.which("systemctl"):
            try:
                sc = subprocess.run(
                    ["systemctl", "--user", "restart", "espanso.service"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                if sc.stdout or sc.stderr:
                    outputs.append((sc.stdout + sc.stderr).strip())
            except Exception as exc:  # noqa: BLE001
                outputs.append(f"systemctl error: {exc}")
            time.sleep(0.6)
            running = is_espanso_running()

        text_out = "\n".join(p.strip() for p in outputs if p and p.strip()).strip()
        result = {"ok": running, "stdout": text_out, "stderr": text_out if not running else ""}
        print(f"Espanso reload: ok={result['ok']} {text_out[-600:]}", file=sys.stderr, flush=True)
        return result


STORE: Store | None = None
WINDOW_OPEN = False
MAIN_WINDOW: Any = None
QUICK_WINDOW: Any = None
QUICK_VISIBLE = False


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def _json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 2_000_000:
            raise ValueError("Слишком большой запрос")
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Ожидался JSON-объект")
        return data

    def _check_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        parsed = urlparse(origin)
        host = (parsed.hostname or "").lower()
        return parsed.scheme in {"http", "https"} and host in {"127.0.0.1", "localhost", "::1"}

    def _error(self, exc: Exception) -> None:
        if isinstance(exc, IndexError):
            self._json(404, {"error": str(exc)})
        elif isinstance(exc, FileExistsError):
            self._json(409, {"error": str(exc)})
        elif isinstance(exc, RuntimeError):
            self._json(409, {"error": str(exc)})
        elif isinstance(exc, (ValueError, json.JSONDecodeError)):
            self._json(400, {"error": str(exc)})
        else:
            self._json(500, {"error": str(exc)})

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path in ("/quick", "/quick/"):
            self.path = "/quick.html"
        if parsed.path.startswith("/api/") and self.client_address[0] not in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}:
            self._json(403, {"error": "Доступ разрешён только локально"})
            return
        if parsed.path == "/api/status":
            try:
                assert STORE is not None
                self._json(200, STORE.status())
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/snippets":
            global MAIN_PAGE_READY_AT
            MAIN_PAGE_READY_AT = time.time()
            try:
                assert STORE is not None
                qs = parse_qs(parsed.query)
                query = (qs.get("q") or [""])[0]
                file_id = (qs.get("file") or [""])[0]
                scope = (qs.get("scope") or ["all"])[0]
                tag = (qs.get("tag") or [""])[0]
                self._json(200, STORE.snippets(query, file_id, scope, tag))
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/quick":
            try:
                assert STORE is not None
                qs = parse_qs(parsed.query)
                query = (qs.get("q") or [""])[0]
                limit = int((qs.get("limit") or ["30"])[0])
                self._json(200, STORE.quick(query, limit))
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/snippet":
            try:
                assert STORE is not None
                qs = parse_qs(parsed.query)
                file_id = (qs.get("file") or [""])[0]
                index = int((qs.get("index") or ["-1"])[0])
                self._json(200, STORE.get_snippet(file_id, index))
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/stats":
            try:
                assert STORE is not None
                qs = parse_qs(parsed.query)
                period = (qs.get("period") or ["all"])[0]
                count = int((qs.get("count") or ["20"])[0])
                self._json(200, STORE.stats(period, count))
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/update/check":
            try:
                self._json(200, check_for_updates())
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/tags":
            try:
                assert STORE is not None
                snippets, _errors = collect_snippets(STORE.config_dir)
                names = sorted({tag for snip in snippets for tag in snip.get("tags") or []})
                meta = ensure_tag_meta(names)
                self._json(200, {"tags": names, "tag_meta": {name: meta[name] for name in names}})
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/commands":
            try:
                qs = parse_qs(parsed.query)
                query = (qs.get("q") or [""])[0].strip().lower().replace("ё", "е")
                kind = (qs.get("type") or ["all"])[0].strip().lower()
                items = load_commands()
                if kind in COMMAND_TYPES:
                    items = [cmd for cmd in items if cmd["type"] == kind]
                if query:
                    items = [
                        cmd for cmd in items
                        if query in f"{cmd['title']} {cmd['command']} {cmd['description']} {cmd['type']}".lower().replace("ё", "е")
                    ]
                self._json(200, {"commands": sorted_commands(items)})
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/themes":
            try:
                saved = load_json_file(themes_path(), {"themes": []})
                self._json(200, saved if isinstance(saved, dict) else {"themes": []})
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/theme":
            try:
                qs = parse_qs(parsed.query)
                url = (qs.get("url") or [""])[0]
                self._json(200, fetch_remote_theme(url))
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/theme-catalog":
            try:
                qs = parse_qs(parsed.query)
                force = (qs.get("refresh") or [""])[0] in {"1", "true", "yes"}
                self._json(200, {"themes": load_terminal_theme_catalog(force), "source": TERMINAL_THEME_REPO})
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if not self._check_origin():
                self._json(403, {"error": "Недопустимый источник запроса"})
                return
            assert STORE is not None
            payload = self._read_json()
            if parsed.path == "/api/snippet":
                self._json(200, STORE.save_snippet(payload))
                return
            if parsed.path == "/api/file":
                self._json(200, STORE.create_file(str(payload.get("name") or "").strip()))
                return
            if parsed.path == "/api/reload":
                self._json(200, STORE.reload_espanso())
                return
            if parsed.path == "/api/window/focus":
                # сервер ответил => экземпляр уже запущен; поднимаем его окно
                focus_app_window()
                self._json(200, {"ok": True})
                return
            if parsed.path == "/api/client-error":
                msg = str(payload.get("message") or "")[:1000]
                src = str(payload.get("source") or "")[:300]
                print(f"[client-js-error] {msg} ({src})", file=sys.stderr, flush=True)
                self._json(200, {"ok": True})
                return
            if parsed.path == "/api/usage":
                triggers = payload.get("triggers")
                if not isinstance(triggers, list) or not triggers:
                    file_id = str(payload.get("file") or "")
                    index = int(payload.get("index", -1))
                    snip = STORE.get_snippet(file_id, index)
                    triggers = list(snip.get("all_triggers") or [])
                    if snip.get("regex"):
                        triggers.append(str(snip["regex"]))
                STORE.record_usage([str(t) for t in triggers])
                self._json(200, {"ok": True})
                return
            if parsed.path == "/api/window/quick":
                open_quick_palette()
                self._json(200, {"ok": True})
                return
            if parsed.path == "/api/stats/enable":
                self._json(200, STORE.enable_stats())
                return
            if parsed.path == "/api/update":
                self._json(200, start_update())
                return
            if parsed.path == "/api/snippet/tags":
                file_id = str(payload.get("file") or "")
                if not file_id or payload.get("index") is None:
                    raise ValueError("Не указан сниппет")
                self._json(200, STORE.set_snippet_tags(file_id, int(payload["index"]), payload.get("tags"), payload.get("tag_meta")))
                return
            if parsed.path == "/api/tags/meta":
                name = str(payload.get("name") or "").strip()
                if not name:
                    raise ValueError("Не указан тег")
                meta = load_tag_meta()
                meta[name] = normalize_tag_meta(payload, name)
                save_tag_meta(meta)
                self._json(200, {"name": name, "meta": meta[name], "tag_meta": meta})
                return
            if parsed.path == "/api/commands":
                payload.pop("id", None)
                item = normalize_command(payload)
                if item is None:
                    raise ValueError("Введите название или команду")
                items = load_commands()
                items.append(item)
                save_commands(items)
                self._json(200, {"command": item, "commands": sorted_commands(items)})
                return
            if parsed.path == "/api/commands/copy":
                cid = str(payload.get("id") or "")
                items = load_commands()
                target = next((cmd for cmd in items if cmd["id"] == cid), None)
                if target is None:
                    raise ValueError("Команда не найдена")
                target["count"] = int(target.get("count") or 0) + 1
                save_commands(items)
                self._json(200, {"command": target, "commands": sorted_commands(items)})
                return
            if parsed.path == "/api/themes":
                theme = normalize_theme(payload, fallback_name=str(payload.get("name") or "custom"))
                saved = load_json_file(themes_path(), {"themes": []})
                themes = saved.get("themes") if isinstance(saved, dict) else []
                if not isinstance(themes, list):
                    themes = []
                themes = [t for t in themes if isinstance(t, dict) and t.get("name") != theme["name"]]
                themes.append(theme)
                save_json_file(themes_path(), {"themes": themes})
                self._json(200, {"themes": themes})
                return
            self._json(404, {"error": "Неизвестный метод"})
        except Exception as exc:  # noqa: BLE001
            self._error(exc)

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if not self._check_origin():
                self._json(403, {"error": "Недопустимый источник запроса"})
                return
            assert STORE is not None
            if parsed.path == "/api/commands":
                payload = self._read_json()
                cid = str(payload.get("id") or "")
                item = normalize_command(payload)
                if item is None:
                    raise ValueError("Введите название или команду")
                items = load_commands()
                idx = next((i for i, cmd in enumerate(items) if cmd["id"] == cid), -1)
                if idx < 0:
                    raise ValueError("Команда не найдена")
                item["id"] = cid
                item["count"] = int(items[idx].get("count") or 0)
                item["created"] = items[idx].get("created") or item["created"]
                items[idx] = item
                save_commands(items)
                self._json(200, {"command": item, "commands": sorted_commands(items)})
                return
            if parsed.path != "/api/snippet":
                self._json(404, {"error": "Неизвестный метод"})
                return
            payload = self._read_json()
            if payload.get("index") is None:
                raise ValueError("Для обновления нужен index")
            self._json(200, STORE.save_snippet(payload))
        except Exception as exc:  # noqa: BLE001
            self._error(exc)

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if not self._check_origin():
                self._json(403, {"error": "Недопустимый источник запроса"})
                return
            assert STORE is not None
            if parsed.path == "/api/commands":
                qs = parse_qs(parsed.query)
                cid = (qs.get("id") or [""])[0]
                items = load_commands()
                remaining = [cmd for cmd in items if cmd["id"] != cid]
                if len(remaining) == len(items):
                    raise ValueError("Команда не найдена")
                save_commands(remaining)
                self._json(200, {"ok": True, "commands": sorted_commands(remaining)})
                return
            if parsed.path != "/api/snippet":
                self._json(404, {"error": "Неизвестный метод"})
                return
            qs = parse_qs(parsed.query)
            file_id = (qs.get("file") or [""])[0]
            index = int((qs.get("index") or ["-1"])[0])
            expected = qs.get("triggers")
            reload = STORE.delete_snippet(file_id, index, expected)
            self._json(200, {
                "ok": True,
                "espanso_reload_ok": bool(reload.get("ok")),
                "espanso_reload_error": str(reload.get("stderr") or "") if not reload.get("ok") else "",
            })
        except Exception as exc:  # noqa: BLE001
            self._error(exc)


def copy_to_clipboard(text: str) -> bool:
    candidates: list[list[str]] = []
    if sys.platform == "darwin":
        candidates.append(["pbcopy"])
    else:
        if shutil.which("wl-copy"):
            candidates.append(["wl-copy"])
        if shutil.which("xclip"):
            candidates.append(["xclip", "-selection", "clipboard"])
        if shutil.which("xsel"):
            candidates.append(["xsel", "--clipboard", "--input"])
    for cmd in candidates:
        try:
            proc = subprocess.run(
                cmd,
                input=text.encode("utf-8"),
                capture_output=True,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def _show_window(win: Any) -> bool:
    if win is None:
        return False
    # pywebview сам маршалит show()/restore() в главный GUI-поток:
    # на macOS BrowserView.show() вызывает makeKeyAndOrderFront_ и activateIgnoringOtherApps_.
    try:
        win.restore()
    except Exception:  # noqa: BLE001
        pass
    try:
        win.show()
    except Exception:  # noqa: BLE001
        pass
    return True


def _position_quick_window(win: Any) -> None:
    """Центрируем палитру по горизонтали, чуть выше центра экрана."""
    try:
        if sys.platform == "darwin":
            from webview.platforms.cocoa import AppHelper, AppKit

            def place() -> None:
                frame = AppKit.NSScreen.mainScreen().frame()
                x = round(frame.origin.x + (frame.size.width - 620) / 2)
                y = round(frame.size.height * 0.16)
                win.move(x, y)

            AppHelper.callAfter(place)
    except Exception:  # noqa: BLE001
        pass


def open_quick_palette() -> bool:
    global QUICK_WINDOW, QUICK_VISIBLE
    if not WINDOW_OPEN or QUICK_WINDOW is None:
        return False
    _position_quick_window(QUICK_WINDOW)
    ok = _show_window(QUICK_WINDOW)
    QUICK_VISIBLE = True
    try:
        QUICK_WINDOW.evaluate_js("window.quickOpen && window.quickOpen()")
    except Exception:  # noqa: BLE001
        pass
    return ok


def is_quick_visible() -> bool:
    if QUICK_WINDOW is None:
        return False
    native = getattr(QUICK_WINDOW, "native", None)
    if native is not None and hasattr(native, "isVisible"):
        try:
            return bool(native.isVisible())
        except Exception:  # noqa: BLE001
            pass
    return QUICK_VISIBLE


def toggle_quick_palette() -> bool:
    global QUICK_VISIBLE
    if is_quick_visible():
        try:
            QUICK_WINDOW.hide()
        except Exception:  # noqa: BLE001
            return False
        QUICK_VISIBLE = False
        return True
    return open_quick_palette()


class DesktopApi:
    """Методы, доступные из JS нативного окна через window.pywebview.api."""

    def copy(self, text: str) -> bool:
        return copy_to_clipboard(text)

    def hide_quick(self) -> bool:
        global QUICK_VISIBLE
        if QUICK_WINDOW is not None:
            try:
                QUICK_WINDOW.hide()
            except Exception:  # noqa: BLE001
                return False
        QUICK_VISIBLE = False
        return True

    def show_main(self) -> bool:
        self.hide_quick()
        return focus_app_window()

    def open_editor(self, file: str, index: int) -> bool:
        focus_app_window()
        if QUICK_WINDOW is not None:
            try:
                QUICK_WINDOW.hide()
            except Exception:  # noqa: BLE001
                pass
        if MAIN_WINDOW is not None:
            try:
                js = f"window.openQuickItem && window.openQuickItem({json.dumps(file)}, {int(index)})"
                MAIN_WINDOW.evaluate_js(js)
            except Exception:  # noqa: BLE001
                pass
        return True


def focus_app_window() -> bool:
    global WINDOW_OPEN
    if not WINDOW_OPEN:
        return False
    try:
        import webview
    except ImportError:
        return False
    windows = getattr(webview, "windows", None) or []
    win = MAIN_WINDOW or (windows[-1] if windows else None)
    return _show_window(win)


HOTKEY_GLOBAL: Any = None  # держим ссылки, чтобы сборщик мусора не удалил callback
HOTKEY_QUEUE = queue.Queue()
HOTKEY_PUMP_STARTED = False


def register_linux_x11_hotkey(callback: Any) -> Any:
    """Резервный глобальный хоткей Alt+Shift+E на X11 через XGrabKey (без sudo и доп. пакетов).

    Если WM уже занял эту комбинацию, XGrabKey вернёт BadAccess и мы молча отступимся
    (будет работать системная привязка из install.sh). Возвращает функцию отмены или None.
    """
    if sys.platform != "linux" or not os.environ.get("DISPLAY"):
        return None
    try:
        from ctypes import CFUNCTYPE, Structure, byref, c_char_p, c_int, c_uint, c_ulong, c_void_p

        class XKeyEvent(Structure):
            _fields_ = [
                ("type", c_int), ("serial", c_ulong), ("send_event", c_int), ("display", c_void_p),
                ("window", c_ulong), ("root", c_ulong), ("subwindow", c_ulong), ("time", c_ulong),
                ("x", c_int), ("y", c_int), ("x_root", c_int), ("y_root", c_int),
                ("state", c_uint), ("keycode", c_uint), ("same_screen", c_int),
            ]

        x11 = ctypes.CDLL("libX11.so.6")
        x11.XOpenDisplay.argtypes = [c_char_p]
        x11.XOpenDisplay.restype = c_void_p
        x11.XDefaultRootWindow.argtypes = [c_void_p]
        x11.XDefaultRootWindow.restype = c_ulong
        x11.XStringToKeysym.argtypes = [c_char_p]
        x11.XStringToKeysym.restype = c_ulong
        x11.XKeysymToKeycode.argtypes = [c_void_p, c_ulong]
        x11.XKeysymToKeycode.restype = c_uint
        x11.XGrabKey.argtypes = [c_void_p, c_int, c_uint, c_ulong, c_int, c_int, c_int]
        x11.XGrabKey.restype = c_int
        x11.XUngrabKey.argtypes = [c_void_p, c_int, c_uint, c_ulong]
        x11.XUngrabKey.restype = c_int
        x11.XSetErrorHandler.argtypes = [c_void_p]
        x11.XSetErrorHandler.restype = c_void_p
        x11.XNextEvent.argtypes = [c_void_p, c_void_p]
        x11.XNextEvent.restype = c_int
        x11.XSync.argtypes = [c_void_p, c_int]
        x11.XSync.restype = c_int

        err_type = CFUNCTYPE(c_int, c_void_p, c_void_p)

        def _ignore_x_error(_dpy: Any, _ev: Any) -> int:
            return 0

        err_cb = err_type(_ignore_x_error)
        keepalive = [err_cb]  # не даём сборщику мусора освободить C-callback обработчика ошибок
        old_handler = x11.XSetErrorHandler(err_cb)
        dpy = x11.XOpenDisplay(None)
        if not dpy:
            x11.XSetErrorHandler(old_handler)
            return None
        root = x11.XDefaultRootWindow(dpy)
        keysym = x11.XStringToKeysym(b"e")
        keycode = x11.XKeysymToKeycode(dpy, keysym)
        if not keycode or not keysym:
            x11.XCloseDisplay(dpy)
            x11.XSetErrorHandler(old_handler)
            return None
        # Mod1Mask (Alt) | ShiftMask; дополнительные варианты с CapsLock / NumLock.
        base_mods = 0x08 | 0x01
        combos = [base_mods | extra for extra in (0, 0x02, 0x10, 0x12)]
        for mask in combos:
            x11.XGrabKey(dpy, keycode, mask, root, 0, 1, 1)
        x11.XSync(dpy, 0)

        buf = ctypes.create_string_buffer(256)  # sizeof(XEvent) == 192
        stop = threading.Event()

        def pump() -> None:
            while not stop.is_set():
                try:
                    if x11.XNextEvent(dpy, buf) != 0:
                        break
                    ev = ctypes.cast(buf, ctypes.POINTER(XKeyEvent)).contents
                    if ev.type == 2 and ev.keycode == keycode:  # KeyPress
                        callback()
                except Exception as exc:  # noqa: BLE001
                    print("X11 hotkey error:", exc, flush=True)
                    break

        threading.Thread(target=pump, daemon=True, name="x11-hotkey").start()
        print("Глобальный хоткей X11: Alt+Shift+E (резервный)", file=sys.stderr, flush=True)

        def unregister() -> None:
            stop.set()
            for mask in combos:
                try:
                    x11.XUngrabKey(dpy, keycode, mask, root)
                except Exception:  # noqa: BLE001
                    pass
            try:
                x11.XSync(dpy, 0)
                x11.XSetErrorHandler(old_handler)
            except Exception:  # noqa: BLE001
                pass
            keepalive.clear()

        return unregister
    except Exception:  # noqa: BLE001
        return None


def register_global_hotkey(callback: Any) -> Any:
    """Глобальная комбинация ⌥⌘E на macOS через Carbon (без прав доступности)
    или Alt+Shift+E на Linux через X11 (резерв системной привязке WM).

    Возвращает функцию отмены регистрации или None, если зарегистрировать не удалось.
    """
    global HOTKEY_GLOBAL
    if sys.platform == "linux":
        return register_linux_x11_hotkey(callback)
    if sys.platform != "darwin":
        return None
    try:
        from ctypes import CFUNCTYPE, Structure, byref, c_int32, c_uint32, c_void_p

        class HotKeyID(Structure):
            _fields_ = [("signature", c_uint32), ("id", c_uint32)]

        class EventTypeSpec(Structure):
            _fields_ = [("eventClass", c_uint32), ("eventKind", c_uint32)]

        carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        carbon.GetApplicationEventTarget.restype = c_void_p
        carbon.InstallEventHandler.argtypes = [c_void_p, c_void_p, c_uint32, c_void_p, c_void_p, c_void_p]
        carbon.InstallEventHandler.restype = c_int32
        carbon.RegisterEventHotKey.argtypes = [c_uint32, c_uint32, HotKeyID, c_void_p, c_uint32, c_void_p]
        carbon.RegisterEventHotKey.restype = c_int32
        carbon.UnregisterEventHotKey.argtypes = [c_void_p]
        carbon.RemoveEventHandler.argtypes = [c_void_p]

        handler_type = CFUNCTYPE(c_int32, c_void_p, c_void_p, c_void_p)

        def on_hotkey(_call_ref, _event_ref, _data):
            # Внутри Carbon-обработчика нельзя трогать AppKit/WKWebView —
            # при активации из фона это приводит к жёсткому крашу. Только очередь.
            HOTKEY_QUEUE.put(callback)
            return 0  # noErr

        cb = handler_type(on_hotkey)
        # kEventClassKeyboard = 'keyb' (0x6B657962), kEventHotKeyPressed = 5
        spec = (EventTypeSpec * 1)(EventTypeSpec(0x6B657962, 5))
        target = carbon.GetApplicationEventTarget()
        handler_ref = c_void_p()
        if carbon.InstallEventHandler(target, cb, 1, spec, None, byref(handler_ref)) != 0:
            return None

        hotkey_ref = c_void_p()
        # keyCode 14 = 'E', 49 = Space; optionKey (0x0800) + cmdKey (0x0100)
        # Регистрируем эксклюзивно: если ⌥⌘E занят другим приложением, пробуем ⌥⌘Пробел.
        combos = [(14, "⌥⌘E"), (49, "⌥⌘Space")]
        err = -1
        chosen = ""
        for keycode, label in combos:
            for options in (1, 0):  # kEventHotKeyExclusive, затем обычная регистрация
                err = carbon.RegisterEventHotKey(
                    keycode, 0x0800 | 0x0100, HotKeyID(0x45535053, 1), target, options, byref(hotkey_ref)
                )
                if err == 0:
                    chosen = label
                    break
            if err == 0:
                break
        if err != 0:
            carbon.RemoveEventHandler(handler_ref)
            return None
        print(f"Глобальный хоткей: {chosen}", file=sys.stderr, flush=True)

        HOTKEY_GLOBAL = (cb, handler_ref, hotkey_ref)

        def unregister() -> None:
            global HOTKEY_GLOBAL
            try:
                carbon.UnregisterEventHotKey(hotkey_ref)
                carbon.RemoveEventHandler(handler_ref)
            except Exception:  # noqa: BLE001
                pass
            HOTKEY_GLOBAL = None

        start_hotkey_pump()
        return unregister
    except Exception:  # noqa: BLE001
        return None


def start_hotkey_pump() -> None:
    """Доставляет нажатия хоткея из Carbon-потока в главный GUI-поток через AppHelper."""
    global HOTKEY_PUMP_STARTED
    if HOTKEY_PUMP_STARTED or sys.platform != "darwin":
        return
    HOTKEY_PUMP_STARTED = True

    def pump() -> None:
        while True:
            callback = HOTKEY_QUEUE.get()
            try:
                time.sleep(0.02)
                # Обработчик только ставит GUI-задачи через pywebview (внутри — AppHelper.callAfter),
                # поэтому вызываем его из фонового потока, не влезая в главный цикл Carbon.
                callback()
            except Exception as exc:  # noqa: BLE001
                print("hotkey pump error:", exc, flush=True)

    threading.Thread(target=pump, daemon=True, name="hotkey-pump").start()


def configure_linux_gui_env() -> None:
    """Безопасные настройки GUI для Linux без sudo и за корпоративным прокси.

    Не переопределяем значения, которые пользователь уже задал явно (кроме добавления
    loopback в no_proxy и недостающих флагов QtWebEngine).
    """
    for key in ("no_proxy", "NO_PROXY"):
        existing = [p.strip() for p in os.environ.get(key, "").split(",") if p.strip()]
        for local in ("127.0.0.1", "localhost"):
            if local not in existing:
                existing.append(local)
        os.environ[key] = ",".join(existing)

    # WebKitGTK: песочница bubblewrap часто не стартует без прав на userns (AppArmor в Ubuntu 24.04+,
    # корпоративные ядра). Контент окна локальный (127.0.0.1), поэтому отключаем только эту песочницу.
    os.environ.setdefault("WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS", "1")
    # DMA-BUF рендерер даёт пустое белое окно на части драйверов GPU / Wayland / виртуалок.
    os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")

    # Qt6 / QtWebEngine: sandbox в ядрах с ограничением userns тоже падает, а аппаратный GPU
    # на удалённых столах/виртуалках часто оставляет белое окно — рисуем программно.
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").split()
    for extra in (
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-gpu",
        "--proxy-bypass-list=127.0.0.1,localhost",
    ):
        if extra not in flags:
            flags.append(extra)
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(flags)

    # Qt6 QWebEngineView на нативном Wayland (KDE Plasma, часть драйверов с Vulkan/Vaapi ошибками)
    # нередко рисует белый кадр. Если XWayland доступен (DISPLAY задан), по умолчанию используем xcb.
    # Явный QT_QPA_PLATFORM или ESPANSO_SNIPPETS_QT_PLATFORM от пользователя имеет приоритет.
    preferred_platform = os.environ.get("ESPANSO_SNIPPETS_QT_PLATFORM", "").strip()
    if preferred_platform and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = preferred_platform
    elif not os.environ.get("QT_QPA_PLATFORM"):
        wayland_session = bool(os.environ.get("WAYLAND_DISPLAY")) or (
            os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
        )
        if wayland_session and os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"


def install_qt_shared_profile_patch() -> None:
    """Один общий QWebEngineProfile на все окна Qt вместо нескольких с одним каталогом.

    pywebview 6.x создаёт в каждом BrowserView новый QWebEngineProfile('pywebview') и назначает
    ему один и тот же PersistentStoragePath на диске. На Qt6 два независимых профиля Chromium,
    делящие одну папку Local Storage/leveldb, приводят к дедлоку синхронного localStorage:
    первый скрипт index.html (themes.js) замирает на localStorage.getItem() до старта app.js
    (страница скачивается с 200 OK, но /api/status не вызывается, окно остаётся белым).

    Возвращаем один общий экземпляр профиля — штатный способ Qt6 (QWebEnginePage(profile, parent))
    делить хранилище и кэш между несколькими представлениями в одном процессе.
    """
    import importlib

    qt_platform = importlib.import_module("webview.platforms.qt")
    if getattr(qt_platform, "_snippets_shared_profile_installed", False):
        return

    from qtpy.QtWebEngineWidgets import QWebEngineProfile as QtWebEngineProfile

    profiles: dict[str, Any] = {}
    original_class = QtWebEngineProfile

    def shared_profile_factory(name: Any = None, *args: Any, **kwargs: Any) -> Any:
        # Безымянный профиль (private_mode) оставляем изолированным, как и задумано.
        if not isinstance(name, str) or not name:
            if name is None:
                return original_class(*args, **kwargs)
            return original_class(name, *args, **kwargs)
        existing = profiles.get(name)
        if existing is not None:
            # pywebview следующей строкой вызовет setPersistentStoragePath(тот же путь):
            # для уже инициализированного общего профиля Qt это безопасный no-op.
            return existing
        profile = original_class(name, *args, **kwargs)
        profiles[name] = profile
        return profile

    # Модуль импортирован нами до webview.start(): фиксируем тот же storage_path в модуле,
    # чтобы pywebview вызывал setPersistentStoragePath с правильным каталогом (без конфликтов путей).
    qt_platform._profile_storage_path = str(app_data_dir() / "webview")
    qt_platform.QWebEngineProfile = shared_profile_factory
    qt_platform._snippets_shared_profile_installed = True
    print("Qt: включён общий QWebEngineProfile для всех окон (защита от дедлока localStorage)", flush=True)


def linux_window_healthcheck(main_win: Any, quick_win: Any, main_url: str, quick_url: str) -> None:
    """Подстраховка от «белого экрана» pywebview на GTK (webview стартует с opacity=0).

    Если рендерер упал или загрузка не началась, делаем веб-вью видимым и повторяем загрузку URL.
    Вызывается pywebview в фоновом потоке, поэтому к GTK обращаемся через GLib.idle_add.
    """
    time.sleep(4.0)
    try:
        import webview

        backend = getattr(getattr(webview, "guilib", None), "__name__", "unknown")
        print(f"GUI backend: {backend}", flush=True)
        if not backend.endswith("gtk"):
            return
        from gi.repository import GLib

        gtk_backend = webview.platforms.gtk

        def fix(bv: Any, expected_url: str) -> bool:
            try:
                wv = bv.webview
                if wv.get_opacity() < 1.0:
                    print("GTK: возвращаем видимость веб-вью (opacity=1)", flush=True)
                    wv.set_opacity(1.0)
                uri = wv.get_uri() or ""
                if uri in ("", "about:blank"):
                    print(f"GTK: повторная загрузка {expected_url}", flush=True)
                    wv.load_uri(expected_url)
            except Exception as exc:  # noqa: BLE001
                print(f"GTK healthcheck warning: {exc}", flush=True)
            return False

        for win, target in ((main_win, main_url), (quick_win, quick_url)):
            bv = gtk_backend.BrowserView.instances.get(win.uid) if win is not None else None
            if bv is not None:
                GLib.idle_add(fix, bv, target)
    except Exception as exc:  # noqa: BLE001
        print(f"GTK healthcheck failed: {exc}", file=sys.stderr, flush=True)


MAIN_PAGE_READY_AT = 0.0


def qt_window_healthcheck(main_win: Any, main_url: str) -> None:
    """Страховка для Qt: если рендерер стартовал, но страница не дошла до API — перезагрузить один раз."""
    time.sleep(8.0)
    try:
        if MAIN_PAGE_READY_AT > 0:
            return
        print("Qt healthcheck: главное окно не вызвало API за 8с — повторная загрузка URL", file=sys.stderr, flush=True)
        main_win.load_url(main_url)
    except Exception as exc:  # noqa: BLE001
        print(f"Qt healthcheck failed: {exc}", file=sys.stderr, flush=True)


def start_main_window_exit_watcher(webview_module: Any) -> None:
    """Завершает процесс при закрытии главного окна, даже если скрытая палитра ещё в webview.windows."""
    def watch() -> None:
        time.sleep(0.5)  # даём GUI создать окно
        while True:
            wins = getattr(webview_module, "windows", None) or []
            if not wins or (MAIN_WINDOW is not None and MAIN_WINDOW not in wins):
                break
            time.sleep(0.2)
        try:
            for w in list(getattr(webview_module, "windows", None) or []):
                w.destroy()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.2)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


def open_desktop_window(url: str, quick: bool = False) -> None:
    global WINDOW_OPEN, MAIN_WINDOW, QUICK_WINDOW, QUICK_VISIBLE
    try:
        import webview
    except ImportError as exc:
        raise SystemExit("Не найден pywebview. Установите зависимость: pip install pywebview") from exc

    is_linux = sys.platform.startswith("linux")
    gui_arg: str | None = None
    start_kwargs: dict[str, Any] = {}
    if is_linux:
        import importlib

        configure_linux_gui_env()
        forced = os.environ.get("ESPANSO_SNIPPETS_GUI", "").strip().lower()
        if forced in ("gtk", "qt"):
            gui_arg = forced
        else:
            # Пробуем оба движка сами, чтобы выбрать рабочий до запуска цикла Qt/GTK.
            for candidate in ("gtk", "qt"):
                try:
                    importlib.import_module(f"webview.platforms.{candidate}")
                    gui_arg = candidate
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f"GUI backend {candidate} недоступен: {type(exc).__name__}: {exc}", flush=True)
        if gui_arg in ("gtk", "qt"):
            start_kwargs["gui"] = gui_arg
        if gui_arg == "qt":
            try:
                install_qt_shared_profile_patch()
            except Exception as exc:  # noqa: BLE001
                print(f"Не удалось включить общий QWebEngineProfile: {exc}", file=sys.stderr, flush=True)
        if gui_arg == "qt":
            start_kwargs["func"] = qt_window_healthcheck
        else:
            start_kwargs["func"] = linux_window_healthcheck

    WINDOW_OPEN = True
    unregister_hotkey = None
    try:
        main_win = webview.create_window(
            APP_NAME,
            url=url,
            js_api=DesktopApi(),
            width=1120,
            height=760,
            min_size=(760, 520),
            text_select=True,
            background_color="#ececef",
        )
        MAIN_WINDOW = main_win
        quick_win = webview.create_window(
            "Быстрый поиск",
            url=f"{url.rsplit('/', 1)[0]}/quick",
            js_api=DesktopApi(),
            width=620,
            height=440,
            min_size=(520, 320),
            resizable=False,
            frameless=True,
            easy_drag=False,
            on_top=True,
            hidden=True,
            text_select=True,
            background_color="#1e1f24",
        )
        QUICK_WINDOW = quick_win
        if sys.platform == "darwin":
            try:
                from webview.platforms.cocoa import AppHelper, AppKit

                def style_quick() -> None:
                    native = getattr(quick_win, "native", None)
                    if native is None:
                        return
                    native.setTitlebarAppearsTransparent_(True)
                    native.setTitleVisibility_(AppKit.NSWindowTitleHidden)
                    native.setMovableByWindowBackground_(True)

                AppHelper.callAfter(style_quick)
            except Exception:  # noqa: BLE001
                pass

        def on_hotkey() -> None:
            # Горячая клавиша: компактная палитра поверх активного приложения
            print(f"Хоткей нажат → {'скрыть палитру' if is_quick_visible() else 'открыть палитру'}", flush=True)
            if not toggle_quick_palette():
                focus_app_window()

        def setup_hotkey() -> None:
            nonlocal unregister_hotkey
            unregister_hotkey = register_global_hotkey(on_hotkey)
            if unregister_hotkey is None and sys.platform == "darwin":
                print("Не удалось зарегистрировать глобальный хоткей ⌥⌘E / ⌥⌘Space.", file=sys.stderr, flush=True)

        if sys.platform == "darwin":
            from webview.platforms.cocoa import AppHelper

            AppHelper.callAfter(setup_hotkey)
        else:
            setup_hotkey()
        if quick:
            threading.Timer(1.2, open_quick_palette).start()

        start_main_window_exit_watcher(webview)
        if is_linux:
            if start_kwargs.get("func") is linux_window_healthcheck:
                start_kwargs["args"] = (
                    main_win,
                    quick_win,
                    url,
                    f"{url.rstrip('/')}/quick",
                )
            elif start_kwargs.get("func") is qt_window_healthcheck:
                start_kwargs["args"] = (main_win, url)
        webview.start(
            private_mode=False,
            storage_path=str(app_data_dir() / "webview"),
            icon=str(STATIC_DIR / "icon.png"),
            **start_kwargs,
        )
    except Exception as exc:  # noqa: BLE001
        hint = (
            "На Linux окно работает через WebKitGTK (если есть в системе) либо через Qt6: "
            "переустановите приложение — install.sh сам поставит pywebview[qt] в venv без sudo."
            if sys.platform != "darwin"
            else "Проверьте установку pywebview и доступ к WKWebView."
        )
        raise SystemExit(f"Не удалось открыть нативное окно: {exc}\n{hint}") from exc
    finally:
        if unregister_hotkey is not None:
            unregister_hotkey()
        MAIN_WINDOW = None
        QUICK_WINDOW = None
        QUICK_VISIBLE = False
        WINDOW_OPEN = False


def _local_opener() -> urllib.request.OpenerDirector:
    # Локальные проверки (127.0.0.1) не должны уходить на корпоративный http_proxy.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def focus_existing_instance(port: int, quick: bool = False) -> bool:
    path = "/api/window/quick" if quick else "/api/window/focus"
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=b"{}", method="POST")
    try:
        with _local_opener().open(req, timeout=1.5) as resp:
            return json.loads(resp.read().decode("utf-8")).get("ok") is True
    except (urllib.error.URLError, ValueError, TimeoutError, OSError):
        return False


def hotkey_listener() -> None:
    """Опциональный фоновый слушатель ⌥⌘E без окна и без иконки в Dock."""
    if sys.platform != "darwin":
        raise SystemExit("Режим --hotkey-listener поддерживается только на macOS")
    import AppKit

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(1)  # NSApplicationAccessory — без Dock-иконки

    def launch() -> None:
        def run() -> None:
            launcher = Path.home() / ".local" / "bin" / "espanso-snippets"
            cmd = [str(launcher), "--quick"] if launcher.exists() else [sys.executable, str(Path(__file__).resolve()), "--quick"]
            try:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass

        threading.Thread(target=run, daemon=True).start()

    if register_global_hotkey(launch) is None:
        raise SystemExit("Не удалось зарегистрировать ⌥⌘E (возможно, комбинация занята)")
    print(f"{APP_NAME}: слушатель ⌥⌘E запущен", flush=True)
    app.run()


def run_doctor(port: int) -> None:
    """Печатает диагностику окружения и окна без запуска GUI — для отладки на машинах пользователей."""
    import platform

    print(f"Python: {sys.version.split()[0]} ({sys.executable})")
    print(f"OS: {platform.platform()}")
    os_release = Path("/etc/os-release")
    if os_release.is_file():
        try:
            for line in os_release.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith(("PRETTY_NAME=", "ID=", "VERSION_ID=")):
                    print(" ", line)
        except OSError:
            pass
    session_vars = {k: os.environ.get(k, "") for k in ("XDG_SESSION_TYPE", "WAYLAND_DISPLAY", "DISPLAY", "XDG_CURRENT_DESKTOP")}
    print("Session:", {k: v for k, v in session_vars.items() if v} or "(не задано)")
    proxy_info = {
        k: ("задан" if os.environ.get(k) else "—")
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")
    }
    proxy_info["no_proxy"] = os.environ.get("no_proxy") or os.environ.get("NO_PROXY") or "—"
    print("Proxy:", proxy_info)
    print("Qt env:", {
        k: os.environ.get(k) or "—"
        for k in ("QT_QPA_PLATFORM", "QTWEBENGINE_CHROMIUM_FLAGS", "ESPANSO_SNIPPETS_GUI")
    })

    for mod_name in ("webview.platforms.gtk", "webview.platforms.qt"):
        try:
            __import__(mod_name)
            print(f"{mod_name}: OK")
        except Exception as exc:  # noqa: BLE001
            print(f"{mod_name}: ОШИБКА: {type(exc).__name__}: {exc}")

    if sys.platform.startswith("linux"):
        print("\n=== Горячая клавиша (Alt+Shift+E) ===")
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
        print("XDG_CURRENT_DESKTOP:", desktop or "(не задано)")
        if shutil.which("gsettings"):
            for schema, list_key, rel_base in (
                ("org.cinnamon.desktop.keybindings", "custom-list", "/org/cinnamon/desktop/keybindings/custom-keybindings/"),
                ("org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings", "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"),
            ):
                try:
                    p = subprocess.run(
                        ["gsettings", "get", schema, list_key], capture_output=True, text=True, timeout=3, check=False
                    )
                    if p.returncode != 0:
                        continue
                    print(f"  {schema}.{list_key}: {p.stdout.strip()}")
                    entries = re.findall(r"'([^']+)'", p.stdout)
                    for entry in entries:
                        if entry == "__dummy__":
                            continue
                        rel = f"org.cinnamon.desktop.keybindings.custom-keybinding:{rel_base}{entry}/" if "cinnamon" in schema else f"{schema}.custom-keybinding:{rel_base}{entry}/"
                        vals = {}
                        for key in ("name", "command", "binding"):
                            q = subprocess.run(
                                ["gsettings", "get", rel, key], capture_output=True, text=True, timeout=3, check=False
                            )
                            vals[key] = q.stdout.strip() if q.returncode == 0 else "?"
                        if "espanso" in vals["command"].lower() or "Espanso Snippets" in vals["name"] or "<Alt><Shift>e" in vals["binding"]:
                            print(f"    {entry}: {vals}")
                except Exception as exc:  # noqa: BLE001
                    print(f"  {schema}: ошибка чтения: {exc}")
        if shutil.which("xfconf-query"):
            try:
                p = subprocess.run(
                    ["xfconf-query", "-c", "xfce4-keyboard-shortcuts", "-l"], capture_output=True, text=True, timeout=3, check=False
                )
                hits = [ln for ln in p.stdout.splitlines() if "Alt" in ln and "Shift" in ln]
                print("  xfconf Alt+Shift:", hits or "(не найдено)")
            except Exception:  # noqa: BLE001
                pass
        print("  launcher:", Path.home() / ".local/bin/espanso-snippets",
              "существует" if (Path.home() / ".local/bin/espanso-snippets").exists() else "НЕ НАЙДЕН")

    print("\n=== Espanso ===")
    exe = which_espanso()
    print("espanso binary:", exe or "НЕ НАЙДЕН")
    if exe:
        for args in (["--version"], ["path"], ["status"]):
            try:
                p = run_espanso(args, timeout=6.0)
                out = ((p.stdout or "") + (p.stderr or "")).strip().replace("\n", " | ")
                print(f"espanso {' '.join(args)} (rc={p.returncode}): {out}")
            except Exception as exc:  # noqa: BLE001
                print(f"espanso {' '.join(args)} -> ОШИБКА: {exc}")
    print("is_espanso_running():", is_espanso_running())
    cfg = detect_config_dir()
    mdir = match_dir(cfg)
    print(f"detected config_dir: {cfg} (exists={cfg.is_dir()}), match_dir: {mdir} (exists={mdir.is_dir()})")
    try:
        files = list_match_files(cfg)
        all_snips, errs = collect_snippets(cfg)
        print(f"Файлов в match: {len(files)}, сниппетов прочитано приложением: {len(all_snips)}")
        for f in files[:25]:
            print(f"  - {f['id']}")
        if errs:
            print("Ошибки чтения YAML (приложение пропустило эти файлы!):", errs)
    except Exception as exc:  # noqa: BLE001
        print("Ошибка чтения match_dir:", exc)
    try:
        ps = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True, timeout=5, check=False)
        procs = [ln.strip() for ln in ps.stdout.splitlines() if "espanso" in ln.lower() and "server.py" not in ln and "ps -eo" not in ln and "--doctor" not in ln]
        print("Процессы espanso:", procs[:10] or "(не найдены)")
    except Exception:  # noqa: BLE001
        pass

    try:
        with _local_opener().open(f"http://127.0.0.1:{port}/api/status", timeout=2.0) as resp:
            body = resp.read(200).decode("utf-8", errors="replace")
            print(f"HTTP http://127.0.0.1:{port}/api/status -> {resp.status} {body[:80]!r}")
    except Exception as exc:  # noqa: BLE001
        print(f"HTTP http://127.0.0.1:{port}/api/status -> недоступен ({exc}) — значит сейчас приложение не запущено")

    data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    log_path = data_home / "espanso-snippets" / "server.log"
    print(f"\nПоследние строки лога {log_path}:")
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-45:]
        print("\n".join(lines) if lines else "(лог пуст)")
    except OSError as exc:
        print(f"(файл лога не найден: {exc})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Редактор сниппетов Espanso")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--config-dir", default="")
    parser.add_argument("--quick", action="store_true", help="Сразу открыть компактную палитру поиска")
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Показать диагностику GUI/сети/логов и выйти (не открывает окно)",
    )
    parser.add_argument(
        "--hotkey-listener",
        action="store_true",
        help="Фоновый слушатель ⌥⌘E без окна (опционально, для автозапуска на macOS)",
    )
    args = parser.parse_args()

    if args.doctor:
        run_doctor(args.port)
        return

    if args.hotkey_listener:
        hotkey_listener()
        return

    config_dir = Path(args.config_dir).expanduser().resolve() if args.config_dir else detect_config_dir()
    global STORE
    STORE = Store(config_dir)

    host = "127.0.0.1"
    port = args.port
    httpd = None
    last_error = None
    for candidate in range(port, port + 20):
        try:
            httpd = ThreadingHTTPServer((host, candidate), Handler)
            port = candidate
            break
        except OSError as exc:
            last_error = exc
            if candidate == port and focus_existing_instance(port, quick=args.quick):
                print(f"{APP_NAME} уже запущен, окно активировано.", flush=True)
                return
    if httpd is None:
        raise SystemExit(f"Не удалось занять порт: {last_error}")

    url = f"http://{host}:{port}/"
    print(f"{APP_NAME}: {url}", flush=True)
    print(f"Конфиг Espanso: {config_dir}", flush=True)

    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        open_desktop_window(url, quick=args.quick)
    finally:
        httpd.shutdown()
        httpd.server_close()
        sys.stdout.flush()
        sys.stderr.flush()
        # pywebview/pyobjc могут оставлять свои потоки после закрытия окна —
        # принудительно завершаем процесс, чтобы не оставался фоновый python.
        os._exit(0)


if __name__ == "__main__":
    main()
