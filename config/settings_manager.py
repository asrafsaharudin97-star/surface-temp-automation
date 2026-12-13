import copy
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional


def get_app_root() -> Path:
    """Returns directory where executable or main.py resides (PyInstaller safe)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


DEFAULT_SETTINGS: Dict[str, Any] = {   'version': '3.29',
    'simulation_mode': True,
    'report_dir': 'reports',
    'metadata': {'sample_id': '', 'tester': '', 'notes': ''},
    'chamber': {   'use_chamber': True,
                   'model': 'ESPEC SH-242',
                   'gpib_address': 'GPIB0::1::INSTR',
                   'setpoint_c': 40.0,
                   'soak_time_min': 60,
                   'arrival_tolerance_c': 2.0,
                   'post_test_action': 'OFF'},
    'psu': {   'model': 'Keysight E3633A',
               'gpib_address': 'GPIB0::5::INSTR',
               'channel': 'OUT1',
               'ovp_v': 25.0,
               'ocp_a': 2.0},
    'datalogger': {   'model': 'Yokogawa GP10',
                      'ip_address': '192.168.0.10',
                      'port': 34318,
                      'auto_sense_channels': True,
                      'scan_max_channels': 20,
                      'ambient_channel': 'CH01',
                      'uut_channels': {'CH02': 'UUT 1'}},
    'power_meter': {   'use_power_meter': False,
                       'model': 'Yokogawa WT310E',
                       'gpib_address': 'GPIB0::3::INSTR'},
    'test_params': {   'power_mode': 'CP',
                       'target_power_w': 12.5,
                       'target_voltage_v': 10.0,
                       'multi_step_enabled': False,
                       'steps': [5.0, 10.0, 15.0],
                       'sense_pulse_v': 1.0,
                       'sense_pulse_s': 3.0,
                       'grace_period_s': 5.0,
                       'sampling_interval_s': 10.0,
                       'comm_retry_count': 3,
                       'stability_rate_c_per_hr': 1.0,
                       'stability_hold_min': 60,
                       'max_timeout_min': 180,
                       'max_temp_cutoff_c': 130.0}}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


def _sanitize_channel_settings(settings: Dict[str, Any]) -> None:
    dl_cfg = settings.setdefault("datalogger", {})
    dl_cfg["ambient_channel"] = "CH01"
    uut_channels = dl_cfg.get("uut_channels")
    if not isinstance(uut_channels, dict):
        uut_channels = {}
    cleaned = {
        str(ch).upper(): str(label).strip()
        for ch, label in uut_channels.items()
        if str(ch).upper() != "CH01" and str(label).strip()
    }
    dl_cfg["uut_channels"] = cleaned or {"CH02": "UUT 1"}


class SettingsManager:
    """Loads and atomically overwrites config/settings.json (~3 KB constant size)."""

    def __init__(self, settings_path: Optional[Path] = None):
        if settings_path is None:
            self.path = get_app_root() / "config" / "settings.json"
        else:
            self.path = Path(settings_path)
        self.data: Dict[str, Any] = copy.deepcopy(DEFAULT_SETTINGS)
        self.load()

    def load(self) -> Dict[str, Any]:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                self.data = _deep_merge(DEFAULT_SETTINGS, raw)
            except Exception:
                self.data = copy.deepcopy(DEFAULT_SETTINGS)
        else:
            self.save()
        _sanitize_channel_settings(self.data)
        return self.data

    def save(self) -> None:
        _sanitize_channel_settings(self.data)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(self.data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, self.path)

    def get_report_dir(self) -> Path:
        rep = Path(self.data.get("report_dir", "reports"))
        if not rep.is_absolute():
            rep = get_app_root() / rep
        rep.mkdir(parents=True, exist_ok=True)
        return rep
