"""
SortIt - File Organizer
Computes destination paths and moves files into the organized directory tree.
"""

import os
import shutil
from datetime import datetime
from pathlib import Path

from utils.logger import get_logger

logger = get_logger("organizer")


class FileOrganizer:
    """
    Handles computing the destination path and physically moving files.
    Directory structure: destination_root / year / month / category / filename
    """

    def __init__(self, destination_root: str):
        self._root = Path(destination_root)

    def compute_destination(self, file_path: str, category: str, reference_time: datetime = None) -> str:
        """
        Compute the full destination path for a file.

        Args:
            file_path:       Source file path.
            category:        Classified category string.
            reference_time:  Date to use for year/month bucketing (defaults to now).

        Returns:
            Absolute destination path string.
        """
        if reference_time is None:
            reference_time = datetime.now()

        year  = reference_time.strftime("%Y")
        month = reference_time.strftime("%m")

        source = Path(file_path)
        dest_dir = self._root / year / month / category
        dest_path = dest_dir / source.name

        # Handle filename collisions by appending a counter
        if dest_path.exists():
            dest_path = self._resolve_collision(dest_dir, source)

        return str(dest_path)

    def move_file(self, source_path: str, destination_path: str) -> str:
        """
        Create destination directories and move the file.

        Returns:
            The final destination path (may differ from input if collision resolved).

        Raises:
            FileNotFoundError: if source file has disappeared.
            OSError: for permission or IO failures.
        """
        source = Path(source_path)
        destination = Path(destination_path)

        if not source.exists():
            raise FileNotFoundError(f"Source file missing: {source_path}")

        destination.parent.mkdir(parents=True, exist_ok=True)

        shutil.move(str(source), str(destination))
        logger.info(f"Moved '{source.name}' → '{destination}'")

        return str(destination)

    @staticmethod
    def _resolve_collision(dest_dir: Path, source: Path) -> Path:
        """
        If a file with the same name exists at the destination,
        append a numeric suffix: file(1).pdf, file(2).pdf, etc.
        """
        stem   = source.stem
        suffix = source.suffix
        counter = 1

        while True:
            candidate = dest_dir / f"{stem}({counter}){suffix}"
            if not candidate.exists():
                return candidate
            counter += 1
