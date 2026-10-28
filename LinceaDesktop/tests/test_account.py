"""Connexion au site Lincea : licence signee, en-tetes du poste, 409 « postes
atteints », renouvellement de session."""
import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import licensing
from fake_site import FakeSite
from lincea_desktop import account, site_api


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


@pytest.fixture
def key(monkeypatch):
    """Paire de cles de test : l'app verifie avec la publique, le faux site signe."""
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)
    monkeypatch.setattr(licensing, "LICENSE_PUBLIC_KEY_B64", base64.b64encode(pub).decode())
    return priv


def signed(priv, **claims) -> str:
    head = _b64url(json.dumps({"alg": "EdDSA", "typ": "JWT"}).encode())
    body = _b64url(json.dumps({"email": "max@exemple.fr", "plan": "Studio",
                               "features": ["tri", "montage"], "exp": time.time() + 7 * 86400,
                               **claims}).encode())
    return f"{head}.{body}.{_b64url(priv.sign(f'{head}.{body}'.encode()))}"


@pytest.fixture
def site(tmp_path, monkeypatch):
    s = FakeSite().start()
    monkeypatch.setenv("LINCEA_BASE_URL", s.url)
    monkeypatch.setenv("LINCEA_SUPABASE_URL", s.url)
    monkeypatch.delenv("RALLYE_LICENSE_MOCK", raising=False)
    monkeypatch.setattr(licensing, "LICENSE_FILE", tmp_path / "license.json")
    monkeypatch.setattr(account, "SESSION_FILE", tmp_path / "session.json")
    monkeypatch.setattr(site_api, "DEVICE_FILE", tmp_path / "device_id")
    monkeypatch.setattr(site_api, "_device_id", None)
    yield s
    s.stop()


def test_login_gets_a_signed_license_with_device_headers(site, key):
    site.license["body"] = {"license_jwt": signed(key)}
    lic = account.login("max@exemple.fr", "bon")
    assert lic.is_valid() and lic.has("montage") and lic.token == "tok-ok"
    req = next(r for r in site.requests if r["path"] == "/api/license")
    assert req["headers"]["authorization"] == "Bearer tok-ok"
    assert req["headers"]["x-lincea-device-id"] == site_api.device_id()
    assert req["headers"]["x-lincea-platform"] and req["headers"]["x-lincea-app-version"]
    assert licensing.load().email == "max@exemple.fr"                 # gardee pour le hors-ligne


def test_all_devices_used(site, key):
    site.license.update(status=409, body={"error": "postes_atteints", "max_devices": 1})
    with pytest.raises(account.LoginError, match=r"1 poste .*Mon espace"):
        account.login("max@exemple.fr", "bon")
    assert not licensing.LICENSE_FILE.exists()


@pytest.mark.parametrize("status,match", [(403, "Aucun abonnement"), (500, "erreur 500")])
def test_license_refusals(site, key, status, match):
    site.license.update(status=status, body={"error": "x"})
    with pytest.raises(account.LoginError, match=match):
        account.login("max@exemple.fr", "bon")


def test_wrong_password(site):
    with pytest.raises(account.LoginError, match="Identifiants invalides"):
        account.login("max@exemple.fr", "faux")


def test_forged_license_is_refused(site, key):
    other = Ed25519PrivateKey.generate()
    site.license["body"] = {"license_jwt": signed(other)}
    with pytest.raises(account.LoginError, match="signature"):
        account.login("max@exemple.fr", "bon")


def test_session_refresh_and_logout(site, key):
    site.license["body"] = {"license_jwt": signed(key)}
    lic = account.login("max@exemple.fr", "bon")
    lic.token = "tok-perime"
    assert account.refresh_session(lic) == "tok-ok"
    assert json.loads(account.SESSION_FILE.read_text())["refresh_token"] == "rt-2"
    assert account.refresh_session(lic) == ""                         # rt-2 inconnu du faux site
    account.logout()
    assert not account.SESSION_FILE.exists() and not licensing.LICENSE_FILE.exists()


def test_offline_login_message(monkeypatch, tmp_path):
    monkeypatch.setenv("LINCEA_SUPABASE_URL", "http://127.0.0.1:9")
    monkeypatch.delenv("RALLYE_LICENSE_MOCK", raising=False)
    with pytest.raises(account.LoginError, match="refusé la connexion|Connexion impossible|ne répond pas"):
        account.login("max@exemple.fr", "bon")


def test_app_trusts_the_lincea_site_key():
    """Importer account remplace la cle publique du moteur par celle du site Lincea."""
    from cryptography.hazmat.primitives.serialization import load_der_public_key
    assert licensing.LICENSE_PUBLIC_KEY_B64 == account.LICENSE_PUBLIC_KEY_B64
    load_der_public_key(base64.b64decode(account.LICENSE_PUBLIC_KEY_B64))   # cle Ed25519 valide
