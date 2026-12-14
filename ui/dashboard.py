import ctypes
import datetime
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Optional, Tuple, Union

from config.settings_manager import SettingsManager
from core.models import TestSummary
from core.test_engine import SurfaceTempTestEngine
from drivers.simulator import LabSimulator
from reporting.exporter import format_hms
from ui.monitoring_panel import MonitoringPanel
from ui.setup_panel import SetupPanel
from ui.widgets import SafeCombobox, ToolTip


APP_DEVELOPER = "Muhammad Asraf"
APP_VERSION = "1.0.0"
APP_DATE = "14 Dec 2026"


def resource_path(relative_path: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / relative_path


class SurfaceTempDashboardApp:
    """Main Desktop Application Window with Queue-based Worker Sync & Window Close Protection."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"Surface Temperature Test Automation v{APP_VERSION}")
        self.root.geometry("1280x800")
        self.root.minsize(1100, 700)
        if sys.platform == "win32":
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    f"SurfaceTempAutomation.v{APP_VERSION}"
                )
            except Exception:
                pass
            self.root.state("zoomed")
        try:
            icon_path = resource_path("asset/temperature.ico")
            if icon_path.exists():
                self.root.iconbitmap(str(icon_path))
        except Exception:
            pass

        self.settings_mgr = SettingsManager()
        self.settings = self.settings_mgr.data
        self.event_queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()

        self.engine = SurfaceTempTestEngine(
            settings=self.settings,
            report_dir=self.settings_mgr.get_report_dir(),
            on_event=self._enqueue_engine_event,
        )

        self._connected_signature: Optional[str] = None
        self._connecting: bool = False
        self.sim_mode_var = tk.BooleanVar(value=bool(self.settings.get("simulation_mode", False)))
        self.sim_speed_var = tk.StringVar(value="1x")
        self.sim_fault_var = tk.StringVar(value="Normal")
        self._active_sim_speed: float = 1.0
        self.total_timer_var = tk.StringVar(value="00:00:00")
        self.phase_timer_var = tk.StringVar(value="00:00:00")
        self.phase_label_var = tk.StringVar(value="CURRENT PHASE")
        self._test_start_mono: Optional[float] = None
        self._phase_start_mono: Optional[float] = None
        self._current_phase: Optional[str] = None

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_window)
        self._poll_events()

    def _build_ui(self) -> None:
        # ---- TOP HEADER BAR ----
        top_bar = tk.Frame(self.root, bg="#FFFFFF", highlightbackground="#CBD5E1", highlightthickness=1, padx=12, pady=8)
        top_bar.pack(fill="x", padx=8, pady=(8, 4))

        left_top = tk.Frame(top_bar, bg="#FFFFFF")
        left_top.pack(side="left")

        sub_row = tk.Frame(left_top, bg="#FFFFFF")
        sub_row.pack(anchor="w", pady=(4, 0))
        self.lbl_status = tk.Label(
            sub_row,
            text="STATUS: READY",
            bg="#475569",
            fg="white",
            font=("Segoe UI", 11, "bold"),
            padx=14,
            pady=7,
            width=28,
            anchor="center",
            relief="solid",
            borderwidth=1,
        )
        self.lbl_status.pack(side="left", padx=(0, 12))

        self.chk_sim = ttk.Checkbutton(
            sub_row, text="Simulation Mode", variable=self.sim_mode_var, command=self._on_sim_toggle
        )
        self.chk_sim.pack(side="left", padx=(0, 8))

        tk.Label(sub_row, text="Speed:", bg="#FFFFFF", fg="#334155", font=("Segoe UI", 8)).pack(side="left")
        self.cmb_sim_speed = SafeCombobox(
            sub_row, textvariable=self.sim_speed_var, values=("1x", "10x", "60x", "120x"), state="readonly", width=5
        )
        self.cmb_sim_speed.pack(side="left", padx=(3, 8))

        tk.Label(sub_row, text="Fault:", bg="#FFFFFF", fg="#334155", font=("Segoe UI", 8)).pack(side="left")
        self.cmb_sim_fault = SafeCombobox(
            sub_row,
            textvariable=self.sim_fault_var,
            values=tuple(LabSimulator.FAULT_SCENARIOS.keys()),
            state="readonly",
            width=20,
        )
        self.cmb_sim_fault.pack(side="left", padx=(3, 12))
        ToolTip(
            self.cmb_sim_fault,
            "Simulation fault scenario to inject after main power startup (ignored when Simulation Mode is OFF).",
        )

        # Digital Timers (Total Elapsed & Phase/Step Time)
        right_top = tk.Frame(top_bar, bg="#FFFFFF")
        right_top.pack(side="right")

        total_elapsed_box = self._make_timer_box(right_top, "TOTAL ELAPSED", self.total_timer_var, "#34D399")
        total_elapsed_box.pack(side="left", padx=6)
        ToolTip(
            total_elapsed_box,
            "Total cumulative duration since START TEST was pressed, including chamber ramp, "
            "soak, sense pulse, and all steps.",
        )
        self.phase_timer_box = self._make_timer_box(right_top, self.phase_label_var, self.phase_timer_var, "#38BDF8")
        ToolTip(
            self.phase_timer_box,
            "Elapsed time for the currently active stage only (resets for Chamber Soak, "
            "Sense Pulse, and each step).",
        )

        # ---- BOTTOM METADATA FOOTER ----
        footer = tk.Frame(self.root, bg="#F1F5F9", highlightbackground="#CBD5E1", highlightthickness=1, padx=10, pady=3)
        footer.pack(side="bottom", fill="x", padx=8, pady=(0, 6))
        tk.Label(
            footer,
            text=f"Developer: {APP_DEVELOPER}  |  Version: {APP_VERSION}  |  Date: {APP_DATE}",
            bg="#F1F5F9",
            fg="#475569",
            font=("Segoe UI", 8),
            anchor="e",
        ).pack(side="right")

        # ---- MAIN 2-COLUMN BODY ----
        main_pane = ttk.Frame(self.root)
        main_pane.pack(fill="both", expand=True, padx=8, pady=(0, 4))

        self.setup_panel = SetupPanel(
            main_pane,
            settings=self.settings,
            on_connect=self._handle_connect,
            on_start=self._handle_start,
            on_emergency_stop=self._handle_emergency_stop,
            on_settings_changed=self._save_settings,
        )
        self.setup_panel.pack(side="left", fill="y", padx=(0, 6))
        self.setup_panel.configure(width=410)
        self.setup_panel.pack_propagate(False)

        self.monitor_panel = MonitoringPanel(main_pane, on_open_folder=self._open_report_folder)
        self.monitor_panel.pack(side="left", fill="both", expand=True)

        self.monitor_panel.append_log(
            datetime.datetime.now().strftime("%H:%M:%S"),
            "INIT",
            "Application is ready.",
        )
        self._update_sim_speed_state()
        self._update_phase_timer_visibility()

    def _make_timer_box(self, parent: tk.Widget, label: Union[str, tk.StringVar], var: tk.StringVar, fg_color: str) -> tk.Frame:
        box = tk.Frame(parent, bg="#0F172A", padx=12, pady=4)
        lbl_kw = {"textvariable": label} if isinstance(label, tk.StringVar) else {"text": label}
        tk.Label(box, bg="#0F172A", fg="#94A3B8", font=("Segoe UI", 7, "bold"), **lbl_kw).pack()
        tk.Label(box, textvariable=var, bg="#0F172A", fg=fg_color, font=("Consolas", 16, "bold")).pack()
        return box

    def _get_selected_sim_speed(self) -> float:
        if not bool(self.sim_mode_var.get()):
            return 1.0
        try:
            return max(1.0, float(self.sim_speed_var.get().rstrip("x")))
        except ValueError:
            return 1.0

    def _update_sim_speed_state(self) -> None:
        enabled = bool(self.sim_mode_var.get()) and not self.engine.is_running and not self._connecting
        state = "readonly" if enabled else "disabled"
        self.cmb_sim_speed.configure(state=state)
        self.cmb_sim_fault.configure(state=state)

    def _on_sim_toggle(self) -> None:
        sim_enabled = bool(self.sim_mode_var.get())
        self.settings["simulation_mode"] = sim_enabled
        self.engine.settings = self.settings
        self.engine.sim_speed = self._get_selected_sim_speed()
        if not sim_enabled:
            self.sim_fault_var.set("Normal")
            self.engine.sim_fault_scenario = "Normal"
        self._save_settings()
        self._update_sim_speed_state()
        if not self.engine.is_running and not self._connecting:
            self.engine.disconnect_all()
            self._connected_signature = None
            self.lbl_status.configure(text="STATUS: READY", bg="#475569")
            self.setup_panel.update_connection_indicators(None)

    def _connection_signature(self) -> str:
        """Snapshot of settings that affect hardware connections."""
        s = self.settings
        return repr((
            bool(s.get("simulation_mode", True)),
            (s["chamber"].get("use_chamber"), s["chamber"].get("model"), s["chamber"].get("gpib_address")),
            (s["psu"].get("model"), s["psu"].get("gpib_address"), s["psu"].get("channel")),
            (s["datalogger"].get("model"), s["datalogger"].get("ip_address"), s["datalogger"].get("port")),
            (s["power_meter"].get("use_power_meter"), s["power_meter"].get("model"), s["power_meter"].get("gpib_address")),
            s["test_params"].get("comm_retry_count"),
        ))

    def _update_phase_timer_visibility(self) -> None:
        if not hasattr(self, "phase_timer_box"):
            return
        ch = self.settings["chamber"]
        tp = self.settings["test_params"]
        need_phase = (
            (bool(ch.get("use_chamber", False)) and float(ch.get("soak_time_min", 0.0)) > 0.0)
            or (bool(tp.get("multi_step_enabled", False)) and len(tp.get("steps", [])) > 1)
        )
        if need_phase:
            if not self.phase_timer_box.winfo_ismapped():
                self.phase_timer_box.pack(side="left", padx=6)
        else:
            self.phase_timer_box.pack_forget()

    def _log_ui_error(self, tag: str, message: str) -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        monitor = getattr(self, "monitor_panel", None)
        if monitor is not None:
            monitor.append_log(ts, tag, message, "ERROR")
        else:
            print(f"{ts} [ERROR] [{tag}] {message}", file=sys.stderr)

    def _save_settings(self) -> None:
        if not hasattr(self, "setup_panel") or self.setup_panel is None:
            return
        try:
            self.setup_panel.apply_to_settings()
            self.settings["simulation_mode"] = bool(self.sim_mode_var.get())
            self.settings_mgr.save()
            self._update_phase_timer_visibility()
        except Exception as exc:
            self._log_ui_error("SETTINGS", f"Failed to save settings: {exc}")

    def _enqueue_engine_event(self, event_type: str, payload: Any) -> None:
        self.event_queue.put((event_type, payload))

    def _poll_events(self) -> None:
        try:
            while True:
                evt, payload = self.event_queue.get_nowait()
                try:
                    self._dispatch_event(evt, payload)
                except Exception as exc:
                    traceback.print_exc()
                    self._log_ui_error("UI", f"Error handling event '{evt}': {exc}")
        except queue.Empty:
            pass
        finally:
            if self.engine.is_running and self._test_start_mono is not None:
                now = time.monotonic()
                speed = self._active_sim_speed
                self.total_timer_var.set(format_hms((now - self._test_start_mono) * speed))
                if self._phase_start_mono is not None:
                    self.phase_timer_var.set(format_hms((now - self._phase_start_mono) * speed))
            self.root.after(100, self._poll_events)

    def _restore_post_connect_ui(self) -> None:
        self._connecting = False
        self.setup_panel.set_connecting_state(False)
        if not self.engine.is_running:
            self.setup_panel.set_running_state(False)
            self.chk_sim.configure(state="normal")
            self._update_sim_speed_state()

    def _dispatch_event(self, evt: str, payload: Any) -> None:
        if evt == "log":
            self.monitor_panel.append_log(
                payload["timestamp"], payload["tag"], payload["message"], payload.get("level", "INFO")
            )
        elif evt == "status":
            color_map = {"green": "#2E7D32", "blue": "#1D4ED8", "orange": "#D97706", "red": "#C62828"}
            bg = color_map.get(payload.get("color", "green"), "#475569")
            status_txt = payload["text"]
            self.lbl_status.configure(text=f"STATUS: {status_txt}", bg=bg)
            up = status_txt.upper()
            if "SOAK" in up:
                self.phase_label_var.set("CHAMBER SOAK")
            elif "RAMP" in up:
                self.phase_label_var.set("CHAMBER RAMP")
            elif "SENSE" in up:
                self.phase_label_var.set("SENSE PULSE")
        elif evt == "init_ambient":
            self.monitor_panel.update_init_ambient(payload)
        elif evt == "r_initial":
            self.monitor_panel.update_r_initial(payload)
        elif evt == "power_started":
            self._phase_start_mono = time.monotonic()
            self.monitor_panel.mark_power_started(payload)
        elif evt == "step_started":
            self._phase_start_mono = time.monotonic()
            self.monitor_panel.mark_step_started(
                payload["elapsed_min"],
                payload["step_index"],
                payload["target_val"],
                payload["unit"],
            )
        elif evt == "sample":
            rec = payload["record"]
            phase_elapsed_s = float(payload.get("phase_elapsed_s", 0.0))
            now = time.monotonic()
            speed = self._active_sim_speed
            if self._test_start_mono is None:
                self._test_start_mono = now - (rec.elapsed_s / speed)
            if rec.phase != self._current_phase or self._phase_start_mono is None:
                self._current_phase = rec.phase
                self._phase_start_mono = now - (phase_elapsed_s / speed)
                if rec.phase.startswith("STEP_") and rec.step_total:
                    self.phase_label_var.set(f"STEP {rec.step_index}/{rec.step_total}")
                elif "SOAK" in rec.phase:
                    self.phase_label_var.set("CHAMBER SOAK")
                elif "RAMP" in rec.phase:
                    self.phase_label_var.set("CHAMBER RAMP")
                elif "SENSE" in rec.phase:
                    self.phase_label_var.set("SENSE PULSE")
            self.total_timer_var.set(format_hms((now - self._test_start_mono) * speed))
            self.phase_timer_var.set(format_hms((now - self._phase_start_mono) * speed))
            self.monitor_panel.update_sample(
                rec,
                payload.get("r_initial"),
                use_pm=payload.get("use_pm"),
                pm_v=payload.get("pm_v"),
                pm_i=payload.get("pm_i"),
                pm_w=payload.get("pm_w"),
            )
        elif evt == "alert":
            pass
        elif evt == "device_status":
            self.setup_panel.update_connection_indicators(payload)
        elif evt == "connect_done":
            try:
                device_status = payload.get("device_status", {})
                errors = payload.get("errors", {})
                self.setup_panel.update_connection_indicators(device_status)
                psu_entry = device_status.get("psu", {})
                if psu_entry.get("ok"):
                    if "E3633" in str(psu_entry.get("detail", "")).upper():
                        self.setup_panel.psu_model_var.set("Keysight E3633A")
                    self.setup_panel._sync_psu_output_state()

                for key, entry in device_status.items():
                    label = entry.get("label", key)
                    if entry.get("ok"):
                        self.monitor_panel.append_log("CONNECT", label.upper(), entry.get("detail", "Connected"), "INFO")
                    else:
                        self.monitor_panel.append_log("CONNECT", label.upper(), entry.get("error", "Connection failed"), "ERROR")

                if "auto_sense" in payload:
                    a = payload["auto_sense"]
                    self.monitor_panel.append_log(
                        "CONNECT", "AUTO-SENSE", f"Amb={a['ambient']}, UUT={list(a['uuts'].keys())}", "INFO"
                    )
                elif payload.get("manual_channels"):
                    self.monitor_panel.append_log(
                        "CONNECT", "CHANNELS",
                        "Manual channel configuration retained (Auto-Sense OFF)",
                        "INFO",
                    )

                for warning in payload.get("warnings", []):
                    self.monitor_panel.append_log("CONNECT", "CHANNEL", warning, "WARNING")

                if errors:
                    self._connected_signature = None
                    self.lbl_status.configure(text="STATUS: CONNECTION ERROR", bg="#C62828")
                    err_lines = [
                        f"- {device_status.get(k, {}).get('label', k)}: {msg}"
                        for k, msg in errors.items()
                    ]
                    self._restore_post_connect_ui()
                    messagebox.showerror("Connection Error", "Failed to connect:\n\n" + "\n".join(err_lines))
                else:
                    self.setup_panel.refresh_channel_summary()
                    self._save_settings()
                    dl = self.settings["datalogger"]
                    ch = self.settings["chamber"]
                    self.monitor_panel.reset_for_new_test(
                        ambient_ch=dl["ambient_channel"],
                        uut_labels=dl["uut_channels"],
                        use_chamber=bool(ch["use_chamber"]),
                        chamber_sp=float(ch["setpoint_c"]),
                        use_pm=bool(self.settings["power_meter"].get("use_power_meter", False)),
                    )
                    self.lbl_status.configure(text="STATUS: CONNECTED & VERIFIED", bg="#2E7D32")
                    enabled_instruments = ["psu", "datalogger"]
                    if bool(self.settings["chamber"].get("use_chamber", False)):
                        enabled_instruments.append("chamber")
                    if bool(self.settings["power_meter"].get("use_power_meter", False)):
                        enabled_instruments.append("power_meter")

                    all_enabled_connected = (
                        not payload.get("warnings")
                        and all(
                            key in device_status and bool(device_status[key].get("ok"))
                            for key in enabled_instruments
                        )
                    )
                    self._restore_post_connect_ui()
                    if all_enabled_connected:
                        labels = {
                            "psu": "PSU",
                            "datalogger": "Datalogger",
                            "chamber": "Chamber",
                            "power_meter": "Power Meter",
                        }
                        connected_list = "\n".join(
                            f"- {labels[key]}" for key in enabled_instruments
                        )
                        mode_text = "\n\n(Simulation Mode)" if bool(self.settings.get("simulation_mode", True)) else ""
                        messagebox.showinfo(
                            "Connection Successful",
                            "Connection Successful!\n\n"
                            "All enabled instruments are connected and ready.\n"
                            f"{connected_list}"
                            f"{mode_text}",
                        )
            except Exception as exc:
                traceback.print_exc()
                self.monitor_panel.append_log("CONNECT", "ERROR", f"Post-connect UI error: {exc}", "ERROR")
            finally:
                self._restore_post_connect_ui()
        elif evt == "connect_err":
            try:
                self._connected_signature = None
                self.setup_panel.update_connection_indicators({})
                self.lbl_status.configure(text="STATUS: CONNECTION ERROR", bg="#C62828")
                self.monitor_panel.append_log("CONNECT", "ERROR", payload, "ERROR")
                self._restore_post_connect_ui()
                messagebox.showerror("Connection Error", payload)
            except Exception as exc:
                traceback.print_exc()
                self.monitor_panel.append_log("CONNECT", "ERROR", f"Post-connect UI error: {exc}", "ERROR")
            finally:
                self._restore_post_connect_ui()
        elif evt == "finished":
            summary: TestSummary = payload
            self.total_timer_var.set(format_hms(summary.total_duration_s))
            self._test_start_mono = None
            self._phase_start_mono = None
            self._current_phase = None
            self._active_sim_speed = 1.0
            self.phase_label_var.set("CURRENT PHASE")
            self._connecting = False
            self.setup_panel.set_connecting_state(False)
            self.setup_panel.set_running_state(False)
            self.chk_sim.configure(state="normal")
            self._update_sim_speed_state()
            if summary.txt_path and Path(summary.txt_path).exists():
                self.monitor_panel.set_report_preview(Path(summary.txt_path).read_text(encoding="utf-8"))
            report_folder = (
                str(Path(summary.txt_path).parent)
                if summary.txt_path
                else str(self.settings_mgr.get_report_dir())
            )
            duration_str = format_hms(summary.total_duration_s)
            if summary.termination_status.startswith("COMPLETED"):
                messagebox.showinfo(
                    "Test Complete",
                    f"Sample ID: {summary.sample_id}\n"
                    f"Duration: {duration_str}\n"
                    f"Reports saved to:\n{report_folder}",
                )
            else:
                reason = summary.termination_status
                if summary.safety_events:
                    reason = f"{reason}\n\nDetail: {summary.safety_events[-1]}"
                messagebox.showwarning(
                    "Test Aborted",
                    f"Reason: {reason}\n\n"
                    "PSU output has been turned OFF.\n"
                    f"Partial evidence reports (.csv, .png, .txt) saved to:\n{report_folder}",
                )

    def _handle_connect(self) -> None:
        if self._connecting or self.engine.is_running:
            return
        try:
            self.settings["simulation_mode"] = bool(self.sim_mode_var.get())
            self.setup_panel.apply_to_settings()
            sim_mode = bool(self.sim_mode_var.get())
            self.settings["simulation_mode"] = sim_mode
            self.engine.settings = self.settings
            self.engine.sim_speed = self._get_selected_sim_speed()
            self.settings["datalogger"]["auto_sense_channels"] = bool(self.setup_panel.dl_autosense_var.get())
            self.settings_mgr.save()
        except ValueError as exc:
            messagebox.showerror("Invalid Settings", f"Please check the numeric setting values: {exc}")
            return

        self._connecting = True
        self.setup_panel.set_connecting_state(True)
        self.chk_sim.configure(state="disabled")
        self.cmb_sim_speed.configure(state="disabled")
        self.cmb_sim_fault.configure(state="disabled")
        self.setup_panel.update_connection_indicators(None)
        self._connected_signature = self._connection_signature()

        def _worker():
            try:
                info = self.engine.connect_and_verify(raise_on_error=False, simulation_mode=sim_mode)
                self._enqueue_engine_event("connect_done", info)
            except Exception as exc:
                self._enqueue_engine_event("connect_err", str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_start(self) -> None:
        if self._connecting:
            messagebox.showwarning("Connecting", "Please wait for the connection to finish.")
            return
        try:
            self.settings["simulation_mode"] = bool(self.sim_mode_var.get())
            self.setup_panel.apply_to_settings()
            sim_mode = bool(self.sim_mode_var.get())
            self.settings["simulation_mode"] = sim_mode
            self.engine.settings = self.settings
            self._active_sim_speed = self._get_selected_sim_speed()
            self.engine.sim_speed = self._active_sim_speed
            self.engine.sim_fault_scenario = self.sim_fault_var.get() if sim_mode else "Normal"
            self.settings_mgr.save()
        except ValueError as exc:
            self._log_ui_error("SETTINGS", f"Invalid numeric setting: {exc}")
            messagebox.showerror("Invalid Settings", f"Please check the numeric setting values: {exc}")
            return

        ch = self.settings["chamber"]

        if str(self.setup_panel.btn_connect.cget("state")) == "disabled" and not self.engine.is_running:
            messagebox.showwarning("Connecting", "Please wait for the connection to finish.")
            return
        if self._connected_signature != self._connection_signature():
            # Settings changed since last connect: force a fresh reconnect on START
            self.engine.disconnect_all()

        while True:
            try:
                self.event_queue.get_nowait()
            except queue.Empty:
                break

        if sim_mode:
            self.engine.sim.reset()

        dl = self.settings["datalogger"]
        self.monitor_panel.reset_for_new_test(
            ambient_ch=dl["ambient_channel"],
            uut_labels=dl["uut_channels"],
            use_chamber=bool(ch["use_chamber"]),
            chamber_sp=float(ch["setpoint_c"]),
            use_pm=bool(self.settings["power_meter"].get("use_power_meter", False)),
        )
        self.total_timer_var.set("00:00:00")
        self.phase_timer_var.set("00:00:00")
        self.phase_label_var.set("CURRENT PHASE")
        self._update_phase_timer_visibility()
        self.setup_panel.set_running_state(True)
        self.chk_sim.configure(state="disabled")
        self.cmb_sim_speed.configure(state="disabled")
        self.cmb_sim_fault.configure(state="disabled")
        now = time.monotonic()
        self._test_start_mono = now
        self._phase_start_mono = now
        self._current_phase = None
        self.engine.start()

    def _handle_emergency_stop(self) -> None:
        self.engine.emergency_stop()

    def _open_report_folder(self) -> None:
        folder = self.settings_mgr.get_report_dir()
        folder.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(str(folder))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception as exc:
            self._log_ui_error("UI", f"Failed to open report folder: {exc}")
            messagebox.showinfo("Report Folder", f"Report location:\n{folder}\n({exc})")

    def _on_close_window(self) -> None:
        """Window Close Protection (v3.26+): blocks accidental close while test is active."""
        if self.engine.is_running:
            confirm = messagebox.askyesno(
                "Test in Progress!",
                "A test is active and the PSU may be ON!\n\n"
                "Are you sure you want to send EMERGENCY STOP (OUTP OFF) and close the program?",
                icon="warning",
            )
            if not confirm:
                return
            self.engine.emergency_stop()

        self._save_settings()
        self.engine.guard.trigger_emergency_shutdowns()
        self.root.destroy()
