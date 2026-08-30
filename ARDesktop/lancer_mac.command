#!/bin/bash
set -e

cd "$(dirname "$0")"

if [ ! -f "src/app_ctk.py" ]; then
  echo "ERREUR: src/app_ctk.py introuvable"
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "ATTENTION: ffmpeg introuvable (clips/montages desactives). Installe-le: brew install ffmpeg"
fi

if ! python3.11 -c "import tkinter" >/dev/null 2>&1; then
  echo "INFO: module Tk manquant pour Python 3.11, installation: brew install python-tk@3.11"
  brew install python-tk@3.11 || echo "ATTENTION: installe manuellement: brew install python-tk@3.11"
fi

if [ ! -f "src/requirements.txt" ]; then
  echo "ERREUR: src/requirements.txt introuvable"
  exit 1
fi

echo "[1/4] Verification de l'environnement Python..."
if ! command -v python3.11 >/dev/null 2>&1; then
  echo "ERREUR: Python 3.11 est requis."
  echo "Installe-le puis relance: brew install python@3.11"
  exit 1
fi

if [ -x ".venv/bin/python" ]; then
  VENV_VERSION=$(".venv/bin/python" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
  if [ "$VENV_VERSION" != "3.11" ]; then
    echo "Le venv existant est en Python $VENV_VERSION (attendu: 3.11)."
    echo "Recreation du venv..."
    rm -rf .venv
  fi
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "Creation de .venv en Python 3.11..."
  python3.11 -m venv .venv
fi

echo "[2/4] Activation du venv..."
source .venv/bin/activate

echo "[3/4] Installation des dependances..."
python -m pip install --upgrade pip
python -m pip install -r src/requirements.txt

echo "[4/4] Lancement de l'application..."
python src/app_ctk.py
