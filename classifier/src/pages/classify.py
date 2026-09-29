"""Page "Classer" : réglages du tri (vidéos/photos), lancement, suivi en
direct, compte rendu de fin de run.
"""
import os
import re
import sys
import time
import queue
import shutil
import threading
import subprocess
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

import ai_models
from engine_router import run_pipeline_for_model
from log_setup import get_logger
from theme import F_TITLE, F_SECTION, F_MONO, _MONO, BRAND_RED, MUTED_HOVER
from widgets import outline_button, collapsible, path_row
from rallye_common import load_startlist
from app_common import (MODELS_DIR, CACHE_DIR, PRESETS, detect_machine, load_timing_stats,
                        save_timing_stats, human_duration, KeepAwake,
                        _BASE_SEC, _OCR_FACTOR)

log = get_logger("app_ctk")

MODE_VIDEO = "Vidéos"
MODE_PHOTO = "Photos"
# Par mode : (titre, libellé du dossier d'entrée, bouton, unité, valeur moteur, aide)
MODES = {
    MODE_VIDEO: ("Classer les vidéos", "Vidéos en entrée", "Démarrer le tri", "vidéo", "video",
                 "Chaque vidéo est rangée dans le dossier de son numéro."),
    MODE_PHOTO: ("Classer les photos", "Photos en entrée", "Démarrer le tri photo", "photo", "photo",
                 "Chaque photo est rangée dans le dossier de son numéro."),
}

class ClassifyPage(ctk.CTkFrame):
    """Page de tri des vidéos."""
    def __init__(self, master):
        super().__init__(master, fg_color="transparent")
        self.event_queue: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self._timer_running = False
        self._t0 = 0.0
        self._keep_awake = KeepAwake()
        self._gpu = "cpu"
        self._run_sig = ""
        self._last_summary = None
        self._last_output_dir = None

        self.grid_columnconfigure(0, weight=0, minsize=560)  # colonne réglages
        self.grid_columnconfigure(1, weight=1)               # colonne exécution / logs
        self.grid_rowconfigure(2, weight=1)

        self.page_title = ctk.CTkLabel(self, text="Classer les vidéos", font=F_TITLE)
        self.page_title.grid(row=0, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 12))

        # Sélecteur de média : bien visible (pas caché dans les réglages), il
        # change radicalement ce qui est pertinent d'afficher en dessous.
        mode_row = ctk.CTkFrame(self, fg_color="transparent")
        mode_row.grid(row=1, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 14))
        self.media_mode = ctk.CTkSegmentedButton(mode_row, values=list(MODES),
                                                 command=self._set_media_mode)
        self.media_mode.set(MODE_VIDEO)
        self.media_mode.grid(row=0, column=0)
        self.mode_hint = ctk.CTkLabel(mode_row, text=MODES[MODE_VIDEO][5], text_color="gray",
                                      font=("Segoe UI", 11))
        self.mode_hint.grid(row=0, column=1, padx=(12, 0))

        # ════════ COLONNE GAUCHE — réglages (défilables) + Démarrer ════════
        left = ctk.CTkFrame(self, fg_color="transparent")
        left.grid(row=2, column=0, sticky="nsew", padx=(0, 12))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(0, weight=1)

        settings = ctk.CTkScrollableFrame(left)
        settings.grid(row=0, column=0, sticky="nsew")
        settings.grid_columnconfigure(0, weight=1)

        # ── Entrées / sorties + modèle ──
        io = ctk.CTkFrame(settings, fg_color="transparent")
        io.grid(row=0, column=0, sticky="ew")
        io.grid_columnconfigure(1, weight=1)
        self.input_entry = path_row(self, io, 0, "Vidéos en entrée", label_attr="input_label")
        self.output_entry = path_row(self, io, 1, "Dossier de sortie")
        ctk.CTkLabel(io, text="Modèle").grid(row=2, column=0, sticky="w", padx=12, pady=6)
        mrow = ctk.CTkFrame(io, fg_color="transparent")
        mrow.grid(row=2, column=1, columnspan=2, sticky="ew", padx=12, pady=6)
        mrow.grid_columnconfigure(0, weight=1)
        self.model_menu = ctk.CTkOptionMenu(mrow, values=["aucun"],
                                            command=lambda _=None: self._update_estimate())
        self.model_menu.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        outline_button(mrow, "Actualiser", self._refresh_models, width=90).grid(row=0, column=1)
        self.estimate_label = ctk.CTkLabel(io, text="", text_color="gray",
                                           font=("Segoe UI", 11), anchor="w")
        self.estimate_label.grid(row=3, column=0, columnspan=3, sticky="w", padx=12, pady=(0, 6))

        # ═══ BLOC 1 — Paramètres principaux (toujours visibles) ═══
        b1 = ctk.CTkFrame(settings, fg_color=("gray92", "gray17"))
        b1.grid(row=1, column=0, sticky="ew", pady=(6, 8))
        b1.grid_columnconfigure(3, weight=1)
        ctk.CTkLabel(b1, text="Paramètres principaux", font=F_SECTION).grid(
            row=0, column=0, columnspan=4, sticky="w", padx=12, pady=(8, 6))

        self._fps_label = ctk.CTkLabel(b1, text="Images analysées / seconde")
        self._fps_label.grid(row=1, column=0, sticky="w", padx=(12, 6), pady=4)
        self.target_fps = ctk.CTkEntry(b1, width=70)
        self.target_fps.insert(0, "0")
        self.target_fps.grid(row=1, column=1, sticky="w", pady=4)
        self._fps_hint = ctk.CTkLabel(b1, text="0 = automatique · essaie 12–15 en 50 fps",
                                      text_color="gray", font=("Segoe UI", 11))
        self._fps_hint.grid(row=1, column=2, columnspan=2, sticky="w", padx=(8, 12))

        self.video_output = ctk.BooleanVar(value=True)
        self.move_video = ctk.BooleanVar(value=False)
        self.resume = ctk.BooleanVar(value=True)
        self.video_output_cb = ctk.CTkCheckBox(b1, text="Ranger les vidéos", variable=self.video_output)
        self.video_output_cb.grid(row=2, column=0, columnspan=2, sticky="w", padx=12, pady=4)
        self.move_cb = ctk.CTkCheckBox(b1, text="Déplacer au lieu de copier", variable=self.move_video)
        self.move_cb.grid(row=3, column=0, columnspan=2, sticky="w", padx=12, pady=4)
        ctk.CTkCheckBox(b1, text="Reprendre si interrompu", variable=self.resume).grid(
            row=2, column=2, columnspan=2, sticky="w", padx=4, pady=4)

        # Sous-bloc "Liste des engagés" : separe visuellement du reste (ligne +
        # petit intitule) tout en restant dans le meme compartiment (b1).
        ctk.CTkFrame(b1, height=1, fg_color=("gray75", "gray30")).grid(
            row=4, column=0, columnspan=4, sticky="ew", padx=12, pady=(10, 8))
        ctk.CTkLabel(b1, text="LISTE DES ENGAGÉS", text_color="gray",
                     font=("Segoe UI", 11, "bold")).grid(
            row=5, column=0, columnspan=4, sticky="w", padx=12, pady=(0, 4))

        self.startlist_path = ""
        self.startlist_strict = ctk.BooleanVar(value=False)
        ctk.CTkButton(b1, text="Liste des engagés…", width=150,
                      command=self._pick_startlist).grid(row=6, column=0, columnspan=2,
                                                         sticky="w", padx=12, pady=4)
        self.startlist_label = ctk.CTkLabel(b1, text="Aucune liste", text_color="gray")
        self.startlist_label.grid(row=6, column=2, sticky="w", padx=4, pady=4)
        outline_button(b1, "Retirer", self._clear_startlist, width=70).grid(
            row=6, column=3, sticky="w", pady=4)
        ctk.CTkCheckBox(b1, text="Mode strict",
                        variable=self.startlist_strict).grid(
            row=7, column=0, columnspan=4, sticky="w", padx=12, pady=(0, 12))

        # ═══ BLOC 2 — Paramètres avancés (replié) ═══
        self.adv_btn, self.adv_frame = collapsible(settings, "Paramètres avancés")
        self.adv_btn.grid(row=2, column=0, sticky="ew", pady=(0, 2))
        self.adv_frame.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self.adv_frame.grid_remove()
        ctk.CTkLabel(self.adv_frame, text="Selon la puissance de ta machine.",
                     text_color="gray", font=("Segoe UI", 11)).grid(
            row=0, column=0, columnspan=6, sticky="w", padx=10, pady=(8, 4))

        self.adv_fields = {}
        self._adv_widgets = {}  # cle -> (label, champ), pour masquer en mode photo
        adv_specs = [
            ("yolo_imgsz", "Résolution YOLO", "960"),
            ("top_k_candidates", "Crops lus / passage", "30"),
            ("yolo_conf", "Confiance YOLO min", "0.20"),
            ("ocr_min_confidence", "Confiance OCR min", "0.20"),
            ("sharpness_min", "Netteté min", "15"),
            ("min_distinct_frames", "Images mini (fiable)", "2"),
        ]
        for i, (key, label, default) in enumerate(adv_specs):
            r = 1 + i // 2
            c = (i % 2) * 3
            lbl = ctk.CTkLabel(self.adv_frame, text=label)
            lbl.grid(row=r, column=c, sticky="w", padx=(10, 4), pady=4)
            e = ctk.CTkEntry(self.adv_frame, width=70)
            e.insert(0, default)
            e.grid(row=r, column=c + 1, sticky="w", pady=4)
            self.adv_fields[key] = (e, default)
            self._adv_widgets[key] = (lbl, e)

        preset_row = ctk.CTkFrame(self.adv_frame, fg_color="transparent")
        preset_row.grid(row=4, column=0, columnspan=6, sticky="w", padx=10, pady=(10, 2))
        ctk.CTkLabel(preset_row, text="Préréglages :").grid(row=0, column=0, padx=(0, 6))
        for i, nm in enumerate(("Rapide", "Équilibré", "Précis")):
            outline_button(preset_row, nm, lambda n=nm: self._apply_preset(n),
                           width=92).grid(row=0, column=1 + i, padx=3)
        outline_button(preset_row, "Auto-détection", self._auto_detect, width=120).grid(
            row=0, column=4, padx=(12, 0))
        self.detect_label = ctk.CTkLabel(self.adv_frame, text="", text_color="gray",
                                         font=("Segoe UI", 11))
        self.detect_label.grid(row=5, column=0, columnspan=6, sticky="w", padx=10, pady=(2, 8))

        ctk.CTkLabel(self.adv_frame, text="Optimisations vitesse",
                     font=("Segoe UI", 11, "bold")).grid(
            row=6, column=0, columnspan=6, sticky="w", padx=10, pady=(6, 0))
        self.early_accept = ctk.BooleanVar(value=False)
        self.fast_variants = ctk.BooleanVar(value=False)
        self.enable_detection = ctk.BooleanVar(value=False)  # reconnaissance seule par défaut
        self.debug = ctk.BooleanVar(value=False)
        self._early_cb = ctk.CTkCheckBox(self.adv_frame, variable=self.early_accept,
                                         text="Arrêt anticipé")
        self._early_cb.grid(row=7, column=0, columnspan=6, sticky="w", padx=14, pady=2)
        ctk.CTkCheckBox(self.adv_frame, variable=self.fast_variants,
                        text="Variantes OCR réduites").grid(
            row=8, column=0, columnspan=6, sticky="w", padx=14, pady=2)
        ctk.CTkCheckBox(self.adv_frame, variable=self.enable_detection,
                        text="Activer la détection OCR").grid(
            row=9, column=0, columnspan=6, sticky="w", padx=14, pady=2)
        ctk.CTkCheckBox(self.adv_frame, variable=self.debug,
                        text="Mode diagnostic").grid(
            row=10, column=0, columnspan=6, sticky="w", padx=14, pady=(2, 8))

        # ═══ BLOC 3 — Multi-passages (replié) ═══
        self.mp_btn, self.mp_frame = collapsible(settings, "Plusieurs voitures par vidéo (multi-passages)")
        self.mp_btn.grid(row=4, column=0, sticky="ew", pady=(0, 2))
        self.mp_frame.grid(row=5, column=0, sticky="ew", pady=(0, 10))
        self.mp_frame.grid_remove()
        # Par défaut : une vidéo = une voiture (cas le plus courant).
        self.multi_passage = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(self.mp_frame, text="Détecter plusieurs voitures dans une même vidéo",
                        variable=self.multi_passage).grid(
            row=0, column=0, columnspan=4, sticky="w", padx=12, pady=(10, 2))
        ctk.CTkLabel(self.mp_frame, justify="left", anchor="w", wraplength=500,
                     text_color="gray", font=("Segoe UI", 11),
                     text="Chaque voiture reçoit son propre clip dans le dossier de son "
                          "numéro. Une vidéo avec une seule voiture est rangée entière.").grid(
            row=1, column=0, columnspan=4, sticky="w", padx=12, pady=(0, 6))
        ctk.CTkLabel(self.mp_frame, text="Écart entre passages · s").grid(
            row=2, column=0, sticky="w", padx=(12, 6), pady=4)
        self.passage_gap = ctk.CTkEntry(self.mp_frame, width=70)
        self.passage_gap.insert(0, "2.0")
        self.passage_gap.grid(row=2, column=1, sticky="w", pady=4)
        ctk.CTkLabel(self.mp_frame, text="Images mini par passage").grid(
            row=2, column=2, sticky="w", padx=(18, 6), pady=4)
        self.passage_min_frames = ctk.CTkEntry(self.mp_frame, width=70)
        self.passage_min_frames.insert(0, "2")
        self.passage_min_frames.grid(row=2, column=3, sticky="w", pady=4)
        ctk.CTkLabel(self.mp_frame, text="Marge des clips · s").grid(
            row=3, column=0, sticky="w", padx=(12, 6), pady=(4, 12))
        self.video_margin = ctk.CTkEntry(self.mp_frame, width=70)
        self.video_margin.insert(0, "5.0")
        self.video_margin.grid(row=3, column=1, sticky="w", pady=(4, 12))

        # ═══ BLOC 4 — Review IA ═══
        review_block = ctk.CTkFrame(settings, fg_color=("gray92", "gray17"))
        review_block.grid(row=6, column=0, sticky="ew", pady=(0, 4))
        review_block.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(review_block, text="Review IA",
                     font=F_SECTION).grid(row=0, column=0, columnspan=2, sticky="w",
                                          padx=12, pady=(8, 4))
        self.review_after = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(review_block, text="Lancer la review IA automatiquement après le tri",
                        variable=self.review_after).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 6))
        ctk.CTkLabel(review_block, text="Modèle IA").grid(row=2, column=0, sticky="w", padx=12, pady=(0, 4))
        self.review_model_menu = ctk.CTkOptionMenu(review_block, width=200,
                                                   values=ai_models.names())
        self.review_model_menu.set(ai_models.default_name())
        self.review_model_menu.grid(row=2, column=1, sticky="w", padx=(0, 12), pady=(0, 4))
        self.review_note = ctk.CTkLabel(review_block, text="", text_color="gray",
                                        font=("Segoe UI", 11), anchor="w")
        self.review_note.grid(row=3, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 10))

        # ── Démarrer / Arrêter (sous la colonne réglages, toujours visibles) ──
        runbtns = ctk.CTkFrame(left, fg_color="transparent")
        runbtns.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        runbtns.grid_columnconfigure(0, weight=1)
        self.start_btn = ctk.CTkButton(runbtns, text="Démarrer le tri", height=44,
                                       font=("Segoe UI", 15, "bold"), command=self.start)
        self.start_btn.grid(row=0, column=0, sticky="ew")
        self.stop_btn = ctk.CTkButton(runbtns, text="Arrêter", height=44, width=120,
                                      fg_color="transparent", border_width=1,
                                      border_color=BRAND_RED, text_color=BRAND_RED,
                                      hover_color=MUTED_HOVER, state="disabled", command=self.stop)
        self.stop_btn.grid(row=0, column=1, padx=(8, 0))

        # ════════ COLONNE DROITE — exécution + logs ════════
        right = ctk.CTkFrame(self)
        right.grid(row=2, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(4, weight=1)

        head = ctk.CTkFrame(right, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="Exécution", font=F_SECTION).grid(row=0, column=0, sticky="w")
        self.timer_label = ctk.CTkLabel(head, text="00:00", anchor="e", font=(_MONO, 14, "bold"))
        self.timer_label.grid(row=0, column=1, sticky="e")

        self.progress = ctk.CTkProgressBar(right)
        self.progress.set(0)
        self.progress.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))
        self.status = ctk.CTkLabel(right, text="Prêt", anchor="w")
        self.status.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 6))

        sec = ctk.CTkFrame(right, fg_color="transparent")
        sec.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 6))
        sec.grid_columnconfigure((0, 1), weight=1)
        outline_button(sec, "Vérifier ce dossier", self._goto_review).grid(
            row=0, column=0, sticky="ew", padx=(0, 4))
        self.review_btn = outline_button(sec, "Lancer la review IA", self._run_review_standalone)
        self.review_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        self.log_box = ctk.CTkTextbox(right, font=F_MONO)
        self.log_box.grid(row=4, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.log_box.configure(state="disabled")

        self._refresh_models()
        self._auto_detect()  # pré-règle les paramètres selon la machine au lancement
        self._refresh_review_note()
        self.after(100, self._poll)

    def _set_media_mode(self, value):
        """Bascule Vidéos / Photos : masque les réglages qui n'ont de sens
        que pour des vidéos (multi-passages, cadence d'analyse, rangement)."""
        is_photo = value == MODE_PHOTO
        title, input_label, start_text, _unit, _engine, hint = MODES[value]
        self.page_title.configure(text=title)
        self.input_label.configure(text=input_label)
        self.start_btn.configure(text=start_text)
        self.mode_hint.configure(text=hint)

        # Réglages propres au vote multi-images de la vidéo : sans effet sur
        # une photo (décision par accord entre variantes, voir engine).
        video_only = [w for key in ("top_k_candidates", "min_distinct_frames")
                      for w in self._adv_widgets[key]] + [self._early_cb]
        for w in video_only:
            if is_photo:
                w.grid_remove()
            else:
                w.grid()

        if is_photo:
            self.mp_btn.force_close()
            self.mp_btn.grid_remove()
            self.mp_frame.grid_remove()
            self._fps_label.grid_remove()
            self.target_fps.grid_remove()
            self._fps_hint.grid_remove()
            self.video_output_cb.grid_remove()
            self.move_cb.grid(row=2, column=0, columnspan=2, sticky="w", padx=12, pady=4)
        else:
            self.mp_btn.grid()
            self._fps_label.grid()
            self.target_fps.grid()
            self._fps_hint.grid()
            self.video_output_cb.grid()
            self.move_cb.grid(row=3, column=0, columnspan=2, sticky="w", padx=12, pady=4)
        self._update_estimate()

    def _has_gemini_key(self) -> bool:
        # La clé IA est fournie par l'abonnement (backend/.env), pas par l'utilisateur.
        return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))

    def _refresh_review_note(self):
        if self._has_gemini_key():
            self.review_note.configure(text="Incluse dans l'abonnement", text_color="#3a8a52")
        else:
            self.review_note.configure(text="Indisponible — aucune clé IA configurée",
                                       text_color="gray")

    def _apply_review_model(self):
        """Applique le modèle IA choisi. La clé est fournie par l'abonnement."""
        os.environ["GEMINI_MODEL"] = ai_models.id_for(self.review_model_menu.get())

    def _goto_review(self):
        """Bascule sur la page Vérifier avec le dossier de sortie déjà renseigné."""
        out = self.output_entry.get().strip()
        if not out:
            self.status.configure(text="Renseigne d'abord un dossier de sortie.")
            return
        app = self.winfo_toplevel()
        if hasattr(app, "show") and hasattr(app, "pages"):
            app.show("review")
            review_page = app.pages.get("review")
            if review_page is not None:
                review_page._load_from_classify()  # lit l'output de Classer et charge

    def _run_review_standalone(self):
        """Lance la review IA sur le dossier de sortie renseigné, sans refaire le tri."""
        output_path = Path(self.output_entry.get())
        if not output_path.exists():
            self._log(f"ERREUR: dossier de sortie introuvable: {output_path}")
            return
        if not self._has_gemini_key():
            self._log("Review IA indisponible : aucune clé IA configurée (fournie par l'abonnement).")
            return
        self._apply_review_model()
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.progress.set(0)
        self.stop_event = threading.Event()
        self.start_btn.configure(state="disabled")
        self.review_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self._start_timer()
        self._keep_awake.start()

        def worker():
            try:
                from review_ai import review_output
                review_output(str(output_path), on_event=self.event_queue.put,
                              stop_event=self.stop_event, workers=4,
                              startlist=load_startlist(self.startlist_path))
            except Exception as exc:
                self.event_queue.put({"type": "fatal", "error": str(exc)})
            finally:
                self.event_queue.put({"type": "all_done"})

        threading.Thread(target=worker, daemon=True).start()

    def _apply_preset(self, name):
        for key, val in PRESETS.get(name, {}).items():
            if key in self.adv_fields:
                entry, _ = self.adv_fields[key]
                entry.delete(0, "end")
                entry.insert(0, val)
        self._update_estimate()

    def _auto_detect(self):
        info = detect_machine()
        self._gpu = info["gpu"]
        self._apply_preset(info["preset"])
        ram = f", {info['ram_gb']} Go RAM" if info["ram_gb"] else ""
        self.detect_label.configure(
            text=f"{info['why']}{ram} : préréglage « {info['preset']} » appliqué.")
        self._update_estimate()

    # ── Estimation du temps par vidéo (auto-calibrée sur les runs reels) ────
    def _current_imgsz(self) -> int:
        try:
            return int(self.adv_fields["yolo_imgsz"][0].get())
        except (ValueError, KeyError, AttributeError):
            return 512

    def _run_signature(self, ocr_key: str, imgsz: int) -> str:
        return f"{self._gpu}|{ocr_key}|{imgsz}"

    def _estimate_seconds(self, ocr_key: str, imgsz: int):
        """Retourne (secondes_par_video, source) — 'mesuré' si on a des données, sinon 'estimé'."""
        sig = self._run_signature(ocr_key, imgsz)
        stats = load_timing_stats()
        if sig in stats and stats[sig].get("n", 0) >= 1:
            return stats[sig]["avg"], "mesuré"
        base = _BASE_SEC.get(self._gpu, 8.0)
        sec = base * _OCR_FACTOR.get(ocr_key, 1.0) * (imgsz / 512.0) ** 1.3
        return sec, "estimé"

    def _update_estimate(self, *_):
        ocr_key = "server"
        sec, source = self._estimate_seconds(ocr_key, self._current_imgsz())
        unit = MODES[self.media_mode.get()][3]
        self.estimate_label.configure(
            text=f"Durée ≈ {human_duration(sec)} par {unit} ({source})")

    # ── Compteur temps réel ───────────────────────────────────────────────
    def _start_timer(self):
        self._t0 = time.monotonic()
        self._timer_running = True
        self._tick()

    def _tick(self):
        if not self._timer_running:
            return
        s = int(time.monotonic() - self._t0)
        self.timer_label.configure(text=f"{s // 60:02d}:{s % 60:02d}")
        self.after(1000, self._tick)

    def _stop_timer(self):
        self._timer_running = False

    @staticmethod
    def _pretty_model_name(filename: str) -> str:
        """'apex-2.pt' -> 'Apex 2' (sans extension, tirets/underscores en espaces,
        majuscule a chaque mot)."""
        stem = Path(filename).stem
        return " ".join(w.capitalize() for w in re.split(r"[-_\s]+", stem) if w)

    def _refresh_models(self):
        models = sorted(MODELS_DIR.glob("*.pt"))
        # Affichage embelli, mais on garde la correspondance vers le vrai fichier .pt.
        self.model_files = {self._pretty_model_name(m.name): m.name for m in models}
        values = list(self.model_files.keys()) if models else ["aucun .pt dans models"]
        self.model_menu.configure(values=values)
        self.model_menu.set(values[0])

    def _pick_startlist(self):
        f = filedialog.askopenfilename(
            filetypes=[("Liste des engagés", "*.csv *.txt *.pdf"), ("Tous", "*.*")])
        if not f:
            return
        src = Path(f)
        dest = CACHE_DIR / "startlist.csv"
        if src.suffix.lower() == ".pdf":
            from startlist_parser import extract_pdf
            try:
                rows = extract_pdf(src)
            except Exception as exc:
                log.exception("Lecture du PDF %s impossible", src)
                messagebox.showerror("Liste des engagés", f"PDF illisible : {exc}")
                return
            if not rows:
                messagebox.showwarning("Liste des engagés", "Aucun numéro trouvé dans ce PDF.")
                return
            dest.write_text("\n".join(r["numero"] for r in rows) + "\n", encoding="utf-8")
        else:
            shutil.copy(src, dest)
        self.startlist_path = str(dest)
        self.startlist_label.configure(text=src.name, text_color="#3a3")

    def _clear_startlist(self):
        self.startlist_path = ""
        self.startlist_label.configure(text="Aucune liste", text_color="gray")

    def _log(self, msg):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def start(self):
        input_path = Path(self.input_entry.get())
        output_path = Path(self.output_entry.get())
        model_file = MODELS_DIR / getattr(self, "model_files", {}).get(
            self.model_menu.get(), self.model_menu.get())
        if not input_path.exists():
            self._log(f"ERREUR: dossier d'entrée introuvable: {input_path}")
            return
        if not model_file.exists():
            self._log("ERREUR: aucun modèle .pt sélectionné")
            return
        ocr_key = "server"
        output_path.mkdir(parents=True, exist_ok=True)
        mode = self.media_mode.get()
        is_photo = mode == MODE_PHOTO

        # Paramètres avancés (repliés) : machine puissante -> valeurs plus hautes.
        # Communs aux deux modes -> lus une seule fois.
        adv_types = {
            "yolo_imgsz": int, "top_k_candidates": int, "min_distinct_frames": int,
            "yolo_conf": float, "ocr_min_confidence": float, "sharpness_min": float,
        }
        adv_values = {}
        for key, (entry, default) in self.adv_fields.items():
            caster = adv_types[key]
            try:
                adv_values[key] = caster(entry.get())
            except ValueError:
                adv_values[key] = caster(default)

        if is_photo:
            # Mode photo : une seule observation par fichier -> ni cadence
            # d'analyse, ni multi-passages, ni rangement/marge de clip vidéo.
            params = {
                "resume": self.resume.get(),
                "startlist_path": self.startlist_path or None,
                "startlist_strict": self.startlist_strict.get(),
                "move_photo": self.move_video.get(),
                "ocr_choice": ocr_key,
                "early_accept": self.early_accept.get(),
                "fast_variants": self.fast_variants.get(),
                "recognition_only": not self.enable_detection.get(),
                "debug": self.debug.get(),
                "yolo_imgsz": adv_values["yolo_imgsz"],
                "top_k_candidates": adv_values["top_k_candidates"],
                "yolo_conf": adv_values["yolo_conf"],
                "ocr_min_confidence": adv_values["ocr_min_confidence"],
                "sharpness_min": adv_values["sharpness_min"],
            }
        else:
            # Le "pas de frames" fixe n'est plus exposé : l'UI pilote la cadence via
            # "Images analysées / seconde" (0 = automatique -> repli sur ce pas de 3).
            frame_step = 3
            try:
                target_fps = max(0.0, float(self.target_fps.get()))
            except ValueError:
                target_fps = 0.0
            try:
                gap = float(self.passage_gap.get())
            except ValueError:
                gap = 2.0
            try:
                margin = float(self.video_margin.get())
            except ValueError:
                margin = 5.0
            try:
                passage_min = int(self.passage_min_frames.get())
            except ValueError:
                passage_min = 2

            params = {
                "frame_step": frame_step,
                "target_analyze_fps": target_fps,
                "resume": self.resume.get(),
                "passage_gap_seconds": gap,
                "min_passage_distinct_frames": passage_min,
                "multi_passage": self.multi_passage.get(),
                "video_output": self.video_output.get(),
                "video_margin_seconds": margin,
                "move_video": self.move_video.get(),
                "startlist_path": self.startlist_path or None,
                "startlist_strict": self.startlist_strict.get(),
                "ocr_choice": ocr_key,
                "early_accept": self.early_accept.get(),
                "fast_variants": self.fast_variants.get(),
                "recognition_only": not self.enable_detection.get(),  # reco seule par défaut
                "debug": self.debug.get(),
                **adv_values,
            }
        # Signature de config pour calibrer/mesurer le temps par vidéo.
        self._run_sig = self._run_signature(ocr_key, self._current_imgsz())

        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.progress.set(0)
        self.stop_event = threading.Event()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self._start_timer()
        self._keep_awake.start()  # empêche la veille pendant le tri (et la review)

        review_enabled = self.review_after.get()
        if review_enabled:
            self._apply_review_model()
            if not self._has_gemini_key():
                self._log("Attention : review IA cochée mais aucune clé IA configurée — la review sera ignorée.")

        self._last_summary = None
        self._last_output_dir = output_path

        def worker():
            try:
                run_pipeline_for_model(
                    input_dir=str(input_path), output_dir=str(output_path),
                    model_path=str(model_file), on_event=self.event_queue.put,
                    stop_event=self.stop_event,
                    media_mode=MODES[mode][4], **params,
                )
                # Enchaîne la review IA si demandée (et clé présente, pas d'arrêt).
                if review_enabled and self._has_gemini_key() and not self.stop_event.is_set():
                    self.event_queue.put({"type": "info",
                                          "message": "──────  Review IA (Gemini)  ──────"})
                    try:
                        from review_ai import review_output
                        review_output(str(output_path), on_event=self.event_queue.put,
                                      stop_event=self.stop_event, workers=4,
                                      startlist=load_startlist(self.startlist_path))
                    except Exception as exc:
                        self.event_queue.put({"type": "info", "message": f"Review IA échouée : {exc}"})
            except Exception as exc:
                self.event_queue.put({"type": "fatal", "error": str(exc)})
            finally:
                self.event_queue.put({"type": "all_done"})

        threading.Thread(target=worker, daemon=True).start()

    def stop(self):
        self.stop_event.set()
        self._log("Arrêt demandé…")

    def _poll(self):
        try:
            while True:
                self._handle(self.event_queue.get_nowait())
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _handle(self, e):
        t = e.get("type")
        if t == "info" or t == "review_info":
            self._log(e.get("message", ""))
        # ── Événements de la review IA ──
        elif t == "review_start":
            self.status.configure(text=f"Review IA : {e.get('total', 0)} crops à vérifier…")
            self._log(f"Review IA (Gemini) : {e.get('total', 0)} crops à vérifier")
            self.progress.set(0)
        elif t == "review_progress":
            d, tot = int(e.get("done", 0)), max(int(e.get("total", 1)), 1)
            self.progress.set(d / tot)
            self.status.configure(text=f"Review IA {d}/{tot}")
            # On logge CHAQUE item (l'utilisateur veut tous les logs).
            self._log(f"  [{d}/{tot}] {e.get('crop', '')} : {e.get('current')} → "
                      f"{e.get('read')} ({e.get('decision')})")
        elif t == "review_item_error":
            self._log(f"  erreur sur {e.get('crop', '')} : {e.get('error', '')}")
        elif t == "review_no_internet" or t == "review_quota":
            self._log("Attention : " + e.get("message", ""))
        elif t == "review_error":
            self._log("Review IA : " + e.get("message", ""))
        elif t == "review_done":
            c = e.get("calls", 0)
            err = e.get("errors", 0)
            errtxt = f" · {err} erreurs" if err else ""
            self._log(f"Review IA finie : {c} appels · {e.get('ok', 0)} confirmés "
                      f"(dont {e.get('promoted', 0)} sortis de « à vérifier ») · "
                      f"{e.get('moved', 0)} corrigés · {e.get('flagged', 0)} à vérifier · "
                      f"{e.get('unreadable', 0)} illisibles{errtxt} — _REVIEW_IA.csv")
            self.status.configure(text="Review IA terminée")
        elif t == "scan_done":
            label = "Photos trouvées" if self.media_mode.get() == MODE_PHOTO else "Vidéos trouvées"
            self.status.configure(text=f"{label} : {e.get('total_videos', 0)}")
        elif t == "video_start":
            i, tot = int(e.get("index", 0)), max(int(e.get("total", 1)), 1)
            self.status.configure(text=f"Traitement {i}/{tot} : {e.get('video_name', '')}")
            self.progress.set((i - 1) / tot)
        elif t == "passage_done":
            flag = "" if e.get("reliable", True) else "  [À VÉRIFIER]"
            absorbed = e.get("absorbed") or []
            note = (f"  (lecture écartée, même voiture : {', '.join(absorbed)})"
                    if absorbed else "")
            self._log(f"    passage {e.get('timecode', '')} -> {e.get('number', '')}{flag}{note}")
        elif t == "video_done":
            i, tot = int(e.get("index", 0)), max(int(e.get("total", 1)), 1)
            self.progress.set(i / tot)
            if e.get("status") == "success":
                tag = "À VÉRIFIER" if e.get("doubt") else "OK"
                self._log(f"[{i}/{tot}] {tag} {e.get('video_name', '')} -> {e.get('number')} "
                          f"({e.get('passages', 0)} passage(s))")
            elif e.get("status") == "illegible":
                self._log(f"[{i}/{tot}] ILLISIBLE {e.get('video_name', '')} "
                          f"(voiture vue, numéro illisible -> _A_VERIFIER/_ILLISIBLE)")
            else:
                self._log(f"[{i}/{tot}] AUCUN_RÉSULTAT {e.get('video_name', '')}")
        elif t == "finished":
            s = e.get("summary", {})
            self._stop_timer()
            secs = int(s.get("elapsed_seconds", 0))
            self.timer_label.configure(text=f"{secs // 60:02d}:{secs % 60:02d}")
            duree = human_duration(s.get("elapsed_seconds", 0))
            self.status.configure(text=f"Traitement terminé en {duree}")
            self._log(f"Temps de traitement : {duree}")
            # Auto-calibration : on memorise le temps reel/video pour cette config.
            # Seuls les medias reellement analyses : ceux sautes a la reprise
            # prennent ~0 s et fausseraient la moyenne.
            tot = int(s.get("processed", 0))
            if self._run_sig and tot > 0:
                stats = load_timing_stats()
                st = stats.get(self._run_sig, {"avg": 0.0, "n": 0})
                new_n = st["n"] + tot
                st["avg"] = (st["avg"] * st["n"] + float(s.get("elapsed_seconds", 0))) / new_n
                st["n"] = new_n
                stats[self._run_sig] = st
                save_timing_stats(stats)
                self._update_estimate()
            self._log(f"Résumé : fiables={s.get('success', 0) - s.get('doubt', 0)} "
                      f"à_vérifier={s.get('doubt', 0)} passages={s.get('passages_total', 0)} "
                      f"illisibles_ou_sans_résultat={s.get('no_ocr', 0)}")
            self._last_summary = s
        elif t == "fatal":
            self._log(f"ERREUR FATALE : {e.get('error', '')}")
        elif t == "all_done":
            self._stop_timer()
            self._keep_awake.stop()  # ré-autorise la veille
            self.start_btn.configure(state="normal")
            if hasattr(self, "review_btn"):
                self.review_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")
            self.progress.set(1)
            self._show_run_recap()

    def _show_run_recap(self):
        """Compte rendu affiché à la fin d'un traitement : classées / à vérifier / erreurs."""
        s = self._last_summary
        self._last_summary = None
        if not s:
            return
        total = int(s.get("total", 0))
        doubt = int(s.get("doubt", 0))
        reliable = int(s.get("success", 0)) - doubt
        no_ocr = int(s.get("no_ocr", 0))
        errors = int(s.get("errors", 0))
        stopped = bool(s.get("stopped"))
        taux = f"{(reliable / total * 100):.0f} %" if total else "—"
        lines = [
            f"{reliable}/{total} classées de façon fiable ({taux})",
            f"{doubt} classées mais à confirmer (_A_VERIFIER)",
            f"{no_ocr} sans numéro lisible (_A_VERIFIER/_ILLISIBLE ou _SANS_RESULTAT)",
        ]
        if errors:
            lines.append(f"{errors} erreur(s) pendant le traitement")
        if stopped:
            lines.append("(arrêt demandé en cours de route — traitement incomplet)")
        message = "\n".join(lines)
        if s.get("recap_csv"):
            message += f"\n\nRécap détaillé : {s['recap_csv']}"
        if (no_ocr or doubt) and self._last_output_dir:
            if messagebox.askyesno("Traitement terminé", message + "\n\nOuvrir le dossier « À vérifier » ?"):
                from engine import DOUBT_FOLDER
                target = self._last_output_dir / DOUBT_FOLDER
                folder = target if target.exists() else self._last_output_dir
                self._open_folder(folder)
        else:
            messagebox.showinfo("Traitement terminé", message)

    @staticmethod
    def _open_folder(folder: Path):
        try:
            if sys.platform == "darwin":
                subprocess.run(["open", str(folder)])
            elif sys.platform == "win32":
                os.startfile(str(folder))  # noqa: S606
            else:
                subprocess.run(["xdg-open", str(folder)])
        except Exception:
            log.exception("Ouverture du dossier %s impossible", folder)


# ════════════════════════════════════════════════════════════════════════════
