#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 2 — Script 05: Historical Observational Whiplash Trend Audit (1980-2024 & 2000-2024)
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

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


# ==============================================================================
# 1. SEASONAL PERCENTILES & NON-OVERLAPPING PEAK-ANCHORED SPELL EXTRACTION
# ==============================================================================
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


def compute_gini_1d(arr: np.ndarray) -> float:
    s = np.sort(np.maximum(arr, 0.0))
    tot = float(np.sum(s))
    n = len(s)
    if tot <= 1e-9 or n == 0:
        return 0.0
    idx = np.arange(1, n + 1, dtype=np.float64)
    return float(np.sum((2.0 * idx - n - 1.0) * s) / (n * tot))


def select_peak_anchored_met_spells(
    p_clean: np.ndarray,
    fwd15: np.ndarray,
    eligible_mask: np.ndarray,
    min_sep_days: int = 30,
    max_peak_offset: int = 9,
) -> List[int]:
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


def extract_caravan_historical_shard(shard_path_str: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Extract continuous 1980-2024 meteorological wet spells & annual valid-year / temperature ledgers
    across long-record Caravan catchments (>=35 valid years in 1980-2024).
    """
    df_all = pd.read_parquet(shard_path_str, columns=["gauge_id", "date", "p_mm_d", "t2m_c"])
    df_all = df_all[(df_all["date"] >= "1979-09-01") & (df_all["date"] <= "2024-12-31")].copy()

    spell_rows: List[Dict[str, Any]] = []
    yr_rows: List[Dict[str, Any]] = []

    for gid, gdf in df_all.groupby("gauge_id", sort=False):
        gdf = gdf.sort_values("date").set_index("date").asfreq("D")
        p = gdf["p_mm_d"].values.astype(np.float64)
        t2m = gdf["t2m_c"].values.astype(np.float64)
        years = gdf.index.year.values
        months = gdf.index.month.values
        doys = gdf.index.dayofyear.values

        vp = np.isfinite(p) & (p >= 0.0)
        # Count valid years in [1980, 2024] (>= 330 valid daily precip observations)
        in_80_24 = (years >= 1980) & (years <= 2024) & vp
        if np.sum(in_80_24) < 35 * 330:
            continue
        yr_counts = pd.Series(years[in_80_24]).value_counts()
        valid_yrs = sorted([int(y) for y, cnt in yr_counts.items() if cnt >= 330])
        if len(valid_yrs) < 35:
            continue
        valid_yr_set = set(valid_yrs)

        # Record annual temperature & valid-year indicator for exact denominator accounting
        for y_val in valid_yrs:
            ym = (years == y_val) & vp
            t_sub = t2m[(years == y_val) & np.isfinite(t2m)]
            yr_rows.append({
                "station_id": str(gid),
                "year": int(y_val),
                "p_annual_mm": float(np.sum(p[ym])),
                "t2m_annual_c": float(np.mean(t_sub)) if len(t_sub) >= 300 else np.nan,
            })

        p_clean = np.where(vp, p, 0.0)
        n = len(p_clean)
        csum_p = np.concatenate([[0.0], np.cumsum(p_clean)])
        csum_vp = np.concatenate([[0], np.cumsum(vp.astype(np.int32))])
        t_fin = np.isfinite(t2m)
        csum_t = np.concatenate([[0.0], np.cumsum(np.where(t_fin, t2m, 0.0))])
        csum_tn = np.concatenate([[0], np.cumsum(t_fin.astype(np.int32))])

        ant90 = np.full(n, np.nan)
        fwd15 = np.full(n, np.nan)
        idx_v = np.arange(91, n - 16)
        ant90[idx_v] = csum_p[idx_v - 1] - csum_p[idx_v - 91]
        fwd15[idx_v] = csum_p[idx_v + 15] - csum_p[idx_v]

        ant90_pct = compute_seasonal_pct(doys, ant90)
        fwd15_pct = compute_seasonal_pct(doys, np.where(fwd15 >= 10.0, fwd15, np.nan), min_ref=30)

        vp_ok = (csum_vp[idx_v + 15] - csum_vp[idx_v - 91]) >= 100
        t_cnt = csum_tn[idx_v + 15] - csum_tn[idx_v]
        t_sum = csum_t[idx_v + 15] - csum_t[idx_v]
        t_spell = np.where(t_cnt > 0, t_sum / np.maximum(t_cnt, 1), np.nan)
        t_ok = np.where(t_cnt > 0, t_spell > 1.5, True)

        elig = np.zeros(n, dtype=np.bool_)
        elig[idx_v] = (
            (years[idx_v] >= 1980)
            & (years[idx_v] <= 2024)
            & (p_clean[idx_v] >= 1.0)
            & (fwd15[idx_v] >= 20.0)
            & np.isfinite(ant90_pct[idx_v])
            & np.isfinite(fwd15_pct[idx_v])
            & vp_ok
            & t_ok
        )

        # Map idx_v -> t_spell for fast lookup
        t_spell_full = np.full(n, np.nan)
        t_spell_full[idx_v] = t_spell

        for t in select_peak_anchored_met_spells(p_clean, fwd15, elig, min_sep_days=30, max_peak_offset=9):
            yr_t = int(years[t])
            if yr_t not in valid_yr_set:
                continue
            p15 = float(fwd15[t])
            p_win = p_clean[t : t + 15]
            c15_1d = float(np.max(p_win)) / p15
            c15_2d = float(np.sum(np.sort(p_win)[-2:])) / p15
            gini_15 = compute_gini_1d(p_win)
            spell_rows.append({
                "station_id": str(gid),
                "year": yr_t,
                "season": (int(months[t]) % 12) // 3,
                "ant90_pct": float(ant90_pct[t]),
                "fwd15_pct": float(fwd15_pct[t]),
                "p15_mm": p15,
                "c15_1d": c15_1d,
                "c15_2d": c15_2d,
                "gini_15d": gini_15,
                "t2m_spell_c": float(t_spell_full[t]) if np.isfinite(t_spell_full[t]) else np.nan,
            })

    return spell_rows, yr_rows


def extract_usgs_cpc_historical_2000_2024() -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Extract continuous 25-year (2000-2024, using 1999 spin-up for 90-day antecedent drought)
    meteorological wet spells across the 1,816 locked Phase-1 USGS boreholes from NOAA CPC 0.25-deg daily gauge precip.
    """
    u_dir = WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily"
    p1_t2 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
        columns=["station_id", "lat", "lon", "cluster_5deg"],
    ).drop_duplicates("station_id")
    locked_wells = set(p1_t2["station_id"].astype(str).tolist())

    pr_df = pd.read_parquet(u_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet")
    pr_df["well_id"] = pr_df["well_id"].astype(str)
    pr_df = pr_df[pr_df["well_id"].isin(locked_wells)].copy()

    lat_map = dict(zip(p1_t2["station_id"].astype(str), pd.to_numeric(p1_t2["lat"], errors="coerce")))

    spell_rows: List[Dict[str, Any]] = []
    yr_rows: List[Dict[str, Any]] = []

    for wid, wdf in pr_df.groupby("well_id", sort=False):
        wdf = wdf.sort_values("date").set_index("date").asfreq("D")
        p = wdf["p_cpc_mm"].values.astype(np.float64)
        years = wdf.index.year.values
        months = wdf.index.month.values
        doys = wdf.index.dayofyear.values
        w_lat = lat_map.get(str(wid), 35.0)

        vp = np.isfinite(p) & (p >= 0.0)
        in_00_24 = (years >= 2000) & (years <= 2024) & vp
        yr_counts = pd.Series(years[in_00_24]).value_counts()
        valid_yrs = sorted([int(y) for y, cnt in yr_counts.items() if cnt >= 330])
        if len(valid_yrs) < 24:
            continue
        valid_yr_set = set(valid_yrs)

        for y_val in valid_yrs:
            ym = (years == y_val) & vp
            yr_rows.append({
                "station_id": str(wid),
                "year": int(y_val),
                "p_annual_mm": float(np.sum(p[ym])),
                "t2m_annual_c": np.nan,
            })

        p_clean = np.where(vp, p, 0.0)
        n = len(p_clean)
        csum_p = np.concatenate([[0.0], np.cumsum(p_clean)])
        csum_vp = np.concatenate([[0], np.cumsum(vp.astype(np.int32))])

        ant90 = np.full(n, np.nan)
        fwd15 = np.full(n, np.nan)
        idx_v = np.arange(91, n - 16)
        ant90[idx_v] = csum_p[idx_v - 1] - csum_p[idx_v - 91]
        fwd15[idx_v] = csum_p[idx_v + 15] - csum_p[idx_v]

        ant90_pct = compute_seasonal_pct(doys, ant90)
        fwd15_pct = compute_seasonal_pct(doys, np.where(fwd15 >= 10.0, fwd15, np.nan), min_ref=22)

        vp_ok = (csum_vp[idx_v + 15] - csum_vp[idx_v - 91]) >= 100
        snow_ok = (~np.isin(months[idx_v], [12, 1, 2])) if w_lat >= 38.0 else np.ones(len(idx_v), dtype=np.bool_)

        elig = np.zeros(n, dtype=np.bool_)
        elig[idx_v] = (
            (years[idx_v] >= 2000)
            & (years[idx_v] <= 2024)
            & (p_clean[idx_v] >= 1.0)
            & (fwd15[idx_v] >= 20.0)
            & np.isfinite(ant90_pct[idx_v])
            & np.isfinite(fwd15_pct[idx_v])
            & vp_ok
            & snow_ok
        )

        for t in select_peak_anchored_met_spells(p_clean, fwd15, elig, min_sep_days=30, max_peak_offset=9):
            yr_t = int(years[t])
            if yr_t not in valid_yr_set:
                continue
            p15 = float(fwd15[t])
            p_win = p_clean[t : t + 15]
            spell_rows.append({
                "station_id": str(wid),
                "year": yr_t,
                "season": (int(months[t]) % 12) // 3,
                "ant90_pct": float(ant90_pct[t]),
                "fwd15_pct": float(fwd15_pct[t]),
                "p15_mm": p15,
                "c15_1d": float(np.max(p_win)) / p15,
                "c15_2d": float(np.sum(np.sort(p_win)[-2:])) / p15,
                "gini_15d": compute_gini_1d(p_win),
                "t2m_spell_c": np.nan,
            })

    spells_df = pd.DataFrame(spell_rows).merge(p1_t2[["station_id", "cluster_5deg"]], on="station_id", how="left")
    yrs_df = pd.DataFrame(yr_rows).merge(p1_t2[["station_id", "cluster_5deg"]], on="station_id", how="left")
    return spells_df, yrs_df


# ==============================================================================
# 2. PAIRED EPOCH DIFFERENCE + THEIL-SEN SLOPE + 1,000x 5-DEG BLOCK BOOTSTRAP
# ==============================================================================
def block_bootstrap_paired_and_sen(
    station_diffs_df: pd.DataFrame,
    cluster_annual_df: pd.DataFrame,
    cohort_label: str,
    metric_name: str,
    epoch_contrast_label: str,
    n_boot: int = 1000,
    seed: int = SEED,
) -> Dict[str, Any]:
    """
    Computes:
      1) Paired within-station epoch difference (Late minus Early) across stations active in both epochs,
         with 1,000x 5-deg spatial block-bootstrap SE, 95% CI, and two-sided bootstrap + cluster-t P-values.
      2) Annual Theil-Sen slope (per decade) across the full annual anomaly series, with Mann-Kendall tau/P
         AND 1,000x 5-deg spatial block-bootstrap 95% CI on the Theil-Sen decadal slope.
    """
    # 1) Paired within-station difference
    sd = station_diffs_df.dropna(subset=["early_val", "late_val", "cluster_5deg"]).copy()
    sd["diff"] = sd["late_val"] - sd["early_val"]

    n_stations = len(sd)
    early_mean = float(sd["early_val"].mean())
    late_mean = float(sd["late_val"].mean())
    paired_diff = float(sd["diff"].mean())
    rel_change_pct = 100.0 * paired_diff / abs(early_mean) if abs(early_mean) > 1e-9 else 0.0

    # Pre-aggregate station diffs by 5-deg cluster for fast exact spatial block bootstrap
    c_grp = sd.groupby("cluster_5deg", sort=True).agg(
        sum_diff=("diff", "sum"),
        cnt=("diff", "count"),
    )
    n_clust = len(c_grp)
    c_sums = c_grp["sum_diff"].values.astype(np.float64)
    c_cnts = c_grp["cnt"].values.astype(np.float64)

    # Cluster-robust CR1 SE on paired mean difference
    resid_c = sd["diff"].values - paired_diff
    c_codes = pd.Categorical(sd["cluster_5deg"]).codes
    score_c = np.zeros(n_clust, dtype=np.float64)
    np.add.at(score_c, c_codes, resid_c)
    se_cr1 = float(np.sqrt((n_clust / max(1.0, n_clust - 1.0)) * np.sum(score_c ** 2) / (float(n_stations) ** 2)))
    t_paired = paired_diff / max(se_cr1, 1e-15)
    p_paired_t = float(2.0 * stats.t.sf(abs(t_paired), df=max(1, n_clust - 1)))

    # 2) Annual series & 5-deg block bootstrap for Sen slope (/decade)
    # cluster_annual_df has columns: ['cluster_5deg', 'year', 'sum_val', 'cnt_val']
    ca = cluster_annual_df.dropna(subset=["cluster_5deg", "year", "sum_val", "cnt_val"]).copy()
    all_clusters = sorted(ca["cluster_5deg"].unique().tolist())
    all_years = np.array(sorted(ca["year"].unique().tolist()), dtype=np.int64)
    n_c_ann = len(all_clusters)
    n_y = len(all_years)

    c_idx_map = {c: i for i, c in enumerate(all_clusters)}
    y_idx_map = {int(y): j for j, y in enumerate(all_years)}

    mat_sum = np.zeros((n_c_ann, n_y), dtype=np.float64)
    mat_cnt = np.zeros((n_c_ann, n_y), dtype=np.float64)
    for row in ca.itertuples(index=False):
        ic = c_idx_map[row.cluster_5deg]
        iy = y_idx_map[int(row.year)]
        mat_sum[ic, iy] += float(row.sum_val)
        mat_cnt[ic, iy] += float(row.cnt_val)

    ann_cnt = mat_cnt.sum(axis=0)
    valid_y = ann_cnt >= max(5.0, 0.05 * np.median(ann_cnt[ann_cnt > 0]))
    yrs_use = all_years[valid_y].astype(np.float64)
    ann_series = mat_sum[:, valid_y].sum(axis=0) / np.maximum(ann_cnt[valid_y], 1.0)

    sen_res = stats.theilslopes(ann_series, yrs_use)
    sen_decade = float(sen_res.slope * 10.0)
    mk_tau, mk_p = stats.kendalltau(yrs_use, ann_series)

    # 1,000x 5-deg spatial block-bootstrap
    rng = np.random.default_rng(seed)
    boot_diffs = np.empty(n_boot, dtype=np.float64)
    boot_sens = np.empty(n_boot, dtype=np.float64)

    mat_sum_v = mat_sum[:, valid_y]
    mat_cnt_v = mat_cnt[:, valid_y]

    for b in range(n_boot):
        idx_p = rng.integers(0, n_clust, size=n_clust)
        boot_diffs[b] = float(np.sum(c_sums[idx_p]) / max(np.sum(c_cnts[idx_p]), 1.0))

        idx_a = rng.integers(0, n_c_ann, size=n_c_ann)
        num_b = mat_sum_v[idx_a].sum(axis=0)
        den_b = mat_cnt_v[idx_a].sum(axis=0)
        ok_b = den_b > 0
        s_b = stats.theilslopes(num_b[ok_b] / den_b[ok_b], yrs_use[ok_b]).slope * 10.0
        boot_sens[b] = float(s_b)

    diff_ci_lo, diff_ci_hi = float(np.percentile(boot_diffs, 2.5)), float(np.percentile(boot_diffs, 97.5))
    sen_ci_lo, sen_ci_hi = float(np.percentile(boot_sens, 2.5)), float(np.percentile(boot_sens, 97.5))
    p_boot_diff = float(2.0 * min(np.mean(boot_diffs <= 0.0), np.mean(boot_diffs >= 0.0)))
    p_boot_sen = float(2.0 * min(np.mean(boot_sens <= 0.0), np.mean(boot_sens >= 0.0)))

    return {
        "cohort": cohort_label,
        "metric": metric_name,
        "epoch_contrast": epoch_contrast_label,
        "n_paired_stations": int(n_stations),
        "n_clusters_5deg": int(n_clust),
        "n_years_series": int(len(yrs_use)),
        "early_mean": round(early_mean, 5),
        "late_mean": round(late_mean, 5),
        "paired_within_diff": round(paired_diff, 5),
        "rel_change_pct": round(rel_change_pct, 2),
        "se_cluster_diff": round(se_cr1, 5),
        "t_cluster_diff": round(t_paired, 3),
        "p_cluster_diff": p_paired_t,
        "boot_diff_ci95_lo": round(diff_ci_lo, 5),
        "boot_diff_ci95_hi": round(diff_ci_hi, 5),
        "p_boot_diff": round(p_boot_diff, 4),
        "sen_slope_per_decade": round(sen_decade, 5),
        "boot_sen_ci95_lo": round(sen_ci_lo, 5),
        "boot_sen_ci95_hi": round(sen_ci_hi, 5),
        "p_boot_sen": round(p_boot_sen, 4),
        "mann_kendall_tau": round(float(mk_tau), 4),
        "mann_kendall_p": float(mk_p),
    }


def evaluate_cohort_trends(
    spells: pd.DataFrame,
    yrs_df: pd.DataFrame,
    cohort_label: str,
    early_range: Tuple[int, int],
    late_range: Tuple[int, int],
) -> Tuple[List[Dict[str, Any]], pd.DataFrame]:
    """
    Evaluates:
      0) Observational warming benchmark (T2m_annual_C, where available in Caravan)
      a) Sub-spell rainfall concentration (C15_1d and Gini_15d) of drought-ending deluges (ant90_pct <= 0.25, fwd15_pct >= 0.80),
         plus within-(Station x Season)-demeaned C15_1d anomaly to isolate pure temporal intensification within season!
      b1) Annual frequency (events / valid basin-year) of high-concentration drought-ending whiplash deluges
          (ant90_pct <= 0.25, fwd15_pct >= 0.80, C15_1d >= station baseline median C15 AND fixed C15_1d >= 0.40).
      b2) Share (%) of drought terminations (ant90_pct <= 0.25, fwd15_pct >= 0.50) occurring via high-concentration
          whiplash deluges (fwd15_pct >= 0.80 & C15_1d >= 0.40 / >= station median).
    """
    e0, e1 = early_range
    l0, l1 = late_range
    contrast_lbl = f"{l0}_{l1}_minus_{e0}_{e1}"

    results: List[Dict[str, Any]] = []
    annual_series_rows: List[pd.DataFrame] = []

    # 0) Observational warming check if t2m_annual_c is present
    if yrs_df["t2m_annual_c"].notna().sum() > 1000:
        yt = yrs_df.dropna(subset=["t2m_annual_c", "cluster_5deg"]).copy()
        yt["t_anom"] = yt["t2m_annual_c"] - yt.groupby("station_id")["t2m_annual_c"].transform("mean")
        yt["ep"] = np.where((yt["year"] >= e0) & (yt["year"] <= e1), "early",
                            np.where((yt["year"] >= l0) & (yt["year"] <= l1), "late", "other"))
        piv_t = yt[yt["ep"].isin(["early", "late"])].pivot_table(index=["station_id", "cluster_5deg"], columns="ep", values="t2m_annual_c", aggfunc="mean").reset_index()
        piv_t = piv_t.rename(columns={"early": "early_val", "late": "late_val"})
        ca_t = yt.groupby(["cluster_5deg", "year"], as_index=False).agg(sum_val=("t_anom", "sum"), cnt_val=("t_anom", "count"))
        results.append(block_bootstrap_paired_and_sen(piv_t, ca_t, cohort_label, "0_Observational_Warming_T2m_C", contrast_lbl))

    # Station-specific median C15_1d across deluge spells for adaptive local threshold
    del_all = spells[spells["fwd15_pct"] >= 0.80]
    st_c15_med = del_all.groupby("station_id")["c15_1d"].median().to_dict()
    spells = spells.copy()
    spells["c15_st_med"] = spells["station_id"].map(st_c15_med).fillna(0.40)

    # (a) Sub-spell concentration C15_1d & Gini_15d of drought-ending deluges (ant90_pct <= 0.25, fwd15_pct >= 0.80)
    dd = spells[(spells["ant90_pct"] <= 0.25) & (spells["fwd15_pct"] >= 0.80)].copy()
    dd["fe_st_s"] = dd["station_id"] + "_S" + dd["season"].astype(str)
    dd["ep"] = np.where((dd["year"] >= e0) & (dd["year"] <= e1), "early",
                        np.where((dd["year"] >= l0) & (dd["year"] <= l1), "late", "other"))

    for col_a, lbl_a in [
        ("c15_1d", "a1_DroughtDeluge_C15_1d"),
        ("gini_15d", "a2_DroughtDeluge_Gini_15d"),
    ]:
        # Within-station demeaned anomaly for unbiased annual series across varying station coverage
        dd["_anom"] = dd[col_a] - dd.groupby("station_id")[col_a].transform("mean") + float(dd[col_a].mean())
        piv_a = dd[dd["ep"].isin(["early", "late"])].pivot_table(
            index=["station_id", "cluster_5deg"], columns="ep", values=col_a, aggfunc="mean"
        ).reset_index().rename(columns={"early": "early_val", "late": "late_val"})
        ca_a = dd.groupby(["cluster_5deg", "year"], as_index=False).agg(
            sum_val=("_anom", "sum"), cnt_val=("_anom", "count")
        )
        results.append(block_bootstrap_paired_and_sen(piv_a, ca_a, cohort_label, lbl_a, contrast_lbl))

        ann_s = ca_a.groupby("year", as_index=False).agg(s=("sum_val", "sum"), n=("cnt_val", "sum"))
        ann_s["value"] = ann_s["s"] / np.maximum(ann_s["n"], 1)
        ann_s["cohort"] = cohort_label
        ann_s["metric"] = lbl_a
        annual_series_rows.append(ann_s[["cohort", "metric", "year", "value", "n"]])

    # (b1) Annual frequency (events/yr) of high-concentration drought-ending whiplash deluges
    spells["is_drought_term"] = ((spells["ant90_pct"] <= 0.25) & (spells["fwd15_pct"] >= 0.50)).astype(np.float64)
    spells["is_whiplash_c040"] = ((spells["ant90_pct"] <= 0.25) & (spells["fwd15_pct"] >= 0.80) & (spells["c15_1d"] >= 0.40)).astype(np.float64)
    spells["is_whiplash_stmed"] = ((spells["ant90_pct"] <= 0.25) & (spells["fwd15_pct"] >= 0.80) & (spells["c15_1d"] >= spells["c15_st_med"])).astype(np.float64)

    yr_counts = spells.groupby(["station_id", "year"], as_index=False).agg(
        n_term=("is_drought_term", "sum"),
        n_whip_c040=("is_whiplash_c040", "sum"),
        n_whip_stmed=("is_whiplash_stmed", "sum"),
    )
    panel_yr = yrs_df[["station_id", "year", "cluster_5deg"]].merge(yr_counts, on=["station_id", "year"], how="left")
    for c_zero in ["n_term", "n_whip_c040", "n_whip_stmed"]:
        panel_yr[c_zero] = panel_yr[c_zero].fillna(0.0)

    panel_yr["ep"] = np.where((panel_yr["year"] >= e0) & (panel_yr["year"] <= e1), "early",
                              np.where((panel_yr["year"] >= l0) & (panel_yr["year"] <= l1), "late", "other"))

    for col_f, lbl_f in [
        ("n_whip_c040", "b1_AnnualFreq_HighConcWhiplash_C15ge0p40_per_yr"),
        ("n_whip_stmed", "b2_AnnualFreq_HighConcWhiplash_C15geStMed_per_yr"),
    ]:
        piv_f = panel_yr[panel_yr["ep"].isin(["early", "late"])].pivot_table(
            index=["station_id", "cluster_5deg"], columns="ep", values=col_f, aggfunc="mean"
        ).reset_index().rename(columns={"early": "early_val", "late": "late_val"})
        ca_f = panel_yr.groupby(["cluster_5deg", "year"], as_index=False).agg(
            sum_val=(col_f, "sum"), cnt_val=(col_f, "count")
        )
        results.append(block_bootstrap_paired_and_sen(piv_f, ca_f, cohort_label, lbl_f, contrast_lbl))

        ann_s = ca_f.groupby("year", as_index=False).agg(s=("sum_val", "sum"), n=("cnt_val", "sum"))
        ann_s["value"] = ann_s["s"] / np.maximum(ann_s["n"], 1)
        ann_s["cohort"] = cohort_label
        ann_s["metric"] = lbl_f
        annual_series_rows.append(ann_s[["cohort", "metric", "year", "value", "n"]])

    # (b2) Share of drought terminations (ant90_pct <= 0.25, fwd15_pct >= 0.50) occurring via high-conc whiplash deluges
    dt_events = spells[spells["is_drought_term"] == 1.0].copy()
    dt_events["ep"] = np.where((dt_events["year"] >= e0) & (dt_events["year"] <= e1), "early",
                               np.where((dt_events["year"] >= l0) & (dt_events["year"] <= l1), "late", "other"))

    for col_s, lbl_s in [
        ("is_whiplash_c040", "b3_ShareOfDroughtTerminations_HighConcWhiplash_C15ge0p40"),
        ("is_whiplash_stmed", "b4_ShareOfDroughtTerminations_HighConcWhiplash_C15geStMed"),
    ]:
        piv_s = dt_events[dt_events["ep"].isin(["early", "late"])].pivot_table(
            index=["station_id", "cluster_5deg"], columns="ep", values=col_s, aggfunc="mean"
        ).reset_index().rename(columns={"early": "early_val", "late": "late_val"})
        ca_s = dt_events.groupby(["cluster_5deg", "year"], as_index=False).agg(
            sum_val=(col_s, "sum"), cnt_val=(col_s, "count")
        )
        results.append(block_bootstrap_paired_and_sen(piv_s, ca_s, cohort_label, lbl_s, contrast_lbl))

        ann_s = ca_s.groupby("year", as_index=False).agg(s=("sum_val", "sum"), n=("cnt_val", "sum"))
        ann_s["value"] = ann_s["s"] / np.maximum(ann_s["n"], 1)
        ann_s["cohort"] = cohort_label
        ann_s["metric"] = lbl_s
        annual_series_rows.append(ann_s[["cohort", "metric", "year", "value", "n"]])

    return results, pd.concat(annual_series_rows, ignore_index=True)


def run_event_warming_sensitivity(spells_caravan: pd.DataFrame) -> Dict[str, Any]:
    """
    Direct physical thermodynamic check on long-record Caravan drought-ending deluges:
    Within-(Station x Season) FE regression of sub-spell rainfall concentration C15_1d on
    local event temperature anomaly T2m_spell_c (controlling for log P15_mm), with 5-deg spatial cluster SEs.
    """
    dd = spells_caravan[(spells_caravan["ant90_pct"] <= 0.25) & (spells_caravan["fwd15_pct"] >= 0.80)].copy()
    dd["log_p15"] = np.log(np.maximum(dd["p15_mm"].values, 1.0))
    dd["fe"] = dd["station_id"].astype(str) + "_S" + dd["season"].astype(str)
    req = ["c15_1d", "t2m_spell_c", "log_p15", "fe", "cluster_5deg"]
    sub = dd[req].replace([np.inf, -np.inf], np.nan).dropna().copy()
    sub = sub[sub.groupby("fe")["c15_1d"].transform("count") >= 2].copy()

    num_c = ["c15_1d", "t2m_spell_c", "log_p15"]
    dm = sub[num_c] - sub.groupby("fe")[num_c].transform("mean")
    y = dm["c15_1d"].values.astype(np.float64)
    X = dm[["t2m_spell_c", "log_p15"]].values.astype(np.float64)

    n_obs, k = X.shape
    n_fe = int(sub["fe"].nunique())
    n_clust = int(sub["cluster_5deg"].nunique())

    XtX_inv = np.linalg.pinv(X.T @ X)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta
    c_codes = pd.Categorical(sub["cluster_5deg"]).codes
    c_sums = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(c_sums, c_codes, X * resid[:, None])
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / max(1, n_obs - n_fe - k))
    cov_cr1 = c_adj * (XtX_inv @ (c_sums.T @ c_sums) @ XtX_inv)

    b_t = float(beta[0])
    se_t = float(np.sqrt(max(cov_cr1[0, 0], 1e-18)))
    t_stat = b_t / se_t
    p_val = float(2.0 * stats.t.sf(abs(t_stat), df=max(1, n_clust - 1)))

    return {
        "model": "Within_Station_x_Season_FE_DroughtDeluge_C15_on_T2m_C",
        "n_drought_deluges": int(n_obs),
        "n_clusters_5deg": int(n_clust),
        "beta_c15_per_degC": round(b_t, 6),
        "se_cluster": round(se_t, 6),
        "t_stat": round(t_stat, 3),
        "p_value": p_val,
        "rel_pct_per_degC": round(100.0 * b_t / float(sub["c15_1d"].mean()), 3),
    }


def main() -> None:
    t0 = time.time()
    p2_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase2")
    p2_dir.mkdir(parents=True, exist_ok=True)
    workers = max(2, min(14, (os.cpu_count() or 4) - 2))

    # ==========================================================================
    # 1. COHORT 1: LONG-RECORD CARAVAN CATCHMENTS (>=35 VALID YEARS IN 1980-2024)
    # ==========================================================================
    c_dir = WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638"
    shards = [str(p) for p in sorted(c_dir.glob("part_*.parquet"))]
    print(f">>> [Phase 2 - Script 05] Extracting 1980-2024 spells across long-record Caravan basins ({len(shards)} shards) ...")

    c_spells_list: List[Dict[str, Any]] = []
    c_yrs_list: List[Dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for s_rows, y_rows in ex.map(extract_caravan_historical_shard, shards):
            c_spells_list.extend(s_rows)
            c_yrs_list.extend(y_rows)

    cm = pd.read_csv(c_dir / "caravan_4638_meta_clean.csv", usecols=["gauge_id", "gauge_lat", "gauge_lon"])
    cm = cm.rename(columns={"gauge_id": "station_id"})
    cm["station_id"] = cm["station_id"].astype(str)
    blat = (np.floor(pd.to_numeric(cm["gauge_lat"], errors="coerce") / 5.0) * 5).fillna(0).astype(int)
    blon = (np.floor(pd.to_numeric(cm["gauge_lon"], errors="coerce") / 5.0) * 5).fillna(0).astype(int)
    cm["cluster_5deg"] = blat.astype(str) + "_" + blon.astype(str)

    c_spells = pd.DataFrame(c_spells_list).merge(cm[["station_id", "cluster_5deg"]], on="station_id", how="left")
    c_yrs = pd.DataFrame(c_yrs_list).merge(cm[["station_id", "cluster_5deg"]], on="station_id", how="left")
    print(
        f"    Caravan >=35-yr Cohort: {c_yrs['station_id'].nunique():,} basins ({c_yrs['cluster_5deg'].nunique()} 5-deg clusters), "
        f"{len(c_spells):,} total non-overlapping wet spells."
    )

    res_c, ann_c = evaluate_cohort_trends(
        c_spells, c_yrs,
        cohort_label="Caravan_LongRecord_ge35yr_1980_2024",
        early_range=(1980, 2001),
        late_range=(2002, 2024),
    )
    thermo_info = run_event_warming_sensitivity(c_spells)

    # ==========================================================================
    # 2. COHORT 2: 25-YEAR USGS BOREHOLES (2000-2024, NOAA CPC DAILY GAUGE PRECIP)
    # ==========================================================================
    print(">>> Extracting 2000-2024 spells across 25-year USGS boreholes (NOAA CPC 0.25-deg daily gauge precip) ...")
    u_spells, u_yrs = extract_usgs_cpc_historical_2000_2024()
    print(
        f"    USGS 25-yr Cohort: {u_yrs['station_id'].nunique():,} boreholes ({u_yrs['cluster_5deg'].nunique()} 5-deg clusters), "
        f"{len(u_spells):,} total non-overlapping wet spells."
    )

    res_u, ann_u = evaluate_cohort_trends(
        u_spells, u_yrs,
        cohort_label="USGS_Boreholes_25yr_2000_2024",
        early_range=(2000, 2011),
        late_range=(2012, 2024),
    )

    # ==========================================================================
    # SAVE & VERIFY ZERO NaNs
    # ==========================================================================
    trend_df = pd.DataFrame(res_c + res_u)
    ann_df = pd.concat([ann_c, ann_u], ignore_index=True)
    thermo_df = pd.DataFrame([thermo_info])

    for nm, dfo in [("trend_df", trend_df), ("ann_df", ann_df), ("thermo_df", thermo_df)]:
        nan_cnt = int(dfo.isna().sum().sum())
        if nan_cnt > 0:
            raise ValueError(f"[AUDIT FAILURE] {nm} has {nan_cnt} NaNs:\n{dfo.isna().sum()}")

    f_trd = assert_safe_write(p2_dir / "phase2_historical_whiplash_trends_1980_2024.csv")
    f_ann = assert_safe_write(p2_dir / "phase2_historical_whiplash_annual_series.csv")
    f_thm = assert_safe_write(p2_dir / "phase2_historical_warming_c15_sensitivity.csv")

    trend_df.to_csv(f_trd, index=False)
    ann_df.to_csv(f_ann, index=False)
    thermo_df.to_csv(f_thm, index=False)

    print("\n" + "=" * 145)
    print("1. HISTORICAL WHIPLASH INTENSIFICATION & FREQUENCY TRENDS (PAIRED EPOCH DIFF + SEN SLOPE + 1,000x 5-DEG BLOCK BOOTSTRAP)")
    print("=" * 145)
    cols_t = [
        "cohort", "metric", "n_paired_stations", "n_clusters_5deg",
        "early_mean", "late_mean", "paired_within_diff", "rel_change_pct",
        "t_cluster_diff", "p_cluster_diff", "boot_diff_ci95_lo", "boot_diff_ci95_hi",
        "sen_slope_per_decade", "boot_sen_ci95_lo", "boot_sen_ci95_hi", "p_boot_sen",
    ]
    print(trend_df[cols_t].to_string(index=False))

    print("\n" + "=" * 145)
    print("2. DIRECT THERMODYNAMIC SCALING OF DROUGHT-ENDING DELUGE CONCENTRATION WITH LOCAL WARMING")
    print("=" * 145)
    print(thermo_df.to_string(index=False))
    print("=" * 145)

    manifest = {
        "script": "src/05_phase2_historical_whiplash_trend_1980_2024.py",
        "elapsed_sec": round(time.time() - t0, 2),
        "n_bootstrap": 1000,
        "caravan_long_basins": int(c_yrs["station_id"].nunique()),
        "usgs_25yr_wells": int(u_yrs["station_id"].nunique()),
        "zero_nan_verified": True,
        "outputs": {
            p.name: {
                "rows": int(len(dfo)),
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            }
            for p, dfo in [(f_trd, trend_df), (f_ann, ann_df), (f_thm, thermo_df)]
        },
    }
    f_man = assert_safe_write(p2_dir / "phase2_script05_manifest.json")
    f_man.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[COMPLETED] Script 05 in {time.time() - t0:.1f}s | Zero NaNs verified | Manifest: {f_man}")


if __name__ == "__main__":
    main()
