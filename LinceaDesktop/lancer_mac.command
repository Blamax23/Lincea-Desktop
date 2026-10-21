#!/bin/bash
# Lance Lincea Desktop avec l'environnement Python du moteur (classifier/.venv).
set -e
cd "$(dirname "$0")"
PY="../classifier/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "ERREUR : environnement introuvable. Lance d'abord classifier/lancer_mac.command une fois."
  exit 1
fi
if ! "$PY" -c "import webview" >/dev/null 2>&1; then
  echo "Installation de pywebview..."
  "$PY" -m pip install -r requirements.txt
fi
exec "$PY" app.py
