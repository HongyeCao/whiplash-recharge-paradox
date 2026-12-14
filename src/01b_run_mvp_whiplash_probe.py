#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 0.2b (v1.1): Three-Tier Offline MVP Empirical Probe for 'The Whiplash Recharge Paradox'
Reads 100% from /mnt/e/ncc_whiplash_paradox/data/raw/ cached daily Parquet panels.

Evaluates BOTH:
  [Test A] Matched-Storm Antecedent Contrast (Drought ant90<=P20 vs Matched Normal P40-P75 at equal storm P & DOY)
  [Test B] Within-Drought Whiplash Intensity Scaling (Extreme >P95 vs Moderate P50-P80 drought-ending storms within same station)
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
        if callable(fn):
            return fn
        def decorator(f):
            return f
        return decorator

warnings.filterwarnings("ignore", category=RuntimeWarning)

SEED = 20261213
WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_WRITE_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]


def assert_safe_write_path(target: Path) -> Path:
    resolved = target.resolve()
    for p in FORBIDDEN_WRITE_ROOTS:
        if resolved == p or p in resolved.parents:
            raise PermissionError(f"Forbidden write inside protected root: {resolved}")
    if not (resolved == WORKSPACE_ROOT or WORKSPACE_ROOT in resolved.parents):
        raise PermissionError(f"Write outside workspace forbidden: {resolved}")
    return resolved


# ==============================================================================
# 1. DIGITAL FILTERS, SEASONAL ANTECEDENT PERCENTILES & STORM DELINEATION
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


def estimate_recession_k(qb: np.ndarray, p: np.ndarray) -> float:
    dry = (p[2:] < 0.2) & (p[1:-1] < 0.2) & (p[:-2] < 0.2) & (qb[2:] > 0.02) & (qb[1:-1] > qb[2:])
    if np.sum(dry) < 20:
        return 0.965
    r = qb[2:][dry] / qb[1:-1][dry]
    r = r[(r >= 0.80) & (r <= 0.998)]
    return float(np.clip(np.median(r), 0.88, 0.995)) if len(r) >= 10 else 0.965


def compute_seasonal_ant90_pct(doys: np.ndarray, x_daily: np.ndarray) -> np.ndarray:
    n = len(x_daily)
    csum = np.concatenate([[0.0], np.cumsum(np.where(np.isfinite(x_daily), np.maximum(0.0, x_daily), 0.0))])
    ant90 = np.full(n, np.nan, dtype=np.float64)
    if n <= 95:
        return ant90
    idx = np.arange(92, n)
    ant90[idx] = csum[idx - 1] - csum[idx - 91]

    pct = np.full(n, np.nan, dtype=np.float64)
    for center in range(1, 367, 10):
        dist = np.minimum(np.abs(doys - center), 366 - np.abs(doys - center))
        ref_m = (dist <= 30) & np.isfinite(ant90)
        tgt_m = (dist <= 5) & np.isfinite(ant90)
        if np.sum(ref_m) < 50 or np.sum(tgt_m) == 0:
            continue
        ref_s = np.sort(ant90[ref_m])
        pct[tgt_m] = np.searchsorted(ref_s, ant90[tgt_m], side="right") / float(len(ref_s))
    return pct


def delineate_storms(p: np.ndarray, wet_mm: float = 1.0, min_tot_mm: float = 10.0, min_gap: int = 4) -> List[Tuple[int, int]]:
    n = len(p)
    wet = (p >= wet_mm).astype(np.int8)
    for i in range(1, n - 1):
        if wet[i] == 0 and wet[i - 1] == 1 and wet[i + 1] == 1:
            wet[i] = 1
    raw: List[Tuple[int, int]] = []
    i = 0
    while i < n:
        if wet[i] == 1:
            j = i
            while j + 1 < n and wet[j + 1] == 1:
                j += 1
            raw.append((i, j))
            i = j + 1
        else:
            i += 1
    valid: List[Tuple[int, int]] = []
    for k, (s, e) in enumerate(raw):
        if s < 95 or e + 31 >= n:
            continue
        if k > 0 and (s - raw[k - 1][1]) < min_gap:
            continue
        if float(np.sum(p[s : e + 1])) >= min_tot_mm:
            valid.append((s, e))
    return valid


def assign_stratum(val: float, q50: float, q80: float, q95: float) -> Optional[str]:
    if val < q50:
        return None
    if val < q80:
        return "P50_P80_Moderate"
    if val < q95:
        return "P80_P95_Heavy"
    return "GT_P95_Extreme"


def match_within_station_pairs(ev_df: pd.DataFrame) -> pd.DataFrame:
    d_evs = ev_df[ev_df["ant90_pct"] <= 0.20].copy()
    n_evs = ev_df[(ev_df["ant90_pct"] >= 0.40) & (ev_df["ant90_pct"] <= 0.75)].copy()
    if d_evs.empty or n_evs.empty:
        return pd.DataFrame()

    prio = {"GT_P95_Extreme": 0, "P80_P95_Heavy": 1, "P50_P80_Moderate": 2}
    d_evs["_p"] = d_evs["stratum"].map(prio)
    d_evs = d_evs.sort_values(["_p", "p_max1d"], ascending=[True, False])

    used = set()
    pairs: List[Dict[str, Any]] = []
    m_cols = [c for c in ev_df.columns if c.startswith("m_")]

    for _, dr in d_evs.iterrows():
        cands = n_evs[(~n_evs.index.isin(used)) & (n_evs["stratum"] == dr["stratum"])]
        if cands.empty:
            continue
        doy_d = np.minimum(np.abs(cands["doy"].values - dr["doy"]), 366 - np.abs(cands["doy"].values - dr["doy"]))
        rel_p = np.abs(cands["p_storm"].values - dr["p_storm"]) / max(dr["p_storm"], 1e-6)
        rel_m = np.abs(cands["p_max1d"].values - dr["p_max1d"]) / max(dr["p_max1d"], 1e-6)
        ok = (doy_d <= 45) & (rel_p <= 0.20)
        if not np.any(ok):
            continue
        dist = np.where(ok, rel_p + 0.5 * rel_m + 0.005 * doy_d, 1e9)
        best_idx = cands.index[int(np.argmin(dist))]
        used.add(best_idx)
        nr = n_evs.loc[best_idx]

        rec: Dict[str, Any] = {
            "station_id": dr["station_id"],
            "stratum": dr["stratum"],
            "d_p_storm": float(dr["p_storm"]),
            "n_p_storm": float(nr["p_storm"]),
        }
        for mc in m_cols:
            rec[f"d_{mc}"] = float(dr[mc])
            rec[f"n_{mc}"] = float(nr[mc])
            rec[f"diff_{mc}"] = float(dr[mc] - nr[mc])
        pairs.append(rec)
    return pd.DataFrame(pairs)


def compute_within_drought_intensity_contrasts(ev_df: pd.DataFrame) -> Optional[Dict[str, Any]]:
    sub = ev_df[ev_df["ant90_pct"] <= 0.20]
    mod = sub[sub["stratum"] == "P50_P80_Moderate"]
    ext = sub[sub["stratum"] == "GT_P95_Extreme"]
    if len(mod) < 2 or len(ext) < 1:
        return None
    rec: Dict[str, Any] = {"station_id": str(ev_df["station_id"].iloc[0]), "stratum": "WithinDrought_Extreme_vs_Moderate"}
    for mc in [c for c in ev_df.columns if c.startswith("m_")]:
        e_val = float(ext[mc].mean())
        m_val = float(mod[mc].mean())
        rec[f"d_{mc}"] = e_val
        rec[f"n_{mc}"] = m_val
        rec[f"diff_{mc}"] = e_val - m_val
    return rec


# ==============================================================================
# 2. TIER 1, TIER 2, TIER 3 WORKERS
# ==============================================================================
def eval_caravan_batch(task: Tuple[str, List[str]]) -> Tuple[List[pd.DataFrame], List[Dict[str, Any]]]:
    shard_path_str, target_gids = task
    df_all = pd.read_parquet(shard_path_str, filters=[("gauge_id", "in", target_gids)])
    pair_list: List[pd.DataFrame] = []
    int_list: List[Dict[str, Any]] = []

    for gid, gdf in df_all.groupby("gauge_id", sort=False):
        gdf = gdf.sort_values("date").set_index("date").asfreq("D")
        q = gdf["q_mm_d"].values.astype(np.float64)
        p = gdf["p_mm_d"].values.astype(np.float64)
        t2m = gdf["t2m_c"].values.astype(np.float64)

        valid_q = np.isfinite(q) & (q >= 0.0) & np.isfinite(p) & (p >= 0.0)
        if np.sum(valid_q) < 1500:
            continue

        q_interp = pd.Series(np.where(q >= 0, q, np.nan)).interpolate(limit=2).values
        p_clean = np.where(np.isfinite(p) & (p >= 0), p, 0.0)
        vr = np.isfinite(q_interp)
        qq_lh, qb_lh = np.full_like(q, np.nan), np.full_like(q, np.nan)
        qq_ek, qb_ek = np.full_like(q, np.nan), np.full_like(q, np.nan)

        pad = np.concatenate([[False], vr, [False]])
        for s_seg, e_seg in zip(np.where(pad[1:] & ~pad[:-1])[0], np.where(~pad[1:] & pad[:-1])[0]):
            if e_seg - s_seg < 365:
                continue
            qq_lh[s_seg:e_seg], qb_lh[s_seg:e_seg] = lyne_hollick_3pass(q_interp[s_seg:e_seg], 0.925)
            qq_ek[s_seg:e_seg], qb_ek[s_seg:e_seg] = eckhardt_filter(q_interp[s_seg:e_seg], 0.98, 0.80)

        rec_k = estimate_recession_k(np.nan_to_num(qb_lh, nan=0.0), p_clean)
        doys = gdf.index.dayofyear.values
        ant90_pct = compute_seasonal_ant90_pct(doys, p_clean)
        events = delineate_storms(p_clean, wet_mm=1.0, min_tot_mm=10.0, min_gap=4)
        if len(events) < 15:
            continue

        pmax_arr = np.array([np.max(p_clean[s : e + 1]) for s, e in events])
        q50, q80, q95 = np.quantile(pmax_arr, [0.50, 0.80, 0.95])
        ev_rows: List[Dict[str, Any]] = []

        for s, e in events:
            if not np.isfinite(ant90_pct[s]) or not np.all(valid_q[s - 3 : e + 31]):
                continue
            t_win = t2m[s - 7 : e + 5]
            if np.any(np.isfinite(t_win)) and np.nanmean(t_win) <= 1.0:
                continue

            p_storm = float(np.sum(p_clean[s : e + 1]))
            p_max1d = float(np.max(p_clean[s : e + 1]))
            st = assign_stratum(p_max1d, q50, q80, q95)
            if st is None:
                continue

            post_end = e + 30
            for tc in range(e + 4, e + 31):
                if p_clean[tc] >= 5.0:
                    post_end = tc - 1
                    break
            if post_end - e < 10:
                continue

            q_end = min(e + 4, post_end + 1)
            qfe_lh = float(np.sum(qq_lh[s:q_end]) / p_storm)
            qfe_ek = float(np.sum(qq_ek[s:q_end]) / p_storm)
            qpeak_n = float(np.max(q[s:q_end]) / p_storm)

            steps = np.arange(1, post_end - s + 2, dtype=np.float64)
            dv_lh = float(np.sum(np.maximum(0.0, qb_lh[s : post_end + 1] - qb_lh[s - 1] * (rec_k ** steps))))
            dv_ek = float(np.sum(np.maximum(0.0, qb_ek[s : post_end + 1] - qb_ek[s - 1] * (rec_k ** steps))))
            qq_vol = float(np.sum(qq_lh[s:q_end]))
            bri = dv_lh / (qq_vol + dv_lh + 1e-6) if (qq_vol + dv_lh) > 0.05 else np.nan

            ev_rows.append({
                "station_id": str(gid),
                "doy": int(doys[s]),
                "ant90_pct": float(ant90_pct[s]),
                "p_storm": p_storm,
                "p_max1d": p_max1d,
                "stratum": st,
                "m_qfe_lh": qfe_lh,
                "m_qfe_ek": qfe_ek,
                "m_qpeak_norm": qpeak_n,
                "m_bce30_lh": dv_lh / p_storm,
                "m_bce30_ek": dv_ek / p_storm,
                "m_bri_lh": bri,
            })

        if len(ev_rows) >= 6:
            edf = pd.DataFrame(ev_rows).dropna()
            mp = match_within_station_pairs(edf)
            if not mp.empty:
                pair_list.append(mp)
            ic = compute_within_drought_intensity_contrasts(edf)
            if ic is not None:
                int_list.append(ic)

    return pair_list, int_list


def eval_usgs_wells(gw_pq: Path, cpc_pq: Path, meta_df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    gw_df = pd.read_parquet(gw_pq)
    if gw_df.empty:
        return pd.DataFrame(), pd.DataFrame()
    pr_df = pd.read_parquet(cpc_pq)

    lat_cands = [c for c in meta_df.columns if c.lower() in ("lat", "dec_lat_va", "latitude") or c.lower().endswith("_lat")]
    lat_map = dict(zip(meta_df["well_id"].astype(str), pd.to_numeric(meta_df[lat_cands[0]], errors="coerce"))) if lat_cands else {}

    merged = gw_df.merge(pr_df, on=["well_id", "date"], how="inner")
    pair_list: List[pd.DataFrame] = []
    int_list: List[Dict[str, Any]] = []

    for wid, wdf in merged.groupby("well_id", sort=False):
        wdf = wdf.sort_values("date").set_index("date").asfreq("D")
        h = wdf["head_rel_m"].values.astype(np.float64)
        p = wdf["p_cpc_mm"].values.astype(np.float64)
        valid_h = np.isfinite(h)
        if np.sum(valid_h) < 1200:
            continue

        p_clean = np.where(np.isfinite(p) & (p >= 0), p, 0.0)
        doys = wdf.index.dayofyear.values
        months = wdf.index.month.values
        w_lat = lat_map.get(str(wid), 35.0)

        ant90_pct = compute_seasonal_ant90_pct(doys, p_clean)
        events = delineate_storms(p_clean, wet_mm=1.0, min_tot_mm=10.0, min_gap=4)
        if len(events) < 12:
            continue

        pmax_arr = np.array([np.max(p_clean[s : e + 1]) for s, e in events])
        q50, q80, q95 = np.quantile(pmax_arr, [0.50, 0.80, 0.95])
        ev_rows: List[Dict[str, Any]] = []

        for s, e in events:
            if not np.isfinite(ant90_pct[s]) or not np.all(valid_h[s - 10 : e + 16]):
                continue
            if w_lat >= 38.0 and months[s] in (12, 1, 2):
                continue

            p_storm = float(np.sum(p_clean[s : e + 1]))
            p_max1d = float(np.max(p_clean[s : e + 1]))
            st = assign_stratum(p_max1d, q50, q80, q95)
            if st is None:
                continue

            post_end = e + 15
            for tc in range(e + 2, e + 16):
                if p_clean[tc] >= 5.0:
                    post_end = tc - 1
                    break
            if post_end <= e + 1:
                continue

            h0 = float(np.median(h[s - 3 : s]))
            h_peak = float(np.max(h[s : post_end + 1]))
            dh_raw = (h_peak - h0) * 1000.0 / p_storm

            slope = min(0.0, float(np.polyfit(np.arange(-10, 0, dtype=np.float64), h[s - 10 : s], 1)[0]))
            t_pk = int(np.argmax(h[s : post_end + 1])) + 1
            dh_cf = max(0.0, h_peak - (h[s - 1] + slope * t_pk)) * 1000.0 / p_storm

            ev_rows.append({
                "station_id": str(wid),
                "doy": int(doys[s]),
                "ant90_pct": float(ant90_pct[s]),
                "p_storm": p_storm,
                "p_max1d": p_max1d,
                "stratum": st,
                "m_dh_cf": dh_cf,
                "m_dh_raw": dh_raw,
            })

        if len(ev_rows) >= 6:
            edf = pd.DataFrame(ev_rows).dropna()
            mp = match_within_station_pairs(edf)
            if not mp.empty:
                pair_list.append(mp)
            ic = compute_within_drought_intensity_contrasts(edf)
            if ic is not None:
                int_list.append(ic)

    p_out = pd.concat(pair_list, ignore_index=True) if pair_list else pd.DataFrame()
    i_out = pd.DataFrame(int_list) if int_list else pd.DataFrame()
    return p_out, i_out


def eval_resopsus_dams(res_pq: Path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    df = pd.read_parquet(res_pq)
    pair_list: List[pd.DataFrame] = []
    int_list: List[Dict[str, Any]] = []

    for did, ddf in df.groupby("dam_id", sort=False):
        ddf = ddf.sort_values("date").set_index("date").asfreq("D")
        st_mcm = ddf["storage_mcm"].values.astype(np.float64)
        inf = ddf["inflow_mcm_d"].values.astype(np.float64)
        outf = ddf["outflow_mcm_d"].values.astype(np.float64)

        valid = np.isfinite(st_mcm) & np.isfinite(inf) & np.isfinite(outf) & (inf >= 0.0) & (outf >= 0.0)
        if np.sum(valid) < 1500:
            continue

        inf_pos = inf[valid & (inf > 0)]
        if len(inf_pos) < 300:
            continue
        pulse_thresh = float(np.quantile(inf_pos, 0.65))
        min_vol = pulse_thresh * 3.0

        inf_clean = np.where(valid, inf, 0.0)
        doys = ddf.index.dayofyear.values
        ant90_pct = compute_seasonal_ant90_pct(doys, inf_clean)
        events = delineate_storms(inf_clean, wet_mm=max(pulse_thresh, 0.05), min_tot_mm=max(min_vol, 0.2), min_gap=5)
        if len(events) < 12:
            continue

        imax_arr = np.array([np.max(inf_clean[s : e + 1]) for s, e in events])
        q50, q80, q95 = np.quantile(imax_arr, [0.50, 0.80, 0.95])
        ev_rows: List[Dict[str, Any]] = []

        for s, e in events:
            if e - s > 20:
                continue
            if not np.isfinite(ant90_pct[s]) or not np.all(valid[s - 2 : e + 16]):
                continue

            win_end = e + 10
            i_vol = float(np.sum(inf[s : win_end + 1]))
            if i_vol <= 1e-4:
                continue
            i_max1d = float(np.max(inf[s : e + 1]))
            st = assign_stratum(i_max1d, q50, q80, q95)
            if st is None:
                continue

            ds_mcm = float(st_mcm[win_end] - st_mcm[s - 1])
            o_vol = float(np.sum(outf[s : win_end + 1]))
            sce = float(np.clip(ds_mcm / i_vol, -1.5, 1.5))
            rfe = float(np.clip(o_vol / i_vol, 0.0, 2.5))
            opeak_ratio = float(np.max(outf[s : win_end + 1]) / max(i_max1d, 1e-6))

            ev_rows.append({
                "station_id": str(did),
                "doy": int(doys[s]),
                "ant90_pct": float(ant90_pct[s]),
                "p_storm": i_vol,
                "p_max1d": i_max1d,
                "stratum": st,
                "m_res_capture": sce,
                "m_res_release": rfe,
                "m_res_peak_pass": opeak_ratio,
            })

        if len(ev_rows) >= 5:
            edf = pd.DataFrame(ev_rows).dropna()
            mp = match_within_station_pairs(edf)
            if not mp.empty:
                pair_list.append(mp)
            ic = compute_within_drought_intensity_contrasts(edf)
            if ic is not None:
                int_list.append(ic)

    p_out = pd.concat(pair_list, ignore_index=True) if pair_list else pd.DataFrame()
    i_out = pd.DataFrame(int_list) if int_list else pd.DataFrame()
    return p_out, i_out


# ==============================================================================
# 3. STATION-CLUSTERED BOOTSTRAP ENGINE
# ==============================================================================
def cluster_bootstrap(df: pd.DataFrame, m_code: str, n_boot: int = 2000) -> Optional[Dict[str, Any]]:
    dc, nc, fc = f"d_{m_code}", f"n_{m_code}", f"diff_{m_code}"
    if dc not in df.columns:
        return None
    sub = df[["station_id", dc, nc, fc]].dropna()
    if len(sub) < 10 or sub["station_id"].nunique() < 8:
        return None

    st = sub.groupby("station_id", as_index=False).agg(
        dv=(dc, "mean"), nv=(nc, "mean"), fv=(fc, "mean"), fmed=(fc, "median")
    )
    n_st = len(st)
    rng = np.random.default_rng(SEED)
    f_arr, n_arr, d_arr = st["fv"].values, st["nv"].values, st["dv"].values

    b_diff = np.empty(n_boot, dtype=np.float64)
    b_rel = np.empty(n_boot, dtype=np.float64)
    for b in range(n_boot):
        idx = rng.integers(0, n_st, size=n_st)
        b_diff[b] = np.mean(f_arr[idx])
        den = np.mean(n_arr[idx])
        b_rel[b] = 100.0 * b_diff[b] / abs(den) if abs(den) > 1e-8 else np.nan

    ci_l, ci_h = np.nanpercentile(b_diff, [2.5, 97.5])
    r_l, r_h = np.nanpercentile(b_rel, [2.5, 97.5])
    mn_d, mn_n, mn_f = float(np.mean(d_arr)), float(np.mean(n_arr)), float(np.mean(f_arr))
    rel_pct = 100.0 * mn_f / abs(mn_n) if abs(mn_n) > 1e-8 else np.nan
    try:
        _, p_w = stats.wilcoxon(f_arr)
    except Exception:
        p_w = np.nan

    return {
        "metric": m_code,
        "n_stations": int(n_st),
        "n_pairs": int(len(sub)),
        "treated_mean": round(mn_d, 5),
        "reference_mean": round(mn_n, 5),
        "paired_diff": round(mn_f, 5),
        "ci95_low": round(float(ci_l), 5),
        "ci95_high": round(float(ci_h), 5),
        "rel_change_pct": round(float(rel_pct), 2),
        "rel_ci95_low_pct": round(float(r_l), 2),
        "rel_ci95_high_pct": round(float(r_h), 2),
        "wilcoxon_p": float(p_w),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=max(2, min(16, (os.cpu_count() or 4) - 2)))
    parser.add_argument("--n-boot", type=int, default=2000)
    args = parser.parse_args()

    t0 = time.time()
    raw_root = WORKSPACE_ROOT / "data" / "raw"
    out_dir = assert_safe_write_path(WORKSPACE_ROOT / "outputs" / "mvp_probe")
    out_dir.mkdir(parents=True, exist_ok=True)

    rows: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------
    # TIER 1: CARAVAN GLOBAL CATCHMENTS (FINE-GRAINED 40-GAUGE BATCHES)
    # ------------------------------------------------------------------
    c_dir = raw_root / "caravan_daily_4638"
    shards = sorted(c_dir.glob("part_*.parquet")) if c_dir.exists() else []
    if shards:
        tasks: List[Tuple[str, List[str]]] = []
        for sp in shards:
            gids = pd.read_parquet(sp, columns=["gauge_id"])["gauge_id"].unique().tolist()
            for i in range(0, len(gids), 40):
                tasks.append((str(sp), gids[i : i + 40]))

        print(f"\n>>> [Tier 1 Caravan] Evaluating {len(tasks)} micro-batches across {args.workers} workers ...")
        p_dfs, i_recs = [], []
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            for plist, ilist in ex.map(eval_caravan_batch, tasks):
                p_dfs.extend(plist)
                i_recs.extend(ilist)

        if p_dfs:
            cp = pd.concat(p_dfs, ignore_index=True)
            ci = pd.DataFrame(i_recs)
            c_meta_p = c_dir / "caravan_4638_meta_clean.csv"
            if c_meta_p.exists():
                cm = pd.read_csv(c_meta_p).rename(columns={"gauge_id": "station_id"})
                cm["station_id"] = cm["station_id"].astype(str)
                cp = cp.merge(cm, on="station_id", how="left")
                if not ci.empty:
                    ci = ci.merge(cm, on="station_id", how="left")

            cp.to_parquet(assert_safe_write_path(out_dir / "tier1_caravan_matched_pairs.parquet"), index=False)

            t1_metrics = ["m_qfe_lh", "m_qfe_ek", "m_qpeak_norm", "m_bce30_lh", "m_bce30_ek", "m_bri_lh"]
            subgroups = [("All_Gauges", pd.Series(True, index=cp.index))]
            if "basin_class" in cp.columns:
                subgroups.append(("Reference_Natural", cp["basin_class"].astype(str).str.contains("Natural", case=False, na=False)))
                subgroups.append(("Regulated_Basins", cp["basin_class"].astype(str).str.contains("Regulated", case=False, na=False)))
            if "ai_oudin" in cp.columns:
                subgroups.append(("Drylands_AI_lt_0.65", cp["ai_oudin"] < 0.65))
                subgroups.append(("Humid_AI_ge_0.65", cp["ai_oudin"] >= 0.65))
            clay_col = [c for c in cp.columns if "cly_pc" in c.lower()]
            if clay_col:
                med_c = float(cp[clay_col[0]].median())
                subgroups.append((f"HighClay_ge_{med_c:.0f}pct", cp[clay_col[0]] >= med_c))
                subgroups.append((f"LowClay_lt_{med_c:.0f}pct", cp[clay_col[0]] < med_c))

            for gname, gmask in subgroups:
                gdf_sub = cp[gmask]
                for st in ["P50_P80_Moderate", "P80_P95_Heavy", "GT_P95_Extreme"]:
                    for mc in t1_metrics:
                        if gname != "All_Gauges" and mc not in ("m_qfe_lh", "m_qpeak_norm", "m_bce30_lh", "m_bri_lh"):
                            continue
                        res = cluster_bootstrap(gdf_sub[gdf_sub["stratum"] == st], mc, args.n_boot)
                        if res:
                            res.update({"test": "TestA_Antecedent_Drought_vs_Normal", "tier": "Tier1_Caravan", "group": gname, "stratum": st})
                            rows.append(res)

            if not ci.empty:
                for mc in t1_metrics:
                    res = cluster_bootstrap(ci, mc, args.n_boot)
                    if res:
                        res.update({"test": "TestB_WithinDrought_Extreme_vs_Moderate", "tier": "Tier1_Caravan", "group": "All_Gauges", "stratum": "GT_P95_vs_P50_P80"})
                        rows.append(res)

    # ------------------------------------------------------------------
    # TIER 2: USGS BOREHOLES + NOAA CPC GAUGE PRECIP
    # ------------------------------------------------------------------
    u_dir = raw_root / "usgs_gw_daily"
    gw_pq = u_dir / "usgs_boreholes_daily_72019.parquet"
    cpc_pq = u_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet"
    u_meta_p = u_dir / "usgs_boreholes_meta_clean.csv"
    if gw_pq.exists() and cpc_pq.exists():
        print("\n>>> [Tier 2 USGS Boreholes] Evaluating in-situ water-table rise efficiency (dh_well / P_CPC) ...")
        um = pd.read_csv(u_meta_p, dtype={"well_id": str}) if u_meta_p.exists() else pd.DataFrame()
        up, ui = eval_usgs_wells(gw_pq, cpc_pq, um)
        if not up.empty:
            if not um.empty:
                um_r = um.rename(columns={"well_id": "station_id"})
                up = up.merge(um_r, on="station_id", how="left")
                if not ui.empty:
                    ui = ui.merge(um_r, on="station_id", how="left")
            up.to_parquet(assert_safe_write_path(out_dir / "tier2_usgs_matched_pairs.parquet"), index=False)

            u_groups = [("All_Wells", pd.Series(True, index=up.index))]
            if "ai_oudin" in up.columns:
                u_groups.append(("Dryland_Wells_AI_lt_0.65", up["ai_oudin"] < 0.65))
                u_groups.append(("Humid_Wells_AI_ge_0.65", up["ai_oudin"] >= 0.65))
            if "sand_pct" in up.columns and up["sand_pct"].notna().sum() > 50:
                med_s = float(up["sand_pct"].median())
                u_groups.append((f"FineSoil_Sand_lt_{med_s:.0f}pct", up["sand_pct"] < med_s))
                u_groups.append((f"CoarseSand_ge_{med_s:.0f}pct", up["sand_pct"] >= med_s))

            for gname, gmask in u_groups:
                for st in ["P50_P80_Moderate", "P80_P95_Heavy", "GT_P95_Extreme"]:
                    for mc in ["m_dh_cf", "m_dh_raw"]:
                        if gname != "All_Wells" and mc == "m_dh_raw":
                            continue
                        res = cluster_bootstrap(up[gmask & (up["stratum"] == st)], mc, args.n_boot)
                        if res:
                            res.update({"test": "TestA_Antecedent_Drought_vs_Normal", "tier": "Tier2_USGS_GW", "group": gname, "stratum": st})
                            rows.append(res)

            if not ui.empty:
                for mc in ["m_dh_cf", "m_dh_raw"]:
                    res = cluster_bootstrap(ui, mc, args.n_boot)
                    if res:
                        res.update({"test": "TestB_WithinDrought_Extreme_vs_Moderate", "tier": "Tier2_USGS_GW", "group": "All_Wells", "stratum": "GT_P95_vs_P50_P80"})
                        rows.append(res)

    # ------------------------------------------------------------------
    # TIER 3: RESOPSUS 241 RESERVOIRS
    # ------------------------------------------------------------------
    res_pq = raw_root / "resopsus_daily" / "resopsus_241_daily.parquet"
    if res_pq.exists():
        print("\n>>> [Tier 3 ResOpsUS] Evaluating reservoir flood-pulse storage capture vs forced release ...")
        rp, ri = eval_resopsus_dams(res_pq)
        if not rp.empty:
            rp.to_parquet(assert_safe_write_path(out_dir / "tier3_resopsus_matched_pairs.parquet"), index=False)
            for st in ["P50_P80_Moderate", "P80_P95_Heavy", "GT_P95_Extreme"]:
                for mc in ["m_res_capture", "m_res_release", "m_res_peak_pass"]:
                    res = cluster_bootstrap(rp[rp["stratum"] == st], mc, args.n_boot)
                    if res:
                        res.update({"test": "TestA_Antecedent_Drought_vs_Normal", "tier": "Tier3_ResOpsUS", "group": "All_241_Dams", "stratum": st})
                        rows.append(res)
        if not ri.empty:
            for mc in ["m_res_capture", "m_res_release", "m_res_peak_pass"]:
                res = cluster_bootstrap(ri, mc, args.n_boot)
                if res:
                    res.update({"test": "TestB_WithinDrought_Extreme_vs_Moderate", "tier": "Tier3_ResOpsUS", "group": "All_241_Dams", "stratum": "GT_P95_vs_P50_P80"})
                    rows.append(res)

    # ------------------------------------------------------------------
    # SAVE & DISPLAY RESULTS
    # ------------------------------------------------------------------
    sum_df = pd.DataFrame(rows)
    csv_p = assert_safe_write_path(out_dir / "mvp_whiplash_3tier_summary.csv")
    json_p = assert_safe_write_path(out_dir / "mvp_whiplash_3tier_report.json")

    cols = [
        "test", "tier", "group", "stratum", "metric", "n_stations", "n_pairs",
        "treated_mean", "reference_mean", "paired_diff", "ci95_low", "ci95_high",
        "rel_change_pct", "rel_ci95_low_pct", "rel_ci95_high_pct", "wilcoxon_p"
    ]
    if not sum_df.empty:
        sum_df = sum_df[[c for c in cols if c in sum_df.columns]]
        sum_df.to_csv(csv_p, index=False)
        print("\n" + "=" * 124)
        print("THREE-TIER MVP EMPIRICAL SIGNAL MATRIX — THE WHIPLASH RECHARGE PARADOX")
        print("=" * 124)
        print(sum_df[[
            "test", "tier", "group", "stratum", "metric", "n_stations", "n_pairs",
            "treated_mean", "reference_mean", "rel_change_pct", "rel_ci95_low_pct", "rel_ci95_high_pct", "wilcoxon_p"
        ]].to_string(index=False))

    payload = json.dumps({"elapsed_sec": round(time.time() - t0, 2), "seed": SEED, "rows": rows}, indent=2).encode("utf-8")
    json_p.write_bytes(payload)
    print("\n" + "=" * 80)
    print(f"[DONE] CSV  : {csv_p}")
    print(f"       JSON : {json_p} (SHA-256: {hashlib.sha256(payload).hexdigest()[:16]}...)")
    print(f"       Time : {time.time() - t0:.1f}s")
    print("=" * 80)


if __name__ == "__main__":
    main()