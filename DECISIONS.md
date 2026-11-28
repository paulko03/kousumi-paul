 03 Where AI Was Wrong
1. Elevation pressure shortcut: An early pressure heuristic using a simple exponential barometric formula (`P * exp(z / 8100)`) looked plausible on paper, but triggered false pressure-shift flags on high-elevation `S01` and clock-shifted `S06`. Checking raw `pressure_hpa` time series against neighbors caught that only `S02` had a true step jump (`+6.5 hPa` at `2025-03-21 17:20`).
2. Lookback window for `S07` wind: Searching backward 288 rows for any low-wind reading (`< 1.0 km/h`) picked an earlier calm stretch instead of the actual post-swap drop at `2025-03-26 15:40`. Inspecting the exact rows around March 26 fixed the start boundary.

 04 Next Year (500 Stations)
- What changes: Replace fixed single-pack thresholds with rolling per-station baselines, neighbor-network comparisons, schema/timestamp/GPS validation first, and event-level clustering so one multi-hour fault produces one flag instead of hundreds of noisy rows.
- What gets dropped: Low-confidence micro-flags and routine `keep` annotations on normal high-elevation or seasonal variations that would create alert fatigue at 500-station scale.
- What stays human-decided: Technician dispatch priorities, ambiguous gradual-degradation cutoffs where a single clean change-point does not exist, and overriding station metadata/location mismatches.

 05 By Hand
Station `S04` has longitude `-105.146°` (`105.146°` west of Greenwich). Since Earth rotates `360°` in `24 hours` (`15°/hour`), `105.146 / 15 = 7.0097 hours` (`7 hours` and `0.6 minutes` west of UTC). Adding `~7h 01m` to `12:00 UTC` gives solar noon around **`19:01 UTC`** (or **`~19:08 UTC`** on `2025-03-20` if including a ~7.5-minute Equation of Time offset).

Checking expected solar noon (~19:00 UTC) helps verify whether `ghi_wm2` peaks at the right time of day—exposing logger clock shifts (like `S06`'s 6-hour offset) or unexpected shading/snow effects.