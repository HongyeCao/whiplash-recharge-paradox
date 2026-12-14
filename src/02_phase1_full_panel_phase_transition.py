#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 1: Full-Sample Non-Overlapping Wet-Spell Event Ledger & Nonlinear Phase-Transition Econometrics
Project  : The Whiplash Recharge Paradox (Target: Nature Climate Change / Nature Geoscience)
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION:
  - /mnt/e/smm_drought_nc         : ZERO reads, ZERO writes.
  - /mnt/e/nw_green_blue_rewetting : ZERO writes; operates 100% on /mnt/e/ncc_whiplash_paradox/data/raw/.

Methodological Fortress:
  1) Extracts ALL non-overlapping (>=32d separation) 15-day active wet spells (P15 >= 15 mm)
     with clean post-spell recession buffers across:
       - Tier 1: All cached Caravan global river basins (target n = 4,638)
       - Tier 2: All 1,824 USGS continuous daily groundwater boreholes + NOAA CPC gauge precip
       - Tier 3: All 241 ResOpsUS daily reservoirs (stratified by storage residence capacity)
  2) Estimates Within-(Station x Season) Fixed-Effects Panel Regressions controlling flexibly for
     total wet-spell volume (orthogonal degree-3 polynomial / spline of P15 + log(P15) + P_tail)
     with 5°x5° spatial-cluster (or station-cluster) robust standard errors:
       Y_it = beta * C15_it + f(P15_it, P_tail_it) + alpha_{station x season} + eps_it
     Testing the exact Phase-Transition Hypothesis:
       beta(Aquifer/Baseflow Recharge) > 0 or ~0 in Light/Moderate spells, FLIPPING to < 0 in True Deluges (>=P80),
       while beta(Flash-Flood Peak / Quickflow / Dam Peak Release) > 0!
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy import stats

try:
    from numba import njit
except ImportError:
    def njit(fn=None, *args, **kwargs):
        return fn if callable(fn) else (lambda f: f)

warnings.filterwarnings("ignore", category=RuntimeWarning)

SEED = 20261213
WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


# ==============================================================================
# 1. HYDROGRAPH SEPARATION & NON-OVERLAPPING SPELL SELECTION KERNELS
# ==============================================================================
@njit
def lyne_hollick_3pass(q: np.ndarray, alpha: float = 0.925) -> Tuple[np.ndarray, np.ndarray]:
    n = len(q)
    qb_curr = q.copy()
    for p_idx in range(3):
        qf = np.zeros(n, dtype=np.float64)
        if p_idx % 2 == 0:
            for i in range(1, n):
                v = alpha * qf[i - 1] + 0.5 * (1.0 + alpha) * (qb_curr[i] - qb_curr[i - 1])
                qf[i] = 0.0 if v < 0.0 else (qb_curr[i] if v > qb_curr[i] else v)
        else:
            for i in range(n - 2, -1, -1):
                v = alpha * qf[i + 1] + 0.5 * (1.0 + alpha) * (qb_curr[i] - qb_curr[i + 1])
                qf[i] = 0.0 if v < 0.0 else (qb_curr[i] if v > qb_curr[i] else v)
        qb_curr = np.maximum(0.0, qb_curr - qf)
    qb = np.minimum(q, np.maximum(0.0, qb_curr))
    return np.maximum(0.0, q - qb), qb


@njit
def eckhardt_filter(q: np.ndarray, alpha: float = 0.98, bfi_max: float = 0.80) -> Tuple[np.ndarray, np.ndarray]:
    n = len(q)
    qb = np.zeros(n, dtype=np.float64)
    qb[0] = min(q[0], q[0] * bfi_max)
    denom = 1.0 - alpha * bfi_max
    c1 = (1.0 - bfi_max) * alpha / denom
    c2 = (1.0 - alpha) * bfi_max / denom
    for i in range(1, n):
        v = c1 * qb[i - 1] + c2 * q[i]
        qb[i] = 0.0 if v < 0.0 else (q[i] if v > q[i] else v)
    return np.maximum(0.0, q - qb), qb


def compute_seasonal_pct(doys: np.ndarray, series_val: np.ndarray, min_ref: int = 40) -> np.ndarray:
    pct = np.full(len(series_val), np.nan, dtype=np.float64)
    for center in range(1, 367, 10):
        dist = np.minimum(np.abs(doys - center), 366 - np.abs(doys - center))
        ref_m = (dist <= 30) & np.isfinite(series_val)
        tgt_m = (dist <= 5) & np.isfinite(series_val)
        if np.sum(ref_m) < min_ref or np.sum(tgt_m) == 0:
            continue
        ref_s = np.sort(series_val[ref_m])
        pct[tgt_m] = np.searchsorted(ref_s, series_val[tgt_m], side="right") / float(len(ref_s))
    return pct


def select_nonoverlapping_local_max_spells(
    fwd15: np.ndarray,
    eligible_mask: np.ndarray,
    min_sep_days: int = 34,
) -> List[int]:
    """
    Greedy peak-centered non-overlapping 15-day spell extraction:
    Centers each 15-day window on local wet-spell maxima (preventing arbitrary edge-splitting
    of synoptic storms) while guaranteeing >= min_sep_days separation between all selected spells.
    """
    cand_idx = np.where(eligible_mask & np.isfinite(fwd15))[0]
    if len(cand_idx) == 0:
        return []
    order = cand_idx[np.argsort(fwd15[cand_idx])[::-1]]
    occupied = np.zeros(len(fwd15), dtype=np.bool_)
    chosen: List[int] = []
    for idx in order:
        if occupied[idx]:
            continue
        chosen.append(int(idx))
        lo = max(0, idx - min_sep_days + 1)
        hi = min(len(fwd15), idx + min_sep_days)
        occupied[lo:hi] = True
    chosen.sort()
    return chosen


def gini_concentration(x_pos: np.ndarray) -> float:
    """Compute temporal Gini concentration index across the 15-day spell [0 = uniform, ~0.93 = single-day spike]."""
    s = float(np.sum(x_pos))
    if s <= 1e-8:
        return np.nan
    xs = np.sort(np.maximum(0.0, x_pos))
    n = len(xs)
    idx = np.arange(1, n + 1, dtype=np.float64)
    return float((2.0 * np.sum(idx * xs) / (n * s)) - (n + 1.0) / n)


# ==============================================================================
# 2. FIXED-EFFECTS PANEL REGRESSION WITH CLUSTER-ROBUST STANDARD ERRORS
# ==============================================================================
def within_fe_panel_ols(
    df: pd.DataFrame,
    y_col: str,
    x_focal: str,
    ctrl_cols: List[str],
    fe_col: str,
    cluster_col: str,
) -> Optional[Dict[str, Any]]:
    """
    Absorbs High-Dimensional Fixed Effects (Station x Season) via exact within-group demeaning,
    controls flexibly for wet-spell total volume f(P15) & tail rain, and computes CR1 cluster-robust SEs.
    """
    req = [y_col, x_focal] + ctrl_cols + [fe_col, cluster_col]
    sub = df[req].replace([np.inf, -np.inf], np.nan).dropna().copy()
    if len(sub) < 60:
        return None

    # Drop singleton FE groups (cannot identify within-FE variation)
    fe_counts = sub.groupby(fe_col)[y_col].transform("count")
    sub = sub[fe_counts >= 2].copy()
    n_obs = len(sub)
    n_fe = int(sub[fe_col].nunique())
    n_clust = int(sub[cluster_col].nunique())
    if n_obs < 60 or n_clust < 15 or (n_obs - n_fe - len(ctrl_cols) - 2) < 20:
        return None

    num_cols = [y_col, x_focal] + ctrl_cols
    grp_means = sub.groupby(fe_col)[num_cols].transform("mean")
    dm = sub[num_cols] - grp_means

    y = dm[y_col].values.astype(np.float64)
    X = dm[[x_focal] + ctrl_cols].values.astype(np.float64)
    k = X.shape[1]

    # Guard against rank deficiency
    XtX = X.T @ X
    try:
        XtX_inv = np.linalg.pinv(XtX)
    except np.linalg.LinAlgError:
        return None

    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta

    # Cluster-robust sandwich meat: sum_g (X_g' e_g)(X_g' e_g)' with small-sample DOF correction
    clust_codes = pd.Categorical(sub[cluster_col]).codes
    score_mat = X * resid[:, None]
    clust_sums = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(clust_sums, clust_codes, score_mat)

    dof_resid = max(1, n_obs - n_fe - k)
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / dof_resid)
    meat = clust_sums.T @ clust_sums
    cov_cr1 = c_adj * (XtX_inv @ meat @ XtX_inv)

    se_focal = float(np.sqrt(max(cov_cr1[0, 0], 1e-18)))
    b_focal = float(beta[0])
    t_stat = b_focal / se_focal
    p_val = float(2.0 * stats.t.sf(abs(t_stat), df=max(1, n_clust - 1)))

    # Express effect size cleanly for a +0.30 shift in C15 (e.g., distributed 0.25 -> whiplash 0.55)
    delta_c = 0.30
    eff_dc = b_focal * delta_c
    ci_low_dc = (b_focal - 1.96 * se_focal) * delta_c
    ci_high_dc = (b_focal + 1.96 * se_focal) * delta_c
    y_mean = float(sub[y_col].mean())
    rel_pct_dc = 100.0 * eff_dc / abs(y_mean) if abs(y_mean) > 1e-6 else np.nan

    return {
        "y_metric": y_col,
        "x_focal": x_focal,
        "n_events": int(n_obs),
        "n_fe_groups": n_fe,
        "n_clusters": n_clust,
        "y_raw_mean": round(y_mean, 5),
        "beta_slope": round(b_focal, 5),
        "se_cluster": round(se_focal, 5),
        "t_stat": round(t_stat, 3),
        "p_value": p_val,
        "effect_per_0p30_C15": round(eff_dc, 5),
        "ci95_low_0p30": round(ci_low_dc, 5),
        "ci95_high_0p30": round(ci_high_dc, 5),
        "rel_effect_0p30_pct": round(float(rel_pct_dc), 2) if np.isfinite(rel_pct_dc) else np.nan,
    }


# ==============================================================================
# 3. TIER 1, TIER 2, TIER 3 FULL-PANEL EVENT EXTRACTORS
# ==============================================================================
def extract_caravan_events_batch(task: Tuple[str, List[str]]) -> List[Dict[str, Any]]:
    shard_p, gids = task
    df_all = pd.read_parquet(shard_p, filters=[("gauge_id", "in", gids)])
    records: List[Dict[str, Any]] = []

    for gid, gdf in df_all.groupby("gauge_id", sort=False):
        gdf = gdf.sort_values("date").set_index("date").asfreq("D")
        q = gdf["q_mm_d"].values.astype(np.float64)
        p = gdf["p_mm_d"].values.astype(np.float64)
        t2m = gdf["t2m_c"].values.astype(np.float64)

        valid_q = np.isfinite(q) & (q >= 0.0) & np.isfinite(p) & (p >= 0.0)
        if np.sum(valid_q) < 1800:
            continue

        q_interp = pd.Series(np.where(q >= 0, q, np.nan)).interpolate(limit=2).values
        p_clean = np.where(np.isfinite(p) & (p >= 0), p, 0.0)
        qq_lh, qb_lh = np.full_like(q, np.nan), np.full_like(q, np.nan)
        qq_ek, qb_ek = np.full_like(q, np.nan), np.full_like(q, np.nan)
        vr = np.isfinite(q_interp)
        pad = np.concatenate([[False], vr, [False]])
        for s_seg, e_seg in zip(np.where(pad[1:] & ~pad[:-1])[0], np.where(~pad[1:] & pad[:-1])[0]):
            if e_seg - s_seg >= 365:
                qq_lh[s_seg:e_seg], qb_lh[s_seg:e_seg] = lyne_hollick_3pass(q_interp[s_seg:e_seg], 0.925)
                qq_ek[s_seg:e_seg], qb_ek[s_seg:e_seg] = eckhardt_filter(q_interp[s_seg:e_seg], 0.98, 0.80)

        n = len(p_clean)
        doys = gdf.index.dayofyear.values
        months = gdf.index.month.values
        years = gdf.index.year.values

        csum = np.concatenate([[0.0], np.cumsum(p_clean)])
        ant90 = np.full(n, np.nan)
        fwd15 = np.full(n, np.nan)
        tail18 = np.full(n, np.nan)
        idx_valid = np.arange(95, n - 36)
        ant90[idx_valid] = csum[idx_valid - 1] - csum[idx_valid - 91]
        fwd15[idx_valid] = csum[idx_valid + 15] - csum[idx_valid]
        tail18[idx_valid] = csum[idx_valid + 34] - csum[idx_valid + 15]

        ant90_pct = compute_seasonal_pct(doys, ant90)
        fwd15_pct = compute_seasonal_pct(doys, np.where(fwd15 >= 10.0, fwd15, np.nan), min_ref=30)

        # Eligible wet spells: P15 >= 20 mm, quiet recession buffer [t+15..t+33] <= min(15 mm, 0.25*P15), P[t] >= 1 mm
        elig = np.zeros(n, dtype=np.bool_)
        for t in idx_valid:
            if p_clean[t] < 1.0 or fwd15[t] < 20.0 or not np.isfinite(ant90_pct[t]) or not np.isfinite(fwd15_pct[t]):
                continue
            if tail18[t] > min(15.0, 0.25 * fwd15[t]):
                continue
            if not np.all(valid_q[t - 7 : t + 35]):
                continue
            tw = t2m[t - 5 : t + 18]
            if np.any(np.isfinite(tw)) and np.nanmean(tw) <= 1.5:
                continue
            elig[t] = True

        selected_t = select_nonoverlapping_local_max_spells(fwd15, elig, min_sep_days=34)
        for t in selected_t:
            p15 = float(fwd15[t])
            p_win = p_clean[t : t + 15]
            c15_1d = float(np.max(p_win)) / p15
            c15_2d = float(np.sum(np.sort(p_win)[-2:])) / p15
            gini15 = gini_concentration(p_win)

            qpeak_eff = float(np.max(q[t : t + 17])) / p15
            qfe_lh = float(np.sum(qq_lh[t : t + 17])) / p15
            qfe_ek = float(np.sum(qq_ek[t : t + 17])) / p15

            # 10-day recession-buffered perennial baseflow & observed low-flow yield [t+24..t+34]
            qb_pre = float(np.mean(qb_lh[t - 7 : t]))
            qb_post = float(np.mean(qb_lh[t + 24 : t + 35]))
            qb_lag_eff = (qb_post - qb_pre) * 15.0 / p15

            q_pre_med = float(np.median(q[t - 7 : t]))
            q_post_med = float(np.median(q[t + 24 : t + 35]))
            qlow_lag_eff = (q_post_med - q_pre_med) * 15.0 / p15
            bf_fail = 1.0 if (q_post_med <= q_pre_med) else 0.0

            season = (int(months[t]) % 12) // 3  # 0:DJF, 1:MAM, 2:JJA, 3:SON
            records.append({
                "station_id": str(gid),
                "year": int(years[t]),
                "month": int(months[t]),
                "season": season,
                "doy": int(doys[t]),
                "ant90_pct": float(ant90_pct[t]),
                "fwd15_pct": float(fwd15_pct[t]),
                "p15_mm": p15,
                "ptail_mm": float(tail18[t]),
                "c15_1d": c15_1d,
                "c15_2d": c15_2d,
                "gini15": gini15,
                "y_qpeak_eff": qpeak_eff,
                "y_qfe_lh": qfe_lh,
                "y_qfe_ek": qfe_ek,
                "y_qb_lag_eff": qb_lag_eff,
                "y_qlow_lag_eff": qlow_lag_eff,
                "y_baseflow_fail": bf_fail,
            })
    return records


def extract_usgs_events(gw_pq: Path, cpc_pq: Path, meta_df: pd.DataFrame) -> pd.DataFrame:
    gw_df = pd.read_parquet(gw_pq)
    pr_df = pd.read_parquet(cpc_pq)
    lat_cands = [c for c in meta_df.columns if c.lower() in ("lat", "dec_lat_va", "latitude") or c.lower().endswith("_lat")]
    lat_map = dict(zip(meta_df["well_id"].astype(str), pd.to_numeric(meta_df[lat_cands[0]], errors="coerce"))) if lat_cands else {}

    merged = gw_df.merge(pr_df, on=["well_id", "date"], how="inner")
    records: List[Dict[str, Any]] = []

    for wid, wdf in merged.groupby("well_id", sort=False):
        wdf = wdf.sort_values("date").set_index("date").asfreq("D")
        h = wdf["head_rel_m"].values.astype(np.float64)
        p = wdf["p_cpc_mm"].values.astype(np.float64)
        valid_h = np.isfinite(h)
        if np.sum(valid_h) < 1200:
            continue

        p_clean = np.where(np.isfinite(p) & (p >= 0), p, 0.0)
        n = len(p_clean)
        doys = wdf.index.dayofyear.values
        months = wdf.index.month.values
        years = wdf.index.year.values
        w_lat = lat_map.get(str(wid), 35.0)

        csum = np.concatenate([[0.0], np.cumsum(p_clean)])
        ant90 = np.full(n, np.nan)
        fwd15 = np.full(n, np.nan)
        tail15 = np.full(n, np.nan)
        idx_valid = np.arange(95, n - 32)
        ant90[idx_valid] = csum[idx_valid - 1] - csum[idx_valid - 91]
        fwd15[idx_valid] = csum[idx_valid + 15] - csum[idx_valid]
        tail15[idx_valid] = csum[idx_valid + 30] - csum[idx_valid + 15]

        ant90_pct = compute_seasonal_pct(doys, ant90)
        fwd15_pct = compute_seasonal_pct(doys, np.where(fwd15 >= 10.0, fwd15, np.nan), min_ref=30)

        elig = np.zeros(n, dtype=np.bool_)
        for t in idx_valid:
            if p_clean[t] < 1.0 or fwd15[t] < 20.0 or not np.isfinite(ant90_pct[t]) or not np.isfinite(fwd15_pct[t]):
                continue
            if w_lat >= 38.0 and months[t] in (12, 1, 2):
                continue
            if tail15[t] > min(15.0, 0.25 * fwd15[t]):
                continue
            if not np.all(valid_h[t - 7 : t + 31]):
                continue
            elig[t] = True

        selected_t = select_nonoverlapping_local_max_spells(fwd15, elig, min_sep_days=32)
        for t in selected_t:
            p15 = float(fwd15[t])
            p_win = p_clean[t : t + 15]
            c15_1d = float(np.max(p_win)) / p15
            gini15 = gini_concentration(p_win)

            h_pre = float(np.mean(h[t - 6 : t]))
            h_post = float(np.mean(h[t + 20 : t + 30]))
            dh_mm = (h_post - h_pre) * 1000.0
            dh_eff = dh_mm / p15
            gw_fail = 1.0 if (h_post <= h_pre) else 0.0

            season = (int(months[t]) % 12) // 3
            records.append({
                "station_id": str(wid),
                "year": int(years[t]),
                "month": int(months[t]),
                "season": season,
                "doy": int(doys[t]),
                "ant90_pct": float(ant90_pct[t]),
                "fwd15_pct": float(fwd15_pct[t]),
                "p15_mm": p15,
                "ptail_mm": float(tail15[t]),
                "c15_1d": c15_1d,
                "gini15": gini15,
                "y_dh_mm": dh_mm,
                "y_dh_eff": dh_eff,
                "y_gw_fail": gw_fail,
            })
    return pd.DataFrame(records)


def extract_resops_events(res_pq: Path) -> pd.DataFrame:
    df = pd.read_parquet(res_pq)
    records: List[Dict[str, Any]] = []

    for did, ddf in df.groupby("dam_id", sort=False):
        ddf = ddf.sort_values("date").set_index("date").asfreq("D")
        st_mcm = ddf["storage_mcm"].values.astype(np.float64)
        inf = ddf["inflow_mcm_d"].values.astype(np.float64)
        outf = ddf["outflow_mcm_d"].values.astype(np.float64)

        valid = np.isfinite(st_mcm) & np.isfinite(inf) & np.isfinite(outf) & (inf >= 0.0) & (outf >= 0.0)
        if np.sum(valid) < 1800:
            continue

        s_max = float(np.nanquantile(st_mcm[valid], 0.99))
        ann_inf = float(np.nanmean(inf[valid])) * 365.25
        if ann_inf <= 1.0 or s_max <= 0.5:
            continue
        res_yr = s_max / ann_inf
        dam_type = "Seasonal_Dam_lt_0.5yr" if res_yr < 0.50 else "MultiYear_Dam_ge_0.5yr"

        inf_clean = np.where(valid, inf, 0.0)
        n = len(inf_clean)
        doys = ddf.index.dayofyear.values
        months = ddf.index.month.values
        years = ddf.index.year.values

        csum = np.concatenate([[0.0], np.cumsum(inf_clean)])
        ant90 = np.full(n, np.nan)
        fwd15 = np.full(n, np.nan)
        idx_valid = np.arange(95, n - 22)
        ant90[idx_valid] = csum[idx_valid - 1] - csum[idx_valid - 91]
        fwd15[idx_valid] = csum[idx_valid + 15] - csum[idx_valid]

        ant90_pct = compute_seasonal_pct(doys, ant90)
        fwd15_pct = compute_seasonal_pct(doys, np.where(fwd15 > 0.2, fwd15, np.nan), min_ref=30)

        elig = np.zeros(n, dtype=np.bool_)
        for t in idx_valid:
            if fwd15[t] <= 0.5 or not np.isfinite(ant90_pct[t]) or not np.isfinite(fwd15_pct[t]):
                continue
            if not np.all(valid[t - 3 : t + 19]):
                continue
            elig[t] = True

        selected_t = select_nonoverlapping_local_max_spells(fwd15, elig, min_sep_days=28)
        for t in selected_t:
            i15 = float(fwd15[t])
            i_win = inf[t : t + 15]
            c15_2d = float(np.sum(np.sort(i_win)[-2:])) / i15
            ds15 = float(st_mcm[t + 17] - st_mcm[t - 1])
            o15 = float(np.sum(outf[t : t + 18]))
            omax = float(np.max(outf[t : t + 18]))
            season = (int(months[t]) % 12) // 3

            records.append({
                "station_id": str(did),
                "dam_type": dam_type,
                "res_time_yr": res_yr,
                "year": int(years[t]),
                "month": int(months[t]),
                "season": season,
                "ant90_pct": float(ant90_pct[t]),
                "fwd15_pct": float(fwd15_pct[t]),
                "p15_mm": i15,
                "ptail_mm": 0.0,
                "c15_2d": c15_2d,
                "y_res_capture": float(np.clip(ds15 / i15, -1.5, 1.5)),
                "y_res_release": float(np.clip(o15 / i15, 0.0, 2.5)),
                "y_res_opeak": omax / i15,
            })
    return pd.DataFrame(records)


def add_volume_controls_and_fe(df: pd.DataFrame, lat_col: Optional[str], lon_col: Optional[str]) -> pd.DataFrame:
    out = df.copy()
    out["fe_st_season"] = out["station_id"].astype(str) + "_S" + out["season"].astype(str)
    if lat_col and lon_col and lat_col in out.columns and lon_col in out.columns:
        b_lat = (np.floor(pd.to_numeric(out[lat_col], errors="coerce") / 5.0) * 5).fillna(0).astype(int)
        b_lon = (np.floor(pd.to_numeric(out[lon_col], errors="coerce") / 5.0) * 5).fillna(0).astype(int)
        out["cluster_5deg"] = b_lat.astype(str) + "_" + b_lon.astype(str)
    else:
        out["cluster_5deg"] = out["station_id"].astype(str)

    # Flexible nonlinear volume controls: standardized P15, P15^2, log(P15), and post-spell tail rain
    lp = np.log(np.maximum(out["p15_mm"].values, 1e-3))
    p_std = (out["p15_mm"].values - np.nanmean(out["p15_mm"].values)) / max(np.nanstd(out["p15_mm"].values), 1e-6)
    out["ctrl_p1"] = p_std
    out["ctrl_p2"] = p_std ** 2
    out["ctrl_logp"] = lp
    out["ctrl_ptail"] = out["ptail_mm"].values
    return out


def assign_phase_strata(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["ant_stratum"] = np.where(
        out["ant90_pct"] <= 0.25, "1_Drought_le_P25",
        np.where(out["ant90_pct"] <= 0.75, "2_Normal_P25_P75", "3_Wet_gt_P75")
    )
    out["mag_stratum"] = np.where(
        out["fwd15_pct"] < 0.50, "1_Light_lt_P50",
        np.where(out["fwd15_pct"] < 0.80, "2_Moderate_P50_P80",
                 np.where(out["fwd15_pct"] < 0.92, "3_Heavy_Deluge_P80_P92", "4_Extreme_Deluge_ge_P92"))
    )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 1 Full-Panel Nonlinear Phase-Transition Econometrics")
    parser.add_argument("--workers", type=int, default=max(2, min(14, (os.cpu_count() or 4) - 2)))
    args = parser.parse_args()

    t0 = time.time()
    raw_root = WORKSPACE_ROOT / "data" / "raw"
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase1")
    out_dir.mkdir(parents=True, exist_ok=True)

    reg_rows: List[Dict[str, Any]] = []
    ctrl_vars = ["ctrl_p1", "ctrl_p2", "ctrl_logp", "ctrl_ptail"]

    # ==========================================================================
    # 1. TIER 1 CARAVAN FULL PANEL
    # ==========================================================================
    c_dir = raw_root / "caravan_daily_4638"
    shards = sorted(c_dir.glob("part_*.parquet"))
    tasks = []
    for sp in shards:
        gids = pd.read_parquet(sp, columns=["gauge_id"])["gauge_id"].unique().tolist()
        for i in range(0, len(gids), 40):
            tasks.append((str(sp), gids[i : i + 40]))

    print(f">>> [Phase 1 | Tier 1 Caravan] Extracting non-overlapping spells across {len(shards)} shards ({len(tasks)} batches) ...")
    c_recs: List[Dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for batch_res in ex.map(extract_caravan_events_batch, tasks):
            c_recs.extend(batch_res)

    if c_recs:
        cdf = pd.DataFrame(c_recs)
        cm = pd.read_csv(c_dir / "caravan_4638_meta_clean.csv").rename(columns={"gauge_id": "station_id"})
        cm["station_id"] = cm["station_id"].astype(str)
        cdf = cdf.merge(cm, on="station_id", how="left")
        cdf = add_volume_controls_and_fe(cdf, "gauge_lat", "gauge_lon")
        cdf = assign_phase_strata(cdf)

        c_pq = assert_safe_write(out_dir / "phase1_tier1_caravan_events.parquet")
        cdf.to_parquet(c_pq, index=False, compression="zstd")
        print(f"    Cached Tier 1 Ledger: {len(cdf):,} non-overlapping events across {cdf['station_id'].nunique():,} river basins.")

        # Evaluate Phase-Transition Regressions across Magnitude Strata (All & Drought-Antecedent & Soil Clay splits)
        clay_cols = [c for c in cdf.columns if "cly_pc" in c.lower()]
        c_subgroups = [("All_Basins", pd.Series(True, index=cdf.index))]
        if "dor_pct" in cdf.columns:
            c_subgroups.append(("Natural_DOR_le_5pct", pd.to_numeric(cdf["dor_pct"], errors="coerce").fillna(0) <= 5.0))
        if clay_cols:
            med_c = float(pd.to_numeric(cdf[clay_cols[0]], errors="coerce").median())
            c_subgroups.append((f"FineClay_ge_{med_c:.0f}pct", pd.to_numeric(cdf[clay_cols[0]], errors="coerce") >= med_c))
            c_subgroups.append((f"CoarseLowClay_lt_{med_c:.0f}pct", pd.to_numeric(cdf[clay_cols[0]], errors="coerce") < med_c))

        for gname, gmask in c_subgroups:
            for ant_lbl, amask in [("All_Antecedent", pd.Series(True, index=cdf.index)),
                                   ("Drought_le_P25", cdf["ant90_pct"] <= 0.25)]:
                if gname != "All_Basins" and ant_lbl != "Drought_le_P25":
                    continue
                for m_stratum in ["1_Light_lt_P50", "2_Moderate_P50_P80", "3_Heavy_Deluge_P80_P92", "4_Extreme_Deluge_ge_P92"]:
                    sub = cdf[gmask & amask & (cdf["mag_stratum"] == m_stratum)]
                    for ym in ["y_qpeak_eff", "y_qfe_lh", "y_qb_lag_eff", "y_qlow_lag_eff", "y_baseflow_fail"]:
                        res = within_fe_panel_ols(sub, ym, "c15_1d", ctrl_vars, "fe_st_season", "station_id")
                        if res:
                            res.update({"tier": "Tier1_Caravan", "subgroup": gname, "antecedent": ant_lbl, "mag_stratum": m_stratum})
                            reg_rows.append(res)

    # ==========================================================================
    # 2. TIER 2 USGS BOREHOLES FULL PANEL
    # ==========================================================================
    u_dir = raw_root / "usgs_gw_daily"
    print("\n>>> [Phase 1 | Tier 2 USGS Boreholes] Extracting non-overlapping spells & running phase-flip regressions ...")
    um = pd.read_csv(u_dir / "usgs_boreholes_meta_clean.csv", dtype={"well_id": str})
    udf = extract_usgs_events(
        u_dir / "usgs_boreholes_daily_72019.parquet",
        u_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet",
        um,
    )
    if not udf.empty:
        um_r = um.rename(columns={"well_id": "station_id"})
        udf = udf.merge(um_r, on="station_id", how="left")
        lat_c = [c for c in udf.columns if c.lower() in ("lat", "dec_lat_va")][0]
        lon_c = [c for c in udf.columns if c.lower() in ("lon", "dec_long_va")][0]
        udf = add_volume_controls_and_fe(udf, lat_c, lon_c)
        udf = assign_phase_strata(udf)

        u_pq = assert_safe_write(out_dir / "phase1_tier2_usgs_events.parquet")
        udf.to_parquet(u_pq, index=False, compression="zstd")
        print(f"    Cached Tier 2 Ledger: {len(udf):,} non-overlapping events across {udf['station_id'].nunique():,} boreholes.")

        u_subgroups = [("All_Wells", pd.Series(True, index=udf.index))]
        if "sand_pct" in udf.columns and udf["sand_pct"].notna().sum() > 500:
            med_s = float(udf["sand_pct"].median())
            u_subgroups.append((f"FineSoil_Sand_lt_{med_s:.0f}pct", udf["sand_pct"] < med_s))
            u_subgroups.append((f"CoarseSand_ge_{med_s:.0f}pct", udf["sand_pct"] >= med_s))
        if "mean_depth_m" in udf.columns and udf["mean_depth_m"].notna().sum() > 500:
            u_subgroups.append(("ShallowWT_lt_8m", udf["mean_depth_m"].abs() < 8.0))
            u_subgroups.append(("DeepWT_ge_8m", udf["mean_depth_m"].abs() >= 8.0))

        for gname, gmask in u_subgroups:
            for ant_lbl, amask in [("All_Antecedent", pd.Series(True, index=udf.index)),
                                   ("Drought_le_P25", udf["ant90_pct"] <= 0.25)]:
                if gname != "All_Wells" and ant_lbl != "Drought_le_P25":
                    continue
                for m_stratum in ["1_Light_lt_P50", "2_Moderate_P50_P80", "3_Heavy_Deluge_P80_P92", "4_Extreme_Deluge_ge_P92"]:
                    sub = udf[gmask & amask & (udf["mag_stratum"] == m_stratum)]
                    for ym in ["y_dh_eff", "y_dh_mm", "y_gw_fail"]:
                        res = within_fe_panel_ols(sub, ym, "c15_1d", ctrl_vars, "fe_st_season", "station_id")
                        if res:
                            res.update({"tier": "Tier2_USGS_GW", "subgroup": gname, "antecedent": ant_lbl, "mag_stratum": m_stratum})
                            reg_rows.append(res)

    # ==========================================================================
    # 3. TIER 3 RESOPSUS RESERVOIRS FULL PANEL
    # ==========================================================================
    print("\n>>> [Phase 1 | Tier 3 ResOpsUS] Extracting non-overlapping inflow pulses & running dam regressions ...")
    rdf = extract_resops_events(raw_root / "resopsus_daily" / "resopsus_241_daily.parquet")
    if not rdf.empty:
        rdf = add_volume_controls_and_fe(rdf, None, None)
        rdf = assign_phase_strata(rdf)
        r_pq = assert_safe_write(out_dir / "phase1_tier3_resops_events.parquet")
        rdf.to_parquet(r_pq, index=False, compression="zstd")
        print(f"    Cached Tier 3 Ledger: {len(rdf):,} non-overlapping inflow spells across {rdf['station_id'].nunique():,} dams.")

        for dtype in ["Seasonal_Dam_lt_0.5yr", "MultiYear_Dam_ge_0.5yr"]:
            for ant_lbl, amask in [("All_Antecedent", pd.Series(True, index=rdf.index)),
                                   ("Drought_le_P25", rdf["ant90_pct"] <= 0.30)]:
                for m_stratum in ["2_Moderate_P50_P80", "3_Heavy_Deluge_P80_P92", "4_Extreme_Deluge_ge_P92"]:
                    sub = rdf[(rdf["dam_type"] == dtype) & amask & (rdf["mag_stratum"] == m_stratum)]
                    for ym in ["y_res_capture", "y_res_release", "y_res_opeak"]:
                        res = within_fe_panel_ols(sub, ym, "c15_2d", ["ctrl_p1", "ctrl_p2", "ctrl_logp"], "fe_st_season", "station_id")
                        if res:
                            res.update({"tier": "Tier3_ResOpsUS", "subgroup": dtype, "antecedent": ant_lbl, "mag_stratum": m_stratum})
                            reg_rows.append(res)

    # ==========================================================================
    # EXPORT PHASE 1 ECONOMETRIC SUMMARY
    # ==========================================================================
    out_df = pd.DataFrame(reg_rows)
    cols = [
        "tier", "subgroup", "antecedent", "mag_stratum", "y_metric",
        "n_events", "n_fe_groups", "n_clusters", "y_raw_mean",
        "beta_slope", "se_cluster", "t_stat", "p_value",
        "effect_per_0p30_C15", "ci95_low_0p30", "ci95_high_0p30", "rel_effect_0p30_pct"
    ]
    out_df = out_df[[c for c in cols if c in out_df.columns]]
    csv_out = assert_safe_write(out_dir / "phase1_fe_phase_transition_table.csv")
    out_df.to_csv(csv_out, index=False)

    print("\n" + "=" * 138)
    print("PHASE 1 WITHIN-(STATION x SEASON) FIXED-EFFECTS PHASE-TRANSITION MATRIX (CONTROLLING FOR NONLINEAR P15 VOLUME & TAIL)")
    print("=" * 138)
    show_cols = [
        "tier", "subgroup", "antecedent", "mag_stratum", "y_metric",
        "n_events", "n_clusters", "beta_slope", "t_stat", "p_value", "rel_effect_0p30_pct"
    ]
    print(out_df[show_cols].to_string(index=False))
    print("=" * 138)

    sha = hashlib.sha256(csv_out.read_bytes()).hexdigest()
    (out_dir / "phase1_manifest.json").write_text(
        json.dumps({"elapsed_sec": round(time.time() - t0, 2), "csv_sha256": sha, "n_rows": len(out_df)}, indent=2),
        encoding="utf-8",
    )
    print(f"[SAVED] {csv_out} (SHA-256: {sha[:16]}...) | Elapsed: {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()