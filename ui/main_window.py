"""
SortIt - Main Desktop Window & System Tray (PySide6)
Provides:
  - Dashboard (service controls, live KPI cards, live activity feed)
  - Directory Profiles & Rules manager (add/edit/toggle/delete, dry-run, sort now)
  - Dynamic Category editor
  - History & Undo (single undo, batch undo, retry failed, reveal in Explorer)
  - Settings (workers, log level, Start with Windows, minimize to tray)
  - System Tray icon with Pause/Resume/Sort Now/Quit actions
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from config.config_loader import WatchProfile, save_config
from core.pipeline import ProcessingResult
from core.service import SortItService
from ui.dialogs import DryRunDialog, ProfileDialog
from ui.styles import create_app_icon
from utils.app_paths import get_app_data_dir
from utils.platform_win import (
    is_startup_enabled,
    open_in_explorer,
    set_startup_enabled,
)


class MainWindow(QMainWindow):
    """Primary desktop window for SortIt."""

    # Thread-safe signal emitted whenever a worker finishes processing a file
    result_received = Signal(object)

    def __init__(self, service: SortItService, config_path: str):
        super().__init__()
        self._service = service
        self._config_path = config_path
        self._minimize_to_tray = True
        self._tray_notified = False
        self._force_quit = False
        self._nav_buttons: List[QPushButton] = []

        self.setWindowTitle("SortIt — Automated File Organizer")
        self.setWindowIcon(create_app_icon(64))
        self.resize(1080, 680)
        self.setMinimumSize(860, 560)

        self._build_tray()
        self._build_ui()

        # Bridge background worker events to the Qt main thread safely
        self.result_received.connect(self._on_processing_result)
        self._service.add_listener(self._emit_result_signal)

        self._refresh_all()

    def _emit_result_signal(self, result: ProcessingResult) -> None:
        self.result_received.emit(result)

    # ── UI Construction ────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Left sidebar
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(210)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(16, 20, 16, 16)
        sb_layout.setSpacing(6)

        title = QLabel("SortIt")
        title.setObjectName("AppTitle")
        subtitle = QLabel("Windows File Organizer")
        subtitle.setObjectName("AppSubtitle")
        sb_layout.addWidget(title)
        sb_layout.addWidget(subtitle)
        sb_layout.addSpacing(18)

        nav_items = [
            ("Dashboard", 0),
            ("Directory Profiles", 1),
            ("Categories", 2),
            ("History & Undo", 3),
            ("Settings", 4),
        ]
        for label, idx in nav_items:
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=idx: self._switch_page(i))
            sb_layout.addWidget(btn)
            self._nav_buttons.append(btn)

        sb_layout.addStretch()

        self.sidebar_status = QLabel("Status: Stopped")
        self.sidebar_status.setObjectName("Muted")
        sb_layout.addWidget(self.sidebar_status)

        outer.addWidget(sidebar)

        # Main stacked pages
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_dashboard_page())
        self.pages.addWidget(self._build_profiles_page())
        self.pages.addWidget(self._build_categories_page())
        self.pages.addWidget(self._build_history_page())
        self.pages.addWidget(self._build_settings_page())
        outer.addWidget(self.pages, 1)

        self.statusBar().showMessage(f"Config: {self._config_path}")
        self._switch_page(0)

    def _switch_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", i == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 3:
            self._refresh_history()
        elif index == 0:
            self._refresh_dashboard()

    def _make_stat_card(self, label_text: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setObjectName("Card")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(16, 14, 16, 14)
        val = QLabel("0")
        val.setObjectName("StatValue")
        lbl = QLabel(label_text)
        lbl.setObjectName("StatLabel")
        c_layout.addWidget(val)
        c_layout.addWidget(lbl)
        return card, val

    # ── Page 0: Dashboard ──────────────────────────────────────────────────

    def _build_dashboard_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(16)

        header = QHBoxLayout()
        lbl = QLabel("Dashboard")
        lbl.setObjectName("PageTitle")
        header.addWidget(lbl)
        header.addStretch()

        self.btn_start = QPushButton("Start Watching")
        self.btn_start.setObjectName("PrimaryButton")
        self.btn_start.clicked.connect(self._on_start_service)

        self.btn_pause = QPushButton("Pause")
        self.btn_pause.clicked.connect(self._on_toggle_pause)

        self.btn_stop = QPushButton("Stop")
        self.btn_stop.clicked.connect(self._on_stop_service)

        self.btn_preview_all = QPushButton("Dry-Run Preview")
        self.btn_preview_all.clicked.connect(lambda: self._run_dry_run(None))

        self.btn_sort_all = QPushButton("Sort All Now")
        self.btn_sort_all.clicked.connect(lambda: self._run_sort_once(None))

        for b in (self.btn_start, self.btn_pause, self.btn_stop, self.btn_preview_all, self.btn_sort_all):
            header.addWidget(b)
        layout.addLayout(header)

        # KPI cards
        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        c1, self.stat_completed = self._make_stat_card("Files Sorted")
        c2, self.stat_failed = self._make_stat_card("Failed")
        c3, self.stat_undone = self._make_stat_card("Undone")
        c4, self.stat_profiles = self._make_stat_card("Active Profiles")
        for c in (c1, c2, c3, c4):
            cards_row.addWidget(c)
        layout.addLayout(cards_row)

        feed_lbl = QLabel("Live Activity")
        feed_lbl.setObjectName("SectionTitle")
        layout.addWidget(feed_lbl)

        self.activity_table = QTableWidget(0, 4)
        self.activity_table.setHorizontalHeaderLabels(["Profile", "File", "Category", "Status / Destination"])
        self.activity_table.setAlternatingRowColors(True)
        self.activity_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.activity_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.activity_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.activity_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.activity_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.activity_table, 1)

        return page

    # ── Page 1: Profiles & Rules ───────────────────────────────────────────

    def _build_profiles_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)

        header = QHBoxLayout()
        lbl = QLabel("Directory Profiles & Rules")
        lbl.setObjectName("PageTitle")
        header.addWidget(lbl)
        header.addStretch()

        add_btn = QPushButton("+ Add Folder")
        add_btn.setObjectName("PrimaryButton")
        add_btn.clicked.connect(self._on_add_profile)

        edit_btn = QPushButton("Edit")
        edit_btn.clicked.connect(self._on_edit_profile)

        toggle_btn = QPushButton("Enable / Disable")
        toggle_btn.clicked.connect(self._on_toggle_profile)

        preview_btn = QPushButton("Dry-Run")
        preview_btn.clicked.connect(self._on_preview_selected_profile)

        sort_btn = QPushButton("Sort Now")
        sort_btn.clicked.connect(self._on_sort_selected_profile)

        del_btn = QPushButton("Delete")
        del_btn.setObjectName("DangerButton")
        del_btn.clicked.connect(self._on_delete_profile)

        for b in (add_btn, edit_btn, toggle_btn, preview_btn, sort_btn, del_btn):
            header.addWidget(b)
        layout.addLayout(header)

        self.profiles_table = QTableWidget(0, 6)
        self.profiles_table.setHorizontalHeaderLabels(
            ["Name", "Enabled", "Source Folder", "Destination Root", "Template", "Policy"]
        )
        self.profiles_table.setAlternatingRowColors(True)
        self.profiles_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.profiles_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.profiles_table.doubleClicked.connect(self._on_edit_profile)
        self.profiles_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.profiles_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.profiles_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.profiles_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.profiles_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.profiles_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.profiles_table, 1)

        return page

    # ── Page 2: Categories ─────────────────────────────────────────────────

    def _build_categories_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)

        header = QHBoxLayout()
        lbl = QLabel("File Categories & Extensions")
        lbl.setObjectName("PageTitle")
        header.addWidget(lbl)
        header.addStretch()

        add_btn = QPushButton("+ Add Category")
        add_btn.clicked.connect(self._on_add_category)

        del_btn = QPushButton("Delete Selected")
        del_btn.setObjectName("DangerButton")
        del_btn.clicked.connect(self._on_delete_category)

        save_btn = QPushButton("Save Changes")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._on_save_categories)

        for b in (add_btn, del_btn, save_btn):
            header.addWidget(b)
        layout.addLayout(header)

        hint = QLabel("Edit comma-separated extensions (e.g. .pdf, .docx, .tar.gz) then click Save Changes.")
        hint.setObjectName("Muted")
        layout.addWidget(hint)

        self.categories_table = QTableWidget(0, 2)
        self.categories_table.setHorizontalHeaderLabels(["Category Name", "Extensions (comma-separated)"])
        self.categories_table.setAlternatingRowColors(True)
        self.categories_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.categories_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.categories_table, 1)

        return page

    # ── Page 3: History & Undo ─────────────────────────────────────────────

    def _build_history_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)

        header = QHBoxLayout()
        lbl = QLabel("History & Undo")
        lbl.setObjectName("PageTitle")
        header.addWidget(lbl)
        header.addStretch()

        self.history_filter = QComboBox()
        self.history_filter.addItems(["all", "completed", "failed", "undone"])
        self.history_filter.currentTextChanged.connect(self._refresh_history)

        undo_btn = QPushButton("Undo Selected")
        undo_btn.setObjectName("PrimaryButton")
        undo_btn.clicked.connect(self._on_undo_selected)

        undo_batch_btn = QPushButton("Undo Entire Batch")
        undo_batch_btn.clicked.connect(self._on_undo_batch)

        retry_btn = QPushButton("Retry Failed")
        retry_btn.clicked.connect(self._on_retry_selected)

        open_btn = QPushButton("Open in Explorer")
        open_btn.clicked.connect(self._on_open_selected)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self._refresh_history)

        header.addWidget(QLabel("Status:"))
        header.addWidget(self.history_filter)
        for b in (undo_btn, undo_batch_btn, retry_btn, open_btn, refresh_btn):
            header.addWidget(b)
        layout.addLayout(header)

        self.history_table = QTableWidget(0, 7)
        self.history_table.setHorizontalHeaderLabels(
            ["ID", "Status", "Profile", "Category", "Batch", "Original Path", "New Path"]
        )
        self.history_table.setAlternatingRowColors(True)
        self.history_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.history_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.history_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.history_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.history_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.history_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.history_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.history_table, 1)

        return page

    # ── Page 4: Settings ───────────────────────────────────────────────────

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(16)

        lbl = QLabel("Settings")
        lbl.setObjectName("PageTitle")
        layout.addWidget(lbl)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(14)

        self.workers_spin = QSpinBox()
        self.workers_spin.setRange(1, 16)
        self.workers_spin.setValue(self._service.config.workers.count)
        form.addRow("Worker Threads:", self.workers_spin)

        self.queue_spin = QSpinBox()
        self.queue_spin.setRange(50, 10000)
        self.queue_spin.setSingleStep(50)
        self.queue_spin.setValue(self._service.config.workers.queue_max_size)
        form.addRow("Max Queue Size:", self.queue_spin)

        self.log_level_combo = QComboBox()
        self.log_level_combo.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        self.log_level_combo.setCurrentText(self._service.config.logging.level.upper())
        form.addRow("Log Level:", self.log_level_combo)

        self.startup_chk = QCheckBox("Start SortIt automatically with Windows (minimized to tray)")
        self.startup_chk.setChecked(is_startup_enabled())
        form.addRow("Windows Startup:", self.startup_chk)

        self.tray_chk = QCheckBox("Minimize to system tray when closing window")
        self.tray_chk.setChecked(self._minimize_to_tray)
        form.addRow("System Tray:", self.tray_chk)

        btn_row = QHBoxLayout()
        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._on_save_settings)

        open_data_btn = QPushButton("Open App Data Folder")
        open_data_btn.clicked.connect(lambda: open_in_explorer(str(get_app_data_dir())))

        btn_row.addWidget(save_btn)
        btn_row.addWidget(open_data_btn)
        btn_row.addStretch()
        form.addRow("", btn_row)

        layout.addWidget(card)
        layout.addStretch()
        return page

    # ── System Tray ────────────────────────────────────────────────────────

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(create_app_icon(64), self)
        self.tray.setToolTip("SortIt — Automated File Organizer")

        menu = QMenu()
        open_act = QAction("Open SortIt", self)
        open_act.triggered.connect(self._restore_from_tray)
        menu.addAction(open_act)

        self.tray_pause_act = QAction("Pause Watching", self)
        self.tray_pause_act.triggered.connect(self._on_toggle_pause)
        menu.addAction(self.tray_pause_act)

        sort_act = QAction("Sort All Now", self)
        sort_act.triggered.connect(lambda: self._run_sort_once(None))
        menu.addAction(sort_act)

        menu.addSeparator()
        quit_act = QAction("Quit SortIt", self)
        quit_act.triggered.connect(self._quit_application)
        menu.addAction(quit_act)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._minimize_to_tray and not self._force_quit and self.tray.isVisible():
            event.ignore()
            self.hide()
            if not self._tray_notified:
                self._tray_notified = True
                self.tray.showMessage(
                    "SortIt is still running",
                    "SortIt minimized to the system tray. Right-click the tray icon to quit.",
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )
            return

        self._service.remove_listener(self._emit_result_signal)
        self._service.stop()
        self.tray.hide()
        event.accept()

    def _quit_application(self) -> None:
        self._force_quit = True
        self.close()
        QApplication.instance().quit()

    # ── Data Refresh Helpers ───────────────────────────────────────────────

    def _refresh_all(self) -> None:
        self._refresh_dashboard()
        self._refresh_profiles()
        self._refresh_categories()
        self._refresh_history()

    def _refresh_dashboard(self) -> None:
        stats = self._service.get_stats()
        self.stat_completed.setText(str(stats.get("completed", 0)))
        self.stat_failed.setText(str(stats.get("failed", 0)))
        self.stat_undone.setText(str(stats.get("undone", 0)))
        self.stat_profiles.setText(str(len(self._service.config.get_active_profiles())))

        running = self._service.is_running
        paused = self._service.is_paused
        self.btn_start.setEnabled(not running)
        self.btn_stop.setEnabled(running)
        self.btn_pause.setEnabled(running)
        self.btn_pause.setText("Resume" if paused else "Pause")
        if hasattr(self, "tray_pause_act"):
            self.tray_pause_act.setText("Resume Watching" if paused else "Pause Watching")

        if not running:
            state = "Stopped"
        elif paused:
            state = "Paused"
        else:
            state = "Watching"
        self.sidebar_status.setText(f"Status: {state}")

    def _refresh_profiles(self) -> None:
        profiles = self._service.config.get_profiles()
        self.profiles_table.setRowCount(len(profiles))
        for row, p in enumerate(profiles):
            self.profiles_table.setItem(row, 0, QTableWidgetItem(p.name))
            self.profiles_table.setItem(row, 1, QTableWidgetItem("Active" if p.enabled else "Disabled"))
            self.profiles_table.setItem(row, 2, QTableWidgetItem(p.source_dir))
            self.profiles_table.setItem(row, 3, QTableWidgetItem(p.destination_dir))
            self.profiles_table.setItem(row, 4, QTableWidgetItem(p.folder_template))
            self.profiles_table.setItem(row, 5, QTableWidgetItem(p.duplicate_policy))
            self.profiles_table.item(row, 0).setData(Qt.ItemDataRole.UserRole, p.id)

    def _refresh_categories(self) -> None:
        cats = self._service.config.categories
        self.categories_table.setRowCount(len(cats))
        for row, (name, exts) in enumerate(cats.items()):
            self.categories_table.setItem(row, 0, QTableWidgetItem(name))
            self.categories_table.setItem(row, 1, QTableWidgetItem(", ".join(exts)))

    def _refresh_history(self) -> None:
        filt = self.history_filter.currentText()
        status_arg = None if filt == "all" else filt
        records = self._service.get_history(limit=200, status=status_arg)
        self.history_table.setRowCount(len(records))
        for row, rec in enumerate(records):
            self.history_table.setItem(row, 0, QTableWidgetItem(str(rec.id)))
            self.history_table.setItem(row, 1, QTableWidgetItem(rec.status))
            self.history_table.setItem(row, 2, QTableWidgetItem(rec.profile_id))
            self.history_table.setItem(row, 3, QTableWidgetItem(rec.category))
            self.history_table.setItem(row, 4, QTableWidgetItem(rec.batch_id or "-"))
            self.history_table.setItem(row, 5, QTableWidgetItem(rec.original_path))
            self.history_table.setItem(row, 6, QTableWidgetItem(rec.new_path or (rec.failure_reason or "-")))

    def _on_processing_result(self, result: ProcessingResult) -> None:
        row = 0
        self.activity_table.insertRow(row)
        self.activity_table.setItem(row, 0, QTableWidgetItem(result.profile_id))
        self.activity_table.setItem(row, 1, QTableWidgetItem(Path(result.source_path).name))
        self.activity_table.setItem(row, 2, QTableWidgetItem(result.category or "-"))
        detail = result.destination_path or result.reason or result.status
        self.activity_table.setItem(row, 3, QTableWidgetItem(f"[{result.status}] {detail}"))
        if self.activity_table.rowCount() > 100:
            self.activity_table.removeRow(100)
        self._refresh_dashboard()

    # ── Actions ────────────────────────────────────────────────────────────

    def _persist_and_reload(self) -> None:
        save_config(self._service.config, self._config_path)
        self._service.reload_config(self._service.config, persist=False)
        self._refresh_all()
        self.statusBar().showMessage("Configuration saved and reloaded.", 4000)

    def _on_start_service(self) -> None:
        try:
            self._service.start()
            self._refresh_dashboard()
            self.statusBar().showMessage("SortIt is watching configured folders.", 4000)
        except Exception as exc:
            QMessageBox.critical(self, "Start Failed", str(exc))

    def _on_stop_service(self) -> None:
        self._service.stop()
        self._refresh_dashboard()
        self.statusBar().showMessage("SortIt stopped.", 4000)

    def _on_toggle_pause(self) -> None:
        if not self._service.is_running:
            return
        if self._service.is_paused:
            self._service.resume()
            self.statusBar().showMessage("Watching resumed.", 3000)
        else:
            self._service.pause()
            self.statusBar().showMessage("Watching paused.", 3000)
        self._refresh_dashboard()

    def _run_dry_run(self, profile_id: Optional[str]) -> None:
        try:
            results = self._service.sort_once(profile_id=profile_id, dry_run=True)
        except Exception as exc:
            QMessageBox.critical(self, "Dry-Run Failed", str(exc))
            return
        dlg = DryRunDialog(results, parent=self)
        if dlg.exec() == DryRunDialog.DialogCode.Accepted and dlg.execute_requested:
            self._run_sort_once(profile_id)

    def _run_sort_once(self, profile_id: Optional[str]) -> None:
        try:
            results = self._service.sort_once(profile_id=profile_id, dry_run=False)
            completed = sum(1 for r in results if r.status == "completed")
            self._refresh_all()
            self.statusBar().showMessage(
                f"Sort complete: {completed} of {len(results)} file(s) moved.", 5000
            )
        except Exception as exc:
            QMessageBox.critical(self, "Sort Failed", str(exc))

    def _selected_profile_id(self) -> Optional[str]:
        row = self.profiles_table.currentRow()
        if row < 0:
            return None
        item = self.profiles_table.item(row, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _ensure_explicit_profiles(self) -> List[WatchProfile]:
        if not self._service.config.profiles:
            self._service.config.profiles = self._service.config.get_profiles()
        return self._service.config.profiles

    def _on_add_profile(self) -> None:
        dlg = ProfileDialog(self._service.config.categories, parent=self)
        if dlg.exec() == ProfileDialog.DialogCode.Accepted:
            profiles = self._ensure_explicit_profiles()
            new_p = dlg.build_profile()
            existing_ids = {p.id for p in profiles}
            base_id = new_p.id
            n = 2
            while new_p.id in existing_ids:
                new_p.id = f"{base_id}-{n}"
                n += 1
            profiles.append(new_p)
            self._persist_and_reload()

    def _on_edit_profile(self) -> None:
        pid = self._selected_profile_id()
        if not pid:
            return
        profiles = self._ensure_explicit_profiles()
        idx = next((i for i, p in enumerate(profiles) if p.id == pid), -1)
        if idx < 0:
            return
        dlg = ProfileDialog(self._service.config.categories, profile=profiles[idx], parent=self)
        if dlg.exec() == ProfileDialog.DialogCode.Accepted:
            profiles[idx] = dlg.build_profile()
            self._persist_and_reload()

    def _on_toggle_profile(self) -> None:
        pid = self._selected_profile_id()
        if not pid:
            return
        profiles = self._ensure_explicit_profiles()
        for p in profiles:
            if p.id == pid:
                p.enabled = not p.enabled
                break
        self._persist_and_reload()

    def _on_delete_profile(self) -> None:
        pid = self._selected_profile_id()
        if not pid:
            return
        reply = QMessageBox.question(
            self,
            "Delete Profile",
            f"Remove profile '{pid}'? (Files on disk will NOT be deleted.)",
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        profiles = self._ensure_explicit_profiles()
        self._service.config.profiles = [p for p in profiles if p.id != pid]
        self._persist_and_reload()

    def _on_preview_selected_profile(self) -> None:
        pid = self._selected_profile_id()
        if pid:
            self._run_dry_run(pid)

    def _on_sort_selected_profile(self) -> None:
        pid = self._selected_profile_id()
        if pid:
            self._run_sort_once(pid)

    def _on_add_category(self) -> None:
        name, ok = QInputDialog.getText(self, "Add Category", "Category name (e.g. ebooks, 3d_models):")
        if not ok or not name.strip():
            return
        row = self.categories_table.rowCount()
        self.categories_table.insertRow(row)
        self.categories_table.setItem(row, 0, QTableWidgetItem(name.strip().lower()))
        self.categories_table.setItem(row, 1, QTableWidgetItem(""))

    def _on_delete_category(self) -> None:
        row = self.categories_table.currentRow()
        if row >= 0:
            self.categories_table.removeRow(row)

    def _on_save_categories(self) -> None:
        new_cats: Dict[str, List[str]] = {}
        for r in range(self.categories_table.rowCount()):
            name_item = self.categories_table.item(r, 0)
            ext_item = self.categories_table.item(r, 1)
            cat_name = name_item.text().strip().lower() if name_item else ""
            if not cat_name:
                continue
            raw_exts = ext_item.text() if ext_item else ""
            exts = []
            for token in raw_exts.split(","):
                t = token.strip().lower()
                if not t:
                    continue
                if not t.startswith("."):
                    t = f".{t}"
                if t not in exts:
                    exts.append(t)
            new_cats[cat_name] = exts
        self._service.config.categories = new_cats
        self._persist_and_reload()

    def _selected_history_row(self) -> Optional[tuple[int, str, str]]:
        row = self.history_table.currentRow()
        if row < 0:
            return None
        rec_id = int(self.history_table.item(row, 0).text())
        batch_id = self.history_table.item(row, 4).text()
        new_path = self.history_table.item(row, 6).text()
        return rec_id, batch_id, new_path

    def _on_undo_selected(self) -> None:
        sel = self._selected_history_row()
        if not sel:
            return
        rec_id, _, _ = sel
        try:
            restored = self._service.undo_record(rec_id)
            self._refresh_all()
            self.statusBar().showMessage(f"Undid #{rec_id} → {restored}", 5000)
        except Exception as exc:
            QMessageBox.warning(self, "Undo Failed", str(exc))

    def _on_undo_batch(self) -> None:
        sel = self._selected_history_row()
        if not sel:
            return
        _, batch_id, _ = sel
        if not batch_id or batch_id == "-":
            QMessageBox.information(self, "No Batch", "The selected record does not belong to a batch.")
            return
        restored = self._service.undo_batch(batch_id)
        self._refresh_all()
        self.statusBar().showMessage(f"Undid {len(restored)} file(s) from batch {batch_id}.", 5000)

    def _on_retry_selected(self) -> None:
        sel = self._selected_history_row()
        if not sel:
            return
        rec_id, _, _ = sel
        try:
            res = self._service.retry_failed(rec_id)
            self._refresh_all()
            self.statusBar().showMessage(f"Retry #{rec_id}: {res.status}", 5000)
        except Exception as exc:
            QMessageBox.warning(self, "Retry Failed", str(exc))

    def _on_open_selected(self) -> None:
        sel = self._selected_history_row()
        if not sel:
            return
        _, _, new_path = sel
        if new_path and new_path != "-":
            open_in_explorer(new_path)

    def _on_save_settings(self) -> None:
        cfg = self._service.config
        cfg.workers.count = int(self.workers_spin.value())
        cfg.workers.queue_max_size = int(self.queue_spin.value())
        cfg.logging.level = self.log_level_combo.currentText()
        self._minimize_to_tray = self.tray_chk.isChecked()
        set_startup_enabled(self.startup_chk.isChecked())
        self._persist_and_reload()
