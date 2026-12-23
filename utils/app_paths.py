r"""
SortIt - Application Data Paths
Resolves user-writable config, database, and log paths under %LOCALAPPDATA%\SortIt
(via platformdirs) so upgrades never overwrite user settings.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Optional

from platformdirs import user_data_dir

APP_NAME = "SortIt"


def get_app_data_dir() -> Path:
    """Return the per-user application data directory, creating it if needed."""
    path = Path(user_data_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_default_config_path() -> Path:
    return get_app_data_dir() / "config.yaml"


def get_default_db_path() -> Path:
    return get_app_data_dir() / "sortit.db"


def get_default_log_dir() -> Path:
    log_dir = get_app_data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir


def get_resource_path(relative_path: str) -> Path:
    """Resolve bundled resource paths cleanly in both dev mode and PyInstaller builds."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / relative_path


def ensure_user_config(template_path: Optional[Path] = None) -> Path:
    """
    Ensure %LOCALAPPDATA%/SortIt/config.yaml exists.
    On first run, copies the bundled template config if present.
    Never overwrites an existing user configuration.
    """
    user_cfg = get_default_config_path()
    if user_cfg.exists():
        return user_cfg

    source = template_path or get_resource_path("config.yaml")
    if source.exists():
        shutil.copy2(source, user_cfg)
    return user_cfg
