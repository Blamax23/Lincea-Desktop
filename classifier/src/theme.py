"""Charte graphique CustomTkinter (rouge mat, clair+sombre) et polices
partagees entre toutes les pages de l'UI.

Applique le theme des l'import (comme le faisait app_ctk.py avant) : doit
etre importe avant toute creation de widget CustomTkinter.
"""
import sys

import customtkinter as ctk

# Tuples (clair, sombre) — CustomTkinter choisit selon le mode d'apparence.
BRAND_RED = ("#B23A3A", "#C0453F")          # rouge mat principal
BRAND_RED_HOVER = ("#9C2F2F", "#A83E3A")     # survol / états actifs
BRAND_SOFT = ("#F3E7E7", "#2A1E1E")          # fond teinté rouge très léger
MUTED_HOVER = ("gray85", "gray25")


def apply_brand_theme():
    """Applique la charte rouge mat par-dessus le thème de base (clair+sombre)."""
    ctk.set_default_color_theme("dark-blue")
    t = ctk.ThemeManager.theme

    def setc(widget, **kw):
        if widget in t:
            t[widget].update({k: list(v) if isinstance(v, tuple) else v for k, v in kw.items()})

    setc("CTkButton", fg_color=BRAND_RED, hover_color=BRAND_RED_HOVER)
    setc("CTkProgressBar", progress_color=BRAND_RED)
    setc("CTkCheckBox", fg_color=BRAND_RED, hover_color=BRAND_RED_HOVER)
    setc("CTkRadioButton", fg_color=BRAND_RED, hover_color=BRAND_RED_HOVER)
    setc("CTkSwitch", progress_color=BRAND_RED, button_hover_color=BRAND_RED_HOVER)
    setc("CTkOptionMenu", fg_color=BRAND_RED, button_color=BRAND_RED_HOVER,
         button_hover_color=BRAND_RED_HOVER)
    setc("CTkComboBox", button_color=BRAND_RED, button_hover_color=BRAND_RED_HOVER)
    setc("CTkSegmentedButton", selected_color=BRAND_RED, selected_hover_color=BRAND_RED_HOVER)
    setc("CTkSlider", progress_color=BRAND_RED, button_color=BRAND_RED,
         button_hover_color=BRAND_RED_HOVER)


ctk.set_appearance_mode("dark")
apply_brand_theme()

_MONO = "Consolas" if sys.platform.startswith("win") else "Menlo"
F_TITLE = ("Segoe UI", 22, "bold")
F_SECTION = ("Segoe UI", 15, "bold")
F_MONO = (_MONO, 12)
