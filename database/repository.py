"""
SortIt - Database Repository
Manages all SQLite interactions. Each worker creates its own instance
to avoid shared-connection threading issues.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from utils.logger import get_logger

logger = get_logger("repository")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class FileRecord:
    id: Optional[int]
    hash: str
    original_path: str
    new_path: Optional[str]
    category: str
    status: str  # processing | completed | failed | undone
    failure_reason: Optional[str]
    created_at: str
    updated_at: str
    profile_id: str = "default"
    batch_id: Optional[str] = None


class FileRepository:
    """
    Handles all database operations for file records.
    One instance per thread — do NOT share across threads.
    """

    def __init__(self, db_path: str):
        self._db_path = db_path
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None
        self._connect()
        self._initialize_schema()

    def _connect(self) -> None:
        self._conn = sqlite3.connect(
            self._db_path,
            timeout=30.0,
            check_same_thread=True,
        )
        self._conn.row_factory = sqlite3.Row
        # WAL mode + busy_timeout prevent 'database is locked' under concurrent workers
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=30000")
        self._conn.execute("PRAGMA foreign_keys=ON")

    def _initialize_schema(self) -> None:
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS files (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                hash           TEXT    UNIQUE NOT NULL,
                original_path  TEXT    NOT NULL,
                new_path       TEXT,
                category       TEXT    NOT NULL DEFAULT 'others',
                status         TEXT    NOT NULL DEFAULT 'processing',
                failure_reason TEXT,
                profile_id     TEXT    NOT NULL DEFAULT 'default',
                batch_id       TEXT,
                created_at     TIMESTAMP NOT NULL,
                updated_at     TIMESTAMP NOT NULL
            )
        """)
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_status ON files(status)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_category ON files(category)"
        )
        self._conn.commit()
        self._migrate_schema()
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_profile ON files(profile_id)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_files_batch ON files(batch_id)"
        )
        self._conn.commit()
        logger.debug("Schema initialized.")

    def _migrate_schema(self) -> None:
        """Migrate older databases to include newer columns."""
        columns = [row[1] for row in self._conn.execute("PRAGMA table_info(files)")]
        changed = False
        if "failure_reason" not in columns:
            logger.info("Migrating database schema: adding failure_reason column")
            self._conn.execute("ALTER TABLE files ADD COLUMN failure_reason TEXT")
            changed = True
        if "profile_id" not in columns:
            logger.info("Migrating database schema: adding profile_id column")
            self._conn.execute(
                "ALTER TABLE files ADD COLUMN profile_id TEXT NOT NULL DEFAULT 'default'"
            )
            changed = True
        if "batch_id" not in columns:
            logger.info("Migrating database schema: adding batch_id column")
            self._conn.execute("ALTER TABLE files ADD COLUMN batch_id TEXT")
            changed = True
        if changed:
            self._conn.commit()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> FileRecord:
        keys = row.keys()
        return FileRecord(
            id=row["id"],
            hash=row["hash"],
            original_path=row["original_path"],
            new_path=row["new_path"],
            category=row["category"],
            status=row["status"],
            failure_reason=row["failure_reason"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            profile_id=row["profile_id"] if "profile_id" in keys else "default",
            batch_id=row["batch_id"] if "batch_id" in keys else None,
        )

    def exists_by_hash(self, file_hash: str) -> bool:
        """Return True if a file with this hash already exists."""
        row = self._conn.execute(
            "SELECT 1 FROM files WHERE hash = ?", (file_hash,)
        ).fetchone()
        return row is not None

    def find_completed_by_hash(self, file_hash: str) -> Optional[FileRecord]:
        """Return the FileRecord if this hash has a completed record, else None."""
        row = self._conn.execute(
            "SELECT * FROM files WHERE hash = ? AND status = 'completed'",
            (file_hash,),
        ).fetchone()
        return self._row_to_record(row) if row else None

    def claim_processing(
        self,
        file_hash: str,
        original_path: str,
        category: str,
        profile_id: str = "default",
        allow_reprocess: bool = False,
        batch_id: Optional[str] = None,
    ) -> bool:
        """
        Atomically claim a file hash for processing.

        Returns True if claimed, False if another worker is actively processing it
        or if it is already completed (and still exists on disk when allow_reprocess=False).
        """
        now = _utc_now()
        try:
            self._conn.execute("BEGIN IMMEDIATE")
            row = self._conn.execute(
                "SELECT id, status, new_path FROM files WHERE hash = ?",
                (file_hash,),
            ).fetchone()

            if row is None:
                self._conn.execute(
                    """
                    INSERT INTO files
                        (hash, original_path, category, status, profile_id, batch_id, created_at, updated_at)
                    VALUES (?, ?, ?, 'processing', ?, ?, ?, ?)
                    """,
                    (file_hash, original_path, category, profile_id, batch_id, now, now),
                )
                self._conn.commit()
                return True

            status = row["status"]
            new_path = row["new_path"]

            if status == "processing":
                self._conn.rollback()
                return False

            if status == "completed" and not allow_reprocess:
                # Only block if the previously organized file still exists on disk
                if new_path and Path(new_path).exists():
                    self._conn.rollback()
                    return False

            # Re-claim previously failed, undone, missing-on-disk, or reprocessable record
            self._conn.execute(
                """
                UPDATE files
                SET original_path = ?, new_path = NULL, category = ?,
                    status = 'processing', failure_reason = NULL,
                    profile_id = ?, batch_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (original_path, category, profile_id, batch_id, now, row["id"]),
            )
            self._conn.commit()
            return True
        except Exception:
            if self._conn.in_transaction:
                self._conn.rollback()
            raise

    def recover_stale_processing(self) -> int:
        """
        Recover records left stuck in status='processing' after an unexpected crash.
        Marks them 'failed' so they can be retried or reprocessed cleanly.
        """
        now = _utc_now()
        cursor = self._conn.execute(
            """
            UPDATE files
            SET status = 'failed',
                failure_reason = 'Interrupted before completion (recovered on startup)',
                updated_at = ?
            WHERE status = 'processing'
            """,
            (now,),
        )
        self._conn.commit()
        count = cursor.rowcount
        if count:
            logger.warning(f"Recovered {count} interrupted 'processing' record(s) on startup.")
        return count

    def get_records_by_batch(self, batch_id: str) -> List[FileRecord]:
        rows = self._conn.execute(
            "SELECT * FROM files WHERE batch_id = ? ORDER BY id DESC",
            (batch_id,),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_recent_batches(self, limit: int = 20) -> List[Dict[str, object]]:
        rows = self._conn.execute(
            """
            SELECT batch_id,
                   profile_id,
                   COUNT(*) AS total,
                   SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
                   MAX(updated_at) AS last_updated
            FROM files
            WHERE batch_id IS NOT NULL AND batch_id != ''
            GROUP BY batch_id, profile_id
            ORDER BY last_updated DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def insert_processing(
        self,
        file_hash: str,
        original_path: str,
        category: str,
        profile_id: str = "default",
    ) -> int:
        """
        Insert a new file record with status=processing.
        Returns the new row ID.
        """
        now = _utc_now()
        cursor = self._conn.execute(
            """
            INSERT INTO files (hash, original_path, category, status, profile_id, created_at, updated_at)
            VALUES (?, ?, ?, 'processing', ?, ?, ?)
            """,
            (file_hash, original_path, category, profile_id, now, now),
        )
        self._conn.commit()
        return cursor.lastrowid

    def mark_completed(self, file_hash: str, new_path: str) -> None:
        """Update an existing record to status=completed with its new path."""
        now = _utc_now()
        self._conn.execute(
            """
            UPDATE files
            SET status = 'completed', new_path = ?, failure_reason = NULL, updated_at = ?
            WHERE hash = ?
            """,
            (new_path, now, file_hash),
        )
        self._conn.commit()

    def mark_failed(self, file_hash: str, reason: str = "") -> None:
        """Update an existing record to status=failed."""
        now = _utc_now()
        self._conn.execute(
            """
            UPDATE files
            SET status = 'failed', new_path = NULL, failure_reason = ?, updated_at = ?
            WHERE hash = ?
            """,
            (reason, now, file_hash),
        )
        self._conn.commit()

    def mark_undone(self, record_id: int) -> None:
        """Mark a record as undone after moving the file back."""
        now = _utc_now()
        self._conn.execute(
            """
            UPDATE files
            SET status = 'undone', updated_at = ?
            WHERE id = ?
            """,
            (now, record_id),
        )
        self._conn.commit()

    def get_record_by_id(self, record_id: int) -> Optional[FileRecord]:
        row = self._conn.execute(
            "SELECT * FROM files WHERE id = ?", (record_id,)
        ).fetchone()
        return self._row_to_record(row) if row else None

    def get_recent_records(
        self,
        limit: int = 50,
        status: Optional[str] = None,
        profile_id: Optional[str] = None,
    ) -> List[FileRecord]:
        """Return recent file records ordered newest first."""
        clauses: List[str] = []
        params: List[object] = []

        if status:
            clauses.append("status = ?")
            params.append(status)
        if profile_id:
            clauses.append("profile_id = ?")
            params.append(profile_id)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = self._conn.execute(
            f"SELECT * FROM files {where} ORDER BY updated_at DESC, id DESC LIMIT ?",
            params,
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_stats(self, profile_id: Optional[str] = None) -> Dict[str, object]:
        """Return counts per status (top-level keys) plus a 'by_category' breakdown."""
        where = "WHERE profile_id = ?" if profile_id else ""
        params = (profile_id,) if profile_id else ()

        status_rows = self._conn.execute(
            f"SELECT status, COUNT(*) as cnt FROM files {where} GROUP BY status",
            params,
        ).fetchall()
        stats: Dict[str, object] = {row["status"]: row["cnt"] for row in status_rows}

        cat_rows = self._conn.execute(
            f"SELECT category, COUNT(*) as cnt FROM files {where} GROUP BY category",
            params,
        ).fetchall()
        stats["by_category"] = {row["category"]: row["cnt"] for row in cat_rows}
        return stats

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def __del__(self):
        self.close()
