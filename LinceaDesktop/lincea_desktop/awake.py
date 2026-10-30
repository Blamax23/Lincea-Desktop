"""Garde l'ordinateur pleinement actif pendant un tri ou un montage.

Deux choses distinctes, que le moteur (app_common.KeepAwake) ne couvre pas toutes :

1. La MISE EN VEILLE : `caffeinate` sous macOS (repris du moteur), etat d'execution
   sous Windows. Sous Windows, SetThreadExecutionState ne vaut que pour le fil qui
   l'appelle : on le tient donc depuis un fil dedie, qui vit tant que le travail dure
   (appele depuis le fil d'un appel de l'interface, il tombait des que ce fil se finissait).
2. Le RALENTISSEMENT d'une app jugee « inactive » (fenetre recouverte, ecran eteint) :
   - macOS : « App Nap » + priorite de fond = calcul cantonne aux petits coeurs, 4 a 8
     fois plus lent. On declare une activite lancee par l'utilisateur (NSProcessInfo).
   - Windows : mode efficacite (EcoQoS), desactive pour le processus.

Tout est « au mieux » : un echec est journalise, jamais bloquant.
"""
import sys
import threading

from app_common import KeepAwake
from log_setup import get_logger

log = get_logger("desktop")

# NSActivityUserInitiated : empeche App Nap, la veille d'inactivite et l'arret automatique,
# et demande la priorite d'une action de l'utilisateur.
NS_ACTIVITY_USER_INITIATED = 0x00FFFFFF
# SetThreadExecutionState : ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
ES_AWAKE = 0x80000000 | 0x00000001 | 0x00000002
ES_CONTINUOUS = 0x80000000


class Awake:
    """start() au debut du travail, stop() a la fin (peut etre appele sans start)."""

    def __init__(self, reason="Lincea : tri en cours", platform=sys.platform):
        self.reason = reason
        self.platform = platform
        self.active = False
        self._base = KeepAwake() if platform != "win32" else None   # Windows : voir _hold_windows
        self._mac_token = None
        self._win_stop = None
        self._win_thread = None

    def start(self):
        if self.active:
            return
        self.active = True
        if self._base is not None:
            self._base.start()
        try:
            if self.platform == "darwin":
                self._begin_mac()
            elif self.platform == "win32":
                self._begin_windows()
        except Exception:
            log.exception("Garde d'activite non etablie")

    def stop(self):
        if not self.active:
            return
        self.active = False
        if self._base is not None:
            self._base.stop()
        try:
            if self._mac_token is not None:
                self._end_mac()
            if self._win_stop is not None:
                self._win_stop.set()
                self._win_thread.join(timeout=2)
                self._win_stop = self._win_thread = None
        except Exception:
            log.exception("Garde d'activite non relachee")

    # ── macOS ─────────────────────────────────────────────────────────────
    def _begin_mac(self):
        from Foundation import NSProcessInfo
        info = NSProcessInfo.processInfo()
        self._mac_token = info.beginActivityWithOptions_reason_(NS_ACTIVITY_USER_INITIATED, self.reason)

    def _end_mac(self):
        from Foundation import NSProcessInfo
        NSProcessInfo.processInfo().endActivity_(self._mac_token)
        self._mac_token = None

    # ── Windows ───────────────────────────────────────────────────────────
    def _begin_windows(self):
        import ctypes
        self._disable_eco_qos(ctypes)
        self._win_stop = threading.Event()
        ready = threading.Event()

        def hold():
            kernel = ctypes.windll.kernel32
            kernel.SetThreadExecutionState(ES_AWAKE)
            ready.set()
            self._win_stop.wait()
            kernel.SetThreadExecutionState(ES_CONTINUOUS)     # relache : meme fil que l'appel

        self._win_thread = threading.Thread(target=hold, daemon=True, name="veille")
        self._win_thread.start()
        ready.wait(timeout=2)

    @staticmethod
    def _disable_eco_qos(ctypes):
        """Windows 11 : un processus en arriere-plan peut etre mis en « mode efficacite »."""
        class Throttling(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_uint32), ("ControlMask", ctypes.c_uint32), ("StateMask", ctypes.c_uint32)]
        state = Throttling(1, 0x1, 0)           # PROCESS_POWER_THROTTLING_EXECUTION_SPEED : controle, non limite
        kernel = ctypes.windll.kernel32
        kernel.SetProcessInformation(kernel.GetCurrentProcess(), 4, ctypes.byref(state), ctypes.sizeof(state))
