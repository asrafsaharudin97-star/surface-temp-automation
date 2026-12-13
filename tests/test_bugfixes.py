import tempfile
import unittest
from unittest import mock

from drivers.datalogger_lan import YokogawaDataloggerLAN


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




if __name__ == "__main__":
    unittest.main()
