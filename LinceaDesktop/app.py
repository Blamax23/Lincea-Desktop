"""Lincea Desktop : fenetre native (pywebview) + interface HTML/CSS du site,
branchee sur le moteur de classifier/src.

    python app.py              lance l'application
    LINCEA_DEBUG=1 python app.py   ouvre aussi l'inspecteur web
"""
import os

from lincea_desktop import engine_path

engine_path.setup()

import webview  # noqa: E402

from lincea_desktop.api import Api  # noqa: E402


def main():
    api = Api()
    window = webview.create_window(
        "Lincea", url=str(engine_path.UI_DIR / "index.html"), js_api=api,
        width=1240, height=820, min_size=(1040, 680), background_color="#F4F4F2",
        text_select=True)
    api._window = window
    webview.start(debug=os.environ.get("LINCEA_DEBUG") == "1")


if __name__ == "__main__":
    main()
