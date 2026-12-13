from typing import Optional, Union

from drivers.simulator import LabSimulator
from drivers.chamber_sh242 import ChamberSH242
from drivers.chamber_pdl3j import ChamberPDL3J
from drivers.psu_driver import KeysightPSU
from drivers.datalogger_lan import YokogawaDataloggerLAN
from drivers.power_meter import YokogawaPowerMeter

SUPPORTED_CHAMBER_MODELS = ("ESPEC SH-242", "ESPEC PDL-3J")


def create_chamber_driver(
    model: str = "ESPEC SH-242",
    gpib_address: str = "GPIB0::1::INSTR",
    simulation: bool = False,
    simulator: Optional[LabSimulator] = None,
    retry_count: int = 3,
) -> Union[ChamberSH242, ChamberPDL3J]:
    """Factory returning the chamber driver instance for the selected model."""
    normalized = str(model or "").strip()
    if normalized == "ESPEC SH-242":
        return ChamberSH242(
            gpib_address=gpib_address,
            simulation=simulation,
            simulator=simulator,
            retry_count=retry_count,
        )
    if normalized == "ESPEC PDL-3J":
        return ChamberPDL3J(
            gpib_address=gpib_address,
            simulation=simulation,
            simulator=simulator,
            retry_count=retry_count,
        )
    raise ValueError(f"Unsupported chamber model: {model}")


__all__ = [
    "LabSimulator",
    "ChamberSH242",
    "ChamberPDL3J",
    "SUPPORTED_CHAMBER_MODELS",
    "create_chamber_driver",
    "KeysightPSU",
    "YokogawaDataloggerLAN",
    "YokogawaPowerMeter",
]
