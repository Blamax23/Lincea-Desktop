"""Page "Aide" : documentation utilisateur détaillée, dans l'ordre de la
barre latérale (Classer -> Vérifier -> Montage).
"""
import customtkinter as ctk

from theme import F_TITLE, F_SECTION

class HelpPage(ctk.CTkFrame):
    """Explique en clair comment fonctionne l'application."""

    SECTIONS = [
        ("🏁 En bref",
         "L'application trie automatiquement tes vidéos (ou photos) de rallye par "
         "numéro de voiture, te laisse vérifier et corriger le résultat, puis "
         "génère un montage titré. Tout se passe en local sur ton ordinateur : "
         "aucune vidéo n'est envoyée sur internet.\n\n"
         "Trois étapes, dans l'ordre : 1 · Classer → 2 · Vérifier → 3 · Montage. "
         "Chaque étape se retrouve dans le menu à gauche, exactement dans cet "
         "ordre."),

        ("1 · Classer — Vidéos ou Photos ?",
         "Tout en haut de la page, le sélecteur « 🎥 Vidéos / 📷 Photos » change "
         "ce que fait l'application :\n"
         "• 🎥 Vidéos : lit le numéro sur plusieurs images d'une même vidéo et "
         "garde le résultat le plus fiable (utile pour une voiture filmée "
         "plusieurs secondes).\n"
         "• 📷 Photos : une seule image à analyser par photo, pensé pour les "
         "photographes. Certains réglages propres à la vidéo (cadence d'analyse, "
         "multi-passages) disparaissent automatiquement dans ce mode."),

        ("1 · Classer — Entrées / sortie / modèle",
         "• Vidéos en entrée (ou Photos en entrée) : le dossier qui contient tes "
         "fichiers bruts, pas encore triés. Le bouton « … » ouvre l'explorateur "
         "de fichiers.\n"
         "• Dossier de sortie : où l'app va créer un sous-dossier par numéro de "
         "voiture trouvé.\n"
         "• Modèle : le modèle d'intelligence artificielle utilisé pour "
         "reconnaître les numéros (choisis-en un dans la liste ; le bouton ↻ "
         "rafraîchit la liste si tu viens d'ajouter un modèle)."),

        ("1 · Classer — Paramètres principaux",
         "• Images analysées / seconde : combien d'images par seconde de vidéo "
         "sont regardées. Plus haut = plus précis mais plus lent (0 = "
         "automatique, l'app choisit pour toi). Absent en mode Photos.\n"
         "• Ranger les vidéos : coche pour que chaque vidéo/photo soit "
         "effectivement copiée (ou déplacée) dans le dossier de son numéro. "
         "Décoche pour juste obtenir un résultat sans rien déplacer.\n"
         "• Déplacer au lieu de copier : si coché, le fichier original est "
         "déplacé (retiré du dossier d'entrée) plutôt que copié.\n"
         "• Reprendre si interrompu : si tu arrêtes le tri en cours de route ou "
         "que ça plante, relancer reprend exactement où ça s'était arrêté, sans "
         "retraiter ce qui est déjà fait."),

        ("1 · Classer — Liste des engagés",
         "Ce sous-bloc (séparé par une ligne, en bas de « Paramètres "
         "principaux ») sert à donner à l'app la liste officielle des numéros "
         "engagés sur l'épreuve, pour l'aider à mieux lire les numéros "
         "ambigus.\n"
         "• Liste des engagés… : charge un fichier (CSV, PDF ou texte) "
         "contenant les numéros. Une fois chargée, son nom s'affiche à côté du "
         "bouton.\n"
         "• Retirer : enlève la liste chargée (le tri se passe alors sans elle).\n"
         "• Mode strict : si coché, un numéro qui n'est PAS dans la liste est "
         "automatiquement considéré comme suspect (même si l'IA l'a bien lu) — "
         "à activer seulement si tu es sûr que la liste est complète et à jour."),

        ("1 · Classer — Paramètres avancés (repliable)",
         "Section technique, à ne toucher que si le tri par défaut n'est pas "
         "assez précis ou trop lent. Clique sur « ▸ Paramètres avancés » pour "
         "l'ouvrir.\n"
         "• Résolution YOLO : taille d'image utilisée pour détecter la voiture. "
         "Plus haut = mieux pour les voitures lointaines/petites, mais plus "
         "lent.\n"
         "• Crops lus / passage : combien d'images de la voiture sont "
         "analysées avant de décider du numéro. Plus haut = plus fiable mais "
         "plus lent.\n"
         "• Confiance YOLO min : en dessous de ce seuil, une détection de "
         "voiture est ignorée (évite les faux positifs).\n"
         "• Confiance OCR min : en dessous de ce seuil, une lecture de numéro "
         "est ignorée.\n"
         "• Netteté min : les images trop floues sont écartées avant lecture.\n"
         "• Frames mini fiable : nombre minimum d'images où le même numéro doit "
         "être vu pour être considéré comme fiable (sinon → _A_VERIFIER).\n"
         "• Préréglages Rapide / Équilibré / Précis : remplissent tous les "
         "champs ci-dessus d'un coup selon le compromis vitesse/précision "
         "voulu.\n"
         "• 🔍 Auto-détection : laisse l'app choisir les réglages selon la "
         "puissance de ton ordinateur (fait automatiquement au démarrage).\n"
         "• Arrêt anticipé : arrête l'analyse d'un passage dès qu'un numéro est "
         "lu avec une confiance très élevée, pour gagner du temps sur les cas "
         "évidents.\n"
         "• Variantes OCR réduites : accélère la lecture en testant moins de "
         "variantes d'image par crop (légère perte de précision possible).\n"
         "• Activer la détection OCR : mode alternatif de lecture, désactivé "
         "par défaut — laisse décoché sauf indication contraire.\n"
         "• Mode diagnostic : enregistre des informations techniques "
         "supplémentaires (utile uniquement pour déboguer un problème avec "
         "Maxime)."),

        ("1 · Classer — Multi-passages (repliable, vidéos uniquement)",
         "À utiliser quand une seule vidéo filme PLUSIEURS voitures qui passent "
         "l'une après l'autre devant une caméra fixe (ex : 2h de plan fixe sur "
         "un point de passage).\n"
         "• Activer le multi-passages : coché, l'app découpe la vidéo en "
         "plusieurs passages (un par voiture) au lieu de la traiter comme une "
         "seule voiture.\n"
         "• Écart entre passages (secondes) : durée de silence (aucune voiture "
         "visible) qui sépare deux passages différents.\n"
         "• Frames mini par passage : nombre minimum d'images nécessaires pour "
         "qu'un passage soit pris en compte (évite de créer un faux passage "
         "pour un mouvement parasite).\n"
         "• Marge des clips (secondes) : durée ajoutée avant/après chaque "
         "passage quand l'app découpe le clip correspondant."),

        ("1 · Classer — Review IA",
         "Une intelligence artificielle (Gemini) revérifie automatiquement les "
         "cas douteux après le tri, et corrige ceux qu'elle est sûre d'avoir "
         "mieux lus que l'OCR classique.\n"
         "• Lancer la review IA automatiquement après le tri : coche pour "
         "l'enchaîner directement à la fin du tri, sans action supplémentaire.\n"
         "• Modèle IA : choisis le modèle d'IA utilisé pour cette vérification. "
         "Inclus dans l'abonnement, aucune clé à configurer toi-même.\n"
         "Tu peux aussi la lancer plus tard, séparément, avec le bouton "
         "« 🤖 Lancer la review IA » à droite."),

        ("1 · Classer — Démarrer / pendant le tri",
         "• Démarrer le tri (ou Démarrer le tri photo) : lance le traitement "
         "avec les réglages ci-dessus.\n"
         "• Arrêter : interrompt le tri en cours (tu pourras reprendre plus "
         "tard grâce à « Reprendre si interrompu »).\n"
         "À droite : une barre de progression, un chronomètre, et un journal "
         "détaillé de ce que fait l'app en direct. Les boutons "
         "« 📂 Vérifier ce dossier » et « 🤖 Lancer la review IA » permettent "
         "d'enchaîner sans ressaisir le dossier de sortie.\n"
         "À la fin, une fenêtre récapitule le nombre de vidéos/photos classées "
         "avec succès, celles à vérifier manuellement, et propose d'ouvrir "
         "directement le dossier « à vérifier » s'il y en a."),

        ("2 · Vérifier — Charger un dossier",
         "• Charger un dossier… : ouvre n'importe quel dossier de sortie déjà "
         "trié.\n"
         "• Depuis le dernier tri : reprend directement le dossier utilisé lors "
         "du dernier passage sur la page Classer.\n"
         "• ↻ : rafraîchit l'affichage (utile si tu as modifié des fichiers "
         "depuis l'extérieur, dans l'explorateur par exemple)."),

        ("2 · Vérifier — Les 3 colonnes",
         "• Numéros (colonne de gauche) : liste tous les dossiers-numéros "
         "trouvés, y compris _A_VERIFIER et _SANS_RESULTAT. Clique sur un "
         "numéro pour voir ses clips. Le bouton « + Nouveau » crée un dossier "
         "vide pour un numéro qui n'existe pas encore (pratique avant d'y "
         "déplacer un clip mal classé).\n"
         "• Clips (colonne du milieu) : les vidéos/photos du numéro "
         "sélectionné.\n"
         "• Aperçu (colonne de droite) : image du clip sélectionné, avec les "
         "actions possibles dessous."),

        ("2 · Vérifier — Actions sur un clip",
         "• ▶ Ouvrir dans le lecteur : lance la vidéo dans ton lecteur "
         "habituel pour la regarder en entier.\n"
         "• Déplacer vers le numéro : liste déroulante (sélection uniquement, "
         "pas de saisie libre pour éviter les fautes de frappe) pour choisir "
         "le bon numéro, puis le bouton « Déplacer le clip » l'y range "
         "réellement.\n"
         "• Supprimer le clip : supprime définitivement le fichier "
         "sélectionné — une confirmation est demandée avant.\n"
         "• 🗑 Supprimer ce dossier vide : supprime un dossier-numéro devenu "
         "vide (par exemple après avoir déplacé tous ses clips ailleurs) — "
         "une confirmation est demandée avant, et l'app refuse si le dossier "
         "contient encore des clips."),

        ("3 · Montage — Import et informations",
         "• Importer un dossier : choisis un dossier-numéro (issu du tri) "
         "contenant les clips à assembler.\n"
         "• Rallye / Date / Pilote / Copilote / Monteur : ces champs "
         "remplissent la carte de présentation générée au début du montage.\n"
         "• Logo… : ajoute un logo (sponsor, écurie...) affiché sur cette "
         "carte de présentation."),

        ("3 · Montage — Réordonner et découper",
         "La liste des clips à gauche se réordonne avec les flèches ▲ ▼ sur "
         "chaque ligne — c'est l'ordre dans lequel les clips apparaîtront dans "
         "le montage final.\n"
         "• Aperçu du clip sélectionné + Rafraîchir l'aperçu : montre le début "
         "et la fin du clip actuellement sélectionné.\n"
         "• Marge avant/après (s) : durée ajoutée avant et après le passage "
         "détecté de la voiture dans chaque clip.\n"
         "• Intro max (s) : durée maximale de la carte de présentation en "
         "début de montage.\n"
         "• Générer le montage : lance l'export final (découpe automatique de "
         "chaque clip, carte d'intro, normalisation vidéo, assemblage)."),

        ("💡 Conseils",
         "• Sur Mac, le GPU (MPS) accélère fortement le tri, c'est automatique, "
         "rien à activer.\n"
         "• Voitures lointaines ou petites à l'image : augmente la Résolution "
         "YOLO dans les paramètres avancés de Classer.\n"
         "• Lance d'abord un petit dossier de test (quelques vidéos) pour "
         "juger la vitesse et la précision avant de traiter un dossier "
         "complet.\n"
         "• En cas de doute sur un numéro, laisse l'app le classer dans "
         "_A_VERIFIER plutôt que de forcer un mauvais résultat — corrige-le "
         "ensuite dans l'étape Vérifier."),
    ]

    def __init__(self, master):
        super().__init__(master, fg_color="transparent")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(self, text="Aide", font=F_TITLE).grid(
            row=0, column=0, sticky="w", padx=4, pady=(0, 12))
        body = ctk.CTkScrollableFrame(self)
        body.grid(row=1, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        for i, (title, text) in enumerate(self.SECTIONS):
            card = ctk.CTkFrame(body, fg_color=("gray92", "gray17"))
            card.grid(row=i, column=0, sticky="ew", padx=4, pady=6)
            card.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(card, text=title, font=F_SECTION, anchor="w").grid(
                row=0, column=0, sticky="w", padx=14, pady=(10, 2))
            ctk.CTkLabel(card, text=text, justify="left", anchor="w",
                        wraplength=820, text_color=("gray20", "gray80")).grid(
                row=1, column=0, sticky="w", padx=14, pady=(0, 12))


