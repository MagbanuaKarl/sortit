"""
SortIt - Service Façade
High-level application controller shared by both the CLI (main.py) and
future desktop GUI / system tray interfaces.
"""

from __future__ import annotations

import threading
import uuid
from typing import Callable, Dict, List, Optional

from config.config_loader import AppConfig, WatchProfile, save_config
from core.classifier import FileClassifier
from core.organizer import FileOrganizer
from core.pipeline import ProcessingPipeline, ProcessingResult
from database.repository import FileRecord, FileRepository
from utils.logger import get_logger
from watcher.file_watcher import FileWatcher, scan_directory
from workers.worker_manager import WorkerManager

logger = get_logger("service")


class SortItService:
    """
    Orchestrates all SortIt components:
      - Multi-profile real-time FileWatchers + WorkerManager
      - Synchronous one-shot sorting and dry-run previews
      - Undo support for previously sorted files
      - History, stats, pause/resume, and live config reload
      - Event listener hooks for UI updates
    """

    def __init__(self, config: AppConfig, config_path: Optional[str] = None):
        self._config = config
        self._config_path = config_path
        self._manager: Optional[WorkerManager] = None
        self._watchers: Dict[str, FileWatcher] = {}
        self._listeners: List[Callable[[ProcessingResult], None]] = []
        self._lock = threading.Lock()
        self._running = False

    @property
    def config(self) -> AppConfig:
        return self._config

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return bool(self._manager and self._manager.is_paused)

    def add_listener(self, callback: Callable[[ProcessingResult], None]) -> None:
        """Register a listener invoked whenever a file finishes processing."""
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[ProcessingResult], None]) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def _emit_result(self, result: ProcessingResult) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(result)
            except Exception as exc:
                logger.error(f"Event listener error: {exc}")

    def start(self, scan_on_start: bool = True) -> None:
        """Start the worker pool and a FileWatcher for every enabled WatchProfile."""
        with self._lock:
            if self._running:
                logger.warning("SortItService is already running.")
                return

            # Crash recovery: unstick any rows left in 'processing' from a prior crash
            self.recover_interrupted()

            active_profiles = self._config.get_active_profiles()
            if not active_profiles:
                logger.warning("No enabled watch profiles configured.")

            self._manager = WorkerManager(self._config, on_result=self._emit_result)
            self._manager.start()

            self._watchers = {}
            for profile in active_profiles:
                watcher = FileWatcher(
                    source_dir=profile.source_dir,
                    submit_callback=lambda fp, pid=profile.id: self._manager.submit(fp, pid),
                    recursive=profile.recursive,
                    destination_dir=profile.destination_dir,
                    ignore_patterns=profile.ignore_patterns,
                    scan_on_start=scan_on_start,
                )
                watcher.start()
                self._watchers[profile.id] = watcher

            self._running = True
            logger.info(f"SortItService started ({len(self._watchers)} active profile(s)).")

    def stop(self) -> None:
        """Stop all watchers and drain the worker pool cleanly."""
        with self._lock:
            if not self._running:
                return

            for watcher in self._watchers.values():
                watcher.stop()
            self._watchers.clear()

            if self._manager:
                self._manager.stop()
                self._manager = None

            self._running = False
            logger.info("SortItService stopped.")

    def pause(self) -> None:
        if self._manager:
            self._manager.pause()

    def resume(self) -> None:
        if self._manager:
            self._manager.resume()

    def reload_config(self, new_config: AppConfig, persist: bool = False) -> None:
        """Hot-reload configuration by cleanly restarting active watchers/workers."""
        was_running = self._running
        if was_running:
            self.stop()

        self._config = new_config
        if persist and self._config_path:
            save_config(new_config, self._config_path)

        if was_running:
            self.start()

    def watchers_alive(self) -> bool:
        """Return True if all started watchers are still alive."""
        if not self._running:
            return False
        return all(w.is_alive() for w in self._watchers.values())

    def recover_interrupted(self) -> int:
        """Recover any DB records left in 'processing' state after an abrupt crash."""
        repository = FileRepository(self._config.database.path)
        try:
            return repository.recover_stale_processing()
        finally:
            repository.close()

    def sort_once(
        self,
        profile_id: Optional[str] = None,
        dry_run: bool = False,
    ) -> List[ProcessingResult]:
        """
        Synchronously scan and sort (or dry-run preview) existing files
        for one profile or all active profiles.
        """
        if profile_id:
            profile = self._config.get_profile(profile_id)
            if profile is None:
                raise ValueError(f"Unknown profile ID: '{profile_id}'")
            profiles = [profile]
        else:
            profiles = self._config.get_active_profiles()

        batch_id = None if dry_run else uuid.uuid4().hex[:12]
        results: List[ProcessingResult] = []
        repository = FileRepository(self._config.database.path)
        try:
            for profile in profiles:
                files = scan_directory(
                    source_dir=profile.source_dir,
                    recursive=profile.recursive,
                    destination_dir=profile.destination_dir,
                    ignore_patterns=profile.ignore_patterns,
                )
                pipeline = ProcessingPipeline(
                    classifier=FileClassifier(
                        categories=self._config.get_effective_categories(profile),
                        filename_rules=profile.filename_rules,
                    ),
                    organizer=FileOrganizer(
                        destination_root=profile.destination_dir,
                        folder_template=profile.folder_template,
                        date_source=profile.date_source,
                    ),
                    repository=repository,
                    stable_wait_seconds=0.0 if dry_run else profile.stable_wait_seconds,
                    duplicate_policy=profile.duplicate_policy,
                    profile_id=profile.id,
                )
                for fpath in files:
                    res = pipeline.process(str(fpath), dry_run=dry_run, batch_id=batch_id)
                    results.append(res)
                    self._emit_result(res)
        finally:
            repository.close()

        return results

    def undo_batch(self, batch_id: str) -> List[str]:
        """Undo every completed file move belonging to a batch_id."""
        repository = FileRepository(self._config.database.path)
        try:
            records = repository.get_records_by_batch(batch_id)
        finally:
            repository.close()

        restored: List[str] = []
        for rec in records:
            if rec.status == "completed" and rec.new_path:
                try:
                    restored.append(self.undo_record(rec.id))
                except Exception as exc:
                    logger.error(f"Failed to undo record #{rec.id} in batch {batch_id}: {exc}")
        return restored

    def retry_failed(self, record_id: int) -> ProcessingResult:
        """Retry processing a previously failed record if its original file still exists."""
        repository = FileRepository(self._config.database.path)
        try:
            record = repository.get_record_by_id(record_id)
            if record is None:
                raise ValueError(f"Record #{record_id} not found.")
            if record.status != "failed":
                raise ValueError(f"Record #{record_id} is not failed (status='{record.status}').")

            profile = self._config.get_profile(record.profile_id)
            if profile is None:
                profiles = self._config.get_profiles()
                profile = profiles[0]

            pipeline = ProcessingPipeline(
                classifier=FileClassifier(
                    categories=self._config.get_effective_categories(profile),
                    filename_rules=profile.filename_rules,
                ),
                organizer=FileOrganizer(
                    destination_root=profile.destination_dir,
                    folder_template=profile.folder_template,
                    date_source=profile.date_source,
                ),
                repository=repository,
                stable_wait_seconds=0.0,
                duplicate_policy=profile.duplicate_policy,
                profile_id=profile.id,
            )
            res = pipeline.process(record.original_path, dry_run=False)
            self._emit_result(res)
            return res
        finally:
            repository.close()

    def get_recent_batches(self, limit: int = 20) -> List[Dict[str, object]]:
        repository = FileRepository(self._config.database.path)
        try:
            return repository.get_recent_batches(limit=limit)
        finally:
            repository.close()

    def undo_record(self, record_id: int) -> str:
        """
        Undo a completed sort by moving the file back to its original path
        and marking the database record as 'undone'.
        """
        repository = FileRepository(self._config.database.path)
        try:
            record = repository.get_record_by_id(record_id)
            if record is None:
                raise ValueError(f"Record #{record_id} not found.")
            if record.status != "completed" or not record.new_path:
                raise ValueError(
                    f"Record #{record_id} cannot be undone (status='{record.status}')."
                )

            profile = self._config.get_profile(record.profile_id)
            dest_root = (
                profile.destination_dir
                if profile
                else self._config.organize.destination_dir
            )
            organizer = FileOrganizer(destination_root=dest_root)
            restored_path = organizer.undo_move(record.new_path, record.original_path)
            repository.mark_undone(record_id)
            return restored_path
        finally:
            repository.close()

    def get_history(
        self,
        limit: int = 50,
        status: Optional[str] = None,
        profile_id: Optional[str] = None,
    ) -> List[FileRecord]:
        repository = FileRepository(self._config.database.path)
        try:
            return repository.get_recent_records(
                limit=limit, status=status, profile_id=profile_id
            )
        finally:
            repository.close()

    def get_stats(self, profile_id: Optional[str] = None) -> Dict[str, object]:
        repository = FileRepository(self._config.database.path)
        try:
            return repository.get_stats(profile_id=profile_id)
        finally:
            repository.close()

    def get_status(self) -> Dict[str, object]:
        return {
            "running": self._running,
            "paused": self.is_paused,
            "profiles": [
                {
                    "id": p.id,
                    "name": p.name,
                    "enabled": p.enabled,
                    "source_dir": p.source_dir,
                    "destination_dir": p.destination_dir,
                    "watching": p.id in self._watchers and self._watchers[p.id].is_alive(),
                }
                for p in self._config.get_profiles()
            ],
            "workers": self._manager.get_status() if self._manager else {},
        }
