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

## Install (GitLab)

macOS and Linux — one command for work computers:

```bash
curl -fsSL https://gitlab.com/sprnthost-ru-group/espanso-snippets-sph/-/raw/main/get.sh | bash
```

`get.sh` clones the repository from `DEFAULT_CLONE_URL` and runs `install.sh`.
To point the bootstrap at another repository, set `ESPANSO_SNIPPETS_URL=<clone URL>`
or `ESPANSO_SNIPPETS_REPO=OWNER/REPO` (GitHub by default).

Or clone and install manually:

```bash
git clone https://gitlab.com/sprnthost-ru-group/espanso-snippets-sph.git
cd espanso-snippets-sph
./install.sh
```

Homebrew (optional, macOS):

```bash
brew install --HEAD https://gitlab.com/sprnthost-ru-group/espanso-snippets-sph.git
```

Linux also needs `git`, `curl`, the Python venv module (`python3-venv` on Debian/Ubuntu), and WebKitGTK for the native window:

- Debian/Ubuntu: `sudo apt install python3-gi gir1.2-webkit2-4.1`
- Fedora: `sudo dnf install python3-gobject webkit2gtk4.1`
- Arch: `sudo pacman -S python-gobject webkit2gtk`

The app is a native window only (WKWebView on macOS, WebKitGTK on Linux) — no browser is used.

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
- Linux support uses the same code path as macOS (pywebview + WebKitGTK). Runtime deps: `python3-gi` + `gir1.2-webkit2-4.1` (Debian/Ubuntu naming).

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
