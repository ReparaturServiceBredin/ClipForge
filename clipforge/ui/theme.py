"""Modernes Dark-Theme (Fusion + QSS)."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

ACCENT = "#7C5CFF"
ACCENT_2 = "#00D2A0"
BG = "#121218"
BG_2 = "#1A1A23"
BG_3 = "#23232F"
BORDER = "#2E2E3C"
TEXT = "#E8E8F0"
TEXT_DIM = "#9A9AB0"
DANGER = "#FF5470"

QSS = f"""
* {{ font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 10pt; }}
QMainWindow, QDialog {{ background: {BG}; }}
QWidget {{ color: {TEXT}; }}
QToolTip {{ background: {BG_3}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}
QFrame#Card, QWidget#Card {{ background: {BG_2}; border: 1px solid {BORDER}; border-radius: 10px; }}
QLabel#Title {{ font-size: 15pt; font-weight: 600; }}
QLabel#Subtle {{ color: {TEXT_DIM}; }}
QLabel#Score {{ font-size: 20pt; font-weight: 700; color: {ACCENT_2}; }}
QLabel#DropZone {{ border: 2px dashed {BORDER}; border-radius: 12px; color: {TEXT_DIM}; padding: 18px;
                   background: {BG_2}; font-size: 11pt; }}
QLabel#DropZone[active="true"] {{ border-color: {ACCENT}; color: {TEXT}; background: #1E1A33; }}
QPushButton {{ background: {BG_3}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed {{ background: #2C2C3A; }}
QPushButton:disabled {{ color: #5A5A6A; border-color: #24242E; }}
QPushButton#Primary {{ background: {ACCENT}; border: none; color: white; font-weight: 600; }}
QPushButton#Primary:hover {{ background: #8E72FF; }}
QPushButton#Primary:disabled {{ background: #3A335C; color: #8F8AA8; }}
QPushButton#Danger {{ background: transparent; border: 1px solid {DANGER}; color: {DANGER}; }}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {BG}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 7px;
    selection-background-color: {ACCENT}; }}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {BG_2}; border: 1px solid {BORDER}; selection-background-color: {ACCENT}; }}
QTableView, QTreeView, QListView, QTableWidget {{ background: {BG_2}; alternate-background-color: #1D1D27;
    border: 1px solid {BORDER}; border-radius: 8px; gridline-color: {BORDER};
    selection-background-color: #3A2F7A; selection-color: white; }}
QHeaderView::section {{ background: {BG_3}; color: {TEXT_DIM}; border: none; border-right: 1px solid {BORDER};
    padding: 6px; font-weight: 600; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; background: {BG_2}; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {TEXT_DIM}; padding: 8px 14px; border: none; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QProgressBar {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 6px; height: 14px; text-align: center;
    color: {TEXT}; font-size: 8pt; }}
QProgressBar::chunk {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {ACCENT}, stop:1 {ACCENT_2});
    border-radius: 5px; }}
QSlider::groove:horizontal {{ height: 6px; background: {BG_3}; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: white; width: 14px; margin: -5px 0; border-radius: 7px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; }}
QScrollBar::handle:horizontal {{ background: {BORDER}; border-radius: 5px; min-width: 30px; }}
QMenuBar {{ background: {BG}; }}
QMenuBar::item:selected {{ background: {BG_3}; }}
QMenu {{ background: {BG_2}; border: 1px solid {BORDER}; }}
QMenu::item:selected {{ background: {ACCENT}; }}
QDockWidget::title {{ background: {BG_2}; padding: 6px; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; color: {TEXT_DIM}; }}
QCheckBox::indicator, QTableView::indicator {{ width: 16px; height: 16px; border: 1px solid #55556A;
    border-radius: 4px; background: {BG}; }}
QCheckBox::indicator:checked, QTableView::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT};
    image: none; }}
QCheckBox::indicator:hover, QTableView::indicator:hover {{ border-color: {ACCENT}; }}
QSplitter::handle {{ background: {BG}; }}
QStatusBar {{ background: {BG}; color: {TEXT_DIM}; }}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    for role, col in [
        (QPalette.Window, BG), (QPalette.WindowText, TEXT), (QPalette.Base, BG_2), (QPalette.AlternateBase, BG_3),
        (QPalette.ToolTipBase, BG_3), (QPalette.ToolTipText, TEXT), (QPalette.Text, TEXT), (QPalette.Button, BG_3),
        (QPalette.ButtonText, TEXT), (QPalette.Highlight, ACCENT), (QPalette.HighlightedText, "#FFFFFF"),
        (QPalette.Link, ACCENT_2), (QPalette.PlaceholderText, TEXT_DIM),
    ]:
        pal.setColor(role, QColor(col))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor("#5A5A6A"))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#5A5A6A"))
    app.setPalette(pal)
    app.setStyleSheet(QSS)
