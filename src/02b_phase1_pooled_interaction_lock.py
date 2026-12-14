#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 1.2 (Full 4,638-Basin + 1,816-Well + 241-Dam Econometric Lock):
Peak-Anchored Non-Overlapping Wet Spells & Pooled Within-(Station x Season) FE Phase-Transition Model
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION:
  - /mnt/e/smm_drought_nc         : ZERO reads, ZERO writes.
  - /mnt/e/nw_green_blue_rewetting : ZERO reads, ZERO writes.
  - Operates 100% inside /mnt/e/ncc_whiplash_paradox/.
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
# 1. HYDROGRAPH SEPARATION & VECTORIZED PEAK-ANCHORED SPELL SELECTION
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


def select_peak_anchored_spells(
    p_clean: np.ndarray,
    fwd15: np.ndarray,
    eligible_mask: np.ndarray,
    min_sep_days: int = 34,
    max_peak_offset: int = 9,
) -> List[int]:
    """
    Select non-overlapping 15-day spells centered on local volume maxima where peak daily rainfall
    occurs within [t, t + max_peak_offset]. Guarantees >=15 days between peak storm day and
    post-spell recession evaluation window [t+24, t+34], and zero right-edge quickflow truncation.
    """
    cand_idx = np.where(eligible_mask & np.isfinite(fwd15))[0]
    if len(cand_idx) == 0:
        return []
    anchored = [int(t) for t in cand_idx if int(np.argmax(p_clean[t : t + 15])) <= max_peak_offset]
    if not anchored:
        return []
    anchored_arr = np.array(anchored, dtype=np.int64)
    order = anchored_arr[np.argsort(fwd15[anchored_arr])[::-1]]
    occupied = np.zeros(len(fwd15), dtype=np.bool_)
    chosen: List[int] = []
    for idx in order:
        if occupied[idx]:
            continue
        chosen.append(int(idx))
        occupied[max(0, idx - min_sep_days + 1) : min(len(fwd15), idx + min_sep_days)] = True
    chosen.sort()
    return chosen


# ==============================================================================
# 2. POOLED HIGH-DIMENSIONAL FE INTERACTION OLS + WALD PHASE-FLIP TEST
# ==============================================================================
def pooled_fe_interaction_ols(
    df: pd.DataFrame,
    y_col: str,
    focal_col: str,
    cell_col: str,
    fe_col: str,
    cluster_col: str,
    contrast_pair: Optional[Tuple[str, str]] = None,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """
    Jointly absorbs Station x Season FEs across the full panel while estimating cell-specific
    focal concentration slopes AND cell-specific volume controls (log P15, P15, P_tail within each cell),
    with CR1 5x5-degree spatial-cluster robust standard errors and formal Wald phase-flip test.
    """
    req = [y_col, focal_col, cell_col, "ctrl_p1", "ctrl_logp", "ctrl_ptail", fe_col, cluster_col]
    sub = df[req].replace([np.inf, -np.inf], np.nan).dropna().copy()
    if len(sub) < 200:
        return [], None

    fe_cnt = sub.groupby(fe_col)[y_col].transform("count")
    sub = sub[fe_cnt >= 2].copy()
    if len(sub) < 200:
        return [], None

    cells = sorted([c for c in sub[cell_col].unique() if int((sub[cell_col] == c).sum()) >= 50])
    if not cells:
        return [], None
    sub = sub[sub[cell_col].isin(cells)].copy()

    slope_names: List[str] = []
    ctrl_names: List[str] = []

    for idx_c, cname in enumerate(cells):
        mask = (sub[cell_col] == cname).values.astype(np.float64)
        c_sub = sub.loc[sub[cell_col] == cname]
        # Cell-centered focal concentration slope
        sname = f"slp__{cname}"
        sub[sname] = (sub[focal_col].values - float(c_sub[focal_col].mean())) * mask
        slope_names.append(sname)

        # Cell-specific intercept (omit first cell for FE identification)
        if idx_c > 0:
            iname = f"int__{cname}"
            sub[iname] = mask
            ctrl_names.append(iname)

        # Within-cell volume & tail-rain controls (eliminates residual within-stratum storm-size confounding!)
        for vc in ("ctrl_p1", "ctrl_logp", "ctrl_ptail"):
            v_mean = float(c_sub[vc].mean())
            if float(c_sub[vc].std()) > 1e-7:
                vname = f"{vc}__{cname}"
                sub[vname] = (sub[vc].values - v_mean) * mask
                ctrl_names.append(vname)

    x_names = slope_names + ctrl_names
    all_num = [y_col] + x_names

    dm = sub[all_num] - sub.groupby(fe_col)[all_num].transform("mean")
    y = dm[y_col].values.astype(np.float64)
    X = dm[x_names].values.astype(np.float64)

    n_obs, k = X.shape
    n_fe = int(sub[fe_col].nunique())
    n_clust = int(sub[cluster_col].nunique())
    if n_clust < 12 or (n_obs - n_fe - k) < 30:
        return [], None

    XtX_inv = np.linalg.pinv(X.T @ X)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta

    clust_codes = pd.Categorical(sub[cluster_col]).codes
    clust_sums = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(clust_sums, clust_codes, X * resid[:, None])

    dof_resid = max(1, n_obs - n_fe - k)
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / dof_resid)
    cov_cr1 = c_adj * (XtX_inv @ (clust_sums.T @ clust_sums) @ XtX_inv)

    rows: List[Dict[str, Any]] = []
    cell_to_idx: Dict[str, int] = {}
    for j, cname in enumerate(cells):
        cell_to_idx[cname] = j
        b_val = float(beta[j])
        se_val = float(np.sqrt(max(cov_cr1[j, j], 1e-18)))
        t_val = b_val / se_val
        p_val = float(2.0 * stats.t.sf(abs(t_val), df=max(1, n_clust - 1)))

        cell_sub = sub[sub[cell_col] == cname]
        y_mean = float(cell_sub[y_col].mean())
        eff_0p30 = b_val * 0.30
        rel_pct = 100.0 * eff_0p30 / abs(y_mean) if abs(y_mean) > 1e-6 else np.nan

        rows.append({
            "y_metric": y_col,
            "cell": cname,
            "n_cell_events": int(len(cell_sub)),
            "n_panel_events": int(n_obs),
            "n_clusters": n_clust,
            "cell_y_mean": round(y_mean, 5),
            "beta_slope": round(b_val, 5),
            "se_cluster": round(se_val, 5),
            "t_stat": round(t_val, 3),
            "p_value": p_val,
            "effect_per_0p30_C15": round(eff_0p30, 5),
            "rel_effect_0p30_pct": round(float(rel_pct), 2) if np.isfinite(rel_pct) else np.nan,
        })

    wald_info = None
    if contrast_pair and contrast_pair[0] in cell_to_idx and contrast_pair[1] in cell_to_idx:
        i_hi, i_lo = cell_to_idx[contrast_pair[0]], cell_to_idx[contrast_pair[1]]
        diff_b = float(beta[i_hi] - beta[i_lo])
        var_diff = float(cov_cr1[i_hi, i_hi] + cov_cr1[i_lo, i_lo] - 2.0 * cov_cr1[i_hi, i_lo])
        se_diff = float(np.sqrt(max(var_diff, 1e-18)))
        t_diff = diff_b / se_diff
        p_diff = float(2.0 * stats.t.sf(abs(t_diff), df=max(1, n_clust - 1)))
        wald_info = {
            "y_metric": y_col,
            "contrast": f"{contrast_pair[0]} minus {contrast_pair[1]}",
            "delta_beta": round(diff_b, 5),
            "se_delta": round(se_diff, 5),
            "t_wald": round(t_diff, 3),
            "p_wald": p_diff,
            "n_clusters": n_clust,
        }

    return rows, wald_info


# ==============================================================================
# 3. FAST VECTORIZED TIER 1 & TIER 2 PEAK-ANCHORED EXTRACTORS
# ==============================================================================
def extract_caravan_anchored_batch(task: Tuple[str, List[str]]) -> List[Dict[str, Any]]:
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
        if n < 150:
            continue
        doys = gdf.index.dayofyear.values
        months = gdf.index.month.values
        years = gdf.index.year.values

        csum_p = np.concatenate([[0.0], np.cumsum(p_clean)])
        csum_vq = np.concatenate([[0], np.cumsum(valid_q.astype(np.int32))])
        t_fin = np.isfinite(t2m)
        csum_t = np.concatenate([[0.0], np.cumsum(np.where(t_fin, t2m, 0.0))])
        csum_tn = np.concatenate([[0], np.cumsum(t_fin.astype(np.int32))])

        ant90 = np.full(n, np.nan)
        fwd15 = np.full(n, np.nan)
        tail18 = np.full(n, np.nan)
        idx_v = np.arange(95, n - 36)
        ant90[idx_v] = csum_p[idx_v - 1] - csum_p[idx_v - 91]
        fwd15[idx_v] = csum_p[idx_v + 15] - csum_p[idx_v]
        tail18[idx_v] = csum_p[idx_v + 34] - csum_p[idx_v + 15]

        ant90_pct = compute_seasonal_pct(doys, ant90)
        fwd15_pct = compute_seasonal_pct(doys, np.where(fwd15 >= 10.0, fwd15, np.nan), min_ref=30)

        # Fully vectorized eligibility mask
        vq_ok = (csum_vq[idx_v + 35] - csum_vq[idx_v - 7]) == 42
        t_cnt = csum_tn[idx_v + 18] - csum_tn[idx_v - 5]
        t_sum = csum_t[idx_v + 18] - csum_t[idx_v - 5]
        t_ok = np.where(t_cnt > 0, (t_sum / np.maximum(t_cnt, 1)) > 1.5, True)

        elig = np.zeros(n, dtype=np.bool_)
        elig[idx_v] = (
            (p_clean[idx_v] >= 1.0)
            & (fwd15[idx_v] >= 20.0)
            & np.isfinite(ant90_pct[idx_v])
            & np.isfinite(fwd15_pct[idx_v])
            & (tail18[idx_v] <= np.minimum(15.0, 0.25 * fwd15[idx_v]))
            & vq_ok
            & t_ok
        )

        for t in select_peak_anchored_spells(p_clean, fwd15, elig, min_sep_days=34, max_peak_offset=9):
            p15 = float(fwd15[t])
            p_win = p_clean[t : t + 15]
            c15_1d = float(np.max(p_win)) / p15

            q_pre_med = float(np.median(q[t - 7 : t]))
            q_post_med = float(np.median(q[t + 24 : t + 35]))
            qb_pre = float(np.mean(qb_lh[t - 7 : t]))
            qb_post = float(np.mean(qb_lh[t + 24 : t + 35]))
            qbek_pre = float(np.mean(qb_ek[t - 7 : t]))
            qbek_post = float(np.mean(qb_ek[t + 24 : t + 35]))

            records.append({
                "station_id": str(gid),
                "year": int(years[t]),
                "season": (int(months[t]) % 12) // 3,
                "ant90_pct": float(ant90_pct[t]),
                "fwd15_pct": float(fwd15_pct[t]),
                "p15_mm": p15,
                "ptail_mm": float(tail18[t]),
                "c15_1d": c15_1d,
                "y_qpeak_eff": float(np.max(q[t : t + 19])) / p15,
                "y_qfe_lh": float(np.sum(qq_lh[t : t + 19])) / p15,
                "y_qfe_ek": float(np.sum(qq_ek[t : t + 19])) / p15,
                "y_qb_lag_eff": (qb_post - qb_pre) * 15.0 / p15,
                "y_qbek_lag_eff": (qbek_post - qbek_pre) * 15.0 / p15,
                "y_qlow_lag_eff": (q_post_med - q_pre_med) * 15.0 / p15,
                "y_baseflow_fail": 1.0 if (q_post_med <= q_pre_med) else 0.0,
            })
    return records


def extract_usgs_anchored(gw_pq: Path, cpc_pq: Path, meta_df: pd.DataFrame) -> pd.DataFrame:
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
        if n < 140:
            continue
        doys = wdf.index.dayofyear.values
        months = wdf.index.month.values
        years = wdf.index.year.values
        w_lat = lat_map.get(str(wid), 35.0)

        csum_p = np.concatenate([[0.0], np.cumsum(p_clean)])
        csum_vh = np.concatenate([[0], np.cumsum(valid_h.astype(np.int32))])

        ant90 = np.full(n, np.nan)
        fwd15 = np.full(n, np.nan)
        tail15 = np.full(n, np.nan)
        idx_v = np.arange(95, n - 32)
        ant90[idx_v] = csum_p[idx_v - 1] - csum_p[idx_v - 91]
        fwd15[idx_v] = csum_p[idx_v + 15] - csum_p[idx_v]
        tail15[idx_v] = csum_p[idx_v + 30] - csum_p[idx_v + 15]

        ant90_pct = compute_seasonal_pct(doys, ant90)
        fwd15_pct = compute_seasonal_pct(doys, np.where(fwd15 >= 10.0, fwd15, np.nan), min_ref=30)

        vh_ok = (csum_vh[idx_v + 31] - csum_vh[idx_v - 7]) == 38
        snow_ok = (~np.isin(months[idx_v], [12, 1, 2])) if w_lat >= 38.0 else np.ones(len(idx_v), dtype=np.bool_)

        elig = np.zeros(n, dtype=np.bool_)
        elig[idx_v] = (
            (p_clean[idx_v] >= 1.0)
            & (fwd15[idx_v] >= 20.0)
            & np.isfinite(ant90_pct[idx_v])
            & np.isfinite(fwd15_pct[idx_v])
            & (tail15[idx_v] <= np.minimum(15.0, 0.25 * fwd15[idx_v]))
            & vh_ok
            & snow_ok
        )

        for t in select_peak_anchored_spells(p_clean, fwd15, elig, min_sep_days=32, max_peak_offset=9):
            p15 = float(fwd15[t])
            c15_1d = float(np.max(p_clean[t : t + 15])) / p15
            h_pre = float(np.mean(h[t - 6 : t]))
            h_post = float(np.mean(h[t + 20 : t + 30]))
            dh_mm = (h_post - h_pre) * 1000.0
            records.append({
                "station_id": str(wid),
                "year": int(years[t]),
                "season": (int(months[t]) % 12) // 3,
                "ant90_pct": float(ant90_pct[t]),
                "fwd15_pct": float(fwd15_pct[t]),
                "p15_mm": p15,
                "ptail_mm": float(tail15[t]),
                "c15_1d": c15_1d,
                "y_dh_mm": dh_mm,
                "y_dh_eff": dh_mm / p15,
                "y_gw_fail": 1.0 if (h_post <= h_pre) else 0.0,
            })
    return pd.DataFrame(records)


def prep_controls(df: pd.DataFrame, lat_col: Optional[str], lon_col: Optional[str]) -> pd.DataFrame:
    out = df.copy()
    out["fe_st_season"] = out["station_id"].astype(str) + "_S" + out["season"].astype(str)
    if lat_col and lon_col and lat_col in out.columns and lon_col in out.columns:
        blat = (np.floor(pd.to_numeric(out[lat_col], errors="coerce") / 5.0) * 5).fillna(0).astype(int)
        blon = (np.floor(pd.to_numeric(out[lon_col], errors="coerce") / 5.0) * 5).fillna(0).astype(int)
        out["cluster_5deg"] = blat.astype(str) + "_" + blon.astype(str)
    else:
        out["cluster_5deg"] = out["station_id"].astype(str)

    p_std = (out["p15_mm"].values - np.nanmean(out["p15_mm"].values)) / max(np.nanstd(out["p15_mm"].values), 1e-6)
    out["ctrl_p1"] = p_std
    out["ctrl_logp"] = np.log(np.maximum(out["p15_mm"].values, 1e-3))
    out["ctrl_ptail"] = out["ptail_mm"].values

    out["mag4"] = np.where(
        out["fwd15_pct"] < 0.50, "1_Light_lt_P50",
        np.where(out["fwd15_pct"] < 0.80, "2_Moderate_P50_P80",
                 np.where(out["fwd15_pct"] < 0.92, "3_Heavy_P80_P92", "4_Extreme_ge_P92"))
    )
    out["decile10"] = "D" + (np.clip(np.floor(out["fwd15_pct"] * 10.0), 0, 9).astype(int) + 1).astype(str).str.zfill(2)
    out["ant_bin"] = np.where(out["ant90_pct"] <= 0.25, "Drought", "NonDrought")
    out["joint_cell"] = out["ant_bin"] + "__" + out["mag4"]
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=max(2, min(14, (os.cpu_count() or 4) - 2)))
    args = parser.parse_args()

    t0 = time.time()
    raw_root = WORKSPACE_ROOT / "data" / "raw"
    p1_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase1")
    p1_dir.mkdir(parents=True, exist_ok=True)

    summary_rows: List[Dict[str, Any]] = []
    decile_rows: List[Dict[str, Any]] = []
    wald_rows: List[Dict[str, Any]] = []

    # ==========================================================================
    # 1. TIER 1: ALL 4,638 CARAVAN GLOBAL RIVER BASINS
    # ==========================================================================
    c_dir = raw_root / "caravan_daily_4638"
    shards = sorted(c_dir.glob("part_*.parquet"))
    tasks = []
    for sp in shards:
        gids = pd.read_parquet(sp, columns=["gauge_id"])["gauge_id"].unique().tolist()
        for i in range(0, len(gids), 45):
            tasks.append((str(sp), gids[i : i + 45]))

    print(f">>> [Tier 1 Caravan] Extracting peak-anchored spells across {len(shards)} shards ({len(tasks)} batches) ...")
    c_recs: List[Dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for br in ex.map(extract_caravan_anchored_batch, tasks):
            c_recs.extend(br)

    if c_recs:
        cdf = pd.DataFrame(c_recs)
        cm = pd.read_csv(c_dir / "caravan_4638_meta_clean.csv").rename(columns={"gauge_id": "station_id"})
        cm["station_id"] = cm["station_id"].astype(str)
        cdf = prep_controls(cdf.merge(cm, on="station_id", how="left"), "gauge_lat", "gauge_lon")
        cdf.to_parquet(assert_safe_write(p1_dir / "phase1_tier1_4638_anchored_events.parquet"), index=False, compression="zstd")
        print(f"    Locked Tier 1 Panel: {len(cdf):,} events across {cdf['station_id'].nunique():,} basins ({cdf['cluster_5deg'].nunique()} 5-deg clusters).")

        c_subgroups = [("All_4638_Basins", pd.Series(True, index=cdf.index))]
        if "dor_pct" in cdf.columns:
            c_subgroups.append(("Natural_DOR_le_5pct", pd.to_numeric(cdf["dor_pct"], errors="coerce").fillna(0.0) <= 5.0))
        if "ai_oudin" in cdf.columns:
            ai_v = pd.to_numeric(cdf["ai_oudin"], errors="coerce")
            c_subgroups.append(("Drylands_AI_lt_0.65", ai_v < 0.65))
            c_subgroups.append(("Humid_AI_ge_0.65", ai_v >= 0.65))

        for gname, gmask in c_subgroups:
            sub_g = cdf[gmask]
            metrics_t1 = ["y_qpeak_eff", "y_qfe_lh", "y_qb_lag_eff", "y_qlow_lag_eff", "y_baseflow_fail"] if gname == "All_4638_Basins" else ["y_qpeak_eff", "y_qlow_lag_eff"]
            for ym in metrics_t1:
                r4, w4 = pooled_fe_interaction_ols(
                    sub_g, ym, "c15_1d", "mag4", "fe_st_season", "cluster_5deg",
                    contrast_pair=("4_Extreme_ge_P92", "2_Moderate_P50_P80")
                )
                for r in r4:
                    r.update({"tier": "Tier1_Caravan", "subgroup": gname, "spec": "Pooled_Mag4"})
                    summary_rows.append(r)
                if w4:
                    w4.update({"tier": "Tier1_Caravan", "subgroup": gname, "spec": "Pooled_Mag4"})
                    wald_rows.append(w4)

                if gname == "All_4638_Basins":
                    rj, wj = pooled_fe_interaction_ols(
                        sub_g, ym, "c15_1d", "joint_cell", "fe_st_season", "cluster_5deg",
                        contrast_pair=("Drought__4_Extreme_ge_P92", "Drought__2_Moderate_P50_P80")
                    )
                    for r in rj:
                        r.update({"tier": "Tier1_Caravan", "subgroup": gname, "spec": "Pooled_Drought_x_Mag4"})
                        summary_rows.append(r)
                    if wj:
                        wj.update({"tier": "Tier1_Caravan", "subgroup": gname, "spec": "Pooled_Drought_x_Mag4"})
                        wald_rows.append(wj)

                    if ym in ("y_qpeak_eff", "y_qlow_lag_eff"):
                        rd, _ = pooled_fe_interaction_ols(sub_g, ym, "c15_1d", "decile10", "fe_st_season", "cluster_5deg")
                        for r in rd:
                            r.update({"tier": "Tier1_Caravan"})
                            decile_rows.append(r)

    # ==========================================================================
    # 2. TIER 2: ALL 1,824 USGS BOREHOLES (PEAK-ANCHORED SYMMETRIC EXTRACTION)
    # ==========================================================================
    u_dir = raw_root / "usgs_gw_daily"
    print("\n>>> [Tier 2 USGS Boreholes] Extracting peak-anchored spells & running Pooled FE Interaction ...")
    um = pd.read_csv(u_dir / "usgs_boreholes_meta_clean.csv", dtype={"well_id": str})
    udf = extract_usgs_anchored(
        u_dir / "usgs_boreholes_daily_72019.parquet",
        u_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet",
        um,
    )
    if not udf.empty:
        udf = udf.merge(um.rename(columns={"well_id": "station_id"}), on="station_id", how="left")
        lat_c = [c for c in udf.columns if c.lower() in ("lat", "dec_lat_va")][0]
        lon_c = [c for c in udf.columns if c.lower() in ("lon", "dec_long_va")][0]
        udf = prep_controls(udf, lat_c, lon_c)
        udf.to_parquet(assert_safe_write(p1_dir / "phase1_tier2_1816_anchored_events.parquet"), index=False, compression="zstd")
        print(f"    Locked Tier 2 Panel: {len(udf):,} events across {udf['station_id'].nunique():,} wells ({udf['cluster_5deg'].nunique()} 5-deg clusters).")

        u_subgroups = [("All_Wells", pd.Series(True, index=udf.index))]
        if "sand_pct" in udf.columns:
            sv = pd.to_numeric(udf["sand_pct"], errors="coerce")
            u_subgroups.append(("FineSoil_Sand_lt_45pct", sv < 45.0))
            u_subgroups.append(("CoarseSand_ge_45pct", sv >= 45.0))

        for gname, gmask in u_subgroups:
            sub_u = udf[gmask]
            metrics_t2 = ["y_dh_eff", "y_dh_mm", "y_gw_fail"] if gname == "All_Wells" else ["y_dh_eff", "y_gw_fail"]
            for ym in metrics_t2:
                r4, w4 = pooled_fe_interaction_ols(
                    sub_u, ym, "c15_1d", "mag4", "fe_st_season", "cluster_5deg",
                    contrast_pair=("3_Heavy_P80_P92", "1_Light_lt_P50")
                )
                for r in r4:
                    r.update({"tier": "Tier2_USGS_GW", "subgroup": gname, "spec": "Pooled_Mag4"})
                    summary_rows.append(r)
                if w4:
                    w4.update({"tier": "Tier2_USGS_GW", "subgroup": gname, "spec": "Pooled_Mag4"})
                    wald_rows.append(w4)

                if gname == "All_Wells":
                    rj, wj = pooled_fe_interaction_ols(
                        sub_u, ym, "c15_1d", "joint_cell", "fe_st_season", "cluster_5deg",
                        contrast_pair=("Drought__3_Heavy_P80_P92", "Drought__2_Moderate_P50_P80")
                    )
                    for r in rj:
                        r.update({"tier": "Tier2_USGS_GW", "subgroup": gname, "spec": "Pooled_Drought_x_Mag4"})
                        summary_rows.append(r)
                    if wj:
                        wj.update({"tier": "Tier2_USGS_GW", "subgroup": gname, "spec": "Pooled_Drought_x_Mag4"})
                        wald_rows.append(wj)

                    if ym in ("y_dh_eff", "y_gw_fail"):
                        rd, _ = pooled_fe_interaction_ols(sub_u, ym, "c15_1d", "decile10", "fe_st_season", "cluster_5deg")
                        for r in rd:
                            r.update({"tier": "Tier2_USGS_GW"})
                            decile_rows.append(r)

    # ==========================================================================
    # 3. TIER 3: 241 RESOPSUS DAMS (POOLED FE INTERACTION)
    # ==========================================================================
    r_pq = p1_dir / "phase1_tier3_resops_events.parquet"
    if r_pq.exists():
        print("\n>>> [Tier 3 ResOpsUS] Running Pooled FE Interaction across Seasonal vs Multi-Year Dams ...")
        rdf = prep_controls(pd.read_parquet(r_pq), None, None)
        for dtype in ["Seasonal_Dam_lt_0.5yr", "MultiYear_Dam_ge_0.5yr"]:
            dsub = rdf[rdf["dam_type"] == dtype]
            for ym in ["y_res_capture", "y_res_release", "y_res_opeak"]:
                rj, wj = pooled_fe_interaction_ols(
                    dsub, ym, "c15_2d", "joint_cell", "fe_st_season", "station_id",
                    contrast_pair=("Drought__4_Extreme_ge_P92", "Drought__2_Moderate_P50_P80")
                )
                for r in rj:
                    r.update({"tier": "Tier3_ResOpsUS", "subgroup": dtype, "spec": "Pooled_Drought_x_Mag4"})
                    summary_rows.append(r)
                if wj:
                    wj.update({"tier": "Tier3_ResOpsUS", "subgroup": dtype, "spec": "Pooled_Drought_x_Mag4"})
                    wald_rows.append(wj)

    # ==========================================================================
    # EXPORT LOCKED PHASE 1 LEDGERS
    # ==========================================================================
    sum_df = pd.DataFrame(summary_rows)
    dec_df = pd.DataFrame(decile_rows)
    wald_df = pd.DataFrame(wald_rows)

    sum_csv = assert_safe_write(p1_dir / "phase1_pooled_4638_interaction_lock.csv")
    dec_csv = assert_safe_write(p1_dir / "phase1_10decile_4638_phase_curve.csv")
    wald_csv = assert_safe_write(p1_dir / "phase1_wald_phase_flip_tests.csv")

    sum_df.to_csv(sum_csv, index=False)
    dec_df.to_csv(dec_csv, index=False)
    wald_df.to_csv(wald_csv, index=False)

    print("\n" + "=" * 138)
    print("1. FORMAL WALD PHASE-TRANSITION TESTS (DELUGE vs MODERATE/LIGHT CONCENTRATION SLOPE SHIFT)")
    print("=" * 138)
    if not wald_df.empty:
        print(wald_df[["tier", "subgroup", "spec", "y_metric", "contrast", "delta_beta", "t_wald", "p_wald", "n_clusters"]].to_string(index=False))

    print("\n" + "=" * 138)
    print("2. FULL-PANEL POOLED WITHIN-(STATION x SEASON) FE PHASE-TRANSITION SLOPES (4,638 BASINS | 1,816 WELLS | 241 DAMS)")
    print("=" * 138)
    cols_show = ["tier", "subgroup", "spec", "y_metric", "cell", "n_cell_events", "n_clusters", "beta_slope", "t_stat", "p_value", "rel_effect_0p30_pct"]
    print(sum_df[cols_show].to_string(index=False))
    print("=" * 138)

    sha = hashlib.sha256(sum_csv.read_bytes()).hexdigest()
    (p1_dir / "phase1_4638_lock_manifest.json").write_text(
        json.dumps({"elapsed_sec": round(time.time() - t0, 2), "sum_csv_sha256": sha, "n_rows": len(sum_df)}, indent=2),
        encoding="utf-8",
    )
    print(f"[SAVED] {sum_csv} (SHA-256: {sha[:16]}...)")
    print(f"[SAVED] {dec_csv}")
    print(f"[SAVED] {wald_csv} | Elapsed: {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
