"""
SortIt - Logging Setup
Configures structured file + console logging for the entire application.
"""

import logging
import os
from logging.handlers import RotatingFileHandler


def setup_logger(log_dir: str = "logs", log_file: str = "sortit.log", level: str = "INFO") -> logging.Logger:
    """
    Set up and return the root SortIt logger.
    Writes to both console and a rotating log file.
    """
    os.makedirs(log_dir, exist_ok=True)

    log_path = os.path.join(log_dir, log_file)
    numeric_level = getattr(logging, level.upper(), logging.INFO)

    logger = logging.getLogger("sortit")
    logger.setLevel(numeric_level)

    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)

    # Rotating file handler (10 MB max, keep 5 backups)
    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8"
    )
    file_handler.setLevel(numeric_level)
    file_handler.setFormatter(formatter)

    logger.addHandler(console_handler)
    logger.addHandler(file_handler)

    return logger


def get_logger(name: str) -> logging.Logger:
    """Get a child logger under the 'sortit' namespace."""
    return logging.getLogger(f"sortit.{name}")
