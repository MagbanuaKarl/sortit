# SortIt — Automated File Organisation Service

SortIt is a **background automation service** that watches a source folder and organises files into an organised destination tree.

This repository now supports:
- passing the watched source directory at runtime
- passing the destination directory at runtime
- sorting directly into the configured destination without forcing a `SortIt/` root
- optional recursive watching
- improved duplicate suppression and failure tracking

---

## Features

| Feature | Detail |
|---|---|
| **Automatic detection** | Watches the source folder in real time using filesystem events |
| **Destination override** | Use `--source-dir` and `--destination-dir` to control input/output |
| **Duplicate prevention** | SHA-256 hashing — same file never moved twice |
| **Crash-safe pipeline** | Every file tracked in SQLite with `processing → completed / failed` states |
| **Concurrent workers** | Thread pool with backpressure-aware bounded queue |
| **Configurable** | Paths, categories, workers, and recursive watching set via `config.yaml` |
| **Audit log** | Rotating log file + console output |
| **Extensible** | Clean modular architecture — easy to add GUI, cloud sync, AI tagging |

---

## Quick Start

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure (optional)

Edit `config.yaml` to set your source and destination directories and recursive watch mode:

```yaml
watcher:
  source_dir: "C:/Users/YourName/Downloads"
  stable_wait_seconds: 2.0
  recursive: false

organize:
  destination_dir: "C:/Users/YourName/Downloads"
```

### 3. Run

```bash
python main.py --source-dir "C:\Users\Karl\Downloads" --destination-dir "C:\Users\Karl\Downloads"
```

If destination is the same as source, SortIt will still organise files into subfolders like `year/month/category` inside that directory.

Press **Ctrl+C** to stop cleanly.

---

## Directory Structure

```
sortit/
│
├── core/
│   ├── pipeline.py       # 8-step file processing lifecycle
│   ├── classifier.py     # Extension + MIME-type file categorisation
│   ├── hasher.py         # Streaming SHA-256 hashing
│   └── organizer.py      # Destination path logic + file moving
│
├── workers/
│   └── worker_manager.py # Thread pool + bounded queue + graceful shutdown
│
├── watcher/
│   └── file_watcher.py   # watchdog-based filesystem event monitor
│
├── database/
│   └── repository.py     # SQLite CRUD — one instance per worker thread
│
├── config/
│   └── config_loader.py  # YAML config with dataclass models + defaults
│
├── utils/
│   └── logger.py         # Rotating file + console logging
│
├── main.py               # Entry point — wires all components together
├── config.yaml           # User configuration
└── requirements.txt
```

---

## How It Works

```
FileWatcher  (watchdog)
     │  file path
     ▼
 Queue (bounded, max 1000)         ← backpressure here
     │
     ▼
WorkerManager  (ThreadPoolExecutor)
     │  one pipeline per thread
     ▼
ProcessingPipeline
  1. Verify file exists
  2. Wait until write is stable  (size + mtime polling)
  3. SHA-256 hash
  4. Category detection          (extension + MIME)
  5. DB insert  status=processing
  6. Compute destination path    (root/year/month/category/file)
  7. Move file
  8. DB update  status=completed
     │
     ▼
SQLite + Organised filesystem
```

---

## File Categories

| Category | Example extensions |
|---|---|
| `documents` | `.pdf .docx .xlsx .pptx .txt .csv` |
| `images` | `.jpg .png .gif .svg .webp .heic` |
| `videos` | `.mp4 .mkv .avi .mov .webm` |
| `audio` | `.mp3 .wav .flac .aac .ogg` |
| `archives` | `.zip .tar .gz .7z .rar` |
| `code` | `.py .js .ts .html .java .go .rs` |
| `others` | Anything not matched above |

All categories and their extensions are fully configurable in `config.yaml`.

---

## Database Schema

```sql
CREATE TABLE files (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    hash            TEXT    UNIQUE NOT NULL,
    original_path   TEXT    NOT NULL,
    new_path        TEXT,
    category        TEXT    NOT NULL DEFAULT 'others',
    status          TEXT    NOT NULL DEFAULT 'processing',  -- processing|completed|failed
    failure_reason  TEXT,
    created_at      TIMESTAMP NOT NULL,
    updated_at      TIMESTAMP NOT NULL
);
```

Default location: `~/.sortit/sortit.db`

---

## Configuration Reference

```yaml
database:
  path: "~/.sortit/sortit.db"

watcher:
  source_dir: "~/Downloads"
  stable_wait_seconds: 2.0      # How long to wait after last write
  recursive: false              # Watch subfolders recursively

workers:
  count: 4                      # Worker threads (default: min(4, cpu_count))
  queue_max_size: 1000          # Bounded queue size

organize:
  destination_dir: "~/SortIt"

logging:
  log_dir: "logs"
  log_file: "sortit.log"
  level: "INFO"                 # DEBUG | INFO | WARNING | ERROR
```

---

## Running as a Background Service

### Windows (Task Scheduler)
Create a basic task pointing to `pythonw.exe main.py` with "Run whether user is logged on or not".

### Linux / macOS (systemd / launchd)
Create a systemd unit or launchd plist pointing to `python main.py`.

---

## Extending SortIt

The architecture is designed for easy extension:

- **GUI dashboard** — query `sortit.db` directly for file stats
- **Cloud backup** — hook into `pipeline.py` after `move_file()`
- **AI categorisation** — replace/extend `FileClassifier`
- **Web UI** — expose `repository.get_stats()` via Flask/FastAPI
- **Notifications** — add a notifier call after `mark_completed()`

---

## Requirements

- Python 3.11+
- `watchdog >= 4.0.0`
- `PyYAML >= 6.0`

All dependencies are free and open source.
