"""
SortIt - Main Entry Point
Boots the full automation service: logger → config → workers → watcher.
Handles graceful shutdown on SIGINT / SIGTERM.
"""

import signal
import sys
import time
import os

# Ensure project root is on the path regardless of working directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config.config_loader import load_config
from utils.logger import setup_logger, get_logger
from workers.worker_manager import WorkerManager
from watcher.file_watcher import FileWatcher


def main() -> None:
    # ── 1. Load configuration ──────────────────────────────────────────────
    config = load_config("config.yaml")

    # ── 2. Set up logging ──────────────────────────────────────────────────
    setup_logger(
        log_dir=config.logging.log_dir,
        log_file=config.logging.log_file,
        level=config.logging.level,
    )
    logger = get_logger("main")
    logger.info("=" * 60)
    logger.info("  SortIt Automation Service  –  Starting up")
    logger.info("=" * 60)
    logger.info(f"  Watch dir   : {config.watcher.source_dir}")
    logger.info(f"  Destination : {config.organize.destination_dir}")
    logger.info(f"  Database    : {config.database.path}")
    logger.info(f"  Workers     : {config.workers.count}")
    logger.info("=" * 60)

    # ── 3. Start worker manager ────────────────────────────────────────────
    manager = WorkerManager(config)
    manager.start()

    # ── 4. Start file watcher ──────────────────────────────────────────────
    watcher = FileWatcher(
        source_dir=config.watcher.source_dir,
        submit_callback=manager.submit,
    )
    watcher.start()

    # ── 5. Graceful shutdown handlers ──────────────────────────────────────
    shutdown_requested = [False]

    def _shutdown(signum, frame):
        if shutdown_requested[0]:
            return
        shutdown_requested[0] = True
        logger.info("Shutdown signal received. Stopping…")
        watcher.stop()
        manager.stop()
        logger.info("SortIt stopped cleanly. Goodbye.")
        sys.exit(0)

    signal.signal(signal.SIGINT,  _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    # ── 6. Main keep-alive loop ────────────────────────────────────────────
    logger.info("SortIt is running. Press Ctrl+C to stop.")
    try:
        while not shutdown_requested[0]:
            if not watcher.is_alive():
                logger.error("FileWatcher died unexpectedly. Shutting down.")
                _shutdown(None, None)
            time.sleep(1)
    except KeyboardInterrupt:
        _shutdown(None, None)


if __name__ == "__main__":
    main()
