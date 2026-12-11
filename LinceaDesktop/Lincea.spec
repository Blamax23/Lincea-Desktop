# -*- mode: python ; coding: utf-8 -*-
# Build PyInstaller de Lincea Desktop : pyinstaller --noconfirm --clean Lincea.spec
# Windows : dist\Lincea\Lincea.exe ; macOS : dist/Lincea.app (CI : job build-macos).
#
# Meme contenu que le build de RallyeClassifier (classifier/build_windows_exe.bat :
# modeles, ffmpeg, YOLO, PaddleOCR, torch...) avec en plus l'interface web
# (ui/), pywebview (WinForms + WebView2) et l'icone Lincea. Partage par
# build_windows.bat et la CI (.github/workflows/build-lincea-desktop.yml).
#
# Attend ffmpeg et ffprobe (.exe sous Windows) dans LinceaDesktop/bin (telecharges par le build).
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, copy_metadata

IS_WIN, IS_MAC = sys.platform == "win32", sys.platform == "darwin"
EXT = ".exe" if IS_WIN else ""
ROOT = Path(SPECPATH)
ENGINE = ROOT.parent / "classifier" / "src"
BIN = ROOT / "bin"

datas = [
    (str(ROOT / "ui"), "ui"),                       # -> _internal/ui (engine_path.UI_DIR)
    (str(ENGINE / "models"), "models"),             # -> app_common.MODELS_DIR
    (str(ENGINE / "assets"), "assets"),
]
if (ROOT / "assets" / "car" / "car.pt").is_file():  # suivi de la voiture (montage) : -> _internal/car
    datas.append((str(ROOT / "assets" / "car"), "car"))
binaries = [(str(BIN / f"ffmpeg{EXT}"), "bin"), (str(BIN / f"ffprobe{EXT}"), "bin")]   # -> fftools
hiddenimports = [
    "PIL._tkinter_finder",
    # importes a la demande (dans des fonctions) : listes pour ne rien laisser au hasard
    "engine_router", "engine", "sort_workers", "engine_tennis", "montage", "review_ai", "startlist_parser", "ai_models",
] + (["clr"] if IS_WIN else []) + (["Foundation"] if IS_MAC else [])   # pythonnet (WinForms) ; pyobjc (awake.py)

for pkg in ("webview", "customtkinter", "ultralytics", "paddleocr", "paddlex", "paddle",
            "torch", "torchvision", "onnxruntime"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

for dist in ("paddlex", "paddleocr", "paddlepaddle", "beautifulsoup4", "einops", "ftfy", "imagesize",
             "Jinja2", "latex2mathml", "lxml", "opencv-contrib-python", "openpyxl", "premailer",
             "pyclipper", "pypdfium2", "python-bidi", "regex", "safetensors", "scikit-learn", "scipy",
             "sentencepiece", "shapely", "tiktoken", "tokenizers", "pywebview", "onnxruntime"):
    datas += copy_metadata(dist)

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ENGINE), str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Lincea",
    console=False,                                  # app fenetree (equivalent --windowed)
    icon=None if IS_MAC else str(ROOT / "assets" / "lincea.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="Lincea")

if IS_MAC:
    # Lincea.app, non signee (signature ad hoc faite par la CI) : les Mac Apple Silicon
    # refusent un binaire sans aucune signature.
    found = re.search(r'APP_VERSION = "([^"]+)"', (ROOT / "lincea_desktop" / "version.py").read_text(encoding="utf-8"))
    short = found.group(1) if found and re.fullmatch(r"\d+\.\d+\.\d+", found.group(1)) else "0.0.0"
    app = BUNDLE(
        coll,
        name="Lincea.app",
        icon=str(ROOT / "assets" / "lincea.icns"),
        bundle_identifier="app.lincea.desktop",
        info_plist={
            "CFBundleDisplayName": "Lincea",
            "CFBundleShortVersionString": short,
            "CFBundleVersion": short,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
            "NSHumanReadableCopyright": "Lincea",
        },
    )
