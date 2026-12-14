#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 2 — Script 06: 64-Specification Multiverse Robustness Audit (Tier 1 Global Basins & Tier 2 Boreholes)
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

Varies across 6 methodological & physical dimensions (64 specifications total: 48 Tier 1 + 16 Tier 2):
  1. Spell duration        : 10d, 15d, 21d
  2. Antecedent drought    : P20, P25, P30
  3. Quiet recession buffer: 7d, 10d, 14d
  4. Concentration index   : C_1d, C_2d, Gini
  5. Baseflow / GW metric  : FilterFree_MedianLowFlow, LyneHollick_3Pass, Eckhardt_Filter (Tier 1); Borehole_dH_Eff (Tier 2)
  6. Regulation sample     : All_Stations vs Natural_Only_DOR_le_5pct

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : ZERO access.
  3. ZERO biological variables loaded, computed, or mentioned.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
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
# 1. NUMBA HYDROGRAPH FILTERS, GINI & PEAK-ANCHORED SPELL SELECTOR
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


@njit
def gini_1d_numba(arr: np.ndarray) -> float:
    s = np.sort(arr)
    n = len(s)
    tot = 0.0
    num = 0.0
    for i in range(n):
        v = s[i] if s[i] > 0.0 else 0.0
        tot += v
        num += (2.0 * (i + 1) - n - 1.0) * v
    if tot <= 1e-9 or n == 0:
        return 0.0
    return num / (n * tot)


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


def select_peak_anchored_spells_gen(
    p_clean: np.ndarray,
    fwd_d: np.ndarray,
    eligible_mask: np.ndarray,
    dur_d: int,
    min_sep_days: int,
    max_peak_offset: int,
) -> List[int]:
    cand_idx = np.where(eligible_mask & np.isfinite(fwd_d))[0]
    if len(cand_idx) == 0:
        return []
    anchored = [int(t) for t in cand_idx if int(np.argmax(p_clean[t : t + dur_d])) <= max_peak_offset]
    if not anchored:
        return []
    anchored_arr = np.array(anchored, dtype=np.int64)
    order = anchored_arr[np.argsort(fwd_d[anchored_arr])[::-1]]
    occupied = np.zeros(len(fwd_d), dtype=np.bool_)
    chosen: List[int] = []
    for idx in order:
        if occupied[idx]:
            continue
        chosen.append(int(idx))
        occupied[max(0, idx - min_sep_days + 1) : min(len(fwd_d), idx + min_sep_days)] = True
    chosen.sort()
    return chosen


# ==============================================================================
# 2. DETERMINISTIC 64-SPECIFICATION MULTIVERSE DESIGN MATRIX (48 TIER 1 + 16 TIER 2)
# ==============================================================================
def build_64_spec_catalog() -> List[Dict[str, Any]]:
    specs: List[Dict[str, Any]] = []

    # Block A (27 Tier 1 Core Factorial): Duration (10,15,21) x Conc (C_1d,C_2d,Gini) x Baseflow (Qlow,LH,EK)
    # at canonical Ant=P25, Buffer=10d, All_Stations
    for dur in (10, 15, 21):
        for conc in ("c_1d", "c_2d", "c_gini"):
            for y_bf in ("y_qlow_lag_eff", "y_qb_lh_lag_eff", "y_qb_ek_lag_eff"):
                specs.append({
                    "tier": "Tier1_Caravan",
                    "dur_d": dur,
                    "buf_d": 10,
                    "ant_cut": 0.25,
                    "conc_col": conc,
                    "y_col": y_bf,
                    "sample": "All_Stations",
                })

    # Block B1 (9 Tier 1 Natural-Basin DOR <= 5% Antecedent x Quiet-Buffer Grid):
    # Ant (P20,P25,P30) x Buffer (7,10,14) on FilterFree_MedianLowFlow, D=15, C_1d
    for ant in (0.20, 0.25, 0.30):
        for buf in (7, 10, 14):
            specs.append({
                "tier": "Tier1_Caravan",
                "dur_d": 15,
                "buf_d": buf,
                "ant_cut": ant,
                "conc_col": "c_1d",
                "y_col": "y_qlow_lag_eff",
                "sample": "Natural_DOR_le_5pct",
            })

    # Block B2 (6 Tier 1 Natural-Basin Duration x Filter Method x Concentration):
    nat_combos = [
        (10, 10, 0.25, "c_1d", "y_qb_lh_lag_eff"),
        (10, 10, 0.25, "c_gini", "y_qb_ek_lag_eff"),
        (15, 10, 0.25, "c_2d", "y_qb_lh_lag_eff"),
        (15, 10, 0.25, "c_gini", "y_qb_ek_lag_eff"),
        (21, 10, 0.25, "c_1d", "y_qb_lh_lag_eff"),
        (21, 10, 0.25, "c_2d", "y_qb_ek_lag_eff"),
    ]
    for dur, buf, ant, conc, y_bf in nat_combos:
        specs.append({
            "tier": "Tier1_Caravan",
            "dur_d": dur,
            "buf_d": buf,
            "ant_cut": ant,
            "conc_col": conc,
            "y_col": y_bf,
            "sample": "Natural_DOR_le_5pct",
        })

    # Block B3 (6 Tier 1 All-Basins Off-Diagonal Buffer x Antecedent x Metric x Concentration):
    all_extra = [
        (15, 7, 0.20, "c_2d", "y_qlow_lag_eff"),
        (15, 7, 0.30, "c_gini", "y_qb_lh_lag_eff"),
        (15, 14, 0.20, "c_1d", "y_qb_lh_lag_eff"),
        (15, 14, 0.30, "c_2d", "y_qb_ek_lag_eff"),
        (10, 7, 0.25, "c_gini", "y_qlow_lag_eff"),
        (21, 14, 0.25, "c_1d", "y_qb_ek_lag_eff"),
    ]
    for dur, buf, ant, conc, y_bf in all_extra:
        specs.append({
            "tier": "Tier1_Caravan",
            "dur_d": dur,
            "buf_d": buf,
            "ant_cut": ant,
            "conc_col": conc,
            "y_col": y_bf,
            "sample": "All_Stations",
        })

    # Block C (16 Tier 2 USGS Borehole Water-Table Efficiency y_dh_eff Specs):
    # C1 (9 specs): Duration (10,15,21) x Conc (C_1d,C_2d,Gini) at Ant=P25, Buffer=10d, All_Stations
    for dur in (10, 15, 21):
        for conc in ("c_1d", "c_2d", "c_gini"):
            specs.append({
                "tier": "Tier2_USGS_GW",
                "dur_d": dur,
                "buf_d": 10,
                "ant_cut": 0.25,
                "conc_col": conc,
                "y_col": "y_dh_eff",
                "sample": "All_Stations",
            })

    # C2 (7 specs): Quiet Buffer (7,10,14), Antecedent (P20,P25,P30), Natural Boreholes (DOR <= 5%) vs All
    t2_extra = [
        (15, 7, 0.25, "c_1d", "Natural_DOR_le_5pct"),
        (15, 10, 0.25, "c_1d", "Natural_DOR_le_5pct"),
        (15, 14, 0.25, "c_1d", "Natural_DOR_le_5pct"),
        (15, 10, 0.20, "c_2d", "All_Stations"),
        (15, 10, 0.30, "c_gini", "All_Stations"),
        (15, 7, 0.30, "c_2d", "Natural_DOR_le_5pct"),
        (21, 14, 0.20, "c_gini", "All_Stations"),
    ]
    for dur, buf, ant, conc, smp in t2_extra:
        specs.append({
            "tier": "Tier2_USGS_GW",
            "dur_d": dur,
            "buf_d": buf,
            "ant_cut": ant,
            "conc_col": conc,
            "y_col": "y_dh_eff",
            "sample": smp,
        })

    assert len(specs) == 64, f"Expected exactly 64 specifications, got {len(specs)}"
    for i, s in enumerate(specs, start=1):
        s["spec_id"] = i
    return specs


# ==============================================================================
# 3. SINGLE-PASS PARALLEL DAILY SPELL EXTRACTION ACROSS NEEDED (D, B) PAIRS
# ==============================================================================
def extract_tier1_multiverse_shard(task: Tuple[str, List[Tuple[int, int]]]) -> Dict[Tuple[int, int], List[Dict[str, Any]]]:
    shard_p, db_pairs = task
    df_all = pd.read_parquet(shard_p, columns=["gauge_id", "date", "q_mm_d", "p_mm_d", "t2m_c"])
    out_by_db: Dict[Tuple[int, int], List[Dict[str, Any]]] = {pair: [] for pair in db_pairs}

    unique_durs = sorted(list({d for d, _ in db_pairs}))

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
        qb_lh = np.full_like(q, np.nan)
        qb_ek = np.full_like(q, np.nan)
        vr = np.isfinite(q_interp)
        pad = np.concatenate([[False], vr, [False]])
        for s_seg, e_seg in zip(np.where(pad[1:] & ~pad[:-1])[0], np.where(~pad[1:] & pad[:-1])[0]):
            if e_seg - s_seg >= 365:
                _, qb_lh[s_seg:e_seg] = lyne_hollick_3pass(q_interp[s_seg:e_seg], 0.925)
                _, qb_ek[s_seg:e_seg] = eckhardt_filter(q_interp[s_seg:e_seg], 0.98, 0.80)

        n = len(p_clean)
        if n < 180:
            continue
        doys = gdf.index.dayofyear.values
        months = gdf.index.month.values

        csum_p = np.concatenate([[0.0], np.cumsum(p_clean)])
        csum_vq = np.concatenate([[0], np.cumsum(valid_q.astype(np.int32))])
        t_fin = np.isfinite(t2m)
        csum_t = np.concatenate([[0.0], np.cumsum(np.where(t_fin, t2m, 0.0))])
        csum_tn = np.concatenate([[0], np.cumsum(t_fin.astype(np.int32))])

        ant90 = np.full(n, np.nan)
        idx_ant = np.arange(95, n - 45)
        if len(idx_ant) == 0:
            continue
        ant90[idx_ant] = csum_p[idx_ant - 1] - csum_p[idx_ant - 91]
        ant90_pct = compute_seasonal_pct(doys, ant90)

        # Precompute seasonal fwd_pct once per spell duration D
        fwd_cache: Dict[int, Tuple[np.ndarray, np.ndarray]] = {}
        for dur_d in unique_durs:
            fwd_d = np.full(n, np.nan)
            iv = np.arange(95, n - (dur_d + 26))
            fwd_d[iv] = csum_p[iv + dur_d] - csum_p[iv]
            min_spell_mm = 15.0 if dur_d == 10 else (20.0 if dur_d == 15 else 25.0)
            fwd_pct = compute_seasonal_pct(doys, np.where(fwd_d >= 10.0, fwd_d, np.nan), min_ref=30)
            fwd_cache[dur_d] = (fwd_d, fwd_pct)

        for dur_d, buf_d in db_pairs:
            fwd_d, fwd_pct = fwd_cache[dur_d]
            min_spell_mm = 15.0 if dur_d == 10 else (20.0 if dur_d == 15 else 25.0)
            post_end = dur_d + buf_d + 10  # At D=15, B=10 -> t+35 (window [t+24, t+35)), identical to Phase 1
            tail_end = dur_d + buf_d + 9   # At D=15, B=10 -> t+34, identical to Phase 1
            iv = np.arange(95, n - post_end - 1)
            if len(iv) == 0:
                continue

            tail_p = csum_p[iv + tail_end] - csum_p[iv + dur_d]
            vq_need = post_end + 7
            vq_ok = (csum_vq[iv + post_end] - csum_vq[iv - 7]) == vq_need
            t_cnt = csum_tn[iv + dur_d + 3] - csum_tn[iv - 5]
            t_sum = csum_t[iv + dur_d + 3] - csum_t[iv - 5]
            t_ok = np.where(t_cnt > 0, (t_sum / np.maximum(t_cnt, 1)) > 1.5, True)

            elig = np.zeros(n, dtype=np.bool_)
            elig[iv] = (
                (p_clean[iv] >= 1.0)
                & (fwd_d[iv] >= min_spell_mm)
                & np.isfinite(ant90_pct[iv])
                & np.isfinite(fwd_pct[iv])
                & (tail_p <= np.minimum(15.0, 0.25 * fwd_d[iv]))
                & vq_ok
                & t_ok
            )

            max_pk_off = int(0.6 * dur_d)  # 6, 9, 12 for D=10, 15, 21 (9 at D=15 matches Phase 1!)
            min_sep = dur_d + buf_d + 9    # 34 at D=15, B=10 (matches Phase 1!)
            chosen = select_peak_anchored_spells_gen(p_clean, fwd_d, elig, dur_d, min_sep, max_pk_off)

            recs = out_by_db[(dur_d, buf_d)]
            for t in chosen:
                pd_mm = float(fwd_d[t])
                p_win = p_clean[t : t + dur_d]
                c_1d = float(np.max(p_win)) / pd_mm
                c_2d = float(np.sum(np.sort(p_win)[-2:])) / pd_mm
                c_gini = float(gini_1d_numba(p_win))

                w_start = t + dur_d + buf_d - 1
                w_stop = t + post_end
                q_pre_med = float(np.median(q[t - 7 : t]))
                q_post_med = float(np.median(q[w_start:w_stop]))
                qblh_pre = float(np.mean(qb_lh[t - 7 : t]))
                qblh_post = float(np.mean(qb_lh[w_start:w_stop]))
                qbek_pre = float(np.mean(qb_ek[t - 7 : t]))
                qbek_post = float(np.mean(qb_ek[w_start:w_stop]))

                recs.append({
                    "station_id": str(gid),
                    "season": (int(months[t]) % 12) // 3,
                    "ant90_pct": float(ant90_pct[t]),
                    "fwd_pct": float(fwd_pct[t]),
                    "p_mm": pd_mm,
                    "ptail_mm": float(csum_p[t + tail_end] - csum_p[t + dur_d]),
                    "c_1d": c_1d,
                    "c_2d": c_2d,
                    "c_gini": c_gini,
                    "y_qlow_lag_eff": (q_post_med - q_pre_med) * float(dur_d) / pd_mm,
                    "y_qb_lh_lag_eff": (qblh_post - qblh_pre) * float(dur_d) / pd_mm,
                    "y_qb_ek_lag_eff": (qbek_post - qbek_pre) * float(dur_d) / pd_mm,
                    "y_qpeak_eff": float(np.max(q[t : t + dur_d + 4])) / pd_mm,
                })

    return out_by_db


def extract_tier2_multiverse_all(db_pairs: List[Tuple[int, int]]) -> Dict[Tuple[int, int], pd.DataFrame]:
    u_dir = WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily"
    t2_meta = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
        columns=["station_id", "lat", "lon", "cluster_5deg", "dor_pct"],
    ).drop_duplicates("station_id")

    gw_df = pd.read_parquet(u_dir / "usgs_boreholes_daily_72019.parquet")
    pr_df = pd.read_parquet(u_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet")
    merged = gw_df.merge(pr_df, on=["well_id", "date"], how="inner")
    merged["well_id"] = merged["well_id"].astype(str)

    lat_map = dict(zip(t2_meta["station_id"].astype(str), pd.to_numeric(t2_meta["lat"], errors="coerce")))
    out_by_db: Dict[Tuple[int, int], List[Dict[str, Any]]] = {pair: [] for pair in db_pairs}
    unique_durs = sorted(list({d for d, _ in db_pairs}))

    for wid, wdf in merged.groupby("well_id", sort=False):
        wdf = wdf.sort_values("date").set_index("date").asfreq("D")
        h = wdf["head_rel_m"].values.astype(np.float64)
        p = wdf["p_cpc_mm"].values.astype(np.float64)
        valid_h = np.isfinite(h)
        if np.sum(valid_h) < 1200:
            continue

        p_clean = np.where(np.isfinite(p) & (p >= 0), p, 0.0)
        n = len(p_clean)
        if n < 160:
            continue
        doys = wdf.index.dayofyear.values
        months = wdf.index.month.values
        w_lat = lat_map.get(str(wid), 35.0)

        csum_p = np.concatenate([[0.0], np.cumsum(p_clean)])
        csum_vh = np.concatenate([[0], np.cumsum(valid_h.astype(np.int32))])

        ant90 = np.full(n, np.nan)
        idx_ant = np.arange(95, n - 45)
        if len(idx_ant) == 0:
            continue
        ant90[idx_ant] = csum_p[idx_ant - 1] - csum_p[idx_ant - 91]
        ant90_pct = compute_seasonal_pct(doys, ant90)

        fwd_cache: Dict[int, Tuple[np.ndarray, np.ndarray]] = {}
        for dur_d in unique_durs:
            fwd_d = np.full(n, np.nan)
            iv = np.arange(95, n - (dur_d + 24))
            fwd_d[iv] = csum_p[iv + dur_d] - csum_p[iv]
            fwd_pct = compute_seasonal_pct(doys, np.where(fwd_d >= 10.0, fwd_d, np.nan), min_ref=30)
            fwd_cache[dur_d] = (fwd_d, fwd_pct)

        for dur_d, buf_d in db_pairs:
            fwd_d, fwd_pct = fwd_cache[dur_d]
            min_spell_mm = 15.0 if dur_d == 10 else (20.0 if dur_d == 15 else 25.0)
            # At D=15, B=10 -> w_start=t+20, w_stop=t+30, tail_end=t+30 (100% identical to Phase 1!)
            w_off = dur_d + buf_d - 5
            post_end = w_off + 10
            iv = np.arange(95, n - post_end - 2)
            if len(iv) == 0:
                continue

            tail_p = csum_p[iv + post_end] - csum_p[iv + dur_d]
            vh_need = post_end + 1 + 6
            vh_ok = (csum_vh[iv + post_end + 1] - csum_vh[iv - 6]) == vh_need
            snow_ok = (~np.isin(months[iv], [12, 1, 2])) if w_lat >= 38.0 else np.ones(len(iv), dtype=np.bool_)

            elig = np.zeros(n, dtype=np.bool_)
            elig[iv] = (
                (p_clean[iv] >= 1.0)
                & (fwd_d[iv] >= min_spell_mm)
                & np.isfinite(ant90_pct[iv])
                & np.isfinite(fwd_pct[iv])
                & (tail_p <= np.minimum(15.0, 0.25 * fwd_d[iv]))
                & vh_ok
                & snow_ok
            )

            max_pk_off = int(0.6 * dur_d)
            min_sep = post_end + 2
            chosen = select_peak_anchored_spells_gen(p_clean, fwd_d, elig, dur_d, min_sep, max_pk_off)

            recs = out_by_db[(dur_d, buf_d)]
            for t in chosen:
                pd_mm = float(fwd_d[t])
                p_win = p_clean[t : t + dur_d]
                h_pre = float(np.mean(h[t - 6 : t]))
                h_post = float(np.mean(h[t + w_off : t + post_end]))
                dh_mm = (h_post - h_pre) * 1000.0
                recs.append({
                    "station_id": str(wid),
                    "season": (int(months[t]) % 12) // 3,
                    "ant90_pct": float(ant90_pct[t]),
                    "fwd_pct": float(fwd_pct[t]),
                    "p_mm": pd_mm,
                    "ptail_mm": float(csum_p[t + post_end] - csum_p[t + dur_d]),
                    "c_1d": float(np.max(p_win)) / pd_mm,
                    "c_2d": float(np.sum(np.sort(p_win)[-2:])) / pd_mm,
                    "c_gini": float(gini_1d_numba(p_win)),
                    "y_dh_eff": dh_mm / pd_mm,
                })

    res_dfs: Dict[Tuple[int, int], pd.DataFrame] = {}
    for pair, recs in out_by_db.items():
        dfp = pd.DataFrame(recs).merge(t2_meta, on="station_id", how="left")
        dfp["fe_st_season"] = dfp["station_id"].astype(str) + "_S" + dfp["season"].astype(str)
        dfp["ctrl_p1"] = (dfp["p_mm"] - dfp["p_mm"].mean()) / max(float(dfp["p_mm"].std()), 1e-6)
        dfp["ctrl_logp"] = np.log(np.maximum(dfp["p_mm"].values, 1e-3))
        dfp["ctrl_ptail"] = dfp["ptail_mm"].values
        res_dfs[pair] = dfp
    return res_dfs


# ==============================================================================
# 4. FAST VECTORIZED POOLED FE MULTIVERSE REGRESSION EVALUATOR
# ==============================================================================
def run_single_multiverse_spec(df_panel: pd.DataFrame, spec: Dict[str, Any]) -> Dict[str, Any]:
    """
    Jointly absorbs Station x Season FE across the full panel (or Natural-only DOR <= 5% panel)
    and estimates 4-cell (Drought/NonDrought x Moderate_Light_lt_P80/Deluge_ge_P80) concentration slopes
    with cell-specific volume & tail controls (ctrl_p1, ctrl_logp, ctrl_ptail) and CR1 5-deg spatial cluster SEs.
    """
    sub = df_panel
    if spec["sample"] == "Natural_DOR_le_5pct":
        sub = sub[pd.to_numeric(sub["dor_pct"], errors="coerce").fillna(0.0) <= 5.0]

    y_col = spec["y_col"]
    c_col = spec["conc_col"]
    ant_cut = float(spec["ant_cut"])

    req = [y_col, c_col, "ant90_pct", "fwd_pct", "ctrl_p1", "ctrl_logp", "ctrl_ptail", "fe_st_season", "cluster_5deg", "station_id"]
    sub = sub[req].replace([np.inf, -np.inf], np.nan).dropna().copy()
    sub = sub[sub.groupby("fe_st_season")[y_col].transform("count") >= 2].copy()

    is_dr = sub["ant90_pct"].values <= ant_cut
    is_dl = sub["fwd_pct"].values >= 0.80
    cells_arr = np.where(
        is_dr & is_dl, "1_Drought_Deluge",
        np.where(is_dr & (~is_dl), "2_Drought_NonDeluge",
                 np.where((~is_dr) & is_dl, "3_NonDrought_Deluge", "4_NonDrought_NonDeluge"))
    )
    sub["_cell"] = cells_arr
    cell_names = ["1_Drought_Deluge", "2_Drought_NonDeluge", "3_NonDrought_Deluge", "4_NonDrought_NonDeluge"]

    x_cols_list: List[np.ndarray] = []
    for idx_c, cname in enumerate(cell_names):
        m_b = cells_arr == cname
        mask = m_b.astype(np.float64)
        c_sub = sub.loc[m_b, c_col].values
        x_cols_list.append((sub[c_col].values - float(np.mean(c_sub))) * mask)

    for idx_c, cname in enumerate(cell_names):
        m_b = cells_arr == cname
        mask = m_b.astype(np.float64)
        if idx_c > 0:
            x_cols_list.append(mask)
        for vc in ("ctrl_p1", "ctrl_logp", "ctrl_ptail"):
            vv = sub.loc[m_b, vc].values
            if float(np.std(vv)) > 1e-7:
                x_cols_list.append((sub[vc].values - float(np.mean(vv))) * mask)

    X_raw = np.column_stack(x_cols_list)
    y_raw = sub[y_col].values.astype(np.float64)

    fe_codes, _ = pd.factorize(sub["fe_st_season"], sort=False)
    n_fe = int(fe_codes.max() + 1)
    cnts = np.bincount(fe_codes).astype(np.float64)
    y = y_raw - (np.bincount(fe_codes, weights=y_raw) / cnts)[fe_codes]

    k = X_raw.shape[1]
    X = np.empty_like(X_raw)
    for j in range(k):
        X[:, j] = X_raw[:, j] - (np.bincount(fe_codes, weights=X_raw[:, j]) / cnts)[fe_codes]

    n_obs = len(y)
    clust_codes, clust_u = pd.factorize(sub["cluster_5deg"], sort=True)
    n_clust = len(clust_u)

    XtX_inv = np.linalg.pinv(X.T @ X)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta

    c_scores = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(c_scores, clust_codes, X * resid[:, None])
    dof_r = max(1, n_obs - n_fe - k)
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / dof_r)
    cov_cr1 = c_adj * (XtX_inv @ (c_scores.T @ c_scores) @ XtX_inv)

    # Index 0: Drought_Deluge; Index 1: Drought_NonDeluge
    b_dd = float(beta[0])
    se_dd = float(np.sqrt(max(cov_cr1[0, 0], 1e-18)))
    t_dd = b_dd / se_dd
    p_dd = float(2.0 * stats.t.sf(abs(t_dd), df=max(1, n_clust - 1)))

    b_dnd = float(beta[1])
    diff_wald = float(beta[0] - beta[1])
    var_wald = float(cov_cr1[0, 0] + cov_cr1[1, 1] - 2.0 * cov_cr1[0, 1])
    se_wald = float(np.sqrt(max(var_wald, 1e-18)))
    t_wald = diff_wald / se_wald
    p_wald = float(2.0 * stats.t.sf(abs(t_wald), df=max(1, n_clust - 1)))

    n_dd = int(np.sum(cells_arr == "1_Drought_Deluge"))

    return {
        "spec_id": int(spec["spec_id"]),
        "tier": spec["tier"],
        "spell_duration_d": int(spec["dur_d"]),
        "recession_buffer_d": int(spec["buf_d"]),
        "ant_drought_cutoff": f"P{int(round(ant_cut * 100)):02d}",
        "conc_index": spec["conc_col"],
        "response_metric": y_col,
        "regulation_sample": spec["sample"],
        "n_drought_deluge_events": n_dd,
        "n_panel_events": int(n_obs),
        "n_stations": int(sub["station_id"].nunique()),
        "n_clusters_5deg": int(n_clust),
        "beta_drought_deluge": round(b_dd, 5),
        "se_drought_deluge": round(se_dd, 5),
        "t_drought_deluge": round(t_dd, 3),
        "p_drought_deluge": p_dd,
        "beta_drought_nondeluge": round(b_dnd, 5),
        "wald_deluge_minus_nondeluge": round(diff_wald, 5),
        "t_wald_phase_flip": round(t_wald, 3),
        "p_wald_phase_flip": p_wald,
        "expected_negative_sign": bool(b_dd < 0.0),
        "sig_p05_negative": bool((b_dd < 0.0) and (p_dd < 0.05)),
        "sig_p10_negative": bool((b_dd < 0.0) and (p_dd < 0.10)),
    }


def main() -> None:
    t0 = time.time()
    p2_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase2")
    p2_dir.mkdir(parents=True, exist_ok=True)
    workers = max(2, min(14, (os.cpu_count() or 4) - 2))

    specs = build_64_spec_catalog()
    t1_pairs = sorted(list({(s["dur_d"], s["buf_d"]) for s in specs if s["tier"] == "Tier1_Caravan"}))
    t2_pairs = sorted(list({(s["dur_d"], s["buf_d"]) for s in specs if s["tier"] == "Tier2_USGS_GW"}))

    print(f">>> [Phase 2 - Script 06] Running 64-Specification Multiverse Audit ...")
    print(f"    Extracting Tier 1 Caravan panels for {len(t1_pairs)} (Duration, Buffer) pairs: {t1_pairs} ...")

    c_dir = WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638"
    shards = [str(p) for p in sorted(c_dir.glob("part_*.parquet"))]
    tasks = [(sp, t1_pairs) for sp in shards]

    t1_recs_by_db: Dict[Tuple[int, int], List[Dict[str, Any]]] = {pair: [] for pair in t1_pairs}
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for shard_out in ex.map(extract_tier1_multiverse_shard, tasks):
            for pair, rlist in shard_out.items():
                t1_recs_by_db[pair].extend(rlist)

    cm = pd.read_csv(
        c_dir / "caravan_4638_meta_clean.csv",
        usecols=["gauge_id", "gauge_lat", "gauge_lon", "dor_pct_x"],
    ).rename(columns={"gauge_id": "station_id", "dor_pct_x": "dor_pct"})
    cm["station_id"] = cm["station_id"].astype(str)
    blat = (np.floor(pd.to_numeric(cm["gauge_lat"], errors="coerce") / 5.0) * 5).fillna(0).astype(int)
    blon = (np.floor(pd.to_numeric(cm["gauge_lon"], errors="coerce") / 5.0) * 5).fillna(0).astype(int)
    cm["cluster_5deg"] = blat.astype(str) + "_" + blon.astype(str)

    t1_panels: Dict[Tuple[int, int], pd.DataFrame] = {}
    for pair, rlist in t1_recs_by_db.items():
        dfp = pd.DataFrame(rlist).merge(cm[["station_id", "cluster_5deg", "dor_pct"]], on="station_id", how="left")
        dfp["fe_st_season"] = dfp["station_id"].astype(str) + "_S" + dfp["season"].astype(str)
        dfp["ctrl_p1"] = (dfp["p_mm"] - dfp["p_mm"].mean()) / max(float(dfp["p_mm"].std()), 1e-6)
        dfp["ctrl_logp"] = np.log(np.maximum(dfp["p_mm"].values, 1e-3))
        dfp["ctrl_ptail"] = dfp["ptail_mm"].values
        t1_panels[pair] = dfp
        print(f"    Tier 1 (D={pair[0]}d, B={pair[1]}d): {len(dfp):,} anchored spells.")

    print(f">>> Extracting Tier 2 USGS Borehole panels for {len(t2_pairs)} (Duration, Buffer) pairs: {t2_pairs} ...")
    t2_panels = extract_tier2_multiverse_all(t2_pairs)
    for pair, dfp in t2_panels.items():
        print(f"    Tier 2 (D={pair[0]}d, B={pair[1]}d): {len(dfp):,} anchored spells.")

    print(">>> Estimating all 64 Within-(Station x Season) FE regressions with 5-deg spatial cluster SEs ...")
    out_rows: List[Dict[str, Any]] = []
    for sp in specs:
        pair = (sp["dur_d"], sp["buf_d"])
        panel_src = t1_panels[pair] if sp["tier"] == "Tier1_Caravan" else t2_panels[pair]
        out_rows.append(run_single_multiverse_spec(panel_src, sp))

    mv_df = pd.DataFrame(out_rows)
    nan_cnt = int(mv_df.isna().sum().sum())
    if nan_cnt > 0:
        raise ValueError(f"[AUDIT FAILURE] phase2_multiverse_64specs.csv contains {nan_cnt} NaNs!")

    f_mv = assert_safe_write(p2_dir / "phase2_multiverse_64specs.csv")
    mv_df.to_csv(f_mv, index=False)

    sign_pct_all = 100.0 * float(mv_df["expected_negative_sign"].mean())
    sig05_pct_all = 100.0 * float(mv_df["sig_p05_negative"].mean())
    sig10_pct_all = 100.0 * float(mv_df["sig_p10_negative"].mean())
    med_t_all = float(mv_df["t_drought_deluge"].median())
    med_t_wald = float(mv_df["t_wald_phase_flip"].median())

    t1_sub = mv_df[mv_df["tier"] == "Tier1_Caravan"]
    t2_sub = mv_df[mv_df["tier"] == "Tier2_USGS_GW"]

    print("\n" + "=" * 145)
    print("64-SPECIFICATION MULTIVERSE ROBUSTNESS AUDIT (DROUGHT-ENDING DELUGE RECHARGE PENALTY)")
    print("=" * 145)
    print(mv_df[[
        "spec_id", "tier", "spell_duration_d", "recession_buffer_d", "ant_drought_cutoff",
        "conc_index", "response_metric", "regulation_sample", "n_drought_deluge_events",
        "beta_drought_deluge", "t_drought_deluge", "p_drought_deluge", "t_wald_phase_flip",
    ]].to_string(index=False))
    print("=" * 145)
    print(
        f"[OVERALL 64 SPECS] Negative Sign Consistency: {sign_pct_all:.2f}% ({int(mv_df['expected_negative_sign'].sum())}/64) | "
        f"p < 0.05: {sig05_pct_all:.2f}% ({int(mv_df['sig_p05_negative'].sum())}/64) | "
        f"p < 0.10: {sig10_pct_all:.2f}% ({int(mv_df['sig_p10_negative'].sum())}/64) | "
        f"Median t-stat: {med_t_all:.3f} | Median Wald phase-flip t-stat: {med_t_wald:.3f}"
    )
    print(
        f"[TIER 1 - 48 SPECS] Negative Sign: {100.0*t1_sub['expected_negative_sign'].mean():.2f}% | "
        f"Median t-stat: {t1_sub['t_drought_deluge'].median():.3f} (IQR: {t1_sub['t_drought_deluge'].quantile(0.25):.3f} to {t1_sub['t_drought_deluge'].quantile(0.75):.3f})"
    )
    print(
        f"[TIER 2 - 16 SPECS] Negative Sign: {100.0*t2_sub['expected_negative_sign'].mean():.2f}% | "
        f"Median t-stat: {t2_sub['t_drought_deluge'].median():.3f} (IQR: {t2_sub['t_drought_deluge'].quantile(0.25):.3f} to {t2_sub['t_drought_deluge'].quantile(0.75):.3f})"
    )
    print("=" * 145)

    manifest = {
        "script": "src/06_phase2_multiverse_64specs.py",
        "elapsed_sec": round(time.time() - t0, 2),
        "n_specs": int(len(mv_df)),
        "sign_consistency_pct": round(sign_pct_all, 2),
        "n_negative_sign": int(mv_df["expected_negative_sign"].sum()),
        "sig_p05_negative_pct": round(sig05_pct_all, 2),
        "sig_p10_negative_pct": round(sig10_pct_all, 2),
        "median_t_stat_drought_deluge": round(med_t_all, 4),
        "median_t_stat_wald_phase_flip": round(med_t_wald, 4),
        "tier1_sign_consistency_pct": round(100.0 * float(t1_sub["expected_negative_sign"].mean()), 2),
        "tier1_median_t_stat": round(float(t1_sub["t_drought_deluge"].median()), 4),
        "tier2_sign_consistency_pct": round(100.0 * float(t2_sub["expected_negative_sign"].mean()), 2),
        "tier2_median_t_stat": round(float(t2_sub["t_drought_deluge"].median()), 4),
        "zero_nan_verified": True,
        "sha256": hashlib.sha256(f_mv.read_bytes()).hexdigest(),
    }
    f_man = assert_safe_write(p2_dir / "phase2_script06_manifest.json")
    f_man.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[COMPLETED] Script 06 in {time.time() - t0:.1f}s | Zero NaNs verified | Manifest: {f_man}")


if __name__ == "__main__":
    main()
