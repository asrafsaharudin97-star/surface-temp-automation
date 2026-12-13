# Surface Temperature Test Automation (v3.29)

A Windows laboratory surface-temperature test automation system for PCs that operates **without Microsoft Excel**, with GPIB/LAN equipment control, mandatory safety protection, and `.csv`, `.png`, and `.txt` report generation.

## Main Features (v3.29)
- **Supported Hardware:**
  - **Chamber (optional):** ESPEC SH-242 (GPIB) — setpoint temperature and soak duration can be configured independently; the soak timer starts only when the temperature enters the `Setpoint ± 2.0 °C` range.
  - **PSU:** Keysight E3633A / E3648A (GPIB, `OUT1`/`OUT2`, OVP/OCP).
  - **Datalogger:** Yokogawa GP10 / GP20 / DX220 via LAN (`192.168.0.10`, default port **`34318`**) with **Auto-Sense Channel** support (the first active channel is Ambient; the remaining channels are UUT).
  - **Power Meter (optional):** Yokogawa WT series (`WT310E`, `WT310`, `WT210`, `WT500`) via GPIB.
- **Power Control and Test Sequence:**
  - Record `T_amb,init` -> Chamber soak -> **Sense pulse (`1.0 V` / `3.0 s`)** to measure `R_initial` -> Main power ON (5-second grace period).
  - Constant-voltage (CV) and constant-power (CP) logic are separated (default: *Single-Stage*, optional: *Multi-Step*). CP mode uses `V_start = sqrt(P_target * R_initial)` with 90% soft-start and **Option A** for saturation limits (compliance): remain at the OVP/OCP limit, record a warning, and continue until normal completion.
  - 10-second sampling (`3x retry`), stability requirement of `<= ±1.0 °C/hour` for a full hour, maximum timeout of 3 hours per phase, and record `R_final` and `Delta R%` before `OUTP OFF`.
- **Mandatory Safety (Active 100% in the Background):**
  - **Component Burn** and **TC Open/Burn:** Automatic abort (`OUTP OFF`), audio/visual alarms, and evidence report saving.
  - **TC Detached:** Automatic pause (PSU remains ON), plus audio alarms and a popup prompting the tester to reconnect the TC and press `RESUME`.
  - **System Failsafe:** Prevent window closure (`X`) while a test is active, `atexit` `OUTP OFF`, and Windows keep-awake using `SetThreadExecutionState`.
- **Reports Without Excel:**
  - File names: `YYYYMMDD_HHMMSS_<SampleID>.csv / .png / .txt`, including `Sample ID`, `Tester`, and `Notes` metadata, with no Pass/Fail labels.

## Running the Application (Python)
```bash
pip install -r requirements.txt
python main.py
```

## Running the Integration and 12-Hour Stress Tests
```bash
python -m unittest discover -s tests -v
```

## Building the Standalone `.exe` (`--noconsole`)
Double-click **`build_exe.bat`** on a Windows PC, or run:
```bash
pyinstaller --clean surface_temp_automation.spec
```
The `.exe` file will be generated at `dist\SurfaceTempAutomation_v3.29.exe`.
