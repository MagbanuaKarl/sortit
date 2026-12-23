# SortIt — Automated Windows File Organizer

[![CI](https://github.com/MagbanuaKarl/sortit/actions/workflows/ci.yml/badge.svg)](https://github.com/MagbanuaKarl/sortit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)

SortIt is a **Windows desktop application and background automation service** that watches one or more directories and organizes files according to customizable per-folder rules, templates, and categories.

---

## Architecture

```mermaid
flowchart LR
    GUI["PySide6 Desktop App & System Tray"] --> Service["SortItService Façade"]
    CLI["CLI (main.py)"] --> Service
    FS["Source Folder(s)"] -->|"Filesystem Events"| Watcher["FileWatcher(s)"]
    Watcher --> Workers["WorkerManager (Thread Pool)"]
    Service --> Watcher
    Service --> Workers
    Workers --> Pipeline["ProcessingPipeline"]
    Pipeline --> Classifier["FileClassifier (Rules + Ext + MIME)"]
    Pipeline --> Organizer["FileOrganizer (Templates + Safe Move + Undo)"]
    Pipeline --> DB[("SQLite Audit, Batch & History DB")]
```

---

## Features

| Feature | Detail |
|---|---|
| **Windows Desktop UI & System Tray** | Modern PySide6 dark UI with Dashboard, Directory Profiles, Category Editor, History & Undo, Settings, and minimize-to-tray |
| **Multi-directory profiles** | Configure independent source/destination folders, templates, duplicate policies, and rules per directory |
| **Customizable folder templates** | Placeholders `{year}`, `{month}`, `{day}`, `{category}`, `{ext}` with live path preview |
| **Dynamic categories & filename rules** | Add/edit categories freely; match glob (`invoice*`) or regex (`regex:...`) rules + compound extensions (`.tar.gz`) |
| **Dry-run & one-shot mode** | Preview planned moves before touching disk (`Dry-Run` button or `--dry-run`) |
| **Single & Batch Undo** | Restore individual files or an entire sort batch with one click and prune empty folders |
| **Security & Integrity** | Symlink rejection, destination path-escape guard, atomic same-volume `os.replace`, verified staged cross-volume copy with disk-space check |
| **Crash Recovery & Concurrency** | SQLite WAL + `busy_timeout`, atomic DB claims, locked collision resolution, automatic recovery of interrupted `processing` records on startup |
| **Windows Native Integration** | Per-session single-instance mutex lock, `%LOCALAPPDATA%\SortIt` config/DB isolation, Start-with-Windows toggle, Explorer reveal |
| **Loop-safe recursive watching** | Automatically ignores nested destination directories, partial downloads (`.crdownload`, `.part`), `.sortit/`, and custom ignore patterns |

---

## Quick Start

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Launch the Windows Desktop App

```bash
python gui.py
```

By default, the desktop app stores editable settings, history (`sortit.db`), and logs in `%LOCALAPPDATA%\SortIt` so upgrades never overwrite your rules. Pass `--portable` to use `config.yaml` in the project directory instead, or `--minimized` to start in the system tray.

### 3. Build a Standalone Windows `.exe`

```bash
pip install pyinstaller
python -m PyInstaller --clean --noconfirm sortit.spec
```

The standalone windowed executable is generated at `dist/SortIt.exe`.

### 4. CLI Usage (Optional / Headless)

```bash
# Preview without moving files (Dry Run)
python main.py --source-dir "C:\Users\YourName\Downloads" --destination-dir "C:\Users\YourName\Downloads\SortIt" --dry-run

# Sort existing files once and exit
python main.py --once

# Watch continuously in real time (Press Ctrl+C to stop)
python main.py

# View history & undo a move
python main.py --history 20
python main.py --undo 1
```

---

## Directory Structure

```
sortit/
├── ui/
│   ├── main_window.py    # PySide6 main window, pages, and system tray
│   ├── dialogs.py        # Profile rule editor (with live preview) & Dry-Run dialog
│   └── styles.py         # Dark theme QSS & vector app icon
├── config/
│   └── config_loader.py  # YAML load/save, validation, dynamic categories & WatchProfiles
├── core/
│   ├── service.py        # High-level SortItService façade (shared by GUI & CLI)
│   ├── pipeline.py       # File processing lifecycle, symlink guard & dry-run
│   ├── classifier.py     # Filename rules + compound/single extensions + MIME fallback
│   ├── hasher.py         # Streaming SHA-256 hashing
│   └── organizer.py      # Template rendering, escape guard, atomic/staged move & undo
├── watcher/
│   └── file_watcher.py   # Watchdog monitor + recursive loop-safe scanner
├── workers/
│   └── worker_manager.py # Bounded queue, thread pool, pause/resume, event callbacks
├── database/
│   └── repository.py     # Thread-safe SQLite CRUD, migrations, batch tracking & crash recovery
├── utils/
│   ├── app_paths.py      # %LOCALAPPDATA%\SortIt user data path resolution
│   ├── platform_win.py   # Single-instance mutex, Windows startup registry, Explorer helper
│   └── logger.py         # Rotating file + console logging
├── tests/
│   └── test_sortit.py    # Unit and integration test suite (pytest)
├── gui.py                # Windows desktop application entry point
├── main.py               # CLI entry point
├── sortit.spec           # PyInstaller standalone Windows executable spec
├── config.yaml           # Default configuration template
└── requirements.txt
```

---

## Running Tests

```bash
pytest -v
```

---

## Requirements

- Python 3.11+
- `watchdog >= 4.0.0`
- `PyYAML >= 6.0`
- `platformdirs >= 4.0.0`
- `PySide6 >= 6.6.0` (Windows desktop UI)
