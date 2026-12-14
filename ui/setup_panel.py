import tkinter as tk
from tkinter import ttk
import socket
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple

from config.settings_manager import SUPPORTED_CHAMBER_MODELS, sanitize_channel_settings, validate_settings
from drivers.datalogger_lan import YokogawaDataloggerLAN
from drivers.power_meter import YokogawaPowerMeter
from drivers.psu_driver import KeysightPSU
from ui.channel_dialog import ChannelConfigDialog
from ui.widgets import SafeCombobox, ToolTip


class SetupPanel(ttk.Frame):
    """
    Left Setup & Control Panel (v3.29):
    - Metadata (Sample ID, Tester, Notes)
    - 1. Equipment Setup (with Connect button inside Equipment area)
    - 2. Power Mode & Step Sequence (CP/CV + optional Multi-Step)
    - 3. Safety & Limits (ONLY adjustable limits; Burn & TC Detached hidden/mandatory)
    - 2 Main Control Buttons: START TEST, EMERGENCY STOP
    """

    def __init__(
        self,
        parent: tk.Widget,
        settings: Dict[str, Any],
        on_connect: Callable[[], None],
        on_start: Callable[[], None],
        on_emergency_stop: Callable[[], None],
        on_settings_changed: Callable[[], None],
    ):
        super().__init__(parent)
        self.settings = settings
        self.on_connect = on_connect
        self.on_start = on_start
        self.on_emergency_stop = on_emergency_stop
        self.on_settings_changed = on_settings_changed

        self._initializing = True
        self._lockable_widgets: List[tk.Widget] = []
        self._init_vars()
        self._build_ui()
        self._update_chamber_state()
        self._update_pm_state()
        self._update_power_mode_ui()
        self._start_address_discovery()
        self._sync_psu_output_state()
        self._initializing = False

    def _notify_settings_changed(self) -> None:
        if not getattr(self, "_initializing", False):
            self.on_settings_changed()

    def _init_vars(self) -> None:
        meta = self.settings["metadata"]
        ch = self.settings["chamber"]
        psu = self.settings["psu"]
        dl = self.settings["datalogger"]
        pm = self.settings["power_meter"]
        tp = self.settings["test_params"]

        self.sample_id_var = tk.StringVar(value=meta.get("sample_id", ""))
        self.tester_var = tk.StringVar(value=meta.get("tester", ""))
        self.notes_var = tk.StringVar(value=meta.get("notes", ""))

        self.use_chamber_var = tk.BooleanVar(value=ch.get("use_chamber", True))
        self.chamber_model_var = tk.StringVar(value=ch.get("model", "ESPEC SH-242"))
        self.chamber_gpib_var = tk.StringVar(value=ch.get("gpib_address", "GPIB0::1::INSTR"))
        self.chamber_sp_var = tk.StringVar(value=str(ch.get("setpoint_c", 40.0)))
        self.chamber_soak_var = tk.StringVar(value=str(ch.get("soak_time_min", 60)))
        self.chamber_post_var = tk.StringVar(value=ch.get("post_test_action", "OFF"))

        self.psu_model_var = tk.StringVar(value=psu.get("model", "Keysight E3633A"))
        self.psu_gpib_var = tk.StringVar(value=psu.get("gpib_address", "GPIB0::5::INSTR"))
        self.psu_ch_var = tk.StringVar(value=psu.get("channel", "OUT1"))

        self.dl_model_var = tk.StringVar(value=dl.get("model", "Yokogawa GP10"))
        self.dl_ip_var = tk.StringVar(value=dl.get("ip_address", "192.168.0.10"))
        self.dl_port_var = tk.StringVar(value=str(dl.get("port", 34318)))
        self.dl_autosense_var = tk.BooleanVar(value=dl.get("auto_sense_channels", True))

        self.use_pm_var = tk.BooleanVar(value=pm.get("use_power_meter", False))
        self.pm_model_var = tk.StringVar(value=pm.get("model", "Yokogawa WT310E"))
        self.pm_gpib_var = tk.StringVar(value=pm.get("gpib_address", "GPIB0::3::INSTR"))

        self.power_mode_var = tk.StringVar(value=tp.get("power_mode", "CP"))
        self.target_val_var = tk.StringVar(
            value=str(tp["target_power_w"] if tp.get("power_mode", "CP") == "CP" else tp["target_voltage_v"])
        )
        self.multi_step_var = tk.BooleanVar(value=tp.get("multi_step_enabled", False))
        self.steps_str_var = tk.StringVar(value=", ".join(str(x) for x in tp.get("steps", [5.0, 10.0, 12.5])))

        self.ovp_var = tk.StringVar(value=str(psu.get("ovp_v", 25.0)))
        self.ocp_var = tk.StringVar(value=str(psu.get("ocp_a", 2.0)))
        self.max_temp_var = tk.StringVar(value=str(tp.get("max_temp_cutoff_c", 130.0)))
        self.sense_v_var = tk.StringVar(value=str(tp.get("sense_pulse_v", 1.0)))
        self.sense_s_var = tk.StringVar(value=str(tp.get("sense_pulse_s", 3.0)))
        self.grace_s_var = tk.StringVar(value=str(tp.get("grace_period_s", 5.0)))

        self.channel_summary_var = tk.StringVar(value=self._format_channel_summary())

    def _register(self, widget: tk.Widget) -> tk.Widget:
        if not isinstance(widget, tk.Misc):
            raise TypeError(f"_register expected Tk widget, got {type(widget).__name__}")
        self._lockable_widgets.append(widget)
        return widget

    def _build_ui(self) -> None:
        header = tk.Label(
            self,
            text="SETUP & CONFIGURATION",
            bg="#1B365D",
            fg="white",
            font=("Segoe UI", 10, "bold"),
            anchor="w",
            padx=10,
            pady=6,
        )
        header.pack(fill="x")

        # Scrollable middle container for setup sections
        body_wrap = ttk.Frame(self)
        body_wrap.pack(fill="both", expand=True)

        canvas = tk.Canvas(body_wrap, highlightthickness=0, bg="#F8FAFC")
        self.scroll_frame = ttk.Frame(canvas, padding=(8, 6))
        self.scroll_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas_win = canvas.create_window((0, 0), window=self.scroll_frame, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(canvas_win, width=e.width))

        canvas.pack(side="left", fill="both", expand=True)
        canvas.bind("<MouseWheel>", lambda e: canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"))
        canvas.bind("<Button-4>", lambda e: canvas.yview_scroll(-1, "units"))
        canvas.bind("<Button-5>", lambda e: canvas.yview_scroll(1, "units"))

        # ---- TEST METADATA ----
        meta_lf = ttk.LabelFrame(self.scroll_frame, text="TEST METADATA", padding=6)
        meta_lf.pack(fill="x", pady=(0, 6))

        ttk.Label(meta_lf, text="Sample ID:").grid(row=0, column=0, sticky="w", pady=2)
        self._register(ttk.Entry(meta_lf, textvariable=self.sample_id_var, width=16)).grid(
            row=0, column=1, sticky="ew", padx=4, pady=2
        )
        ttk.Label(meta_lf, text="Tester:").grid(row=0, column=2, sticky="w", padx=(6, 0), pady=2)
        self._register(ttk.Entry(meta_lf, textvariable=self.tester_var, width=14)).grid(
            row=0, column=3, sticky="ew", padx=4, pady=2
        )
        ttk.Label(meta_lf, text="Notes:").grid(row=1, column=0, sticky="w", pady=2)
        self._register(ttk.Entry(meta_lf, textvariable=self.notes_var)).grid(
            row=1, column=1, columnspan=3, sticky="ew", padx=4, pady=2
        )
        meta_lf.columnconfigure(1, weight=1)
        meta_lf.columnconfigure(3, weight=1)

        # ---- 1. EQUIPMENT SETUP ----
        eq_lf = ttk.LabelFrame(self.scroll_frame, text="1. EQUIPMENT SETUP", padding=6)
        eq_lf.pack(fill="x", pady=(0, 6))

        # Chamber row
        r_ch1 = ttk.Frame(eq_lf)
        r_ch1.pack(fill="x", pady=2)
        self.chk_chamber = self._register(
            ttk.Checkbutton(
                r_ch1,
                text="Chamber:",
                variable=self.use_chamber_var,
                command=self._update_chamber_state,
            )
        )
        self.chk_chamber.pack(side="left")
        self.cb_ch_model = self._register(
            SafeCombobox(r_ch1, textvariable=self.chamber_model_var, values=SUPPORTED_CHAMBER_MODELS, width=15)
        )
        self.cb_ch_model.pack(side="left", padx=3)
        ToolTip(
            self.cb_ch_model,
            "Select the environmental chamber model (ESPEC SH-242 or ESPEC PDL-3J).",
        )
        self.ent_ch_gpib = self._register(
            ttk.Combobox(r_ch1, textvariable=self.chamber_gpib_var, width=18, state="normal")
        )
        self.ent_ch_gpib.pack(side="left", padx=2)

        r_ch2 = ttk.Frame(eq_lf)
        r_ch2.pack(fill="x", pady=2)
        setpoint_label = ttk.Label(r_ch2, text="Setpoint (°C):")
        setpoint_label.grid(row=0, column=0, sticky="w")
        self.ent_ch_sp = self._register(ttk.Entry(r_ch2, textvariable=self.chamber_sp_var, width=6))
        self.ent_ch_sp.grid(row=0, column=1, sticky="w", padx=(3, 8))
        soak_label = ttk.Label(r_ch2, text="Soak (min):")
        soak_label.grid(row=0, column=2, sticky="w")
        self.ent_ch_soak = self._register(ttk.Entry(r_ch2, textvariable=self.chamber_soak_var, width=6))
        self.ent_ch_soak.grid(row=0, column=3, sticky="w", padx=(3, 8))
        post_label = ttk.Label(r_ch2, text="Post:")
        post_label.grid(row=0, column=4, sticky="w")
        self.cb_ch_post = self._register(
            SafeCombobox(r_ch2, textvariable=self.chamber_post_var, values=("OFF", "HOLD", "ROOM_TEMP"), width=10)
        )
        self.cb_ch_post.grid(row=0, column=5, sticky="ew", padx=3)
        setpoint_text = "Target chamber temperature (°C) to reach and maintain before starting the test (soak begins within ±2.0 °C)."
        soak_text = "Duration (minutes) to hold the UUT at the chamber setpoint for thermal stabilization before applying the Sense Pulse."
        post_text = "Chamber action after test completion or abort: OFF (turn off), HOLD (maintain setpoint), or ROOM_TEMP (cool to 25 °C)."
        ToolTip(setpoint_label, setpoint_text)
        ToolTip(self.ent_ch_sp, setpoint_text)
        ToolTip(soak_label, soak_text)
        ToolTip(self.ent_ch_soak, soak_text)
        ToolTip(post_label, post_text)
        ToolTip(self.cb_ch_post, post_text)
        r_ch2.columnconfigure(1, weight=1)
        r_ch2.columnconfigure(3, weight=1)
        r_ch2.columnconfigure(5, weight=1)

        # PSU row
        r_psu = ttk.Frame(eq_lf)
        r_psu.pack(fill="x", pady=2)
        ttk.Label(r_psu, text="PSU:").pack(side="left")
        self.cb_psu_model = self._register(
            SafeCombobox(r_psu, textvariable=self.psu_model_var, values=KeysightPSU.SUPPORTED_MODELS, width=16)
        )
        self.cb_psu_model.pack(side="left", padx=3)
        self.cb_psu_model.bind("<<ComboboxSelected>>", lambda _e: self._sync_psu_output_state())
        self.ent_psu_gpib = self._register(
            ttk.Combobox(r_psu, textvariable=self.psu_gpib_var, width=18, state="normal")
        )
        self.ent_psu_gpib.pack(side="left", padx=3)
        self.cb_psu_ch = self._register(
            SafeCombobox(r_psu, textvariable=self.psu_ch_var, values=("OUT1", "OUT2"), width=6)
        )
        self.cb_psu_ch.pack(side="left", padx=2)
        ToolTip(
            self.cb_psu_ch,
            "Select PSU output channel (OUT2 is locked to OUT1 on single-output PSUs like E3633A).",
        )

        # Datalogger row
        r_dl = ttk.Frame(eq_lf)
        r_dl.pack(fill="x", pady=2)
        ttk.Label(r_dl, text="Datalogger:").pack(side="left")
        self._register(
            SafeCombobox(r_dl, textvariable=self.dl_model_var, values=YokogawaDataloggerLAN.SUPPORTED_MODELS, width=15)
        ).pack(side="left", padx=3)
        self.ent_dl_ip = self._register(
            ttk.Combobox(r_dl, textvariable=self.dl_ip_var, width=13, state="normal")
        )
        self.ent_dl_ip.pack(side="left", padx=2)
        ttk.Label(r_dl, text=":").pack(side="left")
        self._register(ttk.Entry(r_dl, textvariable=self.dl_port_var, width=6)).pack(side="left", padx=2)

        # Auto-Sense & Configure Channels
        r_tc = ttk.Frame(eq_lf)
        r_tc.pack(fill="x", pady=2)
        r_tc.columnconfigure(0, weight=1)
        ttk.Label(
            r_tc,
            textvariable=self.channel_summary_var,
            foreground="#1E40AF",
            font=("Segoe UI", 8),
        ).grid(row=0, column=0, sticky="w")
        self.btn_cfg_ch = self._register(
            ttk.Button(r_tc, text="Configure Channels...", command=self._open_channel_dialog)
        )
        self.btn_cfg_ch.grid(row=0, column=1, sticky="e", padx=(6, 0))
        ToolTip(self.btn_cfg_ch, "Assign and label UUT thermocouple channels (CH01 locked as Ambient).")

        # Power Meter row
        r_pm = ttk.Frame(eq_lf)
        r_pm.pack(fill="x", pady=2)
        self._register(
            ttk.Checkbutton(
                r_pm, text="Power Meter:", variable=self.use_pm_var, command=self._update_pm_state
            )
        ).pack(side="left")
        self.cb_pm_model = self._register(
            SafeCombobox(r_pm, textvariable=self.pm_model_var, values=YokogawaPowerMeter.SUPPORTED_MODELS, width=20)
        )
        self.cb_pm_model.pack(side="left", padx=3)
        self.ent_pm_gpib = self._register(
            ttk.Combobox(r_pm, textvariable=self.pm_gpib_var, width=18, state="normal")
        )
        self.ent_pm_gpib.pack(side="left", padx=2)

        r_refresh = ttk.Frame(eq_lf)
        r_refresh.pack(fill="x", pady=(2, 0))
        self.btn_refresh_addresses = ttk.Button(
            r_refresh,
            text="↻",
            width=3,
            command=self._start_address_discovery,
        )
        self.btn_refresh_addresses.pack(side="right")
        ToolTip(
            self.btn_refresh_addresses,
            "Scan for connected VISA instruments and Datalogger LAN IP addresses",
        )

        # Connect button INSIDE Equipment Setup area
        self.btn_connect = self._register(
            tk.Button(
                eq_lf,
                text="Connect",
                bg="#2B6CB0",
                fg="white",
                activebackground="#1E4E8C",
                activeforeground="white",
                font=("Segoe UI", 9, "bold"),
                relief="flat",
                pady=6,
                cursor="hand2",
                command=self.on_connect,
            )
        )
        self.btn_connect.pack(fill="x", pady=(6, 2))
        ToolTip(self.btn_connect, "Connect enabled instruments and auto-sense active thermocouple channels.")

        status_strip = tk.Frame(eq_lf)
        status_strip.pack(fill="x", pady=(2, 0))
        self._conn_badges: Dict[str, Tuple[str, tk.Label]] = {}
        for key, label, row, column in (
            ("chamber", "Chamber", 0, 0),
            ("psu", "PSU", 0, 1),
            ("datalogger", "Datalogger", 1, 0),
            ("power_meter", "Power Meter", 1, 1),
        ):
            lbl = tk.Label(status_strip, text=f"● {label}: --", fg="#64748B", font=("Segoe UI", 8, "bold"), anchor="w")
            lbl.grid(row=row, column=column, sticky="ew", padx=(0, 8), pady=1)
            self._conn_badges[key] = (label, lbl)
        status_strip.columnconfigure(0, weight=1)
        status_strip.columnconfigure(1, weight=1)
        self.update_connection_indicators(None)

        # ---- 2. POWER MODE & STEP SEQUENCE ----
        pm_lf = ttk.LabelFrame(self.scroll_frame, text="2. POWER MODE & STEP SEQUENCE", padding=6)
        pm_lf.pack(fill="x", pady=(0, 6))

        r_mode = ttk.Frame(pm_lf)
        r_mode.pack(fill="x", pady=2)
        rb_cp = self._register(
            ttk.Radiobutton(
                r_mode,
                text="Constant Power (CP)",
                variable=self.power_mode_var,
                value="CP",
                command=self._update_power_mode_ui,
            )
        )
        rb_cp.pack(side="left", padx=(0, 12))
        ToolTip(
            rb_cp,
            "Maintains a fixed target power (W) by dynamically adjusting PSU voltage "
            "as UUT resistance changes with temperature.",
        )
        rb_cv = self._register(
            ttk.Radiobutton(
                r_mode,
                text="Constant Voltage (CV)",
                variable=self.power_mode_var,
                value="CV",
                command=self._update_power_mode_ui,
            )
        )
        rb_cv.pack(side="left")
        ToolTip(
            rb_cv,
            "Maintains a fixed target voltage (V) on the UUT while monitoring current, power, and temperature rise.",
        )

        r_tgt = ttk.Frame(pm_lf)
        r_tgt.pack(fill="x", pady=2)
        self.lbl_target = ttk.Label(r_tgt, text="Target Power (W):")
        self.lbl_target.pack(side="left")
        self.ent_target = self._register(ttk.Entry(r_tgt, textvariable=self.target_val_var, width=7))
        self.ent_target.pack(side="left", padx=6)
        target_text = "Target voltage (V) in Constant Voltage mode or target power (W) in Constant Power mode applied to the UUT during single-stage testing."
        ToolTip(self.lbl_target, target_text)
        ToolTip(self.ent_target, target_text)

        r_ms = ttk.Frame(pm_lf)
        r_ms.pack(fill="x", pady=2)
        chk_multi = self._register(
            ttk.Checkbutton(
                r_ms, text="Multi-Step:", variable=self.multi_step_var, command=self._update_power_mode_ui
            )
        )
        chk_multi.pack(side="left")
        ToolTip(
            chk_multi,
            "Runs multiple sequential power or voltage stages automatically, "
            "advancing after thermal stability or timeout. Each step must be > 0 and <= Target (and <= OVP in CV mode).",
        )
        self.ent_steps = self._register(ttk.Entry(r_ms, textvariable=self.steps_str_var, width=22))
        self.ent_steps.pack(side="left", fill="x", expand=True, padx=(4, 0))

        # ---- 3. SAFETY & LIMITS (Mandatory protections hidden & always ON) ----
        sf_lf = ttk.LabelFrame(self.scroll_frame, text="3. SAFETY & LIMITS", padding=6)
        sf_lf.pack(fill="x", pady=(0, 6))

        r_sf1 = ttk.Frame(sf_lf)
        r_sf1.pack(fill="x", pady=2)
        ovp_label = ttk.Label(r_sf1, text="OVP (V):")
        ovp_label.grid(row=0, column=0, sticky="w")
        ovp_entry = self._register(ttk.Entry(r_sf1, textvariable=self.ovp_var, width=7))
        ovp_entry.grid(row=0, column=1, sticky="w", padx=(3, 8))
        ovp_text = (
            "Over-Voltage Protection (V): PSU hardware voltage limit to prevent "
            "excessive voltage across the UUT."
        )
        ToolTip(ovp_label, ovp_text)
        ToolTip(ovp_entry, ovp_text)

        ocp_label = ttk.Label(r_sf1, text="OCP (A):")
        ocp_label.grid(row=0, column=2, sticky="w")
        ocp_entry = self._register(ttk.Entry(r_sf1, textvariable=self.ocp_var, width=7))
        ocp_entry.grid(row=0, column=3, sticky="w", padx=(3, 8))
        ocp_text = (
            "Over-Current Protection (A): PSU hardware current limit to protect "
            "the UUT and setup from over-current or short circuits."
        )
        ToolTip(ocp_label, ocp_text)
        ToolTip(ocp_entry, ocp_text)

        max_temp_label = ttk.Label(r_sf1, text="Max Temp (°C):")
        max_temp_label.grid(row=0, column=4, sticky="w")
        max_temp_entry = self._register(ttk.Entry(r_sf1, textvariable=self.max_temp_var, width=7))
        max_temp_entry.grid(row=0, column=5, sticky="w", padx=3)
        r_sf1.columnconfigure(1, weight=1)
        r_sf1.columnconfigure(3, weight=1)
        r_sf1.columnconfigure(5, weight=1)
        max_temp_text = (
            "Maximum allowed UUT temperature (°C). Exceeding this limit triggers "
            "an immediate mandatory AUTO-ABORT (PSU OFF)."
        )
        ToolTip(max_temp_label, max_temp_text)
        ToolTip(max_temp_entry, max_temp_text)

        r_sf2 = ttk.Frame(sf_lf)
        r_sf2.pack(fill="x", pady=2)
        sense_label = ttk.Label(r_sf2, text="Sense Pulse:")
        sense_label.grid(row=0, column=0, sticky="w")
        sense_v_entry = self._register(ttk.Entry(r_sf2, textvariable=self.sense_v_var, width=5))
        sense_v_entry.grid(row=0, column=1, sticky="w", padx=(2, 6))
        sense_s_entry = self._register(ttk.Entry(r_sf2, textvariable=self.sense_s_var, width=5))
        sense_text = (
            "Initial low-voltage pulse (1.0 V for 3.0 s) applied before main power "
            "to safely measure initial UUT resistance (R_initial)."
        )
        ToolTip(sense_label, sense_text)
        ToolTip(sense_v_entry, sense_text)
        ToolTip(sense_s_entry, sense_text)
        ttk.Label(r_sf2, text="V /").grid(row=0, column=2, sticky="w", padx=(0, 2))
        sense_s_entry.grid(row=0, column=3, sticky="w", padx=(2, 6))
        grace_label = ttk.Label(r_sf2, text="s   Grace:")
        grace_label.grid(row=0, column=4, sticky="w")
        grace_entry = self._register(ttk.Entry(r_sf2, textvariable=self.grace_s_var, width=5))
        grace_entry.grid(row=0, column=5, sticky="w", padx=(2, 6))
        grace_text = (
            "Startup grace period (s) after main power turns ON before transient "
            "burn/fault checks engage, preventing false trips during initial ramp."
        )
        ToolTip(grace_label, grace_text)
        ToolTip(grace_entry, grace_text)
        ttk.Label(r_sf2, text="s").grid(row=0, column=6, sticky="w", padx=(2, 6))
        r_sf2.columnconfigure(1, weight=1)
        r_sf2.columnconfigure(3, weight=1)
        r_sf2.columnconfigure(5, weight=1)

        # ---- MAIN 3 CONTROL BUTTONS (Pinned at bottom of Left Panel) ----
        ctrl_bar = ttk.Frame(self, padding=(8, 6))
        ctrl_bar.pack(fill="x", side="bottom")

        self.btn_start = tk.Button(
            ctrl_bar,
            text="▶  START TEST",
            bg="#2E7D32",
            fg="white",
            activebackground="#1B5E20",
            activeforeground="white",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            pady=8,
            cursor="hand2",
            command=self.on_start,
        )
        self.btn_start.pack(fill="x", pady=(0, 5))
        ToolTip(self.btn_start, "Start the automated surface temperature test sequence.")

        self.btn_estop = tk.Button(
            ctrl_bar,
            text="■  EMERGENCY STOP",
            bg="#C62828",
            fg="white",
            activebackground="#8E0000",
            activeforeground="white",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            pady=8,
            cursor="hand2",
            state="disabled",
            command=self.on_emergency_stop,
        )
        self.btn_estop.pack(fill="x")
        ToolTip(self.btn_estop, "Immediately cut PSU output (OUTP OFF) and stop the test.")

    def _format_channel_summary(self) -> str:
        dl = self.settings["datalogger"]
        amb = dl.get("ambient_channel", "CH01")
        uuts = dl.get("uut_channels", {})
        uut_str = ", ".join(f"{k}({v})" for k, v in uuts.items()) if uuts else "None"
        return f"Ambient: {amb} | UUT: {uut_str}"

    def refresh_channel_summary(self) -> None:
        self.channel_summary_var.set(self._format_channel_summary())

    @staticmethod
    def _probe_datalogger_ip(ip: str, port: int) -> bool:
        try:
            with socket.create_connection((ip, port), timeout=0.12):
                return True
        except OSError:
            return False

    def _get_ip_candidates(self, saved_ip: str) -> List[str]:
        candidates = set()
        if saved_ip and " " not in saved_ip:
            candidates.add(saved_ip)

        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect(("8.8.8.8", 80))
            local_ip = sock.getsockname()[0]
            sock.close()
            prefix = ".".join(local_ip.split(".")[:3])
            candidates.update(f"{prefix}.{i}" for i in range(1, 255))
        except OSError:
            pass

        try:
            output = subprocess.check_output(
                ["arp", "-a"],
                stderr=subprocess.DEVNULL,
                timeout=1.0,
                text=True,
            )
            for line in output.splitlines():
                fields = line.split()
                if fields and fields[0].count(".") == 3:
                    candidates.add(fields[0])
        except (OSError, subprocess.SubprocessError):
            pass
        return sorted(candidates)

    def _apply_address_choices(
        self,
        combobox: ttk.Combobox,
        variable: tk.StringVar,
        choices: List[str],
        placeholder: str,
    ) -> None:
        current = variable.get().strip()
        valid_saved = current not in ("", placeholder)
        if choices:
            values = list(dict.fromkeys([current] + choices)) if valid_saved else choices
            combobox.configure(values=values)
            if not valid_saved:
                variable.set(choices[0])
        else:
            combobox.configure(values=[current, placeholder] if valid_saved else [placeholder])
            if not valid_saved:
                variable.set(placeholder)

    def _start_address_discovery(self) -> None:
        saved_ip = self.dl_ip_var.get().strip()
        port = int(self.dl_port_var.get()) if self.dl_port_var.get().strip().isdigit() else 34318

        def worker() -> None:
            visa_resources: List[str] = []
            try:
                import pyvisa
                rm = pyvisa.ResourceManager()
                visa_resources = list(rm.list_resources())
            except Exception:
                visa_resources = []

            reachable_ips: List[str] = []
            candidates = self._get_ip_candidates(saved_ip)
            with ThreadPoolExecutor(max_workers=64) as executor:
                futures = {
                    executor.submit(self._probe_datalogger_ip, ip, port): ip
                    for ip in candidates
                }
                for future in as_completed(futures):
                    ip = futures[future]
                    try:
                        if future.result():
                            reachable_ips.append(ip)
                    except Exception:
                        pass
            reachable_ips.sort()

            def update() -> None:
                visa_choices = visa_resources or []
                self._apply_address_choices(
                    self.ent_ch_gpib,
                    self.chamber_gpib_var,
                    visa_choices,
                    "No VISA found",
                )
                self._apply_address_choices(
                    self.ent_psu_gpib,
                    self.psu_gpib_var,
                    visa_choices,
                    "No VISA found",
                )
                self._apply_address_choices(
                    self.ent_pm_gpib,
                    self.pm_gpib_var,
                    visa_choices,
                    "No VISA found",
                )
                ip_choices = reachable_ips or []
                self._apply_address_choices(
                    self.ent_dl_ip,
                    self.dl_ip_var,
                    ip_choices,
                    "No IP found",
                )

            self.after(0, update)

        threading.Thread(target=worker, daemon=True).start()

    def _open_channel_dialog(self) -> None:
        dl = self.settings["datalogger"]
        ChannelConfigDialog(
            self,
            ambient_channel=dl.get("ambient_channel", "CH01"),
            uut_channels=dl.get("uut_channels", {}),
            on_save=self._on_channels_saved,
            max_channels=int(dl.get("scan_max_channels", 20)),
        )

    def _on_channels_saved(self, amb: str, uuts: Dict[str, str]) -> None:
        self.settings["datalogger"]["ambient_channel"] = amb
        self.settings["datalogger"]["uut_channels"] = uuts
        self.dl_autosense_var.set(False)
        self.settings["datalogger"]["auto_sense_channels"] = False
        self.refresh_channel_summary()
        self.on_settings_changed()

    def update_connection_indicators(self, device_status: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
        if not hasattr(self, "_conn_badges"):
            return
        enabled = {
            "chamber": bool(self.use_chamber_var.get()),
            "psu": True,
            "datalogger": True,
            "power_meter": bool(self.use_pm_var.get()),
        }
        for key, (label, lbl) in self._conn_badges.items():
            if device_status is None:
                if enabled.get(key, False):
                    lbl.configure(text=f"● {label}: --", fg="#64748B")
                else:
                    lbl.configure(text=f"● {label}: OFF", fg="#94A3B8")
                lbl.grid()
                continue

            entry = device_status.get(key)
            if entry is None:
                if enabled.get(key, False):
                    lbl.configure(text=f"● {label}: ERR", fg="#DC2626")
                else:
                    lbl.configure(text=f"● {label}: OFF", fg="#94A3B8")
                lbl.grid()
            elif entry.get("ok"):
                lbl.configure(text=f"● {label}: OK", fg="#15803D")
                lbl.grid()
            else:
                lbl.configure(text=f"● {label}: ERR", fg="#DC2626")
                lbl.grid()

    def _sync_psu_output_state(self, running: bool = False) -> None:
        if not hasattr(self, "cb_psu_ch"):
            return
        if KeysightPSU.is_dual_output_model(self.psu_model_var.get()):
            self.cb_psu_ch.configure(state="disabled" if running else "readonly")
        else:
            self.psu_ch_var.set("OUT1")
            self.cb_psu_ch.configure(state="disabled")

    def _update_chamber_state(self) -> None:
        st = "normal" if self.use_chamber_var.get() else "disabled"
        cb_st = "readonly" if self.use_chamber_var.get() else "disabled"
        self.cb_ch_model.configure(state=cb_st)
        self.ent_ch_gpib.configure(state=st)
        self.ent_ch_sp.configure(state=st)
        self.ent_ch_soak.configure(state=st)
        self.cb_ch_post.configure(state=cb_st)
        self._notify_settings_changed()

    def _update_pm_state(self) -> None:
        st = "normal" if self.use_pm_var.get() else "disabled"
        cb_st = "readonly" if self.use_pm_var.get() else "disabled"
        self.cb_pm_model.configure(state=cb_st)
        self.ent_pm_gpib.configure(state=st)
        self._notify_settings_changed()

    def _update_power_mode_ui(self) -> None:
        mode = self.power_mode_var.get()
        prev_mode = getattr(self, "_last_power_mode", None)
        if prev_mode is not None and prev_mode != mode:
            tp = self.settings["test_params"]
            prev_key = "target_power_w" if prev_mode == "CP" else "target_voltage_v"
            try:
                tp[prev_key] = float(self.target_val_var.get())
            except ValueError:
                pass
            new_key = "target_power_w" if mode == "CP" else "target_voltage_v"
            self.target_val_var.set(str(tp.get(new_key, "")))
        self._last_power_mode = mode
        self.lbl_target.configure(text="Target Power (W):" if mode == "CP" else "Target Voltage (V):")
        self.ent_steps.configure(state="normal" if self.multi_step_var.get() else "disabled")
        self._notify_settings_changed()

    def set_connecting_state(self, connecting: bool) -> None:
        state_val = "disabled" if connecting else "normal"
        try:
            for w in self._lockable_widgets:
                try:
                    if isinstance(w, SafeCombobox):
                        w.configure(state="disabled" if connecting else "readonly")
                    else:
                        w.configure(state=state_val)
                except tk.TclError:
                    pass
            if not connecting:
                self._update_chamber_state()
                self._update_pm_state()
                self._update_power_mode_ui()
                self._sync_psu_output_state(running=False)
                self.btn_estop.configure(state="disabled")
        finally:
            self.btn_connect.configure(
                state="disabled" if connecting else "normal",
                text="Connecting..." if connecting else "Connect",
            )
            self.btn_refresh_addresses.configure(state="disabled" if connecting else "normal")
            self.btn_start.configure(state="disabled" if connecting else "normal")

    def set_running_state(self, running: bool) -> None:
        state_val = "disabled" if running else "normal"
        for w in self._lockable_widgets:
            try:
                if isinstance(w, SafeCombobox):
                    w.configure(state="disabled" if running else "readonly")
                else:
                    w.configure(state=state_val)
            except tk.TclError:
                pass
        if not running:
            self._update_chamber_state()
            self._update_pm_state()
            self._update_power_mode_ui()
            self._sync_psu_output_state(running=False)
            self.btn_connect.configure(state="normal", text="Connect")
        self.btn_refresh_addresses.configure(state="disabled" if running else "normal")
        self.btn_start.configure(state="disabled" if running else "normal")
        self.btn_estop.configure(state="normal" if running else "disabled")

    def apply_to_settings(self) -> Dict[str, Any]:
        """Validates UI inputs and updates settings dict."""
        s = self.settings
        s["metadata"]["sample_id"] = self.sample_id_var.get().strip()
        s["metadata"]["tester"] = self.tester_var.get().strip()
        s["metadata"]["notes"] = self.notes_var.get().strip()

        s["chamber"]["use_chamber"] = bool(self.use_chamber_var.get())
        s["chamber"]["model"] = self.chamber_model_var.get().strip()
        s["chamber"]["gpib_address"] = self.chamber_gpib_var.get().strip()
        s["chamber"]["setpoint_c"] = float(self.chamber_sp_var.get())
        s["chamber"]["soak_time_min"] = max(0.0, float(self.chamber_soak_var.get()))
        s["chamber"]["post_test_action"] = self.chamber_post_var.get().strip()

        s["psu"]["model"] = self.psu_model_var.get().strip()
        s["psu"]["gpib_address"] = self.psu_gpib_var.get().strip()
        s["psu"]["channel"] = (
            self.psu_ch_var.get().strip() if KeysightPSU.is_dual_output_model(s["psu"]["model"]) else "OUT1"
        )
        s["psu"]["ovp_v"] = float(self.ovp_var.get())
        s["psu"]["ocp_a"] = float(self.ocp_var.get())

        s["datalogger"]["model"] = self.dl_model_var.get().strip()
        s["datalogger"]["ip_address"] = self.dl_ip_var.get().strip()
        s["datalogger"]["port"] = int(self.dl_port_var.get())
        s["datalogger"]["auto_sense_channels"] = bool(self.dl_autosense_var.get())

        s["power_meter"]["use_power_meter"] = bool(self.use_pm_var.get())
        s["power_meter"]["model"] = self.pm_model_var.get().strip()
        s["power_meter"]["gpib_address"] = self.pm_gpib_var.get().strip()

        mode = self.power_mode_var.get().upper()
        s["test_params"]["power_mode"] = mode
        tgt = float(self.target_val_var.get())
        if mode == "CP":
            s["test_params"]["target_power_w"] = tgt
        else:
            s["test_params"]["target_voltage_v"] = tgt

        s["test_params"]["multi_step_enabled"] = bool(self.multi_step_var.get())
        raw_steps = [x.strip() for x in self.steps_str_var.get().split(",") if x.strip()]
        if raw_steps:
            s["test_params"]["steps"] = [float(x) for x in raw_steps]

        s["test_params"]["max_temp_cutoff_c"] = float(self.max_temp_var.get())
        s["test_params"]["sense_pulse_v"] = float(self.sense_v_var.get())
        s["test_params"]["sense_pulse_s"] = float(self.sense_s_var.get())
        s["test_params"]["grace_period_s"] = float(self.grace_s_var.get())
        sanitize_channel_settings(s)
        errors = validate_settings(s)
        if errors:
            raise ValueError("\n".join(errors))
        return s
