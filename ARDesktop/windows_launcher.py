from pathlib import Path
from datetime import datetime
import os
import sys
import traceback


def _resource_root() -> Path:
    # PyInstaller extracts files to _MEIPASS at runtime.
    if hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent


def _show_error(message: str) -> None:
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, message, "Rallye Classifier", 0x10)
    except Exception:
        print(message)


def _log_file() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        log_dir = Path(local_app_data) / "RallyeClassifier"
    else:
        log_dir = Path.home() / ".rallye_classifier"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / "launcher.log"


def _append_log(message: str) -> None:
    path = _log_file()
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now().isoformat(timespec='seconds')}] {message}\n")


def main() -> None:
    root = _resource_root()
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent

    candidates = [
        root / "src" / "app.py",
        exe_dir / "src" / "app.py",
        Path(__file__).resolve().parent / "src" / "app.py",
    ]
    app_path = next((p for p in candidates if p.exists()), candidates[0])
    app_dir = app_path.parent

    _append_log(f"Demarrage launcher - root={root} exe_dir={exe_dir}")
    _append_log(f"Candidats app: {candidates}")

    if not app_path.exists():
        message = f"Fichier introuvable: {app_path}"
        _append_log(message)
        _show_error(message)
        raise SystemExit(1)

    try:
        os.chdir(str(app_dir))
        if str(app_dir) not in sys.path:
            sys.path.insert(0, str(app_dir))

        # In frozen builds, Streamlit can think it's in development mode,
        # which conflicts with explicit server.port/server.address flags.
        os.environ["STREAMLIT_GLOBAL_DEVELOPMENT_MODE"] = "false"

        from streamlit.web import cli as stcli

        url = "http://127.0.0.1:8501"
        _append_log(f"Lancement Streamlit CLI pour {app_path} ({url})")

        sys.argv = [
            "streamlit",
            "run",
            str(app_path),
            "--global.developmentMode=false",
            "--server.headless=false",
            "--server.address=127.0.0.1",
            "--server.port=8501",
            "--server.baseUrlPath=",
            "--browser.serverAddress=127.0.0.1",
            "--browser.serverPort=8501",
            "--browser.gatherUsageStats=false",
        ]
        raise SystemExit(stcli.main())
    except Exception as exc:
        _append_log(f"Erreur au lancement: {exc}")
        _append_log(traceback.format_exc())
        _show_error(f"Erreur au lancement: {exc}\n\nVoir le log: {_log_file()}")
        raise


if __name__ == "__main__":
    main()
