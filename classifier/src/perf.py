"""Chronometrage par etape et compteurs, pour mesurer ou part le temps
(decodage, Apex, OCR, rangement, ffmpeg...) SANS rien changer aux resultats.

Usage dans le moteur :
    rec = perf.Recorder()
    with perf.recording(rec):            # active pour le thread courant
        with perf.stage("apex"):
            ...
        perf.count("images_apex")

Les temps sont EXCLUSIFS : une etape imbriquee (ex. "ocr" dans "decision")
est retiree du temps de son parent -> la somme des etapes = temps mesure,
sans double compte. Hors d'un `recording`, stage() / count() ne font rien
(cout negligeable) : les tests et les appels isoles ne sont pas concernes.

Stdlib uniquement (comme rallye_common) : importable partout.
"""
import platform
import os
import threading
from contextlib import contextmanager
from time import perf_counter

_local = threading.local()


class Recorder:
    def __init__(self):
        self.stages = {}   # nom -> secondes (exclusives)
        self.calls = {}    # nom -> nombre de passages dans l'etape
        self.counts = {}   # nom -> compteur libre
        self.info = {}     # nom -> valeur descriptive (duree de la video...)
        self._stack = []   # [temps des etapes enfants] par niveau ouvert

    @contextmanager
    def stage(self, name):
        t0 = perf_counter()
        self._stack.append(0.0)
        try:
            yield
        finally:
            child = self._stack.pop()
            dt = perf_counter() - t0
            self.stages[name] = self.stages.get(name, 0.0) + (dt - child)
            self.calls[name] = self.calls.get(name, 0) + 1
            if self._stack:
                self._stack[-1] += dt

    def count(self, name, n=1):
        self.counts[name] = self.counts.get(name, 0) + n

    def to_dict(self):
        return {
            **self.info,
            "etapes_s": {k: round(v, 4) for k, v in sorted(self.stages.items())},
            "appels": dict(sorted(self.calls.items())),
            "compteurs": dict(sorted(self.counts.items())),
        }


def active():
    return getattr(_local, "recorder", None)


@contextmanager
def recording(recorder):
    """Active `recorder` pour le thread courant (et restaure le precedent)."""
    prev = active()
    _local.recorder = recorder
    try:
        yield recorder
    finally:
        _local.recorder = prev


@contextmanager
def _noop():
    yield


def stage(name):
    rec = active()
    return rec.stage(name) if rec is not None else _noop()


def count(name, n=1):
    rec = active()
    if rec is not None:
        rec.count(name, n)


def note(name, value):
    rec = active()
    if rec is not None:
        rec.info[name] = value


def breakdown_line(stages, total=None):
    """'decodage 34 % · apex 41 % · ...' (etapes triees par temps)."""
    total = total or sum(stages.values())
    if not total:
        return ""
    parts = sorted(stages.items(), key=lambda kv: kv[1], reverse=True)
    return " · ".join(f"{k} {v / total * 100:.0f} %" for k, v in parts if v / total >= 0.005)


def environment_info():
    """Machine et logiciel : deux mesures ne se comparent que sur la meme base."""
    info = {
        "systeme": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "processeur": platform.processor() or None,
        "coeurs": os.cpu_count(),
        "python": platform.python_version(),
    }
    try:
        import subprocess
        from pathlib import Path
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, timeout=3, cwd=Path(__file__).resolve().parent)
        if out.returncode == 0:
            info["commit"] = out.stdout.strip()
    except Exception:
        pass  # app compilee / git absent : pas de commit, sans importance
    return info
