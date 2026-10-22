"""Edition de Lincea Desktop : exige-t-elle une connexion / licence ?

FIGEE A LA COMPILATION, jamais lue depuis un fichier modifiable par
l'utilisateur (ce serait un contournement trivial de la licence).

Dans le depot : meme valeur que le moteur (classifier/src/edition.py). Le
build Windows (build_windows.bat, CI) remplace CE fichier par la valeur de
l'edition choisie - licensed : True, free : False - sans toucher a classifier/.
"""
from edition import LICENSE_REQUIRED

__all__ = ["LICENSE_REQUIRED"]
