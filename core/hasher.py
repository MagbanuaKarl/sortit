"""
SortIt - File Hasher
Computes SHA-256 hashes via streaming to keep memory usage low on large files.
"""

import hashlib
from pathlib import Path

from utils.logger import get_logger

logger = get_logger("hasher")

CHUNK_SIZE = 65536  # 64 KB chunks


def compute_sha256(file_path: str) -> str:
    """
    Stream-read a file and return its SHA-256 hex digest.
    Uses chunked reads to handle large files efficiently.

    Raises:
        FileNotFoundError: if the file does not exist.
        PermissionError: if the file cannot be read.
        OSError: for other IO-related failures.
    """
    path = Path(file_path)

    if not path.exists():
        raise FileNotFoundError(f"Cannot hash missing file: {file_path}")

    hasher = hashlib.sha256()

    with open(path, "rb") as f:
        while chunk := f.read(CHUNK_SIZE):
            hasher.update(chunk)

    digest = hasher.hexdigest()
    logger.debug(f"Hashed '{path.name}' → {digest[:12]}…")
    return digest
