import tkinter as tk
from tkinter import ttk
from typing import Callable, Dict, List, Optional

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from core.models import SampleRecord
from reporting.exporter import format_hms
from ui.widgets import ToolTip


class MonitoringPanel(ttk.Frame):
    """
    Right Live Monitoring & Telemetry Panel (v3.29):
    - Open Report Folder button in the Live Monitoring header area
    - KPI Telemetry Cards
    - Tabs: Live Graph (fast set_data updates), Data Table / CSV (200-row rolling cap), Report Preview
    - Compact System Log Console (3-4 lines, auto-scroll, 500-line rolling cap, Expand & Clear)
    """

    MAX_TABLE_ROWS = 200
    MAX_LOG_LINES = 500
    COLORS = ["#D62728", "#FF7F0E", "#2CA02C", "#1F77B4", "#9467BD", "#8C564B"]

    def __init__(self, parent: tk.Widget, on_open_folder: Callable[[], None]):
        super().__init__(parent)
        self.on_open_folder = on_open_folder
        self._log_expanded = False
        self._log_count = 0

        # Live graph state (pre-allocated lines for fast set_data() without full redraw)
        self._times_min: List[float] = []
        self._amb_vals: List[Optional[float]] = []
        self._uut_vals: Dict[str, List[Optional[float]]] = {}
        self._lines: Dict[str, object] = {}
        self._setpoint_line = None
        self._power_vline = None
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
        for c in range(5):
            kpi_wrap.columnconfigure(c, weight=1)

        self.var_amb_init = tk.StringVar(value="-- °C")
        self.var_chamber = tk.StringVar(value="-- °C")
        self.var_psu = tk.StringVar(value="0.00 V | 0.000 A\n0.00 W")
        self.var_res = tk.StringVar(value="R_init: --\nR_live: -- (ΔR: --)")
        self.var_peak = tk.StringVar(value="-- °C\nRate: -- °C/hr")

        self._make_card(kpi_wrap, 0, "Pre-Test Ambient", self.var_amb_init)
        self._make_card(kpi_wrap, 1, "Chamber Temp", self.var_chamber)
        self._make_card(kpi_wrap, 2, "PSU Readout", self.var_psu)
        self._make_card(kpi_wrap, 3, "UUT Resistance", self.var_res)
        self._make_card(kpi_wrap, 4, "Peak UUT / Rate", self.var_peak)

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

        # ---- COMPACT SYSTEM LOG & EVENT CONSOLE (3-4 lines, auto-scroll) ----
        self.log_frame = tk.Frame(self, bg="#1E293B")
        self.log_frame.pack(fill="x", padx=6, pady=(0, 6))

        log_hdr = tk.Frame(self.log_frame, bg="#1B365D")
        log_hdr.pack(fill="x")
        tk.Label(
            log_hdr,
            text="SYSTEM LOG & EVENT CONSOLE",
            bg="#1B365D",
            fg="white",
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=3,
        ).pack(side="left")

        btn_clear = tk.Button(
            log_hdr,
            text="Clear",
            bg="#334155",
            fg="white",
            font=("Segoe UI", 8),
            relief="flat",
            padx=8,
            cursor="hand2",
            command=self.clear_log,
        )
        btn_clear.pack(side="right", padx=4, pady=2)
        ToolTip(btn_clear, "Clear the System Log console display.")

        self.btn_expand = tk.Button(
            log_hdr,
            text="^ Expand",
            bg="#334155",
            fg="white",
            font=("Segoe UI", 8),
            relief="flat",
            padx=8,
            cursor="hand2",
            command=self.toggle_log_expand,
        )
        self.btn_expand.pack(side="right", padx=2, pady=2)
        ToolTip(self.btn_expand, "Expand or collapse the System Log console height.")

        self.txt_log = tk.Text(
            self.log_frame,
            height=4,  # Compact 3-4 lines default
            bg="#0F172A",
            fg="#E2E8F0",
            font=("Consolas", 8),
            relief="flat",
            state="disabled",
            wrap="word",
        )
        self.txt_log.tag_configure("INFO", foreground="#E2E8F0")
        self.txt_log.tag_configure("WARNING", foreground="#FBBF24")
        self.txt_log.tag_configure("ERROR", foreground="#F87171")
        self.txt_log.pack(fill="x", padx=4, pady=4)

    def _make_card(self, parent: ttk.Frame, col: int, title: str, var: tk.StringVar) -> None:
        card = tk.Frame(parent, bg="white", highlightbackground="#CBD5E1", highlightthickness=1, padx=6, pady=4)
        card.grid(row=0, column=col, sticky="nsew", padx=3)
        tk.Label(card, text=title, bg="white", fg="#64748B", font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x")
        tk.Label(card, textvariable=var, bg="white", fg="#0F172A", font=("Segoe UI", 9, "bold"), anchor="w", justify="left").pack(fill="x")

    def _init_empty_axes(self) -> None:
        self.ax.clear()
        self.ax.set_title("Temperature Profile vs Time", fontsize=10, fontweight="bold")
        self.ax.set_xlabel("Elapsed Time (min)", fontsize=9)
        self.ax.set_ylabel("Temperature (°C)", fontsize=9)
        self.ax.grid(True, linestyle=":", alpha=0.6)
        self.fig.tight_layout()
        self.fig.subplots_adjust(bottom=0.24)

    def _update_legend(self) -> None:
        handles, labels = self.ax.get_legend_handles_labels()
        if handles:
            def channel_number(label: str) -> Optional[int]:
                for token in label.upper().split():
                    if token.startswith("CH") and token[2:].isdigit():
                        return int(token[2:])
                return None

            def legend_rank(item):
                handle, label = item
                if "(AMBIENT)" in label.upper():
                    return (0, 0, label)
                num = channel_number(label)
                if num is not None:
                    return (1, num, label)
                return (2, 0, label)

            ordered = sorted(zip(handles, labels), key=legend_rank)
            self.ax.legend(
                [handle for handle, _ in ordered],
                [label for _, label in ordered],
                loc="upper center",
                bbox_to_anchor=(0.5, -0.18),
                ncol=4,
                fontsize=8,
                frameon=True,
                framealpha=0.9,
            )
        self.ax.set_title("Temperature Profile vs Time", fontsize=10, fontweight="bold", pad=28)
        self.fig.tight_layout()

    def reset_for_new_test(
        self,
        ambient_ch: str,
        uut_labels: Dict[str, str],
        use_chamber: bool,
        chamber_sp: float,
    ) -> None:
        self._ambient_ch = ambient_ch
        self._uut_labels = dict(uut_labels)
        self._times_min = []
        self._amb_vals = []
        self._uut_vals = {ch: [] for ch in uut_labels}
        self._lines = {}
        self._power_vline = None

        self.var_amb_init.set("-- °C")
        self.var_chamber.set(f"-- °C (SP: {chamber_sp:.1f})" if use_chamber else "OFF (Bench)")
        self.var_psu.set("0.00 V | 0.000 A\n0.00 W")
        self.var_res.set("R_init: --\nR_live: -- (ΔR: --)")
        self.var_peak.set("-- °C\nRate: -- °C/hr")

        for item in self.tree.get_children():
            self.tree.delete(item)

        self._init_empty_axes()
        sorted_uut_items = sorted(
            uut_labels.items(),
            key=lambda item: int(item[0][2:])
            if item[0].upper().startswith("CH") and item[0][2:].isdigit()
            else 999,
        )
        amb_line, = self.ax.plot(
            [], [],
            label=f"{ambient_ch} (Ambient)",
            color="#7F8C8D",
            linewidth=1.4,
            zorder=2,
        )
        self._lines["AMBIENT"] = amb_line
        for idx, (ch, lbl) in enumerate(sorted_uut_items):
            line, = self.ax.plot(
                [], [],
                label=f"{ch} ({lbl})",
                color=self.COLORS[idx % len(self.COLORS)],
                linewidth=1.8,
                zorder=3,
            )
            self._lines[ch] = line

        if use_chamber:
            self._setpoint_line = self.ax.axhline(
                chamber_sp, linestyle="--", color="#2E86C1", linewidth=1.2, label=f"Setpoint ({chamber_sp:.1f}°C)"
            )
        self._update_legend()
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

    def update_init_ambient(self, temp_c: float) -> None:
        self.var_amb_init.set(f"{temp_c:.2f} °C\n({self._ambient_ch})")

    def update_r_initial(self, r_init: float) -> None:
        self.var_res.set(f"R_init: {r_init:.4f} Ω\nR_live: -- (ΔR: --)")

    def update_sample(self, rec: SampleRecord, r_initial: Optional[float]) -> None:
        # 1. Update KPI Cards
        if rec.chamber_temp_c is not None:
            self.var_chamber.set(f"{rec.chamber_temp_c:.1f} °C")
        self.var_psu.set(f"{rec.voltage_v:.2f} V | {rec.current_a:.3f} A\n{rec.power_w:.2f} W")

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
        self._amb_vals.append(rec.ambient_temp_c)
        self._lines["AMBIENT"].set_data(self._times_min, self._amb_vals)
        for ch in self._uut_vals:
            self._uut_vals[ch].append(rec.uut_temps_c.get(ch))
            if ch in self._lines:
                self._lines[ch].set_data(self._times_min, self._uut_vals[ch])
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

    def append_log(self, timestamp: str, tag: str, message: str, level: str = "INFO") -> None:
        line = f"{timestamp} [{tag}] {message}\n"
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", line, level if level in ("INFO", "WARNING", "ERROR") else "INFO")
        self._log_count += 1
        # Rolling window cap: max 500 lines
        if self._log_count > self.MAX_LOG_LINES:
            self.txt_log.delete("1.0", "2.0")
            self._log_count -= 1
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def clear_log(self) -> None:
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")
        self._log_count = 0

    def toggle_log_expand(self) -> None:
        self._log_expanded = not self._log_expanded
        self.txt_log.configure(height=12 if self._log_expanded else 4)
        self.btn_expand.configure(text="v Collapse" if self._log_expanded else "^ Expand")

    def set_report_preview(self, text: str) -> None:
        self.txt_report.configure(state="normal")
        self.txt_report.delete("1.0", "end")
        self.txt_report.insert("1.0", text)
        self.txt_report.configure(state="disabled")
