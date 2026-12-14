import time
from typing import Optional
from drivers.simulator import LabSimulator

try:
    import pyvisa
except ImportError:
    pyvisa = None


class ChamberPDL3J:
    """GPIB Driver for ESPEC PDL-3J (Platinous J-series) Temperature Chamber."""

    MODEL_NAME = "ESPEC PDL-3J"

    def __init__(
        self,
        gpib_address: str = "GPIB0::1::INSTR",
        simulation: bool = False,
        simulator: Optional[LabSimulator] = None,
        retry_count: int = 3,
    ):
        self.gpib_address = gpib_address
        self.simulation = simulation
        self.simulator = simulator or LabSimulator()
        self.retry_count = max(1, int(retry_count))
        self._rm = None
        self._inst = None
        self.connected = False

    def connect(self) -> str:
        if self.simulation:
            self.simulator.chamber_model = self.MODEL_NAME
            self.connected = True
            return "ESPEC,PDL-3J,SIMULATED"

        if pyvisa is None:
            raise RuntimeError("pyvisa tidak dipasang. Jalankan: pip install pyvisa")

        try:
            self._rm = pyvisa.ResourceManager()
            self._inst = self._rm.open_resource(self.gpib_address)
            self._inst.timeout = 5000
            self._inst.read_termination = "\r\n"
            self._inst.write_termination = "\r\n"
            idn = self._query_with_retry("ROM?")
            self.connected = True
            return f"ESPEC PDL-3J ({idn})"
        except Exception:
            self.disconnect()
            raise

    def disconnect(self) -> None:
        if not self.simulation and self._inst is not None:
            try:
                self._inst.close()
            except Exception:
                pass
        if not self.simulation and self._rm is not None:
            try:
                self._rm.close()
            except Exception:
                pass
        self._inst = None
        self._rm = None
        self.connected = False

    def _query_with_retry(self, cmd: str) -> str:
        if self._inst is None:
            raise ConnectionError("Chamber GPIB is not connected")
        last_err = None
        for _ in range(self.retry_count):
            try:
                return self._inst.query(cmd).strip()
            except Exception as exc:
                last_err = exc
                time.sleep(0.3)
        raise ConnectionError(f"Chamber GPIB failed after {self.retry_count} attempts: {last_err}")

    def _write_with_retry(self, cmd: str) -> None:
        if self._inst is None:
            raise ConnectionError("Chamber GPIB is not connected")
        last_err = None
        for _ in range(self.retry_count):
            try:
                self._inst.write(cmd)
                return
            except Exception as exc:
                last_err = exc
                time.sleep(0.3)
        raise ConnectionError(f"Chamber GPIB write failed ({cmd}): {last_err}")

    def set_temperature(self, setpoint_c: float) -> None:
        if not (-40.0 <= setpoint_c <= 150.0):
            raise ValueError(f"Chamber setpoint outside safe range (-40 to 150 C): {setpoint_c}")

        if self.simulation:
            self.simulator.chamber_setpoint_c = float(setpoint_c)
            return

        self._write_with_retry(f"TEMP, S{setpoint_c:.1f}")

    def start_chamber(self) -> None:
        if self.simulation:
            self.simulator.chamber_enabled = True
            return
        self._write_with_retry("MODE, CONSTANT")

    def start_constant_mode(self) -> None:
        self.start_chamber()

    def stop_chamber(self) -> None:
        if self.simulation:
            self.simulator.chamber_enabled = False
            return
        if self._inst is not None:
            try:
                self._write_with_retry("MODE, STANDBY")
            except Exception:
                pass

    def read_temperature(self) -> float:
        if self.simulation:
            self.simulator.step_physics()
            return round(self.simulator.chamber_temp_c, 2)

        resp = self._query_with_retry("TEMP?")
        first_val = resp.split(",")[0].strip()
        return float(first_val)

    def is_within_tolerance(self, setpoint_c: float, tolerance_c: float = 2.0) -> bool:
        current = self.read_temperature()
        return abs(current - setpoint_c) <= tolerance_c

    def apply_post_test_action(self, action: str) -> None:
        action_upper = action.strip().upper()
        if action_upper in ("OFF", "TURN OFF CHAMBER"):
            self.stop_chamber()
        elif action_upper in ("ROOM_TEMP", "ROOM TEMP", "ROOM TEMPERATURE"):
            self.set_temperature(25.0)
            self.start_chamber()
        elif action_upper in ("HOLD", "MAINTAIN"):
            pass
