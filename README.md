# espanso-snippets

Friendly editor for Espanso matches on macOS and Linux.

Espanso stores snippets as YAML. This app opens the current config, shows the most used snippets first, and lets you search, add and edit matches without writing YAML.

## Features

- home page with the most used snippets
- search across personal files and packages
- add, edit, duplicate and delete matches
- Russian interface
- plain text, Markdown, HTML, forms, images
- clipboard, word triggers, case propagation
- vars: date, clipboard, choice, form, shell
- keep YAML comments
- backup a file before each save

## Install from GitHub

macOS and Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/pokaneprishel/espanso-snippets/main/get.sh | bash
```

Or clone and install:

```bash
git clone https://github.com/pokaneprishel/espanso-snippets.git
cd espanso-snippets
./install.sh
```

Homebrew, once the repo is a tap:

```bash
brew tap pokaneprishel/espanso-snippets https://github.com/pokaneprishel/espanso-snippets
brew install --HEAD espanso-snippets
```

Linux also needs `git`, `curl`, and the Python venv module (`python3-venv` on Debian/Ubuntu).

## Local run

Python 3 and Espanso are required.

```bash
./run.sh
```

The UI is at `http://127.0.0.1:17865/`.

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
