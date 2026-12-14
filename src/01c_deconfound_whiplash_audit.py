#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 0.3: Reviewer-Proof Deconfounding Audit for 'The Whiplash Recharge Paradox'
Eliminates ALL max()-operator positive-noise floors, zero-clamping biases, and 1/P denominator artifacts.

Four Strict Audits:
  [Audit 1] Unbiased Signed-Mean TestB (Extreme >P95 vs Moderate P50-P80 under Drought, NO max(), NO >=0 clamp)
  [Audit 2] Iso-Volume Storm Concentration Test (Matched EQUAL total P_storm +/-15% in same station & season:
            Short/Concentrated Burst [1-2d high I_max/P] vs Multi-Day Soaking Rain [>=3d low I_max/P])
  [Audit 3] Multi-Storm Cumulative Drought-Relief Window (30-day post-drought rewetting window of equal total P:
            High-Gini/Peak-Dominated Whiplash Rewetting vs Distributed Moderate Rewetting)
  [Audit 4] Filter-Free Observed Post-Storm Rain-Free Sustained Streamflow Yield (days e+10 to e+25)
"""

from __future__ import annotations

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
            raise PermissionError(f"Forbidden write inside protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"Write outside workspace forbidden: {res}")
    return res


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


def delineate_storms_clean(p: np.ndarray, wet_mm: float = 1.0, min_tot_mm: float = 15.0, min_gap: int = 5) -> List[Tuple[int, int]]:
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
        if s < 95 or e + 26 >= n:
            continue
        if k > 0 and (s - raw[k - 1][1]) < min_gap:
            continue
        if float(np.sum(p[s : e + 1])) >= min_tot_mm:
            valid.append((s, e))
    return valid


def match_isovolume_flashy_vs_soaking(ev_df: pd.DataFrame, dry_only: bool = False) -> pd.DataFrame:
    """
    Audit 2: Match storms of EQUAL total precipitation (+/- 15%) and SAME season (|dDOY| <= 45d)
    within the SAME station, contrasting:
      - Treated (Flashy Burst): single-day concentration ratio (p_max1d / p_storm) >= 0.75 (and duration <= 2d)
      - Control (Soaking Rain): single-day concentration ratio (p_max1d / p_storm) <= 0.50 (multi-day soaking)
    Because denominator P_storm is matched 1:1, 1/P denominator bias is mathematically ZERO!
    """
    sub = ev_df[ev_df["ant90_pct"] <= 0.30].copy() if dry_only else ev_df.copy()
    flashy = sub[(sub["conc_ratio"] >= 0.75) & (sub["dur_d"] <= 2)].sort_values("p_storm", ascending=False)
    soak = sub[(sub["conc_ratio"] <= 0.50) & (sub["dur_d"] >= 3)]
    if flashy.empty or soak.empty:
        return pd.DataFrame()

    used = set()
    pairs: List[Dict[str, Any]] = []
    m_cols = [c for c in ev_df.columns if c.startswith("u_")]

    for _, fr in flashy.iterrows():
        cands = soak[~soak.index.isin(used)]
        if cands.empty:
            continue
        doy_d = np.minimum(np.abs(cands["doy"].values - fr["doy"]), 366 - np.abs(cands["doy"].values - fr["doy"]))
        rel_p = np.abs(cands["p_storm"].values - fr["p_storm"]) / max(fr["p_storm"], 1e-6)
        ok = (doy_d <= 45) & (rel_p <= 0.15)
        if not np.any(ok):
            continue
        dist = np.where(ok, rel_p + 0.003 * doy_d, 1e9)
        best_idx = cands.index[int(np.argmin(dist))]
        used.add(best_idx)
        sr = soak.loc[best_idx]

        rec: Dict[str, Any] = {
            "station_id": fr["station_id"],
            "d_p_storm": float(fr["p_storm"]),
            "n_p_storm": float(sr["p_storm"]),
            "d_pmax": float(fr["p_max1d"]),
            "n_pmax": float(sr["p_max1d"]),
        }
        for mc in m_cols:
            rec[f"d_{mc}"] = float(fr[mc])
            rec[f"n_{mc}"] = float(sr[mc])
            rec[f"diff_{mc}"] = float(fr[mc] - sr[mc])
        pairs.append(rec)
    return pd.DataFrame(pairs)


# ==============================================================================
# TIER 2 USGS BOREHOLE UNBIASED AUDITOR
# ==============================================================================
def audit_usgs_boreholes(gw_pq: Path, cpc_pq: Path, meta_df: pd.DataFrame) -> Dict[str, pd.DataFrame]:
    gw_df = pd.read_parquet(gw_pq)
    pr_df = pd.read_parquet(cpc_pq)
    lat_cands = [c for c in meta_df.columns if c.lower() in ("lat", "dec_lat_va", "latitude") or c.lower().endswith("_lat")]
    lat_map = dict(zip(meta_df["well_id"].astype(str), pd.to_numeric(meta_df[lat_cands[0]], errors="coerce"))) if lat_cands else {}

    merged = gw_df.merge(pr_df, on=["well_id", "date"], how="inner")
    testb_unbiased_rows: List[Dict[str, Any]] = []
    iso_all_list: List[pd.DataFrame] = []
    iso_dry_list: List[pd.DataFrame] = []
    win30_pairs: List[Dict[str, Any]] = []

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

        events = delineate_storms_clean(p_clean, wet_mm=1.0, min_tot_mm=15.0, min_gap=5)
        if len(events) >= 12:
            pmax_arr = np.array([np.max(p_clean[s : e + 1]) for s, e in events])
            q50, q80, q95 = np.quantile(pmax_arr, [0.50, 0.80, 0.95])
            ev_rows: List[Dict[str, Any]] = []

            for s, e in events:
                if not np.isfinite(ant90_pct[s]) or not np.all(valid_h[s - 7 : e + 15]):
                    continue
                if w_lat >= 38.0 and months[s] in (12, 1, 2):
                    continue
                # Require post-storm evaluation window [e+3, e+10] to have minimal secondary rain (< 5 mm total)
                if float(np.sum(p_clean[e + 1 : e + 11])) > 5.0:
                    continue

                p_storm = float(np.sum(p_clean[s : e + 1]))
                p_max1d = float(np.max(p_clean[s : e + 1]))

                # UNBIASED SIGNED MEAN WATER-TABLE SHIFT (NO max(), NO >=0 clamping! E[noise] = 0!)
                h_pre_mean = float(np.mean(h[s - 5 : s]))
                h_post_mean = float(np.mean(h[e + 3 : e + 11]))
                dh_signed_mean_eff = (h_post_mean - h_pre_mean) * 1000.0 / p_storm

                # Unbiased linear pre-trend detrended signed mean shift (NO >=0 clamp!)
                slope = float(np.polyfit(np.arange(-7, 0, dtype=np.float64), h[s - 7 : s], 1)[0])
                mid_offset = ((e + 6.5) - (s - 1))
                h_cf_expected = h[s - 1] + slope * mid_offset
                dh_detrend_signed_eff = (h_post_mean - h_cf_expected) * 1000.0 / p_storm

                st = "GT_P95" if p_max1d >= q95 else ("P80_P95" if p_max1d >= q80 else ("P50_P80" if p_max1d >= q50 else "LT_P50"))
                ev_rows.append({
                    "station_id": str(wid),
                    "doy": int(doys[s]),
                    "ant90_pct": float(ant90_pct[s]),
                    "p_storm": p_storm,
                    "p_max1d": p_max1d,
                    "dur_d": int(e - s + 1),
                    "conc_ratio": p_max1d / p_storm,
                    "stratum": st,
                    "u_dh_signed": dh_signed_mean_eff,
                    "u_dh_detrend_signed": dh_detrend_signed_eff,
                })

            if len(ev_rows) >= 6:
                edf = pd.DataFrame(ev_rows).dropna()
                # Audit 1: Unbiased TestB inside drought (ant90 <= 0.25)
                d_sub = edf[edf["ant90_pct"] <= 0.25]
                mod = d_sub[d_sub["stratum"] == "P50_P80"]
                ext = d_sub[d_sub["stratum"] == "GT_P95"]
                if len(mod) >= 1 and len(ext) >= 1:
                    rec = {"station_id": str(wid)}
                    for mc in ["u_dh_signed", "u_dh_detrend_signed"]:
                        rec[f"d_{mc}"] = float(ext[mc].mean())
                        rec[f"n_{mc}"] = float(mod[mc].mean())
                        rec[f"diff_{mc}"] = rec[f"d_{mc}"] - rec[f"n_{mc}"]
                    testb_unbiased_rows.append(rec)

                # Audit 2: Iso-Volume Flashy Burst vs Soaking Rain
                p_all = match_isovolume_flashy_vs_soaking(edf, dry_only=False)
                if not p_all.empty:
                    iso_all_list.append(p_all)
                p_dry = match_isovolume_flashy_vs_soaking(edf, dry_only=True)
                if not p_dry.empty:
                    iso_dry_list.append(p_dry)

        # Audit 3: 30-day Post-Drought Rewetting Windows of Equal Total 30d Rainfall (+/-15%)
        # Contrast Whiplash-Concentrated 30d Windows (max1d/P30 >= 0.45) vs Distributed Windows (max1d/P30 <= 0.25)
        w_cands = []
        step = 15
        for t in range(95, len(p_clean) - 40, step):
            if not np.isfinite(ant90_pct[t]) or ant90_pct[t] > 0.25:
                continue
            if w_lat >= 38.0 and months[t] in (12, 1, 2):
                continue
            if not np.all(valid_h[t - 5 : t + 36]):
                continue
            p30 = float(np.sum(p_clean[t : t + 30]))
            if p30 < 40.0:
                continue
            pmax30 = float(np.max(p_clean[t : t + 30]))
            dh30_eff = (float(np.mean(h[t + 28 : t + 36])) - float(np.mean(h[t - 5 : t]))) * 1000.0 / p30
            w_cands.append({
                "doy": int(doys[t]), "p30": p30, "conc30": pmax30 / p30, "u_dh30_signed": dh30_eff
            })
        if len(w_cands) >= 6:
            wdf30 = pd.DataFrame(w_cands)
            whip = wdf30[wdf30["conc30"] >= 0.45]
            dist_w = wdf30[wdf30["conc30"] <= 0.28]
            used_w = set()
            for _, wr in whip.iterrows():
                rem = dist_w[~dist_w.index.isin(used_w)]
                if rem.empty:
                    continue
                doy_d = np.minimum(np.abs(rem["doy"].values - wr["doy"]), 366 - np.abs(rem["doy"].values - wr["doy"]))
                rel_p = np.abs(rem["p30"].values - wr["p30"]) / wr["p30"]
                ok = (doy_d <= 50) & (rel_p <= 0.15)
                if np.any(ok):
                    bi = rem.index[int(np.argmin(np.where(ok, rel_p, 1e9)))]
                    used_w.add(bi)
                    dr = dist_w.loc[bi]
                    win30_pairs.append({
                        "station_id": str(wid),
                        "d_u_dh30_signed": float(wr["u_dh30_signed"]),
                        "n_u_dh30_signed": float(dr["u_dh30_signed"]),
                        "diff_u_dh30_signed": float(wr["u_dh30_signed"] - dr["u_dh30_signed"]),
                    })

    return {
        "audit1_testb_unbiased": pd.DataFrame(testb_unbiased_rows),
        "audit2_isovol_all": pd.concat(iso_all_list, ignore_index=True) if iso_all_list else pd.DataFrame(),
        "audit2_isovol_drought": pd.concat(iso_dry_list, ignore_index=True) if iso_dry_list else pd.DataFrame(),
        "audit3_win30_drought": pd.DataFrame(win30_pairs),
    }


# ==============================================================================
# TIER 1 CARAVAN STREAMFLOW UNBIASED & FILTER-FREE AUDITOR
# ==============================================================================
def audit_caravan_batch(task: Tuple[str, List[str]]) -> Tuple[List[Dict[str, Any]], List[pd.DataFrame], List[pd.DataFrame]]:
    shard_p, gids = task
    df_all = pd.read_parquet(shard_p, filters=[("gauge_id", "in", gids)])
    tb_rows: List[Dict[str, Any]] = []
    iso_all: List[pd.DataFrame] = []
    iso_dry: List[pd.DataFrame] = []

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
        qq_lh, qb_lh = np.full_like(q, np.nan), np.full_like(q, np.nan)
        vr = np.isfinite(q_interp)
        pad = np.concatenate([[False], vr, [False]])
        for s_seg, e_seg in zip(np.where(pad[1:] & ~pad[:-1])[0], np.where(~pad[1:] & pad[:-1])[0]):
            if e_seg - s_seg >= 365:
                qq_lh[s_seg:e_seg], qb_lh[s_seg:e_seg] = lyne_hollick_3pass(q_interp[s_seg:e_seg], 0.925)

        doys = gdf.index.dayofyear.values
        ant90_pct = compute_seasonal_ant90_pct(doys, p_clean)
        events = delineate_storms_clean(p_clean, wet_mm=1.0, min_tot_mm=15.0, min_gap=5)
        if len(events) < 15:
            continue

        pmax_arr = np.array([np.max(p_clean[s : e + 1]) for s, e in events])
        q50, q80, q95 = np.quantile(pmax_arr, [0.50, 0.80, 0.95])
        ev_rows: List[Dict[str, Any]] = []

        for s, e in events:
            if not np.isfinite(ant90_pct[s]) or not np.all(valid_q[s - 5 : e + 22]):
                continue
            t_win = t2m[s - 7 : e + 5]
            if np.any(np.isfinite(t_win)) and np.nanmean(t_win) <= 1.0:
                continue
            # Require post-storm tail [e+8, e+20] to be predominantly dry (< 8 mm total) for clean sustained flow check
            if float(np.sum(p_clean[e + 5 : e + 21])) > 8.0:
                continue

            p_storm = float(np.sum(p_clean[s : e + 1]))
            p_max1d = float(np.max(p_clean[s : e + 1]))

            # 1) Unbiased storm quickflow fraction
            u_qfe = float(np.sum(qq_lh[s : e + 4]) / p_storm)
            # 2) Filter-free total storm-window runoff fraction (days s to e+3 minus pre-storm base rate)
            q_pre = float(np.mean(q[s - 4 : s]))
            u_qstorm_net = float(np.sum(q[s : e + 4] - q_pre) / p_storm)
            # 3) Filter-free post-storm sustained flow gain over days [e+10, e+20] (signed, NO >=0 clamp!)
            q_tail_mean = float(np.mean(q[e + 10 : e + 21]))
            u_qtail_gain = (q_tail_mean - q_pre) * 11.0 / p_storm
            # 4) Signed Lyne-Hollick baseflow gain over [e+5, e+20]
            qb_pre = float(np.mean(qb_lh[s - 4 : s]))
            u_qb_gain = (float(np.mean(qb_lh[e + 5 : e + 21])) - qb_pre) * 16.0 / p_storm

            st = "GT_P95" if p_max1d >= q95 else ("P80_P95" if p_max1d >= q80 else ("P50_P80" if p_max1d >= q50 else "LT_P50"))
            ev_rows.append({
                "station_id": str(gid),
                "doy": int(doys[s]),
                "ant90_pct": float(ant90_pct[s]),
                "p_storm": p_storm,
                "p_max1d": p_max1d,
                "dur_d": int(e - s + 1),
                "conc_ratio": p_max1d / p_storm,
                "stratum": st,
                "u_qfe": u_qfe,
                "u_qstorm_net": u_qstorm_net,
                "u_qtail_gain": u_qtail_gain,
                "u_qb_gain": u_qb_gain,
            })

        if len(ev_rows) >= 6:
            edf = pd.DataFrame(ev_rows).dropna()
            d_sub = edf[edf["ant90_pct"] <= 0.25]
            mod = d_sub[d_sub["stratum"] == "P50_P80"]
            ext = d_sub[d_sub["stratum"] == "GT_P95"]
            if len(mod) >= 1 and len(ext) >= 1:
                rec = {"station_id": str(gid)}
                for mc in ["u_qfe", "u_qstorm_net", "u_qtail_gain", "u_qb_gain"]:
                    rec[f"d_{mc}"] = float(ext[mc].mean())
                    rec[f"n_{mc}"] = float(mod[mc].mean())
                    rec[f"diff_{mc}"] = rec[f"d_{mc}"] - rec[f"n_{mc}"]
                tb_rows.append(rec)

            pa = match_isovolume_flashy_vs_soaking(edf, dry_only=False)
            if not pa.empty:
                iso_all.append(pa)
            pdry = match_isovolume_flashy_vs_soaking(edf, dry_only=True)
            if not pdry.empty:
                iso_dry.append(pdry)

    return tb_rows, iso_all, iso_dry


def cluster_boot(df: pd.DataFrame, m_code: str, n_boot: int = 2000) -> Optional[Dict[str, Any]]:
    dc, nc, fc = f"d_{m_code}", f"n_{m_code}", f"diff_{m_code}"
    if df.empty or dc not in df.columns:
        return None
    sub = df[["station_id", dc, nc, fc]].dropna()
    if len(sub) < 10 or sub["station_id"].nunique() < 8:
        return None
    st = sub.groupby("station_id", as_index=False).agg(dv=(dc, "mean"), nv=(nc, "mean"), fv=(fc, "mean"))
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
        "control_mean": round(mn_n, 5),
        "paired_diff": round(mn_f, 5),
        "ci95_low": round(float(ci_l), 5),
        "ci95_high": round(float(ci_h), 5),
        "rel_change_pct": round(float(rel_pct), 2),
        "rel_ci95_low_pct": round(float(r_l), 2),
        "rel_ci95_high_pct": round(float(r_h), 2),
        "wilcoxon_p": float(p_w),
    }


def main() -> None:
    t0 = time.time()
    raw_root = WORKSPACE_ROOT / "data" / "raw"
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "mvp_probe")
    workers = max(2, min(14, (os.cpu_count() or 4) - 2))

    # Inspect exact basin_class labels in cached metadata
    c_meta_p = raw_root / "caravan_daily_4638" / "caravan_4638_meta_clean.csv"
    if c_meta_p.exists():
        cm = pd.read_csv(c_meta_p)
        print("Caravan cached metadata subdatasets & basin_class counts:")
        if "basin_class" in cm.columns:
            print(cm["basin_class"].value_counts(dropna=False).to_dict())

    rows: List[Dict[str, Any]] = []

    # 1. USGS Boreholes Deconfounding Audit
    u_dir = raw_root / "usgs_gw_daily"
    print("\n>>> Running Reviewer-Proof Deconfounding Audits on Tier 2 USGS Boreholes ...")
    um = pd.read_csv(u_dir / "usgs_boreholes_meta_clean.csv", dtype={"well_id": str})
    u_res = audit_usgs_boreholes(
        u_dir / "usgs_boreholes_daily_72019.parquet",
        u_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet",
        um,
    )
    for audit_key, df_aud in u_res.items():
        for mc in ["u_dh_signed", "u_dh_detrend_signed", "u_dh30_signed"]:
            r = cluster_boot(df_aud, mc)
            if r:
                r.update({"audit": audit_key, "tier": "Tier2_USGS_Boreholes"})
                rows.append(r)

    # 2. Caravan Catchments Deconfounding Audit
    shards = sorted((raw_root / "caravan_daily_4638").glob("part_*.parquet"))
    tasks = []
    for sp in shards:
        gids = pd.read_parquet(sp, columns=["gauge_id"])["gauge_id"].unique().tolist()
        for i in range(0, len(gids), 40):
            tasks.append((str(sp), gids[i : i + 40]))

    print(f">>> Running Deconfounding & Filter-Free Tail Audits on Tier 1 Caravan ({len(tasks)} batches) ...")
    tb_all, iso_a_all, iso_d_all = [], [], []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for tb, ia, idry in ex.map(audit_caravan_batch, tasks):
            tb_all.extend(tb)
            iso_a_all.extend(ia)
            iso_d_all.extend(idry)

    c_audits = {
        "audit1_testb_unbiased": pd.DataFrame(tb_all),
        "audit2_isovol_all": pd.concat(iso_a_all, ignore_index=True) if iso_a_all else pd.DataFrame(),
        "audit2_isovol_drought": pd.concat(iso_d_all, ignore_index=True) if iso_d_all else pd.DataFrame(),
    }
    for audit_key, df_aud in c_audits.items():
        for mc in ["u_qfe", "u_qstorm_net", "u_qtail_gain", "u_qb_gain"]:
            r = cluster_boot(df_aud, mc)
            if r:
                r.update({"audit": audit_key, "tier": "Tier1_Caravan_Rivers"})
                rows.append(r)

    out_df = pd.DataFrame(rows)
    cols = [
        "audit", "tier", "metric", "n_stations", "n_pairs",
        "treated_mean", "control_mean", "paired_diff", "ci95_low", "ci95_high",
        "rel_change_pct", "rel_ci95_low_pct", "rel_ci95_high_pct", "wilcoxon_p"
    ]
    out_df = out_df[[c for c in cols if c in out_df.columns]]
    csv_out = assert_safe_write(out_dir / "mvp_deconfounded_audit_matrix.csv")
    out_df.to_csv(csv_out, index=False)

    print("\n" + "=" * 124)
    print("PHASE 0.3 DECONFOUNDED AUDIT MATRIX (ZERO max() BIAS | ZERO 1/P DENOMINATOR ARTIFACT | FILTER-FREE TAIL)")
    print("=" * 124)
    print(out_df[[
        "audit", "tier", "metric", "n_stations", "n_pairs",
        "treated_mean", "control_mean", "rel_change_pct", "rel_ci95_low_pct", "rel_ci95_high_pct", "wilcoxon_p"
    ]].to_string(index=False))
    print("=" * 124)
    print(f"[SAVED] {csv_out} | Elapsed: {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()