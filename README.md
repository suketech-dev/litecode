# LiteCode

A minimal, zero-dependency local Web IDE powered by a single-file frontend (`index.html`) and a Python standard-library HTTP server (`server.py`).

## Features

- **Single-file UI:** Dark-theme Web IDE (HTML, CSS, and vanilla JavaScript) with no external libraries or CDN dependencies.
- **Explorer & Tabs:** Browse, filter, open, create, rename, and delete files within the active workspace.
- **Editor:** Line numbers, tab indentation, auto-pairing, comment toggling (`Cmd/Ctrl+/`) and status bar with cursor position.
- **Find & Replace:** In-file search and replace (`Cmd/Ctrl+F`).
- **Quick Open & Command Palette:** `Cmd/Ctrl+P` for files, `Cmd/Ctrl+Shift+P` for commands.
- **Integrated Terminal:** Stateless command runner scoped to the workspace directory (``Ctrl+` ``).
- **Token-protected API:** Local requests require an `X-LiteCode-Token` header injected by `server.py`.

## Requirements

- Python 3 (standard library only)

## Usage

Run directly from this directory:

```bash
LITE_CODE_DIR="$PWD" LITE_CODE_PORT=4173 python3 ./server.py
```

Or open another project directory:

```bash
LITE_CODE_DIR="/path/to/your/project" LITE_CODE_PORT=4173 python3 ./server.py
```

Then open `http://127.0.0.1:4173` in your browser.

### Using `run.sh`

```bash
chmod +x run.sh
./run.sh /path/to/your/project
```

> Note: Ensure `run.sh` points to your local `server.py` path (if you cloned the repo outside `~/lite-code`).

## Files

- `index.html` — Single-file Web IDE frontend
- `server.py` — Local Python HTTP server (`ThreadingHTTPServer`) and REST API
- `run.sh` — Helper launch script
- `.gitignore` — Excludes backups, Python cache, and macOS metadata
