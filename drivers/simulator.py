import math
import random
import time
from typing import Dict, List, Optional, Tuple


class LabSimulator:
    """Shared thermal & electrical simulator for Simulation Mode & stress tests."""

    FAULT_SCENARIOS = {
        "Normal": None,
        "Component Burn": "burn_open",
        "TC Open": "tc_open",
        "TC Detached": "tc_detached",
        "Over-Temp (Max Temp)": "over_temp",
        "Comm Error": "comm_error",
    }

    def __init__(
        self,
        r_initial_ohm: float = 10.24,
        ambient_c: float = 25.4,
        time_scale: float = 1.0,
        noise_enabled: bool = True,
        manual_step: bool = False,
    ):
        self.ambient_base_c = ambient_c
        self.time_scale = max(0.1, float(time_scale))
        self.noise_enabled = noise_enabled
        self.manual_step = manual_step

        self.chamber_model: str = "ESPEC SH-242"
        self.chamber_enabled = False
        self.chamber_setpoint_c = 40.0
        self.chamber_temp_c = ambient_c

        self.psu_output_on = False
        self.psu_set_v = 0.0
        self.psu_ovp_v = 25.0
        self.psu_ocp_a = 2.0

        self.r_cold_ohm = r_initial_ohm
        self.temp_coeff_alpha = 0.0012  # ~+0.12% / C

        self.active_channels: List[str] = ["CH01", "CH02"]
        self.uut_temps_c: Dict[str, float] = {
            "CH02": ambient_c,
        }
        self._rth_map: Dict[str, float] = {
            "CH02": 3.0,   # Hot spot (~37.5 C rise at 12.5 W)
        }
        self._last_update = time.monotonic()

        # Fault injection modes:
        # None | "burn_open" | "burn_short" | "over_temp" | "thermal_spike"
        # | "tc_open" | "tc_detached" | "no_temp_rise" | "high_r_compliance" | "comm_error"
        self.fault_mode: Optional[str] = None
        self._scheduled_fault: Optional[str] = None
        self._power_on_elapsed_s: float = 0.0

    def configure_fault_scenario(self, scenario_name: str) -> None:
        self.fault_mode = None
        self._power_on_elapsed_s = 0.0
        self._scheduled_fault = self.FAULT_SCENARIOS.get(scenario_name, None)

    def reset(self) -> None:
        self.chamber_enabled = False
        self.chamber_temp_c = self.ambient_base_c
        self.psu_output_on = False
        self.psu_set_v = 0.0
        for ch in self.uut_temps_c:
            self.uut_temps_c[ch] = self.ambient_base_c
        self.fault_mode = None
        self._scheduled_fault = None
        self._power_on_elapsed_s = 0.0
        self._last_update = time.monotonic()

    def step_physics(self, dt_override_s: Optional[float] = None) -> None:
        now = time.monotonic()
        if dt_override_s is not None:
            dt = max(0.0, float(dt_override_s))
        elif self.manual_step:
            return
        else:
            raw_dt = (now - self._last_update) * self.time_scale
            if raw_dt < 0.05:
                return
            dt = min(raw_dt, 15.0)
        self._last_update = now

        if self.psu_output_on and dt > 0:
            self._power_on_elapsed_s += dt
            if self._scheduled_fault is not None and self.fault_mode is None and self._power_on_elapsed_s >= 30.0:
                if self._scheduled_fault == "tc_detached":
                    if self.uut_temps_c.get("CH02", self.chamber_temp_c) >= self.chamber_temp_c + 11.5:
                        self.fault_mode = "tc_detached"
                else:
                    self.fault_mode = self._scheduled_fault
        elif not self.psu_output_on and self.fault_mode is None:
            self._power_on_elapsed_s = 0.0

        # 1. Chamber thermal ramp (tau ~ 45s in sim)
        target_env = self.chamber_setpoint_c if self.chamber_enabled else self.ambient_base_c
        tau_chamber = 45.0
        if dt > 0:
            self.chamber_temp_c += (target_env - self.chamber_temp_c) * (1.0 - math.exp(-dt / tau_chamber))

        # 2. Electrical power
        _, _, power_w = self.get_electrical_readout()

        # 3. UUT thermal response (realistic tau ~ 540s -> smooth, gradual heating)
        tau_uut = 540.0
        for index, ch in enumerate([ch for ch in self.active_channels if ch != "CH01"], start=2):
            if ch not in self.uut_temps_c:
                self.uut_temps_c[ch] = self.chamber_temp_c
            if ch not in self._rth_map:
                self._rth_map[ch] = max(1.0, 3.4 - (index * 0.2))
        for ch, rth in self._rth_map.items():
            if self.fault_mode == "no_temp_rise" and ch == "CH02":
                target_t = self.chamber_temp_c + 0.5
            else:
                target_t = self.chamber_temp_c + (power_w * rth)

            if self.fault_mode == "tc_detached" and ch == "CH02":
                # Rapid drop toward ambient (> 10 C/min)
                drop = max(2.5, (self.uut_temps_c[ch] - self.chamber_temp_c) * min(1.0, dt / 10.0))
                self.uut_temps_c[ch] = max(self.chamber_temp_c, self.uut_temps_c[ch] - drop)
            elif (
                self._scheduled_fault == "tc_detached"
                and self.fault_mode is None
                and self.psu_output_on
                and ch == "CH02"
                and dt > 0
            ):
                # Warm up CH02 safely (< 15 C/min) above ambient + 11.5 C before detaching
                self.uut_temps_c[ch] = min(
                    self.chamber_temp_c + 12.5,
                    self.uut_temps_c[ch] + min(2.3, dt * 0.23),
                )
            elif self.fault_mode == "over_temp" and ch == "CH02":
                self.uut_temps_c[ch] = max(self.uut_temps_c[ch] + 5.0, 145.0)
            elif self.fault_mode == "thermal_spike" and ch == "CH02":
                self.uut_temps_c[ch] += 25.0 * max(1.0, dt / 10.0)
            else:
                if dt > 0:
                    self.uut_temps_c[ch] += (target_t - self.uut_temps_c[ch]) * (1.0 - math.exp(-dt / tau_uut))

    def get_current_resistance(self) -> float:
        if self.fault_mode == "burn_open":
            return 1e6
        if self.fault_mode == "burn_short":
            return max(0.2, self.r_cold_ohm * 0.1)
        if self.fault_mode == "high_r_compliance":
            return self.r_cold_ohm * 2.5
        avg_uut_t = sum(self.uut_temps_c.values()) / len(self.uut_temps_c)
        delta_t = max(0.0, avg_uut_t - self.ambient_base_c)
        return self.r_cold_ohm * (1.0 + self.temp_coeff_alpha * delta_t)

    def get_electrical_readout(self) -> Tuple[float, float, float]:
        if not self.psu_output_on:
            return 0.0, 0.0, 0.0

        r_now = self.get_current_resistance()
        v_cmd = min(self.psu_set_v, self.psu_ovp_v)
        i_calc = v_cmd / r_now if r_now > 1e-6 else self.psu_ocp_a

        if i_calc >= self.psu_ocp_a:
            i_meas = self.psu_ocp_a
            v_meas = i_meas * r_now
        else:
            v_meas = v_cmd
            i_meas = i_calc

        if self.noise_enabled:
            v_meas = max(0.0, v_meas + random.uniform(-0.002, 0.002))
            i_meas = max(0.0, i_meas + random.uniform(-0.0008, 0.0008))

        return round(v_meas, 4), round(i_meas, 4), round(v_meas * i_meas, 4)

    def get_channel_temp(self, ch: str) -> Optional[float]:
        self.step_physics()
        if self.fault_mode == "tc_open" and ch == "CH02":
            return None
        jitter = random.uniform(-0.05, 0.05) if self.noise_enabled else 0.0
        if ch == "CH01":
            return round(self.chamber_temp_c + jitter, 2)
        if ch in self.uut_temps_c:
            return round(self.uut_temps_c[ch] + jitter, 2)
        return None
