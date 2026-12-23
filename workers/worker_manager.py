"""
SortIt - Worker Manager
Manages a bounded queue and a thread pool of pipeline workers.
Supports multiple WatchProfiles, pause/resume, event callbacks, and graceful shutdown.
"""

from __future__ import annotations

import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, Optional, Set, Tuple

from config.config_loader import AppConfig, WatchProfile
from core.classifier import FileClassifier
from core.organizer import FileOrganizer
from core.pipeline import ProcessingPipeline, ProcessingResult
from database.repository import FileRepository
from utils.logger import get_logger

logger = get_logger("worker_manager")

_SENTINEL = None  # Sentinel value to signal worker shutdown


class WorkerManager:
    """
    Manages the task queue and worker thread pool.

    Architecture:
      - One bounded queue (backpressure on producers)
      - N worker threads, each with its own repository and per-profile pipelines
      - Graceful shutdown via sentinel injection
      - Pause/resume support and result event callbacks for GUI/CLI listeners
    """

    def __init__(
        self,
        config: AppConfig,
        on_result: Optional[Callable[[ProcessingResult], None]] = None,
    ):
        self._config = config
        self._worker_count = max(1, config.workers.count)
        self._queue: queue.Queue = queue.Queue(maxsize=config.workers.queue_max_size)
        self._executor: Optional[ThreadPoolExecutor] = None
        self._running = False
        self._paused = False
        self._futures = []
        self._on_result = on_result

        # Track what each worker is currently doing
        self._active_tasks: Dict[int, Optional[str]] = {}
        self._tasks_lock = threading.Lock()
        # Prevent duplicate submissions of the same (profile_id, normalized_path)
        self._pending_files: Set[Tuple[str, str]] = set()

        # Index profiles by ID for quick lookup in worker threads
        self._profiles: Dict[str, WatchProfile] = {
            p.id: p for p in config.get_profiles()
        }

    def start(self) -> None:
        """Start the worker thread pool."""
        if self._running:
            logger.warning("WorkerManager already running.")
            return

        self._running = True
        self._paused = False
        self._executor = ThreadPoolExecutor(
            max_workers=self._worker_count,
            thread_name_prefix="sortit-worker",
        )

        for i in range(self._worker_count):
            future = self._executor.submit(self._worker_loop, i)
            self._futures.append(future)

        logger.info(f"WorkerManager started with {self._worker_count} worker(s).")

    def pause(self) -> None:
        """Pause accepting new submissions (in-flight items finish cleanly)."""
        self._paused = True
        logger.info("WorkerManager paused.")

    def resume(self) -> None:
        """Resume accepting submissions."""
        self._paused = False
        logger.info("WorkerManager resumed.")

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def is_running(self) -> bool:
        return self._running

    def submit(self, file_path: str, profile_id: str = "default") -> None:
        """
        Submit a file path for processing under a profile.
        Blocks if the queue is full (backpressure).
        """
        if not self._running:
            logger.warning(f"[SUBMIT IGNORED] Manager is not running: '{file_path}'")
            return

        if self._paused:
            logger.debug(f"[SUBMIT IGNORED] Manager is paused: '{file_path}'")
            return

        normalized_path = str(Path(file_path).resolve(strict=False))
        key = (profile_id, normalized_path)

        with self._tasks_lock:
            if key in self._pending_files:
                logger.debug(f"Duplicate submission ignored: '{normalized_path}'")
                return
            self._pending_files.add(key)

        self._queue.put(key)
        logger.debug(f"Queued ({profile_id}): '{normalized_path}' (queue size ~{self._queue.qsize()})")

    def get_status(self) -> dict:
        """Return a snapshot of what every worker is currently doing."""
        with self._tasks_lock:
            return {
                "running": self._running,
                "paused": self._paused,
                "queue_size": self._queue.qsize(),
                "workers": {
                    f"worker-{wid}": task or "idle"
                    for wid, task in self._active_tasks.items()
                },
            }

    def stop(self) -> None:
        """
        Gracefully stop all workers.
        Sends one sentinel per worker, then waits for completion.
        """
        if not self._running:
            return

        logger.info("Shutting down WorkerManager…")
        self._running = False

        for _ in range(self._worker_count):
            self._queue.put(_SENTINEL)

        if self._executor:
            self._executor.shutdown(wait=True)
            self._executor = None

        self._futures.clear()
        logger.info("All workers stopped.")

    def _build_pipeline(
        self,
        profile_id: str,
        repository: FileRepository,
    ) -> ProcessingPipeline:
        """Create a ProcessingPipeline configured for the given profile."""
        profile = self._profiles.get(profile_id)
        if profile is None:
            # Fallback to first configured profile
            profile = next(iter(self._profiles.values()))

        categories = self._config.get_effective_categories(profile)
        classifier = FileClassifier(
            categories=categories,
            filename_rules=profile.filename_rules,
        )
        organizer = FileOrganizer(
            destination_root=profile.destination_dir,
            folder_template=profile.folder_template,
            date_source=profile.date_source,
        )
        return ProcessingPipeline(
            classifier=classifier,
            organizer=organizer,
            repository=repository,
            stable_wait_seconds=profile.stable_wait_seconds,
            duplicate_policy=profile.duplicate_policy,
            profile_id=profile.id,
        )

    def _worker_loop(self, worker_id: int) -> None:
        """
        Main loop for a single worker thread.
        Creates its own repository and per-profile pipeline instances (thread safety).
        """
        logger.info(f"[WORKER-{worker_id}] Started.")

        with self._tasks_lock:
            self._active_tasks[worker_id] = None

        repository = FileRepository(self._config.database.path)
        pipelines: Dict[str, ProcessingPipeline] = {}

        try:
            while True:
                try:
                    item = self._queue.get(timeout=1.0)
                except queue.Empty:
                    if not self._running:
                        break
                    continue

                if item is _SENTINEL:
                    logger.info(f"[WORKER-{worker_id}] Received shutdown signal.")
                    self._queue.task_done()
                    break

                profile_id, file_path = item
                file_name = Path(file_path).name

                with self._tasks_lock:
                    self._active_tasks[worker_id] = file_name
                logger.info(
                    f"[WORKER-{worker_id}] ▶ Processing ({profile_id}): '{file_name}' "
                    f"(queue remaining: {self._queue.qsize()})"
                )

                try:
                    if profile_id not in pipelines:
                        pipelines[profile_id] = self._build_pipeline(profile_id, repository)
                    result = pipelines[profile_id].process(file_path)
                    if self._on_result is not None:
                        try:
                            self._on_result(result)
                        except Exception as cb_exc:
                            logger.error(f"[WORKER-{worker_id}] Result callback error: {cb_exc}")
                except Exception as exc:
                    logger.error(
                        f"[WORKER-{worker_id}] Unhandled error processing '{file_name}': {exc}",
                        exc_info=True,
                    )
                finally:
                    with self._tasks_lock:
                        self._pending_files.discard(item)
                        self._active_tasks[worker_id] = None
                    self._queue.task_done()
                    logger.info(
                        f"[WORKER-{worker_id}] ✓ Done: '{file_name}' "
                        f"(queue remaining: {self._queue.qsize()})"
                    )
        finally:
            repository.close()
            logger.info(f"[WORKER-{worker_id}] Stopped.")
