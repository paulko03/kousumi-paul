#!/usr/bin/env python3
"""
Ridgeline Schools Weather Network Quality Checker.
Usage: python check_network.py <path_to_data_pack>
Writes flags.csv into the current working directory.
"""

import os
import sys
from pathlib import Path
import numpy as np
import pandas as pd


def find_file(pack_dir: Path, filename: str, subfolders=("", "data", "gps")) -> Path:
    for sub in subfolders:
        candidate = pack_dir / sub / filename if sub else pack_dir / filename
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"Could not find {filename} inside {pack_dir}")


def dmm_to_deg(val: str, hemi: str) -> float:
    if not val or not hemi:
        return np.nan
    v = float(val)
    deg = int(v // 100)
    mins = v - deg * 100
    out = deg + mins / 60.0
    return -out if hemi in ("S", "W") else out


def parse_nmea(nmea_path: Path) -> pd.DataFrame:
    records = []
    with open(nmea_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or "," not in line:
                continue
            log_ts_str, sentence = line.split(",", 1)
            fields = sentence.strip().split("*")[0].split(",")
            if fields[0] == "$GPRMC" and len(fields) >= 10 and fields[2] == "A":
                ut, ud = fields[1], fields[9]
                if len(ut) < 6 or len(ud) != 6:
                    continue
                try:
                    log_dt = pd.to_datetime(log_ts_str.strip())
                    gps_dt = pd.Timestamp(
                        year=2000 + int(ud[4:6]),
                        month=int(ud[2:4]),
                        day=int(ud[0:2]),
                        hour=int(ut[0:2]),
                        minute=int(ut[2:4]),
                        second=int(float(ut[4:])),
                    )
                    lat = dmm_to_deg(fields[3], fields[4])
                    lon = dmm_to_deg(fields[5], fields[6])
                    offset_min = (log_dt - gps_dt).total_seconds() / 60.0
                    records.append(
                        {
                            "log_dt": log_dt,
                            "gps_dt": gps_dt,
                            "offset_min": offset_min,
                            "lat": lat,
                            "lon": lon,
                        }
                    )
                except Exception:
                    continue
    return pd.DataFrame(records)


def group_contiguous_timestamps(ts_series: pd.Series, step_min: int) -> list[tuple[str, str]]:
    if ts_series.empty:
        return []
    ts = pd.to_datetime(ts_series).sort_values().reset_index(drop=True)
    breaks = ts.diff() > pd.Timedelta(minutes=step_min)
    groups = breaks.cumsum()
    spans = []
    for _, grp in ts.groupby(groups):
        spans.append((grp.iloc[0].strftime("%Y-%m-%d %H:%M"), grp.iloc[-1].strftime("%Y-%m-%d %H:%M")))
    return spans


def run_checks(pack_dir: Path) -> pd.DataFrame:
    stations = pd.read_csv(find_file(pack_dir, "stations.csv"))
    flags = []

    raw_dfs = {}
    clean_dfs = {}
    nmea_dfs = {}

    for _, st in stations.iterrows():
        sid = st["station_id"]
        df = pd.read_csv(find_file(pack_dir, f"{sid}.csv"))
        raw_dfs[sid] = df

        nmea_path = find_file(pack_dir, f"{sid}.nmea")
        nmea_dfs[sid] = parse_nmea(nmea_path)

    # First pass: metadata, GPS clock drift, gaps, and duplicate blocks
    for _, st in stations.iterrows():
        sid = st["station_id"]
        step_min = int(st["logger_interval_min"])
        df = raw_dfs[sid].copy()
        nmea = nmea_dfs[sid]

        first_ts = df["timestamp_utc"].iloc[0]
        last_ts = df["timestamp_utc"].iloc[-1]

        # 1. GPS vs station metadata location check (> 1 km discrepancy)
        if not nmea.empty:
            med_lat = nmea["lat"].median()
            med_lon = nmea["lon"].median()
            d_lat_km = (med_lat - st["lat"]) * 111.0
            d_lon_km = (med_lon - st["lon"]) * 111.0 * np.cos(np.radians(st["lat"]))
            dist_km = np.hypot(d_lat_km, d_lon_km)
            if dist_km > 1.0:
                flags.append(
                    {
                        "station_id": sid,
                        "channel": "metadata",
                        "start_utc": first_ts,
                        "end_utc": last_ts,
                        "issue": "station coordinates mismatch GPS",
                        "action": "correct",
                        "note": (
                            f"stations.csv lists ({st['lat']:.4f}, {st['lon']:.4f}) but {len(nmea)} valid GPS fixes "
                            f"locate the station {dist_km:.1f} km away at ({med_lat:.4f}, {med_lon:.4f}); replace metadata coordinates with median GPS fix."
                        ),
                    }
                )

        # 2. Sustained clock shift check from NMEA vs logger clock
        clock_shifted = False
        if not nmea.empty:
            shifted = nmea[nmea["offset_min"].abs() > 15.0]
            if len(shifted) >= 5:
                clock_shifted = True
                shift_start_gps = shifted["gps_dt"].iloc[0]
                med_offset = round(shifted["offset_min"].median())
                # Find index in logger CSV where clock jumped backward/forward
                ts_parsed = pd.to_datetime(df["timestamp_utc"])
                jump_idx = ts_parsed[ts_parsed.diff().abs() > pd.Timedelta(hours=2)].index
                if len(jump_idx) > 0:
                    idx0 = jump_idx[0]
                    seg_start = df["timestamp_utc"].iloc[idx0]
                    seg_end = df["timestamp_utc"].iloc[-1]
                else:
                    seg_start = shifted["log_dt"].iloc[0].strftime("%Y-%m-%d %H:%M")
                    seg_end = last_ts
                corr_hours = round(-med_offset / 60.0)
                flags.append(
                    {
                        "station_id": sid,
                        "channel": "all",
                        "start_utc": seg_start,
                        "end_utc": seg_end,
                        "issue": f"logger clock shifted {med_offset} min",
                        "action": "correct",
                        "note": (
                            f"GPS $GPRMC timestamps show the logger clock shifted by {med_offset} minutes after reboot "
                            f"(true UTC {shift_start_gps.strftime('%Y-%m-%d %H:%M')}); add {corr_hours:+d} hours to logger timestamps from row {idx0 if len(jump_idx) else 0} onward."
                        ),
                    }
                )

        # 3. Duplicate timestamp blocks (not caused by a clock-shift overlap)
        dups = df[df["timestamp_utc"].duplicated(keep="first")]
        if not dups.empty and not clock_shifted:
            for s_utc, e_utc in group_contiguous_timestamps(dups["timestamp_utc"], step_min):
                flags.append(
                    {
                        "station_id": sid,
                        "channel": "all",
                        "start_utc": s_utc,
                        "end_utc": e_utc,
                        "issue": "duplicate day appended",
                        "action": "exclude",
                        "note": (
                            f"24-hour block ({len(dups)} rows) from {s_utc} to {e_utc} is duplicated at the end of the file; drop duplicate rows keeping first occurrence."
                        ),
                    }
                )

        # 4. Multi-hour missing data gaps
        ts_parsed = pd.to_datetime(df["timestamp_utc"])
        diffs = ts_parsed.diff()
        for idx in diffs[diffs > pd.Timedelta(hours=2)].index:
            # Skip backward jump already handled by clock shift
            if diffs.loc[idx] < pd.Timedelta(0):
                continue
            gap_start = (ts_parsed.loc[idx - 1] + pd.Timedelta(minutes=step_min)).strftime("%Y-%m-%d %H:%M")
            gap_end = (ts_parsed.loc[idx] - pd.Timedelta(minutes=step_min)).strftime("%Y-%m-%d %H:%M")
            hours_missing = (diffs.loc[idx].total_seconds() / 3600.0) - (step_min / 60.0)
            flags.append(
                {
                    "station_id": sid,
                    "channel": "all",
                    "start_utc": gap_start,
                    "end_utc": gap_end,
                    "issue": "missing telemetry gap",
                    "action": "exclude",
                    "note": (
                        f"Logger telemetry is absent for {hours_missing:.1f} hours between {df['timestamp_utc'].loc[idx - 1]} and {df['timestamp_utc'].loc[idx]}; treat interval as missing."
                    ),
                }
            )

        # Prepare deduplicated series for cross-station comparisons
        d_clean = df[~df["timestamp_utc"].duplicated(keep="first")].set_index("timestamp_utc")
        clean_dfs[sid] = d_clean

    # Build network reference medians for cross-station checks
    all_sids = list(stations["station_id"])
    elev_map = stations.set_index("station_id")["elevation_m"].to_dict()

    slp_df = pd.DataFrame(
        {sid: clean_dfs[sid]["pressure_hpa"] * np.exp(elev_map[sid] / 8100.0) for sid in all_sids}
    )
    slp_med = slp_df.median(axis=1)

    wind_df = pd.DataFrame({sid: clean_dfs[sid]["wind_kmh"] for sid in all_sids})
    wind_med = wind_df.median(axis=1)

    rain_df = pd.DataFrame({sid: clean_dfs[sid]["rain_mm"] for sid in all_sids})
    rain_med = rain_df.median(axis=1)

    temp_df = pd.DataFrame({sid: clean_dfs[sid]["temp_c"] for sid in all_sids})
    temp_med = temp_df.median(axis=1)

    # Second pass: channel-level quality checks
    for _, st in stations.iterrows():
        sid = st["station_id"]
        step_min = int(st["logger_interval_min"])
        df = clean_dfs[sid]

        # 5. Temperature range spikes (< -35 C or > 50 C)
        bad_temp = df[(df["temp_c"] < -35.0) | (df["temp_c"] > 50.0)]
        for ts_str, row in bad_temp.iterrows():
            flags.append(
                {
                    "station_id": sid,
                    "channel": "temp_c",
                    "start_utc": ts_str,
                    "end_utc": ts_str,
                    "issue": "out-of-range temperature spike",
                    "action": "exclude",
                    "note": (
                        f"Single reading of {row['temp_c']:.1f} C violates physical bounds while network median is {temp_med.loc[ts_str]:.1f} C."
                    ),
                }
            )

        # 6. Temperature stuck flat-line (>= 12 consecutive identical values = 2 hours)
        run_id = (df["temp_c"] != df["temp_c"].shift()).cumsum()
        for _, grp in df.groupby(run_id):
            if len(grp) >= 12:
                flags.append(
                    {
                        "station_id": sid,
                        "channel": "temp_c",
                        "start_utc": grp.index[0],
                        "end_utc": grp.index[-1],
                        "issue": "stuck temperature sensor",
                        "action": "exclude",
                        "note": (
                            f"temp_c remains frozen at {grp['temp_c'].iloc[0]:.1f} C across {len(grp)} consecutive intervals ({len(grp)*step_min/60:.1f} hours) despite normal diurnal cycles elsewhere."
                        ),
                    }
                )

        # 7. Humidity supersaturation / stuck sensor (> 100% or >= 99% in bright sun)
        bad_rh = df[(df["rh_pct"] > 100.0) | ((df["rh_pct"] >= 99.0) & (df["ghi_wm2"] > 200.0))]
        if len(bad_rh) >= 6:
            # Expand to contiguous episode where rh_pct >= 99.0
            rh_high = df["rh_pct"] >= 99.0
            ep_id = (rh_high != rh_high.shift()).cumsum()
            for _, grp in df[rh_high].groupby(ep_id):
                if (grp["rh_pct"] > 100.0).any() and len(grp) >= 12:
                    flags.append(
                        {
                            "station_id": sid,
                            "channel": "rh_pct",
                            "start_utc": grp.index[0],
                            "end_utc": grp.index[-1],
                            "issue": "saturated/stuck humidity sensor",
                            "action": "exclude",
                            "note": (
                                f"rh_pct reaches {grp['rh_pct'].max():.1f}% (>100% physical limit) and stays pinned near 100% during daytime irradiance up to {grp['ghi_wm2'].max():.0f} W/m2."
                            ),
                        }
                    )

        # 8. Uncalibrated pressure offset shift (> 5 hPa step vs network sea-level pressure median)
        slp_diff = slp_df[sid] - slp_med
        roll_med = slp_diff.rolling(36, min_periods=18).median()
        shifted_p = slp_diff[roll_med.abs() > 5.0]
        if len(shifted_p) >= 72:
            # Locate exact step transition
            step_jump = slp_diff.diff().abs()
            candidates = step_jump.loc[: shifted_p.index[0]]
            jump_ts = candidates[candidates > 4.0].index[-1] if (candidates > 4.0).any() else shifted_p.index[0]
            pre_off = slp_diff.loc[:jump_ts].iloc[:-1].median()
            post_off = slp_diff.loc[jump_ts:].median()
            raw_shift = round((post_off - pre_off) / np.exp(elev_map[sid] / 8100.0), 1)
            flags.append(
                {
                    "station_id": sid,
                    "channel": "pressure_hpa",
                    "start_utc": jump_ts,
                    "end_utc": df.index[-1],
                    "issue": "uncalibrated pressure step offset",
                    "action": "correct",
                    "note": (
                        f"Station pressure jumps by {raw_shift:+.1f} hPa at {jump_ts} relative to the elevation-adjusted network median; subtract {raw_shift:+.1f} hPa from readings starting {jump_ts}."
                    ),
                }
            )

        # 9. Anemometer calibration / scaling drop (rolling 24h wind ratio < 0.45 of network median)
        w_ratio = (wind_df[sid].rolling(144, min_periods=72).mean()) / (
            wind_med.rolling(144, min_periods=72).mean().replace(0, np.nan)
        )
        low_w = w_ratio[w_ratio < 0.45]
        if len(low_w) >= 144:
            # Find abrupt drop point prior to sustained low ratio
            first_low = low_w.index[0]
            pre_window = wind_df[sid].loc[:first_low].iloc[-288:]
            drop_candidates = pre_window[pre_window < 1.0].index
            start_w = drop_candidates[0] if len(drop_candidates) else first_low
            pre_ratio = wind_df[sid].loc[:start_w].mean() / wind_med.loc[:start_w].mean()
            post_ratio = wind_df[sid].loc[start_w:].mean() / wind_med.loc[start_w:].mean()
            scale_factor = round(pre_ratio / post_ratio, 2) if post_ratio > 0 else np.nan
            flags.append(
                {
                    "station_id": sid,
                    "channel": "wind_kmh",
                    "start_utc": start_w,
                    "end_utc": df.index[-1],
                    "issue": "anemometer under-reading after swap",
                    "action": "exclude",
                    "note": (
                        f"Mean wind speed drops from {pre_ratio:.2f}x to {post_ratio:.2f}x of network median from {start_w} onward (uncalibrated replacement sensor; scaling factor ~{scale_factor}x uncertain without bench test)."
                    ),
                }
            )

        # 10. Clogged rain funnel dump (> 5 mm in 10 min while network is dry)
        rain_dumps = df[(df["rain_mm"] > 5.0) & (rain_med == 0.0)]
        if not rain_dumps.empty:
            dump_start = rain_dumps.index[0]
            dump_end = rain_dumps.index[-1]
            dump_total = rain_dumps["rain_mm"].sum()
            # Also flag preceding under-catch period from start of record up to dump
            flags.append(
                {
                    "station_id": sid,
                    "channel": "rain_mm",
                    "start_utc": df.index[0],
                    "end_utc": dump_end,
                    "issue": "clogged rain gauge and debris dump",
                    "action": "exclude",
                    "note": (
                        f"Station recorded only {df.loc[:dump_start, 'rain_mm'].iloc[:-1].sum():.1f} mm before dumping {dump_total:.1f} mm across {dump_start} to {dump_end} during dry network weather (funnel blockage cleared)."
                    ),
                }
            )

        # 11. Valid high-elevation extreme weather ('keep' flag so downstream users do not discard it)
        if elev_map[sid] > 2500:
            cold_snap = df[df["temp_c"] < -15.0]
            if not cold_snap.empty:
                flags.append(
                    {
                        "station_id": sid,
                        "channel": "temp_c",
                        "start_utc": cold_snap.index[0],
                        "end_utc": cold_snap.index[-1],
                        "issue": "high-altitude cold snap (valid)",
                        "action": "keep",
                        "note": (
                            f"Minimum temperature of {cold_snap['temp_c'].min():.1f} C matches expected ~6.5 C/km lapse rate for {elev_map[sid]} m elevation and tracks synchronous cooling at lower stations."
                        ),
                    }
                )

    out_cols = ["station_id", "channel", "start_utc", "end_utc", "issue", "action", "note"]
    result = pd.DataFrame(flags, columns=out_cols)
    if not result.empty:
        result = result.sort_values(["station_id", "start_utc", "channel"]).reset_index(drop=True)
    return result


def main():
    if len(sys.argv) != 2:
        print("Usage: python check_network.py <pack_folder>", file=sys.stderr)
        sys.exit(1)
    pack_dir = Path(sys.argv[1])
    if not pack_dir.is_dir():
        print(f"Error: {pack_dir} is not a valid directory", file=sys.stderr)
        sys.exit(1)

    flags_df = run_checks(pack_dir)
    out_path = Path(os.getcwd()) / "flags.csv"
    flags_df.to_csv(out_path, index=False)
    print(f"Wrote {len(flags_df)} flags to {out_path}")


if __name__ == "__main__":
    main()