"""Limits that the backend and the EA each hold must stay equal."""

import re
from pathlib import Path

import pytest

from fx_talanta.demo.activation import EXIT_GRACE_MS, MAX_HOLD_MS
from fx_talanta.safety.clock_limit import MAX_CLOCK_ERROR_MS

ROOT = Path(__file__).resolve().parents[1]


def _native(path, name):
    text = (ROOT / path).read_text(encoding="utf-8")
    found = re.findall(rf"(?:#define\s+{name}\s+|const\s+long\s+{name}\s*=\s*)(\d+)", text)
    assert len(found) == 1, f"{name} in {path}"
    return int(found[0])


@pytest.mark.parametrize(
    ("path", "name", "value"),
    [
        ("mql5/safety/ClockLimit.mqh", "FX_MAX_CLOCK_ERROR_MS", MAX_CLOCK_ERROR_MS),
        ("mql5/demo/Activation.mqh", "DEMO_MAX_HOLD_MS", MAX_HOLD_MS),
        ("mql5/demo/Activation.mqh", "DEMO_EXIT_GRACE_MS", EXIT_GRACE_MS),
    ],
)
def test_python_and_native_limits_match(path, name, value):
    assert _native(path, name) == value
