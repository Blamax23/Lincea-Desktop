"""Pont JavaScript -> Python : chaque methode publique de `Api` est appelable
depuis l'interface (window.pywebview.api.<methode>), et renvoie une Promise.

Regles :
- pywebview expose TOUT attribut public : l'etat interne est en `_prive`
  (sinon il tenterait de serialiser la fenetre, le thread, etc.) ;
- les methodes renvoient des types simples (dict, list, str, nombres) ;
- une erreur attendue est renvoyee en {"error": "..."} (affichable tel quel),
  jamais levee.
"""
import base64
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

import licensing
import ai_models
from app_common import detect_machine, PRESETS
from log_setup import get_logger

from . import account, benchmark, cutbench, montage_job, reports, sort_job
from . import training_export   # TEMPORAIRE : recolte des corrections (a retirer en prod)
from .edition import LICENSE_REQUIRED
from .media_server import MediaServer
from .verify import Verifier, VerifyError

log = get_logger("desktop")

SITE_URL = "https://lincea.app"
FLUSH_EVERY = 600   # s : nouvel essai des remontees en attente


def _license_info(lic):
    if lic is None:
        return None
    valid = lic.is_valid()
    return {"valid": valid, "email": lic.email or "", "plan": lic.plan or "",
            "days_left": lic.days_left() if valid else 0,
            "features": list(lic.features or []) if valid else []}


class JavaScriptError(Exception):
    """Erreur non geree remontee par l'interface (window.onerror)."""


class Api:
    def __init__(self):
        self._window = None
        self._job = None
        self._license = licensing.load() if LICENSE_REQUIRED else None
        self._machine = None
        self._machine_ready = threading.Event()
        self._verifier = None
        self._corrections = {}   # TEMPORAIRE : chemin du fichier corrige -> copie de la correction
        self._media = None
        self._flush_now = threading.Event()
        reports.clear_captures()   # captures d'une session precedente, jamais envoyees
        threading.Thread(target=self._detect, daemon=True).start()
        threading.Thread(target=self._flush_loop, daemon=True, name="remontees").start()

    def _detect(self):
        try:
            self._machine = detect_machine()   # importe torch : ~1-2 s, hors fenetre
        except Exception:
            log.exception("Detection de la machine impossible")
            self._machine = {"gpu": "cpu", "preset": "Rapide", "why": "config indéterminée",
                             "ram_gb": 0, "cores": 0}
        self._machine_ready.set()

    def _flush_loop(self):
        """Envoie les remontees en attente (si l'utilisateur a donne son
        accord) au lancement, puis toutes les 10 min ou a la demande."""
        self._flush_now.wait(timeout=5)
        while True:
            self._flush_now.clear()
            try:
                reports.flush(self._license, account.refresh_session)
            except Exception:
                log.exception("Envoi des remontees en attente impossible")
            self._flush_now.wait(timeout=FLUSH_EVERY)

    def _gpu(self):
        self._machine_ready.wait(timeout=10)
        return (self._machine or {}).get("gpu", "cpu")

    # ── Demarrage ──────────────────────────────────────────────────────────
    def bootstrap(self):
        return {
            "license_required": LICENSE_REQUIRED,
            "benchmark": not LICENSE_REQUIRED,      # banc d'essai de Verifier : edition libre seulement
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
            "reports": reports.status(),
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
            self._license = account.login(email or "", password or "")
        except (account.LoginError, licensing.LoginError) as exc:
            return {"error": str(exc)}
        except Exception as exc:
            log.exception("Connexion impossible")
            return {"error": f"Erreur : {exc}"}
        info = _license_info(self._license)
        if not info["valid"]:
            return {"error": "Licence invalide ou expirée."}
        self._flush_now.set()   # remontees faites avant la connexion : maintenant avec le compte
        return {"license": info}

    def logout(self):
        self._license = account.logout()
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
            self._job = sort_job.start_sort(settings or {}, self._gpu(),
                                            (self._machine or {}).get("ram_gb"))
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

    def verify_move(self, rel, target, cause=None):
        res = self._verify_call(lambda v: v.move(rel, target))
        # TEMPORAIRE : copie de la correction pour re-entrainer le modele
        # (cause : « lecture » ou « detection », choisie dans Verifier).
        if "error" not in res and self._verifier is not None:
            stem = training_export.record(self._verifier.root, rel, res["rel"], res["folder"],
                                          cause or "lecture")
            if stem:
                self._corrections[res["rel"]] = stem
        if "error" not in res and self._verifier is not None and not LICENSE_REQUIRED:
            # Banc d'essai (edition libre) : la cause (lecture / detection) reste dans le dossier trie.
            benchmark.record_cause(self._verifier.root, rel, res["rel"], res["folder"], cause or "lecture")
        return res

    def verify_delete(self, rel):
        return self._verify_call(lambda v: v.delete(rel) or {"ok": True})

    def verify_restore(self, rel, folder_rel):
        res = self._verify_call(lambda v: v.restore(rel, folder_rel))
        if "error" not in res:   # TEMPORAIRE : « Annuler » retire aussi la copie
            training_export.forget(self._corrections.pop(rel, None))
            if not LICENSE_REQUIRED and self._verifier is not None:
                benchmark.forget_cause(self._verifier.root, rel)
        return res

    # TEMPORAIRE : dossier des corrections (a transmettre pour l'entrainement)
    def corrections_info(self):
        return {"enabled": training_export.ENABLED, "count": training_export.count(),
                "path": str(training_export.ROOT)}

    def open_corrections(self):
        training_export.ROOT.mkdir(parents=True, exist_ok=True)
        return self.open_folder(str(training_export.ROOT))

    # ── Banc d'essai (edition libre seulement) ─────────────────────────────
    def _bench_call(self, fn):
        if LICENSE_REQUIRED:
            return {"error": "Le banc d'essai est réservé à l'édition libre."}
        if self._verifier is None:
            return {"error": "Ouvre d'abord le dossier trié et corrigé."}
        try:
            return fn(self._verifier.root)
        except benchmark.BenchError as exc:
            return {"error": str(exc)}
        except OSError as exc:
            log.exception("Banc d'essai impossible")
            return {"error": f"Opération impossible : {exc}"}

    def bench_truth(self):
        """Verite = le dossier ouvert (corrige) : ecrit _BANC/verite.csv et resume."""
        return self._bench_call(benchmark.make_truth)

    def bench_pick_run(self, current=""):
        """Choisit un autre tri a comparer (dossier de sortie d'un tri)."""
        path = self.pick_folder(current)
        if not path:
            return None
        return self._bench_call(lambda _root: benchmark.describe_run(path))

    def bench_report(self, candidates):
        """Compare le dossier ouvert (reference) aux tris `candidates` et ecrit le compte rendu."""
        def run(root):
            report = benchmark.build_report(root, candidates)
            return {**benchmark.public(report), **benchmark.save_report(report)}
        return self._bench_call(run)

    # ── Coupe du montage : notes a la main (edition libre seulement) ──────
    def _cut_call(self, fn):
        if LICENSE_REQUIRED:
            return {"error": "La mesure de la coupe est réservée à l'édition libre."}
        if self._verifier is None:
            return {"error": "Ouvre d'abord le dossier trié et corrigé."}
        try:
            return fn(self._verifier.root)
        except cutbench.CutError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            log.exception("Mesure de la coupe impossible")
            return {"error": f"Opération impossible : {exc}"}

    def _cut_public(self, data, root):
        if self._media is None:
            self._media = MediaServer()
        self._media.roots["c"] = Path(root)
        for c in data["clips"]:
            c["url"] = self._media.url(c["rel"], root="c")
        return data

    def cut_open(self, create=False):
        """Echantillon de clips a noter (le cree si `create`)."""
        def run(root):
            data = cutbench.start_set(root) if create else cutbench.load(root)
            return self._cut_public(data, root)
        return self._cut_call(run)

    def cut_mark(self, rel, arrival=None, leave=None, skip=False, tilt=None, engine=None):
        def run(root):
            data = cutbench.mark(root, rel, arrival, leave, skip, tilt, engine)
            return self._cut_public(data, root)
        return self._cut_call(run)

    def cut_evaluate(self):
        """Compare le numero seul et le suivi de la voiture aux notes."""
        def run(root):
            models = {}
            car = montage_job.resolve_car_model()
            if car is not None:
                models["voiture"] = car
            return cutbench.evaluate(root, models)
        return self._cut_call(run)

    def bench_open(self, path):
        """Ouvre un compte rendu ou son dossier (seulement dans ~/Lincea_benchmarks)."""
        if LICENSE_REQUIRED:
            return {"error": "Le banc d'essai est réservé à l'édition libre."}
        target = Path(path).resolve()
        if benchmark.REPORTS_ROOT.resolve() not in target.parents and target != benchmark.REPORTS_ROOT.resolve():
            return {"error": "Chemin hors du dossier des comptes rendus."}
        return self.open_folder(str(target))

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

    def montage_windows(self, payload):
        """Coupe automatique et passage de chaque clip, pour les regler a la
        main (detection si le clip ne vient pas d'un tri : quelques secondes)."""
        p = payload or {}
        try:
            return {"clips": montage_job.plan_windows(p.get("clips") or [], p.get("margin_before"),
                                                      p.get("margin_after"), p.get("intro_max"),
                                                      bool(p.get("car_cut")))}
        except ValueError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            log.exception("Analyse des passages impossible")
            return {"error": f"Analyse impossible : {exc}"}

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
                "name": Path(folder).name, "car_model": montage_job.resolve_car_model() is not None}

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
            self._job = montage_job.start_montage(
                p.get("clips") or [], p.get("metadata") or {}, p.get("output") or "",
                p.get("margin_before", p.get("margin")), p.get("margin_after", p.get("margin")),
                p.get("intro_max"), p.get("mode") or "rapide", p.get("cuts"), bool(p.get("car_cut")))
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

    # ── Signaler un probleme / rapports d'erreur ───────────────────────────
    def report_status(self):
        return reports.status()

    def report_set_consent(self, given):
        st = reports.set_consent(bool(given))
        if st["consent"]:
            self._flush_now.set()
        return st

    def report_set_auto(self, on):
        st = reports.set_auto(bool(on))
        self._flush_now.set()
        return st

    def _feedback(self, form):
        f = form or {}
        category = "suggestion" if f.get("category") == "suggestion" else "probleme"
        lic = self._license
        context = {"category": category, "page": str(f.get("page") or "")[:40],
                   "license": (lic.plan or "valide") if lic and lic.is_valid() else "aucune",
                   "gpu": (self._machine or {}).get("gpu"),
                   "ram": f"{self._machine['ram_gb']} Go" if (self._machine or {}).get("ram_gb") else None}
        ids = [str(i) for i in (f.get("images") or [])][:reports.MAX_IMAGES]
        return str(f.get("message") or ""), context, bool(f.get("attach_log")), ids

    def report_preview(self, form):
        """Ce qui partira si l'utilisateur valide le formulaire."""
        message, context, attach, ids = self._feedback(form)
        return reports.preview(reports.build("feedback", message or "…", context=context),
                               attach, ids)

    def report_send(self, form):
        message, context, attach, ids = self._feedback(form)
        res = reports.submit("feedback", message, context, attach, self._license,
                             account.refresh_session, ids)
        if res["status"] in ("sent", "retry"):
            reports.clear_captures()   # copiees dans la file : le formulaire repart a vide
        return res

    def report_add_image(self, data_url):
        """Capture collee (Ctrl+V / ⌘V), glissee ou choisie : « data:image/...;base64,... »."""
        try:
            head, _, b64 = str(data_url or "").partition(",")
            if not head.startswith("data:image/") or ";base64" not in head:
                raise reports.CaptureError("Seules les images sont acceptées.")
            raw = base64.b64decode(b64, validate=False)
            return {"image": reports.add_capture(raw)}
        except reports.CaptureError as exc:
            return {"error": str(exc)}
        except (ValueError, OSError) as exc:
            log.exception("Capture d'ecran illisible")
            return {"error": f"Capture illisible : {exc}"}

    def report_remove_image(self, image_id):
        reports.remove_capture(str(image_id or ""))
        return {"images": reports.captures()}

    def report_images(self):
        """Captures deja ajoutees (formulaire rouvert)."""
        return {"images": reports.captures()}

    def report_decide(self, item_id, send):
        """Plantage montre au lancement : l'envoyer (maintenant) ou l'oublier."""
        res = reports.decide(str(item_id or ""), bool(send))
        if res["status"] == "approved":
            res = reports.send_now(str(item_id), self._license, account.refresh_session)
        return {**res, "reports": reports.status()}

    def report_ui_error(self, message, stack=""):
        """Erreur JavaScript non geree dans l'interface."""
        err = JavaScriptError(str(message or "Erreur de l'interface")[:500])
        reports.capture(err, kind="error", context={"step": "interface"}, where_hint="app.js",
                        trace=f"JavaScriptError: {message}\n{str(stack or '')[:6000]}")
        return reports.status()
