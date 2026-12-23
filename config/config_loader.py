"""
SortIt - Configuration Loader
Loads, validates, and persists configuration from config.yaml with sensible defaults.
Supports both legacy single-folder configs and multi-directory WatchProfile configs.
"""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

VALID_DATE_SOURCES = {"modified", "created", "now"}
VALID_DUPLICATE_POLICIES = {"skip", "rename", "overwrite"}

DEFAULT_CATEGORIES: Dict[str, List[str]] = {
    "documents": [
        ".pdf", ".doc", ".docx", ".txt", ".xls", ".xlsx",
        ".ppt", ".pptx", ".odt", ".ods", ".csv", ".rtf", ".md",
    ],
    "images": [
        ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg",
        ".webp", ".tiff", ".ico", ".raw", ".heic",
    ],
    "videos": [
        ".mp4", ".avi", ".mkv", ".mov", ".wmv", ".flv",
        ".webm", ".m4v", ".mpeg", ".mpg",
    ],
    "audio": [
        ".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a",
        ".wma", ".opus", ".aiff",
    ],
    "archives": [
        ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar",
        ".xz", ".tar.gz", ".tar.bz2", ".tgz",
    ],
    "code": [
        ".py", ".js", ".ts", ".html", ".css", ".java",
        ".cpp", ".c", ".h", ".go", ".rs", ".rb", ".php",
        ".sh", ".bat", ".ps1", ".sql", ".json", ".yaml", ".yml", ".xml",
    ],
    "installers": [
        ".exe", ".msi", ".msix", ".appx", ".dmg", ".pkg", ".deb", ".rpm",
    ],
}


def normalize_path(path: str) -> str:
    """Expand ~ and convert a path to an absolute normalized form."""
    return str(Path(path).expanduser().resolve(strict=False))


def _normalize_extensions(extensions: List[str]) -> List[str]:
    """Ensure extensions are lowercase and start with a leading dot."""
    normalized: List[str] = []
    for ext in extensions:
        cleaned = str(ext).strip().lower()
        if not cleaned:
            continue
        if not cleaned.startswith("."):
            cleaned = f".{cleaned}"
        if cleaned not in normalized:
            normalized.append(cleaned)
    return normalized


def _normalize_categories(raw_categories: Dict[str, Any]) -> Dict[str, List[str]]:
    """Normalize a dynamic category → extensions mapping."""
    result: Dict[str, List[str]] = {}
    for cat_name, exts in raw_categories.items():
        key = str(cat_name).strip().lower()
        if not key or not isinstance(exts, list):
            continue
        result[key] = _normalize_extensions(exts)
    return result


def _validate_choice(value: str, valid: set[str], default: str) -> str:
    cleaned = str(value).strip().lower()
    return cleaned if cleaned in valid else default


@dataclass
class DatabaseConfig:
    path: str = field(default_factory=lambda: str(Path.home() / ".sortit" / "sortit.db"))


@dataclass
class WatcherConfig:
    source_dir: str = field(default_factory=lambda: str(Path.home() / "Downloads"))
    stable_wait_seconds: float = 2.0
    recursive: bool = False


@dataclass
class WorkerConfig:
    count: int = field(default_factory=lambda: max(1, min(4, os.cpu_count() or 2)))
    queue_max_size: int = 1000


@dataclass
class OrganizeConfig:
    destination_dir: str = field(default_factory=lambda: str(Path.home() / "SortIt"))
    folder_template: str = "{year}/{month}/{category}"
    date_source: str = "modified"       # modified | created | now
    duplicate_policy: str = "skip"      # skip | rename | overwrite


@dataclass
class LoggingConfig:
    log_dir: str = "logs"
    log_file: str = "sortit.log"
    level: str = "INFO"


@dataclass
class FilenameRule:
    """Custom rule matching filenames via glob (e.g. 'invoice*') or 'regex:...'."""
    name: str
    pattern: str
    category: str
    case_sensitive: bool = False


@dataclass
class WatchProfile:
    """Per-directory sorting configuration."""
    id: str = "default"
    name: str = "Default"
    enabled: bool = True
    source_dir: str = field(default_factory=lambda: str(Path.home() / "Downloads"))
    destination_dir: str = field(default_factory=lambda: str(Path.home() / "SortIt"))
    folder_template: str = "{year}/{month}/{category}"
    date_source: str = "modified"       # modified | created | now
    duplicate_policy: str = "skip"      # skip | rename | overwrite
    recursive: bool = False
    stable_wait_seconds: float = 2.0
    ignore_patterns: List[str] = field(default_factory=list)
    categories: Optional[Dict[str, List[str]]] = None
    filename_rules: List[FilenameRule] = field(default_factory=list)


@dataclass
class AppConfig:
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    watcher: WatcherConfig = field(default_factory=WatcherConfig)
    workers: WorkerConfig = field(default_factory=WorkerConfig)
    organize: OrganizeConfig = field(default_factory=OrganizeConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    categories: Dict[str, List[str]] = field(
        default_factory=lambda: copy.deepcopy(DEFAULT_CATEGORIES)
    )
    profiles: List[WatchProfile] = field(default_factory=list)

    def get_profiles(self) -> List[WatchProfile]:
        """Return configured profiles, or synthesize one from legacy watcher/organize fields."""
        if self.profiles:
            return self.profiles
        return [
            WatchProfile(
                id="default",
                name="Default",
                enabled=True,
                source_dir=self.watcher.source_dir,
                destination_dir=self.organize.destination_dir,
                folder_template=self.organize.folder_template,
                date_source=self.organize.date_source,
                duplicate_policy=self.organize.duplicate_policy,
                recursive=self.watcher.recursive,
                stable_wait_seconds=self.watcher.stable_wait_seconds,
            )
        ]

    def get_active_profiles(self) -> List[WatchProfile]:
        """Return only enabled profiles."""
        return [p for p in self.get_profiles() if p.enabled]

    def get_profile(self, profile_id: str) -> Optional[WatchProfile]:
        """Find a profile by ID."""
        for p in self.get_profiles():
            if p.id == profile_id:
                return p
        return None

    def get_effective_categories(self, profile: Optional[WatchProfile] = None) -> Dict[str, List[str]]:
        """Return merged categories (global + optional per-profile overrides)."""
        merged = copy.deepcopy(self.categories)
        if profile and profile.categories:
            merged.update(copy.deepcopy(profile.categories))
        return merged


def _parse_filename_rules(raw_rules: Any) -> List[FilenameRule]:
    if not isinstance(raw_rules, list):
        return []
    rules: List[FilenameRule] = []
    for item in raw_rules:
        if not isinstance(item, dict):
            continue
        pattern = str(item.get("pattern", "")).strip()
        category = str(item.get("category", "")).strip()
        if not pattern or not category:
            continue
        rules.append(
            FilenameRule(
                name=str(item.get("name", pattern)),
                pattern=pattern,
                category=category,
                case_sensitive=bool(item.get("case_sensitive", False)),
            )
        )
    return rules


def _parse_profile(raw: Dict[str, Any], index: int, defaults: AppConfig) -> WatchProfile:
    pid = str(raw.get("id") or f"profile-{index + 1}").strip()
    name = str(raw.get("name") or pid.title()).strip()
    source_dir = normalize_path(raw["source_dir"]) if "source_dir" in raw else defaults.watcher.source_dir
    dest_dir = normalize_path(raw["destination_dir"]) if "destination_dir" in raw else defaults.organize.destination_dir
    folder_template = str(raw.get("folder_template") or defaults.organize.folder_template).strip()
    date_source = _validate_choice(
        raw.get("date_source", defaults.organize.date_source),
        VALID_DATE_SOURCES,
        defaults.organize.date_source,
    )
    duplicate_policy = _validate_choice(
        raw.get("duplicate_policy", defaults.organize.duplicate_policy),
        VALID_DUPLICATE_POLICIES,
        defaults.organize.duplicate_policy,
    )
    stable_wait = max(0.0, float(raw.get("stable_wait_seconds", defaults.watcher.stable_wait_seconds)))
    ignore_patterns = [str(p).strip() for p in raw.get("ignore_patterns", []) if str(p).strip()]
    custom_categories = (
        _normalize_categories(raw["categories"])
        if isinstance(raw.get("categories"), dict)
        else None
    )

    return WatchProfile(
        id=pid,
        name=name,
        enabled=bool(raw.get("enabled", True)),
        source_dir=source_dir,
        destination_dir=dest_dir,
        folder_template=folder_template,
        date_source=date_source,
        duplicate_policy=duplicate_policy,
        recursive=bool(raw.get("recursive", defaults.watcher.recursive)),
        stable_wait_seconds=stable_wait,
        ignore_patterns=ignore_patterns,
        categories=custom_categories,
        filename_rules=_parse_filename_rules(raw.get("filename_rules")),
    )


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

    if not isinstance(raw, dict):
        return config

    if isinstance(raw.get("database"), dict):
        db_raw = raw["database"]
        if "path" in db_raw:
            config.database.path = normalize_path(db_raw["path"])

    if isinstance(raw.get("watcher"), dict):
        w_raw = raw["watcher"]
        if "source_dir" in w_raw:
            config.watcher.source_dir = normalize_path(w_raw["source_dir"])
        if "stable_wait_seconds" in w_raw:
            config.watcher.stable_wait_seconds = max(0.0, float(w_raw["stable_wait_seconds"]))
        if "recursive" in w_raw:
            config.watcher.recursive = bool(w_raw["recursive"])

    if isinstance(raw.get("workers"), dict):
        wk_raw = raw["workers"]
        if "count" in wk_raw:
            config.workers.count = max(1, int(wk_raw["count"]))
        if "queue_max_size" in wk_raw:
            config.workers.queue_max_size = max(1, int(wk_raw["queue_max_size"]))

    if isinstance(raw.get("organize"), dict):
        org_raw = raw["organize"]
        if "destination_dir" in org_raw:
            config.organize.destination_dir = normalize_path(org_raw["destination_dir"])
        if "folder_template" in org_raw:
            config.organize.folder_template = str(org_raw["folder_template"]).strip()
        if "date_source" in org_raw:
            config.organize.date_source = _validate_choice(
                org_raw["date_source"], VALID_DATE_SOURCES, "modified"
            )
        if "duplicate_policy" in org_raw:
            config.organize.duplicate_policy = _validate_choice(
                org_raw["duplicate_policy"], VALID_DUPLICATE_POLICIES, "skip"
            )

    if isinstance(raw.get("logging"), dict):
        log_raw = raw["logging"]
        if "log_dir" in log_raw:
            config.logging.log_dir = normalize_path(log_raw["log_dir"])
        if "log_file" in log_raw:
            config.logging.log_file = str(log_raw["log_file"])
        if "level" in log_raw:
            config.logging.level = str(log_raw["level"]).upper()

    if isinstance(raw.get("categories"), dict):
        parsed_cats = _normalize_categories(raw["categories"])
        if parsed_cats:
            config.categories = parsed_cats

    if isinstance(raw.get("profiles"), list):
        config.profiles = [
            _parse_profile(item, idx, config)
            for idx, item in enumerate(raw["profiles"])
            if isinstance(item, dict)
        ]

    return config


def config_to_dict(config: AppConfig) -> Dict[str, Any]:
    """Serialize AppConfig into a plain dictionary suitable for YAML export."""
    data: Dict[str, Any] = {
        "database": {
            "path": config.database.path,
        },
        "watcher": {
            "source_dir": config.watcher.source_dir,
            "stable_wait_seconds": config.watcher.stable_wait_seconds,
            "recursive": config.watcher.recursive,
        },
        "workers": {
            "count": config.workers.count,
            "queue_max_size": config.workers.queue_max_size,
        },
        "organize": {
            "destination_dir": config.organize.destination_dir,
            "folder_template": config.organize.folder_template,
            "date_source": config.organize.date_source,
            "duplicate_policy": config.organize.duplicate_policy,
        },
        "logging": {
            "log_dir": config.logging.log_dir,
            "log_file": config.logging.log_file,
            "level": config.logging.level,
        },
        "categories": config.categories,
    }

    if config.profiles:
        serialized_profiles = []
        for p in config.profiles:
            p_dict: Dict[str, Any] = {
                "id": p.id,
                "name": p.name,
                "enabled": p.enabled,
                "source_dir": p.source_dir,
                "destination_dir": p.destination_dir,
                "folder_template": p.folder_template,
                "date_source": p.date_source,
                "duplicate_policy": p.duplicate_policy,
                "recursive": p.recursive,
                "stable_wait_seconds": p.stable_wait_seconds,
            }
            if p.ignore_patterns:
                p_dict["ignore_patterns"] = p.ignore_patterns
            if p.categories is not None:
                p_dict["categories"] = p.categories
            if p.filename_rules:
                p_dict["filename_rules"] = [
                    {
                        "name": r.name,
                        "pattern": r.pattern,
                        "category": r.category,
                        "case_sensitive": r.case_sensitive,
                    }
                    for r in p.filename_rules
                ]
            serialized_profiles.append(p_dict)
        data["profiles"] = serialized_profiles

    return data


def save_config(config: AppConfig, config_path: str = "config.yaml") -> None:
    """Atomically write AppConfig to a YAML file."""
    target = Path(config_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(target.suffix + ".tmp")

    with open(tmp_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(config_to_dict(config), f, sort_keys=False, allow_unicode=True)

    os.replace(tmp_path, target)
