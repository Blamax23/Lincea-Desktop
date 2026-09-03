"""Edition du build : determine si l'app exige une connexion/licence.

FIGE A LA COMPILATION - ne doit JAMAIS etre lu depuis un fichier de
configuration modifiable par l'utilisateur (.env ou autre) : ce serait un
contournement trivial de la licence pour un client qui arrete de payer.

Pour compiler la version SANS licence (usage de confiance, ex: un ami en
beta) : build_windows_exe.bat free (voir ce script - il bascule cette
valeur a False juste avant PyInstaller puis la restaure a True juste
apres, le depot reste donc toujours commite avec LICENSE_REQUIRED = True).
"""
LICENSE_REQUIRED = True
