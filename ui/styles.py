"""
SortIt - Modern Dark Theme & Programmatic App Icon (PySide6)
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

DARK_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #12151c;
    color: #e6ebf5;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}

QWidget#Sidebar {
    background-color: #181c26;
    border-right: 1px solid #262c3a;
}

QLabel#AppTitle {
    font-size: 19px;
    font-weight: 700;
    color: #ffffff;
    padding: 4px 0px;
}

QLabel#AppSubtitle {
    font-size: 11px;
    color: #8b95aa;
}

QLabel#PageTitle {
    font-size: 20px;
    font-weight: 700;
    color: #ffffff;
}

QLabel#SectionTitle {
    font-size: 14px;
    font-weight: 600;
    color: #cfd8ea;
}

QLabel#Muted {
    color: #8b95aa;
    font-size: 12px;
}

QFrame#Card {
    background-color: #1a1f2b;
    border: 1px solid #272e3f;
    border-radius: 10px;
}

QLabel#StatValue {
    font-size: 26px;
    font-weight: 700;
    color: #60a5fa;
}

QLabel#StatLabel {
    font-size: 12px;
    color: #94a3b8;
}

QPushButton#NavButton {
    background-color: transparent;
    color: #a9b4c9;
    border: none;
    border-radius: 8px;
    text-align: left;
    padding: 10px 14px;
    font-size: 13px;
    font-weight: 500;
}

QPushButton#NavButton:hover {
    background-color: #232938;
    color: #ffffff;
}

QPushButton#NavButton[active="true"] {
    background-color: #2563eb;
    color: #ffffff;
    font-weight: 600;
}

QPushButton {
    background-color: #242b3a;
    color: #e6ebf5;
    border: 1px solid #333c50;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #2d3648;
    border-color: #475569;
}

QPushButton:pressed {
    background-color: #1f2633;
}

QPushButton:disabled {
    color: #5b657a;
    background-color: #1a1f2a;
    border-color: #242a38;
}

QPushButton#PrimaryButton {
    background-color: #2563eb;
    color: #ffffff;
    border: 1px solid #3b82f6;
    font-weight: 600;
}

QPushButton#PrimaryButton:hover {
    background-color: #1d4ed8;
}

QPushButton#DangerButton {
    background-color: #7f1d1d;
    color: #fecaca;
    border: 1px solid #991b1b;
}

QPushButton#DangerButton:hover {
    background-color: #991b1b;
}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit {
    background-color: #141821;
    color: #e6ebf5;
    border: 1px solid #2e3648;
    border-radius: 6px;
    padding: 6px 10px;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #3b82f6;
}

QTableWidget {
    background-color: #161a24;
    alternate-background-color: #1b202d;
    color: #e6ebf5;
    gridline-color: #252c3b;
    border: 1px solid #272e3f;
    border-radius: 8px;
    selection-background-color: #1e3a8a;
    selection-color: #ffffff;
}

QHeaderView::section {
    background-color: #1d2331;
    color: #94a3b8;
    padding: 8px 10px;
    border: none;
    border-bottom: 1px solid #2a3244;
    font-weight: 600;
}

QCheckBox {
    spacing: 8px;
    color: #dbe3f2;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #475569;
    background-color: #141821;
}

QCheckBox::indicator:checked {
    background-color: #2563eb;
    border-color: #3b82f6;
}

QStatusBar {
    background-color: #181c26;
    color: #8b95aa;
    border-top: 1px solid #262c3a;
}

QScrollBar:vertical {
    background: #141821;
    width: 10px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #2f384d;
    border-radius: 5px;
    min-height: 24px;
}
"""


def create_app_icon(size: int = 64) -> QIcon:
    """Render a crisp vector-like SortIt icon (rounded blue gradient badge with folder + sort bars)."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Rounded square gradient background
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#3b82f6"))
    grad.setColorAt(1.0, QColor("#1d4ed8"))
    bg_path = QPainterPath()
    bg_path.addRoundedRect(QRectF(2, 2, size - 4, size - 4), size * 0.22, size * 0.22)
    painter.fillPath(bg_path, grad)

    # Stylized sorting bars in white
    pen = QPen(QColor("#ffffff"))
    pen.setWidthF(size * 0.09)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)

    y1 = size * 0.32
    y2 = size * 0.50
    y3 = size * 0.68
    painter.drawLine(int(size * 0.24), int(y1), int(size * 0.76), int(y1))
    painter.drawLine(int(size * 0.24), int(y2), int(size * 0.62), int(y2))
    painter.drawLine(int(size * 0.24), int(y3), int(size * 0.46), int(y3))

    painter.end()
    return QIcon(pixmap)
