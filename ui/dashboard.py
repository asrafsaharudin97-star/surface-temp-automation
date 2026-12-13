import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Tuple

from config.settings_manager import SettingsManager
from core.models import TestSummary
from core.test_engine import SurfaceTempTestEngine
from reporting.exporter import format_hms
from ui.monitoring_panel import MonitoringPanel
from ui.setup_panel import SetupPanel


class SurfaceTempDashboardApp:
    """Main Desktop Application Window (v3.29) with Queue-based Worker Sync & Window Close Protection."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Surface Temperature Test Automation v3.29")
        self.root.geometry("1280x800")
        self.root.minsize(1100, 700)

        self.settings_mgr = SettingsManager()
        self.settings = self.settings_mgr.data
        self.event_queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()

        self.engine = SurfaceTempTestEngine(
            settings=self.settings,
            report_dir=self.settings_mgr.get_report_dir(),
            on_event=self._enqueue_engine_event,
        )

        self.sim_mode_var = tk.BooleanVar(value=bool(self.settings.get("simulation_mode", True)))
        self.total_timer_var = tk.StringVar(value="00:00:00")
        self.phase_timer_var = tk.StringVar(value="00:00:00")

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_window)
        self._poll_events()

    def _build_ui(self) -> None:
        # ---- TOP HEADER BAR ----
        top_bar = tk.Frame(self.root, bg="#FFFFFF", highlightbackground="#CBD5E1", highlightthickness=1, padx=12, pady=8)
        top_bar.pack(fill="x", padx=8, pady=(8, 4))

        left_top = tk.Frame(top_bar, bg="#FFFFFF")
        left_top.pack(side="left")

        tk.Label(
            left_top,
            text="SURFACE TEMPERATURE TEST AUTOMATION - v3.29",
            bg="#FFFFFF",
            fg="#0F172A",
            font=("Segoe UI", 13, "bold"),
        ).pack(anchor="w")

        sub_row = tk.Frame(left_top, bg="#FFFFFF")
        sub_row.pack(anchor="w", pady=(4, 0))
        self.chk_sim = ttk.Checkbutton(
            sub_row, text="Simulation Mode", variable=self.sim_mode_var, command=self._on_sim_toggle
        )
        self.chk_sim.pack(side="left", padx=(0, 12))

        self.lbl_status = tk.Label(
            sub_row,
            text=" STATUS: READY ",
            bg="#475569",
            fg="white",
            font=("Segoe UI", 9, "bold"),
            padx=8,
            pady=2,
        )
        self.lbl_status.pack(side="left")

        # Digital Timers (Total Elapsed & Phase/Step Time)
        right_top = tk.Frame(top_bar, bg="#FFFFFF")
        right_top.pack(side="right")

        self._make_timer_box(right_top, "TOTAL ELAPSED", self.total_timer_var, "#34D399").pack(side="left", padx=6)
        self._make_timer_box(right_top, "PHASE / STEP TIME", self.phase_timer_var, "#38BDF8").pack(side="left", padx=6)

        # ---- MAIN 2-COLUMN BODY ----
        main_pane = ttk.Frame(self.root)
        main_pane.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.setup_panel = SetupPanel(
            main_pane,
            settings=self.settings,
            on_connect=self._handle_connect,
            on_start=self._handle_start,
            on_pause_resume=self._handle_pause_resume,
            on_emergency_stop=self._handle_emergency_stop,
            on_settings_changed=self._save_settings,
        )
        self.setup_panel.pack(side="left", fill="y", padx=(0, 6))
        self.setup_panel.configure(width=410)
        self.setup_panel.pack_propagate(False)

        self.monitor_panel = MonitoringPanel(main_pane, on_open_folder=self._open_report_folder)
        self.monitor_panel.pack(side="left", fill="both", expand=True)

        self.monitor_panel.append_log("SYSTEM", "INIT", "Surface Temperature Test Automation v3.29 application is ready.")

    def _make_timer_box(self, parent: tk.Widget, label: str, var: tk.StringVar, fg_color: str) -> tk.Frame:
        box = tk.Frame(parent, bg="#0F172A", padx=12, pady=4)
        tk.Label(box, text=label, bg="#0F172A", fg="#94A3B8", font=("Segoe UI", 7, "bold")).pack()
        tk.Label(box, textvariable=var, bg="#0F172A", fg=fg_color, font=("Consolas", 16, "bold")).pack()
        return box

    def _on_sim_toggle(self) -> None:
        self.settings["simulation_mode"] = bool(self.sim_mode_var.get())
        self._save_settings()

    def _save_settings(self) -> None:
        try:
            self.setup_panel.apply_to_settings()
            self.settings["simulation_mode"] = bool(self.sim_mode_var.get())
            self.settings_mgr.save()
        except Exception:
            pass

    def _enqueue_engine_event(self, event_type: str, payload: Any) -> None:
        self.event_queue.put((event_type, payload))

    def _poll_events(self) -> None:
        try:
            while True:
                evt, payload = self.event_queue.get_nowait()
                self._dispatch_event(evt, payload)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_events)

    def _dispatch_event(self, evt: str, payload: Any) -> None:
        if evt == "log":
            self.monitor_panel.append_log(
                payload["timestamp"], payload["tag"], payload["message"], payload.get("level", "INFO")
            )
        elif evt == "status":
            color_map = {"green": "#2E7D32", "blue": "#1D4ED8", "orange": "#D97706", "red": "#C62828"}
            bg = color_map.get(payload.get("color", "green"), "#475569")
            self.lbl_status.configure(text=f" STATUS: {payload['text']} ", bg=bg)
        elif evt == "init_ambient":
            self.monitor_panel.update_init_ambient(payload)
        elif evt == "r_initial":
            self.monitor_panel.update_r_initial(payload)
        elif evt == "power_started":
            self.monitor_panel.mark_power_started(payload)
        elif evt == "sample":
            rec = payload["record"]
            self.total_timer_var.set(format_hms(rec.elapsed_s))
            self.phase_timer_var.set(format_hms(payload.get("phase_elapsed_s", 0.0)))
            self.monitor_panel.update_sample(rec, payload.get("r_initial"))
        elif evt == "alert":
            if payload["severity"] == "ABORT":
                messagebox.showerror(f"AUTO-ABORT ({payload['code']})", payload["message"])
            elif payload["severity"] == "PAUSE":
                messagebox.showwarning(f"AUTO-PAUSE ({payload['code']})", payload["message"])
        elif evt == "connect_done":
            self.setup_panel.refresh_channel_summary()
            self._save_settings()
            self.monitor_panel.append_log("CONNECT", "OK", payload)
            self.lbl_status.configure(text=" STATUS: CONNECTED & VERIFIED ", bg="#2E7D32")
        elif evt == "connect_err":
            self.monitor_panel.append_log("CONNECT", "ERROR", payload, "ERROR")
            messagebox.showerror("Connection Error", payload)
        elif evt == "finished":
            summary: TestSummary = payload
            self.setup_panel.set_running_state(False)
            self.chk_sim.configure(state="normal")
            if summary.txt_path and Path(summary.txt_path).exists():
                self.monitor_panel.set_report_preview(Path(summary.txt_path).read_text(encoding="utf-8"))

    def _handle_connect(self) -> None:
        try:
            self.setup_panel.apply_to_settings()
            self.settings["simulation_mode"] = bool(self.sim_mode_var.get())
            self.settings_mgr.save()
        except ValueError as exc:
            messagebox.showerror("Invalid Settings", f"Please check the numeric setting values: {exc}")
            return

        def _worker():
            try:
                info = self.engine.connect_and_verify()
                msg_parts = [f"{k}={v}" for k, v in info.items() if k != "auto_sense"]
                if "auto_sense" in info:
                    a = info["auto_sense"]
                    msg_parts.append(f"Auto-Sense: Amb={a['ambient']}, UUT={list(a['uuts'].keys())}")
                self._enqueue_engine_event("connect_done", " | ".join(msg_parts))
            except Exception as exc:
                self._enqueue_engine_event("connect_err", str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_start(self) -> None:
        try:
            self.setup_panel.apply_to_settings()
            self.settings["simulation_mode"] = bool(self.sim_mode_var.get())
            self.settings_mgr.save()
        except ValueError as exc:
            messagebox.showerror("Invalid Settings", f"Please check the numeric setting values: {exc}")
            return

        dl = self.settings["datalogger"]
        ch = self.settings["chamber"]
        self.monitor_panel.reset_for_new_test(
            ambient_ch=dl["ambient_channel"],
            uut_labels=dl["uut_channels"],
            use_chamber=bool(ch["use_chamber"]),
            chamber_sp=float(ch["setpoint_c"]),
        )
        self.total_timer_var.set("00:00:00")
        self.phase_timer_var.set("00:00:00")
        self.setup_panel.set_running_state(True)
        self.chk_sim.configure(state="disabled")
        self.engine.start()

    def _handle_pause_resume(self) -> None:
        self.engine.toggle_pause()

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
