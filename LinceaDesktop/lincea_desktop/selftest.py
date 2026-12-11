"""Auto-verification de l'app compilee : Lincea.exe --autotest <resultat.json>

Charge tout ce dont l'app a besoin, sans ouvrir de fenetre, et ecrit le
resultat de chaque verification. La CI la lance sur l'exe compile : un module
oublie par PyInstaller (l'erreur classique, invisible avant le premier
lancement chez un client) fait echouer le build au lieu de partir en release.
"""
import importlib
import json
import platform
import subprocess
import sys
import time
import traceback


def _load(*modules):
    """Importe les modules (ce qui suffit a prouver qu'ils sont dans le build)."""
    for name in modules:
        importlib.import_module(name)


def _checks():
    from lincea_desktop import engine_path

    def interface():
        page = engine_path.UI_DIR / "index.html"
        assert page.is_file(), f"{page} absent"
        assert (engine_path.UI_DIR / "fonts" / "Inter.woff2").is_file(), "polices absentes"

    def ffmpeg():
        from fftools import FFMPEG, FFPROBE
        for exe in (FFMPEG, FFPROBE):
            res = subprocess.run([exe, "-version"], capture_output=True, timeout=30)
            assert res.returncode == 0, f"{exe} ne demarre pas"
        return FFMPEG

    def modeles():
        from app_common import MODELS_DIR
        models = sorted(p.name for p in MODELS_DIR.glob("*.pt"))
        assert models, f"aucun modele dans {MODELS_DIR}"
        return models

    def yolo():
        from app_common import MODELS_DIR
        from ultralytics import YOLO
        YOLO(str(sorted(MODELS_DIR.glob("*.pt"))[0]))

    def moteur():
        _load("engine_router", "review_ai", "startlist_parser")   # + engine, rallye_common...

    def ocr():
        _load("paddleocr")
        if sys.platform == "win32" or platform.machine() == "arm64":
            _load("onnxruntime")                       # sinon le tri est 4 fois plus lent
        _load("sort_workers")

    def fenetre():
        _load("webview")
        if sys.platform == "win32":
            # WinForms + WebView2 (pythonnet, DLL Microsoft.Web.WebView2.*)
            _load("webview.platforms.winforms")
        elif sys.platform == "darwin":
            _load("webview.platforms.cocoa")                   # WKWebView (pyobjc)

    def montage():
        from lincea_desktop import montage_engine
        return montage_engine.pick_encoder()

    def carte():
        # Polices de l'interface (woff2) lues par Pillow : sinon la carte du film
        # retomberait sur une police systeme, differente de l'apercu.
        import tempfile
        from pathlib import Path
        from lincea_desktop import card
        names = {card.font("sans", 40, 700).getname()[0], card.font("mono", 40, 700).getname()[0]}
        assert names == {"Inter", "JetBrains Mono"}, f"polices de repli : {names}"
        out = Path(tempfile.mkdtemp()) / "carte.png"
        assert card.render({"rallye": "Test", "numero": "12"}, out, 1920, 1080), "carte non ecrite"
        return sorted(names)

    def remontees():
        from lincea_desktop import discord_sink, site_api
        # Adresse de webhook ecrite par la CI mais invalide (guillemets, adresse
        # incomplete...) : echec, plutot qu'un build qui enverrait au site.
        assert not discord_sink._BUILT_IN or discord_sink.enabled(), \
            "adresse du webhook Discord invalide (secret LINCEA_DISCORD_WEBHOOK)"
        return "salon Discord (bêta)" if discord_sink.enabled() else f"site {site_api.base_url()}"

    def pont():
        _load("lincea_desktop.api", "lincea_desktop.account", "lincea_desktop.reports",
              "lincea_desktop.verify", "lincea_desktop.media_server")

    return [("interface", interface), ("ffmpeg", ffmpeg), ("modeles", modeles), ("moteur", moteur),
            ("yolo", yolo), ("ocr", ocr), ("fenetre", fenetre), ("montage", montage), ("carte", carte),
            ("remontees", remontees), ("pont", pont)]


def run(out_path: str) -> bool:
    results = {}
    for name, fn in _checks():
        t = time.perf_counter()
        try:
            detail = fn()
            results[name] = {"ok": True, "s": round(time.perf_counter() - t, 2), "detail": detail}
        except BaseException as exc:   # un import qui echoue peut lever n'importe quoi
            results[name] = {"ok": False, "erreur": f"{type(exc).__name__}: {exc}",
                             "trace": traceback.format_exc()[-3000:]}
    ok = all(r["ok"] for r in results.values())
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"ok": ok, "frozen": bool(getattr(sys, "frozen", False)), "checks": results},
                  f, ensure_ascii=False, indent=1, default=str)
    return ok
