"""Terminal restart helper: start-up files, profile check, attach detection."""

from datetime import date
from types import SimpleNamespace

import pytest

from fx_talanta.demo import launch

EXPERT = "FXTalantaHold_ed7802c5\\BoundedDemoEA"
PRESET = "FXTalantaHold_ed7802c5.set"


def test_attach_config_enables_algo_and_attaches_only_the_run_ea():
    text = launch.attach_config(EXPERT, PRESET, "EURUSD.")
    assert "Enabled=1" in text and "AllowLiveTrading=1" in text and "AllowDllImport=0" in text
    assert f"Expert={EXPERT}\r\n" in text and f"ExpertParameters={PRESET}\r\n" in text
    assert "Symbol=EURUSD.\r\n" in text and "Period=H1\r\n" in text
    assert "Login" not in text and "Password" not in text and "Server" not in text


@pytest.mark.parametrize(
    "expert,preset,symbol,reason",
    [
        ("Other\\BoundedDemoEA", PRESET, "EURUSD.", "EXPERT_INVALID"),
        (EXPERT, "FXTalantaHold_00000000.set", "EURUSD.", "PRESET_MISMATCH"),
        (EXPERT, PRESET, "GBPUSD.", "CHART_INVALID"),
        (EXPERT, PRESET, "EURUSD.\r\n[Common]", "CHART_INVALID"),
        (EXPERT + "\r\nScript=x", PRESET, "EURUSD.", "EXPERT_INVALID"),
    ],
)
def test_attach_config_rejects_anything_else(expert, preset, symbol, reason):
    with pytest.raises(ValueError, match=reason):
        launch.attach_config(expert, preset, symbol)


def test_restore_config_turns_algo_off_and_attaches_nothing():
    text = launch.restore_config()
    assert "Enabled=0" in text and "AllowLiveTrading=0" in text and "StartUp" not in text


def chart(folder, name, body, utf16=True):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(body.encode("utf-16") if utf16 else body.encode())


def test_foreign_experts_in_saved_profile_block_the_launch(tmp_path):
    charts = tmp_path / "MQL5/Profiles/Charts"
    chart(charts / "Default", "chart01.chr", "<chart>\nsymbol=EURUSD.\n</chart>\n")
    assert launch.foreign_experts(tmp_path) == []
    own = (
        "<chart>\n<expert>\nname=BoundedDemoEA\n"
        "path=Experts\\FXTalantaHold_ed7802c5\\BoundedDemoEA.ex5\n</expert>\n</chart>\n"
    )
    chart(charts / "Default", "chart02.chr", own)
    assert launch.foreign_experts(tmp_path, "FXTalantaHold_ed7802c5") == []
    other = "<chart>\n<expert>\nname=GoldEMA20\npath=Experts\\GoldEMA20.ex5\n</expert>\n</chart>\n"
    chart(charts / "Euro", "chart01.chr", other, utf16=False)
    found = launch.foreign_experts(tmp_path, "FXTalantaHold_ed7802c5")
    assert found == ["Euro/chart01.chr:Experts\\GoldEMA20.ex5"]
    # An earlier run's EA is foreign too.
    assert len(launch.foreign_experts(tmp_path, "FXTalantaHold_3fdc5bdb")) == 2


def test_attach_seen_reads_the_terminal_log():
    loaded = "GM\t0\t10:57:05.103\tExperts\texpert BoundedDemoEA (EURUSD.,H1) loaded successfully"
    failed = "KL\t2\t10:57:13.952\tExperts\tinitializing of BoundedDemoEA (EURUSD.,H1) failed"
    lines = [loaded, failed + " with code 1"]
    assert launch.attach_seen(lines, "EURUSD.") == "FAILED"
    lines.append(loaded)
    assert launch.attach_seen(lines, "EURUSD.") == "LOADED"
    assert launch.attach_seen(lines, "USDJPY.") is None


def test_terminal_close_and_start_use_only_the_named_install(tmp_path):
    calls, running = [], [True]

    def run(args, **_):
        command = args[-1]
        calls.append(command)
        if "Get-CimInstance" in command:
            return SimpleNamespace(returncode=0, stdout="9420\n" if running[0] else "", stderr="")
        if "CloseMainWindow" in command:
            running[0] = False
        if "Start-Process" in command:
            running[0] = True
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    t = launch.Terminal(tmp_path / "terminal64.exe", tmp_path, run=run)
    t.close(sleep=lambda _: None)
    assert any("Get-Process -Id 9420" in c for c in calls)
    t.start(tmp_path / "attach.ini", sleep=lambda _: None)
    start = next(c for c in calls if "Start-Process" in c)
    assert "terminal64.exe" in start and "/config:" in start and "attach.ini" in start
    with pytest.raises(RuntimeError, match="ALREADY_RUNNING"):
        t.start(tmp_path / "attach.ini", sleep=lambda _: None)
    assert t.log_lines(date(2026, 12, 3)) == []


def test_remove_run_charts_drops_only_charts_holding_only_the_run_ea(tmp_path):
    charts = tmp_path / "MQL5/Profiles/Charts/Default"
    own = "<expert>\npath=Experts\\FXTalantaHold_ed7802c5\\BoundedDemoEA.ex5\n</expert>\n"
    other = "<expert>\npath=Experts\\GoldEMA20.ex5\n</expert>\n"
    chart(charts, "chart01.chr", "<chart>\nsymbol=EURUSD.\n</chart>\n")
    chart(charts, "chart02.chr", "<chart>\n" + own + "</chart>\n")
    chart(charts, "chart03.chr", "<chart>\n" + own + other + "</chart>\n")
    removed = launch.remove_run_charts(tmp_path, "FXTalantaHold_ed7802c5")
    assert removed == ["Default/chart02.chr"]
    assert sorted(x.name for x in charts.iterdir()) == ["chart01.chr", "chart03.chr"]
    with pytest.raises(ValueError):
        launch.remove_run_charts(tmp_path, "FXTalantaHold_")


def test_close_blocked_by_a_dialog_fails_unless_forced(tmp_path):
    calls, running = [], [True]

    def run(args, **_):
        calls.append(args[-1])
        if "Stop-Process" in args[-1]:
            running[0] = False
        out = "9420" if running[0] and "Get-CimInstance" in args[-1] else ""
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    t = launch.Terminal(tmp_path / "terminal64.exe", tmp_path, run=run)
    with pytest.raises(RuntimeError, match="DID_NOT_CLOSE"):
        t.close(timeout=0, sleep=lambda _: None)
    assert not any("Stop-Process" in c for c in calls)
    assert t.close(timeout=0, force=True, sleep=lambda _: None) == "STOPPED"
    assert "Stop-Process -Id 9420 -Force" in calls[-2]
