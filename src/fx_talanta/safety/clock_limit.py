"""Ceiling on clock uncertainty shared by every time-bounded check.

Raised from 100 ms to 2 s on 2026-12-03 (owner decision): strategies act on
minute bars and multi-second windows, and the quote-freshness rule
(error <= age <= 2000 - error) still blocks entries when the error is large.
Keep equal to FX_MAX_CLOCK_ERROR_MS in mql5/safety/ClockLimit.mqh.
"""

MAX_CLOCK_ERROR_MS = 2000
# Limit in force when the M2 native evidence was recorded. Only for replaying
# that historical evidence; never for a live or demo decision.
LEGACY_CLOCK_ERROR_MS = 100
