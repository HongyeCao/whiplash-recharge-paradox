#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 0 - Step 2: MVP Empirical Signal Probe for 'The Whiplash Recharge Paradox'
Project: Drought-to-deluge hydroclimate whiplash & groundwater/baseflow recharge efficiency
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

Core Hypothesis Test (Zero Confirmation Bias):
  Within-catchment & within-well matched-storm fixed effects:
    Compare Drought-Antecedent storms (90-day seasonal antecedent P <= P20)
    vs. Normal-Antecedent storms (90-day seasonal antecedent P in [P40, P75])
    matched within the SAME station, SAME season (|dDOY| <= 45 d),
    SAME storm total precipitation (|dP_storm| / P_storm <= 20%),
    and SAME peak 1-day intensity stratum:
      - Moderate : P50 - P80
      - Heavy    : P80 - P95
      - Extreme  : > P95
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import warnings
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy import stats

try:
    import xarray as xr
except ImportError:
    xr = None

try:
    from numba import njit
except ImportError:
    def njit(*args, **kwargs):  # Graceful fallback if numba is absent
        def wrapper(fn):
            return fn
        return wrapper

warnings.filterwarnings("ignore", category=RuntimeWarning)

# ==============================================================================
# 1. HARD ISOLATION & DETERMINISTIC SEED
# ==============================================================================
SEED = 20261213
WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_WRITE_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]


def assert_safe_write_path(target: Path) -> Path:
    resolved = target.resolve()
    for protected in FORBIDDEN_WRITE_ROOTS:
        if resolved == protected or protected in resolved.parents:
            raise PermissionError(
                f"[ISOLATION VIOLATION] Attempted write inside protected read-only root: {resolved}"
            )
    if not (resolved == WORKSPACE_ROOT or WORKSPACE_ROOT in resolved.parents):
        raise PermissionError(
            f"[ISOLATION VIOLATION] Output path {resolved} is outside {WORKSPACE_ROOT}"
        )
    return resolved


# ==============================================================================
# 2. DIGITAL BASEFLOW SEPARATION & RECESSION KERNELS
# ==============================================================================
@njit
def lyne_hollick_3pass(q: np.ndarray, alpha: float = 0.925) -> Tuple[np.ndarray, np.ndarray]:
    """Three-pass (forward-backward-forward) Lyne-Hollick digital filter."""
    n = len(q)
    qb_curr = q.copy()

    for pass_idx in range(3):
        qf = np.zeros(n, dtype=np.float64)
        if pass_idx % 2 == 0:
            # Forward pass
            for i in range(1, n):
                val = alpha * qf[i - 1] + 0.5 * (1.0 + alpha) * (qb_curr[i] - qb_curr[i - 1])
                if val < 0.0:
                    val = 0.0
                elif val > qb_curr[i]:
                    val = qb_curr[i]
                qf[i] = val
        else:
            # Backward pass
            for i in range(n - 2, -1, -1):
                val = alpha * qf[i + 1] + 0.5 * (1.0 + alpha) * (qb_curr[i] - qb_curr[i + 1])
                if val < 0.0:
                    val = 0.0
                elif val > qb_curr[i]:
                    val = qb_curr[i]
                qf[i] = val
        qb_curr = np.maximum(0.0, qb_curr - qf)

    qb = np.minimum(q, np.maximum(0.0, qb_curr))
    qq = np.maximum(0.0, q - qb)
    return qq, qb


@njit
def eckhardt_filter(q: np.ndarray, alpha: float = 0.98, bfi_max: float = 0.80) -> Tuple[np.ndarray, np.ndarray]:
    """Eckhardt (2005) two-parameter recursive digital baseflow filter."""
    n = len(q)
    qb = np.zeros(n, dtype=np.float64)
    qb[0] = min(q[0], q[0] * bfi_max)
    denom = 1.0 - alpha * bfi_max
    c1 = (1.0 - bfi_max) * alpha / denom
    c2 = (1.0 - alpha) * bfi_max / denom

    for i in range(1, n):
        val = c1 * qb[i - 1] + c2 * q[i]
        if val < 0.0:
            val = 0.0
        elif val > q[i]:
            val = q[i]
        qb[i] = val

    qq = np.maximum(0.0, q - qb)
    return qq, qb


def estimate_recession_k(qb: np.ndarray, p: np.ndarray) -> float:
    """Estimate master daily baseflow recession constant k during rain-free decays."""
    dry_mask = (
        (p[2:] < 0.2) & (p[1:-1] < 0.2) & (p[:-2] < 0.2)
        & (qb[2:] > 0.02) & (qb[1:-1] > qb[2:])
    )
    if np.sum(dry_mask) < 20:
        return 0.965
    ratios = qb[2:][dry_mask] / qb[1:-1][dry_mask]
    ratios = ratios[(ratios >= 0.80) & (ratios <= 0.998)]
    if len(ratios) < 10:
        return 0.965
    return float(np.clip(np.median(ratios), 0.88, 0.995))


# ==============================================================================
# 3. STORM DELINEATION, ANTECEDENT PERCENTILES & WITHIN-STATION MATCHING
# ==============================================================================
def circular_doy_diff(doy1: int, doy2: int) -> int:
    diff = abs(int(doy1) - int(doy2))
    return min(diff, 366 - diff)


def compute_seasonal_ant90_percentile(dates: pd.DatetimeIndex, p: np.ndarray) -> np.ndarray:
    """
    Compute antecedent 90-day cumulative precipitation over [t-91, t-2]
    (2-day pre-storm buffer prevents storm front leakage) and rank it into
    within-station, same-season (+/- 30 DOY) empirical percentiles [0, 1].
    """
    n = len(p)
    csum = np.concatenate([[0.0], np.cumsum(np.where(np.isnan(p), 0.0, p))])
    ant90 = np.full(n, np.nan, dtype=np.float64)
    if n <= 95:
        return ant90

    idx = np.arange(92, n)
    # Sum over [t-91, t-2] inclusive -> csum[t-1] - csum[t-91]
    ant90[idx] = csum[idx - 1] - csum[idx - 91]

    doys = dates.dayofyear.values
    pct = np.full(n, np.nan, dtype=np.float64)

    # Precompute empirical percentile per 10-day DOY bin (+/- 30 days seasonal window)
    for center_doy in range(1, 367, 10):
        d_dist = np.minimum(np.abs(doys - center_doy), 366 - np.abs(doys - center_doy))
        ref_mask = (d_dist <= 30) & np.isfinite(ant90)
        target_mask = (d_dist <= 5) & np.isfinite(ant90)
        if np.sum(ref_mask) < 60 or np.sum(target_mask) == 0:
            continue
        ref_sorted = np.sort(ant90[ref_mask])
        ranks = np.searchsorted(ref_sorted, ant90[target_mask], side="right")
        pct[target_mask] = ranks / float(len(ref_sorted))

    return pct


def delineate_storms(
    p: np.ndarray,
    wet_thresh_mm: float = 1.0,
    min_storm_total_mm: float = 10.0,
    min_inter_event_dry_days: int = 4,
) -> List[Tuple[int, int]]:
    """
    Delineate discrete storm events:
    - Wet days: P >= wet_thresh_mm (bridging single 1-day dry gaps inside synoptic systems).
    - Minimum inter-event separation >= min_inter_event_dry_days to isolate storm responses.
    - Total storm precipitation >= min_storm_total_mm.
    """
    n = len(p)
    wet = (p >= wet_thresh_mm).astype(np.int8)
    # Bridge isolated 1-day dry gap between wet days
    for i in range(1, n - 1):
        if wet[i] == 0 and wet[i - 1] == 1 and wet[i + 1] == 1:
            wet[i] = 1

    raw_events: List[Tuple[int, int]] = []
    i = 0
    while i < n:
        if wet[i] == 1:
            j = i
            while j + 1 < n and wet[j + 1] == 1:
                j += 1
            raw_events.append((i, j))
            i = j + 1
        else:
            i += 1

    valid_events: List[Tuple[int, int]] = []
    for idx_ev, (s, e) in enumerate(raw_events):
        if s < 95 or e + 32 >= n:
            continue
        # Ensure clean pre-storm separation from previous wet spell
        if idx_ev > 0 and (s - raw_events[idx_ev - 1][1]) < min_inter_event_dry_days:
            continue
        p_tot = float(np.nansum(p[s : e + 1]))
        if p_tot >= min_storm_total_mm:
            valid_events.append((s, e))

    return valid_events


def assign_intensity_stratum(pmax_val: float, q50: float, q80: float, q95: float) -> Optional[str]:
    if pmax_val < q50:
        return None
    if pmax_val < q80:
        return "P50_P80_Moderate"
    if pmax_val < q95:
        return "P80_P95_Heavy"
    return "GT_P95_Extreme"


def match_drought_vs_normal_storms(events_df: pd.DataFrame) -> pd.DataFrame:
    """
    1:1 greedy optimal within-station matching without replacement:
    Match each Drought-antecedent storm (ant90_pct <= 0.20) with the closest
    Normal-antecedent storm (0.40 <= ant90_pct <= 0.75) in the SAME station satisfying:
      1) Same intensity stratum (P50-P80, P80-P95, or >P95)
      2) Circular DOY difference <= 45 days (same season)
      3) Total storm rainfall relative difference <= 20%
    """
    if events_df.empty:
        return pd.DataFrame()

    drought_evs = events_df[events_df["ant90_pct"] <= 0.20].copy()
    normal_evs = events_df[(events_df["ant90_pct"] >= 0.40) & (events_df["ant90_pct"] <= 0.75)].copy()

    if drought_evs.empty or normal_evs.empty:
        return pd.DataFrame()

    used_normal_idx = set()
    pairs: List[Dict[str, Any]] = []

    # Sort extreme storms first so rare >P95 whiplash events get priority matching
    stratum_order = {"GT_P95_Extreme": 0, "P80_P95_Heavy": 1, "P50_P80_Moderate": 2}
    drought_evs["_prio"] = drought_evs["stratum"].map(stratum_order)
    drought_evs = drought_evs.sort_values(["_prio", "p_max1d"], ascending=[True, False])

    for d_idx, d_row in drought_evs.iterrows():
        cands = normal_evs[
            (~normal_evs.index.isin(used_normal_idx))
            & (normal_evs["stratum"] == d_row["stratum"])
        ]
        if cands.empty:
            continue

        best_idx = None
        best_dist = 1e9
        for n_idx, n_row in cands.iterrows():
            doy_gap = circular_doy_diff(int(d_row["doy"]), int(n_row["doy"]))
            if doy_gap > 45:
                continue
            rel_p_diff = abs(d_row["p_storm"] - n_row["p_storm"]) / max(d_row["p_storm"], 1e-6)
            if rel_p_diff > 0.20:
                continue
            rel_pmax_diff = abs(d_row["p_max1d"] - n_row["p_max1d"]) / max(d_row["p_max1d"], 1e-6)
            dist = rel_p_diff + 0.5 * rel_pmax_diff + 0.005 * doy_gap
            if dist < best_dist:
                best_dist = dist
                best_idx = n_idx

        if best_idx is not None:
            used_normal_idx.add(best_idx)
            n_row = normal_evs.loc[best_idx]
            pair_rec: Dict[str, Any] = {
                "station_id": d_row["station_id"],
                "stratum": d_row["stratum"],
                "d_date": d_row["start_date"],
                "n_date": n_row["start_date"],
                "d_ant90_pct": d_row["ant90_pct"],
                "n_ant90_pct": n_row["ant90_pct"],
                "d_p_storm": d_row["p_storm"],
                "n_p_storm": n_row["p_storm"],
                "d_p_max1d": d_row["p_max1d"],
                "n_p_max1d": n_row["p_max1d"],
            }
            for metric in d_row.index:
                if metric.startswith("m_"):
                    pair_rec[f"d_{metric}"] = float(d_row[metric])
                    pair_rec[f"n_{metric}"] = float(n_row[metric])
                    pair_rec[f"diff_{metric}"] = float(d_row[metric] - n_row[metric])
            pairs.append(pair_rec)

    return pd.DataFrame(pairs)


# ==============================================================================
# 4. TIER 1 (CARAVAN STREAMFLOW) & TIER 2 (USGS GROUNDWATER) STATION WORKERS
# ==============================================================================
def find_col(cols: List[str], candidates: List[str]) -> Optional[str]:
    cols_low = {c.lower(): c for c in cols}
    for cand in candidates:
        if cand.lower() in cols_low:
            return cols_low[cand.lower()]
    for cand in candidates:
        for cl, orig in cols_low.items():
            if cand.lower() in cl:
                return orig
    return None


def load_station_timeseries(fpath: Path) -> Optional[pd.DataFrame]:
    ext = fpath.suffix.lower()
    try:
        if ext in {".nc", ".nc4"} and xr is not None:
            with xr.open_dataset(fpath) as ds:
                df = ds.to_dataframe().reset_index()
        elif ext == ".parquet":
            df = pd.read_parquet(fpath)
            if isinstance(df.index, pd.DatetimeIndex):
                df = df.reset_index()
        elif ext == ".csv":
            df = pd.read_csv(fpath, low_memory=False)
        else:
            return None
        return df
    except Exception:
        return None


def process_single_caravan_basin(fpath_str: str) -> Optional[pd.DataFrame]:
    fpath = Path(fpath_str)
    df = load_station_timeseries(fpath)
    if df is None or len(df) < 1000:
        return None

    cols = list(df.columns)
    date_col = find_col(cols, ["date", "time", "datetime", "valid_time"])
    q_col = find_col(cols, ["streamflow", "q_mm", "qobs", "runoff", "discharge_mm", "flow_mm"])
    p_col = find_col(cols, ["total_precipitation_sum", "precip", "prcp", "p_mm", "tp", "rain"])
    t_col = find_col(cols, ["temperature_2m_mean", "tmean", "temp_mean", "t2m", "air_temperature"])

    if date_col is None or q_col is None or p_col is None:
        return None

    df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
    df = df.dropna(subset=[date_col]).sort_values(date_col).drop_duplicates(subset=[date_col])
    df = df.set_index(date_col).asfreq("D")

    q = pd.to_numeric(df[q_col], errors="coerce").values.astype(np.float64)
    p = pd.to_numeric(df[p_col], errors="coerce").values.astype(np.float64)
    t_air = pd.to_numeric(df[t_col], errors="coerce").values.astype(np.float64) if t_col else None

    valid_mask = np.isfinite(q) & np.isfinite(p) & (q >= 0.0) & (p >= 0.0)
    if np.sum(valid_mask) < 1500:
        return None

    # Interpolate isolated 1-2 day gaps only for digital filter continuity; reject events with NaNs
    q_clean = pd.Series(np.where(q >= 0, q, np.nan)).interpolate(limit=2).values
    p_clean = np.where(np.isfinite(p) & (p >= 0), p, 0.0)

    valid_runs = np.isfinite(q_clean)
    qq_lh = np.full_like(q_clean, np.nan)
    qb_lh = np.full_like(q_clean, np.nan)
    qq_ek = np.full_like(q_clean, np.nan)
    qb_ek = np.full_like(q_clean, np.nan)

    # Filter contiguous valid segments
    padded = np.concatenate([[False], valid_runs, [False]])
    starts = np.where(padded[1:] & ~padded[:-1])[0]
    ends = np.where(~padded[1:] & padded[:-1])[0]
    for s_seg, e_seg in zip(starts, ends):
        if e_seg - s_seg < 365:
            continue
        seg_q = q_clean[s_seg:e_seg]
        qq1, qb1 = lyne_hollick_3pass(seg_q, 0.925)
        qq2, qb2 = eckhardt_filter(seg_q, 0.98, 0.80)
        qq_lh[s_seg:e_seg], qb_lh[s_seg:e_seg] = qq1, qb1
        qq_ek[s_seg:e_seg], qb_ek[s_seg:e_seg] = qq2, qb2

    rec_k = estimate_recession_k(np.nan_to_num(qb_lh, nan=0.0), p_clean)
    ant90_pct = compute_seasonal_ant90_percentile(df.index, p_clean)
    events = delineate_storms(p_clean, wet_thresh_mm=1.0, min_storm_total_mm=10.0, min_inter_event_dry_days=4)
    if len(events) < 15:
        return None

    pmax_all = np.array([np.max(p_clean[s : e + 1]) for s, e in events])
    q50, q80, q95 = np.quantile(pmax_all, [0.50, 0.80, 0.95])

    station_id = fpath.stem
    ev_records: List[Dict[str, Any]] = []

    for s, e in events:
        if not np.isfinite(ant90_pct[s]):
            continue
        # Require 100% observed streamflow across [s-3, e+30]
        if not np.all(valid_mask[s - 3 : e + 31]):
            continue
        # Reject freezing / snow-affected events if temperature is available
        if t_air is not None:
            t_win = t_air[s - 7 : e + 5]
            if np.any(np.isfinite(t_win)) and np.nanmean(t_win) <= 1.0:
                continue

        p_storm = float(np.sum(p_clean[s : e + 1]))
        p_max1d = float(np.max(p_clean[s : e + 1]))
        stratum = assign_intensity_stratum(p_max1d, q50, q80, q95)
        if stratum is None:
            continue

        # Truncate post-storm baseflow integration at e+30 or before next major storm (>5 mm/d)
        post_end = e + 30
        for t_chk in range(e + 4, e + 31):
            if p_clean[t_chk] >= 5.0:
                post_end = t_chk - 1
                break
        if post_end - e < 10:
            continue

        # 1) Quickflow mobilization efficiency (storm + 3d routing tail)
        qfe_lh = float(np.sum(qq_lh[s : min(e + 4, post_end + 1)]) / p_storm)
        qfe_ek = float(np.sum(qq_ek[s : min(e + 4, post_end + 1)]) / p_storm)

        # 2) Storm peak flow per unit storm rainfall
        q_peak_norm = float(np.max(q[s : min(e + 4, post_end + 1)]) / p_storm)

        # 3) Recession-counterfactual baseflow recharge efficiency (RTM-free!)
        qb0_lh = float(qb_lh[s - 1])
        steps = np.arange(1, post_end - s + 2, dtype=np.float64)
        qb_cf_lh = qb0_lh * (rec_k ** steps)
        dv_b_lh = float(np.sum(np.maximum(0.0, qb_lh[s : post_end + 1] - qb_cf_lh)))
        bce_lh = dv_b_lh / p_storm

        qb0_ek = float(qb_ek[s - 1])
        qb_cf_ek = qb0_ek * (rec_k ** steps)
        dv_b_ek = float(np.sum(np.maximum(0.0, qb_ek[s : post_end + 1] - qb_cf_ek)))
        bce_ek = dv_b_ek / p_storm

        # 4) Baseflow share of total mobilized storm response: dVb / (Qq + dVb)
        qq_vol_lh = float(np.sum(qq_lh[s : min(e + 4, post_end + 1)]))
        bri_lh = dv_b_lh / (qq_vol_lh + dv_b_lh + 1e-6) if (qq_vol_lh + dv_b_lh) > 0.1 else np.nan

        ev_records.append({
            "station_id": station_id,
            "start_date": str(df.index[s].date()),
            "doy": int(df.index[s].dayofyear),
            "ant90_pct": float(ant90_pct[s]),
            "p_storm": p_storm,
            "p_max1d": p_max1d,
            "stratum": stratum,
            "m_qfe_lh": qfe_lh,
            "m_qfe_ek": qfe_ek,
            "m_qpeak_norm": q_peak_norm,
            "m_bce30_lh": bce_lh,
            "m_bce30_ek": bce_ek,
            "m_bri_lh": bri_lh,
        })

    if len(ev_records) < 6:
        return None

    ev_df = pd.DataFrame(ev_records).dropna()
    return match_drought_vs_normal_storms(ev_df)


def detect_well_head_sign(col_name: str, param_code: Optional[str] = None) -> Tuple[float, str]:
    """
    Ensure +delta_h ALWAYS means upward water-table rise (positive aquifer recharge).
    USGS 72019 / depth-below-land-surface (DTW): larger value = deeper/drier -> flip sign (-1.0).
    USGS 62610 / 62611 / elevation / head: larger value = wetter -> keep sign (+1.0).
    """
    token = (col_name + " " + (param_code or "")).lower()
    dtw_markers = ("72019", "dtw", "depth", "below", "bls", "lev_va")
    elev_markers = ("62610", "62611", "elev", "head", "ngvd", "navd", "sl_lev")
    if any(m in token for m in elev_markers) and not any(m in token for m in ("72019", "dtw", "below")):
        return 1.0, "elevation_positive_up"
    if any(m in token for m in dtw_markers):
        return -1.0, "depth_to_water_inverted_to_positive_up"
    return 1.0, "default_positive_up"


def process_single_usgs_well_df(
    station_id: str,
    df_well: pd.DataFrame,
    date_col: str,
    gw_col: str,
    p_col: str,
    t_col: Optional[str] = None,
    unit_to_m: float = 1.0,
    sign_mult: float = 1.0,
) -> Optional[pd.DataFrame]:
    """Compute within-well matched-storm water-table rise efficiency (delta_h_m / P_storm_mm)."""
    df = df_well.copy()
    df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
    df = df.dropna(subset=[date_col]).sort_values(date_col).drop_duplicates(subset=[date_col])
    df = df.set_index(date_col).asfreq("D")

    if len(df) < 1000:
        return None

    # Convert to hydraulic head relative orientation (meters, + = upward rise)
    h = pd.to_numeric(df[gw_col], errors="coerce").values.astype(np.float64) * sign_mult * unit_to_m
    p = pd.to_numeric(df[p_col], errors="coerce").values.astype(np.float64)
    t_air = pd.to_numeric(df[t_col], errors="coerce").values.astype(np.float64) if (t_col and t_col in df.columns) else None

    valid_h = np.isfinite(h)
    if np.sum(valid_h) < 1000 or np.sum(np.isfinite(p) & (p > 0)) < 100:
        return None

    p_clean = np.where(np.isfinite(p) & (p >= 0), p, 0.0)
    ant90_pct = compute_seasonal_ant90_percentile(df.index, p_clean)
    events = delineate_storms(p_clean, wet_thresh_mm=1.0, min_storm_total_mm=10.0, min_inter_event_dry_days=4)
    if len(events) < 12:
        return None

    pmax_all = np.array([np.max(p_clean[s : e + 1]) for s, e in events])
    q50, q80, q95 = np.quantile(pmax_all, [0.50, 0.80, 0.95])

    ev_records: List[Dict[str, Any]] = []
    for s, e in events:
        if not np.isfinite(ant90_pct[s]):
            continue
        if not np.all(valid_h[s - 10 : e + 16]):
            continue
        if t_air is not None:
            t_win = t_air[s - 7 : e + 5]
            if np.any(np.isfinite(t_win)) and np.nanmean(t_win) <= 1.0:
                continue

        p_storm = float(np.sum(p_clean[s : e + 1]))
        p_max1d = float(np.max(p_clean[s : e + 1]))
        stratum = assign_intensity_stratum(p_max1d, q50, q80, q95)
        if stratum is None:
            continue

        post_end = e + 15
        for t_chk in range(e + 2, e + 16):
            if p_clean[t_chk] >= 5.0:
                post_end = t_chk - 1
                break
        if post_end <= e + 1:
            continue

        # Raw water-table rise (mm of head rise per mm of storm rainfall = m * 1000 / mm)
        h0 = float(np.median(h[s - 3 : s]))
        h_peak = float(np.max(h[s : post_end + 1]))
        dh_raw_mm_per_mm = (h_peak - h0) * 1000.0 / p_storm

        # Pre-storm 10-day linear recession detrended counterfactual rise
        x_pre = np.arange(-10, 0, dtype=np.float64)
        y_pre = h[s - 10 : s]
        slope = float(np.polyfit(x_pre, y_pre, 1)[0])
        # Clamp pre-storm slope to physical recession (<= 0) so pre-storm rises don't distort counterfactual
        slope_rec = min(0.0, slope)
        t_peak_offset = int(np.argmax(h[s : post_end + 1])) + 1
        h_cf_at_peak = h[s - 1] + slope_rec * t_peak_offset
        dh_cf_mm_per_mm = max(0.0, h_peak - h_cf_at_peak) * 1000.0 / p_storm

        ev_records.append({
            "station_id": str(station_id),
            "start_date": str(df.index[s].date()),
            "doy": int(df.index[s].dayofyear),
            "ant90_pct": float(ant90_pct[s]),
            "p_storm": p_storm,
            "p_max1d": p_max1d,
            "stratum": stratum,
            "m_dh_raw": dh_raw_mm_per_mm,
            "m_dh_cf": dh_cf_mm_per_mm,
        })

    if len(ev_records) < 6:
        return None

    return match_drought_vs_normal_storms(pd.DataFrame(ev_records).dropna())


# ==============================================================================
# 5. STATION-CLUSTERED BOOTSTRAP & SUMMARY STATISTICS
# ==============================================================================
def cluster_bootstrap_summary(
    pairs_df: pd.DataFrame,
    metric_base: str,
    n_boot: int = 2000,
    seed: int = SEED,
) -> Dict[str, Any]:
    """Station-clustered (block) bootstrap 95% CI on paired within-station storm differences."""
    d_col = f"d_{metric_base}"
    n_col = f"n_{metric_base}"
    diff_col = f"diff_{metric_base}"

    sub = pairs_df[[ "station_id", d_col, n_col, diff_col ]].dropna()
    n_pairs = len(sub)
    if n_pairs < 10:
        return {"n_pairs": n_pairs, "n_stations": int(sub["station_id"].nunique()), "insufficient": True}

    # Aggregate to station-level mean first for equal-station-weight & cluster bootstrap
    st_grp = sub.groupby("station_id", as_index=False).agg(
        d_val=(d_col, "mean"),
        n_val=(n_col, "mean"),
        diff_val=(diff_col, "mean"),
        d_med=(d_col, "median"),
        n_med=(n_col, "median"),
        diff_med=(diff_col, "median"),
    )
    n_stations = len(st_grp)
    rng = np.random.default_rng(seed)

    diffs_mean = st_grp["diff_val"].values
    d_vals = st_grp["d_val"].values
    n_vals = st_grp["n_val"].values

    boot_diffs = np.empty(n_boot, dtype=np.float64)
    boot_rel_pct = np.empty(n_boot, dtype=np.float64)
    for b in range(n_boot):
        idx = rng.integers(0, n_stations, size=n_stations)
        boot_diffs[b] = np.mean(diffs_mean[idx])
        denom = np.mean(n_vals[idx])
        boot_rel_pct[b] = 100.0 * boot_diffs[b] / denom if abs(denom) > 1e-8 else np.nan

    ci_low, ci_high = np.nanpercentile(boot_diffs, [2.5, 97.5])
    rel_low, rel_high = np.nanpercentile(boot_rel_pct, [2.5, 97.5])

    mean_d = float(np.mean(d_vals))
    mean_n = float(np.mean(n_vals))
    mean_diff = float(np.mean(diffs_mean))
    rel_change_pct = 100.0 * mean_diff / mean_n if abs(mean_n) > 1e-8 else np.nan

    try:
        _, p_wilcox = stats.wilcoxon(st_grp["diff_val"].values, zero_method="wilcox")
    except Exception:
        p_wilcox = np.nan

    return {
        "metric": metric_base,
        "n_pairs": int(n_pairs),
        "n_stations": int(n_stations),
        "drought_mean": round(mean_d, 5),
        "normal_mean": round(mean_n, 5),
        "paired_diff_mean": round(mean_diff, 5),
        "ci95_low": round(float(ci_low), 5),
        "ci95_high": round(float(ci_high), 5),
        "rel_change_pct": round(float(rel_change_pct), 2),
        "rel_ci95_low_pct": round(float(rel_low), 2),
        "rel_ci95_high_pct": round(float(rel_high), 2),
        "station_median_diff": round(float(np.median(st_grp["diff_med"].values)), 5),
        "wilcoxon_p": float(p_wilcox),
    }


# ==============================================================================
# 6. AUTO-DISCOVERY FROM MANIFEST + ATTRIBUTE MERGING
# ==============================================================================
def discover_paths_from_manifest(manifest_path: Path) -> Tuple[List[Path], List[Path], List[Path]]:
    """Auto-locate Caravan timeseries files, Caravan attributes, and USGS GW files."""
    if not manifest_path.exists():
        return [], [], []
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cands = manifest.get("tier_candidate_summary", {})

    caravan_files: List[Path] = []
    for grp in cands.get("tier1_caravan_daily", []):
        d = Path(grp["directory"])
        ext = grp["extension"]
        if d.exists() and grp["file_count"] >= 20:
            caravan_files.extend(sorted(d.glob(f"*{ext}")))

    attr_files: List[Path] = []
    for grp in cands.get("tier1_caravan_attributes", []):
        d = Path(grp["directory"])
        ext = grp["extension"]
        if d.exists():
            attr_files.extend(sorted(d.glob(f"*{ext}")))

    usgs_files: List[Path] = []
    for grp in cands.get("tier2_usgs_gw_daily", []):
        d = Path(grp["directory"])
        ext = grp["extension"]
        if d.exists():
            usgs_files.extend(sorted(d.glob(f"*{ext}")))

    return caravan_files, attr_files, usgs_files


def load_caravan_attributes(attr_files: List[Path]) -> pd.DataFrame:
    """Load basin Aridity Index (AI) and topsoil clay fraction if available."""
    dfs = []
    for fp in attr_files:
        try:
            if fp.suffix.lower() == ".csv":
                d = pd.read_csv(fp, low_memory=False)
            elif fp.suffix.lower() == ".parquet":
                d = pd.read_parquet(fp)
            else:
                continue
            id_col = find_col(list(d.columns), ["gauge_id", "station_id", "basin_id", "id"])
            if id_col:
                d = d.rename(columns={id_col: "station_id"})
                d["station_id"] = d["station_id"].astype(str)
                dfs.append(d)
        except Exception:
            continue

    if not dfs:
        return pd.DataFrame()

    # Merge horizontally across attribute tables sharing station_id, or concatenate across sub-datasets
    by_cols: Dict[str, List[pd.DataFrame]] = {}
    for d in dfs:
        sig = "|".join(sorted(d.columns[:5]))
        by_cols.setdefault(sig, []).append(d)

    concat_blocks = [pd.concat(v, ignore_index=True).drop_duplicates("station_id") for v in by_cols.values()]
    merged = concat_blocks[0]
    for blk in concat_blocks[1:]:
        new_cols = ["station_id"] + [c for c in blk.columns if c not in merged.columns]
        if len(new_cols) > 1:
            merged = merged.merge(blk[new_cols], on="station_id", how="outer")

    out = pd.DataFrame({"station_id": merged["station_id"]})
    ai_col = find_col(list(merged.columns), ["aridity", "ari_ix", "ai_mean"])
    clay_col = find_col(list(merged.columns), ["clay", "cly_pc", "soil_clay"])
    if ai_col:
        out["aridity_raw"] = pd.to_numeric(merged[ai_col], errors="coerce")
    if clay_col:
        out["clay_pct"] = pd.to_numeric(merged[clay_col], errors="coerce")
    return out.drop_duplicates("station_id")


def run_usgs_probe(usgs_paths: List[Path], workers: int, max_stations: Optional[int]) -> Tuple[pd.DataFrame, List[str]]:
    """Support both consolidated multi-well Parquet/CSV tables and per-well daily files."""
    audit_notes: List[str] = []
    all_pairs: List[pd.DataFrame] = []

    if not usgs_paths:
        return pd.DataFrame(), ["No USGS groundwater files supplied or auto-detected."]

    # Case A: Small number of consolidated multi-station Parquet/CSV tables
    if len(usgs_paths) <= 15:
        for fp in usgs_paths:
            df = load_station_timeseries(fp)
            if df is None or df.empty:
                continue
            cols = list(df.columns)
            id_col = find_col(cols, ["site_no", "station_id", "well_id", "usgs_id", "id"])
            date_col = find_col(cols, ["date", "datetime", "time", "lev_dt"])
            gw_col = find_col(cols, ["gwl", "dtw", "depth_to_water", "lev_va", "water_level", "head", "72019", "gw_level"])
            p_col = find_col(cols, ["precip", "prcp", "total_precipitation_sum", "p_mm", "tp", "rain"])
            t_col = find_col(cols, ["tmean", "temperature_2m_mean", "t2m", "temp"])

            if not (date_col and gw_col and p_col):
                continue

            sign_mult, sign_note = detect_well_head_sign(gw_col)
            unit_to_m = 0.3048 if any(k in gw_col.lower() for k in ("ft", "feet", "72019", "lev_va")) else 1.0
            audit_notes.append(
                f"Consolidated file {fp.name}: gw_col='{gw_col}', p_col='{p_col}', "
                f"sign={sign_mult} ({sign_note}), unit_to_m={unit_to_m}"
            )

            if id_col:
                grouped = list(df.groupby(id_col))
                if max_stations:
                    grouped = grouped[:max_stations]
                for sid, sub_df in grouped:
                    res = process_single_usgs_well_df(
                        str(sid), sub_df, date_col, gw_col, p_col, t_col, unit_to_m, sign_mult
                    )
                    if res is not None and not res.empty:
                        all_pairs.append(res)

    # Case B: Directory of per-well daily files
    else:
        target_files = usgs_paths[:max_stations] if max_stations else usgs_paths
        sample_df = load_station_timeseries(target_files[0])
        if sample_df is not None:
            cols = list(sample_df.columns)
            date_col = find_col(cols, ["date", "datetime", "time", "lev_dt"])
            gw_col = find_col(cols, ["gwl", "dtw", "depth_to_water", "lev_va", "water_level", "head", "72019", "gw_level"])
            p_col = find_col(cols, ["precip", "prcp", "total_precipitation_sum", "p_mm", "tp", "rain"])
            t_col = find_col(cols, ["tmean", "temperature_2m_mean", "t2m", "temp"])
            if date_col and gw_col and p_col:
                sign_mult, sign_note = detect_well_head_sign(gw_col)
                unit_to_m = 0.3048 if any(k in gw_col.lower() for k in ("ft", "feet", "72019", "lev_va")) else 1.0
                audit_notes.append(
                    f"Per-well files (n={len(target_files)}): gw_col='{gw_col}', p_col='{p_col}', "
                    f"sign={sign_mult} ({sign_note}), unit_to_m={unit_to_m}"
                )
                for fp in target_files:
                    wdf = load_station_timeseries(fp)
                    if wdf is None:
                        continue
                    res = process_single_usgs_well_df(
                        fp.stem, wdf, date_col, gw_col, p_col, t_col, unit_to_m, sign_mult
                    )
                    if res is not None and not res.empty:
                        all_pairs.append(res)

    if not all_pairs:
        return pd.DataFrame(), audit_notes
    return pd.concat(all_pairs, ignore_index=True), audit_notes


# ==============================================================================
# 7. MAIN EXECUTION ORCHESTRATOR
# ==============================================================================
def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 0.2 MVP Whiplash Recharge Paradox Signal Probe")
    parser.add_argument("--caravan-ts", type=str, nargs="*", default=None,
                        help="Optional explicit dir(s)/glob for Caravan daily timeseries (.nc/.parquet/.csv)")
    parser.add_argument("--caravan-attr", type=str, nargs="*", default=None,
                        help="Optional explicit dir(s)/files for Caravan basin attributes")
    parser.add_argument("--usgs-ts", type=str, nargs="*", default=None,
                        help="Optional explicit dir(s)/file(s) for USGS daily groundwater + precip")
    parser.add_argument("--workers", type=int, default=max(2, min(16, (os.cpu_count() or 4) - 2)))
    parser.add_argument("--max-stations", type=int, default=None,
                        help="Optional cap (e.g. 300) for rapid 60-second smoke test; omit for full run")
    parser.add_argument("--n-boot", type=int, default=2000)
    args = parser.parse_args()

    t0 = time.time()
    out_dir = assert_safe_write_path(WORKSPACE_ROOT / "outputs" / "mvp_probe")
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "readonly_asset_manifest.json"

    auto_caravan, auto_attr, auto_usgs = discover_paths_from_manifest(manifest_path)

    def resolve_cli_paths(cli_list: Optional[List[str]], fallback: List[Path]) -> List[Path]:
        if not cli_list:
            return fallback
        collected: List[Path] = []
        for item in cli_list:
            p = Path(item)
            if p.is_file():
                collected.append(p)
            elif p.is_dir():
                for ext in (".nc", ".parquet", ".csv", ".feather"):
                    collected.extend(sorted(p.rglob(f"*{ext}")))
        return collected

    caravan_files = resolve_cli_paths(args.caravan_ts, auto_caravan)
    attr_files = resolve_cli_paths(args.caravan_attr, auto_attr)
    usgs_files = resolve_cli_paths(args.usgs_ts, auto_usgs)

    if args.max_stations:
        caravan_files = caravan_files[: args.max_stations]

    print("=" * 82)
    print("[Phase 0.2] MVP Empirical Signal Probe — The Whiplash Recharge Paradox")
    print(f"Caravan candidate files : {len(caravan_files):,}")
    print(f"Attribute tables        : {len(attr_files):,}")
    print(f"USGS GW candidate files : {len(usgs_files):,}")
    print(f"Parallel workers        : {args.workers} | Cluster Bootstrap B={args.n_boot}")
    print("=" * 82)

    summary_rows: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------
    # TIER 1: CARAVAN STREAMFLOW MATCHED-STORM PROBE
    # ------------------------------------------------------------------
    if caravan_files:
        print("\n>>> Running Tier 1 Caravan Within-Catchment Matched-Storm Probe ...")
        caravan_pair_dfs: List[pd.DataFrame] = []
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(process_single_caravan_basin, str(fp)) for fp in caravan_files]
            for idx, fut in enumerate(as_completed(futs), 1):
                res = fut.result()
                if res is not None and not res.empty:
                    caravan_pair_dfs.append(res)
                if idx % 500 == 0 or idx == len(caravan_files):
                    print(f"    Processed {idx:,}/{len(caravan_files):,} basins | Matched basins={len(caravan_pair_dfs):,}")

        if caravan_pair_dfs:
            c_pairs = pd.concat(caravan_pair_dfs, ignore_index=True)

            # Attach attributes if available (Clay & Aridity stratification)
            attr_df = load_caravan_attributes(attr_files)
            if not attr_df.empty:
                c_pairs = c_pairs.merge(attr_df, on="station_id", how="left")

            pairs_out = assert_safe_write_path(out_dir / "tier1_caravan_matched_storm_pairs.parquet")
            c_pairs.to_parquet(pairs_out, index=False)

            tier1_metrics = [
                ("m_qfe_lh", "Quickflow Fraction of P (Lyne-Hollick)"),
                ("m_qfe_ek", "Quickflow Fraction of P (Eckhardt)"),
                ("m_qpeak_norm", "Normalized Peak Flow Q_peak / P_storm"),
                ("m_bce30_lh", "30d Counterfactual Baseflow Efficiency (LH)"),
                ("m_bce30_ek", "30d Counterfactual Baseflow Efficiency (Eckhardt)"),
                ("m_bri_lh", "Baseflow Share of Mobilized Runoff dVb/(Qq+dVb)"),
            ]

            for stratum in ["P50_P80_Moderate", "P80_P95_Heavy", "GT_P95_Extreme"]:
                sub_s = c_pairs[c_pairs["stratum"] == stratum]
                for m_code, m_label in tier1_metrics:
                    stat_dict = cluster_bootstrap_summary(sub_s, m_code, n_boot=args.n_boot)
                    if not stat_dict.get("insufficient"):
                        stat_dict.update({"tier": "Tier1_Caravan", "group": "All_Basins", "stratum": stratum, "label": m_label})
                        summary_rows.append(stat_dict)

            # Soil clay & aridity subgroup check on Extreme (>P95) storms if attributes exist
            if "clay_pct" in c_pairs.columns and c_pairs["clay_pct"].notna().sum() > 100:
                med_clay = float(c_pairs["clay_pct"].median())
                ext_df = c_pairs[c_pairs["stratum"] == "GT_P95_Extreme"]
                for grp_name, mask in [
                    (f"High_Clay_ge_{med_clay:.1f}pct", ext_df["clay_pct"] >= med_clay),
                    (f"Low_Clay_lt_{med_clay:.1f}pct", ext_df["clay_pct"] < med_clay),
                ]:
                    for m_code, m_label in [("m_qfe_lh", "Quickflow Fraction (LH)"), ("m_bce30_lh", "Baseflow Efficiency (LH)")]:
                        st_d = cluster_bootstrap_summary(ext_df[mask], m_code, n_boot=args.n_boot)
                        if not st_d.get("insufficient"):
                            st_d.update({"tier": "Tier1_Caravan_Soil", "group": grp_name, "stratum": "GT_P95_Extreme", "label": m_label})
                            summary_rows.append(st_d)

    # ------------------------------------------------------------------
    # TIER 2: USGS IN-SITU BOREHOLE RECHARGE PROBE
    # ------------------------------------------------------------------
    usgs_audit_notes: List[str] = []
    if usgs_files:
        print("\n>>> Running Tier 2 USGS Borehole Water-Table Rise Efficiency Probe ...")
        u_pairs, usgs_audit_notes = run_usgs_probe(usgs_files, args.workers, args.max_stations)
        for note in usgs_audit_notes:
            print(f"    [USGS Sign/Unit Audit] {note}")

        if not u_pairs.empty:
            u_out = assert_safe_write_path(out_dir / "tier2_usgs_matched_storm_pairs.parquet")
            u_pairs.to_parquet(u_out, index=False)

            for stratum in ["P50_P80_Moderate", "P80_P95_Heavy", "GT_P95_Extreme"]:
                sub_u = u_pairs[u_pairs["stratum"] == stratum]
                for m_code, m_label in [
                    ("m_dh_cf", "Detrended Water-Table Rise Efficiency (mm_head / mm_P)"),
                    ("m_dh_raw", "Raw Water-Table Rise Efficiency (mm_head / mm_P)"),
                ]:
                    stat_dict = cluster_bootstrap_summary(sub_u, m_code, n_boot=args.n_boot)
                    if not stat_dict.get("insufficient"):
                        stat_dict.update({"tier": "Tier2_USGS_Wells", "group": "All_Wells", "stratum": stratum, "label": m_label})
                        summary_rows.append(stat_dict)

    # ------------------------------------------------------------------
    # EXPORT SUMMARY TABLES & AUDIT REPORT
    # ------------------------------------------------------------------
    summary_df = pd.DataFrame(summary_rows)
    csv_out = assert_safe_write_path(out_dir / "mvp_whiplash_signal_summary.csv")
    json_out = assert_safe_write_path(out_dir / "mvp_whiplash_signal_report.json")

    if not summary_df.empty:
        col_order = [
            "tier", "group", "stratum", "metric", "label", "n_stations", "n_pairs",
            "drought_mean", "normal_mean", "paired_diff_mean", "ci95_low", "ci95_high",
            "rel_change_pct", "rel_ci95_low_pct", "rel_ci95_high_pct", "station_median_diff", "wilcoxon_p"
        ]
        summary_df = summary_df[[c for c in col_order if c in summary_df.columns]]
        summary_df.to_csv(csv_out, index=False)

        print("\n" + "=" * 105)
        print("MVP EMPIRICAL SIGNAL SUMMARY (DROUGHT-ANTECEDENT vs. MATCHED NORMAL-ANTECEDENT STORMS)")
        print("=" * 105)
        print(summary_df[[
            "tier", "group", "stratum", "metric", "n_stations", "n_pairs",
            "rel_change_pct", "rel_ci95_low_pct", "rel_ci95_high_pct", "wilcoxon_p"
        ]].to_string(index=False))
    else:
        print("\n[NOTE] No matched pairs generated automatically. Check manifest paths and pass explicit "
              "--caravan-ts / --usgs-ts arguments pointing to the exact cache directories.")

    report_payload = {
        "generated_elapsed_sec": round(time.time() - t0, 2),
        "seed": SEED,
        "n_boot": args.n_boot,
        "usgs_sign_unit_audit": usgs_audit_notes,
        "n_summary_rows": len(summary_rows),
        "summary_records": summary_rows,
    }
    report_bytes = json.dumps(report_payload, indent=2, ensure_ascii=False).encode("utf-8")
    json_out.write_bytes(report_bytes)

    print("\n" + "=" * 82)
    print(f"[DONE] Summary CSV : {csv_out}")
    print(f"       Report JSON : {json_out}")
    print(f"       SHA-256     : {hashlib.sha256(report_bytes).hexdigest()}")
    print(f"       Elapsed     : {time.time() - t0:.1f} s")
    print("=" * 82)


if __name__ == "__main__":
    main()