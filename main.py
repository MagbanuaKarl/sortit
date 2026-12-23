"""
SortIt - Main CLI Entry Point
Boots the SortItService for real-time watching, one-shot sorting,
dry-run previews, history inspection, or undoing previous moves.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time

# Ensure project root is on the path regardless of working directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config.config_loader import load_config, normalize_path
from core.service import SortItService
from utils.logger import get_logger, setup_logger


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="SortIt - monitor and organize files into a destination directory."
    )
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="Path to the YAML configuration file.",
    )
    parser.add_argument(
        "--source-dir",
        help="Override the watched source directory.",
    )
    parser.add_argument(
        "--destination-dir",
        help="Override the destination root directory.",
    )
    parser.add_argument(
        "--profile",
        help="Target a specific profile ID (for --once, --dry-run, or --history).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Sort existing files once and exit (no background watcher).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview where files would be moved without modifying disk or DB.",
    )
    parser.add_argument(
        "--undo",
        type=int,
        metavar="RECORD_ID",
        help="Undo a previously completed file move by its database record ID.",
    )
    parser.add_argument(
        "--history",
        type=int,
        nargs="?",
        const=20,
        metavar="LIMIT",
        help="Show the most recent sorted file records (default: 20).",
    )
    return parser.parse_args()


def _apply_cli_overrides(config, args: argparse.Namespace) -> None:
    if args.source_dir:
        norm_src = normalize_path(args.source_dir)
        config.watcher.source_dir = norm_src
        if config.profiles:
            target = config.get_profile(args.profile) if args.profile else config.profiles[0]
            if target:
                target.source_dir = norm_src
    if args.destination_dir:
        norm_dst = normalize_path(args.destination_dir)
        config.organize.destination_dir = norm_dst
        if config.profiles:
            target = config.get_profile(args.profile) if args.profile else config.profiles[0]
            if target:
                target.destination_dir = norm_dst


def main() -> None:
    args = parse_args()

    # ── 1. Load configuration ──────────────────────────────────────────────
    config = load_config(args.config)
    _apply_cli_overrides(config, args)

    # ── 2. Set up logging ──────────────────────────────────────────────────
    setup_logger(
        log_dir=config.logging.log_dir,
        log_file=config.logging.log_file,
        level=config.logging.level,
    )
    logger = get_logger("main")
    service = SortItService(config, config_path=args.config)

    # ── One-off utility commands ───────────────────────────────────────────
    if args.history is not None:
        records = service.get_history(limit=args.history, profile_id=args.profile)
        if not records:
            print("No records found.")
            return
        for rec in records:
            print(
                f"#{rec.id:<4} [{rec.status:<10}] ({rec.profile_id}) "
                f"{rec.category:<12} {rec.original_path} -> {rec.new_path or '-'}"
            )
        return

    if args.undo is not None:
        restored = service.undo_record(args.undo)
        print(f"Undid record #{args.undo}: restored to '{restored}'")
        return

    if args.dry_run or args.once:
        results = service.sort_once(profile_id=args.profile, dry_run=args.dry_run)
        mode = "DRY-RUN" if args.dry_run else "SORT-ONCE"
        print(f"[{mode}] Processed {len(results)} file(s).")
        for r in results:
            arrow = f" -> {r.destination_path}" if r.destination_path else ""
            reason = f" ({r.reason})" if r.reason else ""
            print(f"  [{r.status:<9}] {r.source_path}{arrow}{reason}")
        return

    # ── Real-time background service ───────────────────────────────────────
    logger.info("=" * 60)
    logger.info("  SortIt Automation Service  –  Starting up")
    logger.info("=" * 60)
    for profile in config.get_active_profiles():
        logger.info(f"  Profile     : {profile.name} ({profile.id})")
        logger.info(f"    Source    : {profile.source_dir}")
        logger.info(f"    Dest      : {profile.destination_dir}")
        logger.info(f"    Template  : {profile.folder_template}")
    logger.info(f"  Database    : {config.database.path}")
    logger.info(f"  Workers     : {config.workers.count}")
    logger.info("=" * 60)

    service.start()

    shutdown_requested = [False]

    def _shutdown(signum, frame):
        if shutdown_requested[0]:
            return
        shutdown_requested[0] = True
        logger.info("Shutdown signal received. Stopping…")
        service.stop()
        logger.info("SortIt stopped cleanly. Goodbye.")
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    logger.info("SortIt is running. Press Ctrl+C to stop.")
    try:
        while not shutdown_requested[0]:
            if not service.watchers_alive():
                logger.error("A FileWatcher died unexpectedly. Shutting down.")
                _shutdown(None, None)
            time.sleep(1)
    except KeyboardInterrupt:
        _shutdown(None, None)


if __name__ == "__main__":
    main()
