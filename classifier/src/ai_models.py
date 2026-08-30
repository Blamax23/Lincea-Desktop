"""Source UNIQUE des modèles d'IA proposés pour la review.

👉 Les modèles évoluent vite : pour en ajouter / changer / retirer, il suffit
d'éditer la liste MODELS ci-dessous. Rien d'autre à toucher dans l'app.

Chaque entrée :
  - name     : le vrai nom affiché à l'utilisateur (ex. "Gemini 2.5 Flash")
  - id       : l'identifiant technique passé au moteur (ex. "gemini-2.5-flash")
  - provider : "google" | "anthropic" | "openai" ... (routage futur)
  - default  : True pour le modèle sélectionné par défaut (un seul)
"""

MODELS = [
    {"name": "Gemini 2.5 Flash", "id": "gemini-2.5-flash", "provider": "google", "default": True},
    {"name": "Gemini 2.5 Pro",   "id": "gemini-2.5-pro",   "provider": "google", "default": False},
    # Exemples pour plus tard — décommente/ajuste quand le routage multi-fournisseurs sera prêt :
    # {"name": "Claude Sonnet 4.5", "id": "claude-sonnet-4-5", "provider": "anthropic", "default": False},
    # {"name": "GPT-5",             "id": "gpt-5",             "provider": "openai",    "default": False},
]


def names() -> list:
    """Noms affichables, dans l'ordre."""
    return [m["name"] for m in MODELS]


def default_name() -> str:
    for m in MODELS:
        if m.get("default"):
            return m["name"]
    return MODELS[0]["name"] if MODELS else ""


def id_for(name: str) -> str:
    for m in MODELS:
        if m["name"] == name:
            return m["id"]
    return MODELS[0]["id"] if MODELS else "gemini-2.5-flash"


def provider_for(name: str) -> str:
    for m in MODELS:
        if m["name"] == name:
            return m["provider"]
    return "google"
