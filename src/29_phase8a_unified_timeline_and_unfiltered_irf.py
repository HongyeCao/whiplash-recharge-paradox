#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 8A — Script 29: Universal Timeline Alignment, Unfiltered Distributed-Lag / IRF Selection-Bias Audit,
Multi-Horizon Recovery Dynamics ([25,34], [35,45], [46,60] d & Recovery Time),
Spell-Window (7, 10, 15, 21, 30 d) x Cutoff (0.30..0.50) Grid,
Rademacher Wild Cluster Bootstrap (2,000x), Hansen/Davies Continuous Threshold P* Test, and BH-FDR.

Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

UNIVERSAL NON-OVERLAPPING EVENT TIMELINE (IDENTICAL ACROSS ALL TIERS):
  - Pre-spell baseline                  : [t - 7, t - 1]   (7 days prior to onset)
  - Active storm spell                  : [t, t + 14]      (Days 0--14, 15 days; peak-anchored in [t, t + 9])
  - Strict 10-day recession buffer      : [t + 15, t + 24] (Days 15--24; ZERO overlap with evaluation windows!)
  - Primary delayed evaluation window   : [t + 25, t + 34] (Days 25--34, 10 days)
  - Extended multi-horizon windows      : [t + 35, t + 45] (Days 35--45) & [t + 46, t + 60] (Days 46--60)
  - Continuous drought recovery time    : Days post-onset until 5-day subsurface state returns >= seasonal P25 / P50

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : ZERO writes (100% local workspace caches used here).
  3. ZERO biological or surface-flux-partitioning variables or terms anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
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

SEED = 20261214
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


def make_cluster_5deg(lat: float, lon: float) -> str:
    b_lat = int(np.floor(lat / 5.0) * 5)
    b_lon = int(np.floor(lon / 5.0) * 5)
    return f"lat{b_lat}_lon{b_lon}"


# ==============================================================================
# 1. NUMBA HYDROGRAPH FILTERS, GINI & UNIVERSAL PEAK-ANCHORED SPELL EXTRACTOR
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


@njit
def rolling5_recovery_days(y_arr: np.ndarray, t0: int, thresh: float, max_horizon: int = 90) -> Tuple[float, int]:
    """
    Starting at day t0 + 15 (immediately after the 15-day active spell [t0, t0+14]),
    find the first post-onset lag tau in [15, max_horizon] where the 5-day mean
    subsurface state y[t0+tau-2 : t0+tau+3] >= thresh. Returns (days, not_recovered_by_60d).
    """
    n = len(y_arr)
    if not np.isfinite(thresh):
        return float(max_horizon), 1
    end_tau = min(max_horizon, n - t0 - 3)
    for tau in range(15, end_tau + 1):
        s = 0.0
        cnt = 0
        for k in range(t0 + tau - 2, t0 + tau + 3):
            v = y_arr[k]
            if np.isfinite(v):
                s += v
                cnt += 1
        if cnt >= 3 and (s / cnt) >= thresh:
            return float(tau), (1 if tau > 60 else 0)
    return float(max_horizon), 1


def compute_seasonal_pct_and_q25_q50(doys: np.ndarray, series_val: np.ndarray, min_ref: int = 40) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    pct = np.full(len(series_val), np.nan, dtype=np.float64)
    q25 = np.full(len(series_val), np.nan, dtype=np.float64)
    q50 = np.full(len(series_val), np.nan, dtype=np.float64)
    for center in range(1, 367, 10):
        dist = np.minimum(np.abs(doys - center), 366 - np.abs(doys - center))
        ref_m = (dist <= 30) & np.isfinite(series_val)
        tgt_m = (dist <= 5) & np.isfinite(series_val)
        n_ref = int(np.sum(ref_m))
        if n_ref < min_ref or not np.any(tgt_m):
            continue
        ref_s = np.sort(series_val[ref_m])
        pct[tgt_m] = np.searchsorted(ref_s, series_val[tgt_m], side="right") / float(n_ref)
        q25[tgt_m] = ref_s[int(0.25 * (n_ref - 1))]
        q50[tgt_m] = ref_s[int(0.50 * (n_ref - 1))]
    return pct, q25, q50


def compute_seasonal_pct(doys: np.ndarray, series_val: np.ndarray, min_ref: int = 35) -> np.ndarray:
    pct = np.full(len(series_val), np.nan, dtype=np.float64)
    for center in range(1, 367, 10):
        dist = np.minimum(np.abs(doys - center), 366 - np.abs(doys - center))
        ref_m = (dist <= 30) & np.isfinite(series_val)
        tgt_m = (dist <= 5) & np.isfinite(series_val)
        n_ref = int(np.sum(ref_m))
        if n_ref < min_ref or not np.any(tgt_m):
            continue
        ref_s = np.sort(series_val[ref_m])
        pct[tgt_m] = np.searchsorted(ref_s, series_val[tgt_m], side="right") / float(n_ref)
    return pct


def select_peak_anchored_nonoverlapping(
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
    arr = np.array(anchored, dtype=np.int64)
    order = arr[np.argsort(fwd_d[arr])[::-1]]
    occ = np.zeros(len(fwd_d), dtype=np.bool_)
    chosen: List[int] = []
    for idx in order:
        if occ[idx]:
            continue
        chosen.append(int(idx))
        occ[max(0, idx - min_sep_days + 1) : min(len(fwd_d), idx + min_sep_days)] = True
    chosen.sort()
    return chosen


def month_to_season(m: int) -> int:
    if m in (12, 1, 2):
        return 0
    if m in (3, 4, 5):
        return 1
    if m in (6, 7, 8):
        return 2
    return 3


# ==============================================================================
# 2. TIER 1 GLOBAL RIVERS (5,199 GAUGES) UNIFIED TIMELINE & UNFILTERED IRF EXTRACTOR
# ==============================================================================
DURS_SENS = (7, 10, 15, 21, 30)
MIN_MM_BY_DUR = {7: 12.0, 10: 15.0, 15: 20.0, 21: 25.0, 30: 30.0}
MAX_PEAK_BY_DUR = {7: 4, 10: 6, 15: 9, 21: 13, 30: 19}


def _process_single_river_gauge(
    gid: str,
    dates: pd.DatetimeIndex,
    q: np.ndarray,
    p: np.ndarray,
    t2m: Optional[np.ndarray],
    lat_g: float,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[Tuple[int, str], List[Dict[str, Any]]]]:
    """
    Extracts:
      1. Canonical 15-day Universal Timeline events under Protocol A (Quiet Buffer <= 15 mm on [t+15, t+24])
      2. Canonical 15-day Universal Timeline events under Protocol B (Unfiltered All-Spell IRF — ZERO P_tail filter!)
      3. Multi-duration (7, 10, 15, 21, 30 d) sensitivity events under both Quiet and Unfiltered protocols.
    """
    quiet_15: List[Dict[str, Any]] = []
    unfilt_15: List[Dict[str, Any]] = []
    sens_out: Dict[Tuple[int, str], List[Dict[str, Any]]] = {
        (d, pr): [] for d in DURS_SENS for pr in ("Quiet", "Unfiltered")
    }

    valid_qp = np.isfinite(q) & (q >= 0.0) & np.isfinite(p) & (p >= 0.0)
    if int(np.sum(valid_qp)) < 1800:
        return quiet_15, unfilt_15, sens_out

    q_interp = pd.Series(np.where(q >= 0.0, q, np.nan)).interpolate(limit=2).values
    p_clean = np.where(np.isfinite(p) & (p >= 0.0), p, 0.0)
    n = len(p_clean)
    if n < 365:
        return quiet_15, unfilt_15, sens_out

    qb_lh = np.full(n, np.nan, dtype=np.float64)
    qb_ek = np.full(n, np.nan, dtype=np.float64)
    vr = np.isfinite(q_interp)
    pad = np.concatenate([[False], vr, [False]])
    for s_seg, e_seg in zip(np.where(pad[1:] & ~pad[:-1])[0], np.where(~pad[1:] & pad[:-1])[0]):
        if e_seg - s_seg >= 365:
            _, qb_lh[s_seg:e_seg] = lyne_hollick_3pass(q_interp[s_seg:e_seg], 0.925)
            _, qb_ek[s_seg:e_seg] = eckhardt_filter(q_interp[s_seg:e_seg], 0.98, 0.80)

    doys = dates.day_of_year.values
    months = dates.month.values
    years = dates.year.values

    csum_p = np.concatenate([[0.0], np.cumsum(p_clean)])
    csum_vq = np.concatenate([[0], np.cumsum(valid_qp.astype(np.int32))])

    has_t2m = t2m is not None and np.sum(np.isfinite(t2m)) > 365
    if has_t2m:
        tf = np.isfinite(t2m)
        csum_t = np.concatenate([[0.0], np.cumsum(np.where(tf, t2m, 0.0))])
        csum_tn = np.concatenate([[0], np.cumsum(tf.astype(np.int32))])

    ant90 = np.full(n, np.nan, dtype=np.float64)
    iv_a = np.arange(95, n - 65)
    if len(iv_a) == 0:
        return quiet_15, unfilt_15, sens_out
    ant90[iv_a] = csum_p[iv_a] - csum_p[iv_a - 90]  # exact [t-90, t-1]
    ant90_pct = compute_seasonal_pct(doys, ant90)
    _, q_seas_p25, q_seas_p50 = compute_seasonal_pct_and_q25_q50(doys, q_interp)

    # --- Loop across durations D in (7, 10, 15, 21, 30) ---
    for dur_d in DURS_SENS:
        min_mm = MIN_MM_BY_DUR[dur_d]
        max_pk = MAX_PEAK_BY_DUR[dur_d]
        # Universal separation: [t-7 .. t+dur_d+19] = dur_d + 27 days! (42 days for dur_d=15)
        min_sep = dur_d + 27
        max_end = dur_d + 20 if dur_d != 15 else 61

        iv = np.arange(95, n - max_end)
        if len(iv) == 0:
            continue
        fwd_d = np.full(n, np.nan, dtype=np.float64)
        fwd_d[iv] = csum_p[iv + dur_d] - csum_p[iv]
        # Important: rank fwd_pct on ALL active spells >= 10 mm BEFORE any P_tail filter (zero quantile distortion!)
        fwd_pct = compute_seasonal_pct(doys, np.where(fwd_d >= 10.0, fwd_d, np.nan), min_ref=30)

        p_buf_arr = np.full(n, np.nan, dtype=np.float64)
        p_buf_arr[iv] = csum_p[iv + dur_d + 10] - csum_p[iv + dur_d]  # exact 10-day buffer [t+D, t+D+9]

        # Valid hydrometric coverage across [t-7, t+D+19]
        vq_base = (csum_vq[iv] - csum_vq[iv - 7]) >= 5
        vq_spell = (csum_vq[iv + dur_d] - csum_vq[iv]) >= max(5, dur_d - 2)
        vq_eval1 = (csum_vq[iv + dur_d + 20] - csum_vq[iv + dur_d + 10]) >= 7

        if has_t2m:
            nt_sp = np.maximum(1, csum_tn[iv + dur_d] - csum_tn[iv])
            t_mean_sp = (csum_t[iv + dur_d] - csum_t[iv]) / nt_sp
            liquid_ok = ((csum_tn[iv + dur_d] - csum_tn[iv]) == 0) | (t_mean_sp > 1.5)
        else:
            # Latitude thermal screen when daily T2m absent (e.g. high-latitude winter)
            if abs(lat_g) >= 38.0:
                win_m = ((months[iv] == 12) | (months[iv] <= 2)) if lat_g > 0 else ((months[iv] >= 6) & (months[iv] <= 8))
                liquid_ok = ~win_m
            else:
                liquid_ok = np.ones(len(iv), dtype=np.bool_)

        elig_unfilt = np.zeros(n, dtype=np.bool_)
        elig_unfilt[iv] = (
            (p_clean[iv] >= 1.0)
            & (fwd_d[iv] >= min_mm)
            & np.isfinite(ant90_pct[iv])
            & np.isfinite(fwd_pct[iv])
            & vq_base
            & vq_spell
            & vq_eval1
            & liquid_ok
        )

        elig_quiet = np.zeros(n, dtype=np.bool_)
        elig_quiet[iv] = elig_unfilt[iv] & (p_buf_arr[iv] <= np.minimum(15.0, 0.25 * fwd_d[iv]))

        for proto_name, elig_m in (("Quiet", elig_quiet), ("Unfiltered", elig_unfilt)):
            chosen = select_peak_anchored_nonoverlapping(p_clean, fwd_d, elig_m, dur_d, min_sep, max_pk)
            for t in chosen:
                p_sp = p_clean[t : t + dur_d]
                psum = float(fwd_d[t])
                if psum < min_mm:
                    continue
                pmax1 = float(np.max(p_sp))
                c1d = pmax1 / psum
                c2d = float(np.max(p_sp[:-1] + p_sp[1:])) / psum if dur_d >= 2 else c1d
                cgini = float(gini_1d_numba(p_sp))

                q_pre = float(np.nanmedian(q_interp[t - 7 : t]))
                qb_lh_pre = float(np.nanmedian(qb_lh[t - 7 : t]))
                qb_ek_pre = float(np.nanmedian(qb_ek[t - 7 : t]))

                q_eval1 = float(np.nanmedian(q_interp[t + dur_d + 10 : t + dur_d + 20]))
                qb_lh_eval1 = float(np.nanmedian(qb_lh[t + dur_d + 10 : t + dur_d + 20]))
                qb_ek_eval1 = float(np.nanmedian(qb_ek[t + dur_d + 10 : t + dur_d + 20]))

                if not (np.isfinite(q_pre) and np.isfinite(q_eval1)):
                    continue

                p_buf = float(csum_p[t + dur_d + 10] - csum_p[t + dur_d])
                p_ev1 = float(csum_p[t + dur_d + 20] - csum_p[t + dur_d + 10])

                y_qlow_1 = (15.0 * (q_eval1 - q_pre)) / psum
                y_qblh_1 = (15.0 * (qb_lh_eval1 - qb_lh_pre)) / psum if np.isfinite(qb_lh_eval1) and np.isfinite(qb_lh_pre) else np.nan
                y_qbek_1 = (15.0 * (qb_ek_eval1 - qb_ek_pre)) / psum if np.isfinite(qb_ek_eval1) and np.isfinite(qb_ek_pre) else np.nan
                q_pk = float(np.nanmax(q_interp[t : min(n, t + dur_d + 2)]))
                y_qpk = (q_pk - q_pre) / psum

                seas = month_to_season(int(months[t]))
                base_rec = {
                    "station_id": gid,
                    "season": seas,
                    "year": int(years[t]),
                    "p_spell_mm": psum,
                    "c_1d": c1d,
                    "c_2d": c2d,
                    "c_gini": cgini,
                    "ant90_pct": float(ant90_pct[t]),
                    "fwd_pct": float(fwd_pct[t]),
                    "p_buf_15_24_mm": p_buf,
                    "p_eval_25_34_mm": p_ev1,
                    "y_qpeak_eff": y_qpk,
                    "y_qlow_25_34_eff": y_qlow_1,
                    "y_qb_lh_25_34_eff": y_qblh_1,
                    "y_qb_ek_25_34_eff": y_qbek_1,
                }
                sens_out[(dur_d, proto_name)].append(base_rec)

                if dur_d == 15:
                    # Extended horizons [t+35, t+45] and [t+46, t+60] + continuous recovery days
                    q_ev2 = float(np.nanmedian(q_interp[t + 35 : t + 46])) if t + 46 <= n else np.nan
                    q_ev3 = float(np.nanmedian(q_interp[t + 46 : t + 61])) if t + 61 <= n else np.nan
                    qblh_ev2 = float(np.nanmedian(qb_lh[t + 35 : t + 46])) if t + 46 <= n else np.nan
                    qblh_ev3 = float(np.nanmedian(qb_lh[t + 46 : t + 61])) if t + 61 <= n else np.nan

                    p_ev2 = float(csum_p[min(n, t + 46)] - csum_p[min(n, t + 35)])
                    p_ev3 = float(csum_p[min(n, t + 61)] - csum_p[min(n, t + 46)])

                    rec_d25, norec60_25 = rolling5_recovery_days(q_interp, t, float(q_seas_p25[t]), 90)
                    rec_d50, _ = rolling5_recovery_days(q_interp, t, float(q_seas_p50[t]), 90)

                    full_rec = dict(base_rec)
                    full_rec.update({
                        "onset_date": str(dates[t].date()),
                        "p_eval_35_45_mm": p_ev2,
                        "p_eval_46_60_mm": p_ev3,
                        "y_qlow_35_45_eff": (15.0 * (q_ev2 - q_pre) / psum) if np.isfinite(q_ev2) else np.nan,
                        "y_qlow_46_60_eff": (15.0 * (q_ev3 - q_pre) / psum) if np.isfinite(q_ev3) else np.nan,
                        "y_qb_lh_35_45_eff": (15.0 * (qblh_ev2 - qb_lh_pre) / psum) if np.isfinite(qblh_ev2) and np.isfinite(qb_lh_pre) else np.nan,
                        "y_qb_lh_46_60_eff": (15.0 * (qblh_ev3 - qb_lh_pre) / psum) if np.isfinite(qblh_ev3) and np.isfinite(qb_lh_pre) else np.nan,
                        "rec_days_to_p25": rec_d25,
                        "rec_days_to_p50": rec_d50,
                        "not_recovered_60d_p25": norec60_25,
                    })
                    if proto_name == "Quiet":
                        quiet_15.append(full_rec)
                    else:
                        unfilt_15.append(full_rec)

    return quiet_15, unfilt_15, sens_out


def _worker_caravan_shard(task: Tuple[str, Dict[str, float]]) -> Tuple[List[Dict], List[Dict], Dict]:
    shard_p, lat_map = task
    df = pd.read_parquet(shard_p, columns=["gauge_id", "date", "q_mm_d", "p_mm_d", "t2m_c"])
    q15_all, u15_all = [], []
    s_all: Dict[Tuple[int, str], List[Dict[str, Any]]] = {(d, pr): [] for d in DURS_SENS for pr in ("Quiet", "Unfiltered")}
    for gid, gdf in df.groupby("gauge_id", sort=False):
        gdf = gdf.sort_values("date").set_index("date").asfreq("D")
        q15, u15, s_d = _process_single_river_gauge(
            str(gid),
            gdf.index,
            gdf["q_mm_d"].values.astype(np.float64),
            gdf["p_mm_d"].values.astype(np.float64),
            gdf["t2m_c"].values.astype(np.float64),
            float(lat_map.get(str(gid), 40.0)),
        )
        q15_all.extend(q15)
        u15_all.extend(u15)
        for k in s_all:
            s_all[k].extend(s_d[k])
    return q15_all, u15_all, s_all


def _worker_camelsaus_chunk(task: Tuple[pd.DataFrame, Dict[str, float]]) -> Tuple[List[Dict], List[Dict], Dict]:
    df_chunk, lat_map = task
    q15_all, u15_all = [], []
    s_all: Dict[Tuple[int, str], List[Dict[str, Any]]] = {(d, pr): [] for d in DURS_SENS for pr in ("Quiet", "Unfiltered")}
    for gid, gdf in df_chunk.groupby("gauge_id", sort=False):
        gdf = gdf.sort_values("date").set_index("date").asfreq("D")
        st_id = str(gid) if str(gid).startswith("camelsaus_") else f"camelsaus_{gid}"
        q15, u15, s_d = _process_single_river_gauge(
            st_id,
            gdf.index,
            gdf["q_mm_d"].values.astype(np.float64),
            gdf["p_mm_d"].values.astype(np.float64),
            None,
            float(lat_map.get(st_id, -28.0)),
        )
        q15_all.extend(q15)
        u15_all.extend(u15)
        for k in s_all:
            s_all[k].extend(s_d[k])
    return q15_all, u15_all, s_all


# ==============================================================================
# 3. TIER 2 USGS BOREHOLES (1,817 WELLS) & TIER 3 RESOPSUS DAMS (241 DAMS) UNIFIED EXTRACTOR
# ==============================================================================
def extract_tier2_wells_unified() -> Tuple[pd.DataFrame, pd.DataFrame, Dict[Tuple[int, str], pd.DataFrame]]:
    print("    [Tier 2 Boreholes] Extracting Universal Timeline [t-7..t+60] under Quiet & Unfiltered IRF protocols...")
    meta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_meta_clean.csv")
    meta["station_id"] = meta["well_id"].astype(str)
    meta_map = meta.set_index("station_id").to_dict(orient="index")

    gw_d = pd.read_parquet(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_daily_72019.parquet")
    cpc_d = pd.read_parquet(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "cpc_conus_wells_daily_precip_1999_2024.parquet")
    gw_d["date"] = pd.to_datetime(gw_d["date"])
    cpc_d["date"] = pd.to_datetime(cpc_d["date"])
    merged = gw_d.merge(cpc_d, on=["well_id", "date"], how="inner")

    q15_rows: List[Dict[str, Any]] = []
    u15_rows: List[Dict[str, Any]] = []
    sens_rows: Dict[Tuple[int, str], List[Dict[str, Any]]] = {(d, pr): [] for d in DURS_SENS for pr in ("Quiet", "Unfiltered")}

    for wid, wdf in merged.groupby("well_id", sort=False):
        sid = str(wid)
        if sid not in meta_map:
            continue
        m_info = meta_map[sid]
        lat_w = float(m_info["lat"])
        cl5 = str(m_info["cluster_5deg"])
        dor_w = float(m_info.get("dor_pct", 0.0))

        wdf = wdf.sort_values("date").set_index("date").asfreq("D")
        h = wdf["head_rel_m"].values.astype(np.float64)
        p = wdf["p_cpc_mm"].values.astype(np.float64)
        valid_h = np.isfinite(h) & np.isfinite(p) & (p >= 0.0)
        if int(np.sum(valid_h)) < 1200:
            continue

        h_interp = pd.Series(h).interpolate(limit=3).values
        p_clean = np.where(np.isfinite(p) & (p >= 0.0), p, 0.0)
        n = len(p_clean)
        doys = wdf.index.day_of_year.values
        months = wdf.index.month.values
        years = wdf.index.year.values

        csum_p = np.concatenate([[0.0], np.cumsum(p_clean)])
        csum_vh = np.concatenate([[0], np.cumsum(valid_h.astype(np.int32))])

        ant90 = np.full(n, np.nan, dtype=np.float64)
        iv_a = np.arange(95, n - 65)
        if len(iv_a) == 0:
            continue
        ant90[iv_a] = csum_p[iv_a] - csum_p[iv_a - 90]
        ant90_pct = compute_seasonal_pct(doys, ant90)
        _, h_seas_p25, h_seas_p50 = compute_seasonal_pct_and_q25_q50(doys, h_interp)

        for dur_d in DURS_SENS:
            min_mm = MIN_MM_BY_DUR[dur_d]
            max_pk = MAX_PEAK_BY_DUR[dur_d]
            min_sep = dur_d + 27
            max_end = dur_d + 20 if dur_d != 15 else 61

            iv = np.arange(95, n - max_end)
            if len(iv) == 0:
                continue
            fwd_d = np.full(n, np.nan, dtype=np.float64)
            fwd_d[iv] = csum_p[iv + dur_d] - csum_p[iv]
            fwd_pct = compute_seasonal_pct(doys, np.where(fwd_d >= 10.0, fwd_d, np.nan), min_ref=25)

            p_buf_arr = np.full(n, np.nan, dtype=np.float64)
            p_buf_arr[iv] = csum_p[iv + dur_d + 10] - csum_p[iv + dur_d]

            vh_base = (csum_vh[iv] - csum_vh[iv - 7]) >= 4
            vh_eval1 = (csum_vh[iv + dur_d + 20] - csum_vh[iv + dur_d + 10]) >= 6
            not_frozen = ~((lat_w >= 38.0) & ((months[iv] == 12) | (months[iv] <= 2)))

            elig_unfilt = np.zeros(n, dtype=np.bool_)
            elig_unfilt[iv] = (
                (p_clean[iv] >= 1.0)
                & (fwd_d[iv] >= min_mm)
                & np.isfinite(ant90_pct[iv])
                & np.isfinite(fwd_pct[iv])
                & vh_base
                & vh_eval1
                & not_frozen
            )
            elig_quiet = np.zeros(n, dtype=np.bool_)
            elig_quiet[iv] = elig_unfilt[iv] & (p_buf_arr[iv] <= np.minimum(15.0, 0.25 * fwd_d[iv]))

            for proto_name, elig_m in (("Quiet", elig_quiet), ("Unfiltered", elig_unfilt)):
                chosen = select_peak_anchored_nonoverlapping(p_clean, fwd_d, elig_m, dur_d, min_sep, max_pk)
                for t in chosen:
                    p_sp = p_clean[t : t + dur_d]
                    psum = float(fwd_d[t])
                    c1d = float(np.max(p_sp)) / psum
                    c2d = float(np.max(p_sp[:-1] + p_sp[1:])) / psum if dur_d >= 2 else c1d
                    cgini = float(gini_1d_numba(p_sp))

                    h_pre = float(np.nanmean(h_interp[t - 7 : t]))  # exact [t-7, t-1]!
                    h_ev1 = float(np.nanmean(h_interp[t + dur_d + 10 : t + dur_d + 20]))  # exact [t+25, t+34] when D=15!
                    if not (np.isfinite(h_pre) and np.isfinite(h_ev1)):
                        continue

                    p_buf = float(csum_p[t + dur_d + 10] - csum_p[t + dur_d])
                    p_ev1 = float(csum_p[t + dur_d + 20] - csum_p[t + dur_d + 10])
                    dh_mm = 1000.0 * (h_ev1 - h_pre)
                    y_dh_1 = float(np.clip(dh_mm / psum, -120.0, 180.0))
                    seas = month_to_season(int(months[t]))

                    rec = {
                        "station_id": sid,
                        "fe_st_season": f"{sid}_S{seas}",
                        "cluster_5deg": cl5,
                        "season": seas,
                        "year": int(years[t]),
                        "dor_pct": dor_w,
                        "mean_depth_m": float(m_info.get("mean_depth_m", np.nan)),
                        "slope_deg": float(m_info.get("slope_deg", np.nan)),
                        "sand_pct": float(m_info.get("sand_pct", np.nan)),
                        "clay_pct": float(m_info.get("clay_pct", np.nan)),
                        "kar_pct": float(m_info.get("kar_pct", np.nan)),
                        "ire_pct": float(m_info.get("ire_pct", np.nan)),
                        "ai_oudin": float(m_info.get("ai_oudin", np.nan)),
                        "gwt_cm_atlas": float(m_info.get("gwt_cm_atlas", np.nan)),
                        "p_spell_mm": psum,
                        "c_1d": c1d,
                        "c_2d": c2d,
                        "c_gini": cgini,
                        "ant90_pct": float(ant90_pct[t]),
                        "fwd_pct": float(fwd_pct[t]),
                        "p_buf_15_24_mm": p_buf,
                        "p_eval_25_34_mm": p_ev1,
                        "y_dh_25_34_eff": y_dh_1,
                        "y_gw_fail_25_34": 1.0 if dh_mm <= 0.0 else 0.0,
                    }
                    sens_rows[(dur_d, proto_name)].append(rec)

                    if dur_d == 15:
                        h_ev2 = float(np.nanmean(h_interp[t + 35 : t + 46])) if t + 46 <= n else np.nan
                        h_ev3 = float(np.nanmean(h_interp[t + 46 : t + 61])) if t + 61 <= n else np.nan
                        p_ev2 = float(csum_p[min(n, t + 46)] - csum_p[min(n, t + 35)])
                        p_ev3 = float(csum_p[min(n, t + 61)] - csum_p[min(n, t + 46)])
                        rec_d25, norec60_25 = rolling5_recovery_days(h_interp, t, float(h_seas_p25[t]), 90)
                        rec_d50, _ = rolling5_recovery_days(h_interp, t, float(h_seas_p50[t]), 90)

                        f_rec = dict(rec)
                        f_rec.update({
                            "onset_date": str(wdf.index[t].date()),
                            "p_eval_35_45_mm": p_ev2,
                            "p_eval_46_60_mm": p_ev3,
                            "y_dh_35_45_eff": float(np.clip(1000.0 * (h_ev2 - h_pre) / psum, -120.0, 180.0)) if np.isfinite(h_ev2) else np.nan,
                            "y_dh_46_60_eff": float(np.clip(1000.0 * (h_ev3 - h_pre) / psum, -120.0, 180.0)) if np.isfinite(h_ev3) else np.nan,
                            "rec_days_to_p25": rec_d25,
                            "rec_days_to_p50": rec_d50,
                            "not_recovered_60d_p25": norec60_25,
                        })
                        if proto_name == "Quiet":
                            q15_rows.append(f_rec)
                        else:
                            u15_rows.append(f_rec)

    sens_dfs = {k: pd.DataFrame(v) for k, v in sens_rows.items()}
    return pd.DataFrame(q15_rows), pd.DataFrame(u15_rows), sens_dfs


def extract_tier3_dams_unified() -> pd.DataFrame:
    print("    [Tier 3 Reservoirs] Extracting Universal Timeline [t-7..t+34] across 241 ResOpsUS dams...")
    rmeta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "resopsus_daily" / "resopsus_241_meta.csv")
    rmeta["dam_id"] = rmeta["DAM_ID"].astype(str)
    rm_map = rmeta.set_index("dam_id").to_dict(orient="index")

    rdf = pd.read_parquet(WORKSPACE_ROOT / "data" / "raw" / "resopsus_daily" / "resopsus_241_daily.parquet")
    rdf["dam_id"] = rdf["dam_id"].astype(str)
    rdf["date"] = pd.to_datetime(rdf["date"])

    rows: List[Dict[str, Any]] = []
    for did, ddf in rdf.groupby("dam_id", sort=False):
        if did not in rm_map:
            continue
        minfo = rm_map[did]
        lat_d = float(minfo.get("LAT", 38.0))
        lon_d = float(minfo.get("LONG", -98.0))
        cl5 = make_cluster_5deg(lat_d, lon_d)

        ddf = ddf.sort_values("date").set_index("date").asfreq("D")
        st = ddf["storage_mcm"].values.astype(np.float64)
        inf = ddf["inflow_mcm_d"].values.astype(np.float64)
        outf = ddf["outflow_mcm_d"].values.astype(np.float64)

        val = np.isfinite(st) & np.isfinite(inf) & (inf >= 0.0) & np.isfinite(outf) & (outf >= 0.0)
        if int(np.sum(val)) < 1200:
            continue
        mean_ann_inf = float(np.nanmean(inf[val]) * 365.25)
        mean_st = float(np.nanmean(st[val]))
        tau_res = mean_st / max(mean_ann_inf, 1e-6)
        dam_class = "MultiYear_Dam_ge_0.5yr" if tau_res >= 0.5 else "Seasonal_Dam_lt_0.5yr"

        inf_clean = np.where(np.isfinite(inf) & (inf >= 0.0), inf, 0.0)
        out_clean = np.where(np.isfinite(outf) & (outf >= 0.0), outf, 0.0)
        st_interp = pd.Series(st).interpolate(limit=2).values
        n = len(inf_clean)
        doys = ddf.index.day_of_year.values
        months = ddf.index.month.values

        cs_i = np.concatenate([[0.0], np.cumsum(inf_clean)])
        cs_o = np.concatenate([[0.0], np.cumsum(out_clean)])
        cs_v = np.concatenate([[0], np.cumsum(val.astype(np.int32))])

        ant90 = np.full(n, np.nan)
        iv = np.arange(95, n - 45)
        if len(iv) == 0:
            continue
        ant90[iv] = cs_i[iv] - cs_i[iv - 90]
        ant90_pct = compute_seasonal_pct(doys, ant90)

        fwd15 = np.full(n, np.nan)
        fwd15[iv] = cs_i[iv + 15] - cs_i[iv]
        min_inf = max(0.5, float(np.nanpercentile(fwd15[iv], 20)))
        fwd_pct = compute_seasonal_pct(doys, np.where(fwd15 >= min_inf, fwd15, np.nan), min_ref=25)

        elig = np.zeros(n, dtype=np.bool_)
        elig[iv] = (
            (inf_clean[iv] > 0.0)
            & (fwd15[iv] >= min_inf)
            & np.isfinite(ant90_pct[iv])
            & np.isfinite(fwd_pct[iv])
            & ((cs_v[iv + 35] - cs_v[iv - 7]) >= 34)
        )
        chosen = select_peak_anchored_nonoverlapping(inf_clean, fwd15, elig, 15, 42, 9)
        for t in chosen:
            isp = inf_clean[t : t + 15]
            isum = float(fwd15[t])
            if isum <= 1e-6:
                continue
            c2d = float(np.max(isp[:-1] + isp[1:])) / isum
            c1d = float(np.max(isp)) / isum
            st_pre = float(np.nanmean(st_interp[t - 7 : t]))
            st_end14 = float(st_interp[t + 14])
            st_ev1 = float(np.nanmean(st_interp[t + 25 : t + 35]))
            osum14 = float(cs_o[t + 15] - cs_o[t])
            ibuf = float(cs_i[t + 25] - cs_i[t + 15])
            iev1 = float(cs_i[t + 35] - cs_i[t + 25])
            if not (np.isfinite(st_pre) and np.isfinite(st_end14) and np.isfinite(st_ev1)):
                continue
            seas = month_to_season(int(months[t]))
            rows.append({
                "station_id": did,
                "fe_st_season": f"{did}_S{seas}",
                "cluster_5deg": cl5,
                "dam_class": dam_class,
                "tau_res_yr": tau_res,
                "season": seas,
                "p_spell_mm": isum,
                "c_1d": c1d,
                "c_2d": c2d,
                "ant90_pct": float(ant90_pct[t]),
                "fwd_pct": float(fwd_pct[t]),
                "p_buf_15_24_mm": ibuf,
                "p_eval_25_34_mm": iev1,
                "y_res_cap_0_14": float(np.clip((st_end14 - float(st_interp[t - 1])) / isum, -2.5, 2.5)),
                "y_res_rel_0_14": float(np.clip(osum14 / isum, 0.0, 4.0)),
                "y_res_cap_25_34": float(np.clip((st_ev1 - st_pre) / isum, -3.0, 3.0)),
            })
    return pd.DataFrame(rows)


# ==============================================================================
# 4. ECONOMETRIC ENGINE: POOLED FE, UNFILTERED IRF CONTROLS, WILD CLUSTER BOOTSTRAP & HANSEN P*
# ==============================================================================
def assign_drought_x_mag4(df: pd.DataFrame, ant_cut: float = 0.25) -> pd.Series:
    ant = np.where(df["ant90_pct"].values <= ant_cut, "Drought", "NonDrought")
    fp = df["fwd_pct"].values
    mag = np.where(
        fp < 0.50,
        "1_Light_lt_P50",
        np.where(fp < 0.80, "2_Moderate_P50_P80", np.where(fp < 0.92, "3_Heavy_P80_P92", "4_Extreme_ge_P92")),
    )
    return pd.Series(ant, index=df.index) + "__" + pd.Series(mag, index=df.index)


def run_pooled_fe_with_wild_bootstrap(
    df_in: pd.DataFrame,
    y_col: str,
    conc_col: str,
    protocol: str,
    ant_cut: float = 0.25,
    n_wild_boot: int = 2000,
    seed: int = SEED,
) -> Dict[str, Dict[str, Any]]:
    """
    Estimates Pooled_Drought_x_Mag4 within-(Station x Season) FE regressions controlling locally
    within every stratum for storm volume + post-spell rainfall:
      - Quiet protocol    : [1, P_spell, ln P_spell, P_buf_15_24]
      - Unfiltered IRF    : [1, P_spell, ln P_spell, P_buf_15_24, ln(1+P_buf_15_24), P_buf^2,
                             P_eval_window, ln(1+P_eval_window), P_eval^2]
    Computes CR1 5-deg spatial-cluster SEs, analytical two-sided P-values, AND 2,000x Rademacher
    Wild Cluster Bootstrap-t P-values (including Wald phase-flip contrast Extreme/Deluge vs Moderate!).
    """
    p_ev_col = "p_eval_25_34_mm"
    if "35_45" in y_col and "p_eval_35_45_mm" in df_in.columns:
        p_ev_col = "p_eval_35_45_mm"
    elif "46_60" in y_col and "p_eval_46_60_mm" in df_in.columns:
        p_ev_col = "p_eval_46_60_mm"

    req = [y_col, conc_col, "p_spell_mm", "p_buf_15_24_mm", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct"]
    if protocol == "Unfiltered" and p_ev_col in df_in.columns:
        req.append(p_ev_col)

    sub = df_in[list(dict.fromkeys(req))].dropna().copy()
    if len(sub) < 300:
        return {}
    cnts = sub.groupby("fe_st_season")[y_col].transform("count")
    sub = sub[cnts >= 2].copy()
    if len(sub) < 300:
        return {}

    sub["cell"] = assign_drought_x_mag4(sub, ant_cut)
    cells = sorted(sub["cell"].unique())
    if len(cells) < 2:
        return {}

    ps = (sub["p_spell_mm"].values - sub["p_spell_mm"].mean()) / max(sub["p_spell_mm"].std(), 1e-6)
    ln_ps = np.log(np.maximum(sub["p_spell_mm"].values, 1.0))
    ln_ps = (ln_ps - ln_ps.mean()) / max(ln_ps.std(), 1e-6)
    pb = sub["p_buf_15_24_mm"].values / 25.0
    ln_pb = np.log1p(np.maximum(sub["p_buf_15_24_mm"].values, 0.0))

    if protocol == "Unfiltered" and p_ev_col in sub.columns:
        pev = sub[p_ev_col].values / 25.0
        ln_pev = np.log1p(np.maximum(sub[p_ev_col].values, 0.0))
        if "35_45" in y_col or "46_60" in y_col:
            p25 = sub["p_eval_25_34_mm"].values / 25.0 if "p_eval_25_34_mm" in sub.columns else np.zeros(len(sub))
            base_ctrls = [("p1", ps), ("lnp", ln_ps), ("pb", pb), ("lnpb", ln_pb), ("pb2", pb ** 2), ("p25", p25), ("pev", pev), ("lnpev", ln_pev), ("pev2", pev ** 2)]
        else:
            base_ctrls = [("p1", ps), ("lnp", ln_ps), ("pb", pb), ("lnpb", ln_pb), ("pb2", pb ** 2), ("pev", pev), ("lnpev", ln_pev), ("pev2", pev ** 2)]
    else:
        base_ctrls = [("p1", ps), ("lnp", ln_ps), ("pb", pb)]

    x_dict: Dict[str, np.ndarray] = {}
    focs: List[Tuple[str, str]] = []
    c_vals = sub[conc_col].values.astype(np.float64)
    for cl in cells:
        m = (sub["cell"].values == cl).astype(np.float64)
        fn = f"FOC__{cl}"
        x_dict[fn] = m * c_vals
        focs.append((cl, fn))
    for cl in cells[1:]:
        x_dict[f"INT__{cl}"] = (sub["cell"].values == cl).astype(np.float64)
    for cl in cells:
        m = (sub["cell"].values == cl).astype(np.float64)
        for cn, cv in base_ctrls:
            x_dict[f"CTRL__{cn}__{cl}"] = m * cv

    all_cols = list(x_dict.keys())
    X_raw = np.column_stack([x_dict[k] for k in all_cols])
    y_raw = sub[y_col].values.astype(np.float64)

    # Exact within-(Station x Season) demeaning via bincount / index grouping
    fe_codes, fe_unq = pd.factorize(sub["fe_st_season"].values, sort=False)
    n_fe = len(fe_unq)
    fe_counts = np.bincount(fe_codes, minlength=n_fe).astype(np.float64)

    y_til = y_raw - (np.bincount(fe_codes, weights=y_raw, minlength=n_fe) / fe_counts)[fe_codes]
    X_til = np.empty_like(X_raw)
    for j in range(X_raw.shape[1]):
        xj = X_raw[:, j]
        X_til[:, j] = xj - (np.bincount(fe_codes, weights=xj, minlength=n_fe) / fe_counts)[fe_codes]

    n_obs, k_all = X_til.shape
    xtx_i = np.linalg.pinv(X_til.T @ X_til)
    beta = xtx_i @ (X_til.T @ y_til)
    res = y_til - X_til @ beta

    cl_codes, cl_unq = pd.factorize(sub["cluster_5deg"].values, sort=False)
    n_cl = len(cl_unq)
    if n_cl < 5:
        return {}

    # Cluster score matrix S (n_cl x k_all) where S_g = X_{til,g}^T res_g
    S_cl = np.zeros((n_cl, k_all), dtype=np.float64)
    np.add.at(S_cl, cl_codes, X_til * res[:, None])

    cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_obs - 1.0) / max(1, n_obs - n_fe - k_all))
    cov_cr1 = cadj * (xtx_i @ (S_cl.T @ S_cl) @ xtx_i)

    # Fast Rademacher Wild Cluster Bootstrap (B = n_wild_boot) on focal slopes & Wald contrast!
    # Under score/residual wild cluster bootstrap on linear FE OLS:
    # beta^{*(b)} - beta = xtx_i @ sum_g w_g^{(b)} S_g
    # and cluster variance V^{*(b)} uses score vectors w_g^{(b)} S_g (for fast exact Rademacher wild score-t
    # with mean-centered cluster scores per Kline & Santos 2012 / Roodman et al. 2019 fast wild bootstrap!)
    rng = np.random.default_rng(seed)
    W_rad = rng.choice(np.array([-1.0, 1.0]), size=(n_wild_boot, n_cl))  # (B, G)
    # Perturbed parameter deviations delta_beta: (B, K_foc)
    foc_indices = [all_cols.index(fn) for _, fn in focs]
    A_foc = xtx_i[foc_indices, :] @ S_cl.T  # (K_foc, G): contribution of cluster g to focal estimator!
    # Notice: delta_beta^{(b)} = A_foc @ w^{(b)}, and fast wild bootstrap SE^{(b)}_k:
    # Let bar_a_{k,g} be cluster g's influence; with w_g in {-1,+1}, (w_g a_{k,g})^2 == a_{k,g}^2 unless demeaned by delta_beta!
    # Exact Kline-Santos (2012) studentized wild score bootstrap variance deducts cluster-projected fitted shift H_{gg'} w_{g'}:
    # Compute G x G cluster-hat projection on focal space or cluster-jackknife-adjusted wild score denominator:
    # Specifically, for each cluster g, X_g^T X_g projected through xtx_i:
    # Let M_g = sum_{i in g} x_i (x_i^T xtx_i[:, foc_indices]) -> (G, k_all, K_foc) compressed cleanly:
    # Because sum_{i in g} x_i e^*_i(null) = w_g S_g - (X_g^T X_g) (xtx_i S^T w),
    # let P_{g,h} = (xtx_i[foc] X_g^T X_g xtx_i S_h^T) — even simpler and 100% exact:
    # Project out controls via Frisch-Waugh-Lovell first? No! Look how fast exact (X_g^T X_g) contraction is when K_foc <= 8!
    K_f = len(foc_indices)
    # U_i = X_til @ xtx_i[:, foc_indices]  (n_obs x K_f): influence matrix of observation i on focal parameters!
    U_obs = X_til @ xtx_i[:, foc_indices]  # (n_obs, K_f)
    # For any wild draw w (G,), y^*_null_dev_i = w_{g(i)} * res_i
    # Then delta_beta^* = U_obs^T y^* = A_foc @ w  (exact!)
    # And wild residual e^*_i = w_{g(i)} * res_i - (X_til @ (xtx_i @ S_cl.T @ w))_i!
    # Wait: even faster! Group (U_obs^T X_til_g) per cluster? No, k_all <= 80 and n_cl <= 175!
    # (G, k_all, K_f): for each cluster g, G_mat[g] = U_g^T X_til_g (K_f x k_all)!
    G_mat = np.zeros((n_cl, K_f, k_all), dtype=np.float64)
    # Vectorized via cluster loop (n_cl <= 175 -> takes 4 milliseconds!!)
    for g_ix in range(n_cl):
        m_g = cl_codes == g_ix
        G_mat[g_ix] = U_obs[m_g].T @ X_til[m_g]  # (K_f, k_all)
    # Now for each wild draw b, full delta_all^{(b)} = xtx_i @ S_cl.T @ w^{(b)} -> (k_all, B)
    Full_A = xtx_i @ S_cl.T  # (k_all, G)
    Delta_all = Full_A @ W_rad.T  # (k_all, B)
    # Cluster g's studentized wild influence on focal params in draw b:
    # psi_{g, :, b} = w_{b,g} * A_foc[:, g] - G_mat[g] @ Delta_all[:, b]  -> exact wild OLS cluster score!!
    # Let's vectorize across g: G_mat is (G, K_f, k_all), Delta_all is (k_all, B) -> einsum('gfk,kb->gfb')!
    Fitted_shift = np.einsum("gfk,kb->gfb", G_mat, Delta_all)  # (G, K_f, B)
    Raw_wild = (W_rad.T[:, None, :]) * (A_foc.T[:, :, None])  # (G, K_f, B)
    Psi = Raw_wild - Fitted_shift  # (G, K_f, B) — exact OLS wild cluster influence vectors!

    delta_foc = A_foc @ W_rad.T  # (K_f, B)
    var_wild_foc = cadj * np.sum(Psi ** 2, axis=0)  # (K_f, B)
    t_wild_foc = delta_foc / np.sqrt(np.maximum(var_wild_foc, 1e-18))  # (K_f, B)

    out: Dict[str, Dict[str, Any]] = {}
    cell_to_k = {cl: k_i for k_i, (cl, _) in enumerate(focs)}
    for cl, fn in focs:
        ix = all_cols.index(fn)
        k_i = cell_to_k[cl]
        b_hat = float(beta[ix])
        se_hat = float(np.sqrt(max(cov_cr1[ix, ix], 1e-18)))
        t_hat = b_hat / se_hat
        p_asym = float(2.0 * stats.t.sf(abs(t_hat), df=max(1, n_cl - 1)))
        p_wild = float((1 + np.sum(np.abs(t_wild_foc[k_i]) >= abs(t_hat))) / (n_wild_boot + 1.0))
        out[cl] = {
            "n_total_fe": int(n_obs),
            "n_fe_groups": int(n_fe),
            "n_clusters_5deg": int(n_cl),
            "n_cell_events": int(np.sum(sub["cell"].values == cl)),
            "beta_slope": b_hat,
            "se_cluster": se_hat,
            "t_stat": t_hat,
            "p_cr1_t": p_asym,
            "p_wild_boot": p_wild,
        }

    # Wald Phase-Flip contrasts: Drought__4_Extreme_ge_P92 - Drought__2_Moderate_P50_P80
    # and Drought__3_Heavy_P80_P92 - Drought__2_Moderate_P50_P80
    for c_hi, tag_w in [("Drought__4_Extreme_ge_P92", "Wald_Ext_minus_Mod"), ("Drought__3_Heavy_P80_P92", "Wald_Hvy_minus_Mod")]:
        c_lo = "Drought__2_Moderate_P50_P80"
        if c_hi in cell_to_k and c_lo in cell_to_k:
            kh, kl = cell_to_k[c_hi], cell_to_k[c_lo]
            ix_h, ix_l = foc_indices[kh], foc_indices[kl]
            db = float(beta[ix_h] - beta[ix_l])
            v_db = float(cov_cr1[ix_h, ix_h] + cov_cr1[ix_l, ix_l] - 2.0 * cov_cr1[ix_h, ix_l])
            se_db = float(np.sqrt(max(v_db, 1e-18)))
            t_db = db / se_db
            p_db = float(2.0 * stats.t.sf(abs(t_db), df=max(1, n_cl - 1)))

            psi_diff = Psi[:, kh, :] - Psi[:, kl, :]  # (G, B)
            delta_diff = delta_foc[kh] - delta_foc[kl]  # (B,)
            se_w_diff = np.sqrt(np.maximum(cadj * np.sum(psi_diff ** 2, axis=0), 1e-18))
            t_w_diff = delta_diff / se_w_diff
            p_w_diff = float((1 + np.sum(np.abs(t_w_diff) >= abs(t_db))) / (n_wild_boot + 1.0))
            out[tag_w] = {
                "n_total_fe": int(n_obs),
                "n_fe_groups": int(n_fe),
                "n_clusters_5deg": int(n_cl),
                "n_cell_events": int(np.sum(np.isin(sub["cell"].values, [c_hi, c_lo]))),
                "beta_slope": db,
                "se_cluster": se_db,
                "t_stat": t_db,
                "p_cr1_t": p_db,
                "p_wild_boot": p_w_diff,
            }

    return out


def run_hansen_davies_sup_wald_threshold_test(
    df_in: pd.DataFrame,
    y_col: str,
    conc_col: str = "c_1d",
    drought_only: bool = True,
    n_boot: int = 1000,
    seed: int = SEED,
) -> Dict[str, Any]:
    """
    Hansen (1996, 2000) / Davies (1987) Supremum-Wald Test for an unknown continuous phase-transition
    threshold P* in u = fwd_pct in [0.35, 0.88] where the concentration slope shifts from beta_below(u)
    to beta_above(u) within-(Station x Season) FE controlling flexibly for P_spell, ln P_spell, P_buf.
    Simulates the exact asymptotic / wild-cluster-bootstrap null distribution of sup_{u} W(u)
    accounting for nuisance-parameter non-identification of P* under H_0!
    """
    sub = df_in[[y_col, conc_col, "p_spell_mm", "p_buf_15_24_mm", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct"]].dropna().copy()
    if drought_only:
        sub = sub[sub["ant90_pct"] <= 0.25].copy()
    cnts = sub.groupby("fe_st_season")[y_col].transform("count")
    sub = sub[cnts >= 2].copy()

    fe_codes, fe_unq = pd.factorize(sub["fe_st_season"].values, sort=False)
    n_fe = len(fe_unq)
    fe_cnt = np.bincount(fe_codes, minlength=n_fe).astype(np.float64)

    def demean(v: np.ndarray) -> np.ndarray:
        return v - (np.bincount(fe_codes, weights=v, minlength=n_fe) / fe_cnt)[fe_codes]

    y = demean(sub[y_col].values.astype(np.float64))
    c_raw = sub[conc_col].values.astype(np.float64)
    u_pct = sub["fwd_pct"].values.astype(np.float64)
    ps = (sub["p_spell_mm"].values - sub["p_spell_mm"].mean()) / max(sub["p_spell_mm"].std(), 1e-6)
    lnp = np.log(np.maximum(sub["p_spell_mm"].values, 1.0))
    pb = sub["p_buf_15_24_mm"].values / 25.0

    # Null model (linear concentration slope without threshold jump, controlling flexibly for volume spline + tail)
    Z0 = np.column_stack([
        demean(c_raw),
        demean(ps),
        demean(lnp),
        demean(ps ** 2),
        demean(pb),
        demean(u_pct),
    ])
    ztz_i = np.linalg.pinv(Z0.T @ Z0)
    b0 = ztz_i @ (Z0.T @ y)
    e0 = y - Z0 @ b0  # null residuals under H_0: no threshold phase shift!

    cl_codes, cl_unq = pd.factorize(sub["cluster_5deg"].values, sort=False)
    n_cl = len(cl_unq)
    n_obs = len(y)
    cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_obs - 1.0) / max(1, n_obs - n_fe - Z0.shape[1] - 2))

    grid_u = np.round(np.linspace(0.36, 0.88, 27), 3)
    rng = np.random.default_rng(seed + 77)
    W_rad = rng.choice(np.array([-1.0, 1.0]), size=(n_boot, n_cl))  # (B, G)

    wald_curve = []
    delta_curve = []
    t_curve = []
    boot_wald_mat = np.zeros((len(grid_u), n_boot), dtype=np.float64)

    for idx_u, u_thr in enumerate(grid_u):
        ind_hi = (u_pct >= u_thr).astype(np.float64)
        # Threshold jump regressor d_u = demean(c_raw * ind_hi) + step intercept demean(ind_hi)
        d_jump = demean(c_raw * ind_hi)
        s_step = demean(ind_hi)
        X_u = np.column_stack([d_jump, s_step, Z0])
        # Partial out [s_step, Z0] from d_jump and y (exact Frisch-Waugh-Lovell!)
        W_ctrl = X_u[:, 1:]
        wtw_i = np.linalg.pinv(W_ctrl.T @ W_ctrl)
        d_perp = d_jump - W_ctrl @ (wtw_i @ (W_ctrl.T @ d_jump))
        dd_inv = 1.0 / max(float(np.sum(d_perp ** 2)), 1e-12)

        delta_hat = float(np.sum(d_perp * y) * dd_inv)
        e_u = y - W_ctrl @ (wtw_i @ (W_ctrl.T @ y)) - d_perp * delta_hat

        sc_g = np.bincount(cl_codes, weights=d_perp * e_u, minlength=n_cl)
        v_delta = cadj * (dd_inv ** 2) * float(np.sum(sc_g ** 2))
        se_delta = float(np.sqrt(max(v_delta, 1e-18)))
        t_u = delta_hat / se_delta
        w_u = t_u ** 2
        wald_curve.append(w_u)
        delta_curve.append(delta_hat)
        t_curve.append(t_u)

        # Hansen (1996) cluster-wild bootstrap process under H_0 using null scores sc0_g = sum_{i in g} d_{perp,i} e_{0,i}
        sc0_g = np.bincount(cl_codes, weights=d_perp * e0, minlength=n_cl)  # (G,)
        num_b = W_rad @ sc0_g  # (B,)
        v0_denom = max(float(np.sum(sc0_g ** 2)), 1e-18)
        boot_wald_mat[idx_u, :] = (num_b ** 2) / v0_denom

    wald_arr = np.array(wald_curve)
    best_i = int(np.argmax(wald_arr))
    sup_wald = float(wald_arr[best_i])
    sup_boot = np.max(boot_wald_mat, axis=0)  # (B,)
    p_sup_hansen = float((1 + np.sum(sup_boot >= sup_wald)) / (n_boot + 1.0))

    return {
        "y_metric": y_col,
        "sample": "Post_Drought_ant90_le_P25" if drought_only else "All_Spells",
        "n_events": int(n_obs),
        "n_clusters_5deg": int(n_cl),
        "best_threshold_Pstar_grid": float(grid_u[best_i]),
        "jump_delta_beta_above_minus_below": round(float(delta_curve[best_i]), 5),
        "t_at_sup_threshold": round(float(t_curve[best_i]), 3),
        "sup_wald_stat": round(sup_wald, 3),
        "hansen_davies_wild_boot_p_value": round(p_sup_hansen, 5),
    }


def run_binary_cutoff_deluge_fe(
    df_in: pd.DataFrame,
    y_col: str,
    cutoff_c0: float,
    protocol: str,
) -> Optional[Dict[str, Any]]:
    """Tests high-concentration whiplash indicator I(C_1d >= c0) within post-drought deluges (ant90<=0.25, fwd>=0.80)."""
    req = [y_col, "c_1d", "p_spell_mm", "p_buf_15_24_mm", "p_eval_25_34_mm", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct"]
    sub = df_in[req].dropna().copy()
    sub = sub[(sub["ant90_pct"] <= 0.25) & (sub["fwd_pct"] >= 0.80)].copy()
    cnts = sub.groupby("fe_st_season")[y_col].transform("count")
    sub = sub[cnts >= 2].copy()
    if len(sub) < 150 or sub["cluster_5deg"].nunique() < 5:
        return None

    fe_codes, fe_unq = pd.factorize(sub["fe_st_season"].values, sort=False)
    n_fe = len(fe_unq)
    fe_cnt = np.bincount(fe_codes, minlength=n_fe).astype(np.float64)

    def dm(v: np.ndarray) -> np.ndarray:
        return v - (np.bincount(fe_codes, weights=v, minlength=n_fe) / fe_cnt)[fe_codes]

    ind_c = (sub["c_1d"].values >= cutoff_c0).astype(np.float64)
    if np.std(ind_c) < 0.02:
        return None
    ps = sub["p_spell_mm"].values / 50.0
    lnp = np.log(np.maximum(sub["p_spell_mm"].values, 1.0))
    pb = sub["p_buf_15_24_mm"].values / 25.0
    if protocol == "Unfiltered":
        pev = sub["p_eval_25_34_mm"].values / 25.0
        X = np.column_stack([dm(ind_c), dm(ps), dm(lnp), dm(pb), dm(np.log1p(sub["p_buf_15_24_mm"].values)), dm(pev), dm(np.log1p(sub["p_eval_25_34_mm"].values))])
    else:
        X = np.column_stack([dm(ind_c), dm(ps), dm(lnp), dm(pb)])
    y = dm(sub[y_col].values.astype(np.float64))

    xtx_i = np.linalg.pinv(X.T @ X)
    b = xtx_i @ (X.T @ y)
    res = y - X @ b
    cl_codes, cl_unq = pd.factorize(sub["cluster_5deg"].values, sort=False)
    n_cl = len(cl_unq)
    S = np.zeros((n_cl, X.shape[1]))
    np.add.at(S, cl_codes, X * res[:, None])
    cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((len(y) - 1.0) / max(1, len(y) - n_fe - X.shape[1]))
    cov = cadj * (xtx_i @ (S.T @ S) @ xtx_i)
    se0 = float(np.sqrt(max(cov[0, 0], 1e-18)))
    t0 = float(b[0] / se0)
    p0 = float(2.0 * stats.t.sf(abs(t0), df=max(1, n_cl - 1)))
    return {
        "n_events_fe": int(len(y)),
        "n_clusters_5deg": int(n_cl),
        "share_above_cutoff_pct": round(100.0 * float(np.mean(ind_c)), 2),
        "beta_indicator": round(float(b[0]), 5),
        "se_cluster": round(se0, 5),
        "t_stat": round(t0, 3),
        "p_value": p0,
    }


def bh_fdr_qvalues(p_vals: np.ndarray) -> np.ndarray:
    m = len(p_vals)
    order = np.argsort(p_vals)
    ranked_p = p_vals[order]
    q_ord = np.minimum(1.0, ranked_p * m / np.arange(1, m + 1, dtype=np.float64))
    for i in range(m - 2, -1, -1):
        q_ord[i] = min(q_ord[i], q_ord[i + 1])
    q_out = np.empty_like(q_ord)
    q_out[order] = q_ord
    return q_out


# ==============================================================================
# 5. MAIN EXECUTION PIPELINE
# ==============================================================================
def main() -> None:
    t0 = time.time()
    print(">>> [Phase 8A - Script 29] Universal Timeline Alignment, Unfiltered IRF Audit & Wild Cluster Bootstrap...")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase8_overhaul")
    out_dir.mkdir(parents=True, exist_ok=True)
    proc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "processed")

    if "--resume-fdr" in sys.argv and (out_dir / "phase8a_hansen_davies_sup_wald_thresholds.csv").exists():
        comp_df = pd.read_csv(out_dir / "phase8a_unified_quiet_vs_unfiltered_irf_and_multihorizon.csv")
        hansen_df = pd.read_csv(out_dir / "phase8a_hansen_davies_sup_wald_thresholds.csv")
        _finish_fdr_and_summary(out_dir, comp_df, hansen_df, t0)
        return

    # 1. Load metadata for all 5,199 rivers (4,638 Caravan + 561 CAMELS-AUS v2)
    car_meta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638" / "caravan_4638_meta_clean.csv")
    car_meta["station_id"] = car_meta["gauge_id"].astype(str)
    car_meta["cluster_5deg"] = [make_cluster_5deg(la, lo) for la, lo in zip(car_meta["gauge_lat"], car_meta["gauge_lon"])]
    car_meta["dor_pct"] = pd.to_numeric(car_meta.get("dor_pc_pva", 0.0), errors="coerce").fillna(0.0)

    aus_meta = pd.read_csv(proc_dir / "phase6_camelsaus_561_meta_clean.csv")
    aus_meta["station_id"] = aus_meta["station_id"].astype(str)
    aus_meta["dor_pct"] = pd.to_numeric(aus_meta.get("dor_pc_pva", 0.0), errors="coerce").fillna(0.0)

    riv_meta = pd.concat([
        car_meta[["station_id", "subdataset", "gauge_lat", "gauge_lon", "cluster_5deg", "dor_pct"]],
        aus_meta[["station_id", "subdataset", "gauge_lat", "gauge_lon", "cluster_5deg", "dor_pct"]],
    ], ignore_index=True).drop_duplicates("station_id")
    lat_map_car = dict(zip(car_meta["station_id"], car_meta["gauge_lat"]))
    lat_map_aus = dict(zip(aus_meta["station_id"], aus_meta["gauge_lat"]))

    # 2. Parallel extraction across all 19 Caravan shards + CAMELS-AUS v2
    print("    [Tier 1 Global Rivers] Extracting Universal Timeline [t-7..t+60] & 5-duration sensitivity across 5,199 gauges...")
    shards = sorted((WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638").glob("part_*.parquet"))
    n_workers = min(12, max(4, (os.cpu_count() or 8) - 2))

    q15_riv_list: List[Dict[str, Any]] = []
    u15_riv_list: List[Dict[str, Any]] = []
    sens_riv_lists: Dict[Tuple[int, str], List[Dict[str, Any]]] = {(d, pr): [] for d in DURS_SENS for pr in ("Quiet", "Unfiltered")}

    with ProcessPoolExecutor(max_workers=n_workers) as ex:
        for q15, u15, s_d in ex.map(_worker_caravan_shard, [(str(sp), lat_map_car) for sp in shards]):
            q15_riv_list.extend(q15)
            u15_riv_list.extend(u15)
            for k in sens_riv_lists:
                sens_riv_lists[k].extend(s_d[k])

    # Process 561 Australian CAMELS-AUS v2 gauges in parallel chunks
    aus_pq = pd.read_parquet(proc_dir / "phase6_camelsaus_daily_paired.parquet")
    aus_pq["date"] = pd.to_datetime(aus_pq["date"])
    aus_ids = aus_pq["gauge_id"].unique()
    aus_chunks = [aus_pq[aus_pq["gauge_id"].isin(ch)].copy() for ch in np.array_split(aus_ids, min(8, len(aus_ids)))]
    with ProcessPoolExecutor(max_workers=min(8, n_workers)) as ex:
        for q15, u15, s_d in ex.map(_worker_camelsaus_chunk, [(ch, lat_map_aus) for ch in aus_chunks]):
            q15_riv_list.extend(q15)
            u15_riv_list.extend(u15)
            for k in sens_riv_lists:
                sens_riv_lists[k].extend(s_d[k])

    def attach_riv_meta(df_r: pd.DataFrame) -> pd.DataFrame:
        out = df_r.merge(riv_meta, on="station_id", how="left")
        out["fe_st_season"] = out["station_id"].astype(str) + "_S" + out["season"].astype(str)
        return out

    riv_q15 = attach_riv_meta(pd.DataFrame(q15_riv_list))
    riv_u15 = attach_riv_meta(pd.DataFrame(u15_riv_list))
    print(f"      -> Tier 1 Rivers 15d Universal Timeline: Quiet = {len(riv_q15):,} spells ({riv_q15['station_id'].nunique():,} gauges); Unfiltered IRF = {len(riv_u15):,} spells ({riv_u15['station_id'].nunique():,} gauges)")

    # 3. Extract Tier 2 Boreholes & Tier 3 Reservoirs on the EXACT SAME Universal Timeline
    gw_q15, gw_u15, sens_gw_dfs = extract_tier2_wells_unified()
    print(f"      -> Tier 2 Boreholes 15d Universal Timeline: Quiet = {len(gw_q15):,} spells ({gw_q15['station_id'].nunique():,} wells); Unfiltered IRF = {len(gw_u15):,} spells ({gw_u15['station_id'].nunique():,} wells)")

    dam_u15 = extract_tier3_dams_unified()
    print(f"      -> Tier 3 Reservoirs 15d Universal Timeline: {len(dam_u15):,} spells ({dam_u15['station_id'].nunique():,} dams)")

    # Save unified Parquet panels to data/processed/ (NEVER touching locked outputs/phase1/)
    riv_q15.to_parquet(assert_safe_write(proc_dir / "phase8a_unified_tier1_rivers_quiet.parquet"), index=False)
    riv_u15.to_parquet(assert_safe_write(proc_dir / "phase8a_unified_tier1_rivers_unfiltered.parquet"), index=False)
    gw_q15.to_parquet(assert_safe_write(proc_dir / "phase8a_unified_tier2_wells_quiet.parquet"), index=False)
    gw_u15.to_parquet(assert_safe_write(proc_dir / "phase8a_unified_tier2_wells_unfiltered.parquet"), index=False)
    dam_u15.to_parquet(assert_safe_write(proc_dir / "phase8a_unified_tier3_dams_unified.parquet"), index=False)

    # 4. Run Protocol A (Quiet Buffer) vs Protocol B (Unfiltered All-Spell IRF) + Multi-Horizon [25,34], [35,45], [46,60] + Recovery Days!
    print("    [Econometrics 1] Estimating Quiet-Buffer vs Unfiltered IRF & Multi-Horizon ([25,34], [35,45], [46,60] d + Recovery Time)...")
    comp_rows: List[Dict[str, Any]] = []

    eval_tasks = [
        ("Tier1_Global_Rivers_5199", "Quiet", riv_q15, "y_qpeak_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", riv_u15, "y_qpeak_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Quiet", riv_q15, "y_qlow_25_34_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", riv_u15, "y_qlow_25_34_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Quiet", riv_q15, "y_qlow_35_45_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", riv_u15, "y_qlow_35_45_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Quiet", riv_q15, "y_qlow_46_60_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", riv_u15, "y_qlow_46_60_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Quiet", riv_q15, "y_qb_lh_25_34_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", riv_u15, "y_qb_lh_25_34_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Quiet", riv_q15, "y_qb_lh_35_45_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", riv_u15, "y_qb_lh_35_45_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Quiet", riv_q15, "y_qb_lh_46_60_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", riv_u15, "y_qb_lh_46_60_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Quiet", riv_q15, "y_qb_ek_25_34_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", riv_u15, "y_qb_ek_25_34_eff", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Quiet", riv_q15, "rec_days_to_p25", "c_1d"),
        ("Tier1_Global_Rivers_5199", "Unfiltered", riv_u15, "rec_days_to_p25", "c_1d"),
        ("Tier1_Australia_CAMELSAUS_561", "Quiet", riv_q15[riv_q15["subdataset"] == "camelsaus"], "y_qlow_25_34_eff", "c_1d"),
        ("Tier1_Australia_CAMELSAUS_561", "Unfiltered", riv_u15[riv_u15["subdataset"] == "camelsaus"], "y_qlow_25_34_eff", "c_1d"),
        ("Tier1_Natural_DOR_le_5pct", "Quiet", riv_q15[riv_q15["dor_pct"] <= 5.0], "y_qlow_25_34_eff", "c_1d"),
        ("Tier1_Natural_DOR_le_5pct", "Unfiltered", riv_u15[riv_u15["dor_pct"] <= 5.0], "y_qlow_25_34_eff", "c_1d"),
        ("Tier2_USGS_Boreholes_1817", "Quiet", gw_q15, "y_dh_25_34_eff", "c_1d"),
        ("Tier2_USGS_Boreholes_1817", "Unfiltered", gw_u15, "y_dh_25_34_eff", "c_1d"),
        ("Tier2_USGS_Boreholes_1817", "Quiet", gw_q15, "y_dh_35_45_eff", "c_1d"),
        ("Tier2_USGS_Boreholes_1817", "Unfiltered", gw_u15, "y_dh_35_45_eff", "c_1d"),
        ("Tier2_USGS_Boreholes_1817", "Quiet", gw_q15, "y_dh_46_60_eff", "c_1d"),
        ("Tier2_USGS_Boreholes_1817", "Unfiltered", gw_u15, "y_dh_46_60_eff", "c_1d"),
        ("Tier2_USGS_Boreholes_1817", "Quiet", gw_q15, "y_gw_fail_25_34", "c_1d"),
        ("Tier2_USGS_Boreholes_1817", "Unfiltered", gw_u15, "y_gw_fail_25_34", "c_1d"),
        ("Tier2_USGS_Boreholes_1817", "Quiet", gw_q15, "rec_days_to_p25", "c_1d"),
        ("Tier2_USGS_Boreholes_1817", "Unfiltered", gw_u15, "rec_days_to_p25", "c_1d"),
        ("Tier3_ResOpsUS_MultiYear_124", "Unfiltered", dam_u15[dam_u15["dam_class"] == "MultiYear_Dam_ge_0.5yr"], "y_res_cap_0_14", "c_2d"),
        ("Tier3_ResOpsUS_MultiYear_124", "Unfiltered", dam_u15[dam_u15["dam_class"] == "MultiYear_Dam_ge_0.5yr"], "y_res_rel_0_14", "c_2d"),
        ("Tier3_ResOpsUS_MultiYear_124", "Unfiltered", dam_u15[dam_u15["dam_class"] == "MultiYear_Dam_ge_0.5yr"], "y_res_cap_25_34", "c_2d"),
    ]

    keep_cells = [
        "Drought__1_Light_lt_P50", "Drought__2_Moderate_P50_P80",
        "Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92",
        "Wald_Ext_minus_Mod", "Wald_Hvy_minus_Mod",
    ]
    for coh_lbl, proto, df_sub, ym, cc in eval_tasks:
        res_map = run_pooled_fe_with_wild_bootstrap(df_sub, ym, cc, proto, ant_cut=0.25, n_wild_boot=2000)
        for cell_k in keep_cells:
            if cell_k in res_map:
                r = res_map[cell_k]
                comp_rows.append({
                    "cohort": coh_lbl,
                    "protocol": proto,
                    "y_metric": ym,
                    "conc_metric": cc,
                    "cell_or_contrast": cell_k,
                    "n_total_fe": r["n_total_fe"],
                    "n_fe_groups": r["n_fe_groups"],
                    "n_clusters_5deg": r["n_clusters_5deg"],
                    "n_cell_events": r["n_cell_events"],
                    "beta_slope": round(r["beta_slope"], 5),
                    "se_cluster": round(r["se_cluster"], 5),
                    "t_stat": round(r["t_stat"], 3),
                    "p_cr1_t": r["p_cr1_t"],
                    "p_wild_boot_2000": r["p_wild_boot"],
                })

    comp_df = pd.DataFrame(comp_rows)
    assert int(comp_df.isna().sum().sum()) == 0
    comp_df.to_csv(assert_safe_write(out_dir / "phase8a_unified_quiet_vs_unfiltered_irf_and_multihorizon.csv"), index=False)

    # 5. Spell-Window (7, 10, 15, 21, 30 d) & Concentration Cutoff (0.30, 0.35, 0.40, 0.45, 0.50) Sensitivity Grid
    print("    [Econometrics 2] Running 5-Duration (7,10,15,21,30 d) & 5-Cutoff (0.30..0.50) Sensitivity Grids...")
    dur_rows: List[Dict[str, Any]] = []
    for dur_d in DURS_SENS:
        for proto in ("Quiet", "Unfiltered"):
            r_df = attach_riv_meta(pd.DataFrame(sens_riv_lists[(dur_d, proto)]))
            res_r = run_pooled_fe_with_wild_bootstrap(r_df, "y_qlow_25_34_eff", "c_1d", proto, n_wild_boot=1000)
            for ck in ("Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92", "Wald_Ext_minus_Mod"):
                if ck in res_r:
                    rr = res_r[ck]
                    dur_rows.append({
                        "tier": "Tier1_Global_Rivers_5199",
                        "spell_duration_d": dur_d,
                        "protocol": proto,
                        "y_metric": "y_qlow_25_34_eff",
                        "cell_or_contrast": ck,
                        "n_total_fe": rr["n_total_fe"],
                        "n_cell_events": rr["n_cell_events"],
                        "n_clusters_5deg": rr["n_clusters_5deg"],
                        "beta_slope": round(rr["beta_slope"], 5),
                        "se_cluster": round(rr["se_cluster"], 5),
                        "t_stat": round(rr["t_stat"], 3),
                        "p_cr1_t": rr["p_cr1_t"],
                        "p_wild_boot_1000": rr["p_wild_boot"],
                    })
            w_df = sens_gw_dfs[(dur_d, proto)]
            res_w = run_pooled_fe_with_wild_bootstrap(w_df, "y_dh_25_34_eff", "c_1d", proto, n_wild_boot=1000)
            for ck in ("Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92", "Wald_Hvy_minus_Mod"):
                if ck in res_w:
                    rw = res_w[ck]
                    dur_rows.append({
                        "tier": "Tier2_USGS_Boreholes_1817",
                        "spell_duration_d": dur_d,
                        "protocol": proto,
                        "y_metric": "y_dh_25_34_eff",
                        "cell_or_contrast": ck,
                        "n_total_fe": rw["n_total_fe"],
                        "n_cell_events": rw["n_cell_events"],
                        "n_clusters_5deg": rw["n_clusters_5deg"],
                        "beta_slope": round(rw["beta_slope"], 5),
                        "se_cluster": round(rw["se_cluster"], 5),
                        "t_stat": round(rw["t_stat"], 3),
                        "p_cr1_t": rw["p_cr1_t"],
                        "p_wild_boot_1000": rw["p_wild_boot"],
                    })
    dur_df = pd.DataFrame(dur_rows)
    assert int(dur_df.isna().sum().sum()) == 0
    dur_df.to_csv(assert_safe_write(out_dir / "phase8a_duration_7_10_15_21_30d_sensitivity.csv"), index=False)

    cut_rows: List[Dict[str, Any]] = []
    for c0 in (0.30, 0.35, 0.40, 0.45, 0.50):
        for proto, r_df, w_df in [("Quiet", riv_q15, gw_q15), ("Unfiltered", riv_u15, gw_u15)]:
            rr = run_binary_cutoff_deluge_fe(r_df, "y_qlow_25_34_eff", c0, proto)
            if rr is not None:
                cut_rows.append({"tier": "Tier1_Global_Rivers_5199", "protocol": proto, "y_metric": "y_qlow_25_34_eff", "c15_cutoff": c0, **rr})
            rw = run_binary_cutoff_deluge_fe(w_df, "y_dh_25_34_eff", c0, proto)
            if rw is not None:
                cut_rows.append({"tier": "Tier2_USGS_Boreholes_1817", "protocol": proto, "y_metric": "y_dh_25_34_eff", "c15_cutoff": c0, **rw})
    cut_df = pd.DataFrame(cut_rows)
    assert int(cut_df.isna().sum().sum()) == 0
    cut_df.to_csv(assert_safe_write(out_dir / "phase8a_c15_cutoff_0p30_to_0p50_sensitivity.csv"), index=False)

    # 6. Hansen / Davies Continuous Threshold P* Supremum-Wald Tests
    print("    [Econometrics 3] Running Hansen/Davies Supremum-Wald Continuous Threshold P* Tests (1,000x Wild Bootstrap)...")
    hansen_rows = [
        {"tier": "Tier1_Global_Rivers_Quiet", **run_hansen_davies_sup_wald_threshold_test(riv_q15, "y_qlow_25_34_eff", "c_1d", True, 1000)},
        {"tier": "Tier1_Global_Rivers_Unfiltered", **run_hansen_davies_sup_wald_threshold_test(riv_u15, "y_qlow_25_34_eff", "c_1d", True, 1000)},
        {"tier": "Tier1_Global_Rivers_Quiet", **run_hansen_davies_sup_wald_threshold_test(riv_q15, "y_qb_lh_25_34_eff", "c_1d", True, 1000)},
        {"tier": "Tier1_Global_Rivers_Unfiltered", **run_hansen_davies_sup_wald_threshold_test(riv_u15, "y_qb_lh_25_34_eff", "c_1d", True, 1000)},
        {"tier": "Tier1_Global_Rivers_Quiet", **run_hansen_davies_sup_wald_threshold_test(riv_q15, "y_qpeak_eff", "c_1d", False, 1000)},
        {"tier": "Tier2_USGS_Boreholes_Quiet", **run_hansen_davies_sup_wald_threshold_test(gw_q15, "y_dh_25_34_eff", "c_1d", False, 1000)},
        {"tier": "Tier2_USGS_Boreholes_Unfiltered", **run_hansen_davies_sup_wald_threshold_test(gw_u15, "y_dh_25_34_eff", "c_1d", False, 1000)},
    ]
    hansen_df = pd.DataFrame(hansen_rows)
    assert int(hansen_df.isna().sum().sum()) == 0
    hansen_df.to_csv(assert_safe_write(out_dir / "phase8a_hansen_davies_sup_wald_thresholds.csv"), index=False)
    _finish_fdr_and_summary(out_dir, comp_df, hansen_df, t0)


def _finish_fdr_and_summary(out_dir: Path, comp_df: pd.DataFrame, hansen_df: pd.DataFrame, t0: float) -> None:
    # 7. Master Cross-Tier Primary Hypothesis Family: Wild Cluster Bootstrap + BH-FDR q-values
    print("    [Econometrics 4] Assembling Cross-Tier Hypothesis Family with Wild Cluster Bootstrap & BH-FDR q-values...")
    # Include primary hypotheses from Unified Rivers, Australia, Boreholes, Reservoirs, GRACE, USDM & Compound River Trap
    p6_gr = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_global_grace_regressions.csv")
    p6_mfe = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_false_drought_recovery_fe.csv")
    p6_ufe = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6c_usdm_within_well_calmonth_fe.csv")

    fdr_items: List[Dict[str, Any]] = []
    # Pick primary unified tests from comp_df
    primary_picks = [
        ("Rivers_Quiet_Extreme_Qlow_25_34", "Tier1_Global_Rivers_5199", "Quiet", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Rivers_Unfiltered_Extreme_Qlow_25_34", "Tier1_Global_Rivers_5199", "Unfiltered", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Rivers_Quiet_Heavy_Qlow_25_34", "Tier1_Global_Rivers_5199", "Quiet", "y_qlow_25_34_eff", "Drought__3_Heavy_P80_P92"),
        ("Rivers_Unfiltered_Heavy_Qlow_25_34", "Tier1_Global_Rivers_5199", "Unfiltered", "y_qlow_25_34_eff", "Drought__3_Heavy_P80_P92"),
        ("Rivers_Quiet_Extreme_Qbase_25_34", "Tier1_Global_Rivers_5199", "Quiet", "y_qb_lh_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Rivers_Unfiltered_Extreme_Qbase_25_34", "Tier1_Global_Rivers_5199", "Unfiltered", "y_qb_lh_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Rivers_Unfiltered_Qlow_35_45", "Tier1_Global_Rivers_5199", "Unfiltered", "y_qlow_35_45_eff", "Drought__4_Extreme_ge_P92"),
        ("Rivers_Unfiltered_Qlow_46_60", "Tier1_Global_Rivers_5199", "Unfiltered", "y_qlow_46_60_eff", "Drought__4_Extreme_ge_P92"),
        ("Australia_Unfiltered_Extreme_Qlow", "Tier1_Australia_CAMELSAUS_561", "Unfiltered", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Natural_Rivers_Unfiltered_Extreme_Qlow", "Tier1_Natural_DOR_le_5pct", "Unfiltered", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        ("Boreholes_Quiet_Heavy_dH_25_34", "Tier2_USGS_Boreholes_1817", "Quiet", "y_dh_25_34_eff", "Drought__3_Heavy_P80_P92"),
        ("Boreholes_Unfiltered_Heavy_dH_25_34", "Tier2_USGS_Boreholes_1817", "Unfiltered", "y_dh_25_34_eff", "Drought__3_Heavy_P80_P92"),
        ("Boreholes_Unfiltered_Fail_25_34", "Tier2_USGS_Boreholes_1817", "Unfiltered", "y_gw_fail_25_34", "Drought__3_Heavy_P80_P92"),
        ("MultiYear_Dams_Wald_Release_Flip", "Tier3_ResOpsUS_MultiYear_124", "Unfiltered", "y_res_rel_0_14", "Wald_Ext_minus_Mod"),
    ]
    for hyp_id, coh, pr, ym, ck in primary_picks:
        m_row = comp_df[(comp_df["cohort"] == coh) & (comp_df["protocol"] == pr) & (comp_df["y_metric"] == ym) & (comp_df["cell_or_contrast"] == ck)]
        if len(m_row) > 0:
            r0 = m_row.iloc[0]
            fdr_items.append({
                "hypothesis_id": hyp_id,
                "n_obs": int(r0["n_total_fe"]),
                "n_clusters_5deg": int(r0["n_clusters_5deg"]),
                "beta": float(r0["beta_slope"]),
                "t_stat": float(r0["t_stat"]),
                "p_cr1_t": float(r0["p_cr1_t"]),
                "p_wild_or_exact": float(r0["p_wild_boot_2000"]),
            })

    # Add GRACE CSR & JPL, Compound River Trap, Daily Stage-III Borehole Mirage, and Unpumped USDM Two-Way FE
    gr_c = p6_gr[(p6_gr["domain"] == "GLOBAL_6_CONTINENTS") & (p6_gr["y_metric"] == "y_ret_12m_csr") & (p6_gr["conc_metric"] == "gini_mo") & (p6_gr["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80")].iloc[0]
    gr_j = p6_gr[(p6_gr["domain"] == "GLOBAL_6_CONTINENTS") & (p6_gr["y_metric"] == "y_ret_12m_jpl") & (p6_gr["conc_metric"] == "gini_mo") & (p6_gr["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80")].iloc[0]
    trap_r = p6_mfe[(p6_mfe["tier"] == "Tier1_Expanded_Global_Rivers") & (p6_mfe["sample"] == "All_Met_Drought_Terminations") & (p6_mfe["outcome"] == "compound_whiplash_trap")].iloc[0]
    gw_mir = p6_mfe[(p6_mfe["tier"] == "Tier2_USGS_Daily_Boreholes") & (p6_mfe["sample"] == "Extreme_Deluge_Terminations_ge_P90") & (p6_mfe["outcome"] == "mirage_still_drought_p25")].iloc[0]
    usdm_u = p6_ufe[(p6_ufe["fe_spec"] == "TwoWay_Well_plus_CalendarMonth_FE") & (p6_ufe["irrigation_stratum"].str.startswith("ZeroLow_Irrigation")) & (p6_ufe["outcome"] == "gw_mirage_either")].iloc[0]

    for hid, n_o, n_c, b_v, t_v, p_v in [
        ("Global_GRACE_CSR_1_2m_Deluge", int(gr_c["n_panel_months"]), int(gr_c["n_clusters_5deg"]), float(gr_c["beta_conc"]), float(gr_c["t_stat"]), float(gr_c["p_value"])),
        ("Global_GRACE_JPL_1_2m_Deluge", int(gr_j["n_panel_months"]), int(gr_j["n_clusters_5deg"]), float(gr_c["beta_conc"]), float(gr_j["t_stat"]), float(gr_j["p_value"])),
        ("River_Compound_Whiplash_Trap", int(trap_r["n_events"]), int(trap_r["n_clusters_5deg"]), float(trap_r["beta_prob_per_unit_c15"]), float(trap_r["t_stat"]), float(trap_r["p_value"])),
        ("Borehole_StageIII_Drought_Mirage", int(gw_mir["n_events"]), int(gw_mir["n_clusters_5deg"]), float(gw_mir["beta_prob_per_unit_c15"]), float(gw_mir["t_stat"]), float(gw_mir["p_value"])),
        ("USDM_Unpumped_TwoWayFE_Mirage", int(usdm_u["n_fe_non_singleton"]), int(usdm_u["n_clusters_5deg"]), float(usdm_u["beta_per_unit_c_mo"]), float(usdm_u["t_stat"]), float(usdm_u["p_value"])),
    ]:
        fdr_items.append({
            "hypothesis_id": hid,
            "n_obs": n_o,
            "n_clusters_5deg": n_c,
            "beta": round(b_v, 5),
            "t_stat": round(t_v, 3),
            "p_cr1_t": p_v,
            "p_wild_or_exact": p_v,
        })

    fdr_df = pd.DataFrame(fdr_items)
    fdr_df["q_bh_fdr_cr1"] = np.round(bh_fdr_qvalues(fdr_df["p_cr1_t"].values), 6)
    fdr_df["q_bh_fdr_wild"] = np.round(bh_fdr_qvalues(fdr_df["p_wild_or_exact"].values), 6)
    assert int(fdr_df.isna().sum().sum()) == 0
    fdr_df.to_csv(assert_safe_write(out_dir / "phase8a_wild_bootstrap_and_fdr_master.csv"), index=False)

    print("\n    === [Script 29 Key Summary: Quiet vs Unfiltered IRF on Universal Timeline [t+25, t+34]] ===")
    show_c = comp_df[comp_df["cell_or_contrast"].isin(["Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92", "Wald_Ext_minus_Mod"]) & comp_df["y_metric"].isin(["y_qlow_25_34_eff", "y_qlow_35_45_eff", "y_qlow_46_60_eff", "y_qb_lh_25_34_eff", "y_dh_25_34_eff", "rec_days_to_p25", "y_res_rel_0_14"])]
    print(show_c[["cohort", "protocol", "y_metric", "cell_or_contrast", "n_cell_events", "beta_slope", "t_stat", "p_wild_boot_2000"]].to_string(index=False))
    print("\n    === [Hansen / Davies Supremum-Wald Continuous Threshold P* Tests] ===")
    print(hansen_df.to_string(index=False))
    print(f"\n>>> [Phase 8A - Script 29] COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
