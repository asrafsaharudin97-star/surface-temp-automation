import time
from typing import Optional, Tuple
from drivers.simulator import LabSimulator

try:
    import pyvisa
except ImportError:
    pyvisa = None


class YokogawaPowerMeter:
    """Optional GPIB Driver for Yokogawa WT Series (WT310E, WT310, WT210, WT500)."""

    SUPPORTED_MODELS = ("Yokogawa WT310E", "Yokogawa WT310", "Yokogawa WT210", "Yokogawa WT500")

    def __init__(
        self,
        model: str = "Yokogawa WT310E",
        gpib_address: str = "GPIB0::3::INSTR",
        simulation: bool = False,
        simulator: Optional[LabSimulator] = None,
        retry_count: int = 3,
    ):
        self.model = model
        self.gpib_address = gpib_address
        self.simulation = simulation
        self.simulator = simulator or LabSimulator()
        self.retry_count = max(1, int(retry_count))
        self._rm = None
        self._inst = None
        self.connected = False

    def connect(self) -> str:
        if self.simulation:
            self.connected = True
            return f"{self.model},SIMULATED"

        if pyvisa is None:
            raise RuntimeError("pyvisa tidak dipasang. Jalankan: pip install pyvisa")

        try:
            self._rm = pyvisa.ResourceManager()
            self._inst = self._rm.open_resource(self.gpib_address)
            self._inst.timeout = 5000
            idn = self._query_with_retry("*IDN?")
            self._configure_numeric_items()
            self.connected = True
            return idn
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

    def _configure_numeric_items(self) -> None:
        if "WT210" in self.model.upper():
            self._write_with_retry("MEASURE:NORMAL:ITEM:PRESET CLEAR")
            self._write_with_retry("MEASURE:NORMAL:ITEM:V:ALL ON")
            self._write_with_retry("MEASURE:NORMAL:ITEM:A:ALL ON")
            self._write_with_retry("MEASURE:NORMAL:ITEM:W:ALL ON")
        else:
            self._write_with_retry(":NUMERIC:NORMAL:NUMBER 3")
            self._write_with_retry(":NUMERIC:NORMAL:ITEM1 U,1")
            self._write_with_retry(":NUMERIC:NORMAL:ITEM2 I,1")
            self._write_with_retry(":NUMERIC:NORMAL:ITEM3 P,1")

    def _query_with_retry(self, cmd: str) -> str:
        if self._inst is None:
            raise ConnectionError("Power Meter GPIB is not connected")
        last_err = None
        for _ in range(self.retry_count):
            try:
                return self._inst.query(cmd).strip()
            except Exception as exc:
                last_err = exc
                time.sleep(0.2)
        raise ConnectionError(f"Power Meter GPIB query failed ({cmd}): {last_err}")

    def _write_with_retry(self, cmd: str) -> None:
        if self._inst is None:
            raise ConnectionError("Power Meter GPIB is not connected")
        last_err = None
        for _ in range(self.retry_count):
            try:
                self._inst.write(cmd)
                return
            except Exception as exc:
                last_err = exc
                time.sleep(0.2)
        raise ConnectionError(f"Power Meter GPIB write failed ({cmd}): {last_err}")

    def measure_vip(self) -> Tuple[float, float, float]:
        if self.simulation:
            self.simulator.step_physics()
            return self.simulator.get_electrical_readout()

        if "WT210" in self.model.upper():
            raw = self._query_with_retry("MEASURE:NORMAL:VALUE?")
        else:
            raw = self._query_with_retry(":NUMERIC:NORMAL:VALUE?")

        vals = [float(x) for x in raw.split(",")[:3]]
        if len(vals) < 3:
            raise ValueError(f"Unexpected Power Meter response: {raw!r}")
        return round(vals[0], 4), round(vals[1], 4), round(vals[2], 4)
