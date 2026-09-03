"""Point d'entrée de l'interface desktop (CustomTkinter) du Classificateur
Rallye — cible du build PyInstaller (src/app_ctk.py) et des lanceurs
(lancer_mac.command, lancer_windows.bat).

Ne contient plus que la fenêtre principale (App) : sidebar, aiguillage
entre pages. Chaque page vit dans pages/ (classify, review, montage_page,
help) ; les utilitaires partagés (thème, helpers d'app, petits widgets)
vivent dans theme.py / app_common.py / widgets.py.
"""
import customtkinter as ctk

from theme import F_TITLE, BRAND_RED, MUTED_HOVER

from pages.classify import ClassifyPage
from pages.review import ReviewPage
from pages.montage_page import MontagePage
from pages.help import HelpPage


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Adrille Rallye — Classificateur")
        self.geometry("1180x760")
        self.minsize(1000, 660)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Sidebar
        sidebar = ctk.CTkFrame(self, width=224, corner_radius=0)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)
        sidebar.grid_rowconfigure(4, weight=1)  # espace élastique

        ctk.CTkLabel(sidebar, text="🏁  Adrille", font=F_TITLE).grid(
            row=0, column=0, padx=20, pady=(24, 18), sticky="w")
        self.nav_classify = self._nav_button(sidebar, 1, "  Classer", "classify")
        self.nav_review = self._nav_button(sidebar, 2, "  Vérifier", "review")
        self.nav_montage = self._nav_button(sidebar, 3, "  Montage", "montage")
        self.nav_help = self._nav_button(sidebar, 4, "  Aide", "help")

        # Apparence : switch moderne à icônes clair / sombre / système
        appearance = ctk.CTkFrame(sidebar, fg_color="transparent")
        appearance.grid(row=5, column=0, padx=12, pady=(0, 18), sticky="ew")
        appearance.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(appearance, text="Apparence", text_color="gray",
                     font=("Segoe UI", 11)).grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.theme = ctk.CTkSegmentedButton(appearance, values=["☀", "🌙", "🖥"],
                                            command=self._set_theme)
        self.theme.set("🌙")
        self.theme.grid(row=1, column=0, sticky="ew")

        # Pages
        container = ctk.CTkFrame(self, fg_color="transparent")
        container.grid(row=0, column=1, sticky="nsew", padx=20, pady=20)
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(0, weight=1)
        classify = ClassifyPage(container)
        self.pages = {
            "classify": classify,
            "review": ReviewPage(container, classify_page=classify),
            "montage": MontagePage(container),
            "help": HelpPage(container),
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")
        self.show("classify")

    def _nav_button(self, sidebar, row, text, name):
        btn = ctk.CTkButton(sidebar, text=text, anchor="w", height=38,
                            fg_color="transparent", text_color=("gray10", "gray90"),
                            hover_color=MUTED_HOVER, command=lambda: self.show(name))
        btn.grid(row=row, column=0, padx=12, pady=4, sticky="ew")
        return btn

    def show(self, name):
        self.pages[name].tkraise()
        for key, btn in (("classify", self.nav_classify),
                         ("review", self.nav_review),
                         ("montage", self.nav_montage),
                         ("help", self.nav_help)):
            btn.configure(fg_color=BRAND_RED if key == name else "transparent")

    def _set_theme(self, value):
        ctk.set_appearance_mode({"☀": "light", "🌙": "dark", "🖥": "system"}[value])


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
