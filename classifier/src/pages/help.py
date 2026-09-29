"""Page "Aide" : démarrage rapide en 3 étapes, où sont rangés les fichiers,
puis questions fréquentes (repliables) et lexique des réglages avancés.

Écrite pour quelqu'un qui ouvre l'app pour la première fois : phrases
courtes, vocabulaire de l'utilisateur (vidéo, photo, numéro, dossier),
jamais celui du code (YOLO, OCR, crop...) sauf dans le lexique avancé.
"""
import customtkinter as ctk

from theme import F_TITLE, F_SECTION, F_MONO, BRAND_RED, MUTED_HOVER

CARD = ("gray92", "gray17")
TEXT = ("gray20", "gray80")

QUICK_START = [
    ("Classer",
     "Choisis le dossier de tes vidéos (ou photos) et un dossier de sortie, "
     "puis clique sur « Démarrer le tri ». L'app crée un dossier par numéro."),
    ("Vérifier",
     "Ouvre le résultat, regarde les fichiers « à vérifier » et déplace ceux "
     "qui sont mal rangés vers le bon numéro, en deux clics."),
    ("Montage",
     "Importe le dossier d'un numéro : l'app coupe chaque clip au passage de "
     "la voiture et assemble une vidéo avec une carte de présentation."),
]

FOLDERS = [
    ("12/", "Numéro reconnu avec certitude. Rien à faire."),
    ("_A_VERIFIER/12/", "Numéro probable, mais pas certain. Confirme-le ou "
                        "déplace le fichier dans l'étape Vérifier."),
    ("_A_VERIFIER/_ILLISIBLE/", "Une voiture est visible, mais son numéro "
                                "n'a pas pu être lu."),
    ("_SANS_RESULTAT/", "Aucune voiture détectée."),
    ("_RECAP.csv", "Tableau récapitulatif (s'ouvre dans Excel) : numéro, "
                   "fichier, moment du passage."),
]

FAQ = [
    ("Vidéos ou photos : quelle différence ?",
     "Choisis le mode tout en haut de la page Classer.\n\n"
     "Vidéos : l'app lit le numéro sur de nombreuses images de la vidéo et "
     "garde celui qui revient le plus souvent. Plus la voiture reste à "
     "l'écran, plus le résultat est sûr.\n\n"
     "Photos : chaque photo est analysée seule. L'app lit le numéro de "
     "plusieurs façons (contraste, noir et blanc...) et le considère comme "
     "sûr quand ces lectures sont d'accord. S'il y a plusieurs voitures sur "
     "la photo, elle est copiée dans le dossier de chaque numéro reconnu."),

    ("Comment l'app décide qu'un numéro est sûr ?",
     "Un numéro va dans son dossier (ex. 12/) quand il est lu clairement :\n"
     "•  en vidéo, sur plusieurs images différentes ;\n"
     "•  en photo, de la même façon par plusieurs lectures, sans hésitation "
     "avec un autre numéro.\n\n"
     "Sinon il va dans _A_VERIFIER/12/ : mieux vaut te demander de confirmer "
     "que ranger un fichier au mauvais endroit.\n\n"
     "Si tu as chargé la liste des engagés, elle a le dernier mot : un numéro "
     "qui n'y figure pas reste toujours à vérifier."),

    ("Il y a beaucoup de fichiers « à vérifier », que faire ?",
     "1.  Charge la liste des engagés (page Classer). C'est le moyen le plus "
     "efficace : les numéros de la liste sont confirmés automatiquement.\n"
     "2.  Lance la review IA : quand l'IA lit le même numéro que l'app, le "
     "fichier sort automatiquement de « à vérifier ».\n"
     "3.  Voitures petites ou lointaines : choisis le préréglage « Précis » "
     "dans les paramètres avancés.\n"
     "4.  Il reste le contrôle manuel dans l'étape Vérifier."),

    ("Une vidéo filme plusieurs voitures (caméra fixe)",
     "Par défaut, l'app considère qu'une vidéo = une voiture. Si ta caméra "
     "en filme plusieurs, coche « Détecter plusieurs voitures dans une même "
     "vidéo » (bloc « Plusieurs voitures par vidéo »). L'app repère alors chaque "
     "passage et crée un clip par voiture, rangé dans le dossier de son "
     "numéro. Même deux voitures qui se suivent de près sont séparées.\n\n"
     "Si le numéro est mal lu un moment (soleil sur le pare-brise, reflet, "
     "numéro caché), l'app voit que c'est la même voiture qui continue sa "
     "route : elle garde la bonne lecture et note l'autre comme « lecture "
     "écartée » dans le journal.\n\n"
     "Une vidéo qui ne montre qu'une voiture est rangée entière. Une très "
     "longue vidéo avec une seule voiture est découpée autour de son passage.\n\n"
     "•  Écart entre passages : combien de secondes sans voiture séparent "
     "deux passages (2 s par défaut).\n"
     "•  Marge des clips : secondes gardées avant et après chaque voiture.\n"
     "•  Images mini par passage : en dessous, une détection trop brève est "
     "ignorée (reflet, passant...).\n\n"
     "La découpe en clips nécessite ffmpeg. Sans lui, la vidéo entière est "
     "copiée dans le dossier de chaque voiture."),

    ("À quoi sert la liste des engagés ?",
     "C'est la liste officielle des numéros de l'épreuve (fichier CSV, texte "
     "ou PDF). Elle aide l'app à trancher entre deux lectures proches "
     "(13 ou 18 ?) et confirme les bons numéros.\n\n"
     "Mode strict : les numéros absents de la liste sont complètement ignorés. "
     "À cocher seulement si la liste est complète et à jour."),

    ("Qu'est-ce que la review IA ?",
     "Une intelligence artificielle relit les images après le tri, comme un "
     "deuxième avis :\n"
     "•  elle confirme le numéro : le fichier est confirmé (et sort de "
     "« à vérifier » s'il y était) ;\n"
     "•  elle lit un autre numéro : le fichier passe en « à vérifier » pour "
     "que tu tranches (ou il est corrigé directement si la liste des engagés "
     "donne raison à l'IA).\n\n"
     "Coche « Lancer la review IA automatiquement après le tri », ou lance-la "
     "plus tard avec le bouton à droite de la page Classer. Elle nécessite "
     "une connexion internet ; un rapport _REVIEW_IA.csv est écrit à la fin."),

    ("Corriger un fichier mal rangé",
     "Page Vérifier :\n"
     "1.  « Depuis le dernier tri » charge le résultat (ou « Charger un "
     "dossier... » pour un autre).\n"
     "2.  À gauche, clique sur un numéro (ou déplie _A_VERIFIER).\n"
     "3.  Au milieu, clique sur un fichier : son aperçu s'affiche à droite. "
     "« Lire » l'ouvre dans ton lecteur.\n"
     "4.  Choisis le bon numéro dans la liste puis « Déplacer le fichier ».\n\n"
     "« + Nouveau » crée un numéro qui n'existe pas encore.\n\n"
     "Pour des photos, passe en affichage « Photos » (en haut) : cliquer sur "
     "un numéro affiche directement ses photos en grand. Double-clic sur une "
     "photo pour l'ouvrir."),

    ("Créer un montage",
     "Page Montage :\n"
     "1.  « Importer un dossier » : choisis le dossier d'un numéro.\n"
     "2.  Remets les clips dans l'ordre avec les flèches.\n"
     "3.  Remplis rallye, date, pilote... et ajoute un logo si tu veux : ils "
     "apparaissent sur la carte de présentation.\n"
     "4.  « Générer le montage » : l'app coupe chaque clip au passage de la "
     "voiture et assemble le tout."),

    ("Le tri est trop lent",
     "•  Ouvre « Paramètres avancés » et choisis le préréglage « Rapide ».\n"
     "•  Coche « Arrêt anticipé » et « Variantes OCR réduites ».\n"
     "•  Teste d'abord sur un petit dossier pour estimer la durée totale.\n"
     "•  Un ordinateur avec carte graphique NVIDIA ou un Mac récent est "
     "utilisé automatiquement, rien à régler."),

    ("L'app ne trouve aucune vidéo",
     "Vérifie que le dossier de sortie n'est pas le même que le dossier "
     "d'entrée, ni un dossier qui le contient. Choisis un dossier de sortie "
     "séparé (par exemple sur le bureau)."),

    ("J'ai arrêté le tri (ou l'ordinateur s'est éteint)",
     "Relance simplement le tri avec les mêmes dossiers : grâce à « Reprendre "
     "si interrompu », les fichiers déjà traités sont sautés. Décoche cette "
     "option pour tout refaire depuis le début."),
]

ADVANCED = [
    ("Résolution YOLO", "Taille d'image utilisée pour repérer les numéros. "
                        "Plus haut : voit les voitures lointaines, mais plus lent."),
    ("Crops lus / passage", "Nombre d'images lues pour décider du numéro d'une "
                            "voiture (vidéo uniquement). Plus haut : plus sûr, plus lent."),
    ("Confiance YOLO min", "En dessous, une zone détectée est ignorée."),
    ("Confiance OCR min", "En dessous, une lecture de numéro est ignorée."),
    ("Netteté min", "Les images plus floues que ce seuil sont écartées."),
    ("Images mini (fiable)", "En vidéo, nombre d'images où le numéro doit être "
                             "lu pour être sûr."),
    ("Préréglages", "Rapide / Équilibré / Précis remplissent les champs ci-dessus. "
                    "« Auto-détection » choisit selon ton ordinateur (fait au démarrage)."),
    ("Arrêt anticipé", "Arrête la lecture d'une voiture dès que son numéro est évident."),
    ("Variantes OCR réduites", "Lit chaque image de 2 façons au lieu de 4. Plus rapide, "
                               "un peu moins sûr (surtout en photo)."),
    ("Activer la détection OCR", "Mode de lecture alternatif. Laisse décoché sauf "
                                 "si on te le demande."),
    ("Mode diagnostic", "Enregistre des détails techniques dans _DEBUG pour analyser "
                        "un problème (vidéo uniquement)."),
]


class HelpPage(ctk.CTkFrame):
    """Aide utilisateur : démarrage rapide, dossiers, FAQ repliable, lexique."""

    def __init__(self, master):
        super().__init__(master, fg_color="transparent")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._wrapped = []  # (label, marge) : texte recalé sur la largeur dispo

        ctk.CTkLabel(self, text="Aide", font=F_TITLE).grid(
            row=0, column=0, sticky="w", padx=4)
        ctk.CTkLabel(self, text="Trier un rallye se fait en trois étapes, dans l'ordre "
                                "du menu de gauche.",
                     text_color="gray").grid(row=1, column=0, sticky="w", padx=4, pady=(0, 12))

        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.grid(row=2, column=0, sticky="nsew")
        self.body.grid_columnconfigure(0, weight=1)

        self._quick_start(row=0)
        self._section_title("Où sont rangés mes fichiers ?", row=1)
        self._folders(row=2)
        self._section_title("Questions fréquentes", row=3)
        faq = ctk.CTkFrame(self.body, fg_color="transparent")
        faq.grid(row=4, column=0, sticky="ew")
        faq.grid_columnconfigure(0, weight=1)
        for i, (question, answer) in enumerate(FAQ):
            self._faq_item(faq, i, question, answer)
        self._section_title("Réglages avancés", row=5)
        self._advanced(row=6)

        self.body.bind("<Configure>", self._rewrap)

    # ── Blocs ────────────────────────────────────────────────────────────
    def _section_title(self, text, row):
        ctk.CTkLabel(self.body, text=text, font=F_SECTION).grid(
            row=row, column=0, sticky="w", padx=4, pady=(18, 6))

    def _paragraph(self, parent, text, margin, **grid):
        lbl = ctk.CTkLabel(parent, text=text, justify="left", anchor="w",
                           text_color=TEXT, wraplength=600)
        lbl.grid(sticky="w", **grid)
        self._wrapped.append((lbl, margin))
        return lbl

    def _quick_start(self, row):
        wrap = ctk.CTkFrame(self.body, fg_color="transparent")
        wrap.grid(row=row, column=0, sticky="ew")
        for i, (title, text) in enumerate(QUICK_START):
            wrap.grid_columnconfigure(i, weight=1, uniform="step")
            card = ctk.CTkFrame(wrap, fg_color=CARD, corner_radius=12)
            card.grid(row=0, column=i, sticky="nsew", padx=(4 if i == 0 else 6, 4 if i == 2 else 6))
            card.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(card, text=str(i + 1), width=30, height=30, corner_radius=15,
                         fg_color=BRAND_RED, text_color="white",
                         font=("Segoe UI", 14, "bold")).grid(row=0, column=0, padx=(14, 8), pady=(14, 6))
            ctk.CTkLabel(card, text=title, font=F_SECTION, anchor="w").grid(
                row=0, column=1, sticky="w", pady=(14, 6))
            lbl = ctk.CTkLabel(card, text=text, justify="left", anchor="w",
                               text_color=TEXT, wraplength=220)
            lbl.grid(row=1, column=0, columnspan=2, sticky="w", padx=14, pady=(0, 14))
            self._wrapped.append((lbl, -3))  # négatif = un tiers de la largeur

    def _folders(self, row):
        card = ctk.CTkFrame(self.body, fg_color=CARD, corner_radius=12)
        card.grid(row=row, column=0, sticky="ew", padx=4)
        card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(card, text="Dans le dossier de sortie :", text_color="gray").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(12, 4))
        for i, (name, meaning) in enumerate(FOLDERS, start=1):
            ctk.CTkLabel(card, text=name, font=F_MONO, anchor="w").grid(
                row=i, column=0, sticky="nw", padx=(14, 18), pady=5)
            self._paragraph(card, meaning, margin=260, row=i, column=1, padx=(0, 14), pady=5)
        ctk.CTkFrame(card, height=8, fg_color="transparent").grid(row=len(FOLDERS) + 1, column=0)

    def _faq_item(self, parent, index, question, answer):
        item = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=10)
        item.grid(row=index, column=0, sticky="ew", padx=4, pady=3)
        item.grid_columnconfigure(0, weight=1)
        btn = ctk.CTkButton(item, text=question, anchor="w", height=40,
                            font=("Segoe UI", 13, "bold"), fg_color="transparent",
                            text_color=("gray10", "gray90"), hover_color=MUTED_HOVER)
        btn.grid(row=0, column=0, sticky="ew", padx=4, pady=2)
        sign = ctk.CTkLabel(item, text="+", width=24, font=("Segoe UI", 16, "bold"),
                            text_color="gray")
        sign.grid(row=0, column=1, padx=(0, 12))
        answer_lbl = self._paragraph(item, answer, margin=60, row=1, column=0, columnspan=2,
                                     padx=16, pady=(0, 14))
        answer_lbl.grid_remove()

        def toggle(_event=None):
            if answer_lbl.winfo_ismapped():
                answer_lbl.grid_remove()
                sign.configure(text="+")
            else:
                answer_lbl.grid()
                sign.configure(text="−")

        btn.configure(command=toggle)
        sign.bind("<Button-1>", toggle)

    def _advanced(self, row):
        card = ctk.CTkFrame(self.body, fg_color=CARD, corner_radius=12)
        card.grid(row=row, column=0, sticky="ew", padx=4, pady=(0, 12))
        card.grid_columnconfigure(1, weight=1)
        self._paragraph(card, "À ne modifier que si le résultat par défaut ne te convient "
                              "pas. Ils se trouvent dans « Paramètres avancés », page Classer.",
                        margin=40, row=0, column=0, columnspan=2, padx=14, pady=(12, 6))
        for i, (name, meaning) in enumerate(ADVANCED, start=1):
            ctk.CTkLabel(card, text=name, font=("Segoe UI", 12, "bold"), anchor="w").grid(
                row=i, column=0, sticky="nw", padx=(14, 18), pady=4)
            self._paragraph(card, meaning, margin=260, row=i, column=1, padx=(0, 14), pady=4)
        ctk.CTkFrame(card, height=8, fg_color="transparent").grid(row=len(ADVANCED) + 1, column=0)

    # ── Mise en page ─────────────────────────────────────────────────────
    def _rewrap(self, event):
        """Adapte la largeur de retour à la ligne à la fenêtre (sinon le texte
        reste figé sur une largeur arbitraire, trop large ou trop étroite)."""
        width = event.width
        for lbl, margin in self._wrapped:
            if margin < 0:
                target = width // -margin - 50
            else:
                target = width - margin
            lbl.configure(wraplength=max(200, target))
