#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 0.4: Unified Fixed-30-Day Iso-Volume Whiplash Concentration Probe across Tiers 1, 2 & 3
Eliminates variable storm-duration integration bias, max() noise bias, and 1/P denominator bias.

Core Contrast (Strictly Non-Overlapping 30-Day Windows, |t1 - t2| >= 35 days):
  Within the SAME station, SAME season (|dDOY| <= 45d), SAME antecedent regime (Drought vs Normal),
  and EQUAL 30-day total water input (|dP30| / P30 <= 12%):
    - Treated (Whiplash-Concentrated 30d Window): C30 = X_max1d / X_30d >= high threshold
    - Control (Distributed 30d Window)          : C30 = X_max1d / X_30d <= low threshold
"""

from __future__ import annotations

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


def match_nonoverlapping_30d_windows(
    wdf: pd.DataFrame,
    c_high: float,
    c_low: float,
    p_tol: float = 0.12,
    doy_tol: int = 45,
) -> pd.DataFrame:
    """1:1 non-overlapping matching of high-concentration vs distributed 30d iso-volume windows."""
    if wdf.empty:
        return pd.DataFrame()

    whip = wdf[wdf["c30"] >= c_high].sort_values("c30", ascending=False)
    dist = wdf[wdf["c30"] <= c_low]
    if whip.empty or dist.empty:
        return pd.DataFrame()

    used_t_whip: List[int] = []
    used_idx_dist: set = set()
    used_t_dist: List[int] = []
    pairs: List[Dict[str, Any]] = []
    m_cols = [c for c in wdf.columns if c.startswith("w_")]

    for _, wr in whip.iterrows():
        tw = int(wr["t_idx"])
        if any(abs(tw - prev_t) < 35 for prev_t in used_t_whip):
            continue

        cands = dist[~dist.index.isin(used_idx_dist)]
        if cands.empty:
            continue

        t_arr = cands["t_idx"].values
        non_ov = np.abs(t_arr - tw) >= 35
        for prev_td in used_t_dist:
            non_ov &= (np.abs(t_arr - prev_td) >= 35)

        doy_d = np.minimum(np.abs(cands["doy"].values - wr["doy"]), 366 - np.abs(cands["doy"].values - wr["doy"]))
        rel_p = np.abs(cands["p30"].values - wr["p30"]) / max(wr["p30"], 1e-6)
        ok = non_ov & (doy_d <= doy_tol) & (rel_p <= p_tol)
        if not np.any(ok):
            continue

        score = np.where(ok, rel_p + 0.002 * doy_d, 1e9)
        bi = cands.index[int(np.argmin(score))]
        dr = cands.loc[bi]

        used_t_whip.append(tw)
        used_idx_dist.add(bi)
        used_t_dist.append(int(dr["t_idx"]))

        rec: Dict[str, Any] = {
            "station_id": wr["station_id"],
            "d_w_p30": float(wr["p30"]),
            "n_w_p30": float(dr["p30"]),
            "diff_w_p30": float(wr["p30"] - dr["p30"]),
        }
        for mc in m_cols:
            rec[f"d_{mc}"] = float(wr[mc])
            rec[f"n_{mc}"] = float(dr[mc])
            rec[f"diff_{mc}"] = float(wr[mc] - dr[mc])
        pairs.append(rec)

    return pd.DataFrame(pairs)


# ==============================================================================
# TIER 1: CARAVAN RIVERS 30-DAY ISO-VOLUME WINDOW WORKER
# ==============================================================================
def probe_caravan_30d_batch(task: Tuple[str, List[str]]) -> Tuple[List[pd.DataFrame], List[pd.DataFrame]]:
    shard_p, gids = task
    df_all = pd.read_parquet(shard_p, filters=[("gauge_id", "in", gids)])
    drought_pairs, normal_pairs = [], []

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
        vr = np.isfinite(q_interp)
        pad = np.concatenate([[False], vr, [False]])
        for s_seg, e_seg in zip(np.where(pad[1:] & ~pad[:-1])[0], np.where(~pad[1:] & pad[:-1])[0]):
            if e_seg - s_seg >= 365:
                qq_lh[s_seg:e_seg], qb_lh[s_seg:e_seg] = lyne_hollick_3pass(q_interp[s_seg:e_seg], 0.925)

        doys = gdf.index.dayofyear.values
        ant90_pct = compute_seasonal_ant90_pct(doys, p_clean)

        w_drought, w_normal = [], []
        # Scan candidate 30-day windows every 10 days; matching strictly enforces >=35d separation
        for t in range(95, len(p_clean) - 42, 10):
            ap = ant90_pct[t]
            if not np.isfinite(ap):
                continue
            is_dr = ap <= 0.25
            is_nm = 0.40 <= ap <= 0.75
            if not (is_dr or is_nm):
                continue
            if not np.all(valid_q[t - 7 : t + 40]):
                continue
            t_win = t2m[t - 5 : t + 32]
            if np.any(np.isfinite(t_win)) and np.nanmean(t_win) <= 1.5:
                continue

            p_win = p_clean[t : t + 30]
            p30 = float(np.sum(p_win))
            if p30 < 35.0:
                continue
            # Avoid windows where days [t+30..t+37] have a brand-new deluge (>15 mm) contaminating post-window baseflow
            if float(np.sum(p_clean[t + 30 : t + 38])) > 15.0:
                continue

            c30_1d = float(np.max(p_win)) / p30
            # Peak 1d flood flow, 30d quickflow fraction, post-window baseflow gain & filter-free low-flow gain
            w_qpeak = float(np.max(q[t : t + 32])) / p30
            w_qfe = float(np.sum(qq_lh[t : t + 32])) / p30

            qb_pre = float(np.mean(qb_lh[t - 7 : t]))
            qb_post = float(np.mean(qb_lh[t + 28 : t + 38]))
            w_qb_gain = (qb_post - qb_pre) * 30.0 / p30

            # Filter-free sustained low-flow gain (median of post-window dry week minus pre-window week)
            q_low_pre = float(np.median(q[t - 7 : t]))
            q_low_post = float(np.median(q[t + 30 : t + 38]))
            w_qlow_gain = (q_low_post - q_low_pre) * 30.0 / p30
            w_qlow_fail = 1.0 if (q_low_post <= q_low_pre) else 0.0

            rec = {
                "station_id": str(gid), "t_idx": t, "doy": int(doys[t]), "p30": p30, "c30": c30_1d,
                "w_qpeak": w_qpeak, "w_qfe": w_qfe, "w_qb_gain": w_qb_gain,
                "w_qlow_gain": w_qlow_gain, "w_qlow_fail": w_qlow_fail,
            }
            if is_dr:
                w_drought.append(rec)
            else:
                w_normal.append(rec)

        if len(w_drought) >= 5:
            mp_d = match_nonoverlapping_30d_windows(pd.DataFrame(w_drought), c_high=0.38, c_low=0.24)
            if not mp_d.empty:
                drought_pairs.append(mp_d)
        if len(w_normal) >= 5:
            mp_n = match_nonoverlapping_30d_windows(pd.DataFrame(w_normal), c_high=0.38, c_low=0.24)
            if not mp_n.empty:
                normal_pairs.append(mp_n)

    return drought_pairs, normal_pairs


# ==============================================================================
# TIER 2: USGS BOREHOLES 30-DAY ISO-VOLUME WINDOW WORKER
# ==============================================================================
def probe_usgs_30d(gw_pq: Path, cpc_pq: Path, meta_df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    gw_df = pd.read_parquet(gw_pq)
    pr_df = pd.read_parquet(cpc_pq)
    lat_cands = [c for c in meta_df.columns if c.lower() in ("lat", "dec_lat_va", "latitude") or c.lower().endswith("_lat")]
    lat_map = dict(zip(meta_df["well_id"].astype(str), pd.to_numeric(meta_df[lat_cands[0]], errors="coerce"))) if lat_cands else {}

    merged = gw_df.merge(pr_df, on=["well_id", "date"], how="inner")
    d_list, n_list = [], []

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

        w_dr, w_nm = [], []
        for t in range(95, len(p_clean) - 38, 10):
            ap = ant90_pct[t]
            if not np.isfinite(ap):
                continue
            is_dr = ap <= 0.25
            is_nm = 0.40 <= ap <= 0.75
            if not (is_dr or is_nm):
                continue
            if w_lat >= 38.0 and months[t] in (12, 1, 2):
                continue
            if not np.all(valid_h[t - 7 : t + 36]):
                continue

            p_win = p_clean[t : t + 30]
            p30 = float(np.sum(p_win))
            if p30 < 35.0:
                continue

            c30 = float(np.max(p_win)) / p30
            h_pre = float(np.mean(h[t - 6 : t]))
            h_post = float(np.mean(h[t + 28 : t + 36]))
            dh_signed = (h_post - h_pre) * 1000.0 / p30

            # Pre-window 7d linear trend counterfactual (unclamped!)
            slope = float(np.polyfit(np.arange(-7, 0, dtype=np.float64), h[t - 7 : t], 1)[0])
            h_cf = h[t - 1] + slope * 32.5
            dh_detrend = (h_post - h_cf) * 1000.0 / p30
            fail_flag = 1.0 if (h_post <= h_pre) else 0.0

            rec = {
                "station_id": str(wid), "t_idx": t, "doy": int(doys[t]), "p30": p30, "c30": c30,
                "w_dh_signed": dh_signed, "w_dh_detrend": dh_detrend, "w_recharge_fail": fail_flag,
            }
            if is_dr:
                w_dr.append(rec)
            else:
                w_nm.append(rec)

        if len(w_dr) >= 4:
            mp = match_nonoverlapping_30d_windows(pd.DataFrame(w_dr), c_high=0.42, c_low=0.26)
            if not mp.empty:
                d_list.append(mp)
        if len(w_nm) >= 4:
            mp = match_nonoverlapping_30d_windows(pd.DataFrame(w_nm), c_high=0.42, c_low=0.26)
            if not mp.empty:
                n_list.append(mp)

    return (
        pd.concat(d_list, ignore_index=True) if d_list else pd.DataFrame(),
        pd.concat(n_list, ignore_index=True) if n_list else pd.DataFrame(),
    )


# ==============================================================================
# TIER 3: RESOPSUS 241 DAMS 30-DAY ISO-INFLOW CONCENTRATION WORKER
# ==============================================================================
def probe_resops_30d(res_pq: Path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    df = pd.read_parquet(res_pq)
    d_list, n_list = [], []

    for did, ddf in df.groupby("dam_id", sort=False):
        ddf = ddf.sort_values("date").set_index("date").asfreq("D")
        st_mcm = ddf["storage_mcm"].values.astype(np.float64)
        inf = ddf["inflow_mcm_d"].values.astype(np.float64)
        outf = ddf["outflow_mcm_d"].values.astype(np.float64)

        valid = np.isfinite(st_mcm) & np.isfinite(inf) & np.isfinite(outf) & (inf >= 0.0) & (outf >= 0.0)
        if np.sum(valid) < 1800:
            continue

        inf_clean = np.where(valid, inf, 0.0)
        pos_i30 = pd.Series(inf_clean).rolling(30).sum().dropna()
        if len(pos_i30) < 300:
            continue
        med_i30 = float(np.quantile(pos_i30[pos_i30 > 0], 0.45)) if np.any(pos_i30 > 0) else 1.0

        doys = ddf.index.dayofyear.values
        ant90_pct = compute_seasonal_ant90_pct(doys, inf_clean)

        w_dr, w_nm = [], []
        for t in range(95, len(inf_clean) - 35, 10):
            ap = ant90_pct[t]
            if not np.isfinite(ap) or not np.all(valid[t - 3 : t + 32]):
                continue
            is_dr = ap <= 0.30
            is_nm = 0.40 <= ap <= 0.80
            if not (is_dr or is_nm):
                continue

            i_win = inf[t : t + 30]
            i30 = float(np.sum(i_win))
            if i30 < max(med_i30, 0.5):
                continue

            # Concentration of 30-day inflow in top 3 peak inflow days (3-day flood surge share)
            c30_3d = float(np.sum(np.sort(i_win)[-3:])) / i30
            ds30 = float(st_mcm[t + 29] - st_mcm[t - 1])
            o30 = float(np.sum(outf[t : t + 30]))
            omax = float(np.max(outf[t : t + 30]))

            rec = {
                "station_id": str(did), "t_idx": t, "doy": int(doys[t]), "p30": i30, "c30": c30_3d,
                "w_res_capture": float(np.clip(ds30 / i30, -1.5, 1.5)),
                "w_res_spill_ratio": float(np.clip(o30 / i30, 0.0, 2.5)),
                "w_res_opeak_norm": omax / i30,
            }
            if is_dr:
                w_dr.append(rec)
            else:
                w_nm.append(rec)

        if len(w_dr) >= 4:
            mp = match_nonoverlapping_30d_windows(pd.DataFrame(w_dr), c_high=0.35, c_low=0.20, p_tol=0.15)
            if not mp.empty:
                d_list.append(mp)
        if len(w_nm) >= 4:
            mp = match_nonoverlapping_30d_windows(pd.DataFrame(w_nm), c_high=0.35, c_low=0.20, p_tol=0.15)
            if not mp.empty:
                n_list.append(mp)

    return (
        pd.concat(d_list, ignore_index=True) if d_list else pd.DataFrame(),
        pd.concat(n_list, ignore_index=True) if n_list else pd.DataFrame(),
    )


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
        "whiplash_mean": round(mn_d, 5),
        "distributed_mean": round(mn_n, 5),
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
    rows: List[Dict[str, Any]] = []

    # 1. Tier 1 Caravan 30-Day Iso-Volume Probe
    shards = sorted((raw_root / "caravan_daily_4638").glob("part_*.parquet"))
    tasks = []
    for sp in shards:
        gids = pd.read_parquet(sp, columns=["gauge_id"])["gauge_id"].unique().tolist()
        for i in range(0, len(gids), 40):
            tasks.append((str(sp), gids[i : i + 40]))

    print(f">>> [Tier 1 Caravan] Running Non-Overlapping 30d Iso-Volume Whiplash Probe ({len(tasks)} batches) ...")
    cd_list, cn_list = [], []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for dp, np_ in ex.map(probe_caravan_30d_batch, tasks):
            cd_list.extend(dp)
            cn_list.extend(np_)

    for regime, plist in [("Drought_Antecedent", cd_list), ("Normal_Antecedent", cn_list)]:
        if plist:
            cdf = pd.concat(plist, ignore_index=True)
            for mc in ["w_p30", "w_qpeak", "w_qfe", "w_qb_gain", "w_qlow_gain", "w_qlow_fail"]:
                r = cluster_boot(cdf, mc)
                if r:
                    r.update({"tier": "Tier1_Caravan_Rivers", "regime": regime})
                    rows.append(r)

    # 2. Tier 2 USGS Boreholes 30-Day Iso-Volume Probe
    print(">>> [Tier 2 USGS Boreholes] Running Non-Overlapping 30d Iso-Volume Whiplash Probe ...")
    u_dir = raw_root / "usgs_gw_daily"
    um = pd.read_csv(u_dir / "usgs_boreholes_meta_clean.csv", dtype={"well_id": str})
    ud, un = probe_usgs_30d(
        u_dir / "usgs_boreholes_daily_72019.parquet",
        u_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet",
        um,
    )
    for regime, udf in [("Drought_Antecedent", ud), ("Normal_Antecedent", un)]:
        for mc in ["w_p30", "w_dh_signed", "w_dh_detrend", "w_recharge_fail"]:
            r = cluster_boot(udf, mc)
            if r:
                r.update({"tier": "Tier2_USGS_Boreholes", "regime": regime})
                rows.append(r)

    # 3. Tier 3 ResOpsUS 30-Day Iso-Inflow Concentration Probe
    print(">>> [Tier 3 ResOpsUS Dams] Running Non-Overlapping 30d Iso-Inflow Flashiness Probe ...")
    rd, rn = probe_resops_30d(raw_root / "resopsus_daily" / "resopsus_241_daily.parquet")
    for regime, rdf in [("Drought_Antecedent", rd), ("Normal_Antecedent", rn)]:
        for mc in ["w_p30", "w_res_capture", "w_res_spill_ratio", "w_res_opeak_norm"]:
            r = cluster_boot(rdf, mc)
            if r:
                r.update({"tier": "Tier3_ResOpsUS_Dams", "regime": regime})
                rows.append(r)

    out_df = pd.DataFrame(rows)
    cols = [
        "tier", "regime", "metric", "n_stations", "n_pairs",
        "whiplash_mean", "distributed_mean", "paired_diff", "ci95_low", "ci95_high",
        "rel_change_pct", "rel_ci95_low_pct", "rel_ci95_high_pct", "wilcoxon_p"
    ]
    out_df = out_df[[c for c in cols if c in out_df.columns]]
    csv_p = assert_safe_write(out_dir / "mvp_unified_30d_isovolume_matrix.csv")
    out_df.to_csv(csv_p, index=False)

    print("\n" + "=" * 128)
    print("UNIFIED 30-DAY ISO-VOLUME WHIPLASH CONCENTRATION MATRIX (NON-OVERLAPPING | EQUAL P30 CHECKED VIA w_p30)")
    print("=" * 128)
    print(out_df[[
        "tier", "regime", "metric", "n_stations", "n_pairs",
        "whiplash_mean", "distributed_mean", "rel_change_pct", "rel_ci95_low_pct", "rel_ci95_high_pct", "wilcoxon_p"
    ]].to_string(index=False))
    print("=" * 128)
    print(f"[SAVED] {csv_p} | Elapsed: {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()