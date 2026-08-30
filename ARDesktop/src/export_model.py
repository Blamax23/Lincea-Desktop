"""Exporte le modèle YOLO (.pt) vers un format COMPILÉ et rapide, sans rien
changer au réseau ni aux poids -> la précision reste identique, l'inférence
devient beaucoup plus rapide.

  - Mac Apple Silicon  -> CoreML (.mlpackage)  : tourne sur le Neural Engine
  - PC CPU Intel       -> OpenVINO (_openvino_model)
  - Portable / autre   -> ONNX (.onnx)

Le moteur (engine.py) détecte automatiquement le fichier exporté placé À CÔTÉ
du .pt et l'utilise à la place — rien d'autre à faire.

Usage :
    python3 export_model.py <chemin_du_modele.pt> [imgsz] [format]

    imgsz  : résolution figée à l'export (défaut 960 = haute résolution pour
             les voitures lointaines). Doit correspondre à ce que tu utilises.
    format : coreml | openvino | onnx (défaut = auto selon la machine).
"""
import sys
import json
import platform
from pathlib import Path


def _auto_format() -> str:
    if sys.platform == "darwin" and platform.machine() in ("arm64", "aarch64"):
        return "coreml"
    if sys.platform.startswith("win") or sys.platform.startswith("linux"):
        return "openvino"
    return "onnx"


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2

    model_path = Path(sys.argv[1]).expanduser().resolve()
    imgsz = int(sys.argv[2]) if len(sys.argv) > 2 else 960
    fmt = sys.argv[3].lower() if len(sys.argv) > 3 else _auto_format()

    if not model_path.is_file():
        print(f"ERREUR: modèle introuvable : {model_path}")
        return 1

    print(f"Modèle  : {model_path.name}")
    print(f"Format  : {fmt}")
    print(f"imgsz   : {imgsz}")
    print("Export en cours (peut prendre 1-2 min)...\n")

    try:
        from ultralytics import YOLO
    except Exception as e:
        print(f"ERREUR: ultralytics absent ({e}). Installe les dépendances d'abord.")
        return 1

    model = YOLO(str(model_path))
    try:
        out = model.export(format=fmt, imgsz=imgsz)
    except Exception as e:
        msg = str(e)
        if fmt == "coreml" and "coremltools" in msg.lower():
            print("ERREUR: il manque coremltools. Installe-le puis relance :")
            print("    pip install coremltools")
            return 1
        if fmt == "openvino" and "openvino" in msg.lower():
            print("ERREUR: il manque openvino. Installe-le puis relance :")
            print("    pip install openvino")
            return 1
        print(f"ERREUR pendant l'export : {e}")
        return 1

    # Sidecar : indique au moteur l'imgsz figé dans le modèle exporté.
    sidecar = model_path.with_suffix("").with_name(model_path.stem + ".export.json")
    sidecar.write_text(json.dumps({
        "format": fmt,
        "imgsz": imgsz,
        "source": model_path.name,
        "exported": str(out),
    }, indent=2))

    print(f"\n✅ Export terminé : {out}")
    print(f"   Sidecar : {sidecar.name}")
    print("\nLe moteur utilisera AUTOMATIQUEMENT ce modèle accéléré au prochain")
    print("traitement (rien d'autre à configurer). Précision identique, vitesse ↑.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
