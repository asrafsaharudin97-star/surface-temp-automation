import socket
import time
from typing import Dict, List, Optional, Tuple
from drivers.simulator import LabSimulator


class YokogawaDataloggerLAN:
    """LAN Driver for Yokogawa GP10 / GP20 / DX220 (Default Port: 34318)."""

    SUPPORTED_MODELS = ("Yokogawa GP10", "Yokogawa GP20", "Yokogawa DX220")
    INVALID_TOKENS = ("SKIP", "OVER", "+OVER", "-OVER", "BURNOUT", "ERROR", "NAN")

    def __init__(
        self,
        model: str = "Yokogawa GP10",
        ip_address: str = "192.168.0.10",
        port: int = 34318,
        simulation: bool = False,
        simulator: Optional[LabSimulator] = None,
        retry_count: int = 3,
        timeout_s: float = 4.0,
    ):
        self.model = model
        self.ip_address = ip_address
        self.port = int(port)
        self.simulation = simulation
        self.simulator = simulator or LabSimulator()
        self.retry_count = max(1, int(retry_count))
        self.timeout_s = timeout_s
        self._sock: Optional[socket.socket] = None
        self.connected = False

    def connect(self) -> str:
        if self.simulation:
            self.connected = True
            return f"{self.model},SIMULATED ({self.ip_address}:{self.port})"

        self.disconnect()
        try:
            self._sock = socket.create_connection((self.ip_address, self.port), timeout=self.timeout_s)
            self._sock.settimeout(self.timeout_s)
            self.connected = True
            return f"{self.model} Connected ({self.ip_address}:{self.port})"
        except Exception:
            self.disconnect()
            raise

    def disconnect(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
        self._sock = None
        self.connected = False

    def _send_query(self, cmd: str) -> str:
        last_err = None
        for _ in range(self.retry_count):
            try:
                if self._sock is None:
                    self.connect()
                self._sock.sendall((cmd.strip() + "\r\n").encode("ascii"))
                buf = b""
                while True:
                    try:
                        data = self._sock.recv(4096)
                    except socket.timeout:
                        if not buf:
                            raise
                        break
                    if not data:
                        if not buf:
                            raise ConnectionError("Datalogger closed connection unexpectedly")
                        break
                    buf += data
                    if b"EN\r\n" in buf:
                        break
                return buf.decode("ascii", errors="ignore")
            except Exception as exc:
                last_err = exc
                self.disconnect()
                time.sleep(0.3)
        raise ConnectionError(f"Datalogger LAN failed after {self.retry_count} attempts: {last_err}")

    @staticmethod
    def _parse_yokogawa_response(raw_text: str) -> Dict[str, Optional[float]]:
        readings: Dict[str, Optional[float]] = {}
        for line in raw_text.splitlines():
            parts = line.strip().split()
            if len(parts) < 4:
                continue
            status = parts[0].upper()
            ch_num = parts[1]
            val_str = parts[-1].upper()

            if not ch_num.isdigit():
                continue
            ch_key = f"CH{int(ch_num):02d}"

            if status in ("B", "S", "O", "E") or any(
                tok in val_str for tok in YokogawaDataloggerLAN.INVALID_TOKENS
            ):
                readings[ch_key] = None
                continue

            try:
                val = float(val_str)
                if -200.0 <= val <= 1300.0 and abs(val) < 9000.0:
                    readings[ch_key] = round(val, 2)
                else:
                    readings[ch_key] = None
            except ValueError:
                readings[ch_key] = None

        return readings

    def read_channels(self, channels: List[str]) -> Dict[str, Optional[float]]:
        if self.simulation:
            self.simulator.step_physics()
            if self.simulator.fault_mode == "comm_error":
                raise ConnectionError("Comm Error: Datalogger LAN communication lost (simulated)")
            return {ch: self.simulator.get_channel_temp(ch) for ch in channels}

        if not channels:
            return {}

        nums = sorted(int(ch.upper().replace("CH", "")) for ch in channels)
        start_ch = f"{nums[0]:04d}"
        end_ch = f"{nums[-1]:04d}"
        cmd = f"FData,0,{start_ch},{end_ch}"
        raw = self._send_query(cmd)
        parsed = self._parse_yokogawa_response(raw)
        return {ch: parsed.get(ch, None) for ch in channels}

    def auto_sense_channels(self, max_channels: int = 20) -> Tuple[Optional[str], Dict[str, str]]:
        """
        Auto-Sense Channel (v3.25+):
        Scans CH01..CHxx, detects active TCs with valid readings,
        assigns 1st active channel as Ambient and remaining as UUT 1, UUT 2...
        """
        if self.simulation:
            active = list(self.simulator.active_channels)
        else:
            all_chs = [f"CH{i:02d}" for i in range(1, max_channels + 1)]
            readings = self.read_channels(all_chs)
            active = [ch for ch in all_chs if readings.get(ch) is not None]

        if not active:
            return None, {}

        ambient_ch = active[0]
        uut_map = {ch: f"UUT {idx}" for idx, ch in enumerate(active[1:], start=1)}
        return ambient_ch, uut_map
