"""Analyse de plusieurs videos a la fois, dans des processus separes.

Les processus fils ne font QUE lire les videos (decodage, Apex, OCR) ; le
processus principal reste seul a ranger les fichiers et a ecrire la reprise
(_PROGRESS.json) et les mesures : le dossier de sortie est le meme que si les
videos avaient ete traitees une par une.

Si les processus ne demarrent pas ou meurent (memoire, antivirus...), le tri
reprend dans le processus principal, une video a la fois.
"""
import multiprocessing
import os
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from time import perf_counter

import perf
from log_setup import get_logger

log = get_logger("sort_workers")

# Mesure sur M4 Pro, 20 videos avec ONNX : 99 s a 1, 60 s a 2, 62 s a 4 pour
# deux fois plus de memoire. Environ 4 Go pour les deux analyses.
WORKERS = 2
MIN_CORES = 8
MIN_RAM_GB = 15       # une machine « 16 Go » en annonce un peu moins
POLL_SECONDS = 0.2    # delai de prise en compte de « Arreter »


def total_ram_gb():
    """Memoire de la machine en Go, ou None si on ne peut pas la connaitre."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "total_page", "avail_page",
                                                      "total_virtual", "avail_virtual", "extended")]
            status = Status(length=ctypes.sizeof(Status))
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return status.total / 1024 ** 3
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except (AttributeError, ValueError, OSError):
        return None


def worker_count(n_videos: int) -> int:
    """Nombre de videos analysees en meme temps. RALLYE_WORKERS force la valeur
    (1 = comme avant)."""
    forced = os.environ.get("RALLYE_WORKERS", "").strip()
    if forced.isdigit():
        wanted = int(forced)
    else:
        ram = total_ram_gb()
        wanted = WORKERS if (os.cpu_count() or 1) >= MIN_CORES and ram and ram >= MIN_RAM_GB else 1
    return max(1, min(wanted, n_videos))


# ── Dans le processus fils ───────────────────────────────────────────────────
_worker = {}


class _WorkerRun:
    """Ce que engine._analyze_video attend d'un traitement, cote fils : les
    messages sont gardes et renvoyes avec le resultat."""

    def __init__(self, output_path):
        self.output_path = output_path
        self.summary = {"stopped": False}
        self.events = []

    def emit(self, event_type, **payload):
        self.events.append({"type": event_type, **payload})


def _init_worker(setup, stop):
    import engine
    run, load = _WorkerRun(setup["output_path"]), perf.Recorder()
    cfg = dict(setup["cfg"])
    with perf.recording(load):
        model, infer_kwargs, ocr, imgsz = setup["loader"](
            setup["model_file"], setup["ocr_choice"], setup["recognition_only"], cfg, run.emit)
    startlist = engine.load_startlist(setup["startlist_path"])
    if startlist:
        run.emit("info", message=f"Liste d'engagés: {len(startlist)} numéros "
                                 f"({'strict' if setup['startlist_strict'] else 'bonus'})")
    imgsz = imgsz or setup["yolo_imgsz"]
    _worker.update(
        stop=stop, output_path=setup["output_path"], sampling=setup["sampling"],
        det={"model": model, "infer_kwargs": infer_kwargs, "imgsz": imgsz,
             "conf": setup["yolo_conf"], "ocr": ocr, "startlist": startlist, "cfg": cfg},
        load_events=run.events,
        session={"modele_yolo": cfg.get("_modele_yolo"), "execution_yolo": cfg.get("_device_yolo"),
                 "moteur_ocr": cfg.get("_moteur_ocr"), "chargement": load.to_dict(),
                 "yolo_imgsz": imgsz})


def _analyze(video_file, base_name):
    import engine
    run, rec = _WorkerRun(_worker["output_path"]), perf.Recorder()
    with perf.recording(rec):
        analysis = engine._analyze_video(run, video_file, base_name, _worker["det"],
                                         _worker["sampling"], _worker["stop"], False)
    return {"analysis": analysis, "stopped": run.summary["stopped"], "events": run.events,
            "perf": (rec.stages, rec.calls, rec.counts, rec.info),
            "session": _worker["session"], "load_events": _worker["load_events"]}


# ── Dans le processus principal ──────────────────────────────────────────────
def run_videos(run, files, setup, workers, out, stop_event) -> list:
    """Analyse `files` a `workers` en parallele et les range. Renvoie les videos
    qui restent a traiter une par une (liste vide si tout s'est bien passe)."""
    import engine
    pending = deque(files)
    running = {}                       # future -> (video, heure de depart)
    position = run.summary["total"] - len(files)    # videos deja faites (reprise)
    started = position
    loaded = False
    context = multiprocessing.get_context("spawn")     # fork + torch/Metal = plantage
    stop = context.Event()
    run.emit("info", message=f"Chargement des modèles : {workers} vidéos à la fois")
    try:
        with ProcessPoolExecutor(workers, mp_context=context, initializer=_init_worker,
                                 initargs=(setup, stop)) as pool:
            try:
                while pending or running:
                    if stop_event is not None and stop_event.is_set():
                        stop.set()
                    while pending and len(running) < workers and not stop.is_set():
                        video = pending[0]
                        future = pool.submit(_analyze, video, run.base_name(video))
                        pending.popleft()
                        started += 1
                        run.emit("video_start", index=started, total=run.summary["total"],
                                 video_name=video.name)
                        running[future] = (video, perf_counter())
                    if not running:
                        break
                    done, _ = wait(running, timeout=POLL_SECONDS, return_when=FIRST_COMPLETED)
                    for future in done:
                        result = future.result()
                        video, t0 = running.pop(future)
                        if not loaded:
                            loaded = True
                            _record_session(run, result)
                        run.on_worker_events(result["events"])
                        if result["stopped"]:
                            continue            # incomplete : refaite a la reprise
                        position += 1
                        rec = perf.Recorder()
                        rec.stages, rec.calls, rec.counts, rec.info = result["perf"]
                        run.media_perf = rec
                        if result["analysis"] is None:
                            run.error(position, video, "Impossible d'ouvrir la video")
                        else:
                            passages, duration = result["analysis"]
                            with perf.recording(rec):
                                perf.note("duree_video_s", round(duration, 3))
                                with perf.stage("rangement"):
                                    status, records, number, n = engine._store_video(
                                        run, video, run.base_name(video), passages, duration, out)
                            run.complete(position, video, t0, status, records, number, n)
                        run.media_perf = None
            finally:
                if running:             # erreur en route : ne pas attendre la fin des videos
                    stop.set()
    except (BrokenProcessPool, OSError, TypeError, AttributeError, ImportError) as exc:
        if not (running or pending):
            raise
        log.exception("Analyse en parallele interrompue")
        run.emit("info", message=f"Analyse en parallèle impossible ({type(exc).__name__}) : "
                                 f"reprise des vidéos une à la fois.")
        return [v for v, _ in running.values()] + list(pending)
    if stop_event is not None and stop_event.is_set():
        run.stop_requested(stop_event)
    return []


def _record_session(run, result):
    """Modele, execution et temps de chargement : connus par les fils seulement."""
    session = dict(result["session"])
    imgsz = session.pop("yolo_imgsz")
    run.session.update(session)
    run.session["parametres"]["yolo_imgsz"] = imgsz
    run.on_worker_events(result["load_events"])
