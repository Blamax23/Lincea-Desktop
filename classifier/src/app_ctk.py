"""Point d'entrée de l'interface desktop (CustomTkinter) du Classificateur
Rallye — cible du build PyInstaller (src/app_ctk.py) et des lanceurs
(lancer_mac.command, lancer_windows.bat).

Ne contient plus que la fenêtre principale (App) : connexion/licence,
sidebar, aiguillage entre pages. Chaque page vit dans pages/ (classify,
review, montage_page, help) ; les utilitaires partagés (thème, helpers
d'app, petits widgets) vivent dans theme.py / app_common.py / widgets.py.
"""
import multiprocessing

if __name__ == "__main__":
    # Exe compile : les processus d'analyse (sort_workers) relancent l'exe ;
    # sans cet appel, avant tout le reste, ils rouvriraient la fenetre.
    multiprocessing.freeze_support()

import licensing
from edition import LICENSE_REQUIRED
from theme import F_TITLE, BRAND_RED, MUTED_HOVER

import customtkinter as ctk

from pages.classify import ClassifyPage
from pages.review import ReviewPage
from pages.montage_page import MontagePage
from pages.help import HelpPage

THEMES = {"Clair": "light", "Sombre": "dark", "Auto": "system"}


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Adrille Rallye — Classificateur")
        self.geometry("1180x760")
        self.minsize(1000, 660)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        if LICENSE_REQUIRED:
            self.license = licensing.load()
            self.auth_view = self._build_auth_view()
            self.app_view = self._build_app_view()
            self._render()
        else:
            # Edition libre (LICENSE_REQUIRED = False, figee a la
            # compilation) : pas de connexion, pas de restriction de
            # fonctionnalites, on va direct a l'appli.
            self.license = None
            self.app_view = self._build_app_view()
            self.show("classify")

    # ── Aiguillage connexion / application ──────────────────────────
    def _render(self):
        if self.license.is_valid():
            self.auth_view.grid_remove()
            self.app_view.grid()
            self._refresh_account()
            self._apply_license()
            self.show("classify")
        else:
            self.app_view.grid_remove()
            self.auth_view.grid()
            self.after(120, self.login_email.focus)

    # ── Vue CONNEXION (plein écran, plus de modale) ─────────────────
    def _build_auth_view(self):
        view = ctk.CTkFrame(self, fg_color=("gray94", "gray10"))
        view.grid(row=0, column=0, sticky="nsew")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(0, weight=1)

        card = ctk.CTkFrame(view, corner_radius=18, width=440, height=470)
        card.grid(row=0, column=0)
        card.grid_propagate(False)
        card.grid_columnconfigure(0, weight=1)

        ctk.CTkFrame(card, width=48, height=6, corner_radius=3,
                     fg_color=BRAND_RED).grid(row=0, column=0, pady=(48, 10))
        ctk.CTkLabel(card, text="Adrille Rallye", font=F_TITLE).grid(row=1, column=0, pady=(2, 0))
        ctk.CTkLabel(card, text="Tri automatique de vidéos de rallye",
                     text_color="gray").grid(row=2, column=0, pady=(2, 22))
        self.login_email = ctk.CTkEntry(card, width=320, height=42, placeholder_text="Email")
        self.login_email.grid(row=3, column=0, pady=7)
        self.login_pwd = ctk.CTkEntry(card, width=320, height=42, show="•",
                                      placeholder_text="Mot de passe")
        self.login_pwd.grid(row=4, column=0, pady=7)
        self.login_status = ctk.CTkLabel(card, text="", text_color="#d9534f",
                                         wraplength=380, justify="center")
        self.login_status.grid(row=5, column=0, pady=(8, 0), padx=20)
        self.login_btn = ctk.CTkButton(card, text="Se connecter", width=320, height=44,
                                       font=("Segoe UI", 14, "bold"), command=self._do_login)
        self.login_btn.grid(row=6, column=0, pady=(8, 8))
        hint = ("Mode démo : n'importe quel identifiant fonctionne."
                if licensing._mode() == "mock" else "")
        ctk.CTkLabel(card, text=hint, text_color="gray",
                     font=("Segoe UI", 11)).grid(row=7, column=0)
        self.login_pwd.bind("<Return>", lambda _e: self._do_login())
        return view

    def _do_login(self):
        self.login_status.configure(text="Connexion…", text_color="gray")
        self.login_btn.configure(state="disabled")
        self.update_idletasks()
        try:
            lic = licensing.login(self.login_email.get(), self.login_pwd.get())
        except licensing.LoginError as exc:
            self.login_status.configure(text=str(exc), text_color="#d9534f")
            self.login_btn.configure(state="normal")
            return
        except Exception as exc:
            self.login_status.configure(text=f"Erreur : {exc}", text_color="#d9534f")
            self.login_btn.configure(state="normal")
            return
        self.license = lic
        self.login_pwd.delete(0, "end")
        self.login_status.configure(text="")
        self.login_btn.configure(state="normal")
        self._render()

    # ── Vue APPLICATION (sidebar + pages) ───────────────────────────
    def _build_app_view(self):
        view = ctk.CTkFrame(self, fg_color="transparent")
        view.grid(row=0, column=0, sticky="nsew")
        view.grid_columnconfigure(1, weight=1)
        view.grid_rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(view, width=224, corner_radius=0)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)

        # En-tête : nom de l'app + liseré de la charte.
        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.grid(row=0, column=0, padx=20, pady=(24, 22), sticky="w")
        ctk.CTkFrame(brand, width=4, height=40, corner_radius=2,
                     fg_color=BRAND_RED).grid(row=0, column=0, rowspan=2, padx=(0, 10))
        ctk.CTkLabel(brand, text="Adrille Rallye", font=("Segoe UI", 18, "bold")).grid(
            row=0, column=1, sticky="sw")
        ctk.CTkLabel(brand, text="Classificateur", text_color="gray",
                     font=("Segoe UI", 11)).grid(row=1, column=1, sticky="nw")

        # Navigation : les 3 étapes dans l'ordre, puis l'aide JUSTE en dessous.
        ctk.CTkLabel(sidebar, text="ÉTAPES", text_color="gray",
                     font=("Segoe UI", 10, "bold")).grid(row=1, column=0, padx=24, pady=(0, 2), sticky="w")
        self.nav_classify = self._nav_button(sidebar, 2, "1   Classer", "classify")
        self.nav_review = self._nav_button(sidebar, 3, "2   Vérifier", "review")
        self.nav_montage = self._nav_button(sidebar, 4, "3   Montage", "montage")
        ctk.CTkFrame(sidebar, height=1, fg_color=("gray78", "gray28")).grid(
            row=5, column=0, padx=20, pady=8, sticky="ew")
        self.nav_help = self._nav_button(sidebar, 6, "?   Aide", "help")

        # Espace élastique SOUS la navigation : pousse le compte et le choix
        # d'apparence tout en bas, sans jamais décaler les boutons du menu.
        sidebar.grid_rowconfigure(7, weight=1)

        if LICENSE_REQUIRED:
            # Espace utilisateur
            user = ctk.CTkFrame(sidebar, corner_radius=12)
            user.grid(row=8, column=0, padx=12, pady=(0, 8), sticky="ew")
            user.grid_columnconfigure(1, weight=1)
            self.user_avatar = ctk.CTkLabel(user, text="", width=42, height=42, corner_radius=21,
                                            fg_color=BRAND_RED, text_color="white",
                                            font=("Segoe UI", 16, "bold"))
            self.user_avatar.grid(row=0, column=0, rowspan=2, padx=10, pady=10)
            self.user_name = ctk.CTkLabel(user, text="", anchor="w", font=("Segoe UI", 12, "bold"))
            self.user_name.grid(row=0, column=1, sticky="sw", padx=(0, 10))
            self.user_plan = ctk.CTkLabel(user, text="", anchor="w", text_color="gray",
                                          font=("Segoe UI", 10))
            self.user_plan.grid(row=1, column=1, sticky="nw", padx=(0, 10))

            self.logout_btn = ctk.CTkButton(sidebar, text="Se déconnecter", height=30,
                                            fg_color="transparent", border_width=1,
                                            border_color=("gray70", "gray40"),
                                            text_color=("gray20", "gray85"),
                                            hover_color=MUTED_HOVER, command=self._logout)
            self.logout_btn.grid(row=9, column=0, padx=12, pady=(0, 12), sticky="ew")
            appearance_row = 10
        else:
            appearance_row = 8

        # Apparence : clair / sombre / suivre le système
        appearance = ctk.CTkFrame(sidebar, fg_color="transparent")
        appearance.grid(row=appearance_row, column=0, padx=12, pady=(0, 18), sticky="ew")
        appearance.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(appearance, text="Apparence", text_color="gray",
                     font=("Segoe UI", 11)).grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.theme = ctk.CTkSegmentedButton(appearance, values=list(THEMES),
                                            command=self._set_theme)
        self.theme.set("Sombre")
        self.theme.grid(row=1, column=0, sticky="ew")

        # Pages
        container = ctk.CTkFrame(view, fg_color="transparent")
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
        return view

    def _nav_button(self, sidebar, row, text, name):
        btn = ctk.CTkButton(sidebar, text=text, anchor="w", height=38, corner_radius=8,
                            font=("Segoe UI", 13), fg_color="transparent",
                            text_color=("gray10", "gray90"),
                            hover_color=MUTED_HOVER, command=lambda: self.show(name))
        btn.grid(row=row, column=0, padx=12, pady=4, sticky="ew")
        return btn

    # ── Compte / licence ────────────────────────────────────────────
    def _refresh_account(self):
        lic = self.license
        self.user_avatar.configure(text=(lic.email[:1].upper() or "?"))
        self.user_name.configure(text=lic.email or "—")
        self.user_plan.configure(
            text=f"{lic.plan} · {lic.days_left()} j" if lic.is_valid() else "—")

    def _apply_license(self):
        """Verrouille les fonctions selon les features de la licence."""
        can_montage = self.license.has("montage")
        self.nav_montage.configure(
            state="normal" if can_montage else "disabled",
            text="3   Montage" if can_montage else "3   Montage (verrouillé)")

    def _logout(self):
        licensing.logout()
        self.license = licensing.License()
        self._render()

    def show(self, name):
        self.pages[name].tkraise()
        for key, btn in (("classify", self.nav_classify),
                         ("review", self.nav_review),
                         ("montage", self.nav_montage),
                         ("help", self.nav_help)):
            if str(btn.cget("state")) == "disabled":
                continue
            active = key == name
            btn.configure(fg_color=BRAND_RED if active else "transparent",
                          text_color="white" if active else ("gray10", "gray90"))

    def _set_theme(self, value):
        ctk.set_appearance_mode(THEMES[value])


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
