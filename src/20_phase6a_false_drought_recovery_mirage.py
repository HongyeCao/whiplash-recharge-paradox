#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 6A — Script 20: Subversive Operational Discovery — The 'False Drought Termination' Mirage
and Compound Whiplash Trap Across ~5,100 Global Rivers, 1,816 USGS Boreholes, and Official USDM Records
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY (usdm_county_monthly_2000_2024.parquet & us_counties_fips.geojson).
  3. ZERO biological or surface-flux-partitioning variables anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import json
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy import stats

try:
    from numba import njit
except ImportError:
    def njit(fn=None, *args, **kwargs):
        return fn if callable(fn) else (lambda f: f)

warnings.filterwarnings("ignore", category=RuntimeWarning)
warnings.filterwarnings("ignore", category=UserWarning)

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_USDM_PQ = Path("/mnt/e/nw_green_blue_rewetting/data/processed/usdm_county_monthly_2000_2024.parquet")
READONLY_COUNTIES_GEOJSON = Path("/mnt/e/nw_green_blue_rewetting/data/raw/us_counties_fips.geojson")


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


@njit
def compute_seasonal_pct_and_z_numba(doys: np.ndarray, series_val: np.ndarray, min_ref: int = 40) -> Tuple[np.ndarray, np.ndarray]:
    """Computes both empirical seasonal percentile [0..1] and standardized seasonal anomaly z-score."""
    n = len(series_val)
    pct = np.full(n, np.nan, dtype=np.float64)
    zsc = np.full(n, np.nan, dtype=np.float64)
    for center in range(1, 367, 10):
        n_ref = 0
        for i in range(n):
            v = series_val[i]
            if np.isfinite(v):
                d = abs(doys[i] - center)
                if 366 - d < d:
                    d = 366 - d
                if d <= 30:
                    n_ref += 1
        if n_ref < min_ref:
            continue
        ref_arr = np.empty(n_ref, dtype=np.float64)
        k = 0
        s1 = 0.0
        for i in range(n):
            v = series_val[i]
            if np.isfinite(v):
                d = abs(doys[i] - center)
                if 366 - d < d:
                    d = 366 - d
                if d <= 30:
                    ref_arr[k] = v
                    s1 += v
                    k += 1
        mean_r = s1 / float(n_ref)
        s2 = 0.0
        for j in range(n_ref):
            dfv = ref_arr[j] - mean_r
            s2 += dfv * dfv
        sd_r = np.sqrt(s2 / max(1.0, float(n_ref - 1)))
        ref_arr.sort()
        inv_n = 1.0 / float(n_ref)

        for i in range(n):
            v = series_val[i]
            if np.isfinite(v):
                d = abs(doys[i] - center)
                if 366 - d < d:
                    d = 366 - d
                if d <= 5:
                    lo = 0
                    hi = n_ref
                    while lo < hi:
                        mid = (lo + hi) // 2
                        if v < ref_arr[mid]:
                            hi = mid
                        else:
                            lo = mid + 1
                    pct[i] = float(lo) * inv_n
                    if sd_r > 1e-8:
                        zsc[i] = (v - mean_r) / sd_r
    return pct, zsc


@njit
def scan_station_drought_terminations(
    y_series: np.ndarray,
    p_series: np.ndarray,
    doys: np.ndarray,
    months: np.ndarray,
    years: np.ndarray,
    lat_val: float,
    is_borehole: bool,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Identifies non-overlapping (>=45d separation) meteorological drought terminations:
      - 90-day antecedent drought: ant90_pct <= 0.20 OR SPI-3 z <= -1.0
      - Drought-terminating wet spell: fwd15_pct >= 0.75 (or 30-day SPI-1 z >= +0.5 with P15 >= 20 mm)
      - Quiet post-spell evaluation buffer: P[t+15..t+34] <= min(20 mm, 0.30 * P15)
    Evaluates:
      - Pre-storm subsurface state: y_pre (mean/median over [t-7..t-1]) and pre_y_pct
      - Storm peak response: max y_pct over [t..t+16] (flash-flood peak >= P85 for rivers)
      - Delayed subsurface state at days +25..+45 ([t+25..t+45]):
          * post_y_pct < 0.25 (still trapped in hydrological/groundwater drought!)
          * delta_y <= 0.0 (zero or negative net subsurface recovery!)
          * compound_whiplash_trap: peak_pct >= 0.85 AND post_y_pct < 0.25!
    """
    n = len(p_series)
    p_clean = np.empty(n, dtype=np.float64)
    valid_y = np.zeros(n, dtype=np.bool_)
    valid_p = np.zeros(n, dtype=np.bool_)
    for i in range(n):
        if np.isfinite(p_series[i]) and p_series[i] >= 0.0:
            p_clean[i] = p_series[i]
            valid_p[i] = True
        else:
            p_clean[i] = 0.0
        if np.isfinite(y_series[i]):
            if is_borehole or y_series[i] >= 0.0:
                valid_y[i] = True

    if np.sum(valid_y) < 1200:
        return np.empty(0, dtype=np.int64), np.empty((0, 14), dtype=np.float64)

    csum = np.empty(n + 1, dtype=np.float64)
    csum[0] = 0.0
    for i in range(n):
        csum[i + 1] = csum[i] + p_clean[i]

    ant90 = np.full(n, np.nan, dtype=np.float64)
    fwd15 = np.full(n, np.nan, dtype=np.float64)
    fwd15_ge10 = np.full(n, np.nan, dtype=np.float64)
    fwd30 = np.full(n, np.nan, dtype=np.float64)
    tail20 = np.full(n, np.nan, dtype=np.float64)

    for t in range(95, n - 46):
        a90 = csum[t - 1] - csum[t - 91]
        ant90[t] = np.sqrt(max(0.0, a90))  # cube/sqrt stabilizes skewness for SPI-3 z-score
        f15 = csum[t + 15] - csum[t]
        fwd15[t] = f15
        if f15 >= 10.0:
            fwd15_ge10[t] = f15
        fwd30[t] = np.sqrt(max(0.0, csum[t + 30] - csum[t]))
        tail20[t] = csum[t + 35] - csum[t + 15]

    ant90_pct, spi3_z = compute_seasonal_pct_and_z_numba(doys, ant90, 40)
    fwd15_pct, _ = compute_seasonal_pct_and_z_numba(doys, fwd15_ge10, 30)
    _, spi1_z = compute_seasonal_pct_and_z_numba(doys, fwd30, 40)
    y_pct, _ = compute_seasonal_pct_and_z_numba(doys, np.where(valid_y, y_series, np.nan), 40)

    elig = np.zeros(n, dtype=np.bool_)
    n_cand = 0
    for t in range(95, n - 46):
        if not valid_p[t] or p_clean[t] < 1.0 or fwd15[t] < 20.0:
            continue
        # Freeze filter for northern/high-lat winter snow
        if abs(lat_val) >= 38.0:
            if (lat_val > 0 and (months[t] == 12 or months[t] <= 2)) or (lat_val < 0 and (6 <= months[t] <= 8)):
                continue
        is_met_drought = (np.isfinite(ant90_pct[t]) and ant90_pct[t] <= 0.20) or (np.isfinite(spi3_z[t]) and spi3_z[t] <= -1.0)
        if not is_met_drought:
            continue
        is_wet_term = (np.isfinite(fwd15_pct[t]) and fwd15_pct[t] >= 0.75) or (np.isfinite(spi1_z[t]) and spi1_z[t] >= 0.50 and np.isfinite(fwd15_pct[t]) and fwd15_pct[t] >= 0.65)
        if not is_wet_term:
            continue
        lim_t = 20.0 if 20.0 < 0.30 * fwd15[t] else 0.30 * fwd15[t]
        if tail20[t] > lim_t:
            continue
        # Require valid y in pre [t-7..t-1] and post [t+25..t+45]
        ok_pre = 0
        for j in range(t - 7, t):
            if valid_y[j] and np.isfinite(y_pct[j]):
                ok_pre += 1
        ok_post = 0
        for j in range(t + 25, t + 46):
            if valid_y[j] and np.isfinite(y_pct[j]):
                ok_post += 1
        if ok_pre < 5 or ok_post < 12:
            continue
        elig[t] = True
        n_cand += 1

    if n_cand == 0:
        return np.empty(0, dtype=np.int64), np.empty((0, 14), dtype=np.float64)

    cand_idx = np.empty(n_cand, dtype=np.int64)
    cand_val = np.empty(n_cand, dtype=np.float64)
    k = 0
    for t in range(95, n - 46):
        if elig[t]:
            cand_idx[k] = t
            cand_val[k] = -fwd15[t]
            k += 1
    order = np.argsort(cand_val)
    occupied = np.zeros(n, dtype=np.bool_)
    chosen_tmp = np.empty(n_cand, dtype=np.int64)
    m_sel = 0
    for ii in range(n_cand):
        idx = cand_idx[order[ii]]
        if occupied[idx]:
            continue
        chosen_tmp[m_sel] = idx
        m_sel += 1
        lo = idx - 44 if idx >= 44 else 0
        hi = idx + 45 if idx + 45 <= n else n
        for j in range(lo, hi):
            occupied[j] = True

    chosen = chosen_tmp[:m_sel].copy()
    chosen.sort()

    out = np.empty((m_sel, 14), dtype=np.float64)
    buf_pre = np.empty(10, dtype=np.float64)
    buf_pre_p = np.empty(10, dtype=np.float64)
    buf_post = np.empty(25, dtype=np.float64)
    buf_post_p = np.empty(25, dtype=np.float64)

    for ii in range(m_sel):
        t = chosen[ii]
        p15 = fwd15[t]
        pmax1 = 0.0
        for j in range(15):
            if p_clean[t + j] > pmax1:
                pmax1 = p_clean[t + j]
        c15 = pmax1 / p15

        # Pre median [t-7..t-1]
        kp = 0
        for j in range(t - 7, t):
            if valid_y[j] and np.isfinite(y_pct[j]):
                buf_pre[kp] = y_series[j]
                buf_pre_p[kp] = y_pct[j]
                kp += 1
        buf_pre[:kp].sort()
        buf_pre_p[:kp].sort()
        y_pre_med = buf_pre[kp // 2]
        pre_pct_med = buf_pre_p[kp // 2]

        # Post median [t+25..t+45]
        ko = 0
        for j in range(t + 25, t + 46):
            if valid_y[j] and np.isfinite(y_pct[j]):
                buf_post[ko] = y_series[j]
                buf_post_p[ko] = y_pct[j]
                ko += 1
        buf_post[:ko].sort()
        buf_post_p[:ko].sort()
        y_post_med = buf_post[ko // 2]
        post_pct_med = buf_post_p[ko // 2]

        # Peak storm percentile [t..t+16]
        pk_y_pct = 0.0
        for j in range(t, t + 17):
            if valid_y[j] and np.isfinite(y_pct[j]) and y_pct[j] > pk_y_pct:
                pk_y_pct = y_pct[j]

        dy = y_post_med - y_pre_med
        fail_drought_p25 = 1.0 if post_pct_med < 0.25 else 0.0
        fail_nonpos_dy = 1.0 if dy <= 0.0 else 0.0
        fail_either = 1.0 if (post_pct_med < 0.25 or dy <= 0.0) else 0.0
        whiplash_trap = 1.0 if (pk_y_pct >= 0.85 and post_pct_med < 0.25) else 0.0

        out[ii, 0] = p15
        out[ii, 1] = c15
        out[ii, 2] = tail20[t]
        out[ii, 3] = ant90_pct[t]
        out[ii, 4] = spi3_z[t]
        out[ii, 5] = fwd15_pct[t]
        out[ii, 6] = spi1_z[t]
        out[ii, 7] = pre_pct_med
        out[ii, 8] = post_pct_med
        out[ii, 9] = pk_y_pct
        out[ii, 10] = fail_drought_p25
        out[ii, 11] = fail_nonpos_dy
        out[ii, 12] = fail_either
        out[ii, 13] = whiplash_trap

    return chosen, out


# ==============================================================================
# 1. EXTRACT DROUGHT-TERMINATION MIRAGE PANEL ACROSS ~5,100 RIVERS & 1,816 WELLS
# ==============================================================================
def build_global_river_and_borehole_mirage_panels() -> Tuple[pd.DataFrame, pd.DataFrame]:
    cache_mir = WORKSPACE_ROOT / "data" / "processed" / "phase6_drought_termination_mirage_events.parquet"
    if cache_mir.exists() and cache_mir.stat().st_size > 500_000:
        print(f"    [Cache Hit] Loading extracted drought-termination mirage events from {cache_mir.name}...")
        all_m = pd.read_parquet(cache_mir)
        return (
            all_m[all_m["tier"] == "Tier1_Global_Rivers"].copy().reset_index(drop=True),
            all_m[all_m["tier"] == "Tier2_USGS_Boreholes"].copy().reset_index(drop=True),
        )
    t0 = time.time()
    print("    [Mirage Panel] Scanning daily hydrographs across 4,638 Caravan + CAMELS-AUS v2 rivers...")
    # Load Caravan metadata
    c_meta = pd.read_csv(
        WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638" / "caravan_4638_meta_clean.csv",
        usecols=["gauge_id", "gauge_lat", "gauge_lon"],
    )
    lat_map = dict(zip(c_meta["gauge_id"].astype(str), pd.to_numeric(c_meta["gauge_lat"], errors="coerce").fillna(35.0)))
    lon_map = dict(zip(c_meta["gauge_id"].astype(str), pd.to_numeric(c_meta["gauge_lon"], errors="coerce").fillna(0.0)))

    aus_meta_p = WORKSPACE_ROOT / "data" / "processed" / "phase6_camelsaus_561_meta_clean.csv"
    if aus_meta_p.exists():
        am = pd.read_csv(aus_meta_p, usecols=["station_id", "gauge_lat", "gauge_lon"])
        for r in am.itertuples(index=False):
            lat_map[str(r.station_id)] = float(r.gauge_lat)
            lon_map[str(r.station_id)] = float(r.gauge_lon)

    shards = sorted((WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638").glob("part_*.parquet"))
    aus_pq = WORKSPACE_ROOT / "data" / "processed" / "phase6_camelsaus_daily_paired.parquet"
    if aus_pq.exists():
        shards.append(aus_pq)

    riv_chunks: List[pd.DataFrame] = []
    for idx_s, sp in enumerate(shards):
        df = pd.read_parquet(sp, columns=["gauge_id", "date", "q_mm_d", "p_mm_d"])
        df["date"] = pd.to_datetime(df["date"])
        for gid, gdf in df.groupby("gauge_id", sort=False):
            gdf = gdf.sort_values("date").set_index("date").asfreq("D")
            q = gdf["q_mm_d"].values.astype(np.float64)
            p = gdf["p_mm_d"].values.astype(np.float64)
            doys = gdf.index.dayofyear.values.astype(np.int32)
            mos = gdf.index.month.values.astype(np.int32)
            yrs = gdf.index.year.values.astype(np.int32)
            glat = float(lat_map.get(str(gid), 35.0))
            glon = float(lon_map.get(str(gid), 0.0))

            chosen, mat = scan_station_drought_terminations(q, p, doys, mos, yrs, glat, False)
            if len(chosen) == 0:
                continue
            cl5 = f"C5_{int(np.floor(glat / 5.0) * 5)}_{int(np.floor(glon / 5.0) * 5)}"
            seas = ((mos[chosen] % 12) // 3).astype(np.int8)
            riv_chunks.append(pd.DataFrame({
                "station_id": str(gid),
                "tier": "Tier1_Global_Rivers",
                "cluster_5deg": cl5,
                "lat": glat,
                "lon": glon,
                "year": yrs[chosen].astype(np.int16),
                "month": mos[chosen].astype(np.int8),
                "season": seas,
                "p15_mm": mat[:, 0],
                "c15_1d": mat[:, 1],
                "ptail_mm": mat[:, 2],
                "ant90_pct": mat[:, 3],
                "spi3_z": mat[:, 4],
                "fwd15_pct": mat[:, 5],
                "spi1_z": mat[:, 6],
                "pre_sub_pct": mat[:, 7],
                "post_sub_pct": mat[:, 8],
                "peak_flow_pct": mat[:, 9],
                "mirage_still_drought_p25": mat[:, 10],
                "mirage_nonpos_gain": mat[:, 11],
                "mirage_unrecovered_either": mat[:, 12],
                "compound_whiplash_trap": mat[:, 13],
            }))
        if (idx_s + 1) % 5 == 0 or (idx_s + 1) == len(shards):
            print(f"      -> Scanned {idx_s + 1}/{len(shards)} river shards ({time.time() - t0:.1f}s)")

    riv_df = pd.concat(riv_chunks, ignore_index=True)

    print("    [Mirage Panel] Scanning 1,816 USGS daily monitoring boreholes (72019 + NOAA CPC)...")
    gw_meta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_meta_clean.csv")
    w_lat_map = dict(zip(gw_meta["well_id"].astype(str), pd.to_numeric(gw_meta["lat"], errors="coerce").fillna(36.0)))
    w_lon_map = dict(zip(gw_meta["well_id"].astype(str), pd.to_numeric(gw_meta["lon"], errors="coerce").fillna(-95.0)))
    w_cl_map = dict(zip(gw_meta["well_id"].astype(str), gw_meta["cluster_5deg"].astype(str)))

    gw_df = pd.read_parquet(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_daily_72019.parquet")
    pr_df = pd.read_parquet(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "cpc_conus_wells_daily_precip_1999_2024.parquet")
    gw_df["date"] = pd.to_datetime(gw_df["date"])
    pr_df["date"] = pd.to_datetime(pr_df["date"])
    merged = gw_df.merge(pr_df, on=["well_id", "date"], how="inner")

    gw_chunks: List[pd.DataFrame] = []
    for wid, wdf in merged.groupby("well_id", sort=False):
        wdf = wdf.sort_values("date").set_index("date").asfreq("D")
        h = wdf["head_rel_m"].values.astype(np.float64)
        p = wdf["p_cpc_mm"].values.astype(np.float64)
        doys = wdf.index.dayofyear.values.astype(np.int32)
        mos = wdf.index.month.values.astype(np.int32)
        yrs = wdf.index.year.values.astype(np.int32)
        wlat = float(w_lat_map.get(str(wid), 36.0))
        wlon = float(w_lon_map.get(str(wid), -95.0))
        wcl = w_cl_map.get(str(wid), f"C5_{int(np.floor(wlat / 5.0) * 5)}_{int(np.floor(wlon / 5.0) * 5)}")

        chosen, mat = scan_station_drought_terminations(h, p, doys, mos, yrs, wlat, True)
        if len(chosen) == 0:
            continue
        seas = ((mos[chosen] % 12) // 3).astype(np.int8)
        gw_chunks.append(pd.DataFrame({
            "station_id": str(wid),
            "tier": "Tier2_USGS_Boreholes",
            "cluster_5deg": wcl,
            "lat": wlat,
            "lon": wlon,
            "year": yrs[chosen].astype(np.int16),
            "month": mos[chosen].astype(np.int8),
            "season": seas,
            "p15_mm": mat[:, 0],
            "c15_1d": mat[:, 1],
            "ptail_mm": mat[:, 2],
            "ant90_pct": mat[:, 3],
            "spi3_z": mat[:, 4],
            "fwd15_pct": mat[:, 5],
            "spi1_z": mat[:, 6],
            "pre_sub_pct": mat[:, 7],
            "post_sub_pct": mat[:, 8],
            "peak_flow_pct": mat[:, 9],
            "mirage_still_drought_p25": mat[:, 10],
            "mirage_nonpos_gain": mat[:, 11],
            "mirage_unrecovered_either": mat[:, 12],
            "compound_whiplash_trap": mat[:, 13],
        }))

    gw_mir_df = pd.concat(gw_chunks, ignore_index=True)
    return riv_df, gw_mir_df


def analyze_mirage_contrasts_and_fe(df_panel: pd.DataFrame, tier_label: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Quantifies False Drought Recovery Rates & Compound Whiplash Trap Rates contrasting:
      - Distributed soaking terminations (C15 < 0.28)
      - Intermediate terminations (0.28 <= C15 < 0.45)
      - High-concentration whiplash terminations (C15 >= 0.45)
    both across all meteorological drought terminations AND across antecedent hydrological+meteorological
    droughts (pre_sub_pct < 0.25), PLUS iso-volume quantile-matched pairs and Within-(Station x Season) FE LPM slopes!
    """
    df = df_panel.copy()
    df["c15_regime"] = np.where(
        df["c15_1d"] < 0.28, "1_Distributed_Soaking_lt_0p28",
        np.where(df["c15_1d"] < 0.45, "2_Intermediate_0p28_0p45", "3_Whiplash_Burst_ge_0p45")
    )
    df["fe_st_season"] = df["station_id"].astype(str) + "_S" + df["season"].astype(str)
    df["ln_p15"] = np.log(np.maximum(df["p15_mm"].values, 1.0))

    rate_rows: List[Dict[str, Any]] = []
    fe_rows: List[Dict[str, Any]] = []

    samples = [
        ("All_Met_Drought_Terminations", df),
        ("StageIII_Deluge_Terminations_ge_P85", df[df["fwd15_pct"] >= 0.85].copy()),
        ("Extreme_Deluge_Terminations_ge_P90", df[df["fwd15_pct"] >= 0.90].copy()),
        ("Joint_Met_and_Subsurface_Drought_preP25", df[df["pre_sub_pct"] < 0.25].copy()),
    ]
    # Add iso-volume matched subset: 20 equal fwd15_pct quantile bins, equalizing volume distribution between Soaking (<0.28) & Whiplash (>=0.45)
    sw_only = df[df["c15_regime"].isin(["1_Distributed_Soaking_lt_0p28", "3_Whiplash_Burst_ge_0p45"])].copy()
    sw_only["p_bin20"] = pd.qcut(sw_only["p15_mm"], q=20, labels=False, duplicates="drop")
    rng = np.random.default_rng(20261214)
    matched_idx = []
    for _, b_grp in sw_only.groupby("p_bin20"):
        i_soak = b_grp.index[b_grp["c15_1d"] < 0.28].values
        i_whip = b_grp.index[b_grp["c15_1d"] >= 0.45].values
        m_k = min(len(i_soak), len(i_whip))
        if m_k >= 5:
            matched_idx.extend(rng.choice(i_soak, size=m_k, replace=False).tolist())
            matched_idx.extend(rng.choice(i_whip, size=m_k, replace=False).tolist())
    if matched_idx:
        samples.append(("IsoVolume_Matched_Pairs", sw_only.loc[matched_idx].copy()))

    for samp_name, s_df in samples:
        for reg_name, r_grp in s_df.groupby("c15_regime", sort=True):
            rate_rows.append({
                "tier": tier_label,
                "sample": samp_name,
                "c15_regime": reg_name,
                "n_events": int(len(r_grp)),
                "n_stations": int(r_grp["station_id"].nunique()),
                "n_clusters_5deg": int(r_grp["cluster_5deg"].nunique()),
                "mean_p15_mm": round(float(r_grp["p15_mm"].mean()), 2),
                "median_p15_mm": round(float(r_grp["p15_mm"].median()), 2),
                "mean_c15_1d": round(float(r_grp["c15_1d"].mean()), 4),
                "false_recovery_still_drought_p25_pct": round(100.0 * float(r_grp["mirage_still_drought_p25"].mean()), 2),
                "false_recovery_nonpos_gain_pct": round(100.0 * float(r_grp["mirage_nonpos_gain"].mean()), 2),
                "false_recovery_unrecovered_either_pct": round(100.0 * float(r_grp["mirage_unrecovered_either"].mean()), 2),
                "compound_whiplash_trap_pct": round(100.0 * float(r_grp["compound_whiplash_trap"].mean()), 2),
            })

    # Within-(Station x Season) FE linear probability model controlling for P15, ln(P15), P_tail, and pre_sub_pct
    outcomes = ["mirage_still_drought_p25", "mirage_nonpos_gain", "mirage_unrecovered_either"]
    if "Rivers" in tier_label:
        outcomes.append("compound_whiplash_trap")

    for samp_name, s_df in samples[:4]:
        for y_c in outcomes:
            cols_u = [y_c, "c15_1d", "p15_mm", "ln_p15", "ptail_mm", "pre_sub_pct", "fe_st_season", "cluster_5deg", "station_id"]
            sub = s_df[cols_u].dropna().copy()
            sub = sub[sub.groupby("fe_st_season")[y_c].transform("count") >= 2].copy()
            if len(sub) < 200:
                continue
            num_c = [y_c, "c15_1d", "p15_mm", "ln_p15", "ptail_mm", "pre_sub_pct"]
            dm = sub[num_c] - sub.groupby("fe_st_season")[num_c].transform("mean")
            yv = dm[y_c].values.astype(np.float64)
            Xv = dm[["c15_1d", "p15_mm", "ln_p15", "ptail_mm", "pre_sub_pct"]].values.astype(np.float64)
            n_o, kk = Xv.shape
            n_f = int(sub["fe_st_season"].nunique())
            n_cl = int(sub["cluster_5deg"].nunique())
            xtx_i = np.linalg.pinv(Xv.T @ Xv)
            bv = xtx_i @ (Xv.T @ yv)
            res = yv - Xv @ bv
            clc = pd.Categorical(sub["cluster_5deg"]).codes
            cls = np.zeros((n_cl, kk), dtype=np.float64)
            np.add.at(cls, clc, Xv * res[:, None])
            cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_o - 1.0) / max(1, n_o - n_f - kk))
            cov = cadj * (xtx_i @ (cls.T @ cls) @ xtx_i)
            b0 = float(bv[0])
            se0 = float(np.sqrt(max(cov[0, 0], 1e-18)))
            t0 = b0 / se0
            p0 = float(2.0 * stats.t.sf(abs(t0), df=max(1, n_cl - 1)))
            fe_rows.append({
                "tier": tier_label,
                "sample": samp_name,
                "outcome": y_c,
                "n_events": int(n_o),
                "n_stations": int(sub["station_id"].nunique()),
                "n_clusters_5deg": int(n_cl),
                "baseline_rate_pct": round(100.0 * float(sub[y_c].mean()), 2),
                "beta_prob_per_unit_c15": round(b0, 4),
                "delta_prob_pctpt_per_0p25_c15": round(100.0 * 0.25 * b0, 2),
                "se_cluster": round(se0, 4),
                "t_stat": round(t0, 3),
                "p_value": p0,
            })

    return rate_rows, fe_rows


# ==============================================================================
# 2. OFFICIAL US DROUGHT MONITOR (USDM) OPERATIONAL GROUNDWATER MIRAGE (2000-2024)
# ==============================================================================
def run_usdm_operational_mirage_audit(out_dir: Path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    print("    [USDM Operational Mirage] Linking 1,816 CONUS boreholes & CONUS river gauges to official USDM county records (2000-2024)...")
    counties = gpd.read_file(READONLY_COUNTIES_GEOJSON)[["id", "STATE", "NAME", "geometry"]].copy()
    counties["FIPS"] = counties["id"].astype(str).str.zfill(5)

    usdm = pd.read_parquet(READONLY_USDM_PQ)
    usdm["FIPS"] = usdm["FIPS"].astype(str).str.zfill(5)
    usdm["dt"] = pd.to_datetime(usdm["ym"])
    usdm["year"] = usdm["dt"].dt.year.astype(int)
    usdm["month"] = usdm["dt"].dt.month.astype(int)
    usdm["ym_int"] = usdm["year"] * 12 + usdm["month"]
    usdm = usdm.sort_values(["FIPS", "ym_int"]).reset_index(drop=True)

    g_u = usdm.groupby("FIPS", sort=False)
    usdm["dsci_prev"] = g_u["DSCI"].shift(1)
    usdm["d14_prev"] = g_u["D1_D4_pct"].shift(1)
    usdm["d24_prev"] = g_u["D2_D4_pct"].shift(1)
    usdm["delta_dsci_1m"] = usdm["DSCI"] - usdm["dsci_prev"]
    usdm["delta_dsci_2m"] = g_u["DSCI"].shift(-1) - usdm["dsci_prev"]
    usdm["delta_d24_1m"] = usdm["D2_D4_pct"] - usdm["d24_prev"]

    # Point-in-polygon join USGS boreholes to US Counties
    gw_meta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_meta_clean.csv")
    pts_w = gpd.GeoDataFrame(
        gw_meta[["well_id", "lon", "lat", "cluster_5deg"]],
        geometry=gpd.points_from_xy(gw_meta["lon"], gw_meta["lat"]),
        crs="EPSG:4326",
    )
    w_cnty = gpd.sjoin(pts_w, counties[["FIPS", "geometry"]], how="inner", predicate="within")
    w_cnty = w_cnty[~w_cnty.index.duplicated(keep="first")].copy()

    # Build monthly borehole water-table elevation, calendar-month water-table percentile, and monthly CPC C_mo
    gw_d = pd.read_parquet(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_daily_72019.parquet")
    pr_d = pd.read_parquet(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "cpc_conus_wells_daily_precip_1999_2024.parquet")
    gw_d["date"] = pd.to_datetime(gw_d["date"])
    pr_d["date"] = pd.to_datetime(pr_d["date"])
    gw_d["year"] = gw_d["date"].dt.year.astype(int)
    gw_d["month"] = gw_d["date"].dt.month.astype(int)
    pr_d["year"] = pr_d["date"].dt.year.astype(int)
    pr_d["month"] = pr_d["date"].dt.month.astype(int)

    gw_mo = gw_d.groupby(["well_id", "year", "month"], as_index=False).agg(
        h_mean_m=("head_rel_m", "mean"),
        n_h_days=("head_rel_m", "count"),
    )
    gw_mo = gw_mo[gw_mo["n_h_days"] >= 15].copy()
    gw_mo["h_cal_pct"] = gw_mo.groupby(["well_id", "month"])["h_mean_m"].rank(pct=True, method="average")
    gw_mo["ym_int"] = gw_mo["year"] * 12 + gw_mo["month"]
    gw_mo = gw_mo.sort_values(["well_id", "ym_int"]).reset_index(drop=True)
    g_w = gw_mo.groupby("well_id", sort=False)
    gw_mo["h_prev_m"] = g_w["h_mean_m"].shift(1)
    gw_mo["h_prev_pct"] = g_w["h_cal_pct"].shift(1)
    gw_mo["h_next_m"] = g_w["h_mean_m"].shift(-1)
    gw_mo["h_next_pct"] = g_w["h_cal_pct"].shift(-1)
    gw_mo["ym_prev_chk"] = g_w["ym_int"].shift(1)
    gw_mo["ym_next_chk"] = g_w["ym_int"].shift(-1)
    # Require contiguous months (no multi-month gap bridging)
    gw_mo = gw_mo[(gw_mo["ym_prev_chk"] == gw_mo["ym_int"] - 1) & (gw_mo["ym_next_chk"] == gw_mo["ym_int"] + 1)].copy()

    pr_clean = pr_d[pr_d["p_cpc_mm"].notna() & (pr_d["p_cpc_mm"] >= 0.0)].copy()
    pr_mo = pr_clean.groupby(["well_id", "year", "month"], as_index=False).agg(
        p_month_mm=("p_cpc_mm", "sum"),
        p_max1d_mm=("p_cpc_mm", "max"),
        n_p_days=("p_cpc_mm", "count"),
    )
    pr_mo = pr_mo[(pr_mo["n_p_days"] >= 25) & (pr_mo["p_month_mm"] >= 15.0)].copy()
    pr_mo["c_mo"] = pr_mo["p_max1d_mm"] / pr_mo["p_month_mm"]
    pr_mo["pmo_cal_pct"] = pr_mo.groupby(["well_id", "month"])["p_month_mm"].rank(pct=True, method="average")
    pr_mo["ym_int"] = pr_mo["year"] * 12 + pr_mo["month"]
    pr_mo = pr_mo.sort_values(["well_id", "ym_int"]).reset_index(drop=True)
    pr_mo["p_lead1_mm"] = pr_mo.groupby("well_id", sort=False)["p_month_mm"].shift(-1).fillna(0.0)

    panel_u = gw_mo.merge(pr_mo[["well_id", "ym_int", "p_month_mm", "c_mo", "pmo_cal_pct", "p_lead1_mm"]], on=["well_id", "ym_int"], how="inner")
    panel_u = panel_u.merge(w_cnty[["well_id", "FIPS", "cluster_5deg", "lat"]], on="well_id", how="inner")
    panel_u = panel_u.merge(
        usdm[["FIPS", "ym_int", "DSCI", "dsci_prev", "d14_prev", "d24_prev", "D2_D4_pct", "delta_dsci_1m", "delta_dsci_2m", "delta_d24_1m"]],
        on=["FIPS", "ym_int"],
        how="inner",
    )
    # Exclude northern frozen winter months cleanly
    panel_u = panel_u[~((panel_u["lat"] >= 38.0) & (panel_u["month"].isin([12, 1, 2])))].copy()

    # Official USDM Operational Drought-Relief Months:
    # County was in USDM drought in month m-1 (DSCI_{m-1} >= 150 or D1-D4 >= 50%) AND official USDM lowers DSCI by >= 50 points
    # (or D2-D4 retreats by >= 20 percentage points) during a wet relief month (P_month >= 25 mm)
    relief = panel_u[
        ((panel_u["dsci_prev"] >= 150.0) | (panel_u["d14_prev"] >= 50.0))
        & ((panel_u["delta_dsci_1m"] <= -50.0) | (panel_u["delta_dsci_2m"] <= -60.0) | (panel_u["delta_d24_1m"] <= -20.0))
        & (panel_u["p_month_mm"] >= 25.0)
    ].copy()

    relief["gw_unrecovered_drought_p25"] = (relief["h_next_pct"] < 0.25).astype(float)
    relief["gw_nonpos_dh"] = ((relief["h_next_m"] - relief["h_prev_m"]) <= 0.0).astype(float)
    relief["gw_mirage_either"] = ((relief["h_next_pct"] < 0.25) | ((relief["h_next_m"] - relief["h_prev_m"]) <= 0.0)).astype(float)
    relief["c_mo_regime"] = np.where(
        relief["c_mo"] < 0.25, "1_Distributed_Soaking_Cmo_lt_0p25",
        np.where(relief["c_mo"] < 0.40, "2_Intermediate_Cmo_0p25_0p40", "3_Whiplash_Relief_Cmo_ge_0p40")
    )

    usdm_summary = []
    for samp_lbl, r_sub in [
        ("All_USDM_Operational_Relief_Months", relief),
        ("USDM_Relief_with_Initial_Aquifer_Drought_preP25", relief[relief["h_prev_pct"] < 0.25].copy()),
    ]:
        for reg_c, grp_u in r_sub.groupby("c_mo_regime", sort=True):
            usdm_summary.append({
                "sample": samp_lbl,
                "c_mo_regime": reg_c,
                "n_well_months": int(len(grp_u)),
                "n_wells": int(grp_u["well_id"].nunique()),
                "n_counties": int(grp_u["FIPS"].nunique()),
                "n_clusters_5deg": int(grp_u["cluster_5deg"].nunique()),
                "mean_p_month_mm": round(float(grp_u["p_month_mm"].mean()), 2),
                "mean_delta_dsci": round(float(grp_u["delta_dsci_1m"].mean()), 1),
                "mean_c_mo": round(float(grp_u["c_mo"].mean()), 4),
                "gw_still_in_drought_p25_pct": round(100.0 * float(grp_u["gw_unrecovered_drought_p25"].mean()), 2),
                "gw_nonpos_head_change_pct": round(100.0 * float(grp_u["gw_nonpos_dh"].mean()), 2),
                "gw_operational_mirage_either_pct": round(100.0 * float(grp_u["gw_mirage_either"].mean()), 2),
            })

    # Within-(Well x Calendar-Month) or Within-Well + Season FE regression on USDM relief months
    relief["fe_well_seas"] = relief["well_id"].astype(str) + "_S" + ((relief["month"] % 12) // 3).astype(str)
    relief["ln_pmo"] = np.log(relief["p_month_mm"])
    usdm_fe = []
    for y_u in ["gw_unrecovered_drought_p25", "gw_nonpos_dh", "gw_mirage_either"]:
        sub = relief[[y_u, "c_mo", "p_month_mm", "ln_pmo", "p_lead1_mm", "h_prev_pct", "dsci_prev", "fe_well_seas", "cluster_5deg", "well_id"]].dropna().copy()
        sub = sub[sub.groupby("fe_well_seas")[y_u].transform("count") >= 2].copy()
        num_c = [y_u, "c_mo", "p_month_mm", "ln_pmo", "p_lead1_mm", "h_prev_pct", "dsci_prev"]
        dm = sub[num_c] - sub.groupby("fe_well_seas")[num_c].transform("mean")
        yv = dm[y_u].values.astype(np.float64)
        Xv = dm[["c_mo", "p_month_mm", "ln_pmo", "p_lead1_mm", "h_prev_pct", "dsci_prev"]].values.astype(np.float64)
        n_o, kk = Xv.shape
        n_f = int(sub["fe_well_seas"].nunique())
        n_cl = int(sub["cluster_5deg"].nunique())
        xtx_i = np.linalg.pinv(Xv.T @ Xv)
        bv = xtx_i @ (Xv.T @ yv)
        res = yv - Xv @ bv
        clc = pd.Categorical(sub["cluster_5deg"]).codes
        cls = np.zeros((n_cl, kk), dtype=np.float64)
        np.add.at(cls, clc, Xv * res[:, None])
        cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_o - 1.0) / max(1, n_o - n_f - kk))
        cov = cadj * (xtx_i @ (cls.T @ cls) @ xtx_i)
        b0 = float(bv[0])
        se0 = float(np.sqrt(max(cov[0, 0], 1e-18)))
        t0 = b0 / se0
        p0 = float(2.0 * stats.t.sf(abs(t0), df=max(1, n_cl - 1)))
        usdm_fe.append({
            "outcome": y_u,
            "n_relief_well_months": int(n_o),
            "n_wells": int(sub["well_id"].nunique()),
            "n_clusters_5deg": int(n_cl),
            "baseline_mirage_pct": round(100.0 * float(sub[y_u].mean()), 2),
            "beta_per_unit_c_mo": round(b0, 4),
            "delta_pctpt_per_0p25_c_mo": round(100.0 * 0.25 * b0, 2),
            "se_cluster": round(se0, 4),
            "t_stat": round(t0, 3),
            "p_value": p0,
        })

    df_u_sum = pd.DataFrame(usdm_summary)
    df_u_fe = pd.DataFrame(usdm_fe)
    df_u_sum.to_csv(assert_safe_write(out_dir / "phase6a_usdm_operational_mirage_rates.csv"), index=False)
    df_u_fe.to_csv(assert_safe_write(out_dir / "phase6a_usdm_operational_mirage_fe.csv"), index=False)
    return df_u_sum, df_u_fe


def main() -> None:
    t0 = time.time()
    print(">>> [Phase 6A - Script 20] Starting Operational 'False Drought Termination' Mirage & USDM Audit...")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase6_upgrade")
    out_dir.mkdir(parents=True, exist_ok=True)
    proc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "processed")

    riv_df, gw_df = build_global_river_and_borehole_mirage_panels()
    pd.concat([riv_df, gw_df], ignore_index=True).to_parquet(
        assert_safe_write(proc_dir / "phase6_drought_termination_mirage_events.parquet"), index=False
    )

    r_rates, r_fe = analyze_mirage_contrasts_and_fe(riv_df, "Tier1_Expanded_Global_Rivers")
    g_rates, g_fe = analyze_mirage_contrasts_and_fe(gw_df, "Tier2_USGS_Daily_Boreholes")

    rates_df = pd.DataFrame(r_rates + g_rates)
    fe_df = pd.DataFrame(r_fe + g_fe)
    rates_df.to_csv(assert_safe_write(out_dir / "phase6a_false_drought_recovery_rates.csv"), index=False)
    fe_df.to_csv(assert_safe_write(out_dir / "phase6a_false_drought_recovery_fe.csv"), index=False)

    print("\n--- False Drought Recovery Mirage & Compound Whiplash Trap Rates (Soaking vs Whiplash) ---")
    print(rates_df[[
        "tier", "sample", "c15_regime", "n_events", "mean_p15_mm",
        "false_recovery_still_drought_p25_pct", "false_recovery_nonpos_gain_pct",
        "false_recovery_unrecovered_either_pct", "compound_whiplash_trap_pct",
    ]].to_string(index=False))

    print("\n--- Within-(Station x Season) Iso-Volume FE Slopes on False Drought Recovery & Whiplash Trap ---")
    print(fe_df.to_string(index=False))

    u_sum, u_fe = run_usdm_operational_mirage_audit(out_dir)
    print("\n--- Official US Drought Monitor (USDM) Operational Groundwater Mirage Rates (2000-2024) ---")
    print(u_sum.to_string(index=False))
    print("\n--- USDM Operational Groundwater Mirage Within-(Well x Season) FE Regressions ---")
    print(u_fe.to_string(index=False))

    manifest = {
        "elapsed_sec": round(time.time() - t0, 2),
        "river_termination_events": int(len(riv_df)),
        "river_stations": int(riv_df["station_id"].nunique()),
        "borehole_termination_events": int(len(gw_df)),
        "borehole_stations": int(gw_df["station_id"].nunique()),
    }
    assert_safe_write(out_dir / "phase6a_script20_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\n>>> [Phase 6A - Script 20] COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
