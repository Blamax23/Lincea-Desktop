"""Faux site Lincea pour les tests : memes routes et memes reponses que le
contrat docs/api-app.md (remontees, licence, Supabase Auth), sur 127.0.0.1.

    site = FakeSite(); site.start()
    site.script.append((429, {"error": "trop_d_envois"}, {"Retry-After": "120"}))
    ...  # chaque requete est gardee dans site.requests
"""
import json
import threading
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Limites du site (lib/app-reports.ts).
MAX_BODY = 4 * 1024 * 1024
MAX_IMAGE = int(1.5 * 1024 * 1024)
IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"]


class FakeSite:
    def __init__(self):
        self.requests = []      # dict(method, path, headers, body, report, log)
        self.script = []        # reponses imposees : (status, body, headers), dans l'ordre
        self.valid_tokens = {"tok-ok"}
        self.license = {"status": 200, "body": {}}
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                site._handle(self)

            def do_POST(self):
                site._handle(self)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def start(self):
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()

    def reports(self):
        return [r for r in self.requests if r["path"] == "/api/app/v1/reports"]

    # ── Traitement ────────────────────────────────────────────────────────
    def _handle(self, req):
        length = int(req.headers.get("Content-Length") or 0)
        body = req.rfile.read(length) if length else b""
        rec = {"method": req.command, "path": req.path.split("?")[0], "query": req.path,
               "headers": {k.lower(): v for k, v in req.headers.items()}, "body": body,
               "report": None, "log": None, "images": []}
        self.requests.append(rec)
        if self.script:
            status, payload, headers = self.script.pop(0)
        elif rec["path"] == "/api/app/v1/reports":
            status, payload, headers = self._report(rec)
        elif rec["path"] == "/api/license":
            status, payload, headers = self.license["status"], self.license["body"], {}
        elif rec["path"] == "/auth/v1/token":
            status, payload, headers = self._auth(rec)
        else:
            status, payload, headers = 404, {"error": "inconnu"}, {}
        data = json.dumps(payload).encode()
        req.send_response(status)
        req.send_header("Content-Type", "application/json")
        req.send_header("Content-Length", str(len(data)))
        for k, v in headers.items():
            req.send_header(k, v)
        req.end_headers()
        req.wfile.write(data)

    def _report(self, rec):
        h = rec["headers"]
        if len(rec["body"]) > MAX_BODY:
            return 413, {"error": "trop_volumineux", "max_bytes": MAX_BODY}, {}
        if not h.get("x-lincea-device-id"):
            return 400, {"error": "poste_manquant"}, {}
        auth = h.get("authorization", "")
        if auth and auth.removeprefix("Bearer ") not in self.valid_tokens:
            return 401, {"error": "token_invalide"}, {}
        ctype = h.get("content-type", "")
        try:
            if ctype.startswith("multipart/form-data"):
                msg = BytesParser(policy=HTTP).parsebytes(
                    b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + rec["body"])
                for part in msg.iter_parts():
                    name = part.get_param("name", header="content-disposition")
                    if name == "report":
                        if part.get_filename():
                            raise ValueError("report envoye comme fichier")
                        rec["report"] = json.loads(part.get_payload(decode=True))
                    elif name == "log":
                        rec["log"] = {"filename": part.get_filename(),
                                      "type": part.get_content_type(),
                                      "data": part.get_payload(decode=True)}
                    elif name == "images":
                        rec["images"].append({"filename": part.get_filename(),
                                              "type": part.get_content_type(),
                                              "data": part.get_payload(decode=True)})
            elif ctype.startswith("application/json"):
                rec["report"] = json.loads(rec["body"])
            else:
                return 415, {"error": "format_non_gere"}, {}
        except ValueError:
            return 400, {"error": "json_invalide"}, {}
        if not (rec["report"] or {}).get("consent", {}).get("given"):
            return 403, {"error": "consentement_requis"}, {}
        if len(rec["images"]) > 3:
            return 400, {"error": "trop_d_images", "max": 3}, {}
        for img in rec["images"]:
            if len(img["data"]) > MAX_IMAGE or img["type"] not in IMAGE_TYPES:
                return (413 if len(img["data"]) > MAX_IMAGE else 415), {
                    "error": "image_refusee", "max_bytes": MAX_IMAGE, "accepted": IMAGE_TYPES}, {}
        n = len(self.reports())
        return 202, {"id": f"id-{n}", "reference": f"R-{n:06d}", "received_at": "2026-10-21T10:00:00Z"}, {}

    def _auth(self, rec):
        data = json.loads(rec["body"] or b"{}")
        if "grant_type=password" in rec["query"]:
            if data.get("password") == "bon":
                return 200, {"access_token": "tok-ok", "refresh_token": "rt-1"}, {}
            return 400, {"error": "invalid_grant"}, {}
        if data.get("refresh_token") == "rt-1":
            return 200, {"access_token": "tok-ok", "refresh_token": "rt-2"}, {}
        return 400, {"error": "invalid_grant"}, {}
