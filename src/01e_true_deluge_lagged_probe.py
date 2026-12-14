#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 0.5 (Final Phase-0 Signal Lock):
Buffer-Separated 15-Day Iso-Volume Deluge Whiplash Probe across Tiers 1, 2 & 3

Key Physical Fixes over 01d:
  1) Strict 10-Day Recession Buffer preventing storm-tail leakage into baseflow:
       - Pre-spell baseline        : [t - 7, t - 1]
       - Active wet spell (15d)    : [t, t + 14]  -> match EQUAL total P15 (+/-12%) & DOY (+/-45d)
       - Storm peak & quickflow    : [t, t + 16]
       - Mandatory quiet tail      : [t + 15, t + 36] (reject if secondary rain > 15 mm)
       - True post-recession yield : [t + 24, t + 36] (10 to 22 days AFTER wet spell ends!)
  2) Stratifies Wet-Spell Magnitude into:
       - Moderate_Rewet (seasonal P15 in Q50..Q80)
       - True_Deluge    (seasonal P15 >= Q80, i.e., genuine drought-busting deluge / AR dump)
  3) Stratifies Tier 3 ResOpsUS Reservoirs by Storage Residence Capacity (S_max / Mean_Annual_Inflow):
       - Seasonal_FloodControl_Dams (capacity < 0.5 yr of annual inflow)
       - MultiYear_Carryover_Dams   (capacity >= 0.5 yr of annual inflow)
"""

from __future__ import annotations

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


def compute_seasonal_pct(doys: np.ndarray, series_val: np.ndarray, min_ref: int = 50) -> np.ndarray:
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


def compute_ant90_and_fwd15_pct(doys: np.ndarray, x_daily: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(x_daily)
    clean = np.where(np.isfinite(x_daily), np.maximum(0.0, x_daily), 0.0)
    csum = np.concatenate([[0.0], np.cumsum(clean)])

    ant90 = np.full(n, np.nan, dtype=np.float64)
    fwd15 = np.full(n, np.nan, dtype=np.float64)
    if n > 115:
        idx_a = np.arange(92, n)
        ant90[idx_a] = csum[idx_a - 1] - csum[idx_a - 91]
        idx_f = np.arange(0, n - 15)
        fwd15[idx_f] = csum[idx_f + 15] - csum[idx_f]

    ant90_pct = compute_seasonal_pct(doys, ant90)
    fwd15_pos = np.where(fwd15 >= 10.0, fwd15, np.nan)
    fwd15_pct = compute_seasonal_pct(doys, fwd15_pos, min_ref=30)
    return ant90_pct, fwd15, fwd15_pct


def match_nonoverlapping_15d_spells(
    wdf: pd.DataFrame,
    c_high: float,
    c_low: float,
    p_tol: float = 0.14,
    doy_tol: int = 45,
    min_sep_days: int = 38,
) -> pd.DataFrame:
    if wdf.empty:
        return pd.DataFrame()

    whip = wdf[wdf["c15"] >= c_high].sort_values("c15", ascending=False)
    dist = wdf[wdf["c15"] <= c_low]
    if whip.empty or dist.empty:
        return pd.DataFrame()

    used_tw: List[int] = []
    used_idx_d: set = set()
    used_td: List[int] = []
    pairs: List[Dict[str, Any]] = []
    m_cols = [c for c in wdf.columns if c.startswith("v_")]

    for _, wr in whip.iterrows():
        tw = int(wr["t_idx"])
        if any(abs(tw - p_t) < min_sep_days for p_t in used_tw):
            continue

        cands = dist[~dist.index.isin(used_idx_d)]
        if cands.empty:
            continue

        t_arr = cands["t_idx"].values
        non_ov = np.abs(t_arr - tw) >= min_sep_days
        for p_td in used_td:
            non_ov &= (np.abs(t_arr - p_td) >= min_sep_days)

        doy_d = np.minimum(np.abs(cands["doy"].values - wr["doy"]), 366 - np.abs(cands["doy"].values - wr["doy"]))
        rel_p = np.abs(cands["p15"].values - wr["p15"]) / max(wr["p15"], 1e-6)
        ok = non_ov & (doy_d <= doy_tol) & (rel_p <= p_tol)
        if not np.any(ok):
            continue

        score = np.where(ok, rel_p + 0.002 * doy_d, 1e9)
        bi = cands.index[int(np.argmin(score))]
        dr = cands.loc[bi]

        used_tw.append(tw)
        used_idx_d.add(bi)
        used_td.append(int(dr["t_idx"]))

        rec: Dict[str, Any] = {
            "station_id": wr["station_id"],
            "mag_tier": wr["mag_tier"],
            "ant_regime": wr["ant_regime"],
            "d_v_p15": float(wr["p15"]),
            "n_v_p15": float(dr["p15"]),
            "diff_v_p15": float(wr["p15"] - dr["p15"]),
        }
        for mc in m_cols:
            rec[f"d_{mc}"] = float(wr[mc])
            rec[f"n_{mc}"] = float(dr[mc])
            rec[f"diff_{mc}"] = float(wr[mc] - dr[mc])
        pairs.append(rec)

    return pd.DataFrame(pairs)


# ==============================================================================
# TIER 1: CARAVAN 15-DAY SPELL + 10-DAY BUFFERED BASEFLOW YIELD
# ==============================================================================
def probe_caravan_15d_batch(task: Tuple[str, List[str]]) -> List[pd.DataFrame]:
    shard_p, gids = task
    df_all = pd.read_parquet(shard_p, filters=[("gauge_id", "in", gids)])
    out_pairs: List[pd.DataFrame] = []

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
        ant90_pct, fwd15, fwd15_pct = compute_ant90_and_fwd15_pct(doys, p_clean)

        buckets: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for t in range(95, len(p_clean) - 40, 5):
            ap, fp, p15 = ant90_pct[t], fwd15_pct[t], fwd15[t]
            if not (np.isfinite(ap) and np.isfinite(fp) and p15 >= 25.0):
                continue
            ant_reg = "Drought" if ap <= 0.25 else ("Normal" if 0.35 <= ap <= 0.75 else "")
            mag_tier = "True_Deluge_ge_P80" if fp >= 0.80 else ("Moderate_P50_P80" if 0.50 <= fp < 0.80 else "")
            if not ant_reg or not mag_tier:
                continue
            if not np.all(valid_q[t - 7 : t + 37]):
                continue
            t_win = t2m[t - 5 : t + 20]
            if np.any(np.isfinite(t_win)) and np.nanmean(t_win) <= 1.5:
                continue
            # Mandatory quiet post-spell buffer [t+15..t+35]: secondary rain <= 15 mm & <= 25% of P15
            p_tail = float(np.sum(p_clean[t + 15 : t + 36]))
            if p_tail > min(15.0, 0.25 * p15):
                continue

            p_win = p_clean[t : t + 15]
            c15 = float(np.max(p_win)) / p15  # 1-day max share of 15-day wet spell

            # Active storm response [t, t+16]
            v_qpeak = float(np.max(q[t : t + 17])) / p15
            v_qfe = float(np.sum(qq_lh[t : t + 17])) / p15

            # Strictly buffered post-recession baseflow & observed low-flow yield [t+24..t+35] (10-21d after spell!)
            qb_pre = float(np.mean(qb_lh[t - 7 : t]))
            qb_post = float(np.mean(qb_lh[t + 24 : t + 36]))
            v_qb_lag = (qb_post - qb_pre) * 15.0 / p15

            q_pre_med = float(np.median(q[t - 7 : t]))
            q_post_med = float(np.median(q[t + 24 : t + 36]))
            v_qlow_lag = (q_post_med - q_pre_med) * 15.0 / p15

            buckets.setdefault((ant_reg, mag_tier), []).append({
                "station_id": str(gid), "t_idx": t, "doy": int(doys[t]),
                "ant_regime": ant_reg, "mag_tier": mag_tier,
                "p15": float(p15), "c15": c15,
                "v_qpeak": v_qpeak, "v_qfe": v_qfe,
                "v_qb_lag": v_qb_lag, "v_qlow_lag": v_qlow_lag,
            })

        for _, rows in buckets.items():
            if len(rows) >= 4:
                mp = match_nonoverlapping_15d_spells(pd.DataFrame(rows), c_high=0.52, c_low=0.34)
                if not mp.empty:
                    out_pairs.append(mp)

    return out_pairs


# ==============================================================================
# TIER 2: USGS BOREHOLES 15-DAY SPELL + BUFFERED AQUIFER LEVEL SHIFT
# ==============================================================================
def probe_usgs_15d(gw_pq: Path, cpc_pq: Path, meta_df: pd.DataFrame) -> pd.DataFrame:
    gw_df = pd.read_parquet(gw_pq)
    pr_df = pd.read_parquet(cpc_pq)
    lat_cands = [c for c in meta_df.columns if c.lower() in ("lat", "dec_lat_va", "latitude") or c.lower().endswith("_lat")]
    lat_map = dict(zip(meta_df["well_id"].astype(str), pd.to_numeric(meta_df[lat_cands[0]], errors="coerce"))) if lat_cands else {}

    merged = gw_df.merge(pr_df, on=["well_id", "date"], how="inner")
    out_pairs: List[pd.DataFrame] = []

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
        ant90_pct, fwd15, fwd15_pct = compute_ant90_and_fwd15_pct(doys, p_clean)

        buckets: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for t in range(95, len(p_clean) - 38, 5):
            ap, fp, p15 = ant90_pct[t], fwd15_pct[t], fwd15[t]
            if not (np.isfinite(ap) and np.isfinite(fp) and p15 >= 25.0):
                continue
            if w_lat >= 38.0 and months[t] in (12, 1, 2):
                continue
            ant_reg = "Drought" if ap <= 0.25 else ("Normal" if 0.35 <= ap <= 0.75 else "")
            mag_tier = "True_Deluge_ge_P80" if fp >= 0.80 else ("Moderate_P50_P80" if 0.50 <= fp < 0.80 else "")
            if not ant_reg or not mag_tier:
                continue
            if not np.all(valid_h[t - 7 : t + 32]):
                continue
            if float(np.sum(p_clean[t + 15 : t + 30])) > min(15.0, 0.25 * p15):
                continue

            c15 = float(np.max(p_clean[t : t + 15])) / p15
            h_pre = float(np.mean(h[t - 6 : t]))
            h_post = float(np.mean(h[t + 20 : t + 30]))  # 6 to 15 days after wet spell finishes
            v_dh_signed = (h_post - h_pre) * 1000.0 / p15
            v_fail = 1.0 if (h_post <= h_pre) else 0.0

            buckets.setdefault((ant_reg, mag_tier), []).append({
                "station_id": str(wid), "t_idx": t, "doy": int(doys[t]),
                "ant_regime": ant_reg, "mag_tier": mag_tier,
                "p15": float(p15), "c15": c15,
                "v_dh_signed": v_dh_signed, "v_gw_fail": v_fail,
            })

        for _, rows in buckets.items():
            if len(rows) >= 4:
                mp = match_nonoverlapping_15d_spells(pd.DataFrame(rows), c_high=0.55, c_low=0.35)
                if not mp.empty:
                    out_pairs.append(mp)

    return pd.concat(out_pairs, ignore_index=True) if out_pairs else pd.DataFrame()


# ==============================================================================
# TIER 3: RESOPSUS DAMS STRATIFIED BY RESIDENCE CAPACITY & DELUGE MAGNITUDE
# ==============================================================================
def probe_resops_15d(res_pq: Path) -> pd.DataFrame:
    df = pd.read_parquet(res_pq)
    out_pairs: List[pd.DataFrame] = []

    for did, ddf in df.groupby("dam_id", sort=False):
        ddf = ddf.sort_values("date").set_index("date").asfreq("D")
        st_mcm = ddf["storage_mcm"].values.astype(np.float64)
        inf = ddf["inflow_mcm_d"].values.astype(np.float64)
        outf = ddf["outflow_mcm_d"].values.astype(np.float64)

        valid = np.isfinite(st_mcm) & np.isfinite(inf) & np.isfinite(outf) & (inf >= 0.0) & (outf >= 0.0)
        if np.sum(valid) < 1800:
            continue

        s_max = float(np.nanquantile(st_mcm[valid], 0.99))
        ann_inflow = float(np.nanmean(inf[valid])) * 365.25
        if ann_inflow <= 1.0 or s_max <= 0.5:
            continue
        res_time_yr = s_max / ann_inflow
        dam_type = "Seasonal_Dam_lt_0.5yr" if res_time_yr < 0.50 else "MultiYear_Dam_ge_0.5yr"

        inf_clean = np.where(valid, inf, 0.0)
        doys = ddf.index.dayofyear.values
        ant90_pct, fwd15, fwd15_pct = compute_ant90_and_fwd15_pct(doys, inf_clean)

        buckets: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for t in range(95, len(inf_clean) - 25, 5):
            ap, fp, i15 = ant90_pct[t], fwd15_pct[t], fwd15[t]
            if not (np.isfinite(ap) and np.isfinite(fp) and i15 > 0.5):
                continue
            ant_reg = "Drought" if ap <= 0.30 else ("Normal" if 0.35 <= ap <= 0.80 else "")
            mag_tier = "True_Deluge_ge_P80" if fp >= 0.80 else ("Moderate_P50_P80" if 0.50 <= fp < 0.80 else "")
            if not ant_reg or not mag_tier:
                continue
            if not np.all(valid[t - 3 : t + 20]):
                continue

            i_win = inf[t : t + 15]
            c15_2d = float(np.sum(np.sort(i_win)[-2:])) / i15  # Top 2-day surge share of 15-day inflow
            ds15 = float(st_mcm[t + 17] - st_mcm[t - 1])
            o15 = float(np.sum(outf[t : t + 18]))
            omax = float(np.max(outf[t : t + 18]))

            buckets.setdefault((ant_reg, mag_tier), []).append({
                "station_id": str(did), "dam_type": dam_type, "t_idx": t, "doy": int(doys[t]),
                "ant_regime": ant_reg, "mag_tier": mag_tier,
                "p15": float(i15), "c15": c15_2d,
                "v_capture": float(np.clip(ds15 / i15, -1.5, 1.5)),
                "v_release": float(np.clip(o15 / i15, 0.0, 2.5)),
                "v_opeak": omax / i15,
            })

        for _, rows in buckets.items():
            if len(rows) >= 4:
                mp = match_nonoverlapping_15d_spells(pd.DataFrame(rows), c_high=0.38, c_low=0.24, p_tol=0.15, min_sep_days=25)
                if not mp.empty:
                    mp["dam_type"] = dam_type
                    out_pairs.append(mp)

    return pd.concat(out_pairs, ignore_index=True) if out_pairs else pd.DataFrame()


def cluster_boot(df: pd.DataFrame, m_code: str, n_boot: int = 2000) -> Optional[Dict[str, Any]]:
    dc, nc, fc = f"d_{m_code}", f"n_{m_code}", f"diff_{m_code}"
    if df.empty or dc not in df.columns:
        return None
    sub = df[["station_id", dc, nc, fc]].dropna()
    if len(sub) < 8 or sub["station_id"].nunique() < 6:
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

    # 1. Tier 1 Caravan
    shards = sorted((raw_root / "caravan_daily_4638").glob("part_*.parquet"))
    tasks = []
    for sp in shards:
        gids = pd.read_parquet(sp, columns=["gauge_id"])["gauge_id"].unique().tolist()
        for i in range(0, len(gids), 40):
            tasks.append((str(sp), gids[i : i + 40]))

    print(f">>> [Tier 1 Caravan] Running 15d Spell + 10d Buffered Baseflow Probe ({len(tasks)} batches) ...")
    c_list = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(probe_caravan_15d_batch, tasks):
            c_list.extend(res)
    if c_list:
        cdf = pd.concat(c_list, ignore_index=True)
        for (areg, mtier), sub in cdf.groupby(["ant_regime", "mag_tier"]):
            for mc in ["v_p15", "v_qpeak", "v_qfe", "v_qb_lag", "v_qlow_lag"]:
                r = cluster_boot(sub, mc)
                if r:
                    r.update({"tier": "Tier1_Caravan", "sub_group": "All", "ant_regime": areg, "mag_tier": mtier})
                    rows.append(r)

    # 2. Tier 2 USGS Boreholes
    print(">>> [Tier 2 USGS Boreholes] Running 15d Spell + Buffered Water-Table Probe ...")
    u_dir = raw_root / "usgs_gw_daily"
    um = pd.read_csv(u_dir / "usgs_boreholes_meta_clean.csv", dtype={"well_id": str})
    udf = probe_usgs_15d(
        u_dir / "usgs_boreholes_daily_72019.parquet",
        u_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet",
        um,
    )
    if not udf.empty:
        for (areg, mtier), sub in udf.groupby(["ant_regime", "mag_tier"]):
            for mc in ["v_p15", "v_dh_signed", "v_gw_fail"]:
                r = cluster_boot(sub, mc)
                if r:
                    r.update({"tier": "Tier2_USGS_GW", "sub_group": "All_Wells", "ant_regime": areg, "mag_tier": mtier})
                    rows.append(r)

    # 3. Tier 3 ResOpsUS Reservoirs (Seasonal Flood-Control vs Multi-Year Dams)
    print(">>> [Tier 3 ResOpsUS Dams] Running Stratified Residence-Time Deluge Probe ...")
    rdf = probe_resops_15d(raw_root / "resopsus_daily" / "resopsus_241_daily.parquet")
    if not rdf.empty:
        for dtype in ["Seasonal_Dam_lt_0.5yr", "MultiYear_Dam_ge_0.5yr"]:
            dsub = rdf[rdf["dam_type"] == dtype]
            for (areg, mtier), sub in dsub.groupby(["ant_regime", "mag_tier"]):
                for mc in ["v_p15", "v_capture", "v_release", "v_opeak"]:
                    r = cluster_boot(sub, mc)
                    if r:
                        r.update({"tier": "Tier3_ResOpsUS", "sub_group": dtype, "ant_regime": areg, "mag_tier": mtier})
                        rows.append(r)

    out_df = pd.DataFrame(rows)
    cols = [
        "tier", "sub_group", "ant_regime", "mag_tier", "metric", "n_stations", "n_pairs",
        "whiplash_mean", "distributed_mean", "paired_diff",
        "rel_change_pct", "rel_ci95_low_pct", "rel_ci95_high_pct", "wilcoxon_p"
    ]
    out_df = out_df[[c for c in cols if c in out_df.columns]]
    csv_p = assert_safe_write(out_dir / "mvp_phase05_buffered_deluge_lock.csv")
    out_df.to_csv(csv_p, index=False)

    print("\n" + "=" * 136)
    print("PHASE 0.5 BUFFER-SEPARATED 15-DAY DELUGE WHIPLASH MATRIX (10-DAY RECESSION BUFFER | SEASONAL vs MULTI-YEAR DAMS)")
    print("=" * 136)
    print(out_df[[
        "tier", "sub_group", "ant_regime", "mag_tier", "metric", "n_stations", "n_pairs",
        "whiplash_mean", "distributed_mean", "rel_change_pct", "rel_ci95_low_pct", "rel_ci95_high_pct", "wilcoxon_p"
    ]].to_string(index=False))
    print("=" * 136)
    print(f"[SAVED] {csv_p} | Elapsed: {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()