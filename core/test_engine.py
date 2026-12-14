import datetime
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple, Union

from config.settings_manager import sanitize_channel_settings, validate_settings
from core.cp_controller import CPController
from core.cv_controller import CVController
from core.models import SafetyEvent, SampleRecord, TestSummary
from core.safety_monitor import SafetyMonitor
from core.system_guard import SystemGuard, play_alarm
from drivers import ChamberPDL3J, ChamberSH242, create_chamber_driver
from drivers.datalogger_lan import YokogawaDataloggerLAN
from drivers.power_meter import YokogawaPowerMeter
from drivers.psu_driver import KeysightPSU
from drivers.simulator import LabSimulator
from reporting.exporter import ReportExporter


class SurfaceTempTestEngine:
    """
    Background worker engine for Surface Temperature Test Automation (v3.29).
    Executes:
      Init -> Chamber Soak (±2.0 C trigger) -> Sense Pulse (R_initial)
      -> CV/CP Power Injection (Single or Multi-Step)
      -> 10s Sampling + Mandatory Safety + Stability (±1.0 C/hr for 60 min, max 180 min)
      -> Record R_final & Delta R% -> OUTP OFF -> Chamber Post-Test -> Export CSV/PNG/TXT
    """

    def __init__(
        self,
        settings: Dict[str, Any],
        report_dir: Path,
        on_event: Optional[Callable[[str, Any], None]] = None,
        simulator: Optional[LabSimulator] = None,
        fast_mode: bool = False,
        sim_speed: float = 1.0,
    ):
        self.settings = settings
        self.report_dir = Path(report_dir)
        self.on_event = on_event or (lambda evt, payload: None)
        self.fast_mode = fast_mode  # Used for automated unit/stress tests
        self.sim_speed = max(1.0, float(sim_speed))
        self.sim_fault_scenario: str = "Normal"

        self.sim = simulator or LabSimulator(manual_step=fast_mode)
        if fast_mode:
            self.sim.manual_step = True
        self.guard = SystemGuard()

        self.chamber: Optional[Union[ChamberSH242, ChamberPDL3J]] = None
        self.psu: Optional[KeysightPSU] = None
        self.datalogger: Optional[YokogawaDataloggerLAN] = None
        self.power_meter: Optional[YokogawaPowerMeter] = None

        self.exporter: Optional[ReportExporter] = None
        self._thread: Optional[threading.Thread] = None

        # Control flags
        self._running = False
        self._emergency_stop_event = threading.Event()

        # Runtime state
        self.termination_status = "IDLE"
        self.last_summary: Optional[TestSummary] = None
        self._sample_count = 0
        self._sim_elapsed_s = 0.0

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def _effective_sim_speed(self) -> float:
        if not bool(self.settings.get("simulation_mode", True)):
            return 1.0
        return max(1.0, float(self.sim_speed))

    def _emit(self, event_type: str, payload: Any) -> None:
        try:
            self.on_event(event_type, payload)
        except Exception:
            pass

    def _log(self, tag: str, message: str, level: str = "INFO") -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self._emit("log", {"timestamp": ts, "tag": tag, "message": message, "level": level})

    def _set_status(self, text: str, color: str = "green") -> None:
        self._emit("status", {"text": text, "color": color})

    def build_drivers(self, simulation_mode: Optional[bool] = None) -> None:
        if simulation_mode is not None:
            self.settings["simulation_mode"] = bool(simulation_mode)
        sim_mode = bool(self.settings.get("simulation_mode", True))
        retry = int(self.settings["test_params"].get("comm_retry_count", 3))

        ch_cfg = self.settings["chamber"]
        chamber_model = ch_cfg.get("model", "ESPEC SH-242")
        self.sim.chamber_model = chamber_model
        self.chamber = create_chamber_driver(
            model=chamber_model,
            gpib_address=ch_cfg["gpib_address"],
            simulation=sim_mode,
            simulator=self.sim,
            retry_count=retry,
        )

        psu_cfg = self.settings["psu"]
        self.psu = KeysightPSU(
            model=psu_cfg["model"],
            gpib_address=psu_cfg["gpib_address"],
            channel=psu_cfg["channel"],
            simulation=sim_mode,
            simulator=self.sim,
            retry_count=retry,
        )
        self.guard.register_emergency_shutdown(self.psu.output_off)

        dl_cfg = self.settings["datalogger"]
        self.datalogger = YokogawaDataloggerLAN(
            model=dl_cfg["model"],
            ip_address=dl_cfg["ip_address"],
            port=int(dl_cfg.get("port", 34318)),
            simulation=sim_mode,
            simulator=self.sim,
            retry_count=retry,
        )

        pm_cfg = self.settings["power_meter"]
        self.power_meter = YokogawaPowerMeter(
            model=pm_cfg["model"],
            gpib_address=pm_cfg["gpib_address"],
            simulation=sim_mode,
            simulator=self.sim,
            retry_count=retry,
        )

    def disconnect_all(self) -> None:
        """Closes all driver handles so the next connect uses the latest settings."""
        for drv in (self.chamber, self.psu, self.datalogger, self.power_meter):
            if drv is None:
                continue
            try:
                drv.disconnect()
            except Exception:
                pass
            try:
                drv.connected = False
            except Exception:
                pass

    def connect_and_verify(
        self,
        raise_on_error: bool = True,
        simulation_mode: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Connects enabled instruments independently and runs Datalogger Auto-Sense Channel."""
        if simulation_mode is not None:
            self.settings["simulation_mode"] = bool(simulation_mode)
        sim_mode = bool(self.settings.get("simulation_mode", True))
        validation_errors = validate_settings(self.settings)
        if validation_errors:
            if raise_on_error:
                raise ConnectionError("; ".join(validation_errors))
            return {
                "device_status": {},
                "errors": {"settings": "; ".join(validation_errors)},
            }
        self.disconnect_all()
        self.build_drivers(simulation_mode=sim_mode)
        info: Dict[str, Any] = {}
        device_status: Dict[str, Dict[str, Any]] = {}
        errors: Dict[str, str] = {}

        targets = []
        if self.settings["chamber"]["use_chamber"]:
            targets.append(("chamber", "Chamber", self.chamber))
        targets.append(("psu", "PSU", self.psu))
        targets.append(("datalogger", "Datalogger", self.datalogger))
        if self.settings["power_meter"]["use_power_meter"]:
            targets.append(("power_meter", "Power Meter", self.power_meter))

        for key, label, drv in targets:
            try:
                res = drv.connect()
                info[key] = res
                device_status[key] = {"ok": True, "label": label, "detail": res}
            except Exception as exc:
                err_msg = str(exc)
                errors[key] = err_msg
                device_status[key] = {"ok": False, "label": label, "error": err_msg}

        dl_cfg = self.settings["datalogger"]
        if device_status.get("datalogger", {}).get("ok"):
            max_ch = int(dl_cfg.get("scan_max_channels", 20))
            auto_sense = bool(dl_cfg.get("auto_sense_channels", True))

            if auto_sense:
                try:
                    sensed_ambient, sensed_uut_map = self.datalogger.auto_sense_channels(max_channels=max_ch)
                    custom_uut_labels = dict(dl_cfg.get("uut_channels", {}))
                    uut_map = {}
                    if (
                        sensed_ambient
                        and sensed_ambient.upper() != "CH01"
                        and 2 <= int(sensed_ambient.upper().replace("CH", ""))
                        <= max_ch
                    ):
                        sensed_uut_map = {sensed_ambient: "UUT 1", **sensed_uut_map}
                    for ch in [f"CH{i:02d}" for i in range(2, max_ch + 1)]:
                        if ch in sensed_uut_map:
                            uut_map[ch] = custom_uut_labels.get(ch, sensed_uut_map[ch])

                    dl_cfg["ambient_channel"] = "CH01"
                    dl_cfg["uut_channels"] = uut_map
                    info["auto_sense"] = {"ambient": "CH01", "uuts": uut_map}
                except Exception as exc:
                    err_msg = f"Auto-Sense failed: {exc}"
                    errors["datalogger"] = err_msg
                    device_status["datalogger"] = {"ok": False, "label": "Datalogger", "error": err_msg}
            else:
                dl_cfg["ambient_channel"] = "CH01"
                dl_cfg["uut_channels"] = dict(dl_cfg.get("uut_channels", {}))
                configured_channels = ["CH01"] + list(dl_cfg["uut_channels"].keys())
                readings = self.datalogger.read_channels(configured_channels)
                warnings = []
                for ch in configured_channels:
                    temp = readings.get(ch)
                    if temp is None or temp < -50.0 or temp > 1200.0:
                        warnings.append(f"{ch} open/disconnected or invalid thermocouple reading")
                info["manual_channels"] = True
                info["warnings"] = warnings

        info["device_status"] = device_status
        info["errors"] = errors
        if errors and raise_on_error:
            summary_msg = "; ".join(f"{device_status[k]['label']}: {msg}" for k, msg in errors.items())
            raise ConnectionError(summary_msg)

        return info

    def start(self) -> None:
        if self._running:
            return
        self._emergency_stop_event.clear()
        self._running = True
        self._thread = threading.Thread(target=self._run_sequence, daemon=True)
        self._thread.start()

    def run_blocking(self) -> TestSummary:
        """Synchronous execution helper for automated integration/stress tests."""
        self._emergency_stop_event.clear()
        self._running = True
        self._run_sequence()
        return self.last_summary

    def emergency_stop(self) -> None:
        """Immediate Emergency Stop (v3.28/v3.29): bypasses loop & sends OUTP OFF."""
        self._emergency_stop_event.set()
        if self.psu is not None:
            self.psu.output_off()
        self._log("EMERGENCY", "EMERGENCY STOP (TESTER) activated — OUTP OFF sent immediately!", "ERROR")
        self._set_status("EMERGENCY STOP (TESTER)", "red")

    def _sleep_interruptible(self, seconds: float) -> bool:
        """Sleeps in small slices so EMERGENCY STOP responds instantly. Returns False if stopped."""
        if self.fast_mode:
            if self._emergency_stop_event.is_set():
                return False
            self._sim_elapsed_s += seconds
            self.sim.step_physics(dt_override_s=seconds)
            return True

        speed = self._effective_sim_speed
        end_t = time.monotonic() + (max(0.0, seconds) / speed)
        while time.monotonic() < end_t:
            if self._emergency_stop_event.is_set():
                return False
            time.sleep(min(0.1, max(0.01, end_t - time.monotonic())))
        if self._emergency_stop_event.is_set():
            return False
        if speed > 1.0:
            self._sim_elapsed_s += seconds
            self.sim.step_physics(dt_override_s=seconds)
        return True

    def _read_vip(self) -> Tuple[float, float, float]:
        if self.settings["power_meter"]["use_power_meter"] and self.power_meter and self.power_meter.connected:
            return self.power_meter.measure_vip()
        return self.psu.measure_vip()

    @staticmethod
    def _compute_rate_c_per_hr(
        history: Deque[Tuple[float, float]],
        window_s: float = 600.0,
        min_window_s: float = 120.0,
    ) -> Optional[float]:
        """Calculates least-squares temperature drift rate in C/hr over recent window (default 10 min)."""
        if len(history) < 2:
            return None
        t_latest = history[-1][0]
        pts = [(t, v) for t, v in history if (t_latest - t) <= window_s]
        if len(pts) < 2 or (pts[-1][0] - pts[0][0]) < min_window_s:
            return None

        t0 = pts[0][0]
        n = len(pts)
        xs = [t - t0 for t, _ in pts]
        ys = [v for _, v in pts]
        mean_x = sum(xs) / n
        mean_y = sum(ys) / n
        denom = sum((x - mean_x) ** 2 for x in xs)
        if denom <= 1e-12:
            return None
        numer = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
        return round((numer / denom) * 3600.0, 3)

    def _run_sequence(self) -> None:
        start_dt = datetime.datetime.now()
        start_mono = time.monotonic()
        self._sim_elapsed_s = 0.0
        self._sample_count = 0
        accelerated_sim = (not self.fast_mode) and self._effective_sim_speed > 1.0
        self.sim.manual_step = self.fast_mode or accelerated_sim

        def get_elapsed() -> float:
            return self._sim_elapsed_s if (self.fast_mode or accelerated_sim) else (time.monotonic() - start_mono)

        meta = self.settings.get("metadata", {})
        sample_id = meta.get("sample_id", "").strip() or "UUT"
        tester_name = meta.get("tester", "").strip() or "Tester"
        notes_text = meta.get("notes", "").strip()

        ch_cfg = self.settings["chamber"]
        psu_cfg = self.settings["psu"]
        dl_cfg = self.settings["datalogger"]
        tp = self.settings["test_params"]

        use_chamber = bool(ch_cfg["use_chamber"])
        use_pm = bool(self.settings["power_meter"].get("use_power_meter", False))
        chamber_sp = float(ch_cfg["setpoint_c"])
        soak_min = float(ch_cfg["soak_time_min"])
        arrival_tol = float(ch_cfg.get("arrival_tolerance_c", 2.0))
        post_action = ch_cfg.get("post_test_action", "OFF")

        ambient_ch = dl_cfg["ambient_channel"]
        uut_labels: Dict[str, str] = dict(dl_cfg["uut_channels"])
        all_channels = [ambient_ch] + list(uut_labels.keys())

        power_mode = tp["power_mode"].upper()
        if tp.get("multi_step_enabled", False) and tp.get("steps"):
            target_steps = [float(x) for x in tp["steps"]]
        else:
            target_steps = [float(tp["target_power_w"] if power_mode == "CP" else tp["target_voltage_v"])]

        sampling_s = max(1.0, float(tp.get("sampling_interval_s", 10.0)))
        stab_rate_limit = float(tp.get("stability_rate_c_per_hr", 1.0))
        stab_hold_s = float(tp.get("stability_hold_min", 60)) * 60.0
        max_timeout_s = float(tp.get("max_timeout_min", 180)) * 60.0

        ambient_init_c: Optional[float] = None
        r_initial_ohm: Optional[float] = None
        r_final_ohm: Optional[float] = None
        delta_r_pct: Optional[float] = None
        power_inj_elapsed_s: Optional[float] = None

        compliance_warnings: List[str] = []
        safety_events_log: List[str] = []
        step_markers: List[Tuple[float, int, float, str]] = []
        peak_uut_temps: Dict[str, float] = {}
        final_uut_temps: Dict[str, Optional[float]] = {ch: None for ch in uut_labels}
        final_rates: Dict[str, Optional[float]] = {ch: None for ch in uut_labels}

        self.termination_status = "COMPLETED"
        self.guard.enable_keep_awake()

        try:
            if self.psu is None:
                self.build_drivers()

            validation_errors = validate_settings(self.settings)
            if validation_errors:
                raise RuntimeError("Invalid settings: " + "; ".join(validation_errors))
            sanitize_channel_settings(self.settings)

            # Ensure drivers connected (and match current simulation_mode)
            sim_mode = bool(self.settings.get("simulation_mode", True))
            if sim_mode and self.sim_fault_scenario != "Normal":
                self.sim.configure_fault_scenario(self.sim_fault_scenario)
                self._log("SIM", f"Simulation fault scenario armed: {self.sim_fault_scenario}", "WARNING")
            elif not sim_mode:
                self.sim.configure_fault_scenario("Normal")
            if (
                self.psu is None
                or not self.psu.connected
                or self.datalogger is None
                or not self.datalogger.connected
                or self.psu.simulation != sim_mode
                or self.datalogger.simulation != sim_mode
            ):
                conn_info = self.connect_and_verify(raise_on_error=False, simulation_mode=sim_mode)
                self._emit("device_status", conn_info.get("device_status", {}))
                if conn_info.get("errors"):
                    ds = conn_info.get("device_status", {})
                    summary_msg = "; ".join(
                        f"{ds.get(k, {}).get('label', k)}: {msg}"
                        for k, msg in conn_info["errors"].items()
                    )
                    raise ConnectionError(summary_msg)

            # Re-read channels in case Auto-Sense updated them
            validation_errors = validate_settings(self.settings)
            if validation_errors:
                raise RuntimeError("Invalid settings: " + "; ".join(validation_errors))
            sanitize_channel_settings(self.settings)
            validation_errors = validate_settings(self.settings)
            if validation_errors:
                raise RuntimeError("Invalid settings: " + "; ".join(validation_errors))
            self.settings["datalogger"]["ambient_channel"] = "CH01"
            ambient_ch = "CH01"
            uut_labels = dict(self.settings["datalogger"]["uut_channels"])
            all_channels = [ambient_ch] + list(uut_labels.keys())

            if not uut_labels:
                raise RuntimeError("No active UUT channels detected on the datalogger!")

            # Configure PSU safety limits
            self.psu.configure_limits(ovp_v=float(psu_cfg["ovp_v"]), ocp_a=float(psu_cfg["ocp_a"]))

            # Initialize streaming CSV exporter
            self.exporter = ReportExporter(
                report_dir=self.report_dir,
                sample_id=sample_id,
                ambient_channel=ambient_ch,
                uut_labels=uut_labels,
                start_dt=start_dt,
            )
            self.exporter.open_csv_stream()

            # Mandatory Background Safety Monitor
            safety = SafetyMonitor(
                max_temp_cutoff_c=float(tp.get("max_temp_cutoff_c", 130.0)),
                grace_period_s=float(tp.get("grace_period_s", 5.0)),
                ocp_limit_a=float(psu_cfg["ocp_a"]),
            )

            # -------------------------------------------------
            # STEP 1: Pre-Test Initialization & TC Burnout Check
            # -------------------------------------------------
            self._set_status("INITIALIZING", "blue")
            self._log("INIT", f"Starting test for Sample ID: {sample_id} | Tester: {tester_name}")

            init_temps = self.datalogger.read_channels(all_channels)
            ambient_init_c = init_temps.get(ambient_ch)
            if ambient_init_c is None:
                raise RuntimeError(f"TC Burnout/Open detected on Ambient channel ({ambient_ch})!")
            for ch in uut_labels:
                if init_temps.get(ch) is None:
                    raise RuntimeError(f"TC Burnout/Open detected on channel {ch} ({uut_labels[ch]})!")

            self._log("INIT", f"Initial Ambient Temperature (T_amb,init): {ambient_init_c:.2f} °C | All TC OK.")
            self._emit("init_ambient", ambient_init_c)

            # -------------------------------------------------
            # STEP 2: Optional Chamber Soak (Arrival Tolerance ±2.0 C)
            # -------------------------------------------------
            if use_chamber and soak_min > 0:
                chamber_model = ch_cfg.get("model", "ESPEC SH-242")
                self._set_status("CHAMBER RAMPING", "blue")
                self.chamber.set_temperature(chamber_sp)
                self.chamber.start_chamber()
                self._log(
                    "CHAMBER",
                    f"Chamber ({chamber_model}) ON -> Setpoint {chamber_sp:.1f} °C. "
                    f"Waiting for temperature to enter the ±{arrival_tol:.1f} °C range before starting the soak timer.",
                )

                soak_started_at: Optional[float] = None
                soak_duration_s = soak_min * 60.0

                while not self._emergency_stop_event.is_set():
                    elapsed = get_elapsed()
                    ch_t = self.chamber.read_temperature()
                    temps = self.datalogger.read_channels(all_channels)
                    amb_t = temps.get(ambient_ch)
                    uut_t = {ch: temps.get(ch) for ch in uut_labels}

                    # Mandatory TC open/overtemp check even during soak
                    evts = safety.evaluate(elapsed, amb_t, uut_t, 0.0, 0.0, 0.0, psu_on=False)
                    abort_evt = next((e for e in evts if e.severity == "ABORT"), None)
                    if abort_evt:
                        self._handle_abort(abort_evt, safety_events_log)
                        break

                    phase_name = "CHAMBER_RAMP"
                    phase_elapsed = elapsed

                    if soak_started_at is None:
                        if abs(ch_t - chamber_sp) <= arrival_tol:
                            soak_started_at = elapsed
                            self._set_status(f"CHAMBER SOAK ({soak_min:.0f}m)", "blue")
                            self._log(
                                "CHAMBER",
                                f"Chamber temperature reached {ch_t:.1f} °C (within ±{arrival_tol:.1f} °C). "
                                f"The {soak_min:.0f}-minute soak timer has started.",
                            )
                    else:
                        phase_name = "CHAMBER_SOAK"
                        phase_elapsed = elapsed - soak_started_at

                    rec = self._build_and_record_sample(
                        elapsed=elapsed,
                        phase=phase_name,
                        step_idx=0,
                        step_total=len(target_steps),
                        ch_temp=ch_t,
                        amb_temp=amb_t,
                        uut_temps=uut_t,
                        v=0.0,
                        i=0.0,
                        p=0.0,
                        r_ohm=None,
                        max_rate=None,
                        peak_tracker=peak_uut_temps,
                    )
                    self._emit("sample", {
                        "record": rec,
                        "phase_elapsed_s": phase_elapsed,
                        "r_initial": None,
                        "use_pm": use_pm,
                        "pm_v": None,
                        "pm_i": None,
                        "pm_w": None,
                    })

                    if soak_started_at is not None and (elapsed - soak_started_at) >= soak_duration_s:
                        self._log("SOAK", f"Chamber soak {soak_min:.0f} minit selesai.")
                        break

                    if not self._sleep_interruptible(sampling_s):
                        break

                if self._emergency_stop_event.is_set() or self.termination_status.startswith("ABORTED"):
                    pass
                else:
                    pass
            elif use_chamber:
                chamber_model = ch_cfg.get("model", "ESPEC SH-242")
                self.chamber.set_temperature(chamber_sp)
                self.chamber.start_chamber()
                self._log("CHAMBER", f"Chamber ({chamber_model}) ON pada {chamber_sp:.1f} °C (Soak Time = 0 min, teruskan).")

            # Abort/Emergency gate before Sense Pulse
            if self._emergency_stop_event.is_set():
                self.termination_status = "EMERGENCY STOP (TESTER)"
            elif not self.termination_status.startswith("ABORTED"):
                # -------------------------------------------------
                # STEP 3: Low-Power Sense Pulse (R_initial)
                # -------------------------------------------------
                self._set_status("SENSE PULSE", "blue")
                sp_v = float(tp.get("sense_pulse_v", 1.0))
                sp_s = float(tp.get("sense_pulse_s", 3.0))
                r_initial_ohm, v_sp, i_sp = self.psu.run_sense_pulse(
                    voltage_v=sp_v,
                    duration_s=sp_s,
                    sleep_fn=self._sleep_interruptible,
                )
                self._log(
                    "SENSE",
                    f"Low-Power Sense Pulse ({sp_v:.2f}V, {sp_s:.1f}s): "
                    f"V={v_sp:.3f}V, I={i_sp:.4f}A -> R_initial = {r_initial_ohm:.4f} Ω",
                )
                self._emit("r_initial", r_initial_ohm)

                # -------------------------------------------------
                # STEP 4: Main Power Injection (Single or Multi-Step)
                # -------------------------------------------------
                cv_ctrl = CVController(self.psu)
                cp_ctrl = CPController(self.psu, soft_start_ratio=0.90)

                power_inj_elapsed_s = get_elapsed()
                if len(target_steps) <= 1:
                    self._emit("power_started", power_inj_elapsed_s)

                for step_idx, target_val in enumerate(target_steps, start=1):
                    if self._emergency_stop_event.is_set() or self.termination_status.startswith("ABORTED"):
                        break

                    step_start_elapsed = get_elapsed()
                    unit = "W" if power_mode == "CP" else "V"
                    if len(target_steps) > 1:
                        marker_min = step_start_elapsed / 60.0
                        step_markers.append((marker_min, step_idx, target_val, unit))
                        self._emit(
                            "step_started",
                            {
                                "elapsed_min": marker_min,
                                "step_index": step_idx,
                                "target_val": target_val,
                                "unit": unit,
                            },
                        )
                    self._set_status(f"TESTING - STEP {step_idx}/{len(target_steps)}", "green")

                    # Read initial temps for this step
                    pre_step_temps = self.datalogger.read_channels(all_channels)
                    pre_uut = {ch: pre_step_temps.get(ch) for ch in uut_labels}
                    safety.reset_for_step(step_start_elapsed, r_initial_ohm, pre_uut)

                    if power_mode == "CP":
                        v_ideal, v_soft = cp_ctrl.start_step(target_val, r_initial_ohm)
                        self._log(
                            "POWER",
                            f"Step {step_idx}/{len(target_steps)} [CP {target_val:.2f}W]: "
                            f"V_start = {v_ideal:.3f}V (90% Soft-Start = {v_soft:.3f}V). Grace Period {safety.grace_period_s:.0f}s.",
                        )
                    else:
                        v_applied = cv_ctrl.start_step(target_val)
                        self._log(
                            "POWER",
                            f"Step {step_idx}/{len(target_steps)} [CV {target_val:.2f}V]: "
                            f"PSU ON pada {v_applied:.3f}V. Grace Period {safety.grace_period_s:.0f}s.",
                        )

                    # Per-step stability tracking
                    rate_history: Dict[str, Deque[Tuple[float, float]]] = {
                        ch: deque(maxlen=120) for ch in uut_labels
                    }
                    stable_since: Optional[float] = None
                    compliance_logged_this_step = False

                    while not self._emergency_stop_event.is_set():
                        elapsed = get_elapsed()
                        step_elapsed = elapsed - step_start_elapsed

                        ch_t = self.chamber.read_temperature() if use_chamber else None
                        temps = self.datalogger.read_channels(all_channels)
                        amb_t = temps.get(ambient_ch)
                        uut_t = {ch: temps.get(ch) for ch in uut_labels}
                        v_m, i_m, p_m = self._read_vip()
                        r_live = round(v_m / i_m, 4) if i_m > 1e-4 else None

                        # Mandatory Safety Check
                        events = safety.evaluate(
                            elapsed_s=elapsed,
                            ambient_temp_c=amb_t,
                            uut_temps_c=uut_t,
                            v_meas=v_m,
                            i_meas=i_m,
                            p_meas=p_m,
                            psu_on=True,
                        )

                        aborted = False
                        for evt in events:
                            if evt.severity == "ABORT":
                                self._handle_abort(evt, safety_events_log)
                                aborted = True
                                break
                            elif evt.severity == "WARNING":
                                safety_events_log.append(f"[{evt.code}] {evt.message}")
                                self._log("WARNING", evt.message, "WARNING")

                        if aborted:
                            break

                        # Control loop update (isolated CV vs CP)
                        if power_mode == "CP":
                            _, in_comp, comp_reason = cp_ctrl.update(v_m, i_m, p_m)
                        else:
                            _, in_comp, comp_reason = cv_ctrl.update(v_m, i_m, p_m)

                        note_str = ""
                        if in_comp:
                            note_str = f"PSU_COMPLIANCE: {comp_reason}"
                            if not compliance_logged_this_step:
                                warn_msg = f"[WARNING] PSU Compliance Reached ({comp_reason}) — Test continues (Option A)."
                                compliance_warnings.append(warn_msg)
                                self._log("COMPLIANCE", warn_msg, "WARNING")
                                compliance_logged_this_step = True

                        # Update temperature history & stability rate
                        max_abs_rate: Optional[float] = None
                        all_channels_stable = True

                        for ch, t_val in uut_t.items():
                            final_uut_temps[ch] = t_val
                            if t_val is None:
                                all_channels_stable = False
                                continue
                            rate_history[ch].append((elapsed, t_val))
                            rate = self._compute_rate_c_per_hr(rate_history[ch])
                            final_rates[ch] = rate
                            if rate is None:
                                all_channels_stable = False
                            else:
                                if max_abs_rate is None or abs(rate) > abs(max_abs_rate):
                                    max_abs_rate = rate
                                if abs(rate) > stab_rate_limit:
                                    all_channels_stable = False

                        rec = self._build_and_record_sample(
                            elapsed=elapsed,
                            phase=f"STEP_{step_idx}_{power_mode}_{target_val}{unit}",
                            step_idx=step_idx,
                            step_total=len(target_steps),
                            ch_temp=ch_t,
                            amb_temp=amb_t,
                            uut_temps=uut_t,
                            v=v_m,
                            i=i_m,
                            p=p_m,
                            r_ohm=r_live,
                            max_rate=max_abs_rate,
                            peak_tracker=peak_uut_temps,
                            notes=note_str,
                        )
                        self._emit("sample", {
                            "record": rec,
                            "phase_elapsed_s": step_elapsed,
                            "r_initial": r_initial_ohm,
                            "rates": dict(final_rates),
                            "use_pm": use_pm,
                            "pm_v": v_m if use_pm else None,
                            "pm_i": i_m if use_pm else None,
                            "pm_w": p_m if use_pm else None,
                        })

                        # Record hot R_final right before potential completion
                        if r_live is not None:
                            r_final_ohm = r_live

                        # Stability criterion: <= ±1.0 C/hr held continuously for 1 full hour
                        if all_channels_stable and max_abs_rate is not None:
                            if stable_since is None:
                                stable_since = elapsed
                                self._log(
                                    "STABILITY",
                                    f"All UUT temperature rates are <= ±{stab_rate_limit:.1f} °C/hour. "
                                    f"Starting the {stab_hold_s/60.0:.0f}-minute stability count.",
                                )
                            elif (elapsed - stable_since) >= stab_hold_s:
                                self._log(
                                    "STABILITY",
                                    f"Step {step_idx}/{len(target_steps)} is fully STABLE "
                                    f"(maintained <= ±{stab_rate_limit:.1f} °C/hour for {stab_hold_s/60.0:.0f} minutes).",
                                )
                                break
                        else:
                            stable_since = None

                        # Max Timeout check (3 hours per phase)
                        if step_elapsed >= max_timeout_s:
                            self._log(
                                "TIMEOUT",
                                f"Maximum timeout ({max_timeout_s/60.0:.0f} minutes) reached for Step {step_idx}.",
                                "WARNING",
                            )
                            if step_idx == len(target_steps):
                                self.termination_status = "COMPLETED (MAX TIMEOUT)"
                            break

                        if not self._sleep_interruptible(sampling_s):
                            break

                    if self._emergency_stop_event.is_set():
                        self.termination_status = "EMERGENCY STOP (TESTER)"
                        break

            # Compute final Delta R%
            if r_initial_ohm and r_final_ohm:
                delta_r_pct = round(((r_final_ohm - r_initial_ohm) / r_initial_ohm) * 100.0, 2)

        except Exception as exc:
            if isinstance(exc, ConnectionError):
                self.termination_status = f"ABORTED - COMM_ERROR ({exc})"
                safety_events_log.append(f"[COMM_ERROR] {exc}")
                self._log("COMM", f"Communication error: {exc}", "ERROR")
                self._set_status("ABORTED - COMM_ERROR", "red")
                play_alarm("abort")
                self._emit("alert", {"severity": "ABORT", "code": "COMM_ERROR", "message": str(exc)})
            else:
                self.termination_status = f"ABORTED - ERROR ({exc})"
                safety_events_log.append(f"[SYSTEM_ERROR] {exc}")
                self._log("ERROR", f"System error: {exc}", "ERROR")
                self._set_status("ERROR / ABORTED", "red")
                play_alarm("abort")
                self._emit("alert", {"severity": "ABORT", "code": "SYSTEM_ERROR", "message": str(exc)})
        finally:
            # Mandatory Safe Shutdown
            if self.psu is not None:
                self.psu.output_off()
                self._log("POWER", "PSU OUTP OFF completed safely.")

            if use_chamber and self.chamber is not None and self.chamber.connected:
                if self.termination_status.startswith("ABORTED") or self.termination_status.startswith("EMERGENCY"):
                    self.chamber.stop_chamber()
                    self._log("CHAMBER", "Chamber switched to safe mode (STANDBY).")
                else:
                    self.chamber.apply_post_test_action(post_action)
                    self._log("CHAMBER", f"Chamber post-test action completed: {post_action}")

            self.guard.disable_keep_awake()

            end_dt = datetime.datetime.now()
            total_dur = get_elapsed()

            summary = TestSummary(
                sample_id=sample_id,
                tester=tester_name,
                notes=notes_text,
                start_time=start_dt.strftime("%Y-%m-%d %H:%M:%S"),
                end_time=end_dt.strftime("%Y-%m-%d %H:%M:%S"),
                total_duration_s=total_dur,
                termination_status=self.termination_status,
                power_mode=power_mode,
                target_steps=target_steps,
                chamber_used=use_chamber,
                chamber_setpoint_c=chamber_sp,
                chamber_soak_min=soak_min,
                post_test_action=post_action,
                ambient_init_c=ambient_init_c,
                r_initial_ohm=r_initial_ohm,
                r_final_ohm=r_final_ohm,
                delta_r_pct=delta_r_pct,
                ambient_channel=ambient_ch,
                uut_labels=uut_labels,
                final_uut_temps_c=final_uut_temps,
                peak_uut_temps_c=peak_uut_temps,
                final_rates_c_per_hr=final_rates,
                compliance_warnings=compliance_warnings,
                safety_events=safety_events_log,
                power_injection_elapsed_s=power_inj_elapsed_s,
                step_markers=step_markers,
            )

            if self.exporter is not None:
                self.exporter.close_csv_stream()
                csv_p, png_p, txt_p = self.exporter.finalize_reports(summary)
                summary.csv_path = str(csv_p)
                summary.png_path = str(png_p)
                summary.txt_path = str(txt_p)
                self._log("REPORT", f"Reports generated: {Path(txt_p).name}, {Path(csv_p).name}, {Path(png_p).name}")

            self.last_summary = summary
            self._running = False

            if self.termination_status.startswith("COMPLETED"):
                self._set_status("COMPLETED", "green")
            elif self.termination_status.startswith("EMERGENCY"):
                self._set_status("EMERGENCY STOP (TESTER)", "red")
            elif self.termination_status.startswith("ABORTED"):
                self._set_status(self.termination_status[:34], "red")

            self._emit("finished", summary)

    def _handle_abort(self, evt: SafetyEvent, safety_events_log: List[str]) -> None:
        if self.psu is not None:
            self.psu.output_off()
        self.termination_status = f"ABORTED - {evt.code}"
        safety_events_log.append(f"[{evt.code}] {evt.message}")
        self._log("SAFETY", f"AUTO-ABORT: {evt.message}", "ERROR")
        self._set_status(f"ABORTED - {evt.code}", "red")
        play_alarm("abort")
        self._emit("alert", {"severity": "ABORT", "code": evt.code, "message": evt.message})

    def _build_and_record_sample(
        self,
        elapsed: float,
        phase: str,
        step_idx: int,
        step_total: int,
        ch_temp: Optional[float],
        amb_temp: Optional[float],
        uut_temps: Dict[str, Optional[float]],
        v: float,
        i: float,
        p: float,
        r_ohm: Optional[float],
        max_rate: Optional[float],
        peak_tracker: Dict[str, float],
        notes: str = "",
    ) -> SampleRecord:
        peak_val: Optional[float] = None
        peak_ch = ""
        for ch, t_val in uut_temps.items():
            if t_val is not None:
                if ch not in peak_tracker or t_val > peak_tracker[ch]:
                    peak_tracker[ch] = t_val
                if peak_val is None or t_val > peak_val:
                    peak_val = t_val
                    peak_ch = ch

        rec = SampleRecord(
            timestamp=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            elapsed_s=round(elapsed, 1),
            phase=phase,
            step_index=step_idx,
            step_total=step_total,
            chamber_temp_c=ch_temp,
            ambient_temp_c=amb_temp,
            uut_temps_c=uut_temps,
            voltage_v=v,
            current_a=i,
            power_w=p,
            resistance_ohm=r_ohm,
            peak_uut_c=peak_val,
            peak_uut_ch=peak_ch,
            max_rate_c_per_hr=max_rate,
            notes=notes,
        )
        if self.exporter is not None:
            self.exporter.append_sample(rec)
        self._sample_count += 1
        return rec
