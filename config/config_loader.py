"""
SortIt - Configuration Loader
Loads and validates configuration from config.yaml with sensible defaults.
"""

import os
import yaml
from pathlib import Path
from dataclasses import dataclass, field
from typing import Dict, List


def normalize_path(path: str) -> str:
    """Expand ~ and convert a path to an absolute normalized form."""
    return str(Path(path).expanduser().resolve(strict=False))


@dataclass
class DatabaseConfig:
    path: str = str(Path.home() / ".sortit" / "sortit.db")


@dataclass
class WatcherConfig:
    source_dir: str = str(Path.home() / "Downloads")
    stable_wait_seconds: float = 2.0
    recursive: bool = False


@dataclass
class WorkerConfig:
    count: int = field(default_factory=lambda: min(4, os.cpu_count() or 2))
    queue_max_size: int = 1000


@dataclass
class OrganizeConfig:
    destination_dir: str = str(Path.home() / "SortIt")


@dataclass
class LoggingConfig:
    log_dir: str = "logs"
    log_file: str = "sortit.log"
    level: str = "INFO"


@dataclass
class CategoryConfig:
    documents: List[str] = field(default_factory=lambda: [
        ".pdf", ".doc", ".docx", ".txt", ".xls", ".xlsx",
        ".ppt", ".pptx", ".odt", ".ods", ".csv", ".rtf"
    ])
    images: List[str] = field(default_factory=lambda: [
        ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg",
        ".webp", ".tiff", ".ico", ".raw", ".heic"
    ])
    videos: List[str] = field(default_factory=lambda: [
        ".mp4", ".avi", ".mkv", ".mov", ".wmv", ".flv",
        ".webm", ".m4v", ".mpeg", ".mpg"
    ])
    audio: List[str] = field(default_factory=lambda: [
        ".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a",
        ".wma", ".opus", ".aiff"
    ])
    archives: List[str] = field(default_factory=lambda: [
        ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar",
        ".xz", ".tar.gz", ".tar.bz2"
    ])
    code: List[str] = field(default_factory=lambda: [
        ".py", ".js", ".ts", ".html", ".css", ".java",
        ".cpp", ".c", ".h", ".go", ".rs", ".rb", ".php",
        ".sh", ".bat", ".ps1", ".sql", ".json", ".yaml", ".yml", ".xml"
    ])


@dataclass
class AppConfig:
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    watcher: WatcherConfig = field(default_factory=WatcherConfig)
    workers: WorkerConfig = field(default_factory=WorkerConfig)
    organize: OrganizeConfig = field(default_factory=OrganizeConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    categories: CategoryConfig = field(default_factory=CategoryConfig)


def load_config(config_path: str = "config.yaml") -> AppConfig:
    """
    Load configuration from a YAML file.
    Falls back to defaults if the file doesn't exist or a key is missing.
    """
    config = AppConfig()

    if not os.path.exists(config_path):
        return config

    with open(config_path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    if "database" in raw:
        db_raw = raw["database"]
        if "path" in db_raw:
            config.database.path = normalize_path(db_raw["path"])

    if "watcher" in raw:
        w_raw = raw["watcher"]
        if "source_dir" in w_raw:
            config.watcher.source_dir = normalize_path(w_raw["source_dir"])
        if "stable_wait_seconds" in w_raw:
            config.watcher.stable_wait_seconds = float(w_raw["stable_wait_seconds"])
        if "recursive" in w_raw:
            config.watcher.recursive = bool(w_raw["recursive"])

    if "workers" in raw:
        wk_raw = raw["workers"]
        if "count" in wk_raw:
            config.workers.count = int(wk_raw["count"])
        if "queue_max_size" in wk_raw:
            config.workers.queue_max_size = int(wk_raw["queue_max_size"])

    if "organize" in raw:
        org_raw = raw["organize"]
        if "destination_dir" in org_raw:
            config.organize.destination_dir = normalize_path(org_raw["destination_dir"])

    if "logging" in raw:
        log_raw = raw["logging"]
        if "log_dir" in log_raw:
            config.logging.log_dir = normalize_path(log_raw["log_dir"])
        if "log_file" in log_raw:
            config.logging.log_file = log_raw["log_file"]
        if "level" in log_raw:
            config.logging.level = log_raw["level"]

    if "categories" in raw:
        cat_raw = raw["categories"]
        cat = config.categories
        for field_name in ["documents", "images", "videos", "audio", "archives", "code"]:
            if field_name in cat_raw:
                setattr(cat, field_name, cat_raw[field_name])

    return config
