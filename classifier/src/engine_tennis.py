"""Point d'entree specifique tennis (numeros de dossards) - scaffolding
volontaire, pas du code mort orphelin.

engine_router.py route ici automatiquement des qu'un modele nomme
"tennis.pt" est present dans src/models/ (voir _detect_engine). Aucun
modele tennis n'est fourni pour l'instant : c'est un point d'extension
prepare pour la piste "elargir a d'autres disciplines" (tennis, karting,
moto...) evoquee comme perspective de croissance - meme moteur de vote
multi-frames, juste les regles OCR/filtres a specialiser le jour ou un
modele tennis existe.
"""
from threading import Event
from typing import Callable, Optional

from engine import run_basic_pipeline


def run_tennis_pipeline(
    input_dir: str,
    output_dir: str,
    model_path: str,
    on_event: Optional[Callable[[dict], None]] = None,
    stop_event: Optional[Event] = None,
    **engine_kwargs,
) -> dict:
    # Base tennis: pour l'instant, meme logique que le moteur basic.
    # Tu pourras specialiser ici les regles OCR, filtres et post-traitements tennis.
    return run_basic_pipeline(
        input_dir=input_dir,
        output_dir=output_dir,
        model_path=model_path,
        on_event=on_event,
        stop_event=stop_event,
        **engine_kwargs,
    )
