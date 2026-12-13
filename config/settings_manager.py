import copy
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional


SUPPORTED_CHAMBER_MODELS = ("ESPEC SH-242", "ESPEC PDL-3J")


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


def sanitize_chamber_settings(settings: Dict[str, Any]) -> None:
    ch_cfg = settings.setdefault("chamber", {})
    model = str(ch_cfg.get("model", "ESPEC SH-242")).strip()
    if model not in SUPPORTED_CHAMBER_MODELS:
        model = "ESPEC SH-242"
    ch_cfg["model"] = model


def sanitize_channel_settings(settings: Dict[str, Any]) -> None:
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


def validate_settings(settings: Dict[str, Any]) -> list[str]:
    errors: list[str] = []
    dl_cfg = settings.get("datalogger", {})
    psu_cfg = settings.get("psu", {})
    tp_cfg = settings.get("test_params", {})
    ch_cfg = settings.get("chamber", {})
    pm_cfg = settings.get("power_meter", {})

    if not bool(settings.get("simulation_mode", True)):
        placeholder_addresses = ("", "No VISA found", "No IP found")
        if ch_cfg.get("use_chamber", False):
            if str(ch_cfg.get("gpib_address", "")).strip() in placeholder_addresses:
                errors.append("Chamber GPIB address is required in Live Hardware Mode.")
        if str(psu_cfg.get("gpib_address", "")).strip() in placeholder_addresses:
            errors.append("PSU GPIB address is required in Live Hardware Mode.")
        if str(dl_cfg.get("ip_address", "")).strip() in placeholder_addresses:
            errors.append("Datalogger IP address is required in Live Hardware Mode.")
        if pm_cfg.get("use_power_meter", False):
            if str(pm_cfg.get("gpib_address", "")).strip() in placeholder_addresses:
                errors.append("Power Meter GPIB address is required in Live Hardware Mode.")

    if dl_cfg.get("ambient_channel", "CH01") != "CH01":
        errors.append("Ambient channel must be CH01.")

    uut_channels = dl_cfg.get("uut_channels")
    if not isinstance(uut_channels, dict) or not uut_channels:
        errors.append("At least one UUT channel must be selected.")
    elif "CH01" in {str(ch).upper() for ch in uut_channels}:
        errors.append("CH01 cannot be used as a UUT channel.")

    seen_labels = set()
    if isinstance(uut_channels, dict):
        for label in uut_channels.values():
            normalized = str(label).strip()
            if not normalized:
                errors.append("UUT labels cannot be empty.")
                continue
            key = normalized.lower()
            if key in seen_labels:
                errors.append(f"Duplicate UUT label: {normalized}.")
            seen_labels.add(key)

    model = str(psu_cfg.get("model", "")).upper()
    channel = str(psu_cfg.get("channel", "OUT1")).upper()
    if "E3633A" in model and channel != "OUT1":
        errors.append("Single-output E3633A PSU cannot use Output 2.")

    def positive(key: str, label: str, mapping: Dict[str, Any]) -> None:
        try:
            if float(mapping.get(key, 0)) <= 0:
                errors.append(f"{label} must be > 0.")
        except (TypeError, ValueError):
            errors.append(f"{label} must be > 0.")

    positive("ovp_v", "OVP", psu_cfg)
    positive("ocp_a", "OCP", psu_cfg)
    positive("max_temp_cutoff_c", "Max Temp", tp_cfg)
    positive("max_timeout_min", "Max Timeout", tp_cfg)

    power_mode = str(tp_cfg.get("power_mode", "CP")).upper()
    if tp_cfg.get("multi_step_enabled", False):
        steps = tp_cfg.get("steps", [])
        if not steps:
            errors.append("Multi-step targets must include at least one step.")
        else:
            for target in steps:
                try:
                    if float(target) <= 0:
                        errors.append("All multi-step targets must be > 0.")
                        break
                except (TypeError, ValueError):
                    errors.append("All multi-step targets must be > 0.")
                    break
    else:
        target_key = "target_power_w" if power_mode == "CP" else "target_voltage_v"
        positive(target_key, "Target", tp_cfg)

    if ch_cfg.get("use_chamber", False):
        chamber_model = str(ch_cfg.get("model", "ESPEC SH-242")).strip()
        if chamber_model not in SUPPORTED_CHAMBER_MODELS:
            errors.append("Unsupported chamber model. Allowed: ESPEC SH-242, ESPEC PDL-3J.")
        try:
            if float(tp_cfg.get("max_temp_cutoff_c", 0)) <= float(ch_cfg.get("setpoint_c", 0)):
                errors.append("Max Temp must be greater than the chamber Setpoint.")
        except (TypeError, ValueError):
            errors.append("Max Temp must be greater than the chamber Setpoint.")
    elif str(ch_cfg.get("model", "ESPEC SH-242")).strip() not in SUPPORTED_CHAMBER_MODELS:
        errors.append("Unsupported chamber model. Allowed: ESPEC SH-242, ESPEC PDL-3J.")

    return errors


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
        sanitize_chamber_settings(self.data)
        sanitize_channel_settings(self.data)
        return self.data

    def save(self) -> None:
        sanitize_chamber_settings(self.data)
        sanitize_channel_settings(self.data)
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
