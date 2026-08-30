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
