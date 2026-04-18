"""
SortIt - File Watcher
Monitors the source directory for new files using watchdog.
Also performs an initial scan on startup to process existing files.
Submits detected file paths to the WorkerManager.
"""

import os
from pathlib import Path
from typing import Callable

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler, FileCreatedEvent, FileMovedEvent

from utils.logger import get_logger

logger = get_logger("watcher")

# Partial/temporary file extensions to skip during scanning
_SKIP_EXTENSIONS = {
    ".crdownload",  # Chrome partial download
    ".part",        # Firefox partial download
    ".tmp",         # Generic temp
    ".temp",
    ".download",
    ".partial",
}

# Common temporary filename prefixes to skip
_SKIP_PREFIXES = {
    "~$",  # Office temp files
}


class _SortItEventHandler(FileSystemEventHandler):
    """
    Handles filesystem events from watchdog.
    Submits new file paths to the provided callback (worker_manager.submit).
    """

    def __init__(self, submit_callback: Callable[[str], None]):
        super().__init__()
        self._submit = submit_callback

    def on_created(self, event: FileCreatedEvent) -> None:
        if event.is_directory:
            return
        file_path = event.src_path
        if _should_skip(file_path):
            return
        logger.info(f"[EVENT] New file created: '{file_path}'")
        self._submit(file_path)

    def on_moved(self, event: FileMovedEvent) -> None:
        """
        Handles files that are moved/renamed into the watched directory
        (common with browsers: partial download → renamed to final name).
        """
        if event.is_directory:
            return
        file_path = event.dest_path
        if _should_skip(file_path):
            return
        logger.info(f"[EVENT] File moved/renamed to: '{file_path}'")
        self._submit(file_path)


class FileWatcher:
    """
    Wraps watchdog's Observer to watch a source directory.
    On startup, performs an initial scan of existing files before
    switching to real-time event monitoring.
    """

    def __init__(self, source_dir: str, submit_callback: Callable[[str], None], recursive: bool = False):
        self._source_dir = source_dir
        self._handler    = _SortItEventHandler(submit_callback)
        self._observer   = Observer()
        self._submit     = submit_callback
        self._recursive  = recursive

    def start(self) -> None:
        """Scan existing files first, then start watching for new ones."""
        source = Path(self._source_dir)

        if source.exists() and not source.is_dir():
            raise NotADirectoryError(f"Source path exists and is not a directory: '{self._source_dir}'")

        if not source.exists():
            logger.warning(f"Source directory does not exist, creating: '{self._source_dir}'")
            source.mkdir(parents=True, exist_ok=True)

        # ── Initial scan of existing files ────────────────────────────────
        self._scan_existing(source)

        # ── Real-time watcher ─────────────────────────────────────────────
        self._observer.schedule(
            self._handler,
            path=str(source),
            recursive=self._recursive
        )
        self._observer.start()
        logger.info(f"Watching: '{self._source_dir}' (recursive={self._recursive})")

    def _scan_existing(self, source: Path) -> None:
        """
        Submit all existing top-level files in the source directory.
        Skips subdirectories and known partial/temp extensions.
        """
        files = [f for f in source.iterdir() if f.is_file() and not _should_skip(str(f))]

        if not files:
            logger.info("[SCAN] No existing files found to process.")
            return

        logger.info(f"[SCAN] Found {len(files)} existing file(s) — queuing for processing…")
        for file_path in sorted(files):
            logger.info(f"[SCAN] Queuing existing file: '{file_path.name}'")
            self._submit(str(file_path))

    def stop(self) -> None:
        """Stop the file system observer."""
        self._observer.stop()
        self._observer.join()
        logger.info("FileWatcher stopped.")

    def is_alive(self) -> bool:
        return self._observer.is_alive()


def _should_skip(file_path: str) -> bool:
    """Return True if the file should be ignored (temp/partial download)."""
    path = Path(file_path)
    suffix = path.suffix.lower()
    name = path.name

    if name.startswith("."):
        return True

    for prefix in _SKIP_PREFIXES:
        if name.startswith(prefix):
            return True

    if suffix in _SKIP_EXTENSIONS:
        return True

    try:
        if path.stat().st_size == 0:
            return True
    except OSError:
        return True

    return False
