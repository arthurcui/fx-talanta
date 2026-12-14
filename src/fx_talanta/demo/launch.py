"""Restart the owner's MT5 terminal to attach one authorized run's EA, then restore it.

Owner decision (2026-12-03): for a run the owner has authorized in chat, the
operator script may close the terminal and restart it with a start-up file that
opens one chart, attaches that run's EA with its preset, and enables Algo
Trading. After the hold, it restarts the terminal with Algo Trading disabled.
The terminal logs in with its saved account; no credential is written or read.

Before enabling Algo Trading, the saved chart profile must hold no expert other
than the run's own, so that no other EA can start trading.
"""

import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

FOLDER = r"FXTalantaHold_[0-9a-f]{8}"  # one run's EA folder and preset name
EXPERT = re.compile(FOLDER + r"\\BoundedDemoEA")
PRESET = re.compile(FOLDER + r"\.set")
SYMBOL = re.compile(r"(EURUSD|USDJPY)[A-Za-z0-9._-]{0,8}")


def attach_config(expert, preset, symbol, period="H1"):
    """Start-up file: one chart, the run's EA and preset, Algo Trading on."""
    if not EXPERT.fullmatch(expert) or not PRESET.fullmatch(preset):
        raise ValueError("LAUNCH_EXPERT_INVALID")
    if preset[:-4] != expert.split("\\")[0]:
        raise ValueError("LAUNCH_PRESET_MISMATCH")
    if not SYMBOL.fullmatch(symbol) or period not in {"M1", "M15", "H1"}:
        raise ValueError("LAUNCH_CHART_INVALID")
    return (
        "[Experts]\r\nEnabled=1\r\nAllowLiveTrading=1\r\nAllowDllImport=0\r\n"
        f"[StartUp]\r\nExpert={expert}\r\nExpertParameters={preset}\r\n"
        f"Symbol={symbol}\r\nPeriod={period}\r\n"
    )


def restore_config():
    """Start-up file that leaves Algo Trading off and attaches nothing."""
    return "[Experts]\r\nEnabled=0\r\nAllowLiveTrading=0\r\nAllowDllImport=0\r\n"


def _chart_text(path):
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    return raw.decode("utf-8", errors="replace")


def _expert_blocks(data_dir):
    """Each saved chart of the last profile, with the <expert> blocks it holds."""
    for chart in sorted((Path(data_dir) / "MQL5/Profiles/Charts").glob("*/*.chr")):
        yield chart, re.findall(r"<expert>(.*?)</expert>", _chart_text(chart), re.S)


def foreign_experts(data_dir, own_folder=None):
    """Experts saved on any chart of the last profile, except the run's own."""
    found = []
    for chart, blocks in _expert_blocks(data_dir):
        for block in blocks:
            path = re.search(r"^path=(.*)$", block, re.M)
            name = re.search(r"^name=(.*)$", block, re.M)
            label = (path or name).group(1).strip() if (path or name) else "?"
            if own_folder and own_folder in label:
                continue
            found.append(f"{chart.parent.name}/{chart.name}:{label}")
    return found


def remove_run_charts(data_dir, own_folder):
    """With the terminal closed: drop saved charts that hold only this run's EA.

    Without this, the next start would reopen the chart and the EA with it.
    """
    if not re.fullmatch(FOLDER, own_folder):
        raise ValueError("LAUNCH_EXPERT_INVALID")
    removed = []
    for chart, blocks in _expert_blocks(data_dir):
        if blocks and all(own_folder in block for block in blocks):
            chart.unlink()
            removed.append(f"{chart.parent.name}/{chart.name}")
    return removed


LOADED = re.compile(r"expert (\S+) \((\S+),\S+\) loaded successfully")
FAILED = re.compile(r"initializing of (\S+) \((\S+),\S+\) failed")


def attach_seen(log_lines, symbol):
    """After a restart: EA loaded on the symbol, and no later initialization failure."""
    state = None
    for line in log_lines:
        for name, pattern in (("LOADED", LOADED), ("FAILED", FAILED)):
            m = pattern.search(line)
            if m and m.groups() == ("BoundedDemoEA", symbol):
                state = name
                break
    return state


@dataclass
class Terminal:
    """A terminal install. Process control is injectable for tests."""

    exe: Path
    data_dir: Path
    run: object = subprocess.run
    portable: bool = False

    def _ps(self, command):
        result = self.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            raise RuntimeError("LAUNCH_POWERSHELL_FAILED:" + result.stderr.strip()[:200])
        return result.stdout

    def pids(self):
        exe = str(self.exe).replace("'", "''")
        out = self._ps(
            "Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\" | "
            f"Where-Object {{ $_.ExecutablePath -eq '{exe}' }} | "
            "ForEach-Object { $_.ProcessId }"
        )
        return [int(x) for x in out.split()]

    def close(self, timeout=90, force=False, sleep=time.sleep):
        """Ask the window to close (the terminal saves its profile), then wait.

        A modal dialog can block the request. With force, the process is then
        stopped; the next start reads its settings from the start-up file anyway.
        """
        for pid in self.pids():
            self._ps(f"(Get-Process -Id {pid}).CloseMainWindow() | Out-Null")
        deadline, result = time.monotonic() + timeout, "CLOSED"
        while pids := self.pids():
            if time.monotonic() > deadline:
                if not force:
                    raise RuntimeError("LAUNCH_TERMINAL_DID_NOT_CLOSE")
                for pid in pids:
                    self._ps(f"Stop-Process -Id {pid} -Force")
                force, result = False, "STOPPED"
                deadline = time.monotonic() + 30
            sleep(1)
        return result

    def start(self, config_path, timeout=60, sleep=time.sleep):
        if self.pids():
            raise RuntimeError("LAUNCH_TERMINAL_ALREADY_RUNNING")
        exe = str(self.exe).replace("'", "''")
        cfg = str(config_path).replace("'", "''")
        extra = " /portable" if self.portable else ""
        self._ps(f"Start-Process -FilePath '{exe}' -ArgumentList '/config:\"{cfg}\"{extra}'")
        deadline = time.monotonic() + timeout
        while not self.pids():
            if time.monotonic() > deadline:
                raise RuntimeError("LAUNCH_TERMINAL_DID_NOT_START")
            sleep(1)

    def log_lines(self, day):
        path = Path(self.data_dir) / "logs" / f"{day:%Y%m%d}.log"
        if not path.is_file():
            return []
        return path.read_bytes().decode("utf-16", errors="replace").splitlines()
