# CODEMAP — Surface Temperature Test Automation

## 1. Project Folder Structure

```text
surface-temp-automation/
├── main.py                        # Desktop app entrypoint; launches Tkinter root & SurfaceTempDashboardApp
├── build_exe.bat                  # Windows batch script to package app via PyInstaller
├── surface_temp_automation.spec   # PyInstaller build spec for standalone executable
├── requirements.txt               # Python package dependencies
├── README.md                      # Project overview and usage instructions
├── config/                        # Settings persistence & defaults (settings_manager.py, settings.json)
├── core/                          # Test orchestration engine, CP/CV controllers, safety monitor, models & guard
├── drivers/                       # Instrument drivers (PSU, Datalogger LAN, Chamber, Power Meter) & LabSimulator
├── reporting/                     # Streamed CSV, PNG/TXT export, and shared Matplotlib plot helpers
├── reports/                       # Output directory for generated test reports (CSV, PNG, TXT)
├── ui/                            # Tkinter desktop GUI (dashboard, setup/monitoring panels, dialogs, widgets)
└── tests/                         # Integration, stress & bugfix unit tests
```

## 2. End-to-End Data & Control Flow

```text
+-------------------------------------------------------------------------+
| UI Layer (ui/)                                                          |
|  SurfaceTempDashboardApp                                                |
|   ├── SetupPanel / ChannelConfigDialog  <──>  SettingsManager (config/) |
|   └── MonitoringPanel (live plots, timers, logs, report preview)        |
+-----------------------------------+-------------------------------------+
                                    | start / connect / e-stop
                                    v  (queue events back to UI)
+-------------------------------------------------------------------------+
| Core Layer (core/)                                                      |
|  SurfaceTempTestEngine (_run_sequence)                                  |
|   ├── CPController / CVController  (target power/voltage regulation)    |
|   ├── SafetyMonitor                (burn, TC open/detached, interlocks) |
|   ├── SystemGuard                  (keep-awake & emergency shutdowns)   |
|   └── Models                       (SampleRecord, SafetyEvent, Summary) |
+-----------------------------------+-------------------------------------+
                                    | commands & 10s polling
                                    v
+-------------------------------------------------------------------------+
| Drivers Layer (drivers/)                                                |
|  KeysightPSU | YokogawaDataloggerLAN | ChamberSH242/PDL3J | PowerMeter  |
|                         └── simulation=True ──> LabSimulator            |
+-----------------------------------+-------------------------------------+
                                    | SampleRecord & TestSummary
                                    v
+-------------------------------------------------------------------------+
| Reporting Layer (reporting/)                                            |
|  ReportExporter -> CSV (streamed), PNG graph, TXT report -> reports/    |
+-------------------------------------------------------------------------+
```

## 3. Key Classes & Functions by Layer

| Layer | File | Key Classes / Functions | Responsibility |
| :--- | :--- | :--- | :--- |
| **Root** | `main.py` | `main()` | Initializes Tk root and starts `SurfaceTempDashboardApp` |
| **Root** | `build_exe.bat`, `surface_temp_automation.spec` | — | PyInstaller packaging configuration for Windows executable |
| **Config** | `config/settings_manager.py` | `SettingsManager` (`load`, `save`, `get_report_dir`), `sanitize_channel_settings()`, `validate_settings()`, `get_app_root()`, `_deep_merge()` | Loads/merges/persists `settings.json`, sanitizes TC channels, and centrally validates settings |
| **Core** | `core/test_engine.py` | `SurfaceTempTestEngine` (`build_drivers`, `disconnect_all`, `connect_and_verify`, `start`, `run_blocking`, `emergency_stop`, `_run_sequence`) | Runs full test lifecycle (soak, sense pulse, multi-step power, sampling, stability, export) |
| **Core** | `core/cp_controller.py` | `CPController` (`calculate_v_start`, `start_step`, `update`) | Constant-Power closed-loop voltage stepping & compliance handling |
| **Core** | `core/cv_controller.py` | `CVController` (`start_step`, `update`) | Constant-Voltage step control & compliance checking |
| **Core** | `core/safety_monitor.py` | `SafetyMonitor` (`reset_for_step`, `evaluate`) | Evaluates burn, TC open, TC detached, and over-temperature safety rules |
| **Core** | `core/system_guard.py` | `SystemGuard` (`register_emergency_shutdown`, `enable_keep_awake`, `disable_keep_awake`, `trigger_emergency_shutdowns`), `play_alarm()` | Prevents OS sleep, triggers emergency `OUTP OFF` callbacks, plays alarms |
| **Core** | `core/models.py` | `SampleRecord`, `SafetyEvent`, `TestSummary` | Dataclasses for telemetry samples, safety alerts, and run summaries |
| **Drivers** | `drivers/psu_driver.py` | `KeysightPSU` (`connect`, `disconnect`, `configure_limits`, `set_voltage`, `output_on`, `output_off`, `measure_vip`, `is_in_compliance`, `run_sense_pulse`) | Keysight PSU control, OVP/OCP setup, V/I/P readout & sense pulse |
| **Drivers** | `drivers/datalogger_lan.py` | `YokogawaDataloggerLAN` (`connect`, `disconnect`, `_send_query`, `_parse_yokogawa_response`, `read_channels`, `auto_sense_channels`) | LAN TCP driver (port 34318) for channel reading & TC auto-sensing |
| **Drivers** | `drivers/chamber_sh242.py` | `ChamberSH242` (`connect`, `disconnect`, `set_temperature`, `start_chamber`, `start_constant_mode`, `stop_chamber`, `read_temperature`, `is_within_tolerance`, `apply_post_test_action`) | ESPEC SH-242 chamber temperature control, soak tolerance & post-test action |
| **Drivers** | `drivers/chamber_pdl3j.py` | `ChamberPDL3J` (`connect`, `disconnect`, `set_temperature`, `start_chamber`, `start_constant_mode`, `stop_chamber`, `read_temperature`, `is_within_tolerance`, `apply_post_test_action`) | ESPEC PDL-3J chamber temperature control (dual-model selection: `ESPEC SH-242`, `ESPEC PDL-3J`) |
| **Drivers** | `drivers/power_meter.py` | `YokogawaPowerMeter` (`connect`, `disconnect`, `measure_vip`) | Precision V/I/P measurements via Yokogawa power meter |
| **Drivers** | `drivers/simulator.py` | `LabSimulator` (`FAULT_SCENARIOS`, `configure_fault_scenario`, `reset`, `step_physics`, `get_current_resistance`, `get_electrical_readout`, `get_channel_temp`) | Thermal & electrical physics simulation plus scheduled fault injection |
| **Reporting** | `reporting/exporter.py` | `ReportExporter` (`open_csv_stream`, `append_sample`, `close_csv_stream`, `generate_png_graph`, `build_txt_report_text`, `finalize_reports`), `sanitize_filename()`, `format_hms()` | Streams sample CSV and generates PNG temperature/power plot & TXT summary |
| **Reporting** | `reporting/plot_helper.py` | `sort_channels`, `apply_bottom_legend`, shared Matplotlib curve colors/styles | Provides pure-Matplotlib channel ordering and consistent live/export graph styling |
| **UI** | `ui/dashboard.py` | `SurfaceTempDashboardApp` (`_handle_connect`, `_handle_start`, `_handle_emergency_stop`, `_dispatch_event`, `_on_sim_toggle`, `_on_close_window`) | Main window coordinating setup, Fault selector, completion/abort popups & close protection |
| **UI** | `ui/setup_panel.py` | `SetupPanel` (`apply_to_settings`, `set_running_state`, `update_connection_indicators`, `_update_power_mode_ui`, `_open_channel_dialog`, `refresh_channel_summary`) | Configuration form, per-device connection indicators, CP/CV targets & channels |
| **UI** | `ui/monitoring_panel.py` | `MonitoringPanel` (`reset_for_new_test`, `update_sample`, `mark_power_started`, `append_log`, `clear_log`, `set_report_preview`) | Live Matplotlib charts, metric cards, Data Table, Report Preview & RAM-only System Log tab |
| **UI** | `ui/channel_dialog.py` | `ChannelConfigDialog` (`_build_ui`, `_save`) | Modal dialog to map ambient and UUT thermocouple channels |
| **UI** | `ui/widgets.py` | `SafeCombobox`, `ToolTip`, `block_mousewheel()` | Scroll-safe combobox & lightweight hover tooltip helpers |
| **Tests** | `tests/test_integration_and_stress.py` | `TestSurfaceTempAutomationV329` (`test_01`..`test_09`), `make_settings()` | End-to-end integration, safety interlock & 12-hour stress tests |
| **Tests** | `tests/test_bugfixes.py` | `TestDataloggerMultiPacket` | Unit test for multi-packet LAN `_send_query` |

## 4. State Machine

```text
IDLE -> RUNNING -> COMPLETED
              \-> ABORTED (TC_OPEN | COMPONENT_BURN | TC_DETACHED | SYSTEM_ERROR)
              \-> EMERGENCY STOP (TESTER)
```

UI control buttons:
- `START TEST`
- `EMERGENCY STOP`

`TC_DETACHED` is a mandatory `AUTO-ABORT`: send `OUTP OFF`, trigger the alarm, and finalize `.csv` / `.png` / `.txt` evidence reports. There is no `PAUSED` state or pause/resume control.
