"""
SortIt - Processing Pipeline
Orchestrates the file processing lifecycle:
  1. Verify existence
  2. Wait until write is stable & readable
  3. Compute SHA-256 hash
  4. Duplicate check (respects duplicate_policy and verifies file still exists on disk)
  5. Classify file (rules → compound/single extension → MIME → others)
  6. Compute destination path (from profile's folder_template & date_source)
  7. Atomic DB claim + move file (or dry-run preview)
  8. Update DB record (completed / failed)
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from core.classifier import FileClassifier
from core.hasher import compute_sha256
from core.organizer import FileOrganizer
from database.repository import FileRepository
from utils.logger import get_logger

logger = get_logger("pipeline")


@dataclass
class ProcessingResult:
    """Structured outcome returned by ProcessingPipeline.process()."""
    status: str  # completed | dry_run | duplicate | skipped | failed
    source_path: str
    destination_path: Optional[str] = None
    category: Optional[str] = None
    file_hash: Optional[str] = None
    profile_id: str = "default"
    batch_id: Optional[str] = None
    reason: Optional[str] = None


class ProcessingPipeline:
    """
    Processes a single file through the complete lifecycle.
    Each worker thread instantiates its own pipeline instance.
    """

    def __init__(
        self,
        classifier: FileClassifier,
        organizer: FileOrganizer,
        repository: FileRepository,
        stable_wait_seconds: float = 2.0,
        duplicate_policy: str = "skip",
        profile_id: str = "default",
    ):
        self._classifier = classifier
        self._organizer = organizer
        self._repository = repository
        self._stable_wait = max(0.0, stable_wait_seconds)
        self._duplicate_policy = duplicate_policy
        self._profile_id = profile_id

    def process(
        self,
        file_path: str,
        dry_run: bool = False,
        batch_id: Optional[str] = None,
    ) -> ProcessingResult:
        """Process one file from detection to organized destination (or dry-run preview)."""
        path = Path(file_path)
        logger.info(f"[DETECTED] ({self._profile_id}) '{path.name}'")

        # Step 0 — Security: refuse symlinks
        if path.is_symlink():
            msg = f"Refusing to process symlink: '{file_path}'"
            logger.warning(f"[SKIP] {msg}")
            return ProcessingResult(
                status="skipped",
                source_path=file_path,
                profile_id=self._profile_id,
                batch_id=batch_id,
                reason=msg,
            )

        # Step 1 — File existence check
        if not path.exists() or not path.is_file():
            msg = f"File no longer exists: '{file_path}'"
            logger.warning(f"[SKIP] {msg}")
            return ProcessingResult(
                status="skipped",
                source_path=file_path,
                profile_id=self._profile_id,
                reason=msg,
            )

        # Step 2 — Wait until write is stable (skipped in dry-run mode)
        if not dry_run:
            try:
                self._wait_until_stable(file_path)
            except Exception as exc:
                logger.error(f"[STABLE-WAIT FAILED] '{path.name}': {exc}")
                return ProcessingResult(
                    status="failed",
                    source_path=file_path,
                    profile_id=self._profile_id,
                    reason=str(exc),
                )

            if not path.exists():
                msg = f"File disappeared during stability wait: '{file_path}'"
                logger.warning(f"[SKIP] {msg}")
                return ProcessingResult(
                    status="skipped",
                    source_path=file_path,
                    profile_id=self._profile_id,
                    reason=msg,
                )

        file_hash: Optional[str] = None
        claimed = False

        try:
            # Step 3 — Hash
            file_hash = compute_sha256(file_path)

            # Step 4 — Duplicate check (only skip if completed file STILL exists on disk)
            existing = self._repository.find_completed_by_hash(file_hash)
            if existing and existing.new_path and Path(existing.new_path).exists():
                if self._duplicate_policy == "skip":
                    msg = f"Duplicate of '{existing.new_path}'"
                    logger.warning(
                        f"[DUPLICATE] '{path.name}' (hash={file_hash[:12]}…) — skipping."
                    )
                    return ProcessingResult(
                        status="duplicate",
                        source_path=file_path,
                        destination_path=existing.new_path,
                        category=existing.category,
                        file_hash=file_hash,
                        profile_id=self._profile_id,
                        reason=msg,
                    )

            # Step 5 — Classify
            category = self._classifier.classify(file_path)

            # Step 6 — Compute destination path
            overwrite = self._duplicate_policy == "overwrite"
            destination = self._organizer.compute_destination(
                file_path=file_path,
                category=category,
                resolve_collisions=not overwrite,
            )

            # Dry-run exits before any DB or filesystem mutation
            if dry_run:
                logger.info(f"[DRY-RUN] '{path.name}' → '{destination}' (category='{category}')")
                return ProcessingResult(
                    status="dry_run",
                    source_path=file_path,
                    destination_path=destination,
                    category=category,
                    file_hash=file_hash,
                    profile_id=self._profile_id,
                )

            # Step 7 — Atomic DB claim
            allow_reprocess = self._duplicate_policy in {"rename", "overwrite"}
            claimed = self._repository.claim_processing(
                file_hash=file_hash,
                original_path=file_path,
                category=category,
                profile_id=self._profile_id,
                allow_reprocess=allow_reprocess,
                batch_id=batch_id,
            )
            if not claimed:
                msg = "File already being processed or completed by another worker"
                logger.warning(f"[DUPLICATE] '{path.name}' (hash={file_hash[:12]}…) — {msg}.")
                return ProcessingResult(
                    status="duplicate",
                    source_path=file_path,
                    category=category,
                    file_hash=file_hash,
                    profile_id=self._profile_id,
                    reason=msg,
                )

            # Step 8 — Move file
            final_destination = self._organizer.move_file(
                source_path=file_path,
                destination_path=destination,
                overwrite=overwrite,
            )

            # Step 9 — Mark completed
            self._repository.mark_completed(file_hash, final_destination)

            logger.info(
                f"[COMPLETED] '{path.name}' → category='{category}', dest='{final_destination}'"
            )
            return ProcessingResult(
                status="completed",
                source_path=file_path,
                destination_path=final_destination,
                category=category,
                file_hash=file_hash,
                profile_id=self._profile_id,
                batch_id=batch_id,
            )

        except Exception as exc:
            logger.error(f"[FAILED] '{path.name}': {exc}", exc_info=True)
            if file_hash and claimed:
                try:
                    self._repository.mark_failed(file_hash, str(exc))
                except Exception as db_exc:
                    logger.error(f"[DB-FAIL] Could not mark record as failed: {db_exc}")
            return ProcessingResult(
                status="failed",
                source_path=file_path,
                file_hash=file_hash,
                profile_id=self._profile_id,
                reason=str(exc),
            )

    def _wait_until_stable(self, file_path: str) -> None:
        """
        Poll file size, mtime, and read accessibility until stable,
        indicating the write/download is complete.
        """
        if self._stable_wait <= 0:
            return

        previous_size = -1
        previous_mtime = -1.0
        attempts = 0
        max_attempts = 30  # 30 × wait = up to ~60 seconds for large files

        while attempts < max_attempts:
            try:
                stat = os.stat(file_path)
                current_size = stat.st_size
                current_mtime = stat.st_mtime
                # Verify file is not exclusively locked by another process (Windows)
                with open(file_path, "rb"):
                    pass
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
