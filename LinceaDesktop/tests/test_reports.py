"""Remontees vers le site : consentement, nettoyage, envoi JSON et multipart,
reponses du site (202, 401, 429, 413, 400), file hors ligne, plantages."""
import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

from fake_site import FakeSite
from lincea_desktop import reports, site_api, sort_job


class Lic:
    """Licence minimale : seul le jeton sert a l'envoi."""
    def __init__(self, token="tok-ok"):
        self.token = token


@pytest.fixture
def site(monkeypatch):
    s = FakeSite().start()
    monkeypatch.setenv("LINCEA_BASE_URL", s.url)
    yield s
    s.stop()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Dossiers de l'app dans tmp_path, et un journal qui contient des
    donnees personnelles a retirer."""
    monkeypatch.setattr(reports, "REPORTS_DIR", tmp_path / "rapports")
    log = tmp_path / "classifier.log"
    home = str(Path.home())
    log.write_text("".join(f"ligne {i} {home}/Rallyes/ES1/C{i:04d}.MP4 contact max@exemple.fr\n"
                           for i in range(400)), encoding="utf-8")
    monkeypatch.setattr(reports, "LOG_FILE", log)
    monkeypatch.setattr(site_api, "DEVICE_FILE", tmp_path / "device_id")
    monkeypatch.setattr(site_api, "_device_id", None)
    monkeypatch.delenv("LINCEA_BASE_URL", raising=False)
    return tmp_path


def queue():
    return reports._items()


def free_port_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"   # ferme aussitot : rien n'ecoute


# ── Nettoyage ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("raw", [
    "/Users/maxime/Rallyes/ES1/C0001.MP4",
    "/home/maxime/Rallyes/ES1/C0001.MP4",
    r"C:\Users\maxime\Rallyes\ES1\C0001.MP4",
    "C:/Users/maxime/Rallyes/ES1/C0001.MP4",
    r"WindowsPath('C:\\Users\\maxime\\Rallyes\\ES1\\C0001.MP4')",
])
def test_scrub_replaces_home_folder(raw):
    out = reports.scrub(raw)
    assert "maxime" not in out
    assert "~" in out and "Rallyes" in out and "C0001.MP4" in out


def test_scrub_current_home_and_emails():
    out = reports.scrub(f"{Path.home()}/x.log envoye par jean.dupont+test@mail.example.fr")
    assert out == "~/x.log envoye par <e-mail>"


def test_windows_line_endings_are_normalized(tmp_path):
    reports.LOG_FILE.write_bytes(b"ligne 1\r\nligne 2\r\n")
    assert reports.log_tail() == "ligne 1\nligne 2\n"


def test_build_cleans_and_limits_everything():
    p = reports.build("error", f"Boom dans {Path.home()}/a.mp4\n" + "x" * 9000, error_type="ValueError",
                      context={"dossier": f"{Path.home()}/Tri", "gros": "y" * 20_000, "n": 3})
    assert len(p["message"]) <= reports.MAX_MESSAGE and "~/a.mp4" in p["message"]
    assert p["context"] == {"dossier": "~/Tri", "gros": "y" * reports.MAX_VALUE, "n": 3}
    assert len(p["log_excerpt"]) <= reports.MAX_EXCERPT
    assert str(Path.home()) not in p["log_excerpt"] and "@" not in p["log_excerpt"]
    assert p["log_excerpt"].endswith("contact <e-mail>\n")         # la FIN du journal
    assert p["app_version"] and p["platform"]


# ── Consentement ─────────────────────────────────────────────────────────────
def test_nothing_is_sent_without_consent(site):
    assert reports.consent_given() is False                       # non coche par defaut
    res = reports.submit("feedback", "Ca plante", lic=Lic())
    assert res["status"] == "rejected"
    reports.capture(ValueError("boom"))
    assert reports.flush(Lic()) == []
    with pytest.raises(PermissionError):
        reports.deliver(reports.build("error", "x"), Lic())
    assert site.requests == []


def test_consent_is_tied_to_the_text_version(monkeypatch):
    reports.set_consent(True)
    assert reports.consent_given()
    monkeypatch.setattr(reports, "CONSENT_VERSION", "2027-01")    # nouveau texte : redemander
    assert not reports.consent_given()


def test_withdrawing_consent_empties_the_queue(site):
    reports.set_consent(True)
    reports.set_auto(True)
    reports.capture(ValueError("boom"))
    assert len(queue()) == 1
    st = reports.set_consent(False)
    assert queue() == [] and st["auto"] is False and st["consent"] is False
    assert reports.flush(Lic()) == [] and site.requests == []


# ── Envoi ────────────────────────────────────────────────────────────────────
def test_send_json(site):
    reports.set_consent(True)
    res = reports.submit("feedback", "Le tri s'arrete", context={"page": "tri"}, lic=Lic())
    assert res == {"status": "sent", "reference": "R-000001", "message": "Merci, référence R-000001"}
    (req,) = site.reports()
    assert req["headers"]["content-type"] == "application/json"
    assert req["headers"]["authorization"] == "Bearer tok-ok"
    for h in ("x-lincea-device-id", "x-lincea-device-name", "x-lincea-platform", "x-lincea-app-version"):
        assert req["headers"][h]
    assert req["report"]["consent"] == {"given": True, "version": reports.CONSENT_VERSION}
    assert req["report"]["kind"] == "feedback" and req["report"]["message"] == "Le tri s'arrete"
    assert queue() == []


def test_send_multipart_with_cleaned_log(site):
    reports.set_consent(True)
    res = reports.submit("feedback", "Avec le journal", attach_log=True, lic=Lic())
    assert res["status"] == "sent"
    (req,) = site.reports()
    assert req["headers"]["content-type"].startswith("multipart/form-data")
    assert req["report"]["message"] == "Avec le journal"
    assert req["log"]["filename"] == "lincea.log" and req["log"]["type"] == "text/plain"
    text = req["log"]["data"].decode()
    assert "ligne 399" in text and str(Path.home()) not in text and "@exemple" not in text


def test_device_id_is_generated_once_and_kept(tmp_path, monkeypatch):
    first = site_api.device_id()
    monkeypatch.setattr(site_api, "_device_id", None)              # nouveau lancement
    assert site_api.device_id() == first
    assert (tmp_path / "device_id").read_text() == first


def test_expired_token_is_refreshed_then_retried(site):
    reports.set_consent(True)
    lic = Lic("tok-perime")

    def refresh(l):
        l.token = "tok-ok"
        return l.token

    assert reports.submit("error", "x", lic=lic, refresh=refresh)["status"] == "sent"
    auths = [r["headers"].get("authorization") for r in site.reports()]
    assert auths == ["Bearer tok-perime", "Bearer tok-ok"]


def test_unrefreshable_token_falls_back_to_anonymous(site):
    reports.set_consent(True)
    res = reports.submit("error", "x", lic=Lic("tok-perime"), refresh=lambda l: "")
    assert res["status"] == "sent"
    assert "authorization" not in site.reports()[-1]["headers"]


def test_too_many_reports_waits_for_retry_after(site):
    reports.set_consent(True)
    site.script.append((429, {"error": "trop_d_envois", "retry_after": 120}, {"Retry-After": "120"}))
    t0 = time.time()
    res = reports.submit("feedback", "x", lic=Lic())
    assert res["status"] == "retry" and "2 min" in res["message"]
    (item,) = queue()
    assert t0 + 115 <= item["next_try"] <= time.time() + 125
    assert reports.flush(Lic()) == []                              # pas avant l'heure
    assert len(site.reports()) == 1


def test_refused_log_is_dropped_and_report_resent(site):
    reports.set_consent(True)
    site.script.append((413, {"error": "journal_refuse", "max_bytes": 2097152}, {}))
    res = reports.submit("feedback", "x", attach_log=True, lic=Lic())
    assert res["status"] == "sent"
    first, second = site.reports()
    assert first["headers"]["content-type"].startswith("multipart/")
    assert second["headers"]["content-type"] == "application/json"


@pytest.mark.parametrize("status,body,expected", [
    (400, {"error": "invalide", "details": [{"champ": "message", "message": "trop long"}]}, "message"),
    (403, {"error": "consentement_requis"}, "consentement"),
    (415, {"error": "format_non_gere"}, "format"),
])
def test_refusals_give_a_clear_message_and_leave_the_queue(site, status, body, expected):
    reports.set_consent(True)
    site.script.append((status, body, {}))
    res = reports.submit("feedback", "x", lic=Lic())
    assert res["status"] == "rejected" and expected in res["message"]
    assert queue() == []


def test_offline_report_waits_in_queue_then_leaves(site, monkeypatch):
    reports.set_consent(True)
    monkeypatch.setenv("LINCEA_BASE_URL", free_port_url())
    res = reports.submit("feedback", "Hors ligne", lic=Lic())
    assert res["status"] == "retry"
    (item,) = queue()
    assert item["approved"] and item["attempts"] == 1 and item["next_try"] > time.time()

    site.script.append((500, {"error": "erreur_serveur"}, {}))     # retour en ligne, site en panne
    monkeypatch.setenv("LINCEA_BASE_URL", site.url)
    monkeypatch.setattr(reports, "_now", lambda: time.time() + 10_000)
    assert [r["status"] for r in reports.flush(Lic())] == ["retry"]
    assert queue()[0]["attempts"] == 2

    monkeypatch.setattr(reports, "_now", lambda: time.time() + 100_000)
    assert [r["status"] for r in reports.flush(Lic())] == ["sent"]
    assert queue() == []
    assert site.reports()[-1]["report"]["message"] == "Hors ligne"


# ── Plantages ────────────────────────────────────────────────────────────────
def _boom(n):
    raise KeyError(f"numero {n}")


def _crash(n):
    try:
        _boom(n)
    except KeyError as exc:
        reports.capture(exc)


def test_same_crash_is_queued_once_and_sent_once(site):
    _crash(12)
    _crash(47)                                     # meme plantage, autre valeur
    (item,) = queue()
    assert item["occurrences"] == 2 and not item["approved"]     # montre avant envoi
    assert item["payload"]["kind"] == "crash" and item["payload"]["error_type"] == "KeyError"
    assert item["payload"]["message"] == "KeyError: 'numero 12'"
    assert "Traceback" not in item["payload"]["message"]
    assert item["payload"]["log_excerpt"].startswith("Traceback (most recent call last)")
    assert reports.status()["pending"][0]["occurrences"] == 2

    reports.set_consent(True)
    assert reports.flush(Lic()) == []              # pas encore accepte par l'utilisateur
    reports.decide(item["id"], True)
    assert [r["status"] for r in reports.flush(Lic())] == ["sent"]
    assert site.reports()[0]["report"]["context"]["occurrences"] == 2

    _crash(5)                                      # il revient : deja envoye pour cette version
    assert queue() == []


def test_declined_crash_is_not_asked_again():
    _crash(1)
    reports.decide(queue()[0]["id"], False)
    _crash(2)
    assert queue() == []


def test_auto_send_skips_the_question(site):
    reports.set_consent(True)
    reports.set_auto(True)
    _crash(1)
    assert queue()[0]["approved"]
    assert [r["status"] for r in reports.flush(Lic())] == ["sent"]


def test_hooks_capture_main_and_worker_threads(monkeypatch):
    monkeypatch.setattr(reports, "_hooks_installed", False)
    monkeypatch.setattr(sys, "excepthook", lambda *a: None)
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    reports.install_hooks()

    t = threading.Thread(target=_boom, args=(3,), name="tri")
    t.start()
    t.join()
    try:
        raise RuntimeError("au demarrage")
    except RuntimeError:
        sys.excepthook(*sys.exc_info())

    kinds = sorted((i["payload"]["error_type"], i["payload"]["context"]["thread"]) for i in queue())
    assert kinds == [("KeyError", "tri"), ("RuntimeError", "principal")]


def test_failed_job_queues_an_error_without_paths(tmp_path):
    job = sort_job.Job("tri")
    job.context.update({"mode": "video", "gpu": "mps"})

    def target():
        raise FileNotFoundError(f"{Path.home()}/Rallyes/ES1/C0001.MP4")

    job._keep_awake = type("K", (), {"start": lambda s: None, "stop": lambda s: None})()
    job._run(target)
    deadline = time.time() + 5
    while job.running and time.time() < deadline:
        time.sleep(0.02)
    assert [e["type"] for e in job.drain()] == ["fatal", "all_done"]
    (item,) = queue()
    p = item["payload"]
    assert p["kind"] == "error" and p["error_type"] == "FileNotFoundError"
    assert p["message"] == "FileNotFoundError: ~/Rallyes/ES1/C0001.MP4\nPendant un tri des vidéos."
    assert p["context"]["step"] == "tri" and p["context"]["gpu"] == "mps"
    assert str(Path.home()) not in json.dumps(p)


def test_run_context_has_no_folders(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.mp4").write_bytes(b"")
    ctx = sort_job.run_context({"mode": "video", "input_dir": str(tmp_path / "in"),
                                "output_dir": str(tmp_path / "out"), "startlist_path": "/x/liste.csv",
                                "model_file": "apex-2.pt",
                                "adv": {"yolo_imgsz": "960", "top_k_candidates": "30"}}, "cpu")
    assert ctx["videos"] == 1 and ctx["startlist"] is True and ctx["model"] == "apex-2.pt"
    assert ctx["mode"] == "video" and ctx["preset"] == "Équilibré" and ctx["gpu"] == "cpu"
    assert all(isinstance(v, (str, int, float, bool)) for v in ctx.values())
    assert str(tmp_path) not in json.dumps(ctx) and "liste.csv" not in json.dumps(ctx)
