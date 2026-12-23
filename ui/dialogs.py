"""
SortIt - Desktop Dialogs
  - ProfileDialog: create/edit a WatchProfile with live folder-template preview & filename rules.
  - DryRunDialog: inspect planned file moves before executing a sort.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from config.config_loader import FilenameRule, WatchProfile, normalize_path
from core.classifier import FileClassifier
from core.organizer import FileOrganizer
from core.pipeline import ProcessingResult

TEMPLATE_PRESETS = [
    "{year}/{month}/{category}",
    "{category}/{year}/{month}",
    "{category}/{year}-{month}",
    "{category}",
    "{year}/{month}/{day}/{category}",
    "{category}/{ext}",
    "{ext}",
]


class ProfileDialog(QDialog):
    """Add or edit a per-directory WatchProfile with live path preview."""

    def __init__(
        self,
        categories: Dict[str, List[str]],
        profile: Optional[WatchProfile] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._categories = categories
        self._existing = profile
        self.setWindowTitle("Edit Directory Profile" if profile else "Add Directory Profile")
        self.resize(640, 620)
        self._build_ui()
        if profile:
            self._populate(profile)
        self._update_preview()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Downloads, Screenshots, Work")
        form.addRow("Profile Name:", self.name_edit)

        self.enabled_chk = QCheckBox("Enable real-time watching for this folder")
        self.enabled_chk.setChecked(True)
        form.addRow("", self.enabled_chk)

        # Source directory picker
        src_row = QHBoxLayout()
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText("Select folder to watch...")
        src_btn = QPushButton("Browse…")
        src_btn.clicked.connect(lambda: self._browse_dir(self.source_edit))
        src_row.addWidget(self.source_edit, 1)
        src_row.addWidget(src_btn)
        form.addRow("Source Folder:", src_row)

        # Destination directory picker
        dst_row = QHBoxLayout()
        self.dest_edit = QLineEdit()
        self.dest_edit.setPlaceholderText("Select destination root folder...")
        dst_btn = QPushButton("Browse…")
        dst_btn.clicked.connect(lambda: self._browse_dir(self.dest_edit))
        dst_row.addWidget(self.dest_edit, 1)
        dst_row.addWidget(dst_btn)
        form.addRow("Destination Root:", dst_row)

        # Folder template preset/custom
        self.template_combo = QComboBox()
        self.template_combo.setEditable(True)
        self.template_combo.addItems(TEMPLATE_PRESETS)
        form.addRow("Folder Template:", self.template_combo)

        # Live preview box
        self.sample_edit = QLineEdit("invoice_2026.pdf")
        self.sample_edit.setPlaceholderText("Sample filename to test preview")
        form.addRow("Preview Sample File:", self.sample_edit)

        self.preview_label = QLabel()
        self.preview_label.setObjectName("Muted")
        self.preview_label.setWordWrap(True)
        form.addRow("Live Preview:", self.preview_label)

        # Date source & Duplicate policy
        self.date_combo = QComboBox()
        self.date_combo.addItems(["modified", "created", "now"])
        form.addRow("Date Source:", self.date_combo)

        self.dup_combo = QComboBox()
        self.dup_combo.addItems(["skip", "rename", "overwrite"])
        form.addRow("Duplicate Policy:", self.dup_combo)

        # Recursive & stability wait
        opts_row = QHBoxLayout()
        self.recursive_chk = QCheckBox("Watch subfolders recursively")
        self.stable_spin = QDoubleSpinBox()
        self.stable_spin.setRange(0.0, 30.0)
        self.stable_spin.setSingleStep(0.5)
        self.stable_spin.setValue(2.0)
        self.stable_spin.setSuffix(" s")
        opts_row.addWidget(self.recursive_chk)
        opts_row.addStretch()
        opts_row.addWidget(QLabel("Write-stability wait:"))
        opts_row.addWidget(self.stable_spin)
        form.addRow("Options:", opts_row)

        # Ignore patterns
        self.ignore_edit = QLineEdit()
        self.ignore_edit.setPlaceholderText("Comma-separated globs, e.g. desktop.ini, *.lnk")
        form.addRow("Ignore Patterns:", self.ignore_edit)

        layout.addLayout(form)

        # Filename rules section
        rules_header = QHBoxLayout()
        lbl = QLabel("Custom Filename Rules (optional — matched before extensions)")
        lbl.setObjectName("SectionTitle")
        add_rule_btn = QPushButton("+ Add Rule")
        del_rule_btn = QPushButton("Remove Selected")
        add_rule_btn.clicked.connect(self._add_rule_row)
        del_rule_btn.clicked.connect(self._remove_selected_rule)
        rules_header.addWidget(lbl)
        rules_header.addStretch()
        rules_header.addWidget(add_rule_btn)
        rules_header.addWidget(del_rule_btn)
        layout.addLayout(rules_header)

        self.rules_table = QTableWidget(0, 3)
        self.rules_table.setHorizontalHeaderLabels(["Rule Name", "Pattern (glob or regex:...)", "Target Category"])
        self.rules_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rules_table.setMaximumHeight(150)
        layout.addWidget(self.rules_table)

        # Dialog buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        # Live preview connections
        self.dest_edit.textChanged.connect(self._update_preview)
        self.template_combo.currentTextChanged.connect(self._update_preview)
        self.sample_edit.textChanged.connect(self._update_preview)
        self.rules_table.itemChanged.connect(self._update_preview)

    def _browse_dir(self, target: QLineEdit) -> None:
        initial = target.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Select Directory", initial)
        if chosen:
            target.setText(chosen)

    def _add_rule_row(self, rule: Optional[FilenameRule] = None) -> None:
        row = self.rules_table.rowCount()
        self.rules_table.insertRow(row)
        self.rules_table.setItem(row, 0, QTableWidgetItem(rule.name if rule else "Invoices"))
        self.rules_table.setItem(row, 1, QTableWidgetItem(rule.pattern if rule else "invoice*"))
        self.rules_table.setItem(row, 2, QTableWidgetItem(rule.category if rule else "finance/invoices"))

    def _remove_selected_rule(self) -> None:
        row = self.rules_table.currentRow()
        if row >= 0:
            self.rules_table.removeRow(row)
            self._update_preview()

    def _collect_rules(self) -> List[FilenameRule]:
        rules: List[FilenameRule] = []
        for r in range(self.rules_table.rowCount()):
            name_item = self.rules_table.item(r, 0)
            pat_item = self.rules_table.item(r, 1)
            cat_item = self.rules_table.item(r, 2)
            pat = pat_item.text().strip() if pat_item else ""
            cat = cat_item.text().strip() if cat_item else ""
            if pat and cat:
                rules.append(
                    FilenameRule(
                        name=(name_item.text().strip() if name_item else pat) or pat,
                        pattern=pat,
                        category=cat,
                    )
                )
        return rules

    def _populate(self, p: WatchProfile) -> None:
        self.name_edit.setText(p.name)
        self.enabled_chk.setChecked(p.enabled)
        self.source_edit.setText(p.source_dir)
        self.dest_edit.setText(p.destination_dir)
        self.template_combo.setCurrentText(p.folder_template)
        self.date_combo.setCurrentText(p.date_source)
        self.dup_combo.setCurrentText(p.duplicate_policy)
        self.recursive_chk.setChecked(p.recursive)
        self.stable_spin.setValue(p.stable_wait_seconds)
        self.ignore_edit.setText(", ".join(p.ignore_patterns))
        for rule in p.filename_rules:
            self._add_rule_row(rule)

    def _update_preview(self) -> None:
        dest = self.dest_edit.text().strip() or str(Path.home() / "SortIt")
        template = self.template_combo.currentText().strip() or "{year}/{month}/{category}"
        sample = self.sample_edit.text().strip() or "invoice_2026.pdf"
        rules = self._collect_rules()
        clf = FileClassifier(self._categories, filename_rules=rules)
        category = clf.classify(sample)
        org = FileOrganizer(dest, folder_template=template, date_source="now")
        planned = org.compute_destination(
            sample, category, reference_time=datetime.now(), resolve_collisions=False
        )
        self.preview_label.setText(f"Category: <b>{category}</b>  →  <code>{planned}</code>")

    def _validate_and_accept(self) -> None:
        name = self.name_edit.text().strip()
        src = self.source_edit.text().strip()
        dst = self.dest_edit.text().strip()

        if not name:
            QMessageBox.warning(self, "Missing Name", "Please enter a profile name.")
            return
        if not src or not dst:
            QMessageBox.warning(self, "Missing Folder", "Please select both Source and Destination folders.")
            return

        # Validate regex patterns before saving
        for rule in self._collect_rules():
            if rule.pattern.startswith("regex:"):
                expr = rule.pattern[len("regex:"):]
                try:
                    re.compile(expr)
                except re.error as exc:
                    QMessageBox.warning(
                        self, "Invalid Regex", f"Rule '{rule.name}' has an invalid regex:\n{exc}"
                    )
                    return

        self.accept()

    def build_profile(self) -> WatchProfile:
        name = self.name_edit.text().strip()
        if self._existing:
            pid = self._existing.id
        else:
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "profile"
            pid = slug

        ignore_patterns = [
            p.strip() for p in self.ignore_edit.text().split(",") if p.strip()
        ]
        return WatchProfile(
            id=pid,
            name=name,
            enabled=self.enabled_chk.isChecked(),
            source_dir=normalize_path(self.source_edit.text().strip()),
            destination_dir=normalize_path(self.dest_edit.text().strip()),
            folder_template=self.template_combo.currentText().strip() or "{year}/{month}/{category}",
            date_source=self.date_combo.currentText(),
            duplicate_policy=self.dup_combo.currentText(),
            recursive=self.recursive_chk.isChecked(),
            stable_wait_seconds=float(self.stable_spin.value()),
            ignore_patterns=ignore_patterns,
            categories=self._existing.categories if self._existing else None,
            filename_rules=self._collect_rules(),
        )


class DryRunDialog(QDialog):
    """Displays dry-run preview results and optionally executes the sort."""

    def __init__(self, results: List[ProcessingResult], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Dry-Run Preview")
        self.resize(820, 480)
        self.execute_requested = False

        layout = QVBoxLayout(self)
        summary = QLabel(
            f"Found <b>{len(results)}</b> file(s). No files have been moved yet."
        )
        layout.addWidget(summary)

        table = QTableWidget(len(results), 4)
        table.setHorizontalHeaderLabels(["File", "Category", "Planned Destination", "Status"])
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)

        for row, res in enumerate(results):
            table.setItem(row, 0, QTableWidgetItem(Path(res.source_path).name))
            table.setItem(row, 1, QTableWidgetItem(res.category or "-"))
            table.setItem(row, 2, QTableWidgetItem(res.destination_path or (res.reason or "-")))
            table.setItem(row, 3, QTableWidgetItem(res.status))

        layout.addWidget(table)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = QPushButton("Cancel")
        close_btn.clicked.connect(self.reject)

        run_btn = QPushButton("Sort Now")
        run_btn.setObjectName("PrimaryButton")
        run_btn.setEnabled(any(r.status == "dry_run" for r in results))
        run_btn.clicked.connect(self._on_run)

        btn_row.addWidget(close_btn)
        btn_row.addWidget(run_btn)
        layout.addLayout(btn_row)

    def _on_run(self) -> None:
        self.execute_requested = True
        self.accept()
