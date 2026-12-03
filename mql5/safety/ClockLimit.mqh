#ifndef FX_SAFETY_CLOCK_LIMIT
#define FX_SAFETY_CLOCK_LIMIT
// Ceiling on clock uncertainty for every time-bounded native check.
// Raised from 100 ms to 2 s on 2026-12-03 (owner decision). Quote freshness
// (error <= age <= 2000 - error) still blocks entries when the error is large.
// Keep equal to MAX_CLOCK_ERROR_MS in src/fx_talanta/safety/clock_limit.py.
#define FX_MAX_CLOCK_ERROR_MS 2000
#endif
