# espanso-snippets

Friendly editor for Espanso matches on macOS and Linux.

Espanso stores snippets as YAML. This app opens the current config, shows the most used snippets first, and lets you search, add and edit matches without writing YAML.

## Features

- home page with the most used snippets
- search across personal files and packages
- add, edit, duplicate and delete matches
- **Команды** tab for storing Bash, SQL, PHP, Python, and Node.js commands with copy counting, search and editing
- Russian interface
- plain text, Markdown, HTML, forms, images
- clipboard, word triggers, case propagation
- vars: date, clipboard, choice, form, shell
- keep YAML comments
- backup a file before each save

## Install (GitLab, без sudo)

Установка полностью пользовательская — `sudo` не требуется нигде (ни `apt`, ни запись в `/usr`).
Всё ставится в домашнюю папку:

- macOS: `~/Library/Application Support/Espanso Snippets/app` и `~/Applications/Espanso Snippets.app`
- Linux: `~/.local/share/espanso-snippets` и `~/.local/bin/espanso-snippets`

На машине нужны: Espanso, `python3` (3.9+), `curl`, доступ к `pypi.org`. Пакет `git` и модуль `python3-venv` **не обязательны** (скрипт умеет скачивать tar.gz-архив репозитория и поднимать pip без ensurepip). На Linux системный WebKitGTK тоже **не обязателен**: если его нет, установщик сам ставит Qt6 (`pywebview[qt]`) wheel-пакетами внутри venv — это нативное окно QtWebEngine, без браузера и без sudo.

### Видимость проекта в GitLab (что выбрать)

- **Public** — проще всего для рассылки: код открыт, установка на любых рабочих компах без токенов одной командой:
  ```bash
  curl -fsSL https://gitlab.com/sprnthost-ru-group/espanso-snippets-sph/-/raw/main/get.sh | bash
  ```
- **Internal** — на gitlab.com виден **любому** залогиненному пользователю gitlab.com (не только вашей компании!), а анонимному `curl` всё равно нужен вход. Для внутреннего скрипта неудобно.
- **Private** — видят только участники проекта. Самый безопасный вариант для кода компании. Для рабочих компов создайте отдельный read-only токен (не свой личный пароль):
  - **Вариант A (без `git` и без sudo на рабочих компах):** Personal Access Token со scope `read_repository` (или Project Access Token с ролью Reporter + `read_repository`):
    ```bash
    T="<токен>"
    curl -fsSL -H "PRIVATE-TOKEN: $T" \
      "https://gitlab.com/api/v4/projects/sprnthost-ru-group%2Fespanso-snippets-sph/repository/files/get.sh/raw?ref=main" \
      | ESPANSO_SNIPPETS_TOKEN="$T" bash
    ```
  - **Вариант B (Deploy Token через `git clone`, требует установленный `git`, sudo не нужен):**
    `Settings → Repository → Deploy tokens → Add token`, scope `read_repository`:
    ```bash
    git clone --depth 1 "https://<username>:<deploy_token>@gitlab.com/sprnthost-ru-group/espanso-snippets-sph.git" /tmp/es-install \
      && bash /tmp/es-install/install.sh
    ```

### Обновление и удаление

- Обновление: повторить команду установки — код и зависимости обновятся, сниппеты/команды/`usage.json` останутся на месте.
- Удаление: `bash ~/.local/share/espanso-snippets/uninstall.sh` (Linux) или из папки `app` на macOS; пользовательские данные Espanso не удаляются.

## Local run

Python 3 and Espanso are required.

```bash
./run.sh
```

The app runs as a single native process with an embedded localhost server. Closing the window exits the process completely; launching again (by clicking the icon or running `espanso-snippets`) starts it fresh. If an instance is already open, clicking the icon again raises its window instead of starting a second copy. Optional flags: `--port`, `--config-dir`.

## Security / Linux notes

- The server binds to `127.0.0.1` only and accepts API mutations only from localhost origins.
- File operations are restricted to YAML files inside the Espanso `match/` directory.
- Remote theme downloads allow only public `https` URLs (with redirect/size limits) to reduce SSRF risk.
- Command snippets are stored as text in app data (`~/Library/Application Support/Espanso Snippets/commands.json` on macOS, `~/.local/state/espanso-snippets/commands.json` on Linux) and are copied to clipboard only (not executed by the app).
- Linux support uses the same code path as macOS (pywebview native window): WebKitGTK if present in the system, otherwise `pywebview[qt]` (Qt6 WebEngine) installed inside the app venv — works without `sudo`.

## Quick palette & global hotkey

Press `⌥⌘E` (Linux: `Alt+Super+E` / `Alt+Meta+E`) to open a compact Raycast-like palette over any application:

- Search by trigger, text, or tag; frequently used snippets appear first. Popularity combines `espanso stats` with copies made through the app itself (stored in `~/Library/Application Support/Espanso Snippets/usage.json`), so the ranking works even if Espanso stats are empty.
- `↑/↓` to select, `Enter` to copy the full snippet to the clipboard and close the palette, `⌘Enter` (`Ctrl+Enter` on Linux) to open it in the editor, `Esc` or click outside to dismiss.

On macOS the shortcut is registered by the app via Carbon (no Accessibility permission needed). On Linux `install.sh` binds the key to `espanso-snippets --quick`.

### When the app is closed

- **macOS**: by default the shortcut works while the app is running; run `./install.sh --hotkey` to enable an optional login agent that listens for `⌥⌘E` with no window and no Dock icon and opens the palette on demand.
- **Linux**: the desktop shortcut works without a resident process.

`./uninstall.sh` removes the hotkey bindings.

Launch diagnostics are written to `~/Library/Application Support/Espanso Snippets/app/server.log` (including which global hotkey was claimed and every hotkey press).

## What gets installed

- macOS: `~/Applications/Espanso Snippets.app` and `~/.local/bin/espanso-snippets`
- Linux: `~/.local/bin/espanso-snippets` and a desktop entry

Uninstall:

```bash
./uninstall.sh
```

Espanso config files are not removed.

## Config location

The app asks `espanso path`. Typical locations:

- macOS: `~/Library/Application Support/espanso` or `~/.config/espanso`
- Linux: `~/.config/espanso`

Package matches can be edited, but a package update can overwrite them. Copy a package match into your own file for permanent changes.
