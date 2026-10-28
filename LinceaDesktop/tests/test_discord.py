"""TEMPORAIRE (beta) : remontees envoyees sur un salon Discord (discord_sink.py)
tant que le site Lincea n'est pas en ligne. Faux Discord local."""
import io
import json
import threading
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

from fake_site import FakeSite
from lincea_desktop import discord_sink, reports, site_api


class FakeDiscord:
    def __init__(self):
        self.posts, self.script = [], []
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                msg = BytesParser(policy=HTTP).parsebytes(
                    b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
                post = {"path": self.path, "payload": None, "files": {}, "ua": self.headers.get("User-Agent", "")}
                for part in msg.iter_parts():
                    name = part.get_param("name", header="content-disposition")
                    if name == "payload_json":
                        post["payload"] = json.loads(part.get_payload(decode=True))
                    else:
                        post["files"][part.get_filename()] = part.get_payload(decode=True)
                me.posts.append(post)
                status, data = me.script.pop(0) if me.script else (200, {"id": "1234"})
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self._srv.server_address[1]}/api/webhooks/42/jeton-secret"
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()

    def stop(self):
        self._srv.shutdown()
        self._srv.server_close()


class Lic:
    token = "tok-ok"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    log = tmp_path / "classifier.log"
    log.write_text("".join(f"ligne {i}\n" for i in range(50)), encoding="utf-8")
    monkeypatch.setattr(reports, "LOG_FILE", log)
    monkeypatch.setattr(site_api, "DEVICE_FILE", tmp_path / "device_id")
    monkeypatch.setattr(site_api, "_device_id", None)


@pytest.fixture
def discord(monkeypatch):
    d = FakeDiscord()
    monkeypatch.setenv("LINCEA_DISCORD_WEBHOOK", d.url)
    reports.set_consent(True)
    yield d
    d.stop()


def png():
    buf = io.BytesIO()
    Image.new("RGB", (640, 360), "red").save(buf, "PNG")
    return buf.getvalue()


# ── Configuration ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("url,ok", [
    ("https://discord.com/api/webhooks/1/abc", True), ("https://discordapp.com/api/webhooks/1/abc", True),
    ("http://discord.com/api/webhooks/1/abc", False),          # https obligatoire
    ("https://evil.example/api/webhooks/1/abc", False), ("https://discord.com/autre", False), ("", False),
])
def test_only_discord_webhooks_are_accepted(monkeypatch, url, ok):
    monkeypatch.setenv("LINCEA_DISCORD_WEBHOOK", url)
    assert discord_sink.enabled() is ok


def test_webhook_written_by_the_build(monkeypatch):
    monkeypatch.setattr(discord_sink, "_BUILT_IN", "https://discord.com/api/webhooks/9/xyz")
    assert discord_sink.webhook_url() == "https://discord.com/api/webhooks/9/xyz"
    assert reports.status()["beta_discord"] is True


# ── Envoi ────────────────────────────────────────────────────────────────────
def test_feedback_with_capture_and_log_goes_to_the_channel(discord):
    reports.add_capture(png())
    ids = [c["id"] for c in reports.captures()]
    res = reports.submit("feedback", "Le tri s'arrête à la vidéo 12\nDeuxième ligne", context={"page": "tri"},
                         attach_log=True, lic=Lic(), capture_ids=ids)
    assert res["status"] == "sent" and res["message"] == f"Merci, référence {res['reference']}"
    (post,) = discord.posts
    assert post["path"].endswith("/api/webhooks/42/jeton-secret?wait=true")
    # Cloudflare (devant Discord) refuse le User-Agent de Python par defaut : 403, code 1010.
    assert post["ua"].startswith("Lincea-Desktop/") and "Python-urllib" not in post["ua"]
    embed = post["payload"]["embeds"][0]
    assert embed["title"].startswith("💬 Signalement · Le tri s'arrête à la vidéo 12")
    assert "Deuxième ligne" in embed["description"]
    assert res["reference"] in embed["footer"]["text"]
    assert {"name": "page", "value": "tri", "inline": True} in embed["fields"]
    assert post["payload"]["allowed_mentions"] == {"parse": []}          # jamais de @everyone
    assert set(post["files"]) == {"extrait-journal.txt", "lincea.log", "capture-1.jpg"}
    assert b"ligne 49" in post["files"]["extrait-journal.txt"]
    assert reports._items() == []


def test_crash_shows_type_and_trace_in_the_excerpt(discord):
    try:
        raise KeyError("numero")
    except KeyError as exc:
        reports.capture(exc, context={"step": "tri", "gpu": "cuda"})
    item = reports._items()[0]
    reports.decide(item["id"], True)
    assert [r["status"] for r in reports.flush(Lic())] == ["sent"]
    (post,) = discord.posts
    embed = post["payload"]["embeds"][0]
    assert embed["title"].startswith("💥 Plantage · KeyError: 'numero'") and embed["color"] == 0xD7263D
    assert {"name": "Type", "value": "KeyError", "inline": True} in embed["fields"]
    assert post["files"]["extrait-journal.txt"].startswith(b"Traceback (most recent call last)")


def test_nothing_without_consent(discord):
    reports.set_consent(False)
    assert reports.submit("feedback", "x", lic=Lic())["status"] == "rejected"
    assert discord.posts == []


def test_offline_keeps_the_report(monkeypatch, discord):
    monkeypatch.setenv("LINCEA_DISCORD_WEBHOOK", "http://127.0.0.1:9/api/webhooks/1/x")
    assert reports.submit("feedback", "plus tard", lic=Lic())["status"] == "retry"
    assert len(reports._items()) == 1


@pytest.mark.parametrize("status,body,expected,kept", [
    (429, {"retry_after": 30.5}, "retry", True),        # Discord : trop d'envois
    (404, {"message": "Unknown Webhook"}, "retry", True),   # webhook supprime : on garde
    (502, {}, "retry", True),
    (400, {"message": "Invalid Form Body"}, "rejected", False),
])
def test_discord_answers(discord, status, body, expected, kept):
    discord.script.append((status, body))
    res = reports.submit("feedback", "x", lic=Lic())
    assert res["status"] == expected and (len(reports._items()) == 1) is kept
    if status == 429:
        assert reports._items()[0]["next_try"] > 0


def test_one_line_message_is_not_repeated():
    msg = discord_sink.build_message({"kind": "feedback", "message": "Activer le son d'office", "consent": {}}, "R-1")
    embed = msg["embeds"][0]
    assert embed["title"] == "💬 Signalement · Activer le son d'office" and "description" not in embed
    long = "x" * 300                       # trop long pour le titre : texte complet en description
    assert discord_sink.build_message({"kind": "feedback", "message": long, "consent": {}}, "R-1")["embeds"][0]["description"] == long


def test_long_texts_respect_discord_limits():
    msg = discord_sink.build_message({"kind": "feedback", "message": "x" * 9000, "context": {f"k{i}": "v" * 2000 for i in range(40)},
                                      "consent": {"version": "2026-10"}}, "R-ABCDEF")
    embed = msg["embeds"][0]
    assert len(embed["title"]) <= 256 and len(embed["description"]) <= 4000
    assert len(embed["fields"]) <= 25 and all(len(f["value"]) <= 1024 for f in embed["fields"])


# ── Correctif : domaine du site pas encore branche ───────────────────────────
@pytest.mark.parametrize("status,body", [(404, {}), (200, {}), (404, {"error": "inconnu"})])
def test_parked_domain_does_not_delete_reports(monkeypatch, status, body):
    site = FakeSite().start()
    try:
        monkeypatch.setenv("LINCEA_BASE_URL", site.url)
        reports.set_consent(True)
        site.script.append((status, body, {}))
        res = reports.submit("feedback", "x", lic=Lic())
        assert res["status"] == "retry" and len(reports._items()) == 1
    finally:
        site.stop()
