"""Petits widgets CustomTkinter reutilises par plusieurs pages : bouton
"outline" (contour, transparent), bloc repliable, ligne "label + chemin +
bouton parcourir".
"""
from tkinter import filedialog

import customtkinter as ctk

from theme import MUTED_HOVER


def outline_button(parent, text, command, **kw):
    """Bouton au style secondaire (contour, fond transparent)."""
    return ctk.CTkButton(parent, text=text, command=command,
                         fg_color="transparent", border_width=1,
                         border_color=("gray70", "gray40"),
                         text_color=("gray20", "gray85"),
                         hover_color=MUTED_HOVER, **kw)


def collapsible(parent, title):
    """Renvoie (bouton, cadre) : cliquer le bouton plie/déplie le cadre.

    Le bouton porte un attribut `.force_close()` : utile quand on masque
    tout le bloc parent (ex: bascule vers le mode photo) pour repartir
    d'un etat "replie" propre et synchro, sans avoir a suivre l'etat
    interne depuis l'appelant.
    """
    btn = ctk.CTkButton(parent, text=f"▸  {title}", anchor="w", fg_color="transparent",
                        text_color=("gray10", "gray90"), hover_color=MUTED_HOVER)
    frame = ctk.CTkFrame(parent, fg_color=("gray92", "gray17"))
    state = {"open": False}

    def toggle():
        state["open"] = not state["open"]
        if state["open"]:
            frame.grid()
            btn.configure(text=f"▾  {title}")
        else:
            frame.grid_remove()
            btn.configure(text=f"▸  {title}")

    def force_close():
        state["open"] = False
        frame.grid_remove()
        btn.configure(text=f"▸  {title}")

    btn.configure(command=toggle)
    btn.force_close = force_close
    return btn, frame


def browse_directory(entry):
    """Ouvre un selecteur de dossier et remplit `entry` avec le chemin choisi."""
    d = filedialog.askdirectory()
    if d:
        entry.delete(0, "end")
        entry.insert(0, d)


def path_row(owner, parent, row, label, label_attr=None):
    """Ligne "label / champ chemin / bouton parcourir…". Si `label_attr` est
    fourni, le CTkLabel cree est stocke sur `owner` sous ce nom (pour que
    l'appelant puisse ensuite reconfigurer son texte, ex: bascule Photos)."""
    lbl = ctk.CTkLabel(parent, text=label)
    lbl.grid(row=row, column=0, sticky="w", padx=12, pady=6)
    if label_attr:
        setattr(owner, label_attr, lbl)
    entry = ctk.CTkEntry(parent)
    entry.grid(row=row, column=1, sticky="ew", padx=(0, 6), pady=6)
    ctk.CTkButton(parent, text="…", width=36,
                  command=lambda e=entry: browse_directory(e)).grid(row=row, column=2, padx=(0, 12), pady=6)
    return entry
