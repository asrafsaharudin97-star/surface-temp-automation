import csv
import datetime
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from core.models import SampleRecord, TestSummary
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


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip())
    return cleaned.strip("_") or "UUT"


def format_hms(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


class ReportExporter:
    """
    Excel-free report generator (v3.29):
    - Streams/appends raw samples directly to .csv (no RAM bloat).
    - Exports high-resolution .png Temperature Profile graph.
    - Exports .txt summary with metadata (Sample ID, Tester, Notes) and NO Pass/Fail labels.
    """

    def __init__(
        self,
        report_dir: Path,
        sample_id: str,
        ambient_channel: str,
        uut_labels: Dict[str, str],
        start_dt: Optional[datetime.datetime] = None,
    ):
        self.report_dir = Path(report_dir)
        self.report_dir.mkdir(parents=True, exist_ok=True)
        self.ambient_channel = ambient_channel
        self.uut_labels = dict(uut_labels)
        self.uut_keys = list(uut_labels.keys())

        dt = start_dt or datetime.datetime.now()
        prefix = f"{dt.strftime('%Y%m%d_%H%M%S')}_{sanitize_filename(sample_id)}"
        self.csv_path = self.report_dir / f"{prefix}.csv"
        self.png_path = self.report_dir / f"{prefix}.png"
        self.txt_path = self.report_dir / f"{prefix}.txt"

        self._csv_file = None
        self._csv_writer = None

    def open_csv_stream(self) -> None:
        headers = [
            "Timestamp",
            "Elapsed_s",
            "Elapsed_HMS",
            "Phase",
            "Chamber_C",
            f"{self.ambient_channel}_Ambient_C",
        ]
        for ch in self.uut_keys:
            lbl = sanitize_filename(self.uut_labels[ch])
            headers.append(f"{ch}_{lbl}_C")
        headers.extend(["Voltage_V", "Current_A", "Power_W", "Resistance_Ohm", "Max_Rate_C_per_hr", "Notes"])

        self._csv_file = open(self.csv_path, mode="w", newline="", encoding="utf-8")
        self._csv_writer = csv.writer(self._csv_file)
        self._csv_writer.writerow(headers)
        self._csv_file.flush()

    def append_sample(self, rec: SampleRecord) -> None:
        if self._csv_writer is None:
            self.open_csv_stream()

        row = [
            rec.timestamp,
            f"{rec.elapsed_s:.1f}",
            format_hms(rec.elapsed_s),
            rec.phase,
            "" if rec.chamber_temp_c is None else f"{rec.chamber_temp_c:.2f}",
            "" if rec.ambient_temp_c is None else f"{rec.ambient_temp_c:.2f}",
        ]
        for ch in self.uut_keys:
            val = rec.uut_temps_c.get(ch)
            row.append("" if val is None else f"{val:.2f}")

        row.extend([
            f"{rec.voltage_v:.4f}",
            f"{rec.current_a:.4f}",
            f"{rec.power_w:.4f}",
            "" if rec.resistance_ohm is None else f"{rec.resistance_ohm:.4f}",
            "" if rec.max_rate_c_per_hr is None else f"{rec.max_rate_c_per_hr:.3f}",
            rec.notes,
        ])
        self._csv_writer.writerow(row)
        self._csv_file.flush()

    def close_csv_stream(self) -> None:
        if self._csv_file is not None:
            try:
                self._csv_file.flush()
                self._csv_file.close()
            except Exception:
                pass
        self._csv_file = None
        self._csv_writer = None

    def generate_png_graph(self, summary: TestSummary) -> Path:
        """Reads streamed CSV cleanly from disk and renders final PNG plot."""
        times_min: List[float] = []
        amb_series: List[Optional[float]] = []
        uut_series: Dict[str, List[Optional[float]]] = {ch: [] for ch in self.uut_keys}

        if self.csv_path.exists():
            with open(self.csv_path, mode="r", encoding="utf-8") as f:
                reader = csv.reader(f)
                header = next(reader, [])
                for row in reader:
                    if len(row) < 6 + len(self.uut_keys):
                        continue
                    try:
                        times_min.append(float(row[1]) / 60.0)
                    except ValueError:
                        continue
                    amb_series.append(float(row[5]) if row[5] != "" else None)
                    for idx, ch in enumerate(self.uut_keys):
                        raw_v = row[6 + idx]
                        uut_series[ch].append(float(raw_v) if raw_v != "" else None)

        fig, ax = plt.subplots(figsize=(10.5, 5.5), dpi=150)
        colors = UUT_COLORS

        if times_min:
            ax.plot(
                times_min,
                amb_series,
                label="CH01 (Ambient)",
                color=AMBIENT_COLOR,
                linewidth=AMBIENT_LINEWIDTH,
                zorder=AMBIENT_ZORDER,
            )

            sorted_uut_keys = [
                channel
                for channel in sort_channels(self.uut_keys)
                if channel.upper() != "CH01"
            ]
            for idx, ch in enumerate(sorted_uut_keys):
                lbl = f"{ch} ({self.uut_labels[ch]})"
                ax.plot(
                    times_min,
                    uut_series[ch],
                    label=lbl,
                    color=colors[idx % len(colors)],
                    linewidth=UUT_LINEWIDTH,
                    zorder=UUT_ZORDER,
                )

            if summary.chamber_used:
                ax.axhline(
                    summary.chamber_setpoint_c,
                    linestyle="--",
                    color="#2E86C1",
                    linewidth=1.3,
                    label=f"Chamber Setpoint ({summary.chamber_setpoint_c:.1f} °C)",
                )

            if summary.step_markers:
                for x_min, step_idx, target_val, unit in summary.step_markers:
                    if step_idx == 1:
                        ax.axvline(x_min, linestyle="--", color="#555555", linewidth=1.2, label="Power ON")
                        ax.text(
                            x_min,
                            0.97,
                            f" PSU ON / S1: {target_val:.1f}{unit}",
                            transform=ax.get_xaxis_transform(),
                            fontsize=8.5,
                            color="#333333",
                            verticalalignment="top",
                        )
                    else:
                        ax.axvline(x_min, linestyle=":", color="#7C3AED", linewidth=1.1)
                        ax.text(
                            x_min,
                            0.97,
                            f" S{step_idx}: {target_val:.1f}{unit}",
                            transform=ax.get_xaxis_transform(),
                            fontsize=8.5,
                            color="#7C3AED",
                            verticalalignment="top",
                        )
            elif summary.power_injection_elapsed_s is not None and summary.power_injection_elapsed_s > 0:
                p_min = summary.power_injection_elapsed_s / 60.0
                ax.axvline(p_min, linestyle="--", color="#555555", linewidth=1.2, label="Power ON")
                ax.text(
                    p_min,
                    0.95,
                    " Power ON",
                    transform=ax.get_xaxis_transform(),
                    fontsize=9,
                    color="#333333",
                    verticalalignment="top",
                )

        ax.set_title(
            f"Surface Temperature Profile - {summary.sample_id} ({summary.termination_status})",
            fontsize=12,
            fontweight="bold",
            pad=30,
        )
        ax.set_xlabel("Elapsed Time (Minutes)", fontsize=10)
        ax.set_ylabel("Temperature (°C)", fontsize=10)
        ax.grid(True, linestyle=":", alpha=0.6)
        apply_bottom_legend(ax, fontsize=8.5)
        fig.tight_layout()
        fig.subplots_adjust(bottom=0.24)
        fig.savefig(self.png_path, bbox_inches="tight")
        plt.close(fig)
        return self.png_path

    def build_txt_report_text(self, summary: TestSummary) -> str:
        unit = "W" if summary.power_mode == "CP" else "V"
        steps_str = ", ".join(f"{s:.2f} {unit}" for s in summary.target_steps)
        r_init_str = f"{summary.r_initial_ohm:.4f} Ohm" if summary.r_initial_ohm is not None else "N/A"
        r_fin_str = f"{summary.r_final_ohm:.4f} Ohm" if summary.r_final_ohm is not None else "N/A"
        dr_str = f"{summary.delta_r_pct:+.2f} %" if summary.delta_r_pct is not None else "N/A"
        amb_init_str = f"{summary.ambient_init_c:.2f} C" if summary.ambient_init_c is not None else "N/A"

        lines = [
            "========================================================================",
            "           SURFACE TEMPERATURE TEST SUMMARY REPORT (v3.29)",
            "========================================================================",
            f"Sample ID          : {summary.sample_id}",
            f"Tester             : {summary.tester}",
            f"Notes              : {summary.notes or '-'}",
            f"Start Time         : {summary.start_time}",
            f"End Time           : {summary.end_time}",
            f"Total Duration     : {format_hms(summary.total_duration_s)}",
            f"Termination Status : {summary.termination_status}",
            "------------------------------------------------------------------------",
            "TEST CONFIGURATION",
            "------------------------------------------------------------------------",
            f"Power Mode         : {summary.power_mode}",
            f"Target Step(s)     : {steps_str}",
            f"Chamber Enabled    : {'YES' if summary.chamber_used else 'NO (Bench Test)'}",
            f"Chamber Setpoint   : {summary.chamber_setpoint_c:.1f} C (Soak: {summary.chamber_soak_min:.0f} min)" if summary.chamber_used else "Chamber Setpoint   : N/A",
            f"Post-Test Action   : {summary.post_test_action if summary.chamber_used else 'N/A'}",
            f"Ambient Channel    : {summary.ambient_channel}",
            "------------------------------------------------------------------------",
            "KEY MEASUREMENTS",
            "------------------------------------------------------------------------",
            f"Pre-Test Ambient (T_amb,init) : {amb_init_str}",
            f"Initial Resistance (R_init)   : {r_init_str}",
            f"Final Resistance (R_final)    : {r_fin_str}",
            f"Resistance Change (Delta R%)  : {dr_str}",
            "------------------------------------------------------------------------",
            "UUT CHANNEL SUMMARY",
            "------------------------------------------------------------------------",
        ]

        for ch, lbl in summary.uut_labels.items():
            f_t = summary.final_uut_temps_c.get(ch)
            p_t = summary.peak_uut_temps_c.get(ch)
            rate = summary.final_rates_c_per_hr.get(ch)
            f_str = f"{f_t:.2f} C" if f_t is not None else "N/A"
            p_str = f"{p_t:.2f} C" if p_t is not None else "N/A"
            r_str = f"{rate:+.2f} C/hr" if rate is not None else "N/A"
            lines.append(f"  {ch} ({lbl:<12}) | Final: {f_str:<10} | Peak: {p_str:<10} | Final Rate: {r_str}")

        lines.extend([
            "------------------------------------------------------------------------",
            "COMPLIANCE & SAFETY EVENTS",
            "------------------------------------------------------------------------",
        ])
        if not summary.compliance_warnings and not summary.safety_events:
            lines.append("  None recorded.")
        else:
            for w in summary.compliance_warnings:
                lines.append(f"  - {w}")
            for e in summary.safety_events:
                lines.append(f"  - {e}")

        lines.extend([
            "------------------------------------------------------------------------",
            "GENERATED FILES",
            "------------------------------------------------------------------------",
            f"  CSV Data : {self.csv_path.name}",
            f"  Graph    : {self.png_path.name}",
            f"  Report   : {self.txt_path.name}",
            "========================================================================",
        ])
        return "\n".join(lines) + "\n"

    def finalize_reports(self, summary: TestSummary) -> Tuple[Path, Path, Path]:
        self.close_csv_stream()
        self.generate_png_graph(summary)
        txt_content = self.build_txt_report_text(summary)
        self.txt_path.write_text(txt_content, encoding="utf-8")
        return self.csv_path, self.png_path, self.txt_path
