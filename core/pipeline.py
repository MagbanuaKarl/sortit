"""
SortIt - Processing Pipeline
Orchestrates the full 8-step file processing lifecycle.
Each worker thread instantiates its own pipeline instance.
"""

import os
import time
from pathlib import Path
from typing import Optional

from core.hasher import compute_sha256
from core.classifier import FileClassifier
from core.organizer import FileOrganizer
from database.repository import FileRepository
from utils.logger import get_logger

logger = get_logger("pipeline")


class ProcessingPipeline:
    """
    Processes a single file through the complete pipeline:

      1. Verify file existence
      2. Wait until file is stable (write complete)
      3. Compute SHA-256 hash
      4. Detect file category
      5. Insert DB record (status=processing)
      6. Compute destination path
      7. Move file
      8. Update DB record (status=completed)

    On any error → DB record marked as failed, exception logged, no crash.
    """

    def __init__(
        self,
        classifier: FileClassifier,
        organizer: FileOrganizer,
        repository: FileRepository,
        stable_wait_seconds: float = 2.0,
    ):
        self._classifier         = classifier
        self._organizer          = organizer
        self._repository         = repository
        self._stable_wait        = stable_wait_seconds

    def process(self, file_path: str) -> None:
        """Entry point: process one file from detection to organized destination."""
        path = Path(file_path)
        logger.info(f"[DETECTED] '{path.name}'")

        # Step 1 — File existence check
        if not path.exists():
            logger.warning(f"[SKIP] File no longer exists: '{file_path}'")
            return

        # Step 2 — Wait until stable
        try:
            self._wait_until_stable(file_path)
        except Exception as exc:
            logger.error(f"[STABLE-WAIT FAILED] '{path.name}': {exc}")
            return

        file_hash: Optional[str] = None

        try:
            # Step 3 — Hash
            file_hash = compute_sha256(file_path)

            # Duplicate check
            if self._repository.exists_by_hash(file_hash):
                logger.warning(f"[DUPLICATE] '{path.name}' (hash={file_hash[:12]}…) — skipping.")
                return

            # Step 4 — Classify
            category = self._classifier.classify(file_path)

            # Step 5 — Insert DB record
            self._repository.insert_processing(
                file_hash=file_hash,
                original_path=file_path,
                category=category
            )

            # Step 6 — Destination path
            destination = self._organizer.compute_destination(file_path, category)

            # Step 7 — Move
            final_destination = self._organizer.move_file(file_path, destination)

            # Step 8 — Mark completed
            self._repository.mark_completed(file_hash, final_destination)

            logger.info(
                f"[COMPLETED] '{path.name}' → category='{category}', dest='{final_destination}'"
            )

        except Exception as exc:
            logger.error(f"[FAILED] '{path.name}': {exc}", exc_info=True)
            if file_hash:
                try:
                    self._repository.mark_failed(file_hash, str(exc))
                except Exception as db_exc:
                    logger.error(f"[DB-FAIL] Could not mark record as failed: {db_exc}")

    def _wait_until_stable(self, file_path: str) -> None:
        """
        Poll file size until it stops changing, indicating the write is complete.
        Uses two consecutive reads separated by stable_wait_seconds.
        """
        previous_size = -1
        previous_mtime = -1.0
        attempts = 0
        max_attempts = 30  # 30 × wait = up to ~60 seconds for large files

        while attempts < max_attempts:
            try:
                current_size = os.path.getsize(file_path)
                current_mtime = os.path.getmtime(file_path)
            except OSError:
                time.sleep(self._stable_wait)
                attempts += 1
                continue

            if current_size == previous_size and current_mtime == previous_mtime:
                logger.debug(
                    f"File stable after {attempts} poll(s): '{file_path}' "
                    f"(size={current_size}, mtime={current_mtime})"
                )
                return

            previous_size = current_size
            previous_mtime = current_mtime
            time.sleep(self._stable_wait)
            attempts += 1

        logger.warning(f"File stability timeout reached for '{file_path}', proceeding anyway.")
