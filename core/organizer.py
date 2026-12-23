"""
SortIt - File Organizer
Computes destination paths from configurable templates, moves files safely
with thread-safe collision resolution, and supports undoing moves.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from utils.logger import get_logger

logger = get_logger("organizer")

# Shared lock to ensure collision checks + moves are atomic across worker threads
_MOVE_LOCK = threading.Lock()

# Characters disallowed in Windows path segments
_INVALID_SEGMENT_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


def _sanitize_segment(segment: str) -> str:
    """Sanitize a single folder path segment for safe cross-platform creation."""
    cleaned = _INVALID_SEGMENT_CHARS.sub("_", segment).strip().strip(".")
    if not cleaned or cleaned in {".", ".."}:
        return "others"
    return cleaned


class FileOrganizer:
    """
    Handles computing destination paths from templates and physically moving files.
    Supported template variables: {year}, {month}, {day}, {category}, {ext}
    """

    def __init__(
        self,
        destination_root: str,
        folder_template: str = "{year}/{month}/{category}",
        date_source: str = "modified",
    ):
        self._root = Path(destination_root).expanduser().resolve(strict=False)
        self._template = folder_template or "{year}/{month}/{category}"
        self._date_source = date_source

    @property
    def destination_root(self) -> Path:
        return self._root

    def _get_reference_time(self, source: Path, reference_time: Optional[datetime] = None) -> datetime:
        """Determine the date used for template placeholders."""
        if reference_time is not None:
            return reference_time

        if self._date_source == "now":
            return datetime.now()

        try:
            stat = source.stat()
            if self._date_source == "created":
                # On Windows, st_ctime is creation time; st_birthtime if available on Unix
                ts = getattr(stat, "st_birthtime", stat.st_ctime)
                return datetime.fromtimestamp(ts)
            # Default: modified
            return datetime.fromtimestamp(stat.st_mtime)
        except OSError:
            return datetime.now()

    def _render_destination_dir(self, source: Path, category: str, ref_time: datetime) -> Path:
        """Render folder_template into a safe subdirectory under destination_root."""
        ext = source.suffix.lstrip(".").lower() or "no_ext"
        tokens = {
            "year": ref_time.strftime("%Y"),
            "month": ref_time.strftime("%m"),
            "day": ref_time.strftime("%d"),
            "category": category or "others",
            "ext": ext,
        }

        try:
            rendered = self._template.format(**tokens)
        except (KeyError, ValueError) as exc:
            logger.warning(f"Invalid folder_template '{self._template}': {exc}. Using default.")
            rendered = "{year}/{month}/{category}".format(**tokens)

        # Normalize separators and strip traversal attempts
        raw_parts = rendered.replace("\\", "/").split("/")
        safe_parts = [
            _sanitize_segment(part)
            for part in raw_parts
            if part.strip() and part.strip() not in {".", ".."}
        ]

        dest_dir = self._root
        for part in safe_parts:
            dest_dir = dest_dir / part
        return dest_dir

    def compute_destination(
        self,
        file_path: str,
        category: str,
        reference_time: Optional[datetime] = None,
        resolve_collisions: bool = True,
    ) -> str:
        """
        Compute the full destination path for a file without mutating the filesystem.
        """
        source = Path(file_path)
        ref_time = self._get_reference_time(source, reference_time)
        dest_dir = self._render_destination_dir(source, category, ref_time)
        dest_path = dest_dir / source.name

        if resolve_collisions and dest_path.exists():
            dest_path = self._resolve_collision(dest_dir, source)

        return str(dest_path)

    def move_file(
        self,
        source_path: str,
        destination_path: str,
        overwrite: bool = False,
    ) -> str:
        """
        Create destination directories and move the file.
        Uses a lock so concurrent workers cannot overwrite each other on collisions.
        """
        source = Path(source_path)
        destination = Path(destination_path)

        with _MOVE_LOCK:
            if source.is_symlink():
                raise ValueError(f"Refusing to move symlink for security: {source_path}")
            if not source.exists():
                raise FileNotFoundError(f"Source file missing: {source_path}")

            # Security: ensure resolved destination stays strictly within destination_root
            root_resolved = self._root.resolve(strict=False)
            dest_resolved = destination.resolve(strict=False)
            if root_resolved not in dest_resolved.parents:
                raise ValueError(
                    f"Destination escapes root directory: '{dest_resolved}' outside '{root_resolved}'"
                )

            destination.parent.mkdir(parents=True, exist_ok=True)

            if destination.exists() and not overwrite:
                destination = self._resolve_collision(destination.parent, source)

            self._safe_move(source, destination)
            logger.info(f"Moved '{source.name}' → '{destination}'")
            return str(destination)

    @staticmethod
    def _safe_move(source: Path, destination: Path) -> None:
        """
        Integrity-first move:
          - Same volume: atomic os.replace()
          - Cross volume: check free space, copy to temp file, verify size, atomic replace, unlink source.
        """
        try:
            os.replace(str(source), str(destination))
            return
        except OSError:
            # Cross-device link or volume boundary — perform verified staged copy
            pass

        src_size = source.stat().st_size
        free_bytes = shutil.disk_usage(str(destination.parent)).free
        if free_bytes < src_size:
            raise OSError(
                f"Insufficient disk space at '{destination.parent}' "
                f"(need {src_size} bytes, {free_bytes} available)"
            )

        staged = destination.with_name(f".{destination.name}.sortit_tmp")
        try:
            shutil.copy2(str(source), str(staged))
            if staged.stat().st_size != src_size:
                raise IOError(f"Staged copy size mismatch for '{source.name}'")
            os.replace(str(staged), str(destination))
            source.unlink()
        except Exception:
            if staged.exists():
                try:
                    staged.unlink()
                except OSError:
                    pass
            raise

    def undo_move(self, current_path: str, original_path: str) -> str:
        """
        Move a previously sorted file back to its original location and clean up
        any empty directories created under destination_root.
        """
        current = Path(current_path)
        original = Path(original_path)

        with _MOVE_LOCK:
            if not current.exists():
                raise FileNotFoundError(f"Cannot undo; file no longer exists: {current_path}")

            original.parent.mkdir(parents=True, exist_ok=True)
            target = original
            if target.exists():
                target = self._resolve_collision(original.parent, current)

            shutil.move(str(current), str(target))
            logger.info(f"Undid move: '{current}' → '{target}'")
            self._prune_empty_parents(current.parent)
            return str(target)

    def _prune_empty_parents(self, directory: Path) -> None:
        """Remove empty directories upward up to (but not including) destination_root."""
        try:
            current = directory.resolve(strict=False)
            root = self._root.resolve(strict=False)
            while current != root and root in current.parents:
                if any(current.iterdir()):
                    break
                current.rmdir()
                current = current.parent
        except OSError:
            pass

    @staticmethod
    def _resolve_collision(dest_dir: Path, source: Path) -> Path:
        """
        If a file with the same name exists at the destination,
        append a numeric suffix: file(1).pdf, file(2).pdf, etc.
        """
        stem = source.stem
        suffix = source.suffix
        counter = 1

        while True:
            candidate = dest_dir / f"{stem}({counter}){suffix}"
            if not candidate.exists():
                return candidate
            counter += 1
