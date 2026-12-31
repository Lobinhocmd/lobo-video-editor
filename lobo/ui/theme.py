"""Aparência: cores, folha de estilo e ícones desenhados em vetor."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

BG0, BG1, BG2, BG3 = "#121417", "#191c21", "#22262d", "#2d323b"
LINE, TEXT, DIM, FAINT = "#2b3038", "#e8eaed", "#9aa2ad", "#6b7380"
ACCENT, ACCENT_HI, ACCENT_LO = "#f2a93b", "#ffc061", "#5c4320"
OK, ERR, WARN, INFO = "#55b98a", "#e5686a", "#e0b04a", "#6ea8dc"
CLIP = {"video": "#35608f", "image": "#6a51a0", "text": "#9c5240", "shape": "#5a6472", "audio": "#2a7a60"}

QSS = f"""
* {{ font-family: "Segoe UI", "Inter", sans-serif; font-size: 12.5px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#root {{ background: {BG0}; }}
QWidget#panel {{ background: {BG1}; border: 1px solid {LINE}; border-radius: 8px; }}
QWidget#bar {{ background: {BG1}; border-bottom: 1px solid {LINE}; }}
QWidget#status {{ background: {BG1}; border-top: 1px solid {LINE}; }}
QLabel {{ background: transparent; }}
QLabel#dim, QLabel[dim="true"] {{ color: {DIM}; }}
QLabel#h1 {{ font-size: 24px; font-weight: 600; }}
QLabel#h2 {{ font-size: 15px; font-weight: 600; }}
QLabel#section {{ color: {DIM}; font-weight: 600; padding-top: 8px; }}
QLabel#timecode {{ font-family: "Consolas", "Cascadia Mono", monospace; font-size: 15px; color: {ACCENT_HI}; }}
QToolTip {{ background: {BG3}; color: {TEXT}; border: 1px solid {FAINT}; padding: 5px 7px; }}
QPushButton, QToolButton {{ background: {BG2}; border: 1px solid {LINE}; border-radius: 6px; padding: 6px 11px; }}
QPushButton:hover, QToolButton:hover {{ background: {BG3}; border-color: #3d444f; }}
QPushButton:pressed, QToolButton:pressed {{ background: {BG0}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {FAINT}; }}
QPushButton:focus, QToolButton:focus {{ border-color: {ACCENT}; }}
QPushButton:checked, QToolButton:checked {{ background: {ACCENT_LO}; border-color: {ACCENT}; color: {ACCENT_HI}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: #1b1407; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT_HI}; }}
QPushButton#primary:disabled {{ background: {BG3}; border-color: {LINE}; color: {FAINT}; }}
QToolButton#flat, QPushButton#flat {{ background: transparent; border-color: transparent; padding: 5px; }}
QToolButton#flat:hover, QPushButton#flat:hover {{ background: {BG3}; }}
QToolButton#flat:focus {{ border-color: {ACCENT}; }}
QToolButton#flat:checked {{ background: {ACCENT_LO}; }}
QToolButton#nav {{ background: transparent; border: none; border-radius: 6px; padding: 7px 2px; color: {DIM}; font-size: 11px; }}
QToolButton#nav:hover {{ background: {BG2}; color: {TEXT}; }}
QToolButton#nav:checked {{ background: {BG3}; color: {ACCENT_HI}; }}
QPushButton#card {{ text-align: left; padding: 12px 14px; border-radius: 8px; }}
QPushButton#chip {{ padding: 3px 10px; border-radius: 11px; font-size: 12px; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ background: {BG0}; border: 1px solid {LINE};
    border-radius: 5px; padding: 4px 7px; selection-background-color: {ACCENT}; selection-color: #1b1407; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT}; }}
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button, QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{ background: {BG2}; border: 1px solid {FAINT}; selection-background-color: {ACCENT_LO}; outline: none; }}
QCheckBox {{ spacing: 7px; background: transparent; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid {FAINT}; border-radius: 4px; background: {BG0}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QSlider::groove:horizontal {{ height: 4px; background: {BG3}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: #8a6a34; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; background: {TEXT}; }}
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus {{ background: {ACCENT_HI}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 0; }}
QScrollBar::handle {{ background: {BG3}; border-radius: 4px; min-height: 28px; min-width: 28px; margin: 2px; }}
QScrollBar::handle:hover {{ background: #444b57; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QListWidget, QTreeWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ border-radius: 6px; padding: 4px; }}
QListWidget::item:hover, QTreeWidget::item:hover {{ background: {BG2}; }}
QListWidget::item:selected, QTreeWidget::item:selected {{ background: {ACCENT_LO}; color: {TEXT}; }}
QTreeWidget::item {{ padding: 2px 0; }}
QHeaderView::section {{ background: {BG1}; color: {FAINT}; border: none; border-bottom: 1px solid {LINE}; padding: 4px 6px; }}
QProgressBar {{ background: {BG0}; border: 1px solid {LINE}; border-radius: 5px; height: 10px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QAbstractScrollArea::corner {{ background: transparent; border: none; }}
QToolButton::menu-indicator, QPushButton::menu-indicator {{ image: none; width: 0; }}
QMenu {{ background: {BG2}; border: 1px solid {FAINT}; padding: 5px; }}
QMenu::item {{ padding: 6px 26px 6px 14px; border-radius: 4px; }}
QMenu::item:selected {{ background: {ACCENT_LO}; }}
QMenu::item:disabled {{ color: {FAINT}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 6px; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: {ACCENT_LO}; }}
"""

# Ícones em traço, grade 24x24
_P = {
    "beat": '<path d="M3 12h3l2-7 4 14 3-10 2 3h4"/>',
    "more": '<path d="M5 12h.01M12 12h.01M19 12h.01" stroke-width="3.4"/>',
    "play": '<path d="M7 4.5v15l12-7.5z" fill="C"/>', "pause": '<path d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z" fill="C" stroke="none"/>',
    "start": '<path d="M6 5v14M19 5.5v13L9 12z" />', "end": '<path d="M18 5v14M5 5.5v13L15 12z"/>',
    "prev": '<path d="M15 6l-6 6 6 6"/>', "next": '<path d="M9 6l6 6-6 6"/>',
    "undo": '<path d="M8 5L4 9l4 4M4.5 9H14a5.5 5.5 0 010 11h-4"/>', "redo": '<path d="M16 5l4 4-4 4M19.5 9H10a5.5 5.5 0 000 11h4"/>',
    "cut": '<circle cx="6" cy="6.5" r="2.6"/><circle cx="6" cy="17.5" r="2.6"/><path d="M8.2 8L20 18M8.2 16L20 6"/>',
    "split": '<path d="M12 3v18"/><path d="M9 7H4v10h5M15 7h5v10h-5"/>',
    "trash": '<path d="M5 7h14M10 4h4M7 7l1 13h8l1-13M10.5 11v5M13.5 11v5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>', "minus": '<path d="M5 12h14"/>', "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "import": '<path d="M12 4v11M8 11l4 4 4-4M4 16v4h16v-4"/>', "export": '<path d="M12 15V4M8 8l4-4 4 4M4 16v4h16v-4"/>',
    "folder": '<path d="M3 6h6l2 2.5h10V19H3z"/>', "save": '<path d="M5 4h11l3 3v13H5zM8 4v5h7V4M8 20v-6h8v6"/>',
    "media": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 15l5-4 4 3 4-4 5 4"/><circle cx="8.5" cy="9" r="1.2"/>',
    "video": '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M10 9v6l5-3z" fill="C"/>',
    "text": '<path d="M5 6V4.5h14V6M12 4.5V19.5M9 19.5h6"/>', "transition": '<path d="M3 6h8l-4 12H3zM21 6h-6l-4 12h10z"/>',
    "effects": '<path d="M12 3l2.2 6.1L20 11l-5.8 2.2L12 20l-2.2-6.8L4 11l5.8-1.9z"/>',
    "captions": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 11h4M14 11h3M7 15h7"/>',
    "volume": '<path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5zM15.5 9a4.5 4.5 0 010 6M18 6.5a8 8 0 010 11"/>',
    "mute": '<path d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5zM16 9.5l5 5M21 9.5l-5 5"/>',
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
    "eyeoff": '<path d="M4 4l16 16M9.5 5.9A9.6 9.6 0 0112 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 01-3 3.7M6 7.6A16.500 16.500 0 002.500 12S6 18.500 12 18.500a9 9 0 004-.9"/>',
    "lock": '<rect x="5" y="11" width="14" height="9" rx="1.500"/><path d="M8 11V8a4 4 0 018 0v3"/>',
    "unlock": '<rect x="5" y="11" width="14" height="9" rx="1.500"/><path d="M8 11V8a4 4 0 017.500-2"/>',
    "key": '<path d="M12 5l7 7-7 7-7-7z"/>', "keyon": '<path d="M12 5l7 7-7 7-7-7z" fill="C"/>',
    "link": '<path d="M10 14a4 4 0 005.700 0l3-3A4 4 0 0013 5.300l-1.200 1.200M14 10a4 4 0 00-5.700 0l-3 3A4 4 0 0011 18.700l1.200-1.200"/>',
    "copy": '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V4H4v12h4"/>',
    "up": '<path d="M6 15l6-6 6 6"/>', "down": '<path d="M6 9l6 6 6-6"/>', "magnet": '<path d="M5 4h4v8a3 3 0 006 0V4h4v8a7 7 0 01-14 0zM5 8h4M15 8h4"/>',
    "fit": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>', "gear": '<circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.600 5.600l2.100 2.100M16.300 16.300l2.100 2.100M5.600 18.400l2.100-2.100M16.300 7.700l2.100-2.100"/>',
    "new": '<path d="M6 3h8l4 4v14H6zM14 3v4h4M12 11v6M9 14h6"/>', "scroll": '<path d="M12 4v13M7 12l5 5 5-5M5 20h14"/>',
    "camera": '<path d="M3 8h4l2-3h6l2 3h4v11H3z"/><circle cx="12" cy="13" r="3.500"/>', "music": '<path d="M9 18V6l10-2v12"/><circle cx="6.500" cy="18" r="2.500"/><circle cx="16.500" cy="16" r="2.500"/>',
    "shape": '<rect x="4" y="4" width="11" height="11"/><circle cx="15" cy="15" r="5"/>',
}
_cache: dict = {}


def pixmap(name: str, size: int = 18, color: str = TEXT, dpr: float = 2.0) -> QPixmap:
    k = (name, size, color, dpr)
    if k not in _cache:
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.7" '
               f'stroke-linecap="round" stroke-linejoin="round">{_P[name].replace(chr(34) + "C" + chr(34), chr(34) + color + chr(34))}</svg>')
        pm = QPixmap(QSize(int(size * dpr), int(size * dpr)))
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size * dpr, size * dpr))
        p.end()
        pm.setDevicePixelRatio(dpr)
        _cache[k] = pm
    return _cache[k]


def icon(name: str, color: str = TEXT, on: str = ACCENT_HI, size: int = 18) -> QIcon:
    ic = QIcon()
    ic.addPixmap(pixmap(name, size, color), QIcon.Mode.Normal, QIcon.State.Off)
    ic.addPixmap(pixmap(name, size, on), QIcon.Mode.Normal, QIcon.State.On)
    ic.addPixmap(pixmap(name, size, FAINT), QIcon.Mode.Disabled)
    return ic


LOGO = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#1d2127"/>
<path d="M12 12l11 9h18l11-9-3 22-9 12-8 6-8-6-9-12z" fill="#e8eaed"/><path d="M12 12l11 9-6 9zM52 12l-11 9 6 9z" fill="#aab1bb"/>
<path d="M19 30l9 4-1 4-7-3zM45 30l-9 4 1 4 7-3z" fill="#f2a93b"/><path d="M28 45h8l-4 5z" fill="#1d2127"/></svg>"""


def stylesheet() -> str:
    """QSS completo; a marca de seleção e a seta precisam existir como arquivos."""
    from .. import paths
    d = paths.sub("cache", "ui")
    out = QSS
    for name, body, w, col in (("check", '<path d="M5 12.5l4.5 4.500L19 7.500"/>', 3.2, "#1b1407"), ("arrow", '<path d="M6 9l6 6 6-6"/>', 2.4, DIM)):
        f = d / f"{name}.svg"
        f.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{col}" stroke-width="{w}" '
                     f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>', encoding="utf-8")
        u = str(f).replace("\\", "/")
        out += (f'QCheckBox::indicator:checked {{ image: url("{u}"); }}\n' if name == "check"
                else f'QComboBox::down-arrow {{ image: url("{u}"); width: 12px; height: 12px; }}\n')
    return out


def app_icon() -> QIcon:
    ic = QIcon()
    r = QSvgRenderer(QByteArray(LOGO.encode()))
    for s in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(s, s)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r.render(p, QRectF(0, 0, s, s))
        p.end()
        ic.addPixmap(pm)
    return ic
