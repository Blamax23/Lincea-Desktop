from pathlib import Path
from threading import Event
from typing import Callable, Optional

from engine import run_basic_pipeline, run_photo_pipeline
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
    media_mode: str = "video",
    **engine_kwargs,
) -> dict:
    """Aiguille vers le bon moteur selon le modèle ET le type de média
    (video/photo), en transmettant tous les paramètres."""
    engine_name = resolve_engine_name(model_path)

    if on_event is not None:
        suffix = " (photos)" if media_mode == "photo" else ""
        on_event({"type": "info", "message": f"Moteur selectionne: {engine_name}{suffix}"})

    if engine_name == "tennis":
        pipeline = run_tennis_pipeline
    elif media_mode == "photo":
        pipeline = run_photo_pipeline
    else:
        pipeline = run_basic_pipeline

    return pipeline(
        input_dir=input_dir,
        output_dir=output_dir,
        model_path=model_path,
        on_event=on_event,
        stop_event=stop_event,
        **engine_kwargs,
    )
