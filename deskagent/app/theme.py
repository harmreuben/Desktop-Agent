"""Themes (dark, light and midnight) as one Qt style sheet.

20.0.2: a calmer, more premium look: graphite surfaces, hairline borders, one indigo-to-violet accent, Windows 11's
Segoe UI Variable type, rounded cards, a quiet sidebar with line icons, and tables without grid lines.
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0b0d12", "surface": "#12151c", "surface2": "#181c25", "surface3": "#20252f",
        "border": "#232834", "border2": "#2f3542", "text": "#eceef4", "muted": "#8c94a7", "subtle": "#5f6779",
        "accent": "#7c8cff", "accent2": "#a97bff", "accent_text": "#ffffff", "accent_hover": "#95a2ff",
        "accent_soft": "rgba(124, 140, 255, 0.13)", "success": "#3dd68c", "warning": "#f5b94a",
        "danger": "#f2555a", "danger_soft": "rgba(242, 85, 90, 0.12)", "selection": "rgba(124, 140, 255, 0.16)",
        "sidebar": "#0e1016",
    },
    "light": {
        "bg": "#f5f6fa", "surface": "#ffffff", "surface2": "#f2f4f8", "surface3": "#e9ecf3",
        "border": "#e2e5ed", "border2": "#cfd4df", "text": "#131722", "muted": "#5a6375", "subtle": "#8b93a5",
        "accent": "#4f5bd5", "accent2": "#7b4fdc", "accent_text": "#ffffff", "accent_hover": "#4350c4",
        "accent_soft": "rgba(79, 91, 213, 0.10)", "success": "#13804f", "warning": "#a46300",
        "danger": "#d33d42", "danger_soft": "rgba(211, 61, 66, 0.08)", "selection": "rgba(79, 91, 213, 0.11)",
        "sidebar": "#fbfbfd",
    },
    # Deep navy and electric blue.
    "midnight": {
        "bg": "#0a1140", "surface": "#0f1856", "surface2": "#152067", "surface3": "#1b2878",
        "border": "#22308a", "border2": "#2f40a6", "text": "#eef1ff", "muted": "#a5b2f0", "subtle": "#7383cf",
        "accent": "#3b8cff", "accent2": "#7b6bff", "accent_text": "#ffffff", "accent_hover": "#5aa0ff",
        "accent_soft": "rgba(59, 140, 255, 0.16)", "success": "#4ee39a", "warning": "#ffc44d",
        "danger": "#ff6b6b", "danger_soft": "rgba(255, 107, 107, 0.14)", "selection": "rgba(59, 140, 255, 0.20)",
        "sidebar": "#0b1348",
    },
}
UI_FONT = '"Segoe UI Variable Text", "Segoe UI", "Inter", sans-serif'
DISPLAY_FONT = '"Segoe UI Variable Display", "Segoe UI Semibold", "Segoe UI", "Inter Display", "Inter", sans-serif'
CONSOLE_FONT = '"Cascadia Mono", Consolas, "Courier New", monospace'


def build_qss(name: str) -> str:
    t = THEMES[name]
    grad = f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {t['accent']}, stop:1 {t['accent2']})"
    return f"""
    QWidget {{ background: {t['bg']}; color: {t['text']}; font-family: {UI_FONT}; font-size: 10pt; }}
    QToolTip {{ background: {t['surface3']}; color: {t['text']}; border: 1px solid {t['border2']}; padding: 6px 8px;
        border-radius: 6px; }}
    QLabel {{ background: transparent; }}
    QLabel#pageTitle {{ font-family: {DISPLAY_FONT}; font-size: 21pt; font-weight: 600; }}
    QLabel#pageSubtitle, QLabel#muted, QLabel#hint {{ color: {t['muted']}; }}
    QLabel#subtle {{ color: {t['subtle']}; font-size: 9pt; }}
    QLabel#cardTitle {{ color: {t['muted']}; font-size: 8.5pt; font-weight: 600; letter-spacing: 1.2px; }}
    QLabel#bigValue {{ font-family: {DISPLAY_FONT}; font-size: 15pt; font-weight: 600; }}
    QLabel#kpiValue {{ font-family: {DISPLAY_FONT}; font-size: 25pt; font-weight: 600; }}
    QLabel#kpiLabel {{ color: {t['muted']}; font-size: 9pt; }}
    QLabel#heroTitle {{ font-family: {DISPLAY_FONT}; font-size: 24pt; font-weight: 600; }}
    QLabel#eyebrow {{ color: {t['accent']}; font-size: 8.5pt; font-weight: 700; letter-spacing: 1.6px; }}
    QLabel#brand {{ font-family: {DISPLAY_FONT}; font-size: 13pt; font-weight: 700; }}
    QLabel#brandSub {{ color: {t['subtle']}; font-size: 8.5pt; }}
    QLabel#pill {{ background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 11px;
        padding: 3px 10px; color: {t['muted']}; font-size: 9pt; }}
    QLabel#badge {{ background: {t['surface3']}; border-radius: 6px; padding: 1px 7px; color: {t['muted']};
        font-size: 8.5pt; font-weight: 600; }}
    QLabel#iconBubble {{ background: {t['accent_soft']}; border-radius: 12px; }}
    QLabel[tone="success"] {{ color: {t['success']}; }}
    QLabel[tone="warning"] {{ color: {t['warning']}; }}
    QLabel[tone="danger"] {{ color: {t['danger']}; }}
    QLabel[tone="neutral"] {{ color: {t['muted']}; }}
    QLabel#pill[tone="success"] {{ color: {t['success']}; }}
    QLabel#pill[tone="warning"] {{ color: {t['warning']}; }}
    QLabel#pill[tone="danger"] {{ color: {t['danger']}; }}
    QLabel#kpiValue[tone="warning"] {{ color: {t['warning']}; }}
    QLabel#kpiValue[tone="danger"] {{ color: {t['danger']}; }}
    QFrame#card {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 14px; }}
    QFrame#card .QWidget, QFrame#tile .QWidget, QFrame#hero .QWidget {{ background: transparent; }}
    QFrame#tile {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 14px; }}
    QFrame#hero {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {t['surface']}, stop:1 {t['surface2']});
        border: 1px solid {t['border']}; border-radius: 16px; }}
    QFrame#divider {{ background: {t['border']}; max-height: 1px; min-height: 1px; border: none; }}

    QFrame#sidebarFrame {{ background: {t['sidebar']}; border-right: 1px solid {t['border']}; }}
    QFrame#sidebarFrame .QWidget {{ background: transparent; }}
    QListWidget#sidebar {{ background: transparent; border: none; outline: 0; padding: 2px 10px; }}
    QListWidget#sidebar::item {{ padding: 6px 10px; border-radius: 8px; margin: 0; color: {t['muted']}; }}
    QListWidget#sidebar::item:hover {{ background: {t['surface2']}; color: {t['text']}; }}
    QListWidget#sidebar::item:selected {{ background: {t['selection']}; color: {t['text']}; font-weight: 600; }}
    QListWidget#sidebar::item:disabled {{ background: transparent; color: {t['subtle']}; }}
    QLabel#agentPill {{ background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 10px;
        padding: 8px 10px; color: {t['muted']}; font-size: 9pt; }}

    QPushButton {{ background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 8px;
        padding: 6px 14px; color: {t['text']}; font-weight: 500; min-height: 20px; }}
    QPushButton:hover {{ background: {t['surface3']}; border-color: {t['border2']}; }}
    QPushButton:pressed {{ background: {t['surface2']}; }}
    QPushButton:focus {{ border: 1px solid {t['accent']}; }}
    QPushButton:disabled {{ color: {t['subtle']}; background: {t['surface']}; border-color: {t['border']}; }}
    QPushButton#primary {{ background: {grad}; color: {t['accent_text']}; border: none; font-weight: 600;
        padding: 7px 18px; }}
    QPushButton#primary:hover {{ background: {t['accent_hover']}; }}
    QPushButton#primary:disabled {{ background: {t['surface2']}; color: {t['subtle']}; border: 1px solid {t['border']}; }}
    QPushButton#ghost {{ background: transparent; border: none; color: {t['accent']}; padding: 6px 8px; font-weight: 600; }}
    QPushButton#ghost:hover {{ color: {t['accent_hover']}; background: {t['accent_soft']}; }}
    QPushButton#danger {{ color: {t['danger']}; }}
    QPushButton#danger:hover {{ border-color: {t['danger']}; background: {t['danger_soft']}; }}
    QPushButton#stop {{ background: {t['danger']}; color: #ffffff; border: none; font-weight: 700; border-radius: 10px; }}
    QPushButton#stop:hover {{ background: #ff6b70; }}
    QPushButton#quickCard {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 14px;
        padding: 0; text-align: left; min-height: 124px; }}
    QPushButton#quickCard:hover {{ background: {t['surface2']}; border-color: {t['border2']}; }}
    QPushButton#quickCard:focus {{ border: 1px solid {t['accent']}; }}

    QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
        background: {t['surface2']}; border: 1px solid {t['border']}; border-radius: 8px; padding: 4px 10px;
        min-height: 20px;
        selection-background-color: {t['accent']}; selection-color: {t['accent_text']}; }}
    QLineEdit:hover, QComboBox:hover, QPlainTextEdit:hover {{ border-color: {t['border2']}; }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
        border: 1px solid {t['accent']}; }}
    QLineEdit:disabled {{ color: {t['subtle']}; }}
    QLineEdit#commandBar {{ background: {t['surface']}; border: 1px solid {t['border2']}; border-radius: 14px;
        padding: 14px 18px; font-size: 12pt; }}
    QLineEdit#commandBar:focus {{ border: 1px solid {t['accent']}; }}
    QComboBox::drop-down {{ border: none; width: 26px; }}
    QComboBox QAbstractItemView {{ background: {t['surface']}; border: 1px solid {t['border2']}; border-radius: 8px;
        padding: 4px; selection-background-color: {t['selection']}; selection-color: {t['text']}; outline: 0; }}
    QCheckBox, QRadioButton {{ background: transparent; spacing: 8px; }}
    QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; border: 1px solid {t['border2']};
        background: {t['surface2']}; }}
    QCheckBox::indicator {{ border-radius: 5px; }}
    QRadioButton::indicator {{ border-radius: 9px; }}
    QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background: {t['accent']};
        border: 3px solid {t['surface2']}; outline: none; }}
    QCheckBox::indicator:checked {{ border: 1px solid {t['accent']}; image: none; }}
    QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border-color: {t['accent']}; }}
    QCheckBox:disabled, QRadioButton:disabled {{ color: {t['subtle']}; }}

    QTableWidget, QListWidget, QTreeWidget {{ background: {t['surface']}; border: 1px solid {t['border']};
        border-radius: 12px; gridline-color: transparent; alternate-background-color: {t['surface']};
        outline: 0; }}
    QTableWidget::item {{ padding: 6px 10px; border-bottom: 1px solid {t['border']}; }}
    QListWidget::item {{ padding: 5px 8px; }}
    QTableWidget::item:selected, QListWidget::item:selected {{ background: {t['selection']}; color: {t['text']}; }}
    QTableWidget::item:hover {{ background: {t['surface2']}; }}
    QHeaderView {{ background: transparent; }}
    QHeaderView::section {{ background: {t['surface']}; color: {t['subtle']}; border: none;
        border-bottom: 1px solid {t['border']}; padding: 9px 10px; font-size: 8.5pt; font-weight: 600; }}
    QTableCornerButton::section {{ background: {t['surface']}; border: none; }}
    QFrame#card QTableWidget, QFrame#card QListWidget {{ border: none; background: transparent; }}

    QTabWidget::pane {{ border: none; }}
    QTabBar::tab {{ background: transparent; color: {t['muted']}; padding: 9px 16px; margin-right: 4px;
        border-bottom: 2px solid transparent; }}
    QTabBar::tab:selected {{ color: {t['text']}; border-bottom: 2px solid {t['accent']}; font-weight: 600; }}
    QTabBar::tab:hover {{ color: {t['text']}; }}
    QProgressBar {{ background: {t['surface3']}; border: none; border-radius: 4px; max-height: 8px; min-height: 8px;
        text-align: right; color: transparent; }}
    QProgressBar::chunk {{ background: {grad}; border-radius: 4px; }}
    QSlider::groove:horizontal {{ height: 6px; background: {t['surface3']}; border: none; border-radius: 3px; }}
    QSlider::sub-page:horizontal {{ background: {grad}; border-radius: 3px; }}
    QSlider::handle:horizontal {{ background: #ffffff; width: 16px; height: 16px; margin: -5px 0; border-radius: 8px;
        border: 1px solid {t['border2']}; }}
    QSlider::handle:horizontal:focus {{ border: 2px solid {t['accent']}; }}
    QScrollArea {{ border: none; background: transparent; }}
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {t['border2']}; border-radius: 3px; min-height: 36px; margin: 0 2px; }}
    QScrollBar::handle:vertical:hover {{ background: {t['subtle']}; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: {t['border2']}; border-radius: 3px; min-width: 36px; margin: 2px 0; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; width: 0;
        background: transparent; }}
    QStatusBar {{ background: {t['sidebar']}; color: {t['subtle']}; border-top: 1px solid {t['border']}; font-size: 8.5pt; }}
    QStatusBar QLabel {{ color: {t['subtle']}; }}
    QMenu {{ background: {t['surface']}; border: 1px solid {t['border2']}; border-radius: 8px; padding: 4px; }}
    QMenu::item {{ padding: 6px 18px; border-radius: 5px; }}
    QMenu::item:selected {{ background: {t['selection']}; }}
    QWizard, QWizardPage {{ background: {t['bg']}; }}

    QFrame#startPage {{ background: {t['bg']}; }}
    QFrame#startPage .QWidget {{ background: transparent; }}
    QFrame#startPage QComboBox#pace {{ background: {t['surface2']}; }}
    QFrame#console {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 12px; }}
    QLabel#consoleText {{ font-family: {CONSOLE_FONT}; }}
    """


def apply_theme(app: QApplication, name: str) -> str:
    name = name if name in THEMES else "dark"
    app.setStyle("Fusion")
    t = THEMES[name]
    font = QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Inter"])
    font.setPointSizeF(10)
    font.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
    app.setFont(font)
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(t["bg"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(t["text"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(t["surface2"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(t["surface"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(t["text"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(t["surface2"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(t["text"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(t["accent"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(t["accent_text"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(t["subtle"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(t["surface3"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(t["text"]))
    app.setPalette(palette)
    app.setStyleSheet(build_qss(name))
    app.setProperty("deskagent_theme", name)
    return name


def current_colors() -> dict[str, str]:
    """The colours of the theme in use (for icons drawn in code)."""
    app = QApplication.instance()
    name = app.property("deskagent_theme") if app is not None else None
    return THEMES.get(str(name), THEMES["dark"])
