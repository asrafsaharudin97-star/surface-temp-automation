from typing import Tuple
from drivers.psu_driver import KeysightPSU


class CVController:
    """Isolated Constant Voltage (CV) Controller."""

    def __init__(self, psu: KeysightPSU):
        self.psu = psu
        self.target_voltage_v: float = 0.0

    def start_step(self, target_voltage_v: float) -> float:
        self.target_voltage_v = float(target_voltage_v)
        applied_v = self.psu.set_voltage(self.target_voltage_v)
        self.psu.output_on()
        return applied_v

    def update(self, v_meas: float, i_meas: float, p_meas: float) -> Tuple[float, bool, str]:
        """
        Maintains constant voltage and monitors compliance (OVP/OCP).
        Returns: (commanded_v, in_compliance, compliance_reason)
        """
        in_comp, reason = self.psu.is_in_compliance(v_meas, i_meas)
        if not in_comp and abs(self.psu._last_set_v - min(self.target_voltage_v, self.psu.ovp_limit_v)) > 0.01:
            self.psu.set_voltage(self.target_voltage_v)
        return self.psu._last_set_v, in_comp, reason
