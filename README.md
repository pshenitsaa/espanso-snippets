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

## Install (GitHub, без sudo, без токенов)

Одна команда на macOS и Linux — публичный репозиторий, никаких аккаунтов, токенов и прав администратора (`sudo` не нужен):

```bash
curl -fsSL https://raw.githubusercontent.com/pshenitsaa/espanso-snippets/main/get.sh | bash
```

Что делает установщик:
- `get.sh` скачивает tar.gz-архив ветки `main` напрямую с GitHub (`git` на машине не нужен) и запускает `install.sh`.
- Всё ставится только в домашнюю папку пользователя:
  - macOS: `~/Library/Application Support/Espanso Snippets/app` и `~/Applications/Espanso Snippets.app`
  - Linux: `~/.local/share/espanso-snippets` и `~/.local/bin/espanso-snippets`
- Если нет системного `python3-venv`/`ensurepip` — pip ставится прямо в venv без `sudo`.
- На Linux, если нет системного WebKitGTK, автоматически ставится Qt6 (`pywebview[qt]`) wheel-пакетами внутри venv — нативное окно без браузера и без `sudo`.

Что должно быть на рабочем компьютере заранее: **Espanso**, `python3` (3.9+), `curl`, доступ к `github.com` и `pypi.org`.

Установка из клонированной папки вручную (опционально):

```bash
git clone https://github.com/pshenitsaa/espanso-snippets.git
cd espanso-snippets
./install.sh
```

Homebrew (опционально, macOS):

```bash
brew install --HEAD https://github.com/pshenitsaa/espanso-snippets.git
```

### Обновление и удаление

- **Обновление:** повторить команду установки — код и зависимости обновятся, а сниппеты, вкладка «Команды» и статистика останутся на месте.
- **Удаление** (пользовательские данные Espanso не удаляются):
  - macOS: `bash "$HOME/Library/Application Support/Espanso Snippets/app/uninstall.sh"`
  - Linux: `bash "$HOME/.local/share/espanso-snippets/uninstall.sh"`

### Linux: если белый экран или окно не поднимается

Что приложение делает автоматически на Linux:
- использует **один общий `QWebEngineProfile`** для всех окон Qt (стандартный pywebview создаёт по профилю на окно с **одной и той же папкой хранилища** на диске — из-за этого `localStorage` в `themes.js` зависает до запуска `app.js`, и окно остаётся белым, хотя HTML/JS скачаны с кодом 200);
- отключает песочницы рендерера (`bubblewrap` / Chromium sandbox — их блокируют корпоративные ядра и AppArmor без `sudo`) и аппаратный GPU/DMA-BUF;
- на Wayland-сессии с доступным XWayland (`DISPLAY` задан) запускает Qt через `xcb` (`QT_QPA_PLATFORM=xcb`) — обход белого кадра `QWebEngineView` на Wayland/Vulkan;
- пропускает `127.0.0.1` мимо прокси и пишет JS-ошибки окна в `server.log` (видны в `--doctor`).

Если белый экран остался:

1. **Обновить код и полностью перезапустить процесс** (старый «зависший» экземпляр мог остаться висеть на порту 17865):
   ```bash
   pkill -f "espanso-snippets/server.py" 2>/dev/null; \
   curl -fsSL https://raw.githubusercontent.com/pshenitsaa/espanso-snippets/main/get.sh | bash && \
   ~/.local/bin/espanso-snippets --restart
   ```
2. **Принудительно переключиться на Qt6-движок** (обход WebKitGTK без `sudo`, wheel-пакеты ставятся в venv):
   ```bash
   export ESPANSO_SNIPPETS_GUI=qt
   curl -fsSL https://raw.githubusercontent.com/pshenitsaa/espanso-snippets/main/get.sh | bash
   ~/.local/bin/espanso-snippets --restart
   ```
3. **Попробовать нативный Wayland вместо `xcb`** (если `xcb`/XWayland на вашей системе работает хуже):
   ```bash
   ESPANSO_SNIPPETS_QT_PLATFORM=wayland ~/.local/bin/espanso-snippets --restart
   ```
4. **Снять диагностику и прислать разработчику** (ничего не меняет, только печатает информацию и хвост `server.log`):
   ```bash
   ~/.local/share/espanso-snippets/.venv/bin/python ~/.local/share/espanso-snippets/server.py --doctor
   ```

## Local run

Python 3 and Espanso are required.

```bash
./run.sh
```

The app runs as a single native process with an embedded localhost server. Closing the window exits the process completely; launching again (by clicking the icon or running `espanso-snippets`) starts it fresh. If an instance is already open, clicking the icon again raises its window instead of starting a second copy. Optional flags: `--port`, `--config-dir`.

При сохранении, удалении сниппета или создании файла приложение **автоматически перезапускает Espanso** (`espanso restart`, с fallback на `espanso start` / `systemctl --user restart espanso.service`), потому что на Linux файловый watcher Espanso часто пропускает новые файлы и атомарную перезапись. Если автоперезапуск не нужен, запустите с `ESPANSO_SNIPPETS_NO_AUTO_RESTART=1`. Если ваш Espanso использует нестандартный каталог конфигурации, укажите его через `ESPANSO_CONFIG_DIR=/путь/к/espanso` (или `--config-dir`).

## Security / Linux notes

- The server binds to `127.0.0.1` only and accepts API mutations only from localhost origins.
- File operations are restricted to YAML files inside the Espanso `match/` directory.
- Remote theme downloads allow only public `https` URLs (with redirect/size limits) to reduce SSRF risk.
- Command snippets are stored as text in app data (`~/Library/Application Support/Espanso Snippets/commands.json` on macOS, `~/.local/state/espanso-snippets/commands.json` on Linux) and are copied to clipboard only (not executed by the app).
- Linux support uses the same code path as macOS (pywebview native window): WebKitGTK if present in the system, otherwise `pywebview[qt]` (Qt6 WebEngine) installed inside the app venv — works without `sudo`.

## Quick palette & global hotkey

Press `⌥⌘E` (Linux: `Alt+Shift+E`, without `Super`) to open a compact Raycast-like palette over any application:

- Search by trigger, text, or tag; frequently used snippets appear first. Popularity combines `espanso stats` (when supported by the installed Espanso version) with copies made through the app itself (stored in `~/Library/Application Support/Espanso Snippets/usage.json` on macOS / `~/.local/state/espanso-snippets/usage.json` on Linux), so the ranking works even on older Espanso builds without the `stats` subcommand.
- `↑/↓` to select, `Enter` to copy the full snippet to the clipboard and close the palette, `⌘Enter` (`Ctrl+Enter` on Linux) to open it in the editor, `Esc` or click outside to dismiss.

On macOS the shortcut is registered by the app via Carbon (no Accessibility permission needed). On Linux `install.sh` binds the key to `espanso-snippets --quick` using the desktop's own settings (GNOME custom keybindings, Cinnamon `custom-list`, XFCE, or KDE); in addition, while the app is running on X11 it registers `Alt+Shift+E` directly via `XGrabKey` as a fallback in case the WM binding did not take effect.

### When the app is closed

- **macOS**: by default the shortcut works while the app is running; run `./install.sh --hotkey` to enable an optional login agent that listens for `⌥⌘E` with no window and no Dock icon and opens the palette on demand.
- **Linux**: the desktop shortcut works without a resident process.

`./uninstall.sh` removes the hotkey bindings.

## Updating from inside the app

When a newer version is published on GitHub, an **«Обновить»** button appears in the app's top bar. Clicking it downloads the latest installer and restarts the app automatically — no terminal command, `sudo`, or `git` required. Update progress is logged to `~/Library/Application Support/Espanso Snippets/update.log` on macOS and `~/.local/state/espanso-snippets/update.log` on Linux.

Launch diagnostics are written to `~/Library/Application Support/Espanso Snippets/app/server.log` on macOS and `~/.local/share/espanso-snippets/server.log` on Linux (including which global hotkey was claimed and every hotkey press).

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
