import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.test_engine import SurfaceTempTestEngine
from drivers.datalogger_lan import YokogawaDataloggerLAN
from drivers.simulator import LabSimulator
from tests.test_integration_and_stress import make_settings


class TestDataloggerMultiPacket(unittest.TestCase):
    def test_send_query_accumulates_until_en(self):
        packets = [
            b"EA\r\n",
            b"N 001 TC 25.10\r\n",
            b"N 002 TC 31.4",
            b"5\r\nN 003 TC 40.00\r\n",
            b"EN\r\n",
        ]
        sock = mock.MagicMock()
        sock.recv.side_effect = packets + [AssertionError("read past EN")]
        dl = YokogawaDataloggerLAN(simulation=False)
        dl._sock = sock
        dl.connected = True

        raw = dl._send_query("FData,0,0001,0003")
        self.assertTrue(raw.endswith("EN\r\n"))
        self.assertEqual(sock.recv.call_count, len(packets))
        parsed = dl._parse_yokogawa_response(raw)
        self.assertEqual(parsed, {"CH01": 25.10, "CH02": 31.45, "CH03": 40.00})


class TestPauseDoesNotConsumeTimeout(unittest.TestCase):
    def test_pause_time_excluded_from_max_timeout(self):
        timeout_s, pause_s = 600.0, 300.0
        s = make_settings(
            chamber={"use_chamber": False},
            test_params={"stability_hold_min": 999, "max_timeout_min": timeout_s / 60.0},
        )
        sim = LabSimulator(r_initial_ohm=10.0, noise_enabled=False)
        st = {"t0": None, "pause_at": None, "resumed": False, "last": 0.0}

        def on_event(evt, payload):
            if evt == "power_started":
                st["t0"] = payload
            elif evt == "sample" and st["t0"] is not None:
                el = payload["record"].elapsed_s
                st["last"] = el
                if st["pause_at"] is None and el >= st["t0"] + 60.0:
                    engine.toggle_pause()
                    st["pause_at"] = el
                elif not st["resumed"] and st["pause_at"] is not None and el >= st["pause_at"] + pause_s:
                    engine.resume()
                    st["resumed"] = True

        with tempfile.TemporaryDirectory() as d:
            engine = SurfaceTempTestEngine(s, Path(d), on_event=on_event, simulator=sim, fast_mode=True)
            summary = engine.run_blocking()

        self.assertTrue(st["resumed"])
        self.assertTrue(summary.termination_status.startswith("COMPLETED"))
        step_wall = st["last"] - st["t0"]
        self.assertGreaterEqual(step_wall, timeout_s + pause_s - 20.0)
        self.assertLess(step_wall, timeout_s + pause_s + 60.0)


if __name__ == "__main__":
    unittest.main()
