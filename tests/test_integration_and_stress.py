import copy
import csv
import tempfile
import time
import tracemalloc
import unittest
from pathlib import Path

from config.settings_manager import DEFAULT_SETTINGS
from core.cp_controller import CPController
from core.test_engine import SurfaceTempTestEngine
from drivers.simulator import LabSimulator


def make_settings(**overrides):
    s = copy.deepcopy(DEFAULT_SETTINGS)
    s["simulation_mode"] = True
    s["metadata"]["sample_id"] = "R7Ex-Proto01"
    s["metadata"]["tester"] = "Asraf"
    s["metadata"]["notes"] = "Automated v3.29 verification"
    s["chamber"]["soak_time_min"] = 2
    s["test_params"]["stability_hold_min"] = 5
    s["test_params"]["max_timeout_min"] = 180
    for k, v in overrides.items():
        if isinstance(v, dict) and k in s:
            s[k].update(v)
        else:
            s[k] = v
    return s


class TestSurfaceTempAutomationV329(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.report_dir = Path(self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_01_auto_sense_and_default_port_34318(self):
        s = make_settings()
        self.assertEqual(s["datalogger"]["port"], 34318)
        sim = LabSimulator(noise_enabled=False)
        sim.active_channels = ["CH01", "CH02", "CH03", "CH04"]
        engine = SurfaceTempTestEngine(s, self.report_dir, simulator=sim, fast_mode=True)
        info = engine.connect_and_verify()
        self.assertIn("auto_sense", info)
        self.assertEqual(s["datalogger"]["ambient_channel"], "CH01")
        self.assertEqual(list(s["datalogger"]["uut_channels"].keys()), ["CH02", "CH03", "CH04"])

    def test_manual_channels_are_retained_on_connect(self):
        s = make_settings()
        s["datalogger"]["auto_sense_channels"] = False
        s["datalogger"]["ambient_channel"] = "CH01"
        s["datalogger"]["uut_channels"] = {"CH03": "Custom C", "CH04": "Custom D"}
        sim = LabSimulator(noise_enabled=False)
        sim.active_channels = ["CH01", "CH02", "CH03", "CH04"]
        engine = SurfaceTempTestEngine(s, self.report_dir, simulator=sim, fast_mode=True)

        info = engine.connect_and_verify()

        self.assertTrue(info["manual_channels"])
        self.assertEqual(s["datalogger"]["ambient_channel"], "CH01")
        self.assertEqual(s["datalogger"]["uut_channels"], {"CH03": "Custom C", "CH04": "Custom D"})

    def test_default_simulator_and_invalid_channel_guard(self):
        sim = LabSimulator(noise_enabled=False)
        self.assertEqual(sim.active_channels, ["CH01", "CH02"])
        self.assertEqual(list(sim.uut_temps_c.keys()), ["CH02"])

        s = make_settings(
            chamber={"use_chamber": False},
            datalogger={
                "auto_sense_channels": False,
                "ambient_channel": "CH01",
                "uut_channels": {"CH01": "Ambient", "CH02": "UUT 1"},
            },
        )
        engine = SurfaceTempTestEngine(s, self.report_dir, simulator=sim, fast_mode=True)
        summary = engine.run_blocking()

        self.assertIn("CH01", summary.termination_status)
        self.assertFalse(engine.psu.is_output_on)

    def test_02_normal_cp_sequence_and_excel_free_reports(self):
        s = make_settings()
        sim = LabSimulator(r_initial_ohm=10.0, ambient_c=25.0, noise_enabled=False)
        engine = SurfaceTempTestEngine(s, self.report_dir, simulator=sim, fast_mode=True)
        summary = engine.run_blocking()

        self.assertEqual(summary.termination_status, "COMPLETED")
        self.assertAlmostEqual(summary.r_initial_ohm, 10.0, delta=0.15)
        self.assertIsNotNone(summary.r_final_ohm)
        self.assertGreater(summary.r_final_ohm, summary.r_initial_ohm)
        self.assertGreater(summary.delta_r_pct, 0.0)

        # Verify all 3 output files exist & naming convention
        csv_p, png_p, txt_p = Path(summary.csv_path), Path(summary.png_path), Path(summary.txt_path)
        self.assertTrue(csv_p.exists() and csv_p.stat().st_size > 200)
        self.assertTrue(png_p.exists() and png_p.stat().st_size > 5000)
        self.assertTrue(txt_p.exists())
        self.assertIn("R7Ex-Proto01", txt_p.name)

        txt = txt_p.read_text(encoding="utf-8")
        self.assertIn("Tester             : Asraf", txt)
        self.assertIn("Sample ID          : R7Ex-Proto01", txt)
        # Strictly NO Pass/Fail criteria labels
        self.assertNotIn("PASS", txt.upper())
        self.assertNotIn("FAIL", txt.upper())
        self.assertFalse(engine.psu.is_output_on)

    def test_03_cp_smart_vstart_and_option_a_compliance(self):
        # V_start = sqrt(12.5 * 10.0) = 11.1803V
        v_ideal = CPController.calculate_v_start(12.5, 10.0)
        self.assertAlmostEqual(v_ideal, 11.1803, places=3)

        # Force high resistance so required V > OVP (15V) -> Option A must warn & continue normally
        s = make_settings(
            chamber={"use_chamber": False},
            psu={"ovp_v": 15.0, "ocp_a": 2.0},
            test_params={"target_power_w": 12.5, "stability_hold_min": 3, "max_timeout_min": 60},
        )
        sim = LabSimulator(r_initial_ohm=10.0, ambient_c=25.0, noise_enabled=False)

        def on_event(evt, payload):
            if evt == "sample" and payload["record"].elapsed_s >= 30.0:
                sim.fault_mode = "high_r_compliance"

        engine = SurfaceTempTestEngine(s, self.report_dir, on_event=on_event, simulator=sim, fast_mode=True)
        summary = engine.run_blocking()

        self.assertTrue(summary.termination_status.startswith("COMPLETED"))
        self.assertTrue(any("PSU Compliance Reached" in w for w in summary.compliance_warnings))
        self.assertFalse(engine.psu.is_output_on)

    def test_04_cv_multistep_mode(self):
        s = make_settings(
            chamber={"use_chamber": False},
            test_params={
                "power_mode": "CV",
                "multi_step_enabled": True,
                "steps": [5.0, 8.0],
                "stability_hold_min": 3,
                "max_timeout_min": 60,
            },
        )
        sim = LabSimulator(r_initial_ohm=10.0, noise_enabled=False)
        engine = SurfaceTempTestEngine(s, self.report_dir, simulator=sim, fast_mode=True)
        summary = engine.run_blocking()

        self.assertEqual(summary.termination_status, "COMPLETED")
        self.assertEqual(summary.target_steps, [5.0, 8.0])
        self.assertFalse(engine.psu.is_output_on)

    def test_05_mandatory_component_burn_auto_abort(self):
        s = make_settings(chamber={"use_chamber": False})
        sim = LabSimulator(r_initial_ohm=10.0, noise_enabled=False)

        def on_event(evt, payload):
            if evt == "sample" and payload["record"].elapsed_s >= 30.0:
                sim.fault_mode = "burn_open"

        engine = SurfaceTempTestEngine(s, self.report_dir, on_event=on_event, simulator=sim, fast_mode=True)
        summary = engine.run_blocking()

        self.assertEqual(summary.termination_status, "ABORTED - COMPONENT_BURN")
        self.assertFalse(engine.psu.is_output_on)
        self.assertTrue(Path(summary.txt_path).exists())

    def test_06_mandatory_tc_open_auto_abort(self):
        s = make_settings(chamber={"use_chamber": False})
        sim = LabSimulator(r_initial_ohm=10.0, noise_enabled=False)

        def on_event(evt, payload):
            if evt == "sample" and payload["record"].elapsed_s >= 25.0:
                sim.fault_mode = "tc_open"

        engine = SurfaceTempTestEngine(s, self.report_dir, on_event=on_event, simulator=sim, fast_mode=True)
        summary = engine.run_blocking()

        self.assertEqual(summary.termination_status, "ABORTED - TC_OPEN")
        self.assertFalse(engine.psu.is_output_on)

    def test_07_mandatory_tc_detached_auto_abort_outp_off(self):
        s = make_settings(
            chamber={"use_chamber": False},
            test_params={"stability_hold_min": 3, "max_timeout_min": 60},
        )
        sim = LabSimulator(r_initial_ohm=10.0, noise_enabled=False)
        alerts = []

        def on_event(evt, payload):
            if evt == "sample":
                el = payload["record"].elapsed_s
                if 200.0 <= el < 220.0:
                    sim.fault_mode = "tc_detached"
            elif evt == "alert" and payload["code"] == "TC_DETACHED":
                alerts.append(payload)

        engine = SurfaceTempTestEngine(s, self.report_dir, on_event=on_event, simulator=sim, fast_mode=True)
        summary = engine.run_blocking()

        self.assertTrue(len(alerts) >= 1)
        self.assertEqual(alerts[0]["severity"], "ABORT")
        self.assertEqual(summary.termination_status, "ABORTED - TC_DETACHED")
        self.assertFalse(engine.psu.is_output_on)
        self.assertTrue(Path(summary.csv_path).exists())
        self.assertTrue(Path(summary.png_path).exists())
        self.assertTrue(Path(summary.txt_path).exists())

    def test_08_emergency_stop_tester(self):
        s = make_settings(chamber={"use_chamber": False})
        sim = LabSimulator(r_initial_ohm=10.0, noise_enabled=False)

        def on_event(evt, payload):
            if evt == "sample" and payload["record"].elapsed_s >= 40.0:
                engine.emergency_stop()

        engine = SurfaceTempTestEngine(s, self.report_dir, on_event=on_event, simulator=sim, fast_mode=True)
        summary = engine.run_blocking()

        self.assertEqual(summary.termination_status, "EMERGENCY STOP (TESTER)")
        self.assertFalse(engine.psu.is_output_on)

    def test_09_12_hour_stress_test_4320_samples(self):
        """Phase 4 Done Criteria: 12-hour Multi-Step stress test (~4,320 samples)."""
        s = make_settings(
            chamber={"use_chamber": False},
            test_params={
                "power_mode": "CP",
                "multi_step_enabled": True,
                "steps": [5.0, 8.0, 10.0, 12.0],
                "sampling_interval_s": 10.0,
                "stability_hold_min": 999,  # Force full timeout per step (4 x 3 hr = 12 hr)
                "max_timeout_min": 180,
            },
        )
        sim = LabSimulator(r_initial_ohm=10.0, noise_enabled=False)

        tracemalloc.start()
        t0 = time.perf_counter()
        engine = SurfaceTempTestEngine(s, self.report_dir, simulator=sim, fast_mode=True)
        summary = engine.run_blocking()
        elapsed_wall = time.perf_counter() - t0
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        with open(summary.csv_path, encoding="utf-8") as f:
            row_count = sum(1 for _ in csv.reader(f)) - 1  # Exclude header

        self.assertGreaterEqual(row_count, 4320)
        self.assertTrue(Path(summary.png_path).exists())
        self.assertTrue(Path(summary.txt_path).exists())
        # Verify memory remains very low (< 25 MB Python peak)
        self.assertLess(peak_bytes / (1024 * 1024), 25.0)
        print(
            f"[STRESS 12h] Rows={row_count}, PeakPyRAM={peak_bytes/(1024*1024):.2f} MB, "
            f"WallTime={elapsed_wall:.2f}s"
        )


if __name__ == "__main__":
    unittest.main()
