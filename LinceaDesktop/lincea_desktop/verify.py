"""Page Verifier, cote Python : lecture du dossier trie et corrections
(deplacer, confirmer, supprimer, creer un numero).

Memes regles que classifier/src/pages/review.py : un fichier se deplace
avec ses images (crop, image complete), sans jamais ecraser un homonyme, et
seuls des numeros valides sont acceptes. Les chemins echanges avec
l'interface sont RELATIFS au dossier ouvert (jamais un chemin libre).
"""
import re
import shutil
from pathlib import Path

from rallye_common import (PHOTO_EXTENSIONS, dedupe_dest_path, is_valid_number, media_in,
                           natural_key, rename_sidecar, sidecars_of)

from .winsupport import is_reserved_name, retry_on_lock

DOUBT = "_A_VERIFIER"
NORES = "_SANS_RESULTAT"
ILLEGIBLE = "_ILLISIBLE"
# Nom de dossier libre (« 09TRD », « Ouvreuse »...) : on refuse seulement ce
# qui casserait le rangement ou le systeme de fichiers.
MAX_NAME = 40
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_TIMECODE = re.compile(r"_p(\d{2})_(\d{2})h(\d{2})m(\d{2})s$")


class VerifyError(Exception):
    """Erreur affichable telle quelle."""


class Verifier:
    def __init__(self, root):
        self.root = Path(root)
        if not self.root.is_dir():
            raise VerifyError("Dossier introuvable.")

    # ── Chemins ───────────────────────────────────────────────────────────
    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def path(self, rel: str) -> Path:
        p = (self.root / (rel or "")).resolve()
        root = self.root.resolve()
        if p != root and root not in p.parents:
            raise VerifyError("Chemin hors du dossier ouvert.")
        return p

    # ── Lecture ───────────────────────────────────────────────────────────
    def _subdirs(self, folder: Path):
        try:
            return sorted((d for d in folder.iterdir() if d.is_dir()),
                          key=lambda d: natural_key(d.name))
        except OSError:
            return []

    def _node(self, folder: Path, label=None):
        children = [self._node(d) for d in self._subdirs(folder)]
        count = len(media_in(folder))
        return {"name": folder.name, "label": label or folder.name, "rel": self.rel(folder),
                "count": count, "total": count + sum(c["total"] for c in children),
                "children": children}

    def tree(self) -> dict:
        """Dossiers a afficher : a verifier, sans resultat, numeros (les
        dossiers techniques _DEBUG, _MONTAGES... sont masques)."""
        doubt = self.root / DOUBT
        nores = self.root / NORES
        numbers = [self._node(d) for d in self._subdirs(self.root) if not d.name.startswith("_")]
        doubt_node = None
        if doubt.is_dir():
            doubt_node = self._node(doubt, "À vérifier")
            for c in doubt_node["children"]:
                if c["name"] == ILLEGIBLE:
                    c["label"] = "Numéro illisible"
        return {
            "root": str(self.root),
            "doubt": doubt_node,
            "nores": self._node(nores, "Sans résultat") if nores.is_dir() else None,
            "numbers": numbers,
            "todo": doubt_node["total"] if doubt_node else 0,
            "classified": sum(n["total"] for n in numbers),
        }

    def files(self, rel: str) -> list:
        folder = self.path(rel)
        if not folder.is_dir():
            raise VerifyError("Ce dossier n'existe plus.")
        out = []
        for f in media_in(folder):
            photo = f.suffix.lower() in PHOTO_EXTENSIONS
            crop = (next((s for s in sidecars_of(f) if s.stem.endswith("_crop")), None)
                    if photo else self._crop(f))
            full = next((s for s in sidecars_of(f) if s.stem.endswith("_full")), None)
            m = _TIMECODE.search(crop.stem if crop else f.stem)
            out.append({
                "name": f.name, "rel": self.rel(f), "kind": "photo" if photo else "video",
                "crop": self.rel(crop) if crop else None,
                "full": self.rel(full) if full else None,
                "timecode": f"{m.group(2)}:{m.group(3)}:{m.group(4)}" if m else None,
                "size": f.stat().st_size,
            })
        return sorted(out, key=lambda x: natural_key(x["name"]))

    @staticmethod
    def _crop(clip: Path):
        images = sorted(sidecars_of(clip), key=lambda f: (f.stem.endswith("_full"), f.name))
        return images[0] if images else None

    def numbers(self) -> list:
        return [d.name for d in self._subdirs(self.root) if not d.name.startswith("_")]

    # ── Corrections ───────────────────────────────────────────────────────
    def clean_target(self, target: str) -> str:
        """Nom du dossier cible. Un numero de course standard est mis en
        majuscules (0b -> 0B) ; un dossier existant est reutilise quelle que
        soit la casse ; sinon le nom est garde tel que tape."""
        target = (target or "").strip()
        if target == NORES:
            return target
        if not target:
            raise VerifyError("Indique un nom de dossier.")
        if len(target) > MAX_NAME:
            raise VerifyError(f"Nom trop long ({MAX_NAME} caractères au plus).")
        if _FORBIDDEN.search(target) or target in (".", "..") or target.endswith((".", " ")):
            raise VerifyError("Ce nom contient des caractères interdits dans un nom de dossier "
                              "(/ \\ : * ? \" < > |).")
        if target.startswith("_"):
            raise VerifyError("Les noms qui commencent par « _ » sont réservés à Lincea.")
        if is_reserved_name(target):
            raise VerifyError(f"« {target} » est un nom réservé par Windows : choisis-en un autre.")
        if is_valid_number(target.upper()):
            target = target.upper()
        for existing in self.numbers():
            if existing.casefold() == target.casefold():
                return existing
        return target

    def move(self, rel: str, target: str) -> dict:
        """Deplace le fichier (et ses images) vers <numero>/ ou _SANS_RESULTAT/.
        Renvoie {"rel": nouveau chemin, "folder": dossier cible}."""
        target = self.clean_target(target)
        clip = self.path(rel)
        if not clip.is_file():
            raise VerifyError("Ce fichier n'existe plus.")
        dest = self.root / target
        if dest.resolve() == clip.parent.resolve():
            raise VerifyError(f"Le fichier est déjà dans « {target} ».")
        dest.mkdir(parents=True, exist_ok=True)
        sidecars = sidecars_of(clip)
        # Nom deja pris dans la cible (deux cartes SD avec un C0001.MP4) : on
        # renomme au lieu d'ecraser, et les images suivent le nouveau nom.
        new_clip = dedupe_dest_path(dest / clip.name)
        # retry_on_lock : sous Windows, un fichier tenu un instant (antivirus,
        # apercu de l'Explorateur) refuse d'etre deplace (WinError 32).
        retry_on_lock(shutil.move, str(clip), str(new_clip))
        for f in sidecars:
            name = rename_sidecar(f.stem, clip.stem, new_clip.stem) + f.suffix
            retry_on_lock(shutil.move, str(f), str(dedupe_dest_path(dest / name)))
        self._prune(clip.parent)
        return {"rel": self.rel(new_clip), "folder": target}

    @staticmethod
    def suggested_for_folder(rel: str):
        """Numero propose pour les fichiers de _A_VERIFIER/<numero>/ (le moteur
        l'a lu sans en etre sur) ; None ailleurs."""
        parts = Path(rel or "").parts
        if len(parts) == 2 and parts[0] == DOUBT and parts[1] != ILLEGIBLE:
            return parts[1]
        return None

    def restore(self, rel: str, folder_rel: str) -> dict:
        """Annule un deplacement : remet le fichier (et ses images) dans
        `folder_rel`, recree au besoin."""
        clip = self.path(rel)
        dest = self.path(folder_rel)
        if not clip.is_file():
            raise VerifyError("Ce fichier n'existe plus.")
        dest.mkdir(parents=True, exist_ok=True)
        sidecars = sidecars_of(clip)
        new_clip = dedupe_dest_path(dest / clip.name)
        # retry_on_lock : sous Windows, un fichier tenu un instant (antivirus,
        # apercu de l'Explorateur) refuse d'etre deplace (WinError 32).
        retry_on_lock(shutil.move, str(clip), str(new_clip))
        for f in sidecars:
            name = rename_sidecar(f.stem, clip.stem, new_clip.stem) + f.suffix
            retry_on_lock(shutil.move, str(f), str(dedupe_dest_path(dest / name)))
        self._prune(clip.parent)
        return {"rel": self.rel(new_clip)}

    def delete_folder(self, rel: str) -> None:
        """Supprime un dossier de numero VIDE (plus aucune video ni photo)."""
        folder = self.path(rel)
        if folder == self.root.resolve() or folder.name in (DOUBT, NORES) \
                or folder.parent.resolve() not in (self.root.resolve(), (self.root / DOUBT).resolve()):
            raise VerifyError("Ce dossier ne peut pas être supprimé.")
        remaining = media_in(folder)
        if remaining:
            raise VerifyError(f"Vide-le d'abord : {len(remaining)} fichier(s) encore dedans.")
        retry_on_lock(shutil.rmtree, folder)

    def delete(self, rel: str) -> None:
        clip = self.path(rel)
        if not clip.is_file():
            raise VerifyError("Ce fichier n'existe plus.")
        folder = clip.parent
        for f in [clip] + sidecars_of(clip):
            retry_on_lock(f.unlink, missing_ok=True)
        self._prune(folder)

    def create(self, name: str) -> str:
        name = self.clean_target(name)
        if name == NORES:
            raise VerifyError("Nom réservé.")
        dest = self.root / name
        if dest.exists() or name in self.numbers():
            raise VerifyError(f"Le dossier « {name} » existe déjà.")
        dest.mkdir(parents=True)
        return name

    def _prune(self, folder: Path) -> None:
        """Supprime les dossiers DEVENUS vides sous _A_VERIFIER (un numero douteux
        entierement corrige disparait de la liste). Jamais un dossier de numero
        de la racine : l'utilisateur a pu le creer expres."""
        doubt = (self.root / DOUBT).resolve()
        folder = folder.resolve()
        while folder != doubt and doubt in folder.parents:
            if any(folder.iterdir()):
                return
            folder.rmdir()
            folder = folder.parent
