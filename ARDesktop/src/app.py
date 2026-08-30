from pathlib import Path
import platform
import queue
import subprocess
import threading
import time

import streamlit as st

from engine_router import run_pipeline_for_model
from montage import build_all_montages


st.set_page_config(page_title="Classificateur Rallye", layout="wide")
st.title("Classificateur de vidéos Adrille Rallye")

APP_DIR = Path(__file__).resolve().parent
MODELS_DIR = APP_DIR / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR = APP_DIR / ".cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
MIDDLE_PATH = APP_DIR / "assets" / "middle.png"
LEFT_PATH = APP_DIR / "assets" / "left.png"
RIGHT_PATH = APP_DIR / "assets" / "right.png"

DEFAULTS = {
    "logs": [],
    "input_dir": "",
    "output_dir": "",
    "frame_step": 3,
    "yolo_conf": 0.20,
    "multi_passage": True,
    "passage_gap": 2.0,
    "sharpness_min": 15.0,
    "min_distinct_frames": 2,
    "video_output": True,
    "video_margin": 5.0,
    "move_video": False,
    "startlist_strict": False,
    "startlist_path": "",
    "run_montage": False,
    "reencode_montage": False,
    "log_render_count": 0,
    "run_active": False,
    "status_text": "Pret",
    "progress_value": 0.0,
}
for key, value in DEFAULTS.items():
    if key not in st.session_state:
        st.session_state[key] = value

if "event_queue" not in st.session_state:
    st.session_state.event_queue = queue.Queue()
if "stop_event" not in st.session_state:
    st.session_state.stop_event = threading.Event()
if "worker_thread" not in st.session_state:
    st.session_state.worker_thread = None

MAX_LOG_LINES = 500


def append_log(message: str) -> None:
    st.session_state.logs.append(message)
    if len(st.session_state.logs) > MAX_LOG_LINES:
        st.session_state.logs = st.session_state.logs[-MAX_LOG_LINES:]


def pick_folder_dialog(title: str) -> str | None:
    system_name = platform.system()

    if system_name == "Windows":
        safe_title = title.replace("'", "")
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "$dialog = New-Object System.Windows.Forms.FolderBrowserDialog;"
            f"$dialog.Description = '{safe_title}';"
            "$dialog.ShowNewFolderButton = $true;"
            "if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {"
            "Write-Output $dialog.SelectedPath"
            "}"
        )
        command = ["powershell", "-NoProfile", "-Command", ps_script]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            return None
        selected = result.stdout.strip()
        return selected if selected else None

    if system_name != "Darwin":
        st.warning("Popup dossier natif disponible sur macOS et Windows.")
        return None

    safe_title = title.replace('"', "")
    command = [
        "osascript",
        "-e",
        f'set selectedFolder to choose folder with prompt "{safe_title}"',
        "-e",
        "POSIX path of selectedFolder",
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        return None
    selected = result.stdout.strip()
    return selected if selected else None


def on_browse_input() -> None:
    picked = pick_folder_dialog("Choisir le dossier des videos")
    if picked:
        st.session_state.input_dir = picked


def on_browse_output() -> None:
    picked = pick_folder_dialog("Choisir le dossier de sortie")
    if picked:
        st.session_state.output_dir = picked


def collect_engine_params() -> dict:
    return {
        "frame_step": int(st.session_state.frame_step),
        "yolo_conf": float(st.session_state.yolo_conf),
        "sharpness_min": float(st.session_state.sharpness_min),
        "min_distinct_frames": int(st.session_state.min_distinct_frames),
        "multi_passage": bool(st.session_state.multi_passage),
        "passage_gap_seconds": float(st.session_state.passage_gap),
        "video_output": bool(st.session_state.video_output),
        "video_margin_seconds": float(st.session_state.video_margin),
        "move_video": bool(st.session_state.move_video),
        "startlist_path": st.session_state.startlist_path or None,
        "startlist_strict": bool(st.session_state.startlist_strict),
    }


def _new_run(status: str) -> None:
    st.session_state.logs = []
    st.session_state.progress_value = 0.0
    st.session_state.status_text = status
    st.session_state.stop_event = threading.Event()
    st.session_state.event_queue = queue.Queue()
    st.session_state.run_active = True


def start_processing(input_path: Path, output_path: Path, model_file: Path) -> None:
    _new_run("Demarrage...")
    params = collect_engine_params()
    run_montage = bool(st.session_state.run_montage)
    reencode = bool(st.session_state.reencode_montage)
    event_queue = st.session_state.event_queue
    stop_event = st.session_state.stop_event

    def worker() -> None:
        try:
            run_pipeline_for_model(
                input_dir=str(input_path),
                output_dir=str(output_path),
                model_path=str(model_file),
                on_event=event_queue.put,
                stop_event=stop_event,
                **params,
            )
            if run_montage and not stop_event.is_set():
                build_all_montages(
                    output_dir=str(output_path),
                    reencode=reencode,
                    on_event=event_queue.put,
                    stop_event=stop_event,
                )
        except Exception as exc:
            event_queue.put({"type": "fatal", "error": str(exc)})
        finally:
            event_queue.put({"type": "all_done"})

    st.session_state.worker_thread = threading.Thread(target=worker, daemon=True)
    st.session_state.worker_thread.start()


def start_montage_only(output_path: Path) -> None:
    _new_run("Montage en cours...")
    reencode = bool(st.session_state.reencode_montage)
    event_queue = st.session_state.event_queue
    stop_event = st.session_state.stop_event

    def worker() -> None:
        try:
            build_all_montages(
                output_dir=str(output_path),
                reencode=reencode,
                on_event=event_queue.put,
                stop_event=stop_event,
            )
        except Exception as exc:
            event_queue.put({"type": "fatal", "error": str(exc)})
        finally:
            event_queue.put({"type": "all_done"})

    st.session_state.worker_thread = threading.Thread(target=worker, daemon=True)
    st.session_state.worker_thread.start()


def request_stop() -> None:
    if st.session_state.run_active:
        st.session_state.stop_event.set()
        append_log("Arret demande...")


def consume_events() -> None:
    while True:
        try:
            event = st.session_state.event_queue.get_nowait()
        except queue.Empty:
            break

        etype = event.get("type")

        if etype == "info":
            append_log(event.get("message", ""))
        elif etype == "scan_done":
            total = event.get("total_videos", 0)
            st.session_state.status_text = f"Videos trouvees: {total}"
            append_log(f"Videos trouvees: {total}")
        elif etype == "video_start":
            i = int(event.get("index", 0))
            total = max(int(event.get("total", 1)), 1)
            name = event.get("video_name", "")
            st.session_state.status_text = f"Traitement {i}/{total}: {name}"
            st.session_state.progress_value = (i - 1) / total
        elif etype == "passage_done":
            num = event.get("number", "")
            tc = event.get("timecode", "")
            flag = "" if event.get("reliable", True) else " [A VERIFIER]"
            append_log(f"    passage {tc} -> {num}{flag}")
        elif etype == "video_done":
            i = int(event.get("index", 0))
            total = max(int(event.get("total", 1)), 1)
            status = event.get("status", "")
            name = event.get("video_name", "")
            elapsed = event.get("elapsed", "")
            number = event.get("number")
            passages = event.get("passages", 0)
            st.session_state.progress_value = i / total
            if status == "success":
                append_log(f"[{i}/{total}] OK {name} -> {number} ({passages} passage(s), {elapsed})")
            else:
                append_log(f"[{i}/{total}] AUCUN_RESULTAT {name} ({elapsed})")
        elif etype == "video_error":
            i = event.get("index", 0)
            total = event.get("total", 0)
            name = event.get("video_name", "")
            error = event.get("error", "")
            append_log(f"[{i}/{total}] ERREUR {name}: {error}")
        elif etype == "stopped":
            append_log(event.get("message", "Arret demande"))
            st.session_state.status_text = "Arret en cours..."
        elif etype == "finished":
            summary = event.get("summary", {})
            elapsed = event.get("elapsed", "")
            st.session_state.status_text = f"Tri fini en {elapsed}"
            append_log(
                "Résumé tri: "
                f"total={summary.get('total', 0)} "
                f"classees={summary.get('success', 0)} "
                f"passages={summary.get('passages_total', 0)} "
                f"sans_resultat={summary.get('no_ocr', 0)} "
                f"erreurs={summary.get('errors', 0)}"
            )
        elif etype == "montage_scan":
            append_log(f"Montage: {event.get('total_numbers', 0)} numéro(s) à traiter")
            st.session_state.status_text = "Montage en cours..."
        elif etype == "montage_start":
            append_log(f"  montage {event.get('number', '')} ({event.get('count', 0)} clips)...")
        elif etype == "montage_done":
            append_log(f"  montage OK {event.get('number', '')} -> {event.get('output', '')}")
        elif etype == "montage_skip":
            append_log(f"  montage ignoré {event.get('number', '')} ({event.get('count', 0)} clip)")
        elif etype == "montage_failed":
            append_log(f"  montage ECHEC {event.get('number', '')}")
        elif etype == "montage_error":
            append_log(f"Montage impossible: {event.get('message', '')}")
        elif etype == "montages_finished":
            r = event.get("result", {})
            append_log(f"Montages: faits={r.get('made', 0)} ignorés={r.get('skipped', 0)} echecs={r.get('failed', 0)}")
            st.session_state.status_text = "Montages terminés"
        elif etype == "fatal":
            append_log(f"ERREUR FATALE: {event.get('error', 'inconnue')}")
            st.session_state.status_text = "Erreur"
        elif etype == "all_done":
            st.session_state.run_active = False


# ── En-tête images ─────────────────────────────────────────────────────────────
left_col, image_col, right_col = st.columns([0.485, 0.5, 0.474])
if MIDDLE_PATH.exists():
    with image_col:
        st.image(str(MIDDLE_PATH), width="stretch")
if LEFT_PATH.exists() and RIGHT_PATH.exists():
    with left_col:
        st.image(str(LEFT_PATH), width="stretch")
    with right_col:
        st.image(str(RIGHT_PATH), width="stretch")


# ── Dossiers ───────────────────────────────────────────────────────────────────
st.subheader("Dossiers")
in_a, in_b = st.columns([5, 1])
with in_a:
    st.text_input("Vidéos en entrée", key="input_dir")
with in_b:
    st.write("")
    st.write("")
    st.button("Choisir le dossier d'entrée", width="stretch", on_click=on_browse_input)

out_a, out_b = st.columns([5, 1])
with out_a:
    st.text_input("Dossier de sortie", key="output_dir")
with out_b:
    st.write("")
    st.write("")
    st.button("Choisir le dossier de sortie", width="stretch", on_click=on_browse_output)


# ── Modèle ─────────────────────────────────────────────────────────────────────
st.subheader("Modèle")
model_files = sorted(MODELS_DIR.glob("*.pt"))
model_names = [m.name for m in model_files]
if model_names:
    selected_model_name = st.selectbox("Modèle", options=model_names)
else:
    selected_model_name = None
    st.warning("Aucun modele .pt trouve dans src/models")


# ── Paramètres (réglables par l'utilisateur) ───────────────────────────────────
with st.expander("Paramètres de détection", expanded=False):
    c1, c2, c3 = st.columns(3)
    with c1:
        st.number_input("Pas de frames", min_value=1, step=1, key="frame_step",
                        help="1 frame analysée sur N. Plus petit = plus précis mais plus lent.")
        st.number_input("Confiance YOLO mini", min_value=0.05, max_value=0.95, step=0.05,
                        key="yolo_conf", help="Seuil de détection des plaques/numéros.")
    with c2:
        st.number_input("Netteté mini", min_value=0.0, step=5.0, key="sharpness_min",
                        help="En dessous, le crop est jugé flou et écarté.")
        st.number_input("Frames distinctes mini", min_value=1, step=1, key="min_distinct_frames",
                        help="Un numéro doit être vu sur N frames pour être fiable, sinon -> _A_VERIFIER.")
    with c3:
        st.checkbox("Multi-passages (caméra fixe)", key="multi_passage",
                    help="Détecte plusieurs voitures dans une même vidéo longue.")
        st.number_input("Écart entre passages (s)", min_value=0.5, step=0.5, key="passage_gap",
                        help="Sans détection pendant ce temps -> fin du passage.")

with st.expander("Sortie vidéo", expanded=False):
    v1, v2, v3 = st.columns(3)
    with v1:
        st.checkbox("Ranger les vidéos", key="video_output",
                    help="1 passage -> vidéo entière ; plusieurs -> un clip par passage.")
    with v2:
        st.number_input("Marge des clips (s)", min_value=0.0, step=1.0, key="video_margin",
                        help="Secondes ajoutées avant/après chaque passage découpé.")
    with v3:
        st.checkbox("Déplacer (au lieu de copier)", key="move_video",
                    help="Si coché, la vidéo entière est retirée de la source (1 seul passage).")

with st.expander("Liste des engagés (optionnel)", expanded=False):
    uploaded = st.file_uploader("Fichier CSV/texte (1 numéro par ligne)", type=["csv", "txt"])
    if uploaded is not None:
        dest = CACHE_DIR / "startlist.csv"
        dest.write_bytes(uploaded.getvalue())
        st.session_state.startlist_path = str(dest)
        st.success(f"Liste chargée: {uploaded.name}")
    if st.session_state.startlist_path:
        st.caption(f"Liste active: {st.session_state.startlist_path}")
        if st.button("Retirer la liste"):
            st.session_state.startlist_path = ""
    st.checkbox("Mode strict (rejeter les numéros hors liste)", key="startlist_strict")

with st.expander("Montage automatique", expanded=False):
    st.checkbox("Générer un montage par numéro après le tri", key="run_montage",
                help="Assemble les clips de chaque numéro en une seule vidéo.")
    st.checkbox("Ré-encoder (plus lent, plus robuste)", key="reencode_montage",
                help="Active si les montages sont saccadés ou illisibles.")


# ── Actions ────────────────────────────────────────────────────────────────────
start = st.button("Démarrer le tri", type="primary", width="stretch",
                  disabled=selected_model_name is None or st.session_state.run_active)
montage_only = st.button("Générer les montages (sur un dossier de sortie existant)",
                         width="stretch", disabled=st.session_state.run_active)
stop = st.button("Arrêter", width="stretch",
                 disabled=not st.session_state.run_active, on_click=request_stop)
clear_logs = st.button("Effacer les logs", width="stretch")

if clear_logs:
    st.session_state.logs = []

consume_events()

progress_bar = st.progress(float(st.session_state.progress_value))
status_box = st.empty()
log_box = st.empty()
status_box.info(st.session_state.status_text)


def render_logs() -> None:
    log_box.empty()
    if st.session_state.logs:
        st.session_state.log_render_count += 1
        log_box.text_area(
            "Logs",
            value="\n".join(st.session_state.logs),
            height=320,
            disabled=True,
            key=f"logs_text_area_{st.session_state.log_render_count}",
        )
    else:
        log_box.info("Aucun log pour le moment")


render_logs()

if start:
    input_path = Path(st.session_state.input_dir)
    output_path = Path(st.session_state.output_dir)
    if selected_model_name is None:
        st.error("Ajoute un modele .pt dans src/models")
        st.stop()
    model_file = MODELS_DIR / selected_model_name
    if not input_path.exists():
        st.error(f"Dossier videos introuvable: {input_path}")
    elif not model_file.exists():
        st.error(f"Modele YOLO introuvable: {model_file}")
    else:
        output_path.mkdir(parents=True, exist_ok=True)
        start_processing(input_path, output_path, model_file)
        st.rerun()

if montage_only:
    output_path = Path(st.session_state.output_dir)
    if not output_path.exists():
        st.error(f"Dossier de sortie introuvable: {output_path}")
    else:
        start_montage_only(output_path)
        st.rerun()

if st.session_state.run_active:
    time.sleep(0.4)
    st.rerun()
