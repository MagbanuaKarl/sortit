"""
Unit and integration tests for SortIt core fixes and upgraded architecture.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from config.config_loader import (
    AppConfig,
    DatabaseConfig,
    FilenameRule,
    OrganizeConfig,
    WatchProfile,
    WatcherConfig,
    load_config,
    save_config,
)
from core.classifier import FileClassifier
from core.organizer import FileOrganizer
from core.pipeline import ProcessingPipeline
from core.service import SortItService
from database.repository import FileRepository
from watcher.file_watcher import _should_skip, scan_directory


# ── Classifier Tests ──────────────────────────────────────────────────────────

def test_classifier_dynamic_categories_and_compound_extensions():
    categories = {
        "archives": [".zip", ".tar.gz"],
        "models_3d": [".stl", "obj"],  # tests missing leading dot normalization
    }
    clf = FileClassifier(categories)

    assert clf.classify("backup.tar.gz") == "archives"
    assert clf.classify("part.STL") == "models_3d"
    assert clf.classify("mesh.obj") == "models_3d"
    assert clf.classify("unknown.xyz123") == "others"


def test_classifier_filename_rules_glob_and_regex():
    categories = {"documents": [".pdf"], "images": [".png"]}
    rules = [
        FilenameRule(name="Invoices", pattern="invoice*", category="finance/invoices"),
        FilenameRule(name="Screenshots", pattern=r"regex:^Screenshot_\d{4}", category="screenshots"),
    ]
    clf = FileClassifier(categories, filename_rules=rules)

    assert clf.classify("Invoice_2026_01.pdf") == "finance/invoices"
    assert clf.classify("Screenshot_2026-12-23.png") == "screenshots"
    assert clf.classify("notes.pdf") == "documents"


# ── Organizer Tests ───────────────────────────────────────────────────────────

def test_organizer_custom_template_and_sanitization(tmp_path: Path):
    src = tmp_path / "src" / "report.pdf"
    src.parent.mkdir()
    src.write_bytes(b"pdf content")

    dest_root = tmp_path / "dest"
    org = FileOrganizer(
        destination_root=str(dest_root),
        folder_template="{category}/{year}-{month}/{ext}",
        date_source="now",
    )
    ref = datetime(2026, 7, 15)
    dest = org.compute_destination(str(src), "documents", reference_time=ref)

    assert Path(dest) == dest_root / "documents" / "2026-07" / "pdf" / "report.pdf"


def test_organizer_blocks_path_traversal_in_template(tmp_path: Path):
    src = tmp_path / "file.txt"
    src.write_text("hello", encoding="utf-8")

    dest_root = tmp_path / "dest"
    org = FileOrganizer(
        destination_root=str(dest_root),
        folder_template="../../outside/{category}",
    )
    dest = Path(org.compute_destination(str(src), "documents"))
    assert dest_root.resolve() in dest.resolve().parents


def test_organizer_thread_safe_collisions(tmp_path: Path):
    dest_root = tmp_path / "dest"
    org = FileOrganizer(destination_root=str(dest_root), folder_template="{category}")

    sources = []
    for i in range(6):
        sub = tmp_path / f"dir_{i}"
        sub.mkdir()
        f = sub / "same_name.txt"
        f.write_text(f"payload-{i}", encoding="utf-8")
        sources.append(f)

    moved_paths = []
    errors = []

    def worker(s: Path):
        try:
            target = str(dest_root / "documents" / s.name)
            moved_paths.append(org.move_file(str(s), target, overwrite=False))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(s,)) for s in sources]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert len(set(moved_paths)) == 6
    for p in moved_paths:
        assert Path(p).exists()


def test_organizer_undo_restores_file_and_prunes_empty_dirs(tmp_path: Path):
    src_dir = tmp_path / "source"
    dest_root = tmp_path / "dest"
    src_dir.mkdir()

    src_file = src_dir / "photo.jpg"
    src_file.write_bytes(b"img-bytes")

    org = FileOrganizer(destination_root=str(dest_root), folder_template="{year}/{category}")
    dest = org.compute_destination(str(src_file), "images", reference_time=datetime(2026, 5, 1))
    moved = org.move_file(str(src_file), dest)

    assert not src_file.exists()
    assert Path(moved).exists()

    restored = org.undo_move(moved, str(src_file))
    assert Path(restored) == src_file
    assert src_file.exists()
    # Empty year/category folders should be cleaned up, leaving dest_root empty
    assert not (dest_root / "2026").exists()


# ── Database & Pipeline Tests ─────────────────────────────────────────────────

def test_repository_migrates_legacy_schema(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("""
        CREATE TABLE files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            hash TEXT UNIQUE NOT NULL,
            original_path TEXT NOT NULL,
            new_path TEXT,
            category TEXT NOT NULL DEFAULT 'others',
            status TEXT NOT NULL DEFAULT 'processing',
            created_at TIMESTAMP NOT NULL,
            updated_at TIMESTAMP NOT NULL
        )
    """)
    conn.commit()
    conn.close()

    repo = FileRepository(str(db_path))
    cols = [row[1] for row in repo._conn.execute("PRAGMA table_info(files)")]
    assert "failure_reason" in cols
    assert "profile_id" in cols
    repo.close()


def test_pipeline_reprocesses_deleted_duplicate_and_failed_records(tmp_path: Path):
    src_dir = tmp_path / "src"
    dest_dir = tmp_path / "dest"
    db_path = tmp_path / "sortit.db"
    src_dir.mkdir()

    repo = FileRepository(str(db_path))
    clf = FileClassifier({"documents": [".txt"]})
    org = FileOrganizer(str(dest_dir), folder_template="{category}")
    pipe = ProcessingPipeline(clf, org, repo, stable_wait_seconds=0.0, duplicate_policy="skip")

    # 1. First file sorts cleanly
    f1 = src_dir / "a.txt"
    f1.write_text("identical content", encoding="utf-8")
    r1 = pipe.process(str(f1))
    assert r1.status == "completed"
    assert Path(r1.destination_path).exists()

    # 2. Duplicate while sorted file still exists → skipped
    f2 = src_dir / "b.txt"
    f2.write_text("identical content", encoding="utf-8")
    r2 = pipe.process(str(f2))
    assert r2.status == "duplicate"
    assert f2.exists()

    # 3. Delete the previously sorted copy → now f2 SHOULD be processed!
    Path(r1.destination_path).unlink()
    r3 = pipe.process(str(f2))
    assert r3.status == "completed"
    assert not f2.exists()
    assert Path(r3.destination_path).exists()

    repo.close()


# ── Watcher & Scanner Tests ───────────────────────────────────────────────────

def test_scan_directory_skips_nested_dest_and_allows_zero_byte_files(tmp_path: Path):
    src = tmp_path / "Downloads"
    nested_dest = src / "SortIt"
    sub = src / "Subfolder"
    hidden = src / ".sortit"

    for d in (src, nested_dest / "2026" / "documents", sub, hidden):
        d.mkdir(parents=True)

    f_root = src / "empty.txt"
    f_root.write_bytes(b"")  # 0-byte file must NOT be skipped
    f_sub = sub / "nested.pdf"
    f_sub.write_bytes(b"pdf")
    f_ignored = src / "desktop.ini"
    f_ignored.write_text("ignored", encoding="utf-8")
    f_in_dest = nested_dest / "2026" / "documents" / "already_sorted.pdf"
    f_in_dest.write_bytes(b"sorted")
    f_in_hidden = hidden / "sortit.db"
    f_in_hidden.write_bytes(b"db")
    f_temp = src / "video.crdownload"
    f_temp.write_bytes(b"partial")

    found = scan_directory(
        source_dir=str(src),
        recursive=True,
        destination_dir=str(nested_dest),
        ignore_patterns=["desktop.ini"],
    )
    found_names = [p.name for p in found]
    assert found_names == ["empty.txt", "nested.pdf"]
    assert not _should_skip(str(f_root), source_dir=src, destination_dir=nested_dest)
    assert _should_skip(str(f_in_dest), source_dir=src, destination_dir=nested_dest)


# ── Service & Config Round-Trip Tests ─────────────────────────────────────────

def test_config_save_and_load_roundtrip(tmp_path: Path):
    cfg_path = tmp_path / "config.yaml"
    cfg = AppConfig(
        database=DatabaseConfig(path=str(tmp_path / "sortit.db")),
        profiles=[
            WatchProfile(
                id="work",
                name="Work Docs",
                enabled=True,
                source_dir=str(tmp_path / "work_in"),
                destination_dir=str(tmp_path / "work_out"),
                folder_template="{category}/{year}",
                date_source="created",
                duplicate_policy="rename",
                recursive=True,
                ignore_patterns=["*.tmp", "desktop.ini"],
                filename_rules=[
                    FilenameRule(name="Contracts", pattern="contract*", category="legal")
                ],
            )
        ],
    )
    save_config(cfg, str(cfg_path))
    loaded = load_config(str(cfg_path))

    assert len(loaded.profiles) == 1
    p = loaded.profiles[0]
    assert p.id == "work"
    assert p.folder_template == "{category}/{year}"
    assert p.date_source == "created"
    assert p.duplicate_policy == "rename"
    assert p.recursive is True
    assert p.filename_rules[0].category == "legal"


def test_service_dry_run_sort_once_and_undo(tmp_path: Path):
    src = tmp_path / "in"
    dst = tmp_path / "out"
    src.mkdir()

    f = src / "notes.pdf"
    f.write_bytes(b"%PDF-1.4 test")

    cfg = AppConfig(
        database=DatabaseConfig(path=str(tmp_path / "sortit.db")),
        watcher=WatcherConfig(source_dir=str(src), stable_wait_seconds=0.0),
        organize=OrganizeConfig(destination_dir=str(dst), folder_template="{category}"),
    )
    service = SortItService(cfg)

    # Dry-run should not move the file or insert DB records
    dry_results = service.sort_once(dry_run=True)
    assert len(dry_results) == 1
    assert dry_results[0].status == "dry_run"
    assert f.exists()
    assert service.get_history() == []

    # Real sort_once moves the file and records it
    real_results = service.sort_once(dry_run=False)
    assert len(real_results) == 1
    assert real_results[0].status == "completed"
    assert not f.exists()
    assert Path(real_results[0].destination_path).exists()

    history = service.get_history()
    assert len(history) == 1
    record_id = history[0].id

    # Undo restores the file back to original location
    restored = service.undo_record(record_id)
    assert Path(restored) == f
    assert f.exists()
    assert service.get_history()[0].status == "undone"


def test_crash_recovery_and_batch_undo(tmp_path: Path):
    src = tmp_path / "in"
    dst = tmp_path / "out"
    db_path = tmp_path / "sortit.db"
    src.mkdir()

    # Simulate an interrupted 'processing' record left behind by a crash
    repo = FileRepository(str(db_path))
    repo.insert_processing("stale_hash_123", str(src / "crashed.pdf"), "documents")
    repo.close()

    f1 = src / "one.txt"
    f2 = src / "two.jpg"
    f1.write_text("file one", encoding="utf-8")
    f2.write_bytes(b"img two")

    cfg = AppConfig(
        database=DatabaseConfig(path=str(db_path)),
        watcher=WatcherConfig(source_dir=str(src), stable_wait_seconds=0.0),
        organize=OrganizeConfig(destination_dir=str(dst), folder_template="{category}"),
    )
    service = SortItService(cfg)

    # Crash recovery should mark the stale processing row as failed
    recovered = service.recover_interrupted()
    assert recovered == 1

    # Batch sort_once assigns the same batch_id to both files
    results = service.sort_once(dry_run=False)
    assert len(results) == 2
    batch_id = results[0].batch_id
    assert batch_id is not None
    assert results[1].batch_id == batch_id
    assert not f1.exists() and not f2.exists()

    # Batch undo restores both files atomically
    restored = service.undo_batch(batch_id)
    assert len(restored) == 2
    assert f1.exists() and f2.exists()


def test_organizer_rejects_destination_escape(tmp_path: Path):
    src = tmp_path / "file.txt"
    src.write_text("data", encoding="utf-8")
    dest_root = tmp_path / "dest"
    outside = tmp_path / "outside" / "file.txt"

    org = FileOrganizer(str(dest_root))
    with pytest.raises(ValueError, match="escapes root directory"):
        org.move_file(str(src), str(outside))


def test_single_instance_lock_prevents_second_acquire():
    from utils.platform_win import SingleInstanceLock

    lock_name = f"Local\\SortIt_Test_Mutex_{os.getpid()}"
    lock1 = SingleInstanceLock(name=lock_name)
    lock2 = SingleInstanceLock(name=lock_name)
    try:
        assert lock1.acquire() is True
        if os.name == "nt":
            assert lock2.acquire() is False
    finally:
        lock2.release()
        lock1.release()

