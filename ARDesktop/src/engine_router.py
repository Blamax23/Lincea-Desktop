from pathlib import Path
from threading import Event
from typing import Callable, Optional

from engine import run_basic_pipeline
from engine_tennis import run_tennis_pipeline


def resolve_engine_name(model_path: str) -> str:
    model_stem = Path(model_path).stem.lower()
    if model_stem == "tennis":
        return "tennis"
    if model_stem == "rallye":
        return "rallye"
    return "rallye"


def run_pipeline_for_model(
    input_dir: str,
    output_dir: str,
    model_path: str,
    on_event: Optional[Callable[[dict], None]] = None,
    stop_event: Optional[Event] = None,
    **engine_kwargs,
) -> dict:
    """Aiguille vers le bon moteur selon le modèle, en transmettant tous les paramètres."""
    engine_name = resolve_engine_name(model_path)

    if on_event is not None:
        on_event({"type": "info", "message": f"Moteur selectionne: {engine_name}"})

    pipeline = run_tennis_pipeline if engine_name == "tennis" else run_basic_pipeline
    return pipeline(
        input_dir=input_dir,
        output_dir=output_dir,
        model_path=model_path,
        on_event=on_event,
        stop_event=stop_event,
        **engine_kwargs,
    )
