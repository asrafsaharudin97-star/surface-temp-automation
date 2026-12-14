from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class SampleRecord:
    timestamp: str
    elapsed_s: float
    phase: str
    step_index: int
    step_total: int
    chamber_temp_c: Optional[float]
    ambient_temp_c: Optional[float]
    uut_temps_c: Dict[str, Optional[float]]
    voltage_v: float
    current_a: float
    power_w: float
    resistance_ohm: Optional[float]
    peak_uut_c: Optional[float]
    peak_uut_ch: str
    max_rate_c_per_hr: Optional[float]
    notes: str = ""


@dataclass
class SafetyEvent:
    severity: str       # "ABORT", "WARNING"
    code: str           # "COMPONENT_BURN", "TC_OPEN", "TC_DETACHED", "NO_TEMP_RISE", "PSU_COMPLIANCE"
    message: str
    channel: str = ""


@dataclass
class TestSummary:
    sample_id: str
    tester: str
    notes: str
    start_time: str
    end_time: str
    total_duration_s: float
    termination_status: str
    power_mode: str
    target_steps: List[float]
    chamber_used: bool
    chamber_setpoint_c: float
    chamber_soak_min: float
    post_test_action: str
    ambient_init_c: Optional[float]
    r_initial_ohm: Optional[float]
    r_final_ohm: Optional[float]
    delta_r_pct: Optional[float]
    ambient_channel: str
    uut_labels: Dict[str, str]
    final_uut_temps_c: Dict[str, Optional[float]] = field(default_factory=dict)
    peak_uut_temps_c: Dict[str, float] = field(default_factory=dict)
    final_rates_c_per_hr: Dict[str, Optional[float]] = field(default_factory=dict)
    compliance_warnings: List[str] = field(default_factory=list)
    safety_events: List[str] = field(default_factory=list)
    csv_path: str = ""
    png_path: str = ""
    txt_path: str = ""
    power_injection_elapsed_s: Optional[float] = None
    step_markers: List[Tuple[float, int, float, str]] = field(default_factory=list)
