"""Lincea Desktop : fenetre native (pywebview) + interface HTML/CSS du site,
branchee sur le moteur de classifier/src.

    python app.py              lance l'application
    LINCEA_DEBUG=1 python app.py   ouvre aussi l'inspecteur web
    python app.py --autotest r.json   verifie que tout se charge, sans fenetre
"""
import multiprocessing
import os
import sys

if __name__ == "__main__":
    # Exe compile : les processus d'analyse du tri (sort_workers) relancent
    # l'exe ; sans cet appel, avant tout le reste, ils rouvriraient la fenetre.
    multiprocessing.freeze_support()

from lincea_desktop import engine_path

engine_path.setup()

from lincea_desktop import reports, winsupport  # noqa: E402

reports.install_hooks()   # avant tout le reste : un plantage au demarrage est aussi capte
winsupport.hide_console_windows()   # Windows : pas de console qui clignote a chaque ffmpeg

import webview  # noqa: E402

from lincea_desktop.api import Api  # noqa: E402


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--autotest":   # verification du build (CI)
        from lincea_desktop import selftest
        sys.exit(0 if selftest.run(sys.argv[2]) else 1)
    api = Api()
    window = webview.create_window(
        "Lincea", url=str(engine_path.UI_DIR / "index.html"), js_api=api,
        width=1240, height=820, min_size=(1040, 680), background_color="#F4F4F2",
        text_select=True)
    api._window = window
    webview.start(debug=os.environ.get("LINCEA_DEBUG") == "1")


if __name__ == "__main__":
    main()
