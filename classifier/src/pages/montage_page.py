"""Page "Montage" : import, informations, clips réordonnables, découpe
automatique, export du montage.

Nommé montage_page.py (pas montage.py) pour ne pas entrer en collision
avec le module top-level src/montage.py (logique ffmpeg) qu'il importe.
"""
import queue
import shutil
import threading
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

from log_setup import get_logger
from theme import F_TITLE, F_SECTION, F_MONO
from app_common import CACHE_DIR, MODELS_DIR, fmt_time, make_thumbnail
from montage import build_auto_montage, get_video_duration, VIDEO_EXTENSIONS

log = get_logger("montage_page")

class MontagePage(ctk.CTkFrame):
    """Éditeur de montage : import, infos, clips réordonnables, découpe, export."""
    def __init__(self, master):
        super().__init__(master, fg_color="transparent")
        self.event_queue: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.videos = []          # list de dicts {path,name,duration,start(StringVar),end(StringVar)}
        self.logo_path = ""
        self.selected = None
        self._thumb_refs = []     # garder les CTkImage en vie

        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2)
        self.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(self, text="Créer un montage", font=F_TITLE).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 12))

        # ── Colonne gauche : import + liste des clips ──
        left = ctk.CTkFrame(self)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(1, weight=1)

        imp = ctk.CTkFrame(left, fg_color="transparent")
        imp.grid(row=0, column=0, sticky="ew", padx=10, pady=10)
        imp.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(imp, text="Importer un dossier", command=self._import_folder).grid(row=0, column=0)
        self.folder_label = ctk.CTkLabel(imp, text="Aucun dossier", text_color="gray", anchor="w")
        self.folder_label.grid(row=0, column=1, sticky="w", padx=10)

        self.clip_list = ctk.CTkScrollableFrame(left, label_text="Clips")
        self.clip_list.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self.clip_list.grid_columnconfigure(0, weight=1)

        # ── Colonne droite : infos + aperçu + export ──
        right = ctk.CTkScrollableFrame(self, label_text="Présentation & export")
        right.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        right.grid_columnconfigure(0, weight=1)

        self.meta = {}
        for key, label in [("rallye", "Rallye"), ("date", "Date"),
                           ("pilote", "Pilote"), ("copilote", "Copilote"),
                           ("monteur", "Monteur")]:
            ctk.CTkLabel(right, text=label).pack(anchor="w", padx=12, pady=(6, 0))
            ent = ctk.CTkEntry(right)
            ent.pack(fill="x", padx=12)
            self.meta[key] = ent

        logo_row = ctk.CTkFrame(right, fg_color="transparent")
        logo_row.pack(fill="x", padx=12, pady=8)
        ctk.CTkButton(logo_row, text="Logo…", width=80, command=self._pick_logo).pack(side="left")
        self.logo_label = ctk.CTkLabel(logo_row, text="Aucun logo", text_color="gray")
        self.logo_label.pack(side="left", padx=8)

        ctk.CTkLabel(right, text="Aperçu du clip sélectionné", font=F_SECTION).pack(anchor="w", padx=12, pady=(8, 4))
        self.preview_start = ctk.CTkLabel(right, text="début", fg_color="gray20", height=120)
        self.preview_start.pack(fill="x", padx=12, pady=2)
        self.preview_end = ctk.CTkLabel(right, text="fin", fg_color="gray20", height=120)
        self.preview_end.pack(fill="x", padx=12, pady=2)
        ctk.CTkButton(right, text="Rafraîchir l'aperçu", fg_color="gray30",
                      command=self._refresh_preview).pack(fill="x", padx=12, pady=(4, 8))

        # Montage AUTOMATIQUE : on règle seulement les marges (aucun trim manuel).
        ctk.CTkLabel(right, text="Découpe automatique",
                     font=F_SECTION).pack(anchor="w", padx=12, pady=(8, 2))
        params = ctk.CTkFrame(right, fg_color="transparent")
        params.pack(fill="x", padx=12, pady=(0, 4))
        ctk.CTkLabel(params, text="Marge avant/après · s").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.margin_entry = ctk.CTkEntry(params, width=60)
        self.margin_entry.insert(0, "2")
        self.margin_entry.grid(row=0, column=1, padx=(0, 16))
        ctk.CTkLabel(params, text="Intro max · s").grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.intro_entry = ctk.CTkEntry(params, width=60)
        self.intro_entry.insert(0, "7")
        self.intro_entry.grid(row=0, column=3)
        ctk.CTkLabel(right, text="1er clip : présentation du début jusqu'à l'arrivée de la voiture",
                     text_color="gray", font=("Segoe UI", 11)).pack(anchor="w", padx=12)
        self.generate_btn = ctk.CTkButton(right, text="Générer le montage", height=42,
                                          font=("Segoe UI", 14, "bold"), command=self.generate)
        self.generate_btn.pack(fill="x", padx=12, pady=(6, 4))
        self.mtg_status = ctk.CTkLabel(right, text="", anchor="w", text_color="gray")
        self.mtg_status.pack(fill="x", padx=12)
        self.mtg_log = ctk.CTkTextbox(right, font=F_MONO, height=130)
        self.mtg_log.pack(fill="x", padx=12, pady=(4, 12))
        self.mtg_log.configure(state="disabled")

        self.after(100, self._poll)

    # ── Import ──
    def _import_folder(self):
        d = filedialog.askdirectory()
        if not d:
            return
        folder = Path(d)
        self.folder_label.configure(text=folder.name, text_color="#3a3")
        files = sorted([p for p in folder.iterdir()
                        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS])
        self.videos = []
        for p in files:
            dur = get_video_duration(str(p))
            self.videos.append({"path": str(p), "name": p.name, "duration": dur})
        self.selected = 0 if self.videos else None
        self._rebuild_list()
        self._refresh_preview()

    def _pick_logo(self):
        f = filedialog.askopenfilename(filetypes=[("Images", "*.png *.jpg *.jpeg"), ("Tous", "*.*")])
        if f:
            dest = CACHE_DIR / ("logo" + Path(f).suffix)
            shutil.copy(f, dest)
            self.logo_path = str(dest)
            self.logo_label.configure(text=Path(f).name, text_color="#3a3")

    # ── Liste des clips ──
    def _rebuild_list(self):
        for w in self.clip_list.winfo_children():
            w.destroy()
        for idx, v in enumerate(self.videos):
            row = ctk.CTkFrame(self.clip_list,
                               fg_color=("gray85", "gray25") if idx == self.selected else "transparent")
            row.grid(row=idx, column=0, sticky="ew", pady=2)
            row.grid_columnconfigure(1, weight=1)

            ctk.CTkLabel(row, text=f"{idx + 1}", width=24).grid(row=0, column=0, padx=4)
            name = v["name"] if len(v["name"]) <= 30 else v["name"][:28] + "…"
            lbl = ctk.CTkLabel(row, text=f"{name}  ({fmt_time(v['duration'])})", anchor="w")
            lbl.grid(row=0, column=1, sticky="w")

            arrows = ctk.CTkFrame(row, fg_color="transparent")
            arrows.grid(row=0, column=2, padx=4)
            ctk.CTkButton(arrows, text="▲", width=30, command=lambda i=idx: self._move(i, -1)).pack(side="left", padx=1)
            ctk.CTkButton(arrows, text="▼", width=30, command=lambda i=idx: self._move(i, 1)).pack(side="left", padx=1)

            for widget in (row, lbl):
                widget.bind("<Button-1>", lambda _e, i=idx: self._select(i))

    def _select(self, idx):
        self.selected = idx
        self._rebuild_list()
        self._refresh_preview()

    def _move(self, idx, delta):
        j = idx + delta
        if 0 <= j < len(self.videos):
            self.videos[idx], self.videos[j] = self.videos[j], self.videos[idx]
            if self.selected == idx:
                self.selected = j
            self._rebuild_list()

    def _refresh_preview(self):
        if self.selected is None or not self.videos:
            return
        v = self.videos[self.selected]
        self._thumb_refs = []
        # Protégé : la gestion d'images de CTkLabel peut planter ("pyimage...").
        try:
            ts = make_thumbnail(v["path"], 0.0)
            te = make_thumbnail(v["path"], max(0.0, v["duration"] - 0.3))
            if ts:
                self._thumb_refs.append(ts)
                self.preview_start.configure(image=ts, text="")
            if te:
                self._thumb_refs.append(te)
                self.preview_end.configure(image=te, text="")
        except Exception:
            log.exception("Miniatures indisponibles pour %s", v["path"])

    # ── Génération ──
    def _mlog(self, msg):
        self.mtg_log.configure(state="normal")
        self.mtg_log.insert("end", msg + "\n")
        self.mtg_log.see("end")
        self.mtg_log.configure(state="disabled")

    @staticmethod
    def _resolve_model():
        """Modèle YOLO pour détecter le passage de la voiture (préfère apex/rallye)."""
        models = sorted(MODELS_DIR.glob("*.pt"))
        if not models:
            return None
        for pref in ("apex", "rallye"):
            for m in models:
                if pref in m.stem.lower():
                    return str(m)
        return str(models[0])

    def generate(self):
        if not self.videos:
            self._mlog("Aucune vidéo importée.")
            return
        # Montage AUTO : on ne transmet QUE l'ordre (la découpe est détectée).
        items = [{"path": v["path"]} for v in self.videos]
        metadata = {k: e.get() for k, e in self.meta.items()}
        metadata["logo"] = self.logo_path
        try:
            margin = float(self.margin_entry.get())
        except ValueError:
            margin = 2.0
        try:
            intro_max = float(self.intro_entry.get())
        except ValueError:
            intro_max = 7.0
        model_path = self._resolve_model()
        if not model_path:
            self._mlog("Aucun modèle YOLO dans src/models — requis pour détecter le passage.")
            return
        out = filedialog.asksaveasfilename(defaultextension=".mp4",
                                           initialfile="montage_final.mp4",
                                           filetypes=[("Vidéo MP4", "*.mp4")])
        if not out:
            return

        self.mtg_log.configure(state="normal")
        self.mtg_log.delete("1.0", "end")
        self.mtg_log.configure(state="disabled")
        self.stop_event = threading.Event()
        self.generate_btn.configure(state="disabled")

        def worker():
            try:
                build_auto_montage(items, metadata, out, model_path=model_path,
                                   margin=margin, intro_max=intro_max,
                                   on_event=self.event_queue.put, stop_event=self.stop_event)
            except Exception as exc:
                self.event_queue.put({"type": "fatal", "error": str(exc)})
            finally:
                self.event_queue.put({"type": "all_done"})

        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            while True:
                self._handle(self.event_queue.get_nowait())
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _handle(self, e):
        t = e.get("type")
        if t in ("titled_start", "auto_start"):
            self.mtg_status.configure(text=f"Montage auto de {e.get('total', 0)} clip(s)…")
        elif t in ("titled_step", "auto_step"):
            self._mlog(e.get("message", ""))
        elif t in ("titled_done", "auto_done"):
            if e.get("ok"):
                self.mtg_status.configure(text="Montage terminé ✓", text_color="#3a3")
                self._mlog(f"Export : {e.get('output', '')}")
            else:
                self.mtg_status.configure(text="Échec du montage", text_color="#c44")
        elif t in ("titled_stopped", "auto_stopped"):
            self.mtg_status.configure(text="Arrêté")
        elif t == "montage_error":
            self._mlog(f"ERREUR : {e.get('message', '')}")
        elif t == "fatal":
            self._mlog(f"ERREUR FATALE : {e.get('error', '')}")
        elif t == "all_done":
            self.generate_btn.configure(state="normal")


