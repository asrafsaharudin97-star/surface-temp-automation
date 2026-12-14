import time
from typing import Optional, Tuple
from drivers.simulator import LabSimulator

try:
    import pyvisa
except ImportError:
    pyvisa = None


class KeysightPSU:
    """GPIB Driver for Keysight E3633A and E3648A Power Supplies."""

    SUPPORTED_MODELS = ("Keysight E3633A", "Keysight E3648A")

    @staticmethod
    def is_dual_output_model(model: str) -> bool:
        return "E3648" in (model or "").upper()

    def __init__(
        self,
        model: str = "Keysight E3633A",
        gpib_address: str = "GPIB0::5::INSTR",
        channel: str = "OUT1",
        simulation: bool = False,
        simulator: Optional[LabSimulator] = None,
        retry_count: int = 3,
    ):
        self.model = model
        self.gpib_address = gpib_address
        self.channel = channel.upper() if self.is_dual_output_model(model) else "OUT1"
        self.simulation = simulation
        self.simulator = simulator or LabSimulator()
        self.retry_count = max(1, int(retry_count))
        self._rm = None
        self._inst = None
        self.connected = False
        self.ovp_limit_v = 25.0
        self.ocp_limit_a = 2.0
        self._last_set_v = 0.0
        self.is_output_on = False

    def connect(self) -> str:
        if self.simulation:
            self.connected = True
            return f"{self.model},SIMULATED ({self.channel})"

        if pyvisa is None:
            raise RuntimeError("pyvisa tidak dipasang. Jalankan: pip install pyvisa")

        try:
            self._rm = pyvisa.ResourceManager()
            self._inst = self._rm.open_resource(self.gpib_address)
            self._inst.timeout = 5000
            idn = self._query_with_retry("*IDN?")
            if "E3633" in idn.upper():
                self.model = "Keysight E3633A"
                self.channel = "OUT1"
            elif not self.is_dual_output_model(self.model):
                self.channel = "OUT1"
            self._select_channel_if_needed()
            self.connected = True
            return idn
        except Exception:
            self.disconnect()
            raise

    def disconnect(self) -> None:
        self.output_off()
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

    def _select_channel_if_needed(self) -> None:
        if self.is_dual_output_model(self.model) and not self.simulation and self._inst is not None:
            self._write_with_retry(f"INST:SEL {self.channel}")

    def _query_with_retry(self, cmd: str) -> str:
        if self._inst is None:
            raise ConnectionError("PSU GPIB is not connected")
        last_err = None
        for _ in range(self.retry_count):
            try:
                return self._inst.query(cmd).strip()
            except Exception as exc:
                last_err = exc
                time.sleep(0.2)
        raise ConnectionError(f"PSU GPIB query failed ({cmd}): {last_err}")

    def _write_with_retry(self, cmd: str) -> None:
        if self._inst is None:
            raise ConnectionError("PSU GPIB is not connected")
        last_err = None
        for _ in range(self.retry_count):
            try:
                self._inst.write(cmd)
                return
            except Exception as exc:
                last_err = exc
                time.sleep(0.2)
        raise ConnectionError(f"PSU GPIB write failed ({cmd}): {last_err}")

    def configure_limits(self, ovp_v: float, ocp_a: float) -> None:
        self.ovp_limit_v = float(ovp_v)
        self.ocp_limit_a = float(ocp_a)

        if self.simulation:
            self.simulator.psu_ovp_v = self.ovp_limit_v
            self.simulator.psu_ocp_a = self.ocp_limit_a
            return

        self._select_channel_if_needed()
        self._write_with_retry(f"VOLT:PROT {self.ovp_limit_v:.3f}")
        self._write_with_retry("VOLT:PROT:STAT ON")
        self._write_with_retry(f"CURR {self.ocp_limit_a:.4f}")

    def set_voltage(self, voltage_v: float) -> float:
        clamped_v = max(0.0, min(float(voltage_v), self.ovp_limit_v))
        self._last_set_v = clamped_v

        if self.simulation:
            self.simulator.psu_set_v = clamped_v
            return clamped_v

        self._select_channel_if_needed()
        self._write_with_retry(f"VOLT {clamped_v:.4f}")
        return clamped_v

    def output_on(self) -> None:
        self.is_output_on = True
        if self.simulation:
            self.simulator.psu_output_on = True
            return
        self._select_channel_if_needed()
        self._write_with_retry("OUTP ON")

    def output_off(self) -> None:
        """Safe emergency/normal shutdown. Never raises unhandled exceptions."""
        self.is_output_on = False
        self._last_set_v = 0.0
        if self.simulation:
            self.simulator.psu_output_on = False
            self.simulator.psu_set_v = 0.0
            return

        if self._inst is not None:
            try:
                self._select_channel_if_needed()
                self._inst.write("OUTP OFF")
            except Exception:
                pass

    def measure_vip(self) -> Tuple[float, float, float]:
        if self.simulation:
            self.simulator.step_physics()
            return self.simulator.get_electrical_readout()

        self._select_channel_if_needed()
        v = float(self._query_with_retry("MEAS:VOLT?"))
        i = float(self._query_with_retry("MEAS:CURR?"))
        return round(v, 4), round(i, 4), round(v * i, 4)

    def is_in_compliance(self, v_meas: float, i_meas: float) -> Tuple[bool, str]:
        """Checks if PSU is saturated at OVP or OCP compliance limit (CP Option A)."""
        if self._last_set_v >= (self.ovp_limit_v - 0.02):
            return True, f"OVP Limit ({self.ovp_limit_v:.2f}V)"
        if i_meas >= (self.ocp_limit_a * 0.99):
            return True, f"OCP/CC Limit ({self.ocp_limit_a:.2f}A)"
        return False, ""

    def run_sense_pulse(
        self,
        voltage_v: float = 1.0,
        duration_s: float = 3.0,
        sleep_fn=time.sleep,
    ) -> Tuple[float, float, float]:
        """Low-power sense pulse before main power ON to measure R_initial safely."""
        self.set_voltage(voltage_v)
        self.output_on()
        try:
            sleep_fn(max(0.05, float(duration_s)))
            v_meas, i_meas, _ = self.measure_vip()
        finally:
            self.output_off()

        if i_meas <= 1e-4:
            raise ValueError(
                f"Sense pulse current is too low ({i_meas:.5f} A at {v_meas:.3f} V). "
                "Check the UUT wiring connection (open circuit)."
            )

        r_initial = round(v_meas / i_meas, 4)
        return r_initial, v_meas, i_meas
