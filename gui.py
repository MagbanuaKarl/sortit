"""
SortIt - Windows Desktop Application Entry Point (PySide6)
Enforces single-instance locking, stores user config/DB in %LOCALAPPDATA%/SortIt
(unless --config or --portable is supplied), and launches the system-tray GUI.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication, QMessageBox

from config.config_loader import load_config
from core.service import SortItService
from ui.main_window import MainWindow
from ui.styles import DARK_STYLESHEET, create_app_icon
from utils.app_paths import (
    ensure_user_config,
    get_default_db_path,
    get_default_log_dir,
)
from utils.logger import setup_logger
from utils.platform_win import SingleInstanceLock


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SortIt Desktop Application")
    parser.add_argument(
        "--config",
        help="Path to a custom config.yaml file.",
    )
    parser.add_argument(
        "--portable",
        action="store_true",
        help="Use config.yaml in the current directory instead of AppData.",
    )
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="Start minimized in the Windows system tray.",
    )
    parser.add_argument(
        "--no-autostart-watch",
        action="store_true",
        help="Open the UI without automatically starting background watching.",
    )
    return parser.parse_args()


def _resolve_config_path(args: argparse.Namespace) -> Path:
    if args.config:
        return Path(args.config).expanduser().resolve(strict=False)
    if args.portable:
        return Path("config.yaml").resolve(strict=False)
    return ensure_user_config()


def main() -> int:
    args = parse_args()
    app = QApplication(sys.argv)
    app.setApplicationName("SortIt")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(create_app_icon(64))
    app.setStyleSheet(DARK_STYLESHEET)

    lock = SingleInstanceLock()
    if not lock.acquire():
        QMessageBox.information(
            None,
            "SortIt Already Running",
            "SortIt is already running in the background. Check your Windows system tray.",
        )
        return 0

    try:
        config_path = _resolve_config_path(args)
        config = load_config(str(config_path))

        # When running in AppData mode, ensure DB & logs default to AppData if relative
        if not args.portable and not args.config:
            if not Path(config.logging.log_dir).is_absolute():
                config.logging.log_dir = str(get_default_log_dir())
            if config.database.path == str(Path.home() / ".sortit" / "sortit.db"):
                config.database.path = str(get_default_db_path())

        setup_logger(
            log_dir=config.logging.log_dir,
            log_file=config.logging.log_file,
            level=config.logging.level,
        )

        service = SortItService(config, config_path=str(config_path))
        window = MainWindow(service, config_path=str(config_path))

        if not args.no_autostart_watch and config.get_active_profiles():
            service.start()
            window._refresh_dashboard()

        if not args.minimized:
            window.show()

        return app.exec()
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
