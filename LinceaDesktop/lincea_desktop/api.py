"""Pont JavaScript -> Python : chaque methode publique de `Api` est appelable
depuis l'interface (window.pywebview.api.<methode>), et renvoie une Promise.

Regles :
- pywebview expose TOUT attribut public : l'etat interne est en `_prive`
  (sinon il tenterait de serialiser la fenetre, le thread, etc.) ;
- les methodes renvoient des types simples (dict, list, str, nombres) ;
- une erreur attendue est renvoyee en {"error": "..."} (affichable tel quel),
  jamais levee.
"""
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

import licensing
import ai_models
from edition import LICENSE_REQUIRED
from app_common import detect_machine, PRESETS
from log_setup import get_logger

from . import montage_job, sort_job
from .media_server import MediaServer
from .verify import Verifier, VerifyError

log = get_logger("desktop")

SITE_URL = "https://lincea.ai"


def _license_info(lic):
    if lic is None:
        return None
    valid = lic.is_valid()
    return {"valid": valid, "email": lic.email or "", "plan": lic.plan or "",
            "days_left": lic.days_left() if valid else 0,
            "features": list(lic.features or []) if valid else []}


class Api:
    def __init__(self):
        self._window = None
        self._job = None
        self._license = licensing.load() if LICENSE_REQUIRED else None
        self._machine = None
        self._machine_ready = threading.Event()
        self._verifier = None
        self._media = None
        threading.Thread(target=self._detect, daemon=True).start()

    def _detect(self):
        try:
            self._machine = detect_machine()   # importe torch : ~1-2 s, hors fenetre
        except Exception:
            log.exception("Detection de la machine impossible")
            self._machine = {"gpu": "cpu", "preset": "Rapide", "why": "config indéterminée",
                             "ram_gb": 0, "cores": 0}
        self._machine_ready.set()

    def _gpu(self):
        self._machine_ready.wait(timeout=10)
        return (self._machine or {}).get("gpu", "cpu")

    # ── Demarrage ──────────────────────────────────────────────────────────
    def bootstrap(self):
        return {
            "license_required": LICENSE_REQUIRED,
            "license": _license_info(self._license),
            "demo_login": LICENSE_REQUIRED and licensing._mode() == "mock",
            "settings": sort_job.load_settings(),
            "first_run": not sort_job.SETTINGS_FILE.exists(),
            "models": sort_job.list_models(),
            "ai_models": ai_models.names(),
            "ai_default": ai_models.default_name(),
            "has_ai_key": sort_job.has_ai_key(),
            "presets": list(PRESETS),
            "site_url": SITE_URL,
            "platform": sys.platform,
        }

    def machine(self):
        """Machine detectee + preregalge recommande (attend la detection)."""
        self._machine_ready.wait(timeout=15)
        m = dict(self._machine or {})
        m["preset_values"] = sort_job.preset_values(m.get("preset", ""))
        return m

    # ── Compte ─────────────────────────────────────────────────────────────
    def login(self, email, password):
        try:
            self._license = licensing.login(email or "", password or "")
        except licensing.LoginError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            log.exception("Connexion impossible")
            return {"error": f"Erreur : {exc}"}
        info = _license_info(self._license)
        if not info["valid"]:
            return {"error": "Licence invalide ou expirée."}
        return {"license": info}

    def logout(self):
        licensing.logout()
        self._license = licensing.License()
        return {"license": _license_info(self._license)}

    # ── Reglages ───────────────────────────────────────────────────────────
    def save_settings(self, settings):
        sort_job.save_settings(settings or {})
        return True

    def models(self):
        return sort_job.list_models()

    def estimate(self, imgsz, mode):
        return sort_job.estimate(self._gpu(), imgsz, mode)

    def preset(self, name):
        return sort_job.preset_values(name)

    def count_media(self, folder, mode):
        return sort_job.count_media(folder, mode)

    # ── Fichiers ───────────────────────────────────────────────────────────
    def pick_folder(self, current=""):
        import webview
        start = current if current and Path(current).is_dir() else str(Path.home())
        res = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=start)
        return res[0] if res else None

    def pick_startlist(self):
        import webview
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN, directory=str(Path.home()),
            file_types=("Liste des engagés (*.csv;*.txt;*.pdf)", "Tous les fichiers (*.*)"))
        if not res:
            return None
        return sort_job.import_startlist(res[0])

    def open_folder(self, path):
        folder = Path(path or "")
        if not folder.exists():
            return {"error": "Dossier introuvable."}
        try:
            if sys.platform == "darwin":
                subprocess.run(["open", str(folder)])
            elif sys.platform == "win32":
                import os
                os.startfile(str(folder))  # noqa: S606
            else:
                subprocess.run(["xdg-open", str(folder)])
        except Exception as exc:
            log.exception("Ouverture du dossier %s impossible", folder)
            return {"error": str(exc)}
        return True

    def open_logs(self):
        """Dossier du journal (~/.rallye_classifier), a joindre au support."""
        from log_setup import LOG_DIR
        return self.open_folder(str(LOG_DIR))

    def open_url(self, path=""):
        """N'ouvre que des pages du site Lincea (jamais une URL arbitraire)."""
        webbrowser.open(SITE_URL + "/" + str(path or "").lstrip("/"))
        return True

    # ── Tri ────────────────────────────────────────────────────────────────
    def start_sort(self, settings):
        if self._job is not None and self._job.running:
            return {"error": "Un traitement est déjà en cours."}
        if LICENSE_REQUIRED and not (self._license and self._license.has("tri")):
            return {"error": "Ta licence ne comprend pas le tri."}
        sort_job.save_settings(settings or {})
        try:
            self._job = sort_job.start_sort(settings or {}, self._gpu())
        except ValueError as exc:
            return {"error": str(exc)}
        return {"ok": True}

    def start_review(self, settings):
        if self._job is not None and self._job.running:
            return {"error": "Un traitement est déjà en cours."}
        try:
            self._job = sort_job.start_review(settings or {})
        except ValueError as exc:
            return {"error": str(exc)}
        return {"ok": True}

    def stop(self):
        if self._job is not None:
            self._job.stop()
        return True

    def poll(self):
        job = self._job
        if job is None:
            return {"running": False, "events": [], "elapsed": 0}
        return {"running": job.running, "kind": job.kind, "events": job.drain(),
                "elapsed": round(job.elapsed(), 1), "output_dir": job.output_dir}

    # ── Verifier ───────────────────────────────────────────────────────────
    def verify_open(self, path):
        """Ouvre un dossier trie : renvoie l'arbre des dossiers."""
        try:
            self._verifier = Verifier(path)
        except VerifyError as exc:
            return {"error": str(exc)}
        if self._media is None:
            self._media = MediaServer()
        self._media.roots["v"] = self._verifier.root
        return self.verify_tree()

    def verify_pick(self, current=""):
        path = self.pick_folder(current)
        return self.verify_open(path) if path else None

    def verify_tree(self):
        if self._verifier is None:
            return {"error": "Aucun dossier ouvert."}
        if not self._verifier.root.is_dir():
            return {"error": "Le dossier ouvert n'existe plus."}
        return {"tree": self._verifier.tree(), "numbers": self._verifier.numbers()}

    def verify_files(self, rel):
        if self._verifier is None:
            return {"error": "Aucun dossier ouvert."}
        try:
            files = self._verifier.files(rel)
        except VerifyError as exc:
            return {"error": str(exc)}
        url = self._media.url
        for f in files:
            f["src"] = url(f["rel"])
            # Vignette : le crop du numero (deja petit), sinon une reduction.
            f["thumb"] = url(f["crop"]) if f["crop"] else url(f["rel"], thumb=True)
            f["crop_src"] = url(f["crop"]) if f["crop"] else None
            f["full_src"] = url(f["full"]) if f["full"] else None
        return {"files": files, "suggested": self._verifier.suggested_for_folder(rel)}

    def verify_move(self, rel, target):
        return self._verify_call(lambda v: v.move(rel, target))

    def verify_delete(self, rel):
        return self._verify_call(lambda v: v.delete(rel) or {"ok": True})

    def verify_restore(self, rel, folder_rel):
        return self._verify_call(lambda v: v.restore(rel, folder_rel))

    def verify_delete_folder(self, rel):
        return self._verify_call(lambda v: v.delete_folder(rel) or {"ok": True})

    def verify_create(self, name):
        return self._verify_call(lambda v: {"name": v.create(name)})

    def verify_open_file(self, rel):
        """Ouvre le fichier dans le lecteur du systeme (formats que l'app ne lit pas)."""
        return self._verify_call(lambda v: self.open_folder(str(v.path(rel))))

    def _verify_call(self, fn):
        if self._verifier is None:
            return {"error": "Aucun dossier ouvert."}
        try:
            res = fn(self._verifier)
        except VerifyError as exc:
            return {"error": str(exc)}
        except OSError as exc:
            log.exception("Operation impossible dans Verifier")
            return {"error": f"Opération impossible : {exc}"}
        if isinstance(res, dict) and "error" not in res:
            res.update(self.verify_tree())
        return res

    # ── Monter ─────────────────────────────────────────────────────────────
    def montage_numbers(self, output_dir):
        return montage_job.numbers_of(output_dir)

    def montage_pick_folder(self, current=""):
        return self.pick_folder(current)

    def montage_clips(self, folder):
        try:
            clips = montage_job.list_clips(folder)
        except ValueError as exc:
            return {"error": str(exc)}
        if self._media is None:
            self._media = MediaServer()
        self._media.roots["m"] = Path(folder)
        for c in clips:
            c["thumb"] = self._media.url(c["name"], thumb=True, root="m")
        return {"clips": clips, "output": montage_job.default_output(folder),
                "name": Path(folder).name}

    def montage_pick_logo(self):
        import webview
        res = self._window.create_file_dialog(
            webview.FileDialog.OPEN, directory=str(Path.home()),
            file_types=("Images (*.png;*.jpg;*.jpeg)", "Tous les fichiers (*.*)"))
        if not res:
            return None
        try:
            return montage_job.import_logo(res[0])
        except OSError as exc:
            return {"error": f"Logo illisible : {exc}"}

    def montage_logo_preview(self, path):
        return montage_job.logo_preview(path)

    def montage_pick_output(self, current):
        import webview
        cur = Path(current or str(Path.home() / "montage.mp4"))
        res = self._window.create_file_dialog(
            webview.FileDialog.SAVE, directory=str(cur.parent if cur.parent.is_dir() else Path.home()),
            save_filename=cur.name, file_types=("Vidéo MP4 (*.mp4)",))
        if not res:
            return None
        return res if isinstance(res, str) else res[0]

    def start_montage(self, payload):
        if self._job is not None and self._job.running:
            return {"error": "Un traitement est déjà en cours."}
        if LICENSE_REQUIRED and not (self._license and self._license.has("montage")):
            return {"error": "Le montage est inclus dans la formule Studio."}
        p = payload or {}
        try:
            self._job = montage_job.start_montage(p.get("clips") or [], p.get("metadata") or {},
                                                  p.get("output") or "", p.get("margin"),
                                                  p.get("intro_max"))
        except ValueError as exc:
            return {"error": str(exc)}
        return {"ok": True}

    def reveal(self, path):
        """Montre le fichier dans le Finder / l'Explorateur."""
        p = Path(path or "")
        if not p.exists():
            return {"error": "Fichier introuvable."}
        try:
            if sys.platform == "darwin":
                subprocess.run(["open", "-R", str(p)])
            elif sys.platform == "win32":
                subprocess.run(["explorer", "/select,", str(p)])
            else:
                subprocess.run(["xdg-open", str(p.parent)])
        except Exception as exc:
            return {"error": str(exc)}
        return True
