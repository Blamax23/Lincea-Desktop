# -*- mode: python ; coding: utf-8 -*-
# Build PyInstaller de Lincea Desktop (Windows) : pyinstaller --noconfirm --clean Lincea.spec
#
# Meme contenu que le build de RallyeClassifier (classifier/build_windows_exe.bat :
# modeles, ffmpeg, YOLO, PaddleOCR, torch...) avec en plus l'interface web
# (ui/), pywebview (WinForms + WebView2) et l'icone Lincea. Partage par
# build_windows.bat et la CI (.github/workflows/build-lincea-desktop.yml).
#
# Attend ffmpeg.exe et ffprobe.exe dans LinceaDesktop\bin (telecharges par le build).
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, copy_metadata

ROOT = Path(SPECPATH)
ENGINE = ROOT.parent / "classifier" / "src"
BIN = ROOT / "bin"

datas = [
    (str(ROOT / "ui"), "ui"),                       # -> _internal/ui (engine_path.UI_DIR)
    (str(ENGINE / "models"), "models"),             # -> app_common.MODELS_DIR
    (str(ENGINE / "assets"), "assets"),
]
binaries = [(str(BIN / "ffmpeg.exe"), "bin"), (str(BIN / "ffprobe.exe"), "bin")]   # -> fftools
hiddenimports = [
    "PIL._tkinter_finder",
    # importes a la demande (dans des fonctions) : listes pour ne rien laisser au hasard
    "engine_router", "engine", "engine_tennis", "montage", "review_ai", "startlist_parser", "ai_models",
    "clr",                                          # pythonnet (pywebview WinForms)
]

for pkg in ("webview", "customtkinter", "ultralytics", "paddleocr", "paddlex", "paddle",
            "torch", "torchvision"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

for dist in ("paddlex", "paddleocr", "paddlepaddle", "beautifulsoup4", "einops", "ftfy", "imagesize",
             "Jinja2", "latex2mathml", "lxml", "opencv-contrib-python", "openpyxl", "premailer",
             "pyclipper", "pypdfium2", "python-bidi", "regex", "safetensors", "scikit-learn", "scipy",
             "sentencepiece", "shapely", "tiktoken", "tokenizers", "pywebview"):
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
    icon=str(ROOT / "assets" / "lincea.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="Lincea")
