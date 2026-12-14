from collections import deque
import tkinter as tk
from tkinter import ttk
from typing import Callable, Deque, Dict, List, Optional, Tuple

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from core.models import SampleRecord
from reporting.exporter import format_hms
from reporting.plot_helper import (
    AMBIENT_COLOR,
    AMBIENT_LINEWIDTH,
    AMBIENT_ZORDER,
    UUT_COLORS,
    UUT_LINEWIDTH,
    UUT_ZORDER,
    apply_bottom_legend,
    sort_channels,
)
from ui.app_metadata import APP_DEVELOPER, APP_VERSION, APP_VERSION_DATE
from ui.widgets import ToolTip


class MonitoringPanel(ttk.Frame):
    """
    Right Live Monitoring & Telemetry Panel (v3.29):
    - Open Report Folder button in the Live Monitoring header area
    - KPI Telemetry Cards
    - Tabs: Live Graph (fast set_data updates), Data Table / CSV (200-row rolling cap), Report Preview, System Log (RAM-only, 1000-line cap)
    """

    MAX_TABLE_ROWS = 200
    MAX_LOG_LINES = 1000
    COLORS = list(UUT_COLORS)

    def __init__(self, parent: tk.Widget, on_open_folder: Callable[[], None]):
        super().__init__(parent)
        self.on_open_folder = on_open_folder
        self._log_entries: Deque[Tuple[str, str]] = deque(maxlen=self.MAX_LOG_LINES)
        self._error_count = 0
        self._use_pm = False

        # Live graph state (pre-allocated lines for fast set_data() without full redraw)
        self._times_min: List[float] = []
        self._amb_vals: List[Optional[float]] = []
        self._uut_vals: Dict[str, List[Optional[float]]] = {}
        self._lines: Dict[str, object] = {}
        self._setpoint_line = None
        self._power_vline = None
        self._step_markers: List[Tuple[float, int, float, str]] = []
        self._uut_labels: Dict[str, str] = {}
        self._ambient_ch: str = "CH01"

        self._build_ui()

    def _build_ui(self) -> None:
        # Header bar with Open Report Folder placed in Live Monitoring area
        hdr = tk.Frame(self, bg="#1B365D")
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text="LIVE MONITORING & TELEMETRY",
            bg="#1B365D",
            fg="white",
            font=("Segoe UI", 10, "bold"),
            padx=10,
            pady=6,
        ).pack(side="left")

        btn_open = tk.Button(
            hdr,
            text="Open Report Folder",
            bg="#4A607A",
            fg="white",
            activebackground="#364B63",
            activeforeground="white",
            font=("Segoe UI", 8, "bold"),
            relief="flat",
            padx=10,
            pady=3,
            cursor="hand2",
            command=self.on_open_folder,
        )
        btn_open.pack(side="right", padx=8, pady=3)
        ToolTip(btn_open, "Open the folder containing saved CSV, PNG, and TXT reports.")

        # KPI Cards
        kpi_wrap = ttk.Frame(self, padding=(6, 6, 6, 2))
        kpi_wrap.pack(fill="x")
        for c in range(6):
            kpi_wrap.columnconfigure(c, weight=1, uniform="kpi")

        self.var_amb_init = tk.StringVar(value="-- °C")
        self.var_chamber = tk.StringVar(value="-- °C")
        self.var_psu = tk.StringVar(value="0.00 V | 0.000 A\n0.00 W")
        self.var_pm = tk.StringVar(value="Disabled")
        self.var_res = tk.StringVar(value="R_init: --\nR_live: -- (ΔR: --)")
        self.var_peak = tk.StringVar(value="-- °C\nRate: -- °C/hr")

        self._make_card(
            kpi_wrap,
            0,
            "Pre-Test Ambient",
            self.var_amb_init,
            "Initial ambient temperature (T_amb,init) measured by calibrated Datalogger CH01 before PSU output turns ON.",
        )
        self._make_card(
            kpi_wrap,
            1,
            "Chamber Temp",
            self.var_chamber,
            "Live internal air temperature read from the ESPEC Chamber controller sensor (shows Disabled when Chamber is unchecked).",
        )
        self._make_card(
            kpi_wrap,
            2,
            "PSU Readout",
            self.var_psu,
            "Live output voltage, current, and power measured at the Keysight PSU terminals.",
        )
        self.lbl_pm_val = self._make_card(
            kpi_wrap,
            3,
            "Power Meter",
            self.var_pm,
            "Precision load voltage, current, and power from Yokogawa Power Meter (shows Disabled when unchecked).",
        )
        self.lbl_pm_val.configure(fg="#94A3B8")
        self._make_card(
            kpi_wrap,
            4,
            "UUT Resistance",
            self.var_res,
            "Initial sense resistance (R_initial) and live UUT resistance (V/I) tracked during the test.",
        )
        self._make_card(
            kpi_wrap,
            5,
            "Peak UUT / Rate",
            self.var_peak,
            "Highest temperature across active UUT thermocouple channels (CH02+) and current drift rate (°C/h; stability <= ±1.0 °C/h).",
        )

        # Notebook (Live Graph, Data Table / CSV, Report Preview)
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=6, pady=4)

        # Tab 1: Live Graph
        self.tab_graph = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_graph, text="Live Graph")

        self.fig = Figure(figsize=(7.2, 3.8), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self._init_empty_axes()
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.tab_graph)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

        # Tab 2: Data Table / CSV (Rolling 200 rows)
        self.tab_table = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_table, text="Data Table / CSV")

        cols = ("time", "phase", "ch", "amb", "peak", "volt", "curr", "pwr", "res", "rate")
        self.tree = ttk.Treeview(self.tab_table, columns=cols, show="headings", height=12)
        headings = {
            "time": ("Elapsed", 70),
            "phase": ("Phase", 110),
            "ch": ("Chamber", 68),
            "amb": ("Ambient", 68),
            "peak": ("Peak UUT", 72),
            "volt": ("V (V)", 60),
            "curr": ("I (A)", 64),
            "pwr": ("P (W)", 64),
            "res": ("R (Ω)", 68),
            "rate": ("Rate °C/h", 74),
        }
        for k, (txt, w) in headings.items():
            self.tree.heading(k, text=txt)
            self.tree.column(k, width=w, anchor="center")

        tsb = ttk.Scrollbar(self.tab_table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        tsb.pack(side="right", fill="y")

        # Tab 3: Report Preview
        self.tab_report = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_report, text="Report Preview")
        self.txt_report = tk.Text(self.tab_report, font=("Consolas", 9), wrap="none", state="disabled")
        rsb = ttk.Scrollbar(self.tab_report, orient="vertical", command=self.txt_report.yview)
        self.txt_report.configure(yscrollcommand=rsb.set)
        self.txt_report.pack(side="left", fill="both", expand=True)
        rsb.pack(side="right", fill="y")

        # Tab 4: System Log (RAM-only, 1000-line rolling cap)
        self.tab_log = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_log, text="System Log")

        log_bar = tk.Frame(self.tab_log, bg="#1B365D", padx=6, pady=4)
        log_bar.pack(fill="x")
        tk.Label(
            log_bar,
            text="SYSTEM LOG (IN-MEMORY ONLY)",
            bg="#1B365D",
            fg="white",
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")

        btn_clear = tk.Button(
            log_bar,
            text="Clear",
            bg="#334155",
            fg="white",
            font=("Segoe UI", 8),
            relief="flat",
            padx=8,
            cursor="hand2",
            command=self.clear_log,
        )
        btn_clear.pack(side="right", padx=(6, 0))
        ToolTip(btn_clear, "Clear the in-memory System Log console.")

        self.errors_only_var = tk.BooleanVar(value=False)
        chk_errors = ttk.Checkbutton(
            log_bar,
            text="Errors Only",
            variable=self.errors_only_var,
            command=self._refresh_log_view,
        )
        chk_errors.pack(side="right", padx=6)

        log_body = ttk.Frame(self.tab_log)
        log_body.pack(fill="both", expand=True)
        self.txt_log = tk.Text(
            log_body,
            bg="#0F172A",
            fg="#E2E8F0",
            font=("Consolas", 9),
            relief="flat",
            state="disabled",
            wrap="word",
        )
        lsb = ttk.Scrollbar(log_body, orient="vertical", command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=lsb.set)
        self.txt_log.tag_configure("INFO", foreground="#E2E8F0")
        self.txt_log.tag_configure("WARN", foreground="#FBBF24")
        self.txt_log.tag_configure("ERROR", foreground="#F87171")
        self.txt_log.pack(side="left", fill="both", expand=True)
        lsb.pack(side="right", fill="y")

        # About tab
        self.tab_about = ttk.Frame(self.notebook, padding=24)
        self.notebook.add(self.tab_about, text="About")
        ttk.Label(
            self.tab_about,
            text="Surface Temperature Test Automation",
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w", pady=(0, 16))
        for detail in (
            f"Developer: {APP_DEVELOPER}",
            f"Version: {APP_VERSION}",
            f"Version Date: {APP_VERSION_DATE}",
        ):
            ttk.Label(self.tab_about, text=detail, font=("Segoe UI", 11)).pack(anchor="w", pady=3)

    def _make_card(
        self,
        parent: ttk.Frame,
        col: int,
        title: str,
        var: tk.StringVar,
        tooltip_text: str = "",
    ) -> tk.Label:
        card = tk.Frame(parent, bg="white", highlightbackground="#CBD5E1", highlightthickness=1, padx=5, pady=4)
        card.grid(row=0, column=col, sticky="nsew", padx=2)
        tk.Label(card, text=title, bg="white", fg="#64748B", font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x")
        val_lbl = tk.Label(card, textvariable=var, bg="white", fg="#0F172A", font=("Segoe UI", 9, "bold"), anchor="w", justify="left")
        val_lbl.pack(fill="x")
        if tooltip_text:
            title_lbl = card.winfo_children()[0]
            ToolTip(card, tooltip_text, extra_widgets=(title_lbl, val_lbl))
        return val_lbl

    def _update_pm_card(
        self,
        use_pm: bool,
        pm_v: Optional[float],
        pm_i: Optional[float],
        pm_w: Optional[float],
    ) -> None:
        if not use_pm:
            self.var_pm.set("Disabled")
            self.lbl_pm_val.configure(fg="#94A3B8")
            return
        self.lbl_pm_val.configure(fg="#0F172A")
        if pm_v is None or pm_i is None or pm_w is None:
            self.var_pm.set("-- V | -- A\n-- W")
        else:
            self.var_pm.set(f"{pm_v:.2f} V | {pm_i:.3f} A\n{pm_w:.2f} W")

    def _init_empty_axes(self) -> None:
        self.ax.clear()
        self.ax.set_title("Temperature Profile vs Time", fontsize=10, fontweight="bold")
        self.ax.set_xlabel("Elapsed Time (min)", fontsize=9)
        self.ax.set_ylabel("Temperature (°C)", fontsize=9)
        self.ax.grid(True, linestyle=":", alpha=0.6)
        self.fig.tight_layout()
        self.fig.subplots_adjust(bottom=0.24)

    def _update_legend(self) -> None:
        apply_bottom_legend(self.ax, fontsize=8)
        self.ax.set_title("Temperature Profile vs Time", fontsize=10, fontweight="bold", pad=28)
        self.fig.tight_layout()

    def reset_for_new_test(
        self,
        ambient_ch: str,
        uut_labels: Dict[str, str],
        use_chamber: bool,
        chamber_sp: float,
        use_pm: bool = False,
    ) -> None:
        self._ambient_ch = ambient_ch
        self._uut_labels = dict(uut_labels)
        self._times_min = []
        self._amb_vals = []
        self._uut_vals = {ch: [] for ch in uut_labels}
        self._lines = {}
        self._setpoint_line = None
        self._power_vline = None
        self._step_markers = []
        self._error_count = 0
        self._update_log_tab_title()

        self.var_amb_init.set("-- °C")
        self.var_chamber.set(f"-- °C (SP: {chamber_sp:.1f})" if use_chamber else "OFF (Bench)")
        self.var_psu.set("0.00 V | 0.000 A\n0.00 W")
        self._use_pm = bool(use_pm)
        self._update_pm_card(self._use_pm, None, None, None)
        self.var_res.set("R_init: --\nR_live: -- (ΔR: --)")
        self.var_peak.set("-- °C\nRate: -- °C/hr")

        for item in self.tree.get_children():
            self.tree.delete(item)

        self._init_empty_axes()
        self.ax.autoscale(enable=True, axis="both")
        sorted_channels = sort_channels(uut_labels.keys())
        sorted_uut_items = [
            (channel, uut_labels[channel])
            for channel in sorted_channels
            if channel.upper() != "CH01"
        ]
        amb_line, = self.ax.plot(
            [], [],
            label=f"{ambient_ch} (Ambient)",
            color=AMBIENT_COLOR,
            linewidth=AMBIENT_LINEWIDTH,
            zorder=AMBIENT_ZORDER,
        )
        self._lines["AMBIENT"] = amb_line
        for idx, (ch, lbl) in enumerate(sorted_uut_items):
            line, = self.ax.plot(
                [], [],
                label=f"{ch} ({lbl})",
                color=self.COLORS[idx % len(self.COLORS)],
                linewidth=UUT_LINEWIDTH,
                zorder=UUT_ZORDER,
            )
            self._lines[ch] = line

        if use_chamber:
            self._setpoint_line = self.ax.axhline(
                chamber_sp, linestyle="--", color="#2E86C1", linewidth=1.2, label=f"Setpoint ({chamber_sp:.1f}°C)"
            )
        self._update_legend()
        self.notebook.select(self.tab_graph)
        self.canvas.draw_idle()

    def mark_power_started(self, elapsed_s: float) -> None:
        if self._power_vline is None:
            x_min = elapsed_s / 60.0
            self._power_vline = self.ax.axvline(
                x_min, linestyle="--", color="#475569", linewidth=1.1, label="Power ON"
            )
            self.ax.text(
                x_min,
                0.96,
                " Power ON",
                transform=self.ax.get_xaxis_transform(),
                fontsize=8,
                color="#334155",
                verticalalignment="top",
            )
            self._update_legend()
            self.canvas.draw_idle()

    def mark_step_started(self, elapsed_min: float, step_index: int, target_val: float, unit: str) -> None:
        self._step_markers.append((elapsed_min, step_index, target_val, unit))
        if step_index == 1:
            if self._power_vline is None:
                self._power_vline = self.ax.axvline(
                    elapsed_min, linestyle="--", color="#475569", linewidth=1.1, label="Power ON"
                )
                self._update_legend()
            self.ax.text(
                elapsed_min,
                0.97,
                f" PSU ON / S1: {target_val:.1f}{unit}",
                transform=self.ax.get_xaxis_transform(),
                fontsize=8,
                color="#334155",
                verticalalignment="top",
            )
        else:
            self.ax.axvline(elapsed_min, linestyle=":", color="#7C3AED", linewidth=1.1)
            self.ax.text(
                elapsed_min,
                0.97,
                f" S{step_index}: {target_val:.1f}{unit}",
                transform=self.ax.get_xaxis_transform(),
                fontsize=8,
                color="#7C3AED",
                verticalalignment="top",
            )
        self.canvas.draw_idle()

    def update_init_ambient(self, temp_c: float) -> None:
        self.var_amb_init.set(f"{temp_c:.2f} °C\n({self._ambient_ch})")

    def update_r_initial(self, r_init: float) -> None:
        self.var_res.set(f"R_init: {r_init:.4f} Ω\nR_live: -- (ΔR: --)")

    def update_sample(
        self,
        rec: SampleRecord,
        r_initial: Optional[float],
        use_pm: Optional[bool] = None,
        pm_v: Optional[float] = None,
        pm_i: Optional[float] = None,
        pm_w: Optional[float] = None,
    ) -> None:
        # 1. Update KPI Cards
        if rec.chamber_temp_c is not None:
            self.var_chamber.set(f"{rec.chamber_temp_c:.1f} °C")
        self.var_psu.set(f"{rec.voltage_v:.2f} V | {rec.current_a:.3f} A\n{rec.power_w:.2f} W")
        effective_use_pm = self._use_pm if use_pm is None else bool(use_pm)
        self._update_pm_card(effective_use_pm, pm_v, pm_i, pm_w)

        r_init_s = f"{r_initial:.4f} Ω" if r_initial else "--"
        if rec.resistance_ohm is not None and r_initial:
            dr = ((rec.resistance_ohm - r_initial) / r_initial) * 100.0
            self.var_res.set(f"R_init: {r_init_s}\nR_live: {rec.resistance_ohm:.4f} Ω ({dr:+.2f}%)")
        else:
            self.var_res.set(f"R_init: {r_init_s}\nR_live: --")

        pk_s = f"{rec.peak_uut_c:.1f} °C ({rec.peak_uut_ch})" if rec.peak_uut_c is not None else "-- °C"
        rt_s = f"{rec.max_rate_c_per_hr:+.2f} °C/hr" if rec.max_rate_c_per_hr is not None else "-- °C/hr"
        self.var_peak.set(f"{pk_s}\nRate: {rt_s}")

        # 2. Fast Live Graph Update via set_data() (no full redraw)
        self._times_min.append(rec.elapsed_s / 60.0)
        amb_val = float("nan") if rec.ambient_temp_c is None else rec.ambient_temp_c
        self._amb_vals.append(amb_val)
        if "AMBIENT" not in self._lines:
            amb_line, = self.ax.plot(
                [], [],
                label=f"{self._ambient_ch} (Ambient)",
                color=AMBIENT_COLOR,
                linewidth=AMBIENT_LINEWIDTH,
                zorder=AMBIENT_ZORDER,
            )
            self._lines["AMBIENT"] = amb_line
        self._lines["AMBIENT"].set_data(self._times_min, self._amb_vals)

        legend_dirty = False
        prior_count = len(self._times_min) - 1
        for ch in rec.uut_temps_c:
            if ch.upper() == "CH01":
                continue
            if ch not in self._uut_vals:
                self._uut_vals[ch] = [float("nan")] * prior_count
            if ch not in self._lines:
                idx = len([k for k in self._lines if k != "AMBIENT"])
                lbl = self._uut_labels.get(ch, ch)
                line, = self.ax.plot(
                    [], [],
                    label=f"{ch} ({lbl})",
                    color=self.COLORS[idx % len(self.COLORS)],
                    linewidth=UUT_LINEWIDTH,
                    zorder=UUT_ZORDER,
                )
                self._lines[ch] = line
                legend_dirty = True

        for ch in self._uut_vals:
            raw_t = rec.uut_temps_c.get(ch)
            self._uut_vals[ch].append(float("nan") if raw_t is None else raw_t)
            if ch in self._lines:
                self._lines[ch].set_data(self._times_min, self._uut_vals[ch])

        if legend_dirty:
            self._update_legend()
        self.ax.relim()
        self.ax.autoscale_view()
        self.canvas.draw_idle()

        # 3. Rolling Data Table (max 200 rows in GUI; full 100% stays in CSV)
        children = self.tree.get_children()
        if len(children) >= self.MAX_TABLE_ROWS:
            self.tree.delete(children[0])

        self.tree.insert(
            "",
            "end",
            values=(
                format_hms(rec.elapsed_s),
                rec.phase,
                f"{rec.chamber_temp_c:.1f}" if rec.chamber_temp_c is not None else "-",
                f"{rec.ambient_temp_c:.1f}" if rec.ambient_temp_c is not None else "-",
                f"{rec.peak_uut_c:.1f}" if rec.peak_uut_c is not None else "-",
                f"{rec.voltage_v:.2f}",
                f"{rec.current_a:.3f}",
                f"{rec.power_w:.2f}",
                f"{rec.resistance_ohm:.3f}" if rec.resistance_ohm is not None else "-",
                f"{rec.max_rate_c_per_hr:+.2f}" if rec.max_rate_c_per_hr is not None else "-",
            ),
        )
        self.tree.yview_moveto(1.0)

    def _normalize_log_level(self, level: str) -> str:
        lvl = (level or "INFO").upper()
        if lvl == "ERROR":
            return "ERROR"
        if lvl in ("WARN", "WARNING"):
            return "WARN"
        return "INFO"

    def _update_log_tab_title(self) -> None:
        title = (
            "System Log"
            if self._error_count == 0
            else f"System Log ({self._error_count} Error{'s' if self._error_count != 1 else ''})"
        )
        self.notebook.tab(self.tab_log, text=title)

    def _refresh_log_view(self) -> None:
        errors_only = bool(self.errors_only_var.get())
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        for lvl, line in self._log_entries:
            if not errors_only or lvl == "ERROR":
                self.txt_log.insert("end", line, lvl)
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def append_log(self, timestamp: str, tag: str, message: str, level: str = "INFO") -> None:
        lvl = self._normalize_log_level(level)
        line = f"{timestamp} [{lvl}] [{tag}] {message}\n"
        self._log_entries.append((lvl, line))
        if lvl == "ERROR":
            self._error_count += 1
            self._update_log_tab_title()

        if not self.errors_only_var.get() or lvl == "ERROR":
            self.txt_log.configure(state="normal")
            self.txt_log.insert("end", line, lvl)
            line_count = int(self.txt_log.index("end-1c").split(".")[0])
            if line_count > self.MAX_LOG_LINES:
                self.txt_log.delete("1.0", f"{line_count - self.MAX_LOG_LINES + 1}.0")
            self.txt_log.see("end")
            self.txt_log.configure(state="disabled")

    def clear_log(self) -> None:
        self._log_entries.clear()
        self._error_count = 0
        self._update_log_tab_title()
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")

    def set_report_preview(self, text: str) -> None:
        self.txt_report.configure(state="normal")
        self.txt_report.delete("1.0", "end")
        self.txt_report.insert("1.0", text)
        self.txt_report.configure(state="disabled")
