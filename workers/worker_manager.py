"""
SortIt - Worker Manager
Manages a bounded queue and a thread pool of pipeline workers.
Implements graceful shutdown via sentinel values.
"""

import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional, Dict, Set

from core.pipeline import ProcessingPipeline
from core.classifier import FileClassifier
from core.organizer import FileOrganizer
from database.repository import FileRepository
from config.config_loader import AppConfig
from utils.logger import get_logger

logger = get_logger("worker_manager")

_SENTINEL = None  # Sentinel value to signal worker shutdown


class WorkerManager:
    """
    Manages the task queue and worker thread pool.

    Architecture:
      - One bounded queue (backpressure on producers)
      - N worker threads, each with its own pipeline + repository instance
      - Graceful shutdown via sentinel injection
      - Active task tracking per worker (visible in logs)
    """

    def __init__(self, config: AppConfig):
        self._config       = config
        self._worker_count = config.workers.count
        self._queue: queue.Queue = queue.Queue(maxsize=config.workers.queue_max_size)
        self._executor: Optional[ThreadPoolExecutor] = None
        self._running = False
        self._futures = []
        # Track what each worker is currently doing
        self._active_tasks: Dict[int, Optional[str]] = {}
        self._tasks_lock = threading.Lock()
        # Prevent duplicate submissions of the same absolute file path
        self._pending_files: Set[str] = set()

    def start(self) -> None:
        """Start the worker thread pool."""
        if self._running:
            logger.warning("WorkerManager already running.")
            return

        self._running = True
        self._executor = ThreadPoolExecutor(
            max_workers=self._worker_count,
            thread_name_prefix="sortit-worker"
        )

        for i in range(self._worker_count):
            future = self._executor.submit(self._worker_loop, i)
            self._futures.append(future)

        logger.info(f"WorkerManager started with {self._worker_count} worker(s).")

    def submit(self, file_path: str) -> None:
        """
        Submit a file path for processing.
        Blocks if the queue is full (backpressure).
        """
        if not self._running:
            logger.warning(f"[SUBMIT IGNORED] Manager is not running: '{file_path}'")
            return

        normalized_path = str(Path(file_path).resolve(strict=False))
        with self._tasks_lock:
            if normalized_path in self._pending_files:
                logger.debug(f"Duplicate submission ignored: '{normalized_path}'")
                return
            self._pending_files.add(normalized_path)

        self._queue.put(normalized_path)
        logger.debug(f"Queued: '{normalized_path}' (queue size ~{self._queue.qsize()})")

    def get_status(self) -> dict:
        """Return a snapshot of what every worker is currently doing."""
        with self._tasks_lock:
            return {
                "queue_size": self._queue.qsize(),
                "workers": {
                    f"worker-{wid}": task or "idle"
                    for wid, task in self._active_tasks.items()
                }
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

        # Inject one sentinel per worker to unblock blocking queue.get()
        for _ in range(self._worker_count):
            self._queue.put(_SENTINEL)

        if self._executor:
            self._executor.shutdown(wait=True)

        logger.info("All workers stopped.")

    def _worker_loop(self, worker_id: int) -> None:
        """
        Main loop for a single worker thread.
        Creates its own repository and pipeline instances (thread safety).
        Tracks and logs the active file for visibility.
        """
        logger.info(f"[WORKER-{worker_id}] Started.")

        with self._tasks_lock:
            self._active_tasks[worker_id] = None

        repository = FileRepository(self._config.database.path)
        classifier = FileClassifier(self._config.categories)
        organizer  = FileOrganizer(self._config.organize.destination_dir)
        pipeline   = ProcessingPipeline(
            classifier=classifier,
            organizer=organizer,
            repository=repository,
            stable_wait_seconds=self._config.watcher.stable_wait_seconds,
        )

        while True:
            try:
                file_path = self._queue.get(timeout=1.0)
            except queue.Empty:
                if not self._running:
                    break
                continue

            if file_path is _SENTINEL:
                logger.info(f"[WORKER-{worker_id}] Received shutdown signal.")
                break

            file_name = file_path.split("\\")[-1].split("/")[-1]

            # Mark as active
            with self._tasks_lock:
                self._active_tasks[worker_id] = file_name
            logger.info(f"[WORKER-{worker_id}] ▶ Processing: '{file_name}' (queue remaining: {self._queue.qsize()})")

            try:
                pipeline.process(file_path)
            except Exception as exc:
                logger.error(f"[WORKER-{worker_id}] Unhandled error processing '{file_name}': {exc}", exc_info=True)
            finally:
                with self._tasks_lock:
                    self._pending_files.discard(file_path)
                    self._active_tasks[worker_id] = None
                self._queue.task_done()
                logger.info(f"[WORKER-{worker_id}] ✓ Done: '{file_name}' (queue remaining: {self._queue.qsize()})")

        repository.close()
        logger.info(f"[WORKER-{worker_id}] Stopped.")
