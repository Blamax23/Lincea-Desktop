"""Smoke test UI : construit la fenetre complete comme au tout premier lancement.

pyflakes attrape les noms non definis ; ce test attrape ce qui ne casse qu'a
l'execution (ex: NameError au demarrage quand timing_stats.json n'existe pas).
"""
import tkinter

import pytest

import app_common


@pytest.fixture
def fresh_install(tmp_path, monkeypatch):
    monkeypatch.setattr(app_common, "TIMING_FILE", tmp_path / "timing_stats.json")
    return tmp_path


@pytest.fixture
def app(fresh_install):
    from app_ctk import App
    try:
        window = App()
    except tkinter.TclError as exc:
        pytest.skip(f"pas d'affichage disponible : {exc}")
    yield window
    window.destroy()


def test_app_starts_on_fresh_install(app):
    app.update_idletasks()
    assert set(app.pages) == {"classify", "review", "montage", "help"}


def test_pick_startlist_copies_into_cache(app, fresh_install, monkeypatch):
    import pages.classify as classify

    src = fresh_install / "engages.csv"
    src.write_text("12;47;103\n", encoding="utf-8")
    cache = fresh_install / "cache"
    cache.mkdir()
    monkeypatch.setattr(classify, "CACHE_DIR", cache)
    monkeypatch.setattr(classify.filedialog, "askopenfilename", lambda **_kw: str(src))

    app.pages["classify"]._pick_startlist()

    assert (cache / "startlist.csv").read_text(encoding="utf-8") == "12;47;103\n"


def test_pick_startlist_from_pdf_keeps_only_numbers(app, fresh_install, monkeypatch):
    import pages.classify as classify
    import startlist_parser

    pdf = fresh_install / "engages.pdf"
    pdf.write_bytes(b"%PDF")
    cache = fresh_install / "cache"
    cache.mkdir()
    monkeypatch.setattr(classify, "CACHE_DIR", cache)
    monkeypatch.setattr(classify.filedialog, "askopenfilename", lambda **_kw: str(pdf))
    monkeypatch.setattr(startlist_parser, "extract_pdf", lambda _path: [
        {"numero": "12", "pilote": "Dupont", "copilote": "", "voiture": "Clio"},
        {"numero": "47", "pilote": "Martin", "copilote": "", "voiture": "208"},
    ])

    page = app.pages["classify"]
    page._pick_startlist()

    assert (cache / "startlist.csv").read_text(encoding="utf-8") == "12\n47\n"
    assert page.startlist_path == str(cache / "startlist.csv")


def test_media_modes_switch_labels(app):
    page = app.pages["classify"]
    for mode, label in (("Photos", "Photos en entrée"),
                        ("Vidéos", "Vidéos en entrée")):
        page.media_mode.set(mode)
        page._set_media_mode(mode)
        assert page.input_label.cget("text") == label
