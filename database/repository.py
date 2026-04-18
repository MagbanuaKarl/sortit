"""
SortIt - Database Repository
Manages all SQLite interactions. Each worker creates its own instance
to avoid shared-connection threading issues.
"""

import sqlite3
import os
from datetime import datetime
from typing import Optional
from dataclasses import dataclass

from utils.logger import get_logger

logger = get_logger("repository")


@dataclass
class FileRecord:
    id: Optional[int]
    hash: str
    original_path: str
    new_path: Optional[str]
    category: str
    status: str  # processing | completed | failed
    failure_reason: Optional[str]
    created_at: str
    updated_at: str


class FileRepository:
    """
    Handles all database operations for file records.
    One instance per thread — do NOT share across threads.
    """

    def __init__(self, db_path: str):
        self._db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None
        self._connect()
        self._initialize_schema()

    def _connect(self) -> None:
        self._conn = sqlite3.connect(self._db_path, check_same_thread=True)
        self._conn.row_factory = sqlite3.Row
        # Enable WAL mode for better concurrent read performance
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")

    def _initialize_schema(self) -> None:
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS files (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                hash         TEXT    UNIQUE NOT NULL,
                original_path TEXT   NOT NULL,
                new_path     TEXT,
                category     TEXT    NOT NULL DEFAULT 'others',
                status       TEXT    NOT NULL DEFAULT 'processing',
                failure_reason TEXT,
                created_at   TIMESTAMP NOT NULL,
                updated_at   TIMESTAMP NOT NULL
            )
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_files_status ON files(status)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_files_category ON files(category)
        """)
        self._conn.commit()
        self._migrate_schema()
        logger.debug("Schema initialized.")

    def _migrate_schema(self) -> None:
        """Migrate older databases to include missing columns."""
        columns = [row[1] for row in self._conn.execute("PRAGMA table_info(files)")]
        if "failure_reason" not in columns:
            logger.info("Migrating database schema: adding failure_reason column")
            self._conn.execute("ALTER TABLE files ADD COLUMN failure_reason TEXT")
            self._conn.commit()

    def exists_by_hash(self, file_hash: str) -> bool:
        """Return True if a file with this hash already exists."""
        row = self._conn.execute(
            "SELECT 1 FROM files WHERE hash = ?", (file_hash,)
        ).fetchone()
        return row is not None

    def insert_processing(self, file_hash: str, original_path: str, category: str) -> int:
        """
        Insert a new file record with status=processing.
        Returns the new row ID.
        """
        now = datetime.utcnow().isoformat()
        cursor = self._conn.execute(
            """
            INSERT INTO files (hash, original_path, category, status, created_at, updated_at)
            VALUES (?, ?, ?, 'processing', ?, ?)
            """,
            (file_hash, original_path, category, now, now)
        )
        self._conn.commit()
        return cursor.lastrowid

    def mark_completed(self, file_hash: str, new_path: str) -> None:
        """Update an existing record to status=completed with its new path."""
        now = datetime.utcnow().isoformat()
        self._conn.execute(
            """
            UPDATE files
            SET status = 'completed', new_path = ?, failure_reason = NULL, updated_at = ?
            WHERE hash = ?
            """,
            (new_path, now, file_hash)
        )
        self._conn.commit()

    def mark_failed(self, file_hash: str, reason: str = "") -> None:
        """Update an existing record to status=failed."""
        now = datetime.utcnow().isoformat()
        self._conn.execute(
            """
            UPDATE files
            SET status = 'failed', new_path = NULL, failure_reason = ?, updated_at = ?
            WHERE hash = ?
            """,
            (reason, now, file_hash)
        )
        self._conn.commit()

    def get_stats(self) -> dict:
        """Return counts per status for monitoring/display."""
        rows = self._conn.execute(
            "SELECT status, COUNT(*) as cnt FROM files GROUP BY status"
        ).fetchall()
        return {row["status"]: row["cnt"] for row in rows}

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def __del__(self):
        self.close()
