"""Captures d'ecran du formulaire « Signaler un probleme » : collage
(presse-papiers -> data URL), retrait, reduction, envoi multipart avec 0, 1
et 3 images, limites de taille et refus du site."""
import base64
import io
import random

import pytest
from PIL import Image

from fake_site import FakeSite
from lincea_desktop import reports, site_api
from lincea_desktop.api import Api


class Lic:
    token = "tok-ok"
    plan = "Studio"

    def is_valid(self):
        return True


def png(w=800, h=500, alpha=False, noise=False) -> bytes:
    img = Image.new("RGBA" if alpha else "RGB", (w, h), (30, 120, 200, 128) if alpha else (30, 120, 200))
    if noise:
        rnd = random.Random(1)
        img = Image.frombytes("RGB", (w, h), bytes(rnd.getrandbits(8) for _ in range(w * h * 3)))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def data_url(raw: bytes, mime="image/png") -> str:
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(reports, "LOG_FILE", tmp_path / "classifier.log")
    (tmp_path / "classifier.log").write_text("ligne de journal\n" * 50, encoding="utf-8")
    monkeypatch.setattr(site_api, "DEVICE_FILE", tmp_path / "device_id")
    monkeypatch.setattr(site_api, "_device_id", None)


@pytest.fixture
def site(monkeypatch):
    s = FakeSite().start()
    monkeypatch.setenv("LINCEA_BASE_URL", s.url)
    reports.set_consent(True)
    yield s
    s.stop()


@pytest.fixture
def api(monkeypatch):
    """Pont de l'interface, sans detection de la machine ni envoi de fond."""
    monkeypatch.setattr(Api, "_detect", lambda self: self._machine_ready.set())
    monkeypatch.setattr(Api, "_flush_loop", lambda self: None)
    return Api()


# ── Reduction ────────────────────────────────────────────────────────────────
def test_large_screenshot_is_reduced_to_1920_jpeg():
    data, w, h = reports.normalize_image(png(3840, 2160, alpha=True))
    assert (w, h) == (1920, 1080)
    img = Image.open(io.BytesIO(data))
    assert img.format == "JPEG" and img.size == (1920, 1080) and img.mode == "RGB"
    assert len(data) <= reports.MAX_IMAGE


def test_small_screenshot_keeps_its_size():
    _data, w, h = reports.normalize_image(png(640, 400))
    assert (w, h) == (640, 400)


def test_heavy_image_is_brought_under_1_5_mb():
    raw = png(1920, 1600, noise=True)                  # bruit : incompressible
    assert len(raw) > reports.MAX_IMAGE
    data, w, _h = reports.normalize_image(raw)
    assert len(data) <= reports.MAX_IMAGE and w <= 1920


def test_not_an_image_is_refused():
    with pytest.raises(reports.CaptureError, match="pas une image"):
        reports.normalize_image(b"%PDF-1.7 ...")


# ── Coller / retirer (pont de l'interface) ───────────────────────────────────
def test_paste_from_clipboard_adds_a_thumbnail(api):
    res = api.report_add_image(data_url(png(2560, 1440)))      # ce que l'interface envoie au ⌘V
    shot = res["image"]
    assert shot["width"] == 1920 and shot["height"] == 1080
    assert shot["thumb"].startswith("data:image/jpeg;base64,")
    assert [c["id"] for c in api.report_images()["images"]] == [shot["id"]]


def test_only_images_can_be_pasted(api):
    assert "error" in api.report_add_image("data:text/plain;base64,aGVsbG8=")
    assert "error" in api.report_add_image(data_url(b"pas une image"))
    assert api.report_images()["images"] == []


def test_three_captures_at_most_and_removal(api):
    ids = [api.report_add_image(data_url(png()))["image"]["id"] for _ in range(3)]
    assert "3 captures au plus" in api.report_add_image(data_url(png()))["error"]
    left = api.report_remove_image(ids[1])["images"]
    assert [c["id"] for c in left] == [ids[0], ids[2]]
    assert "image" in api.report_add_image(data_url(png()))     # une place s'est liberee


def test_preview_shows_the_captures(api):
    ids = [api.report_add_image(data_url(png()))["image"]["id"] for _ in range(2)]
    pre = api.report_preview({"message": "Regardez", "images": ids})
    assert [i["name"] for i in pre["images"]] == ["capture-1.jpg", "capture-2.jpg"]
    assert all(i["thumb"].startswith("data:image/jpeg") for i in pre["images"])
    assert 0 < pre["total"] < reports.MAX_BODY and pre["too_big"] is False


# ── Envoi ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("n", [0, 1, 3])
def test_send_with_0_1_3_images(site, api, n):
    api._license = Lic()
    ids = [api.report_add_image(data_url(png(1000 + i, 600)))["image"]["id"] for i in range(n)]
    res = api.report_send({"message": "Capture jointe", "images": ids})
    assert res["status"] == "sent"
    (req,) = site.reports()
    if n == 0:
        assert req["headers"]["content-type"] == "application/json"
    else:
        assert req["headers"]["content-type"].startswith("multipart/form-data")
    assert req["report"]["message"] == "Capture jointe"
    assert [i["type"] for i in req["images"]] == ["image/jpeg"] * n
    assert [i["filename"] for i in req["images"]] == [f"capture-{k}.jpg" for k in range(1, n + 1)]
    assert [Image.open(io.BytesIO(i["data"])).width for i in req["images"]] == [1000 + k for k in range(n)]
    assert api.report_images()["images"] == []                 # formulaire remis a zero
    assert reports._items() == []


def test_images_and_log_together(site):
    reports.add_capture(png())
    ids = [c["id"] for c in reports.captures()]
    res = reports.submit("feedback", "Les deux", attach_log=True, lic=Lic(), capture_ids=ids)
    assert res["status"] == "sent"
    (req,) = site.reports()
    assert req["log"]["filename"] == "lincea.log" and len(req["images"]) == 1


def test_offline_report_keeps_its_images(site, monkeypatch):
    reports.add_capture(png())
    ids = [c["id"] for c in reports.captures()]
    monkeypatch.setenv("LINCEA_BASE_URL", "http://127.0.0.1:9")
    assert reports.submit("feedback", "Plus tard", lic=Lic(), capture_ids=ids)["status"] == "retry"
    reports.clear_captures()                                   # le formulaire est vide, la file garde sa copie
    monkeypatch.setenv("LINCEA_BASE_URL", site.url)
    monkeypatch.setattr(reports, "_now", lambda: 10 ** 12)
    avant = [{k: i.get(k) for k in ("approved", "next_try", "attempts")} for i in reports._items()]
    maintenant = reports._now()
    trace = []
    vrai_items, vrai_send, vrai_remove = reports._items, reports._send_item, reports._remove
    monkeypatch.setattr(reports, "_items", lambda: (lambda r: (trace.append(f"_items -> {len(r)}"), r)[1])(vrai_items()))
    monkeypatch.setattr(reports, "_send_item", lambda *a, **k: (lambda r: (trace.append(f"_send_item -> {r}"), r)[1])(vrai_send(*a, **k)))
    monkeypatch.setattr(reports, "_remove", lambda i: (trace.append(f"_remove {i[:6]}"), vrai_remove(i))[1])
    res = reports.flush(Lic())
    monkeypatch.undo() if False else None
    apres = [{k: i.get(k) for k in ("approved", "next_try", "attempts", "last_error")} for i in reports._items()]
    assert [r["status"] for r in res] == ["sent"], f"avant : {avant}, _now : {maintenant}, resultat : {res}, apres : {apres}, trace : {trace}"
    assert len(site.reports()[0]["images"]) == 1


def test_too_big_request_is_refused_before_sending(site, monkeypatch):
    for _ in range(2):
        reports.add_capture(png(1200, 800, noise=True))
    ids = [c["id"] for c in reports.captures()]
    monkeypatch.setattr(reports, "MAX_BODY", 300_000)          # plus bas que deux captures bruitees
    pre = reports.preview(reports.build("feedback", "x"), capture_ids=ids)
    assert pre["too_big"] and "retire une capture" in pre["too_big_message"]
    res = reports.submit("feedback", "x", lic=Lic(), capture_ids=ids)
    assert res["status"] == "rejected" and "Mo" in res["message"]
    assert site.requests == [] and reports._items() == []


def test_log_is_dropped_first_when_the_request_is_too_big(site, monkeypatch, tmp_path):
    (tmp_path / "classifier.log").write_text("".join(f"{random.random()}\n" for _ in range(40_000)))
    reports.add_capture(png(600, 400, noise=True))             # ~100 Ko : avec le journal, ca deborde
    ids = [c["id"] for c in reports.captures()]
    att = reports._log_attachment()
    monkeypatch.setattr(reports, "MAX_BODY", len(att[1]) + 5_000)
    payload = reports.build("feedback", "x", with_excerpt=False)
    res = reports.deliver(payload, Lic(), att, None, reports._capture_files(ids))
    assert res["status"] == "sent"
    (req,) = site.reports()
    assert req["log"] is None and len(req["images"]) == 1


@pytest.mark.parametrize("status,body,expected", [
    (400, {"error": "trop_d_images", "max": 3}, "Trop de captures : 3 au plus"),
    (413, {"error": "image_refusee", "max_bytes": 1572864}, "trop lourde (1.5 Mo au plus"),
    (415, {"error": "image_refusee", "accepted": ["image/png", "image/jpeg", "image/webp"]},
     "acceptés : PNG, JPEG, WEBP"),
    (413, {"error": "trop_volumineux", "max_bytes": 4194304}, "trop lourd (4 Mo au plus)"),
])
def test_image_refusals_have_clear_messages(site, status, body, expected):
    reports.add_capture(png())
    site.script.append((status, body, {}))
    res = reports.submit("feedback", "x", lic=Lic(), capture_ids=[c["id"] for c in reports.captures()])
    assert res["status"] == "rejected" and expected in res["message"]


# ── Erreurs : message lisible, trace dans log_excerpt ────────────────────────
def test_error_message_is_one_clear_line_and_trace_goes_to_excerpt(tmp_path):
    def deep():
        raise TypeError("unsupported operand type(s) for +: 'int' and 'str'")
    try:
        deep()
    except TypeError as exc:
        reports.capture(exc, kind="error", context={"step": "tri", "mode": "photo", "photos": 24,
                                                     "file": "IMG_0042.JPG"})
    (item,) = reports._items()
    p = item["payload"]
    assert p["message"] == ("TypeError: unsupported operand type(s) for +: 'int' and 'str'\n"
                            "Pendant un tri des photos sur le fichier IMG_0042.JPG (24 fichiers).")
    assert "Traceback" not in p["message"] and "File " not in p["message"]
    ex = p["log_excerpt"]
    assert ex.startswith("Traceback (most recent call last):") and "in deep" in ex
    assert ex.index("TypeError: unsupported") < ex.index("── Fin du journal ──") < ex.index("ligne de journal")
    assert len(ex) <= reports.MAX_EXCERPT
    assert p["context"]["where"] == "test_captures.py:deep" and p["context"]["photos"] == 24


def test_long_trace_still_fits_and_stays_first(tmp_path):
    (tmp_path / "classifier.log").write_text("x" * 50_000)
    text = reports.excerpt("Traceback (most recent call last):\n" + "  File a.py\n" * 5000 + "KeyError: 'n'")
    assert len(text) <= reports.MAX_EXCERPT
    assert text.startswith("Traceback") and "KeyError: 'n'" in text and text.endswith("x")


def test_context_values_are_simple():
    ctx = reports._fit_context({"step": "tri", "videos": 128, "gpu": "mps", "ok": True,
                                "adv": {"yolo_imgsz": 960}, "vide": None, "liste": [1, 2]})
    assert ctx == {"step": "tri", "videos": 128, "gpu": "mps", "ok": True,
                   "adv": '{"yolo_imgsz":960}', "liste": "[1,2]"}
