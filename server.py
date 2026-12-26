#!/usr/bin/env python3
"""Local editor for Espanso match files. Binds to localhost only."""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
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
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def run_espanso(args: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
    exe = which_espanso()
    if not exe:
        raise FileNotFoundError("espanso не найден в PATH")
    return subprocess.run(
        [exe, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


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


def backup_root() -> Path:
    root = app_data_dir() / "backups"
    root.mkdir(parents=True, exist_ok=True)
    return root


def tags_path() -> Path:
    return app_data_dir() / "tags.json"


def tag_meta_path() -> Path:
    return app_data_dir() / "tag-meta.json"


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


def download_url(url: str, limit: int = 400_000) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "espanso-snippets/1.3", "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return resp.read(limit)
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
    path = (match_dir(config_dir) / rel).resolve()
    root = match_dir(config_dir)
    if root not in path.parents and path != root:
        raise ValueError("Путь вне папки match")
    return path


def list_match_files(config_dir: Path) -> list[dict[str, Any]]:
    root = match_dir(config_dir)
    files: list[dict[str, Any]] = []
    if not root.exists():
        return files
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix not in {".yml", ".yaml"}:
            continue
        if path.name.startswith("_"):
            continue
        rel = path.relative_to(root).as_posix()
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

    def status(self) -> dict[str, Any]:
        running = False
        version = None
        try:
            proc = run_espanso(["status"])
            running = "running" in (proc.stdout + proc.stderr).lower()
        except Exception:
            running = False
        try:
            proc = run_espanso(["--version"])
            version = (proc.stdout or proc.stderr).strip()
        except Exception:
            version = None
        snippets, errors = collect_snippets(self.config_dir)
        return {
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
            return saved

    def delete_snippet(self, file_id: str, index: int, expected: list[str] | None) -> None:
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
        return {"id": rel}

    def stats(self, period: str = "all", count: int = 20) -> dict[str, Any]:
        period = period if period in STATS_PERIODS else "all"
        count = max(1, min(int(count or 20), 100))
        enabled = stats_recording_enabled(self.config_dir)
        parsed = {"total": 0, "unique": 0, "top": []}
        error = ""
        try:
            proc = run_espanso(["stats", "--json", "--period", period, "--count", str(count)])
            output = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
            if proc.returncode != 0 and "No statistics recorded yet" not in output:
                error = (proc.stderr or proc.stdout or "espanso stats failed").strip()
            else:
                parsed = parse_stats_output(proc.stdout or proc.stderr or "")
        except FileNotFoundError as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
        snippets, _errors = collect_snippets(self.config_dir)
        return {
            "enabled": enabled,
            "period": period,
            "count": count,
            "total": parsed["total"],
            "unique": parsed["unique"],
            "top": match_stats_to_snippets(parsed["top"], snippets),
            "error": error,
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

    def reload_espanso(self) -> dict[str, Any]:
        proc = run_espanso(["restart"])
        ok = proc.returncode == 0
        return {
            "ok": ok,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
        }


STORE: Store | None = None


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Ожидался JSON-объект")
        return data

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
        if parsed.path == "/api/status":
            try:
                assert STORE is not None
                self._json(200, STORE.status())
            except Exception as exc:  # noqa: BLE001
                self._error(exc)
            return
        if parsed.path == "/api/snippets":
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
            if parsed.path == "/api/stats/enable":
                self._json(200, STORE.enable_stats())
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
            assert STORE is not None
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
            assert STORE is not None
            if parsed.path != "/api/snippet":
                self._json(404, {"error": "Неизвестный метод"})
                return
            qs = parse_qs(parsed.query)
            file_id = (qs.get("file") or [""])[0]
            index = int((qs.get("index") or ["-1"])[0])
            expected = qs.get("triggers")
            STORE.delete_snippet(file_id, index, expected)
            self._json(200, {"ok": True})
        except Exception as exc:  # noqa: BLE001
            self._error(exc)


def wait_and_open(url: str) -> None:
    time.sleep(0.4)
    webbrowser.open(url)


def main() -> None:
    parser = argparse.ArgumentParser(description="Редактор сниппетов Espanso")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--config-dir", default="")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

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
    if httpd is None:
        raise SystemExit(f"Не удалось занять порт: {last_error}")

    url = f"http://{host}:{port}/"
    print(f"{APP_NAME}: {url}", flush=True)
    print(f"Конфиг Espanso: {config_dir}", flush=True)
    if not args.no_browser:
        threading.Thread(target=wait_and_open, args=(url,), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено")
        httpd.server_close()


if __name__ == "__main__":
    main()
