from collections import deque
from typing import Deque, Dict, List, Optional, Tuple
from core.models import SafetyEvent


class SafetyMonitor:
    """
    Mandatory Background Safety Monitor (v3.29).
    Always 100% ON — cannot be disabled from GUI.
    Covers:
      1. TC Open / TC Burn -> AUTO-ABORT (OUTP OFF)
      2. Component Burn (Open, Short, Over-Temp, Thermal Spike) -> AUTO-ABORT (OUTP OFF)
      3. TC Detached -> AUTO-PAUSE (PSU stays ON) + Visual & Audio Alarm
      4. No Temp Rise (Loose TC after 5 min) -> Visual/Log Warning only
    """

    def __init__(
        self,
        max_temp_cutoff_c: float = 130.0,
        grace_period_s: float = 5.0,
        ocp_limit_a: float = 2.0,
    ):
        self.max_temp_cutoff_c = float(max_temp_cutoff_c)
        self.grace_period_s = float(grace_period_s)
        self.ocp_limit_a = float(ocp_limit_a)

        self.r_initial_ohm: Optional[float] = None
        self.baseline_current_a: Optional[float] = None
        self.power_on_elapsed_s: Optional[float] = None
        self.initial_uut_temps: Dict[str, float] = {}
        self.no_temp_rise_warned: Dict[str, bool] = {}

        # Rolling short history for rate checks: ch -> deque of (elapsed_s, temp_c)
        self._temp_history: Dict[str, Deque[Tuple[float, float]]] = {}

    def reset_for_step(
        self,
        elapsed_s: float,
        r_initial_ohm: float,
        current_uut_temps: Dict[str, Optional[float]],
    ) -> None:
        self.r_initial_ohm = r_initial_ohm
        self.baseline_current_a = None
        self.power_on_elapsed_s = elapsed_s
        self.initial_uut_temps = {
            ch: t for ch, t in current_uut_temps.items() if t is not None
        }
        self.no_temp_rise_warned = {ch: False for ch in current_uut_temps}

    def clear_history_after_resume(self) -> None:
        """Clears short-term slope buffer after Tester reattaches TC and clicks RESUME."""
        self._temp_history.clear()

    def evaluate(
        self,
        elapsed_s: float,
        ambient_temp_c: Optional[float],
        uut_temps_c: Dict[str, Optional[float]],
        v_meas: float,
        i_meas: float,
        p_meas: float,
        psu_on: bool,
        is_paused: bool = False,
    ) -> List[SafetyEvent]:
        events: List[SafetyEvent] = []

        # -----------------------------------------------------
        # 1. TC Open / TC Burn (Always active, even when paused)
        # -----------------------------------------------------
        if ambient_temp_c is None:
            events.append(
                SafetyEvent(
                    severity="ABORT",
                    code="TC_OPEN",
                    message="TC Open/Burnout dikesan pada saluran Ambient!",
                    channel="AMBIENT",
                )
            )
            return events

        for ch, temp in uut_temps_c.items():
            if temp is None or temp < -50.0 or temp > 1200.0:
                events.append(
                    SafetyEvent(
                        severity="ABORT",
                        code="TC_OPEN",
                        message=f"TC Open/Burnout dikesan pada {ch} (bacaan tidak sah/Burnout)!",
                        channel=ch,
                    )
                )
                return events

        # -----------------------------------------------------
        # 2. Over-Temperature Cutoff (Always active)
        # -----------------------------------------------------
        for ch, temp in uut_temps_c.items():
            if temp is not None and temp >= self.max_temp_cutoff_c:
                events.append(
                    SafetyEvent(
                        severity="ABORT",
                        code="COMPONENT_BURN",
                        message=(
                            f"Over-Temperature Cutoff pada {ch}: {temp:.2f} °C "
                            f">= had {self.max_temp_cutoff_c:.1f} °C!"
                        ),
                        channel=ch,
                    )
                )
                return events

        # Update per-channel short rolling history for slope checks
        for ch, temp in uut_temps_c.items():
            if temp is None:
                continue
            hist = self._temp_history.setdefault(ch, deque(maxlen=12))
            hist.append((elapsed_s, temp))

        if not psu_on:
            return events

        # Grace period check after main power ON / step transition
        time_since_power_on = (
            elapsed_s - self.power_on_elapsed_s
            if self.power_on_elapsed_s is not None
            else 0.0
        )
        if time_since_power_on < self.grace_period_s:
            return events

        # Capture stable baseline current right after grace period
        if self.baseline_current_a is None and i_meas > 0.01:
            self.baseline_current_a = i_meas

        # -----------------------------------------------------
        # 3. Electrical Component Burn (Open / Short Circuit)
        # -----------------------------------------------------
        if self.baseline_current_a is not None and self.baseline_current_a > 0.02:
            if i_meas < (self.baseline_current_a * 0.20) and v_meas > 0.5:
                events.append(
                    SafetyEvent(
                        severity="ABORT",
                        code="COMPONENT_BURN",
                        message=(
                            f"Component Burn (Open Circuit): Arus jatuh >80% "
                            f"(dari {self.baseline_current_a:.3f} A ke {i_meas:.3f} A)!"
                        ),
                    )
                )
                return events

        if self.r_initial_ohm and self.r_initial_ohm > 0.05 and i_meas > 0.02:
            r_live = v_meas / i_meas
            if r_live < (self.r_initial_ohm * 0.30):
                events.append(
                    SafetyEvent(
                        severity="ABORT",
                        code="COMPONENT_BURN",
                        message=(
                            f"Component Burn (Short Circuit): Rintangan jatuh ke {r_live:.3f} Ω "
                            f"(<30% R_initial {self.r_initial_ohm:.3f} Ω)!"
                        ),
                    )
                )
                return events

        # -----------------------------------------------------
        # 4. Thermal Spike (> +15 C/min) & TC Detached (Drop >= 8 C/min)
        # -----------------------------------------------------
        for ch, temp in uut_temps_c.items():
            hist = self._temp_history.get(ch)
            if not hist or len(hist) < 2 or temp is None:
                continue

            prev_t, prev_val = hist[-2]
            dt_s = elapsed_s - prev_t
            if dt_s <= 0.5:
                continue
            rate_c_per_min = ((temp - prev_val) / dt_s) * 60.0

            # Thermal Spike -> Component Burn AUTO-ABORT
            if rate_c_per_min > 15.0 and (temp - prev_val) >= 2.5:
                events.append(
                    SafetyEvent(
                        severity="ABORT",
                        code="COMPONENT_BURN",
                        message=(
                            f"Component Burn (Thermal Spike) pada {ch}: "
                            f"+{rate_c_per_min:.1f} °C/min (suhu {temp:.2f} °C)!"
                        ),
                        channel=ch,
                    )
                )
                return events

            # TC Detached -> AUTO-PAUSE (PSU stays ON) + Alarm (skip if already paused)
            if not is_paused and p_meas > 0.2:
                was_heated = prev_val > (ambient_temp_c + 10.0)
                if was_heated and rate_c_per_min <= -8.0 and (prev_val - temp) >= 1.5:
                    events.append(
                        SafetyEvent(
                            severity="PAUSE",
                            code="TC_DETACHED",
                            message=(
                                f"TC Detached dikesan pada {ch}: Suhu jatuh mendadak "
                                f"({rate_c_per_min:.1f} °C/min dari {prev_val:.1f} °C ke {temp:.1f} °C). "
                                "Ujian di-PAUSE (PSU kekal ON). Sila lekatkan semula TC & tekan RESUME."
                            ),
                            channel=ch,
                        )
                    )

        # -----------------------------------------------------
        # 5. Early Loose TC (No Temp Rise after 5 minutes)
        # -----------------------------------------------------
        if not is_paused and time_since_power_on >= 300.0 and p_meas > 0.5:
            for ch, temp in uut_temps_c.items():
                if temp is None or self.no_temp_rise_warned.get(ch, False):
                    continue
                t0 = self.initial_uut_temps.get(ch, ambient_temp_c)
                if (temp - t0) < 2.0:
                    self.no_temp_rise_warned[ch] = True
                    events.append(
                        SafetyEvent(
                            severity="WARNING",
                            code="NO_TEMP_RISE",
                            message=(
                                f"[AMARAN] Tiada kenaikan suhu ketara pada {ch} selepas 5 minit "
                                f"(ΔT = {temp - t0:.2f} °C < 2.0 °C). Semak lekatan TC."
                            ),
                            channel=ch,
                        )
                    )

        return events
