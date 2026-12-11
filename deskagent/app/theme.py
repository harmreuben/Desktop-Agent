"""Themes (dark, light and midnight) as one Qt style sheet."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0f1115", "surface": "#171a21", "surface2": "#1e222b", "border": "#2a2f3a",
        "text": "#e6e8ee", "muted": "#9aa3b2", "accent": "#5b8cff", "accent_text": "#ffffff",
        "accent_hover": "#719cff", "success": "#3ccf7f", "warning": "#e8ad44",
        "danger": "#f06a62", "selection": "#27344f",
    },
    "light": {
        "bg": "#f4f5f8", "surface": "#ffffff", "surface2": "#eef0f4", "border": "#d9dde4",
        "text": "#1b1f27", "muted": "#596273", "accent": "#2459d6", "accent_text": "#ffffff",
        "accent_hover": "#1d4cbc", "success": "#13814a", "warning": "#9a6200",
        "danger": "#c62f27", "selection": "#dbe5fb",
    },
    # Deep navy and electric blue, with a console panel (the "Start" page look).
    "midnight": {
        "bg": "#0b1347", "surface": "#111c63", "surface2": "#17247a", "border": "#2b3da6",
        "text": "#eef1ff", "muted": "#a9b6f5", "accent": "#2f8cff", "accent_text": "#ffffff",
        "accent_hover": "#55a2ff", "success": "#4ee39a", "warning": "#ffc44d",
        "danger": "#ff6b6b", "selection": "#2a43c4",
    },
}
# Extra look per theme: gradients for the sidebar and the console panel.
_GRADIENTS = {
    "dark": ("#141824", "#1b2133", "#0c0f16", "#141b2e"),
    "light": ("#ffffff", "#f1f4fb", "#f7f9ff", "#e8eefc"),
    "midnight": ("#0d1658", "#1a1f86", "#0a1250", "#2a1f9a"),
}
CONSOLE_FONT = "Consolas, 'Cascadia Mono', 'Courier New', monospace"


def build_qss(name: str) -> str:
    t = THEMES[name]
    g = _GRADIENTS[name]
    return f"""
    QWidget {{ background: {t['bg']}; color: {t['text']}; font-size: 10pt; }}
    QToolTip {{ background: {t['surface2']}; color: {t['text']}; border: 1px solid {t['border']}; padding: 4px; }}
    QLabel {{ background: transparent; }}
    QLabel#pageTitle {{ font-size: 17pt; font-weight: 600; }}
    QLabel#pageSubtitle, QLabel#muted, QLabel#hint {{ color: {t['muted']}; }}
    QLabel#cardTitle {{ color: {t['muted']}; font-size: 9pt; font-weight: 600; letter-spacing: 0.5px; }}
    QLabel#bigValue {{ font-size: 15pt; font-weight: 600; }}
    QLabel#brand {{ font-size: 14pt; font-weight: 700; padding: 18px 16px 2px 16px; }}
    QLabel#brandSub {{ color: {t['muted']}; font-size: 8.5pt; padding: 0 16px 14px 16px; }}
    QLabel[tone="success"] {{ color: {t['success']}; }}
    QLabel[tone="warning"] {{ color: {t['warning']}; }}
    QLabel[tone="danger"] {{ color: {t['danger']}; }}
    QLabel[tone="neutral"] {{ color: {t['muted']}; }}
    QFrame#card {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 10px; }}
    QFrame#card .QWidget {{ background: transparent; }}
    QFrame#sidebarFrame {{ background: {t['surface']}; border-right: 1px solid {t['border']}; }}
    QListWidget#sidebar {{ background: transparent; border: none; outline: 0; padding: 4px 8px; }}
    QListWidget#sidebar::item {{ padding: 9px 12px; border-radius: 7px; margin: 1px 0; color: {t['muted']}; }}
    QListWidget#sidebar::item:hover {{ background: {t['surface2']}; color: {t['text']}; }}
    QListWidget#sidebar::item:selected {{ background: {t['selection']}; color: {t['text']}; font-weight: 600; }}
    QPushButton {{ background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 7px; padding: 7px 14px; }}
    QPushButton:hover {{ border-color: {t['accent']}; }}
    QPushButton:focus {{ border: 1px solid {t['accent']}; }}
    QPushButton:disabled {{ color: {t['muted']}; background: {t['surface']}; }}
    QPushButton#primary {{ background: {t['accent']}; color: {t['accent_text']}; border: 1px solid {t['accent']}; font-weight: 600; }}
    QPushButton#primary:hover {{ background: {t['accent_hover']}; }}
    QPushButton#primary:disabled {{ background: {t['surface2']}; color: {t['muted']}; border-color: {t['border']}; }}
    QPushButton#danger {{ color: {t['danger']}; }}
    QPushButton#stop {{ background: {t['danger']}; color: #ffffff; border: 1px solid {t['danger']}; font-weight: 700; }}
    QPushButton#stop:hover {{ background: {t['danger']}; border: 2px solid {t['text']}; }}
    QPushButton#danger:hover {{ border-color: {t['danger']}; }}
    QLineEdit, QSpinBox, QComboBox, QPlainTextEdit {{
        background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 7px; padding: 6px 8px;
        selection-background-color: {t['accent']}; selection-color: {t['accent_text']}; }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border: 1px solid {t['accent']}; }}
    QLineEdit:disabled {{ color: {t['muted']}; }}
    QComboBox QAbstractItemView {{ background: {t['surface']}; border: 1px solid {t['border']};
        selection-background-color: {t['selection']}; selection-color: {t['text']}; }}
    QCheckBox, QRadioButton {{ background: transparent; spacing: 8px; }}
    QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; border: 1px solid {t['muted']};
        background: {t['surface2']}; }}
    QCheckBox::indicator {{ border-radius: 4px; }}
    QRadioButton::indicator {{ border-radius: 9px; }}
    QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background: {t['accent']};
        border: 3px solid {t['surface2']}; outline: none; }}
    QCheckBox::indicator:checked {{ border: 1px solid {t['accent']}; image: none; }}
    QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border-color: {t['accent']}; }}
    QCheckBox:disabled, QRadioButton:disabled {{ color: {t['muted']}; }}
    QTableWidget, QListWidget {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 8px;
        gridline-color: {t['border']}; alternate-background-color: {t['surface2']}; }}
    QTableWidget::item:selected, QListWidget::item:selected {{ background: {t['selection']}; color: {t['text']}; }}
    QHeaderView::section {{ background: {t['surface2']}; color: {t['muted']}; border: none;
        border-bottom: 1px solid {t['border']}; padding: 6px 8px; font-weight: 600; }}
    QTabWidget::pane {{ border: none; }}
    QTabBar::tab {{ background: transparent; color: {t['muted']}; padding: 8px 16px; border-bottom: 2px solid transparent; }}
    QTabBar::tab:selected {{ color: {t['text']}; border-bottom: 2px solid {t['accent']}; font-weight: 600; }}
    QTabBar::tab:hover {{ color: {t['text']}; }}
    QSlider::groove:horizontal {{ height: 6px; background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 3px; }}
    QSlider::sub-page:horizontal {{ background: {t['accent']}; border-radius: 3px; }}
    QSlider::handle:horizontal {{ background: {t['text']}; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }}
    QSlider::handle:horizontal:focus {{ background: {t['accent']}; }}
    QScrollArea {{ border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; }}
    QScrollBar::handle:vertical {{ background: {t['border']}; border-radius: 5px; min-height: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
    QStatusBar {{ background: {t['surface']}; color: {t['muted']}; border-top: 1px solid {t['border']}; }}
    QWizard, QWizardPage {{ background: {t['bg']}; }}
    QFrame#sidebarFrame {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {g[0]}, stop:1 {g[1]}); }}
    QFrame#startPage {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {g[2]}, stop:1 {g[3]}); }}
    QFrame#startPage QWidget {{ background: transparent; }}
    QLabel#startTitle {{ color: {t['accent']}; font-size: 20pt; font-weight: 800; letter-spacing: 1px; }}
    QLabel#startMeta {{ color: {t['muted']}; font-family: {CONSOLE_FONT}; font-size: 9.5pt; }}
    QLabel#sectionCaps {{ color: {t['muted']}; font-size: 9pt; font-weight: 700; letter-spacing: 1.5px;
        padding: 10px 2px 4px 2px; }}
    QFrame#startPage QPushButton#quick {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 6px;
        text-align: left; padding: 10px 14px; font-weight: 600; }}
    QFrame#startPage QPushButton#quick:hover, QFrame#startPage QPushButton#quick:focus {{ background: {t['selection']}; border-color: {t['accent']}; }}
    QFrame#startPage QPushButton#quick:disabled {{ color: {t['muted']}; }}
    QFrame#startPage QPushButton#control {{ background: {t['accent']}; color: {t['accent_text']}; border: none; border-radius: 4px;
        text-align: left; padding: 9px 14px; font-weight: 700; }}
    QFrame#startPage QPushButton#control:hover {{ background: {t['accent_hover']}; }}
    QFrame#startPage QFrame#console {{ background: {t['bg']}; border: 2px solid {t['accent']}; border-radius: 2px; }}
    QFrame#startPage QFrame#console QLabel, QLabel#consoleText, QFrame#startPage QLineEdit#consoleInput {{ font-family: {CONSOLE_FONT}; font-size: 11pt; }}
    QFrame#startPage QLineEdit#consoleInput {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 2px;
        padding: 8px; }}
    QFrame#startPage QLineEdit#consoleInput:focus {{ border-color: {t['accent']}; }}
    QFrame#startPage QComboBox#pace {{ background: #8a5cf6; color: #ffffff; border: none; border-radius: 4px; padding: 8px 12px;
        font-weight: 700; }}
    QFrame#startPage QComboBox#pace::drop-down {{ border: none; background: transparent; width: 24px; }}
    """


def apply_theme(app: QApplication, name: str) -> str:
    name = name if name in THEMES else "dark"
    app.setStyle("Fusion")
    t = THEMES[name]
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(t["bg"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(t["text"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(t["surface2"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(t["text"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(t["surface2"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(t["text"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(t["accent"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(t["accent_text"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(t["muted"]))
    app.setPalette(palette)
    app.setStyleSheet(build_qss(name))
    return name
