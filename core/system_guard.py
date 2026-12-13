import atexit
import ctypes
import sys
import threading
from typing import Callable, List


ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def play_alarm(kind: str = "abort") -> None:
    """Plays non-blocking Windows audible alarm (safe no-op on non-Windows/headless)."""
    def _beep():
        if sys.platform != "win32":
            return
        try:
            import winsound
            if kind == "abort":
                for _ in range(4):
                    winsound.Beep(1400, 260)
                    winsound.Beep(950, 180)
            elif kind == "pause":
                # Distinct warning chime for TC Detached Auto-PAUSE
                for _ in range(3):
                    winsound.Beep(1000, 220)
                    winsound.Beep(1250, 220)
            else:
                winsound.Beep(880, 180)
        except Exception:
            pass

    threading.Thread(target=_beep, daemon=True).start()


class SystemGuard:
    """
    Critical Failsafe Manager (v3.26+):
    - Prevents Windows PC Sleep/Hibernate during active tests (SetThreadExecutionState).
    - Registers emergency PSU OUTP OFF callbacks with atexit for crash safety.
    """

    def __init__(self):
        self._shutdown_callbacks: List[Callable[[], None]] = []
        self._keep_awake_active = False
        atexit.register(self._atexit_handler)

    def register_emergency_shutdown(self, callback: Callable[[], None]) -> None:
        if callback not in self._shutdown_callbacks:
            self._shutdown_callbacks.append(callback)

    def enable_keep_awake(self) -> bool:
        self._keep_awake_active = True
        if sys.platform == "win32":
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(
                    ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
                )
                return True
            except Exception:
                return False
        return True

    def disable_keep_awake(self) -> None:
        self._keep_awake_active = False
        if sys.platform == "win32":
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            except Exception:
                pass

    def trigger_emergency_shutdowns(self) -> None:
        for cb in list(self._shutdown_callbacks):
            try:
                cb()
            except Exception:
                pass
        self.disable_keep_awake()

    def _atexit_handler(self) -> None:
        self.trigger_emergency_shutdowns()
