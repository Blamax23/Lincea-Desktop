"""Page "Vérifier" : parcourt le dossier trié, corrige les clips mal
classés, crée/supprime des dossiers-numéro.
"""
import os
import re
import shutil
import sys
import subprocess
from pathlib import Path
from tkinter import filedialog, messagebox, Label

import customtkinter as ctk

from theme import F_TITLE, F_SECTION
from rallye_common import VIDEO_EXTENSIONS, dedupe_dest_path


def _sidecar_pattern(clip_stem: str):
    return re.compile(rf"(^|_){re.escape(clip_stem)}(?=_p\d{{2}}_|_full$|$)")


def is_sidecar_of(jpg_stem: str, clip_stem: str) -> bool:
    """Vrai si l'image (crop ou frame complete) appartient au clip.

    Noms produits par le moteur : un clip multi-passages et son crop partagent
    le meme radical ; une video rangee entiere garde son nom d'origine et ses
    crops s'appellent <sous-dossiers_><nom>_pNN_<timecode>. Aucune hypothese
    sur la marque de camera (Sony C0001, GoPro GOPR0001, DJI, iPhone...)."""
    if jpg_stem in (clip_stem, f"{clip_stem}_full"):
        return True
    return re.search(rf"(^|_){re.escape(clip_stem)}_p\d{{2}}_", jpg_stem) is not None


def rename_sidecar(jpg_stem: str, old_clip_stem: str, new_clip_stem: str) -> str:
    """Radical de l'image une fois son clip renomme (ex: C0001 -> C0001_2),
    pour qu'elle reste associee au bon clip."""
    return _sidecar_pattern(old_clip_stem).sub(
        lambda m: m.group(1) + new_clip_stem, jpg_stem, count=1)


class ReviewPage(ctk.CTkFrame):
    """Vérification du tri avant publication.

    Affiche les dossiers produits par le moteur (numéros + _A_VERIFIER +
    _SANS_RESULTAT), permet de déplacer un clip vers le bon numéro, d'en créer
    un, ou de supprimer un clip parasite. C'est l'étape de contrôle humain
    avant l'upload vers la plateforme (Lot 1).
    """
    DOUBT = "_A_VERIFIER"
    NORES = "_SANS_RESULTAT"

    def __init__(self, master, classify_page=None):
        super().__init__(master, fg_color="transparent")
        self.classify_page = classify_page
        self.output_dir = None
        self.current_folder = None   # Path du dossier sélectionné (dont on liste les clips)
        self.expanded = set()        # Paths des noeuds dépliés (arbre des numéros)
        self.current_clip = None
        self._thumb_ref = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(self, text="Vérifier le tri", font=F_TITLE).grid(
            row=0, column=0, sticky="w", padx=4, pady=(0, 12))

        # Barre dossier
        bar = ctk.CTkFrame(self)
        bar.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        bar.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(bar, text="Charger un dossier…", width=160,
                      command=self._pick_folder).grid(row=0, column=0, padx=10, pady=10)
        self.folder_label = ctk.CTkLabel(bar, text="Aucun dossier", text_color="gray", anchor="w")
        self.folder_label.grid(row=0, column=1, sticky="w", padx=6)
        ctk.CTkButton(bar, text="Depuis le dernier tri", width=150,
                      command=self._load_from_classify).grid(row=0, column=2, padx=6)
        ctk.CTkButton(bar, text="↻", width=40, command=self._refresh).grid(row=0, column=4, padx=(6, 10))

        # Zone principale : 3 colonnes (numéros | clips | aperçu+actions)
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=2, column=0, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_columnconfigure(1, weight=1)
        main.grid_columnconfigure(2, weight=1)
        main.grid_rowconfigure(0, weight=1)

        # Col 0 : numéros
        col0 = ctk.CTkFrame(main)
        col0.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        col0.grid_columnconfigure(0, weight=1)
        col0.grid_rowconfigure(1, weight=1)
        col0_header = ctk.CTkFrame(col0, fg_color="transparent")
        col0_header.grid(row=0, column=0, sticky="ew", padx=10, pady=8)
        col0_header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(col0_header, text="Numéros", font=F_SECTION).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(col0_header, text="+ Nouveau", width=90,
                      command=self._create_folder).grid(row=0, column=1, sticky="e")
        self.numbers_list = ctk.CTkScrollableFrame(col0, fg_color="transparent")
        self.numbers_list.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 8))
        self.numbers_list.grid_columnconfigure(0, weight=1)
        self._bind_scroll(self.numbers_list)

        # Col 1 : clips du numéro
        col1 = ctk.CTkFrame(main)
        col1.grid(row=0, column=1, sticky="nsew", padx=6)
        col1.grid_columnconfigure(0, weight=1)
        col1.grid_rowconfigure(1, weight=1)
        self.clips_title = ctk.CTkLabel(col1, text="Clips", font=F_SECTION)
        self.clips_title.grid(row=0, column=0, sticky="w", padx=10, pady=8)
        self.clips_list = ctk.CTkScrollableFrame(col1, fg_color="transparent")
        self.clips_list.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 8))
        self.clips_list.grid_columnconfigure(0, weight=1)

        # Col 2 : aperçu + actions
        col2 = ctk.CTkFrame(main)
        col2.grid(row=0, column=2, sticky="nsew", padx=(6, 0))
        col2.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(col2, text="Aperçu", font=F_SECTION).grid(row=0, column=0, sticky="w", padx=10, pady=8)
        # tkinter.Label (et non CTkLabel) : la gestion d'image de CTkLabel est buggée
        # (références d'images Tk détruites -> "image pyimageN doesn't exist").
        _pbg = "gray17" if ctk.get_appearance_mode() == "Dark" else "gray86"
        self.preview = Label(col2, text="Sélectionne un clip", fg="gray",
                             bg=_pbg, cursor="hand2")
        self.preview.grid(row=1, column=0, padx=10, pady=6, sticky="ew")
        self.preview.bind("<Button-1>", lambda e: self._open_current_in_player())
        self._preview_photo = None
        self.clip_name = ctk.CTkLabel(col2, text="", text_color="gray", wraplength=260)
        self.clip_name.grid(row=2, column=0, padx=10, pady=(0, 4))
        self.open_btn = ctk.CTkButton(col2, text="▶ Ouvrir dans le lecteur",
                                      command=self._open_current_in_player)
        self.open_btn.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 8))

        actions = ctk.CTkFrame(col2, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="ew", padx=10, pady=6)
        actions.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(actions, text="Déplacer vers le numéro :").grid(row=0, column=0, sticky="w")
        self.move_combo = ctk.CTkComboBox(actions, values=[])
        self.move_combo.grid(row=1, column=0, sticky="ew", pady=(2, 6))
        ctk.CTkButton(actions, text="Déplacer le clip", command=self._move_clip).grid(
            row=2, column=0, sticky="ew", pady=2)
        ctk.CTkButton(actions, text="Supprimer le clip", fg_color="#a33", hover_color="#c44",
                      command=self._delete_clip).grid(row=3, column=0, sticky="ew", pady=2)
        ctk.CTkButton(actions, text="🗑 Supprimer ce dossier vide", fg_color="gray35",
                      hover_color="#a33", command=self._delete_folder).grid(
            row=4, column=0, sticky="ew", pady=(8, 2))

        self.status = ctk.CTkLabel(col2, text="", text_color="gray", wraplength=260)
        self.status.grid(row=5, column=0, sticky="w", padx=10, pady=(16, 8))

    # ── Chargement du dossier ────────────────────────────────────────────
    def _pick_folder(self):
        d = filedialog.askdirectory(title="Dossier de sortie du tri")
        if d:
            self.output_dir = Path(d)
            self._refresh()

    def _export_recap(self):
        """Régénère _RECAP.csv depuis l'état ACTUEL des dossiers (corrections incluses)."""
        if not self.output_dir:
            messagebox.showwarning("Récap CSV", "Charge d'abord un dossier de sortie.")
            return
        from engine import export_recap_from_folder
        path = export_recap_from_folder(str(self.output_dir))
        if not path:
            messagebox.showerror("Récap CSV", "Échec de l'export du récap.")
            return
        messagebox.showinfo("Récap CSV",
                            f"Récap exporté (reflète l'état actuel des dossiers) :\n{path}")
        try:
            if sys.platform == "darwin":
                subprocess.run(["open", "-R", path], check=False)
            elif sys.platform.startswith("win"):
                os.startfile(os.path.dirname(path))  # noqa: type ignore[attr-defined]
            else:
                subprocess.run(["xdg-open", os.path.dirname(path)], check=False)
        except Exception:
            pass

    def _load_from_classify(self):
        if self.classify_page is None:
            return
        path = self.classify_page.output_entry.get().strip()
        if path:
            self.output_dir = Path(path)
            self._refresh()
        else:
            self.status.configure(text="Aucun dossier de sortie défini dans 'Classer'.")

    @staticmethod
    def _natural_key(name: str):
        """Tri 'numéro' croissant tolérant au texte : 0A < 00A < 1 < 2 < 10 < 10A.
        Les chiffres comptent par valeur (0 == 00), le texte vient après, et la
        longueur départage les égalités (0A avant 00A)."""
        chunks = []
        for part in re.split(r"(\d+)", name):
            if part.isdigit():
                chunks.append((0, int(part)))   # nombre : trié par valeur
            elif part:
                chunks.append((1, part))        # texte : après les nombres
        return (chunks, len(name), name)

    @staticmethod
    def _clips_in(folder: Path):
        return sorted([f for f in folder.iterdir()
                       if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS])

    def _subdirs(self, folder: Path):
        try:
            return sorted([d for d in folder.iterdir() if d.is_dir()],
                          key=lambda d: self._natural_key(d.name))
        except Exception:
            return []

    def _top_level(self):
        """Dossiers de 1er niveau à afficher : numéros + _A_VERIFIER + _SANS_RESULTAT
        (on masque les dossiers techniques _DEBUG, _MONTAGES...)."""
        if not self.output_dir or not self.output_dir.exists():
            return []
        out = []
        for d in sorted(self.output_dir.iterdir(), key=lambda d: self._natural_key(d.name)):
            if not d.is_dir():
                continue
            if d.name.startswith("_") and d.name not in (self.DOUBT, self.NORES):
                continue  # _DEBUG, _MONTAGES, etc.
            out.append(d)
        return out

    def _real_numbers(self):
        """Numéros 'propres' (racine) pour la cible de déplacement."""
        if not self.output_dir or not self.output_dir.exists():
            return []
        return [d.name for d in sorted(self.output_dir.iterdir(), key=lambda d: self._natural_key(d.name))
                if d.is_dir() and not d.name.startswith("_")]

    def _toggle_node(self, folder: Path):
        if folder in self.expanded:
            self.expanded.discard(folder)
        else:
            self.expanded.add(folder)
        self._rebuild_numbers()

    def _render_node(self, folder: Path, depth: int):
        subdirs = self._subdirs(folder)
        indent = (10 + depth * 16, 0)
        if subdirs:
            # Noeud DÉPLIABLE (ex: _A_VERIFIER) : clic = ouvrir/fermer le dropdown.
            arrow = "▾" if folder in self.expanded else "▸"
            color = "#7a5a00" if folder.name == self.DOUBT else None
            btn = ctk.CTkButton(self.numbers_list, text=f"{arrow} {folder.name}  ({len(subdirs)})",
                                anchor="w", fg_color=color,
                                command=lambda f=folder: self._toggle_node(f))
            btn.grid(row=self._nrow, column=0, sticky="ew", pady=2, padx=indent)
            self._bind_scroll(btn)
            self._nrow += 1
            if folder in self.expanded:
                for sd in subdirs:
                    self._render_node(sd, depth + 1)
        else:
            # Feuille : clic = lister les clips.
            n = len(self._clips_in(folder))
            color = "#7a2a2a" if folder.name == self.NORES else None
            btn = ctk.CTkButton(self.numbers_list, text=f"{folder.name}   ({n})", anchor="w",
                                fg_color=color,
                                command=lambda f=folder: self._select_folder(f))
            btn.grid(row=self._nrow, column=0, sticky="ew", pady=2, padx=indent)
            self._bind_scroll(btn)
            self._nrow += 1

    def _rebuild_numbers(self):
        """(Re)construit la colonne des numéros sous forme d'arbre dépliable."""
        for w in self.numbers_list.winfo_children():
            w.destroy()
        self._nrow = 0
        for d in self._top_level():
            self._render_node(d, 0)
        # Conserve le numéro cible déjà choisi (sinon on ne peut plus déplacer).
        prev = self.move_combo.get()
        self.move_combo.configure(values=self._real_numbers() + [self.NORES])
        if prev:
            self.move_combo.set(prev)

    def _refresh(self):
        """Chargement complet d'un dossier (réinitialise la sélection)."""
        self.folder_label.configure(
            text=str(self.output_dir) if self.output_dir else "Aucun dossier",
            text_color="#3a3" if self.output_dir else "gray")
        self._rebuild_numbers()
        self.current_folder = None
        self.current_clip = None
        for w in self.clips_list.winfo_children():
            w.destroy()
        self.clips_title.configure(text="Clips")
        self.preview.configure(image="", text="Sélectionne un clip")
        self.clip_name.configure(text="")

    def _rescan_keep_selection(self):
        """Après déplacement/suppression : maj des compteurs et RE-liste le dossier
        courant (seul le clip touché disparaît, on reste sur le même numéro)."""
        folder = self.current_folder
        self._rebuild_numbers()
        self.current_clip = None
        self.preview.configure(image="", text="Sélectionne un clip")
        self.clip_name.configure(text="")
        if folder and folder.exists():
            self._select_folder(folder)
        else:  # le dossier courant est devenu vide / supprimé
            for w in self.clips_list.winfo_children():
                w.destroy()
            self.clips_title.configure(text="Clips")
            self.current_folder = None

    # ── Sélection ────────────────────────────────────────────────────────
    def _crop_for_clip(self, clip: Path):
        """Le crop (.jpg) associé à un clip, à défaut sa frame complète."""
        images = sorted(self._sidecars(clip), key=lambda f: (f.stem.endswith("_full"), f.name))
        return images[0] if images else None

    @staticmethod
    def _image_thumb(path: Path, width: int = 76):
        """CTkImage d'une image fixe (crop) — ou None."""
        try:
            from PIL import Image
            img = Image.open(path).convert("RGB")
            h = max(1, int(img.height * (width / img.width)))
            return ctk.CTkImage(light_image=img, dark_image=img, size=(width, h))
        except Exception:
            return None

    def _open_in_player(self, path: Path):
        """Ouvre la vidéo dans le lecteur système (QuickTime/VLC/etc.)."""
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            elif sys.platform.startswith("win"):
                os.startfile(str(path))  # noqa: type
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            self.status.configure(text=f"Lecture impossible : {exc}")

    def _open_current_in_player(self):
        if self.current_clip:
            self._open_in_player(self.current_clip)
        else:
            self.status.configure(text="Sélectionne d'abord un clip.")

    def _select_folder(self, folder: Path):
        self.current_folder = folder
        self.clips_title.configure(text=f"Clips — {folder.name}")
        for w in self.clips_list.winfo_children():
            w.destroy()
        # Repart du haut : sinon, en venant d'un dossier avec beaucoup de clips
        # (scrollé tout en bas), la liste du nouveau dossier reste affichée à
        # l'ancien défilement -> un dossier avec peu de clips (voire un seul)
        # paraît vide tant qu'on n'a pas rescrollé à la main.
        self.clips_list._parent_canvas.yview_moveto(0)
        self._clip_thumb_refs = []  # garde les CTkImage en vie
        self._clip_btns = []        # [(button, clip)] pour le surlignage
        self.clips_list.grid_columnconfigure(0, weight=1)
        clips = self._clips_in(folder)
        if not clips:
            ctk.CTkLabel(self.clips_list, text="Aucun clip", text_color="gray").grid(
                row=0, column=0, sticky="w", padx=6, pady=4)
            return
        for i, clip in enumerate(clips):
            crop = self._crop_for_clip(clip)
            thumb = self._image_thumb(crop) if crop else None
            if thumb is not None:
                self._clip_thumb_refs.append(thumb)
            # Un seul bouton plat (vignette + nom) = clic fiable.
            btn = ctk.CTkButton(self.clips_list, image=thumb, text="  " + clip.name,
                                compound="left", anchor="w", height=58,
                                fg_color=("gray90", "gray17"), hover_color=("gray80", "gray25"),
                                text_color=("gray10", "gray90"),
                                command=lambda c=clip: self._select_clip(c))
            btn.grid(row=i, column=0, sticky="ew", pady=2, padx=(0, 2))
            ctk.CTkButton(self.clips_list, text="▶", width=40,
                          command=lambda c=clip: self._open_in_player(c)).grid(
                row=i, column=1, pady=2)
            self._clip_btns.append((btn, clip))

    def _select_clip(self, clip: Path):
        self.current_clip = clip
        # Surligne le clip sélectionné (repère visuel clair).
        for btn, c in getattr(self, "_clip_btns", []):
            try:
                btn.configure(fg_color=("#bcd3ff", "#244a73") if c == clip else ("gray90", "gray17"))
            except Exception:
                pass
        self.clip_name.configure(text=clip.name)
        # Aperçu = le CROP via tkinter.Label + ImageTk (référence forte gardée).
        # La sélection ne doit JAMAIS casser à cause de l'aperçu -> tout est protégé.
        try:
            crop = self._crop_for_clip(clip)
            if crop:
                from PIL import Image, ImageTk
                img = Image.open(crop).convert("RGB")
                w = 240
                h = max(1, int(img.height * (w / img.width)))
                self._preview_photo = ImageTk.PhotoImage(img.resize((w, h)))
                self.preview.configure(image=self._preview_photo, text="")
            else:
                self._preview_photo = None
                self.preview.configure(image="", text="Pas de crop — clique ▶ pour lire la vidéo")
        except Exception:
            self._preview_photo = None
            self.preview.configure(image="", text="Aperçu indisponible — clique ▶ pour lire")

    def _bind_scroll(self, widget):
        """Molette sur la liste des numéros (col0) même par-dessus un bouton :
        customtkinter ne fait pas remonter l'évènement par défaut sur certains
        setups Windows, on scrolle donc directement le canvas de la liste."""
        def _on_wheel(event):
            canvas = self.numbers_list._parent_canvas
            if sys.platform.startswith("win"):
                canvas.yview_scroll(int(-event.delta / 120), "units")
            elif sys.platform == "darwin":
                canvas.yview_scroll(int(-event.delta), "units")
            else:
                canvas.yview_scroll(-1 if event.num == 4 else 1, "units")
        widget.bind("<MouseWheel>", _on_wheel, add=True)
        widget.bind("<Button-4>", _on_wheel, add=True)
        widget.bind("<Button-5>", _on_wheel, add=True)

    def _ask_folder_name(self):
        """Petite popup modale (pas plein ecran, contrairement a CTkInputDialog
        qui s'ouvre en grand sur certains setups) pour saisir un nom de dossier."""
        popup = ctk.CTkToplevel(self)
        popup.title("Nouveau dossier")
        popup.geometry("320x150")
        popup.resizable(False, False)
        popup.transient(self.winfo_toplevel())
        popup.grab_set()

        result = {"value": None}

        ctk.CTkLabel(popup, text="Nom du nouveau numéro (ex: 42, 0B) :").pack(padx=16, pady=(18, 6), anchor="w")
        entry = ctk.CTkEntry(popup)
        entry.pack(padx=16, pady=(0, 14), fill="x")
        entry.focus_set()

        def submit(_event=None):
            result["value"] = entry.get().strip()
            popup.destroy()

        def cancel():
            popup.destroy()

        btn_row = ctk.CTkFrame(popup, fg_color="transparent")
        btn_row.pack(padx=16, fill="x")
        btn_row.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkButton(btn_row, text="Annuler", fg_color="gray35", hover_color="gray25",
                      command=cancel).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ctk.CTkButton(btn_row, text="Créer", command=submit).grid(row=0, column=1, sticky="ew", padx=(6, 0))
        entry.bind("<Return>", submit)
        popup.bind("<Escape>", lambda e: cancel())

        popup.update_idletasks()
        px = self.winfo_toplevel().winfo_x() + (self.winfo_toplevel().winfo_width() - popup.winfo_width()) // 2
        py = self.winfo_toplevel().winfo_y() + (self.winfo_toplevel().winfo_height() - popup.winfo_height()) // 2
        popup.geometry(f"+{px}+{py}")

        popup.wait_window()
        return result["value"]

    def _create_folder(self):
        """Crée un nouveau dossier-numéro vide dans la sortie (ex: pour y déplacer des clips)."""
        if not self.output_dir or not self.output_dir.exists():
            self.status.configure(text="Charge d'abord un dossier de sortie.")
            return
        name = self._ask_folder_name()
        if not name:
            return
        name = name.strip()
        if not name or any(c in name for c in r'\/:*?"<>|'):
            messagebox.showerror("Nouveau dossier", "Nom invalide.")
            return
        dest = self.output_dir / name
        if dest.exists():
            self.status.configure(text=f"Le dossier « {name} » existe déjà.")
            self._rebuild_numbers()
            return
        try:
            dest.mkdir(parents=True)
        except Exception as exc:
            messagebox.showerror("Nouveau dossier", f"Création impossible : {exc}")
            return
        self.status.configure(text=f"Dossier « {name} » créé.")
        self._rebuild_numbers()

    def _delete_folder(self):
        """Supprime le dossier sélectionné s'il est vide de clips (utile après l'avoir vidé)."""
        folder = self.current_folder
        if not folder or not folder.exists():
            self.status.configure(text="Sélectionne d'abord un dossier — un numéro.")
            return
        if folder == self.output_dir or folder.name in (self.DOUBT, self.NORES):
            self.status.configure(text="Dossier protégé — racine technique.")
            return
        remaining = self._clips_in(folder)
        if remaining:
            self.status.configure(text=f"Vide-le d'abord : {len(remaining)} clip(s) encore dedans.")
            return
        if not messagebox.askyesno(
            "Supprimer le dossier",
            f"Supprimer définitivement le dossier « {folder.name} » ?\nCette action est irréversible.",
        ):
            return
        try:
            shutil.rmtree(folder)
        except Exception as exc:
            self.status.configure(text=f"Suppression impossible : {exc}")
            return
        self.status.configure(text=f"Dossier « {folder.name} » supprimé.")
        self.expanded.discard(folder)
        self.current_folder = None
        self.current_clip = None
        self._rebuild_numbers()
        for w in self.clips_list.winfo_children():
            w.destroy()
        self.clips_title.configure(text="Clips")
        self.preview.configure(image="", text="Sélectionne un clip")
        self.clip_name.configure(text="")

    # ── Actions fichiers ─────────────────────────────────────────────────
    @staticmethod
    def _sidecars(clip: Path):
        """Images (.jpg) à déplacer/supprimer avec le clip : crops + frame complète."""
        return [f for f in clip.parent.iterdir()
                if f.is_file() and f.suffix.lower() == ".jpg" and is_sidecar_of(f.stem, clip.stem)]

    def _move_clip(self):
        if not self.current_clip:
            self.status.configure(text="Sélectionne d'abord un clip.")
            return
        target = self.move_combo.get().strip()
        if not target:
            self.status.configure(text="Indique un numéro cible.")
            return
        dest = self.output_dir / target
        clip = self.current_clip
        if dest.resolve() == clip.parent.resolve():
            self.status.configure(text=f"Le clip est déjà dans « {target} ».")
            return
        dest.mkdir(parents=True, exist_ok=True)
        try:
            sidecars = self._sidecars(clip)
            # Nom déjà pris dans la cible (ex: deux cartes SD avec un C0001.MP4) :
            # on renomme au lieu d'écraser, et les images suivent le nouveau nom.
            new_clip = dedupe_dest_path(dest / clip.name)
            shutil.move(str(clip), str(new_clip))
            for f in sidecars:
                name = rename_sidecar(f.stem, clip.stem, new_clip.stem) + f.suffix
                shutil.move(str(f), str(dedupe_dest_path(dest / name)))
        except Exception as exc:
            self.status.configure(text=f"Erreur déplacement : {exc}")
            return
        self.status.configure(text=f"Déplacé vers « {target} ».")
        self._rescan_keep_selection()

    def _delete_clip(self):
        if not self.current_clip:
            self.status.configure(text="Sélectionne d'abord un clip.")
            return
        if not messagebox.askyesno(
            "Supprimer le clip",
            f"Supprimer définitivement « {self.current_clip.name} » ?\nCette action est irréversible.",
        ):
            return
        try:
            for f in [self.current_clip] + self._sidecars(self.current_clip):
                f.unlink(missing_ok=True)
        except Exception as exc:
            self.status.configure(text=f"Erreur suppression : {exc}")
            return
        self.status.configure(text="Clip supprimé.")
        self._rescan_keep_selection()

    def _publish(self):
        # Lot 1.3 : branchera l'upload R2 + écriture Supabase une fois le cloud configuré.
        if not self.output_dir or not self.output_dir.exists():
            self.status.configure(text="Charge d'abord un dossier de sortie.")
            return
        n_clips = sum(len(self._clips_in(d)) for d in self.output_dir.iterdir()
                      if d.is_dir() and not d.name.startswith("_"))
        self.status.configure(
            text=f"Publication à venir (Lot 1.3). {n_clips} clips prêts dans les numéros propres. "
                 "Vide d'abord _A_VERIFIER et _SANS_RESULTAT.")


# ════════════════════════════════════════════════════════════════════════════
