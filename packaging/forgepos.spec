# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the ForgePOS Windows build (onedir).

Run from the repository root::

    python -m PyInstaller --noconfirm --clean packaging/forgepos.spec

The result is ``dist/ForgePOS/ForgePOS.exe`` plus its bundled runtime. The
Inno Setup script (``packaging/ForgePOS.iss``) packages this folder, and the
same folder can be zipped and copied to another computer (where the activation
screen asks for an e-mailed code on first launch).
"""

from pathlib import Path
import re

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve().parent  # packaging/ -> repository root
INIT_TEXT = (ROOT / "src" / "forgepos" / "__init__.py").read_text(encoding="utf-8")
VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', INIT_TEXT).group(1)

# Lazy imports inside report functions need their full package trees bundled.
datas: list[tuple[str, str]] = []
binaries: list[str] = []
hiddenimports: list[str] = []
for package in ("reportlab", "openpyxl", "PIL"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

# Built-in activation mail sender (fixed recipient, gitignored credential file).
# It must exist locally so release builds can send activation codes without
# any Gmail setup in Settings; it is never committed to Git.
MAIL_CONFIG = ROOT / "config" / "activation_mail.json"
if not MAIL_CONFIG.is_file():
    raise SystemExit(
        "Missing config/activation_mail.json - add the signed built-in activation "
        "mail sender config before building ForgePOS."
    )

# Migrations (project_root()/database/migrations) and static assets are read
# at runtime; project_root() resolves to sys._MEIPASS in the frozen build.
datas += [
    (str(ROOT / "database" / "migrations"), "database/migrations"),
    (str(ROOT / "assets"), "assets"),
    (str(MAIL_CONFIG), "config"),
]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "matplotlib",
        "numpy",
        "pandas",
        "pytest",
        "flask",
        "fitz",
        "pymupdf",
        "IPython",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ForgePOS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "assets" / "icons" / "forgepos.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ForgePOS",
)

print(f"ForgePOS {VERSION} bundled into dist/ForgePOS")
