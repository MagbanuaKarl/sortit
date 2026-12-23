"""
SortIt - File Watcher
Monitors a source directory for new/modified/moved files using watchdog.
Also provides reusable directory scanning with destination-loop protection,
ignore pattern filtering, and recursive support.
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from watchdog.events import (
    FileCreatedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer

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
_SKIP_PREFIXES = (
    "~$",  # Office temp files
)

# Hidden/internal directory names to always skip during recursive scans
_SKIP_DIR_NAMES = {
    ".sortit",
    ".git",
    "__pycache__",
}


def _is_within(path: Path, parent: Path) -> bool:
    """Return True if path is equal to or inside parent directory."""
    try:
        resolved_path = path.resolve(strict=False)
        resolved_parent = parent.resolve(strict=False)
        return resolved_path == resolved_parent or resolved_parent in resolved_path.parents
    except OSError:
        return False


def _should_skip(
    file_path: str,
    source_dir: Optional[Path] = None,
    destination_dir: Optional[Path] = None,
    ignore_patterns: Optional[Sequence[str]] = None,
) -> bool:
    """
    Return True if the file should be ignored (temp/partial download,
    inside destination_dir when destination is nested inside source_dir,
    inside hidden dirs, or matching user ignore_patterns).

    Note: 0-byte files are intentionally NOT rejected here because on Windows
    apps frequently create an empty file first and write content shortly after.
    """
    path = Path(file_path)
    name = path.name
    suffix = path.suffix.lower()

    if not name or name.startswith("."):
        return True

    for prefix in _SKIP_PREFIXES:
        if name.startswith(prefix):
            return True

    if suffix in _SKIP_EXTENSIONS:
        return True

    # Check if any parent directory (relative to source_dir) is hidden/internal
    if source_dir is not None:
        try:
            rel_parts = path.resolve(strict=False).relative_to(
                source_dir.resolve(strict=False)
            ).parts[:-1]
            for part in rel_parts:
                if part.startswith(".") or part.lower() in _SKIP_DIR_NAMES:
                    return True
        except ValueError:
            pass

    # Prevent infinite self-loop when destination_dir is nested inside source_dir
    if source_dir is not None and destination_dir is not None:
        src_resolved = source_dir.resolve(strict=False)
        dst_resolved = destination_dir.resolve(strict=False)
        if dst_resolved != src_resolved and _is_within(dst_resolved, src_resolved):
            if _is_within(path, dst_resolved):
                return True

    # User-defined glob ignore patterns
    if ignore_patterns:
        name_lower = name.lower()
        for pattern in ignore_patterns:
            if fnmatch.fnmatch(name_lower, pattern.lower()):
                return True

    return False


def scan_directory(
    source_dir: str,
    recursive: bool = False,
    destination_dir: Optional[str] = None,
    ignore_patterns: Optional[Sequence[str]] = None,
) -> List[Path]:
    """
    Scan source_dir for eligible files to sort.
    Supports both top-level and recursive scans while skipping destination_dir
    (if nested inside source_dir), hidden/internal folders, and ignored patterns.
    """
    source = Path(source_dir).expanduser().resolve(strict=False)
    dest = Path(destination_dir).expanduser().resolve(strict=False) if destination_dir else None

    if not source.exists() or not source.is_dir():
        return []

    eligible: List[Path] = []

    if not recursive:
        for entry in source.iterdir():
            if entry.is_file() and not _should_skip(
                str(entry), source_dir=source, destination_dir=dest, ignore_patterns=ignore_patterns
            ):
                eligible.append(entry)
    else:
        for root, dirs, files in os.walk(source):
            root_path = Path(root)
            # Prune hidden/internal directories and nested destination_dir in-place
            pruned_dirs = []
            for d in dirs:
                d_path = root_path / d
                if d.startswith(".") or d.lower() in _SKIP_DIR_NAMES:
                    continue
                if dest is not None and dest != source and _is_within(d_path, dest):
                    continue
                pruned_dirs.append(d)
            dirs[:] = pruned_dirs

            for fname in files:
                fpath = root_path / fname
                if not _should_skip(
                    str(fpath), source_dir=source, destination_dir=dest, ignore_patterns=ignore_patterns
                ):
                    eligible.append(fpath)

    return sorted(eligible)


class _SortItEventHandler(FileSystemEventHandler):
    """
    Handles filesystem events from watchdog.
    Submits eligible file paths to the provided callback.
    """

    def __init__(
        self,
        submit_callback: Callable[[str], None],
        source_dir: Path,
        destination_dir: Optional[Path] = None,
        ignore_patterns: Optional[Sequence[str]] = None,
    ):
        super().__init__()
        self._submit = submit_callback
        self._source_dir = source_dir
        self._destination_dir = destination_dir
        self._ignore_patterns = list(ignore_patterns or [])

    def _handle(self, file_path: str, event_label: str) -> None:
        if _should_skip(
            file_path,
            source_dir=self._source_dir,
            destination_dir=self._destination_dir,
            ignore_patterns=self._ignore_patterns,
        ):
            return
        logger.info(f"[EVENT] {event_label}: '{file_path}'")
        self._submit(file_path)

    def on_created(self, event: FileCreatedEvent) -> None:
        if event.is_directory:
            return
        self._handle(event.src_path, "New file created")

    def on_modified(self, event: FileModifiedEvent) -> None:
        """
        Handles files that were created as 0 bytes and written shortly after,
        or updated in place. WorkerManager deduplicates pending submissions.
        """
        if event.is_directory:
            return
        self._handle(event.src_path, "File modified")

    def on_moved(self, event: FileMovedEvent) -> None:
        """
        Handles files moved/renamed into the watched directory
        (common with browsers: partial download → renamed to final name).
        """
        if event.is_directory:
            return
        self._handle(event.dest_path, "File moved/renamed to")


class FileWatcher:
    """
    Wraps watchdog's Observer to watch a source directory.
    On startup, optionally performs an initial scan of existing files before
    switching to real-time event monitoring.
    """

    def __init__(
        self,
        source_dir: str,
        submit_callback: Callable[[str], None],
        recursive: bool = False,
        destination_dir: Optional[str] = None,
        ignore_patterns: Optional[Sequence[str]] = None,
        scan_on_start: bool = True,
    ):
        self._source_dir = str(Path(source_dir).expanduser().resolve(strict=False))
        self._destination_dir = (
            str(Path(destination_dir).expanduser().resolve(strict=False))
            if destination_dir
            else None
        )
        self._ignore_patterns = list(ignore_patterns or [])
        self._scan_on_start = scan_on_start
        self._recursive = recursive
        self._submit = submit_callback
        self._handler = _SortItEventHandler(
            submit_callback=submit_callback,
            source_dir=Path(self._source_dir),
            destination_dir=Path(self._destination_dir) if self._destination_dir else None,
            ignore_patterns=self._ignore_patterns,
        )
        self._observer = Observer()
        self._started = False

    def start(self) -> None:
        """Scan existing files first (if enabled), then start watching for new ones."""
        source = Path(self._source_dir)

        if source.exists() and not source.is_dir():
            raise NotADirectoryError(
                f"Source path exists and is not a directory: '{self._source_dir}'"
            )

        if not source.exists():
            logger.warning(f"Source directory does not exist, creating: '{self._source_dir}'")
            source.mkdir(parents=True, exist_ok=True)

        if self._scan_on_start:
            self._scan_existing()

        self._observer.schedule(
            self._handler,
            path=str(source),
            recursive=self._recursive,
        )
        self._observer.start()
        self._started = True
        logger.info(f"Watching: '{self._source_dir}' (recursive={self._recursive})")

    def _scan_existing(self) -> None:
        """Submit all eligible existing files in the source directory."""
        files = scan_directory(
            source_dir=self._source_dir,
            recursive=self._recursive,
            destination_dir=self._destination_dir,
            ignore_patterns=self._ignore_patterns,
        )

        if not files:
            logger.info(f"[SCAN] No existing files found in '{self._source_dir}'.")
            return

        logger.info(f"[SCAN] Found {len(files)} existing file(s) — queuing for processing…")
        for file_path in files:
            logger.info(f"[SCAN] Queuing existing file: '{file_path.name}'")
            self._submit(str(file_path))

    def stop(self) -> None:
        """Stop the file system observer."""
        if not self._started:
            return
        self._observer.stop()
        self._observer.join()
        self._started = False
        logger.info(f"FileWatcher stopped for '{self._source_dir}'.")

    def is_alive(self) -> bool:
        return self._started and self._observer.is_alive()
