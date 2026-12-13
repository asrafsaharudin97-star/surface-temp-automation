import math
from typing import Tuple
from drivers.psu_driver import KeysightPSU


class CPController:
    """
    Isolated Constant Power (CP) Controller (v3.26+):
    - Smart initial voltage: V_start = sqrt(P_target * R_initial) with 90% soft-start.
    - Option A Compliance Handling: if PSU reaches OVP/OCP limit, keep PSU at safe
      maximum, emit compliance warning, and continue normal test execution.
    """

    def __init__(self, psu: KeysightPSU, soft_start_ratio: float = 0.90, max_step_v: float = 1.0):
        self.psu = psu
        self.soft_start_ratio = soft_start_ratio
        self.max_step_v = max_step_v
        self.target_power_w: float = 0.0
        self.last_v_start: float = 0.0
        self.current_cmd_v: float = 0.0
        self.compliance_active: bool = False

    @staticmethod
    def calculate_v_start(target_power_w: float, r_initial_ohm: float) -> float:
        if target_power_w <= 0 or r_initial_ohm <= 0:
            return 0.0
        return math.sqrt(float(target_power_w) * float(r_initial_ohm))

    def start_step(self, target_power_w: float, r_ref_ohm: float) -> Tuple[float, float]:
        """
        Applies 90% soft-start voltage calculated from R_initial/R_ref.
        Returns: (v_ideal, v_soft_applied)
        """
        self.target_power_w = float(target_power_w)
        self.compliance_active = False
        v_ideal = self.calculate_v_start(self.target_power_w, r_ref_ohm)
        self.last_v_start = v_ideal
        v_soft = min(v_ideal * self.soft_start_ratio, self.psu.ovp_limit_v)
        self.current_cmd_v = self.psu.set_voltage(v_soft)
        self.psu.output_on()
        return round(v_ideal, 4), round(self.current_cmd_v, 4)

    def update(self, v_meas: float, i_meas: float, p_meas: float) -> Tuple[float, bool, str]:
        """
        Adjusts voltage smoothly to hold P_target without overshooting.
        If saturated at OVP/OCP (Option A), holds safe limit and flags warning.
        Returns: (new_cmd_v, in_compliance, compliance_reason)
        """
        if self.target_power_w <= 0:
            return self.current_cmd_v, False, ""

        # Compute estimated live resistance
        if i_meas > 1e-4 and v_meas > 1e-4:
            r_live = v_meas / i_meas
            v_needed = math.sqrt(self.target_power_w * r_live)
        else:
            v_needed = self.current_cmd_v

        # Check OVP saturation
        if v_needed > self.psu.ovp_limit_v + 0.02:
            self.current_cmd_v = self.psu.set_voltage(self.psu.ovp_limit_v)
            self.compliance_active = True
            return (
                self.current_cmd_v,
                True,
                f"OVP Limit ({self.psu.ovp_limit_v:.2f}V) - Target {self.target_power_w:.2f}W, Actual {p_meas:.2f}W",
            )

        # Check OCP/CC saturation
        in_comp, reason = self.psu.is_in_compliance(v_meas, i_meas)
        if in_comp and p_meas < self.target_power_w * 0.98:
            self.compliance_active = True
            return (
                self.current_cmd_v,
                True,
                f"{reason} - Target {self.target_power_w:.2f}W, Actual {p_meas:.2f}W",
            )

        # Smooth proportional adjustment with clamped step
        delta_v = v_needed - self.current_cmd_v
        if abs(delta_v) > 0.005:
            step = max(-self.max_step_v, min(self.max_step_v, delta_v * 0.85))
            self.current_cmd_v = self.psu.set_voltage(self.current_cmd_v + step)

        self.compliance_active = False
        return self.current_cmd_v, False, ""
