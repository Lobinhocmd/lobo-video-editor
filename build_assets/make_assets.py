"""Gera o ícone .ico e as informações de versão do executável."""
import io
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from PySide6.QtCore import QBuffer, QByteArray, QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from lobo import __version__
from lobo.ui.theme import LOGO

app = QGuiApplication(["x", "-platform", "offscreen"])
r = QSvgRenderer(QByteArray(LOGO.encode()))
pngs = []
for s in (16, 24, 32, 48, 64, 128, 256):
    im = QImage(s, s, QImage.Format.Format_ARGB32)
    im.fill(0)
    p = QPainter(im)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p, QRectF(0, 0, s, s))
    p.end()
    b = QBuffer()
    b.open(QBuffer.OpenModeFlag.WriteOnly)
    im.save(b, "PNG")
    pngs.append((s, bytes(b.data())))
out = io.BytesIO()
out.write(struct.pack("<HHH", 0, 1, len(pngs)))
off = 6 + 16 * len(pngs)
for s, d in pngs:
    out.write(struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(d), off))
    off += len(d)
for _, d in pngs:
    out.write(d)
(ROOT / "build_assets" / "lobo.ico").write_bytes(out.getvalue())
v = tuple(int(x) for x in __version__.split(".")) + (0,)
(ROOT / "build_assets" / "version.txt").write_text(f"""VSVersionInfo(ffi=FixedFileInfo(filevers={v}, prodvers={v}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0),
  kids=[StringFileInfo([StringTable('041604B0', [StringStruct('CompanyName', 'Lobo'), StringStruct('FileDescription', 'Lobo Video Editor'),
    StringStruct('FileVersion', '{__version__}'), StringStruct('ProductName', 'Lobo Video Editor'), StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1046, 1200])])])""", encoding="utf-8")
print("ok")
