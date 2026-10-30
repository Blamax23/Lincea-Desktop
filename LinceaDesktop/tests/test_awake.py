"""Garde d'activite pendant un tri (awake.py) : pas de veille, pas de mise au ralenti
(App Nap sous macOS, mode efficacite sous Windows). Les API systeme sont simulees,
sauf un test reel sous macOS."""
import subprocess
import sys
import threading
import types

import pytest

from lincea_desktop import awake


@pytest.fixture(autouse=True)
def no_caffeinate(monkeypatch):
    """Le moteur lance `caffeinate` : remplace par un faux pour ne rien lancer."""
    calls = []

    class Fake:
        def start(self):
            calls.append("start")

        def stop(self):
            calls.append("stop")
    monkeypatch.setattr(awake, "KeepAwake", Fake)
    return calls


def _fake_foundation(monkeypatch):
    log = []

    class Info:
        def beginActivityWithOptions_reason_(self, options, reason):
            log.append(("begin", options, reason))
            return "jeton"

        def endActivity_(self, token):
            log.append(("end", token))

    mod = types.ModuleType("Foundation")
    mod.NSProcessInfo = types.SimpleNamespace(processInfo=lambda: Info())
    monkeypatch.setitem(sys.modules, "Foundation", mod)
    return log


def test_macos_declares_a_user_initiated_activity_and_releases_it(monkeypatch, no_caffeinate):
    log = _fake_foundation(monkeypatch)
    a = awake.Awake("Lincea : tri en cours", platform="darwin")
    a.start()
    a.start()                                               # sans effet la 2e fois
    assert log == [("begin", awake.NS_ACTIVITY_USER_INITIATED, "Lincea : tri en cours")]
    assert no_caffeinate == ["start"]
    a.stop()
    a.stop()
    assert log[-1] == ("end", "jeton") and len(log) == 2 and no_caffeinate == ["start", "stop"]


def test_stop_without_start_is_harmless():
    awake.Awake(platform="darwin").stop()
    awake.Awake(platform="win32").stop()


def test_a_failure_never_blocks_the_job(monkeypatch):
    monkeypatch.setitem(sys.modules, "Foundation", None)    # import impossible
    a = awake.Awake(platform="darwin")
    a.start()                                               # ne leve rien
    a.stop()


def test_windows_holds_the_state_from_one_thread_until_stop(monkeypatch):
    calls = []

    class Kernel:
        def SetThreadExecutionState(self, flags):
            calls.append((flags, threading.get_ident()))

        def GetCurrentProcess(self):
            return -1

        def SetProcessInformation(self, handle, klass, ref, size):
            calls.append(("eco", klass, size))

    import ctypes
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=Kernel()), raising=False)
    a = awake.Awake(platform="win32")
    a.start()
    assert ("eco", 4, 12) in calls                          # PROCESS_POWER_THROTTLING_STATE : 3 entiers de 4 octets
    held = [c for c in calls if c[0] == awake.ES_AWAKE]
    assert len(held) == 1 and held[0][1] != threading.get_ident()    # fil dedie, pas celui de l'appelant
    a.stop()
    released = [c for c in calls if c[0] == awake.ES_CONTINUOUS]
    assert len(released) == 1 and released[0][1] == held[0][1]       # relache par le MEME fil


@pytest.mark.skipif(sys.platform != "darwin", reason="assertion macOS reelle")
def test_macos_real_assertion_is_visible_to_the_system():
    pytest.importorskip("Foundation")
    awake_obj = awake.Awake("Lincea test d'activite", platform="darwin")
    awake_obj._base = None                                  # sans caffeinate : seulement l'activite
    awake_obj.start()
    try:
        out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True).stdout
        assert "Lincea test d'activite" in out
    finally:
        awake_obj.stop()
    out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True).stdout
    assert "Lincea test d'activite" not in out
