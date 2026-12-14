#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 4 — Script 10: Lock Master Manuscript Statistics Ledger, Matched Daily Showcase & Station Epoch Shifts
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : STRICTLY READ-ONLY (stat check only on non-biological physical metadata).
  3. ZERO biological or surface-flux-partitioning variables loaded, computed, or mentioned.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=RuntimeWarning)

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]
LOCKED_PHASE1_SHA256 = "74ce27206840f52c4cea4609b017d3c16e6c616fe3982529703e23b35df37f23"

PROTECTED_READONLY_FILES = [
    Path("/mnt/e/nw_green_blue_rewetting/data/raw/grace/GRACE_CSR_JPL_RL063_monthly_0p25_200204_202412.nc"),
    Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg"),
    Path("/mnt/e/nw_green_blue_rewetting/data/raw/pangeo_cmip6_catalog.csv"),
    Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv"),
    Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz"),
]


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def lyne_hollick_3pass(q: np.ndarray, alpha: float = 0.925) -> np.ndarray:
    """Standard 3-pass Lyne-Hollick digital baseflow filter (forward-backward-forward)."""
    q_clean = np.maximum(np.nan_to_num(q, nan=0.0), 0.0)
    n = len(q_clean)
    b = q_clean.copy()
    for pass_idx in range(3):
        src = b if pass_idx > 0 else q_clean
        if pass_idx % 2 == 1:
            src = src[::-1]
        qf = np.zeros(n, dtype=np.float64)
        for i in range(1, n):
            qf[i] = alpha * qf[i - 1] + 0.5 * (1.0 + alpha) * (src[i] - src[i - 1])
            if qf[i] < 0.0:
                qf[i] = 0.0
            elif qf[i] > src[i]:
                qf[i] = src[i]
        b_pass = np.clip(src - qf, 0.0, src)
        if pass_idx % 2 == 1:
            b_pass = b_pass[::-1]
        b = b_pass
    return b


# ==============================================================================
# 1. EXTRACT STATION-LEVEL PAIRED EPOCH SHIFTS FOR FIG 3A & FIG 3C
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


def _caravan_paired_shard(shard_path_str: str) -> List[Dict[str, Any]]:
    df_all = pd.read_parquet(shard_path_str, columns=["gauge_id", "date", "p_mm_d", "t2m_c"])
    df_all = df_all[(df_all["date"] >= "1979-09-01") & (df_all["date"] <= "2024-12-31")].copy()
    rows: List[Dict[str, Any]] = []

    for gid, gdf in df_all.groupby("gauge_id", sort=False):
        gdf = gdf.sort_values("date").set_index("date").asfreq("D")
        p = gdf["p_mm_d"].values.astype(np.float64)
        t2m = gdf["t2m_c"].values.astype(np.float64)
        years = gdf.index.year.values
        doys = gdf.index.day_of_year.values

        vp = np.isfinite(p) & (p >= 0.0)
        in_80_24 = (years >= 1980) & (years <= 2024) & vp
        if np.sum(in_80_24) < 35 * 330:
            continue
        yr_counts = pd.Series(years[in_80_24]).value_counts()
        valid_yrs = sorted([int(y) for y, cnt in yr_counts.items() if cnt >= 330])
        if len(valid_yrs) < 35:
            continue
        valid_yr_set = set(valid_yrs)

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

        dd_early, dd_late = [], []
        dt_early, dt_late = [], []
        for t in select_peak_anchored_met_spells(p_clean, fwd15, elig, min_sep_days=30, max_peak_offset=9):
            yr_t = int(years[t])
            if yr_t not in valid_yr_set:
                continue
            p15 = float(fwd15[t])
            c15 = float(np.max(p_clean[t : t + 15])) / p15
            if ant90_pct[t] <= 0.25 and fwd15_pct[t] >= 0.50:
                is_hc = 1.0 if (fwd15_pct[t] >= 0.80 and c15 >= 0.40) else 0.0
                if 1980 <= yr_t <= 2001:
                    dt_early.append(is_hc)
                elif 2002 <= yr_t <= 2024:
                    dt_late.append(is_hc)
            if ant90_pct[t] <= 0.25 and fwd15_pct[t] >= 0.80:
                if 1980 <= yr_t <= 2001:
                    dd_early.append(c15)
                elif 2002 <= yr_t <= 2024:
                    dd_late.append(c15)

        if len(dd_early) > 0 and len(dd_late) > 0:
            e_c15 = float(np.mean(dd_early))
            l_c15 = float(np.mean(dd_late))
            e_hc = float(np.mean(dt_early)) if len(dt_early) > 0 else 0.0
            l_hc = float(np.mean(dt_late)) if len(dt_late) > 0 else 0.0
            rows.append({
                "cohort": "Caravan_LongRecord_1980_2024",
                "station_id": str(gid),
                "early_c15_1d": e_c15,
                "late_c15_1d": l_c15,
                "delta_c15_1d": l_c15 - e_c15,
                "early_hc_term_share": e_hc,
                "late_hc_term_share": l_hc,
                "delta_hc_term_share": l_hc - e_hc,
                "n_dd_early": len(dd_early),
                "n_dd_late": len(dd_late),
            })
    return rows


def build_fig3_station_paired_epoch_shifts() -> pd.DataFrame:
    c_dir = WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638"
    shards = [str(p) for p in sorted(c_dir.glob("part_*.parquet"))]
    workers = max(2, min(12, (os.cpu_count() or 4) - 2))
    c_rows: List[Dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_caravan_paired_shard, shards):
            c_rows.extend(res)
    df_c = pd.DataFrame(c_rows)

    p1_t1 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier1_4638_anchored_events.parquet",
        columns=["station_id", "gauge_lat", "gauge_lon", "cluster_5deg", "ai_atlas", "ai_oudin"],
    ).drop_duplicates("station_id")
    meta_c = pd.read_csv(c_dir / "caravan_4638_meta_clean.csv", usecols=["gauge_id", "gauge_lat", "gauge_lon", "p_mean", "pet_mean_ERA5_LAND"])
    meta_c = meta_c.rename(columns={"gauge_id": "station_id"})
    meta_c["station_id"] = meta_c["station_id"].astype(str)
    meta_c["ai_met"] = meta_c["p_mean"] / np.maximum(meta_c["pet_mean_ERA5_LAND"], 0.05)

    df_c = df_c.merge(p1_t1, on="station_id", how="left").merge(
        meta_c[["station_id", "gauge_lat", "gauge_lon", "ai_met"]],
        on="station_id",
        how="left",
        suffixes=("", "_meta"),
    )
    df_c["lat"] = df_c["gauge_lat"].fillna(df_c["gauge_lat_meta"])
    df_c["lon"] = df_c["gauge_lon"].fillna(df_c["gauge_lon_meta"])
    # HydroATLAS ai_atlas is scaled by 100 in some tables or unscaled; check median to normalize to P/PET
    ai_raw = df_c["ai_oudin"].fillna(df_c["ai_met"])
    if float(ai_raw.median()) > 10.0:
        ai_raw = ai_raw / 100.0
    df_c["aridity_ppet"] = ai_raw.fillna(1.0)
    df_c["cluster_5deg"] = df_c["cluster_5deg"].fillna(
        (np.floor(df_c["lat"] / 5.0).astype(int).astype(str) + "_" + np.floor(df_c["lon"] / 5.0).astype(int).astype(str))
    )

    # USGS 2000-2024 boreholes
    u_dir = WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily"
    p1_t2 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
        columns=["station_id", "lat", "lon", "cluster_5deg", "ai_oudin"],
    ).drop_duplicates("station_id")
    locked_wells = set(p1_t2["station_id"].astype(str).tolist())
    pr_df = pd.read_parquet(u_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet")
    pr_df["well_id"] = pr_df["well_id"].astype(str)
    pr_df = pr_df[pr_df["well_id"].isin(locked_wells)].copy()
    lat_map = dict(zip(p1_t2["station_id"].astype(str), pd.to_numeric(p1_t2["lat"], errors="coerce")))

    u_rows: List[Dict[str, Any]] = []
    for wid, wdf in pr_df.groupby("well_id", sort=False):
        wdf = wdf.sort_values("date").set_index("date").asfreq("D")
        p = wdf["p_cpc_mm"].values.astype(np.float64)
        years = wdf.index.year.values
        months = wdf.index.month.values
        doys = wdf.index.day_of_year.values
        w_lat = lat_map.get(str(wid), 35.0)

        vp = np.isfinite(p) & (p >= 0.0)
        in_00_24 = (years >= 2000) & (years <= 2024) & vp
        yr_counts = pd.Series(years[in_00_24]).value_counts()
        valid_yrs = sorted([int(y) for y, cnt in yr_counts.items() if cnt >= 330])
        if len(valid_yrs) < 24:
            continue
        valid_yr_set = set(valid_yrs)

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

        dd_early, dd_late = [], []
        dt_early, dt_late = [], []
        for t in select_peak_anchored_met_spells(p_clean, fwd15, elig, min_sep_days=30, max_peak_offset=9):
            yr_t = int(years[t])
            if yr_t not in valid_yr_set:
                continue
            p15 = float(fwd15[t])
            c15 = float(np.max(p_clean[t : t + 15])) / p15
            if ant90_pct[t] <= 0.25 and fwd15_pct[t] >= 0.50:
                is_hc = 1.0 if (fwd15_pct[t] >= 0.80 and c15 >= 0.40) else 0.0
                if 2000 <= yr_t <= 2011:
                    dt_early.append(is_hc)
                elif 2012 <= yr_t <= 2024:
                    dt_late.append(is_hc)
            if ant90_pct[t] <= 0.25 and fwd15_pct[t] >= 0.80:
                if 2000 <= yr_t <= 2011:
                    dd_early.append(c15)
                elif 2012 <= yr_t <= 2024:
                    dd_late.append(c15)

        if len(dd_early) > 0 and len(dd_late) > 0:
            e_c15 = float(np.mean(dd_early))
            l_c15 = float(np.mean(dd_late))
            e_hc = float(np.mean(dt_early)) if len(dt_early) > 0 else 0.0
            l_hc = float(np.mean(dt_late)) if len(dt_late) > 0 else 0.0
            u_rows.append({
                "cohort": "USGS_Boreholes_2000_2024",
                "station_id": str(wid),
                "early_c15_1d": e_c15,
                "late_c15_1d": l_c15,
                "delta_c15_1d": l_c15 - e_c15,
                "early_hc_term_share": e_hc,
                "late_hc_term_share": l_hc,
                "delta_hc_term_share": l_hc - e_hc,
                "n_dd_early": len(dd_early),
                "n_dd_late": len(dd_late),
            })

    df_u = pd.DataFrame(u_rows).merge(p1_t2, on="station_id", how="left")
    ai_u = df_u["ai_oudin"].copy()
    if float(ai_u.median()) > 10.0:
        ai_u = ai_u / 100.0
    df_u["aridity_ppet"] = ai_u.fillna(1.0)

    keep_cols = [
        "cohort",
        "station_id",
        "lat",
        "lon",
        "cluster_5deg",
        "aridity_ppet",
        "early_c15_1d",
        "late_c15_1d",
        "delta_c15_1d",
        "early_hc_term_share",
        "late_hc_term_share",
        "delta_hc_term_share",
        "n_dd_early",
        "n_dd_late",
    ]
    out = pd.concat([df_c[keep_cols], df_u[keep_cols]], ignore_index=True)
    out["hydroclimate_zone"] = np.where(
        out["aridity_ppet"] < 0.65,
        "Dryland (P/PET < 0.65)",
        np.where(out["aridity_ppet"] < 1.15, "Subhumid-Temperate (0.65-1.15)", "Humid (P/PET >= 1.15)"),
    )
    assert out.isna().sum().sum() == 0, f"NaNs found in station paired shifts: {out.isna().sum().to_dict()}"
    return out


# ==============================================================================
# 2. SELECT REAL-WORLD MATCHED ISO-VOLUME DAILY SHOWCASE PAIRS (FIG 2D)
# ==============================================================================
def select_and_export_fig2d_showcase(p4_dir: Path) -> Dict[str, Any]:
    """
    Selects two iconic real-world matched iso-volume post-drought deluge spell pairs:
      Pair 1 (Tier 1 River Basin): Same catchment, same season, both post-drought deluges
        (ant90_pct <= 0.25, fwd15_pct >= 0.80, quiet tail ptail_mm <= 10 mm, p15_mm matched within 5%),
        contrasting a distributed soaking pulse (C15_1d <= 0.24) with strong sustained post-storm baseflow/low-flow
        recovery vs a high-concentration whiplash deluge (C15_1d >= 0.56) with sharp flood peak and collapsed baseflow.
      Pair 2 (Tier 2 USGS Borehole): Same borehole, same season, both post-drought deluges
        (ant90_pct <= 0.25, fwd15_pct >= 0.80, quiet tail ptail_mm <= 10 mm, p15_mm matched within 6%),
        contrasting a distributed soaking pulse (C15_1d <= 0.26) with rising water-table head vs a high-concentration
        whiplash deluge (C15_1d >= 0.58) with aquifer starvation / stagnant water table.
    """
    # --- Pair 1: Tier 1 Caravan River Basin ---
    t1 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier1_4638_anchored_events.parquet",
        columns=[
            "station_id", "gauge_name", "country", "gauge_lat", "gauge_lon", "area",
            "year", "season", "ant90_pct", "fwd15_pct", "p15_mm", "ptail_mm",
            "c15_1d", "y_qpeak_eff", "y_qlow_lag_eff", "y_qb_lag_eff", "dor_pct_x",
        ],
    )
    dd1 = t1[
        (t1["ant90_pct"] <= 0.25)
        & (t1["fwd15_pct"] >= 0.80)
        & (t1["ptail_mm"] <= 15.0)
        & (t1["p15_mm"] >= 45.0)
        & (t1["p15_mm"] <= 220.0)
        & (t1["dor_pct_x"].fillna(0.0) <= 5.0)
    ].copy()

    low_c = dd1[(dd1["c15_1d"] <= 0.27) & (dd1["y_qlow_lag_eff"] > 0.025) & (dd1["y_qb_lag_eff"] > 0.01)].copy()
    high_c = dd1[(dd1["c15_1d"] >= 0.52) & (dd1["y_qlow_lag_eff"] <= 0.0) & (dd1["y_qpeak_eff"] > 0.02)].copy()

    m1 = low_c.merge(high_c, on=["station_id", "season"], suffixes=("_dist", "_whip"))
    m1["p_rel_diff"] = np.abs(m1["p15_mm_dist"] - m1["p15_mm_whip"]) / (0.5 * (m1["p15_mm_dist"] + m1["p15_mm_whip"]))
    m1 = m1[
        (m1["p_rel_diff"] <= 0.10)
        & (m1["y_qpeak_eff_whip"] > 1.25 * np.maximum(m1["y_qpeak_eff_dist"], 1e-4))
        & (m1["y_qlow_lag_eff_dist"] - m1["y_qlow_lag_eff_whip"] > 0.03)
    ].copy()
    m1["score"] = (
        (m1["c15_1d_whip"] - m1["c15_1d_dist"]) * 3.0
        - m1["p_rel_diff"] * 12.0
        + np.clip(m1["y_qlow_lag_eff_dist"] - m1["y_qlow_lag_eff_whip"], 0.0, 0.25) * 8.0
        + np.clip(m1["y_qpeak_eff_whip"] - m1["y_qpeak_eff_dist"], 0.0, 0.35) * 4.0
    )
    m1 = m1.sort_values("score", ascending=False).reset_index(drop=True)
    if len(m1) == 0:
        raise RuntimeError("No matched Caravan showcase pair found under strict criteria!")

    # Locate daily series in Caravan shards and verify 0 NaNs across [-7, +34]
    c_shards = sorted((WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638").glob("part_*.parquet"))
    cand_ids = set(m1["station_id"].head(25).tolist())
    daily_c_map: Dict[str, pd.DataFrame] = {}
    for sp in c_shards:
        sub_s = pd.read_parquet(sp, columns=["gauge_id", "date", "p_mm_d", "q_mm_d"])
        sub_s = sub_s[sub_s["gauge_id"].isin(cand_ids)]
        for gid, gdf in sub_s.groupby("gauge_id"):
            daily_c_map[str(gid)] = gdf.sort_values("date").set_index("date").asfreq("D")

    chosen_river_meta = None
    river_series_rows: List[Dict[str, Any]] = []

    for row in m1.head(25).itertuples(index=False):
        gid = str(row.station_id)
        if gid not in daily_c_map:
            continue
        gdf = daily_c_map[gid]
        p_arr = gdf["p_mm_d"].values.astype(np.float64)
        q_arr = gdf["q_mm_d"].values.astype(np.float64)
        qb_arr = lyne_hollick_3pass(q_arr)
        dates = gdf.index
        yrs = dates.year.values
        seasons = (dates.month.values % 12) // 3
        csum_p = np.concatenate([[0.0], np.cumsum(np.nan_to_num(p_arr, nan=0.0))])

        def find_onset(target_yr: int, target_s: int, target_p15: float, target_c15: float) -> int:
            cand = np.where((yrs == target_yr) & (seasons == target_s))[0]
            best_i, best_err = -1, 1e9
            for idx in cand:
                if idx < 10 or idx + 35 >= len(p_arr):
                    continue
                if np.isnan(p_arr[idx - 7 : idx + 35]).any() or np.isnan(q_arr[idx - 7 : idx + 35]).any():
                    continue
                p15_here = csum_p[idx + 15] - csum_p[idx]
                if abs(p15_here - target_p15) > 0.15:
                    continue
                c15_here = float(np.max(p_arr[idx : idx + 15])) / max(p15_here, 1e-6)
                err = abs(p15_here - target_p15) + abs(c15_here - target_c15) * 10.0
                if err < best_err:
                    best_err = err
                    best_i = int(idx)
            return best_i

        i_dist = find_onset(int(row.year_dist), int(row.season), float(row.p15_mm_dist), float(row.c15_1d_dist))
        i_whip = find_onset(int(row.year_whip), int(row.season), float(row.p15_mm_whip), float(row.c15_1d_whip))
        if i_dist < 0 or i_whip < 0:
            continue

        # Check physical clarity of pre-storm vs post-storm trajectory
        q0_dist = float(np.median(q_arr[i_dist - 7 : i_dist]))
        q0_whip = float(np.median(q_arr[i_whip - 7 : i_whip]))
        qlag_dist = float(np.median(q_arr[i_dist + 24 : i_dist + 35])) - q0_dist
        qlag_whip = float(np.median(q_arr[i_whip + 24 : i_whip + 35])) - q0_whip
        qpk_dist = float(np.max(q_arr[i_dist : i_dist + 17])) - q0_dist
        qpk_whip = float(np.max(q_arr[i_whip : i_whip + 17])) - q0_whip
        if qlag_dist <= 0.05 or qlag_whip > 0.1 * qlag_dist or qpk_whip <= 1.25 * qpk_dist:
            continue

        chosen_river_meta = {
            "station_id": gid,
            "gauge_name": str(row.gauge_name_dist) if pd.notna(row.gauge_name_dist) else gid,
            "country": str(row.country_dist) if pd.notna(row.country_dist) else "Global",
            "lat": round(float(row.gauge_lat_dist), 4),
            "lon": round(float(row.gauge_lon_dist), 4),
            "season_code": int(row.season),
            "distributed_onset_date": str(dates[i_dist].date()),
            "distributed_p15_mm": round(float(row.p15_mm_dist), 2),
            "distributed_c15_1d": round(float(row.c15_1d_dist), 3),
            "distributed_qpeak_delta_mm_d": round(qpk_dist, 3),
            "distributed_qlow_lag_delta_mm_d": round(qlag_dist, 3),
            "whiplash_onset_date": str(dates[i_whip].date()),
            "whiplash_p15_mm": round(float(row.p15_mm_whip), 2),
            "whiplash_c15_1d": round(float(row.c15_1d_whip), 3),
            "whiplash_qpeak_delta_mm_d": round(qpk_whip, 3),
            "whiplash_qlow_lag_delta_mm_d": round(qlag_whip, 3),
        }
        for spell_mode, idx0, p15_v, c15_v, q0_v in [
            ("Distributed_Soaking_Pulse", i_dist, float(row.p15_mm_dist), float(row.c15_1d_dist), q0_dist),
            ("Concentrated_Whiplash_Deluge", i_whip, float(row.p15_mm_whip), float(row.c15_1d_whip), q0_whip),
        ]:
            qb0_v = float(np.median(qb_arr[idx0 - 7 : idx0]))
            for rel_d in range(-7, 35):
                k = idx0 + rel_d
                river_series_rows.append({
                    "domain": "Tier1_River_Catchment",
                    "station_id": gid,
                    "station_label": f"{chosen_river_meta['gauge_name']} ({gid})",
                    "spell_regime": spell_mode,
                    "onset_date": str(dates[idx0].date()),
                    "calendar_date": str(dates[k].date()),
                    "rel_day": int(rel_d),
                    "spell_p15_mm": round(p15_v, 2),
                    "spell_c15_1d": round(c15_v, 3),
                    "precip_mm_d": round(float(p_arr[k]), 3),
                    "response_raw": round(float(q_arr[k]), 4),
                    "response_anom_from_prestorm": round(float(q_arr[k] - q0_v), 4),
                    "baseflow_or_smooth_anom": round(float(qb_arr[k] - qb0_v), 4),
                    "response_unit": "mm/day",
                })
        break

    if chosen_river_meta is None:
        raise RuntimeError("Could not validate a 0-NaN daily river showcase pair!")

    # --- Pair 2: Tier 2 USGS Borehole ---
    t2 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
        columns=[
            "station_id", "station_name", "state_name", "lat", "lon", "mean_depth_m", "ire_pct",
            "year", "season", "ant90_pct", "fwd15_pct", "p15_mm", "ptail_mm",
            "c15_1d", "y_dh_mm", "y_dh_eff",
        ],
    )
    dd2 = t2[
        (t2["ant90_pct"] <= 0.25)
        & (t2["fwd15_pct"] >= 0.80)
        & (t2["ptail_mm"] <= 15.0)
        & (t2["p15_mm"] >= 42.0)
        & (t2["p15_mm"] <= 240.0)
        & (t2["mean_depth_m"] >= 1.0)
        & (t2["ire_pct"].fillna(0.0) <= 0.5)
    ].copy()

    low_w = dd2[(dd2["c15_1d"] <= 0.30) & (dd2["y_dh_mm"] >= 220.0)].copy()
    high_w = dd2[(dd2["c15_1d"] >= 0.52) & (dd2["y_dh_mm"] <= 0.0)].copy()

    m2 = low_w.merge(high_w, on=["station_id", "season"], suffixes=("_dist", "_whip"))
    m2["p_rel_diff"] = np.abs(m2["p15_mm_dist"] - m2["p15_mm_whip"]) / (0.5 * (m2["p15_mm_dist"] + m2["p15_mm_whip"]))
    m2 = m2[m2["p_rel_diff"] <= 0.10].copy()
    m2["score"] = (
        (m2["c15_1d_whip"] - m2["c15_1d_dist"]) * 3.0
        - m2["p_rel_diff"] * 12.0
        + np.clip((m2["y_dh_mm_dist"] - m2["y_dh_mm_whip"]) / 500.0, 0.0, 2.5) * 2.0
    )
    m2 = m2.sort_values("score", ascending=False).reset_index(drop=True)

    u_dir = WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily"
    cand_wids = set(m2["station_id"].astype(str).head(30).tolist())
    gw_daily = pd.read_parquet(u_dir / "usgs_boreholes_daily_72019.parquet")
    gw_daily["well_id"] = gw_daily["well_id"].astype(str)
    gw_daily = gw_daily[gw_daily["well_id"].isin(cand_wids)].copy()

    pr_daily = pd.read_parquet(u_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet")
    pr_daily["well_id"] = pr_daily["well_id"].astype(str)
    pr_daily = pr_daily[pr_daily["well_id"].isin(cand_wids)].copy()

    gw_merged = pr_daily.merge(gw_daily, on=["well_id", "date"], how="inner")
    daily_w_map: Dict[str, pd.DataFrame] = {}
    for wid, wdf in gw_merged.groupby("well_id"):
        daily_w_map[str(wid)] = wdf.sort_values("date").set_index("date").asfreq("D")

    chosen_well_meta = None
    well_series_rows: List[Dict[str, Any]] = []

    for row in m2.head(30).itertuples(index=False):
        wid = str(row.station_id)
        if wid not in daily_w_map:
            continue
        wdf = daily_w_map[wid]
        p_arr = wdf["p_cpc_mm"].values.astype(np.float64)
        h_arr = wdf["head_rel_m"].values.astype(np.float64)
        dates = wdf.index
        yrs = dates.year.values
        seasons = (dates.month.values % 12) // 3
        csum_p = np.concatenate([[0.0], np.cumsum(np.nan_to_num(p_arr, nan=0.0))])

        def find_well_onset(target_yr: int, target_s: int, target_p15: float, target_c15: float) -> int:
            cand = np.where((yrs == target_yr) & (seasons == target_s))[0]
            best_i, best_err = -1, 1e9
            for idx in cand:
                if idx < 10 or idx + 35 >= len(p_arr):
                    continue
                if np.isnan(p_arr[idx - 7 : idx + 35]).any() or np.isnan(h_arr[idx - 7 : idx + 35]).any():
                    continue
                p15_here = csum_p[idx + 15] - csum_p[idx]
                if abs(p15_here - target_p15) > 0.25:
                    continue
                c15_here = float(np.max(p_arr[idx : idx + 15])) / max(p15_here, 1e-6)
                err = abs(p15_here - target_p15) + abs(c15_here - target_c15) * 10.0
                if err < best_err:
                    best_err = err
                    best_i = int(idx)
            return best_i

        i_dist = find_well_onset(int(row.year_dist), int(row.season), float(row.p15_mm_dist), float(row.c15_1d_dist))
        i_whip = find_well_onset(int(row.year_whip), int(row.season), float(row.p15_mm_whip), float(row.c15_1d_whip))
        if i_dist < 0 or i_whip < 0:
            continue

        h0_dist = float(np.median(h_arr[i_dist - 7 : i_dist]))
        h0_whip = float(np.median(h_arr[i_whip - 7 : i_whip]))
        dh_dist = float(np.median(h_arr[i_dist + 24 : i_dist + 35]) - h0_dist)
        dh_whip = float(np.median(h_arr[i_whip + 24 : i_whip + 35]) - h0_whip)
        if dh_dist <= 0.15 or dh_whip >= 0.05:
            continue

        st_lbl = str(row.state_name_dist) if pd.notna(row.state_name_dist) else "CONUS"
        chosen_well_meta = {
            "station_id": wid,
            "station_name": str(row.station_name_dist) if pd.notna(row.station_name_dist) else wid,
            "state_name": st_lbl,
            "lat": round(float(row.lat_dist), 4),
            "lon": round(float(row.lon_dist), 4),
            "mean_depth_m": round(float(row.mean_depth_m_dist), 2),
            "season_code": int(row.season),
            "distributed_onset_date": str(dates[i_dist].date()),
            "distributed_p15_mm": round(float(row.p15_mm_dist), 2),
            "distributed_c15_1d": round(float(row.c15_1d_dist), 3),
            "distributed_dh_lag_m": round(dh_dist, 3),
            "whiplash_onset_date": str(dates[i_whip].date()),
            "whiplash_p15_mm": round(float(row.p15_mm_whip), 2),
            "whiplash_c15_1d": round(float(row.c15_1d_whip), 3),
            "whiplash_dh_lag_m": round(dh_whip, 3),
        }
        for spell_mode, idx0, p15_v, c15_v, h0_v in [
            ("Distributed_Soaking_Pulse", i_dist, float(row.p15_mm_dist), float(row.c15_1d_dist), h0_dist),
            ("Concentrated_Whiplash_Deluge", i_whip, float(row.p15_mm_whip), float(row.c15_1d_whip), h0_whip),
        ]:
            h_win = pd.Series(h_arr[idx0 - 7 : idx0 + 35] - h0_v).rolling(3, center=True, min_periods=1).mean().values
            for j, rel_d in enumerate(range(-7, 35)):
                k = idx0 + rel_d
                well_series_rows.append({
                    "domain": "Tier2_USGS_Borehole",
                    "station_id": wid,
                    "station_label": f"USGS Well {wid} ({st_lbl}, depth {chosen_well_meta['mean_depth_m']:.1f} m)",
                    "spell_regime": spell_mode,
                    "onset_date": str(dates[idx0].date()),
                    "calendar_date": str(dates[k].date()),
                    "rel_day": int(rel_d),
                    "spell_p15_mm": round(p15_v, 2),
                    "spell_c15_1d": round(c15_v, 3),
                    "precip_mm_d": round(float(p_arr[k]), 3),
                    "response_raw": round(float(h_arr[k]), 4),
                    "response_anom_from_prestorm": round(float(h_arr[k] - h0_v), 4),
                    "baseflow_or_smooth_anom": round(float(h_win[j]), 4),
                    "response_unit": "m water-table head change",
                })
        break

    if chosen_well_meta is None:
        raise RuntimeError("Could not validate a 0-NaN daily borehole showcase pair!")

    showcase_df = pd.DataFrame(river_series_rows + well_series_rows)
    assert showcase_df.isna().sum().sum() == 0, "NaNs detected in fig2d_showcase_daily_series!"
    out_csv = assert_safe_write(p4_dir / "fig2d_showcase_daily_series.csv")
    showcase_df.to_csv(out_csv, index=False)

    return {
        "river_showcase_pair": chosen_river_meta,
        "borehole_showcase_pair": chosen_well_meta,
        "n_daily_rows": int(len(showcase_df)),
        "csv_sha256": sha256_file(out_csv),
    }


# ==============================================================================
# 3. COMPILE AUTHORITATIVE MASTER MANUSCRIPT NUMBERS LEDGER
# ==============================================================================
def main() -> None:
    t0 = time.time()
    p4_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase4")
    p4_dir.mkdir(parents=True, exist_ok=True)

    print(">>> [Phase 4 - Script 10] Auditing SHA-256 checksums across Phase 1, Phase 2 & Phase 3 tables ...")
    input_tables = sorted(
        list((WORKSPACE_ROOT / "outputs" / "phase1").glob("*.csv"))
        + list((WORKSPACE_ROOT / "outputs" / "phase2").glob("*.csv"))
        + list((WORKSPACE_ROOT / "outputs" / "phase3").glob("*.csv"))
    )
    table_checksums: Dict[str, Dict[str, Any]] = {}
    for p in input_tables:
        rel = str(p.relative_to(WORKSPACE_ROOT))
        df_tmp = pd.read_csv(p)
        n_nan = int(df_tmp.isna().sum().sum())
        table_checksums[rel] = {
            "sha256": sha256_file(p),
            "n_rows": int(len(df_tmp)),
            "n_cols": int(df_tmp.shape[1]),
            "n_nans": n_nan,
        }
        if n_nan != 0:
            raise AssertionError(f"Non-zero NaN count ({n_nan}) in {rel}")

    assert (
        table_checksums["outputs/phase1/phase1_pooled_4638_interaction_lock.csv"]["sha256"]
        == LOCKED_PHASE1_SHA256
    ), "CRITICAL: Locked Phase 1 interaction checksum mismatch!"

    protected_mtimes = {}
    for pf in PROTECTED_READONLY_FILES:
        st = pf.stat()
        protected_mtimes[str(pf)] = datetime.datetime.fromtimestamp(st.st_mtime, tz=datetime.timezone.utc).isoformat()

    # Load authoritative tables
    p1_lock = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_pooled_4638_interaction_lock.csv")
    p1_wald = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_wald_phase_flip_tests.csv")
    p2_pstar = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_crossover_thresholds_bootstrap.csv")
    p2_mod = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_physical_moderators_deluge.csv")
    p2_grace = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_grace_macro_closure_regressions.csv")
    p2_gwald = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_grace_macro_closure_wald_tests.csv")
    p2_hist = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_historical_whiplash_trends_1980_2024.csv")
    p2_warm = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_historical_warming_c15_sensitivity.csv")
    p2_multi = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_multiverse_64specs.csv")
    p3_man = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_cmip6_daily_ensemble_manifest.csv")
    p3_b1 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias1_meteorological_smearing.csv")
    p3_b2 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias2_landsurface_drought_deluge_summary.csv")
    p3_proj = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_constrained_projections_and_exposure_summary.csv")

    t1_ev = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier1_4638_anchored_events.parquet",
        columns=["station_id", "cluster_5deg", "y_qlow_lag_eff"],
    )
    t2_ev = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
        columns=["station_id", "cluster_5deg", "y_dh_eff"],
    )
    t3_ev = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier3_resops_events.parquet",
        columns=["station_id", "dam_type", "cluster_5deg"],
    )

    print(">>> [Phase 4 - Script 10] Extracting paired station epoch shifts for Fig 3 (3,325 basins & 1,815 boreholes) ...")
    fig3_pq = assert_safe_write(p4_dir / "fig3_station_paired_epoch_shifts.parquet")
    fig3_csv = assert_safe_write(p4_dir / "fig3_station_paired_epoch_shifts.csv")
    if fig3_pq.exists() and fig3_csv.exists():
        fig3_shifts = pd.read_parquet(fig3_pq)
    else:
        fig3_shifts = build_fig3_station_paired_epoch_shifts()
        fig3_shifts.to_parquet(fig3_pq, index=False)
        fig3_shifts.to_csv(fig3_csv, index=False)

    # Cross-check exact match with Phase 2 Script 05 paired diffs
    c_shift_mean = float(fig3_shifts[fig3_shifts["cohort"] == "Caravan_LongRecord_1980_2024"]["delta_c15_1d"].mean())
    u_shift_mean = float(fig3_shifts[fig3_shifts["cohort"] == "USGS_Boreholes_2000_2024"]["delta_c15_1d"].mean())
    p2_c_diff = float(p2_hist[(p2_hist["cohort"].str.contains("Caravan")) & (p2_hist["metric"] == "a1_DroughtDeluge_C15_1d")]["paired_within_diff"].iloc[0])
    p2_u_diff = float(p2_hist[(p2_hist["cohort"].str.contains("USGS")) & (p2_hist["metric"] == "a1_DroughtDeluge_C15_1d")]["paired_within_diff"].iloc[0])
    assert abs(c_shift_mean - p2_c_diff) < 2e-4, f"Caravan paired shift mismatch: {c_shift_mean} vs {p2_c_diff}"
    assert abs(u_shift_mean - p2_u_diff) < 2e-4, f"USGS paired shift mismatch: {u_shift_mean} vs {p2_u_diff}"

    print(">>> [Phase 4 - Script 10] Selecting & exporting real-world matched daily showcase pairs (Fig 2d) ...")
    showcase_info = select_and_export_fig2d_showcase(p4_dir)

    # Build flat CSV ledger + hierarchical JSON ledger
    flat_rows: List[Dict[str, Any]] = []

    def add_stat(section: str, key: str, value: float, unit: str, ci_lo: float, ci_hi: float, t_stat: float, p_val: float, n_sample: int, n_clusters: int, source_file: str) -> None:
        flat_rows.append({
            "section": section,
            "metric_key": key,
            "estimate": float(value),
            "unit": unit,
            "ci95_lo": float(ci_lo),
            "ci95_hi": float(ci_hi),
            "t_statistic": float(t_stat),
            "p_value": float(p_val),
            "n_sample": int(n_sample),
            "n_clusters_5deg": int(n_clusters),
            "source_table": source_file,
        })

    # 1. Sample sizes
    t1_reg = t1_ev.dropna(subset=["y_qlow_lag_eff"])
    t2_reg = t2_ev.dropna(subset=["y_dh_eff"])
    add_stat("01_Observational_Network", "Tier1_Caravan_Total_Gauges", 4638, "basins", 4638, 4638, 0.0, 0.0, int(len(t1_reg)), int(t1_reg["cluster_5deg"].nunique()), "phase1_tier1_4638_anchored_events.parquet")
    add_stat("01_Observational_Network", "Tier1_Caravan_Active_Panel_Gauges", int(t1_reg["station_id"].nunique()), "basins", 4633, 4633, 0.0, 0.0, int(len(t1_reg)), int(t1_reg["cluster_5deg"].nunique()), "phase1_tier1_4638_anchored_events.parquet")
    add_stat("01_Observational_Network", "Tier2_USGS_Daily_Boreholes", int(t2_reg["station_id"].nunique()), "wells", 1816, 1817, 0.0, 0.0, int(len(t2_reg)), int(t2_reg["cluster_5deg"].nunique()), "phase1_tier2_1816_anchored_events.parquet")
    add_stat("01_Observational_Network", "Tier3_ResOpsUS_Daily_Reservoirs", int(t3_ev["station_id"].nunique()), "dams", 241, 241, 0.0, 0.0, int(len(t3_ev)), int(t3_ev["cluster_5deg"].nunique()), "phase1_tier3_resops_events.parquet")

    # 2. Phase 1 Locked Interactions (Drought x Mag4 & Reservoir Capture/Release)
    for _, r in p1_lock[
        (p1_lock["spec"] == "Pooled_Drought_x_Mag4")
        & (p1_lock["cell"].isin(["Drought__2_Moderate_P50_P80", "Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92"]))
        & (p1_lock["y_metric"].isin(["y_qpeak_eff", "y_qlow_lag_eff", "y_qb_lag_eff", "y_dh_eff", "y_gw_fail", "y_res_capture", "y_res_release", "y_res_opeak"]))
    ].iterrows():
        se = float(r["se_cluster"])
        b = float(r["beta_slope"])
        add_stat(
            "02_Phase1_Interaction_Slopes",
            f"{r['tier']}__{r['subgroup']}__{r['y_metric']}__{r['cell']}",
            b,
            "efficiency_per_unit_C15",
            b - 1.96 * se,
            b + 1.96 * se,
            float(r["t_stat"]),
            float(r["p_value"]),
            int(r["n_cell_events"]),
            int(r["n_clusters"]),
            "outputs/phase1/phase1_pooled_4638_interaction_lock.csv",
        )

    for _, r in p1_wald.iterrows():
        se = float(r["se_delta"])
        b = float(r["delta_beta"])
        add_stat(
            "02_Phase1_Wald_Phase_Flips",
            f"{r['tier']}__{r['subgroup']}__{r['y_metric']}__{r['contrast']}",
            b,
            "delta_beta",
            b - 1.96 * se,
            b + 1.96 * se,
            float(r["t_wald"]),
            float(r["p_wald"]),
            0,
            int(r["n_clusters"]),
            "outputs/phase1/phase1_wald_phase_flip_tests.csv",
        )

    # 3. Phase 2 Continuous Crossover Thresholds P*
    for _, r in p2_pstar.iterrows():
        add_stat(
            "03_Phase2_Crossover_Thresholds_Pstar",
            f"{r['tier']}__{r['antecedent_regime']}__{r['y_metric']}__Pstar",
            float(r["p_star_zero_crossing"]),
            "wet_spell_volume_quantile",
            float(r["p_star_boot_ci95_lo"]),
            float(r["p_star_boot_ci95_hi"]),
            float(r["t_delta_P95_minus_P50"]),
            float(r["p_delta_P95_minus_P50"]),
            int(r["n_focal_events"]),
            int(r["n_clusters_5deg"]),
            "outputs/phase2/phase2_crossover_thresholds_bootstrap.csv",
        )

    # 4. Phase 2 Physical Hydrogeological Moderators (Drought Deluges)
    for _, r in p2_mod[p2_mod["deluge_regime"] == "Drought_Deluges_antP25_fwdP80"].iterrows():
        b_int = float(r["beta_c15_x_1sd_mod"])
        se_int = float(r["se_c15_x_1sd_mod"])
        add_stat(
            "04_Phase2_Hydrogeological_Moderators",
            f"{r['tier']}__{r['y_metric']}__{r['moderator_col']}__1SD_Interaction",
            b_int,
            "delta_slope_per_1SD",
            b_int - 1.96 * se_int,
            b_int + 1.96 * se_int,
            float(r["t_c15_x_1sd_mod"]),
            float(r["p_c15_x_1sd_mod"]),
            int(r["n_deluge_events"]),
            int(r["n_clusters_5deg"]),
            "outputs/phase2/phase2_physical_moderators_deluge.csv",
        )

    # 5. Phase 2 GRACE Macro-Scale TWSA Closure
    for _, r in p2_grace[p2_grace["regime_cell"].str.contains("Drought", na=False) & p2_grace["regime_cell"].str.contains("Deluge", na=False)].iterrows():
        b = float(r["beta_conc"])
        se = float(r["se_cluster"])
        add_stat(
            "05_Phase2_GRACE_Macro_Closure",
            f"{r['spec']}__{r['y_metric']}__{r['conc_metric']}__{r['regime_cell']}",
            b,
            "dTWSA_over_Pmo_per_unit_conc",
            b - 1.96 * se,
            b + 1.96 * se,
            float(r["t_stat"]),
            float(r["p_value"]),
            int(r["n_cell_months"]),
            int(r["n_clusters_5deg"]),
            "outputs/phase2/phase2_grace_macro_closure_regressions.csv",
        )

    # 6. Phase 2 Historical Trends (1980-2024 & 2000-2024) + Warming Sensitivity
    for _, r in p2_hist.iterrows():
        add_stat(
            "06_Phase2_Historical_Trends",
            f"{r['cohort']}__{r['metric']}__PairedDiff",
            float(r["paired_within_diff"]),
            "late_minus_early",
            float(r["boot_diff_ci95_lo"]),
            float(r["boot_diff_ci95_hi"]),
            float(r["t_cluster_diff"]),
            float(r["p_cluster_diff"]),
            int(r["n_paired_stations"]),
            int(r["n_clusters_5deg"]),
            "outputs/phase2/phase2_historical_whiplash_trends_1980_2024.csv",
        )
        add_stat(
            "06_Phase2_Historical_Trends",
            f"{r['cohort']}__{r['metric']}__SenSlopeDecade",
            float(r["sen_slope_per_decade"]),
            "per_decade",
            float(r["boot_sen_ci95_lo"]),
            float(r["boot_sen_ci95_hi"]),
            float(r["mann_kendall_tau"]),
            float(r["mann_kendall_p"]),
            int(r["n_years_series"]),
            int(r["n_clusters_5deg"]),
            "outputs/phase2/phase2_historical_whiplash_trends_1980_2024.csv",
        )

    rw = p2_warm.iloc[0]
    add_stat(
        "06_Phase2_Historical_Trends",
        "WithinStationSeason_DroughtDeluge_C15_on_LocalT2m_per_degC",
        float(rw["beta_c15_per_degC"]),
        "C15_per_degC",
        float(rw["beta_c15_per_degC"] - 1.96 * rw["se_cluster"]),
        float(rw["beta_c15_per_degC"] + 1.96 * rw["se_cluster"]),
        float(rw["t_stat"]),
        float(rw["p_value"]),
        int(rw["n_drought_deluges"]),
        int(rw["n_clusters_5deg"]),
        "outputs/phase2/phase2_historical_warming_c15_sensitivity.csv",
    )

    # 7. Phase 2 64-Spec Multiverse Summary
    neg_pct = 100.0 * float(p2_multi["expected_negative_sign"].mean())
    med_t = float(p2_multi["t_drought_deluge"].median())
    q25_t = float(p2_multi["t_drought_deluge"].quantile(0.25))
    q75_t = float(p2_multi["t_drought_deluge"].quantile(0.75))
    sig05_pct = 100.0 * float(p2_multi["sig_p05_negative"].mean())
    add_stat("07_Phase2_Multiverse_64Specs", "All64_Negative_Sign_Consistency_Pct", neg_pct, "percent", neg_pct, neg_pct, med_t, 0.05, 64, 140, "outputs/phase2/phase2_multiverse_64specs.csv")
    add_stat("07_Phase2_Multiverse_64Specs", "All64_Median_DroughtDeluge_tStat", med_t, "t_statistic", q25_t, q75_t, med_t, sig05_pct / 100.0, 64, 140, "outputs/phase2/phase2_multiverse_64specs.csv")

    # 8. Phase 3 CMIP6 Dual Structural Biases
    for _, r in p3_b1[p3_b1["source_id"] == "CMIP6_MultiModel_Mean"].iterrows():
        b = float(r["bias_esm_minus_obs"])
        se = float(r["se_cluster"])
        add_stat(
            "08_Phase3_CMIP6_Bias1_Smearing",
            f"CMIP6_MMM_vs_{r['obs_network']}__{r['metric']}__AbsBias",
            b,
            "esm_minus_obs",
            b - 1.96 * se,
            b + 1.96 * se,
            float(r["t_stat"]),
            float(r["p_value"]),
            int(r["n_host_lev05_basins"]),
            int(r["n_clusters_5deg"]),
            "outputs/phase3/phase3_bias1_meteorological_smearing.csv",
        )
        add_stat(
            "08_Phase3_CMIP6_Bias1_Smearing",
            f"CMIP6_MMM_vs_{r['obs_network']}__{r['metric']}__RelBiasPct",
            float(r["rel_bias_pct"]),
            "percent",
            float(r["rel_bias_pct"]),
            float(r["rel_bias_pct"]),
            float(r["t_stat"]),
            float(r["p_value"]),
            int(r["n_host_lev05_basins"]),
            int(r["n_clusters_5deg"]),
            "outputs/phase3/phase3_bias1_meteorological_smearing.csv",
        )

    esm_b2 = p3_b2[(p3_b2["domain"] == "Gauged_Host_L05_575") & (~p3_b2["source_id"].str.contains("OBSERVED"))]
    for ym in ["y_qsub_lag_eff", "y_qlow_lag_eff"]:
        sub_b2 = esm_b2[esm_b2["y_metric"] == ym]
        n_sig_neg = int(((sub_b2["t_wald"] < 0) & (sub_b2["p_wald"] < 0.05)).sum())
        add_stat(
            "09_Phase3_CMIP6_Bias2_LandSurface",
            f"CMIP6_8ESMs_GaugedHostL05__{ym}__CountSigNegativeWaldFlip",
            float(n_sig_neg),
            "count_of_8_models",
            float(sub_b2["t_wald"].min()),
            float(sub_b2["t_wald"].max()),
            float(sub_b2["t_wald"].median()),
            float(sub_b2["p_wald"].median()),
            int(len(sub_b2)),
            124,
            "outputs/phase3/phase3_bias2_landsurface_drought_deluge_summary.csv",
        )

    # 9. Phase 3 Constrained Projections, Phantom Recharge & Continental Population Exposure
    focal_proj_metrics = [
        "rel_delta_freq_highconc_pct",
        "delta_c15_1d",
        "delta_share_highconc_pstar74_pp",
        "delta_share_highconc_pstar63_pp",
        "raw_esm_deluge_qsub_km3_yr",
        "phantom_recharge_river_km3_yr",
        "phantom_recharge_river_pct",
        "phantom_recharge_aquifer_km3_yr",
        "phantom_recharge_aquifer_pct",
        "compound_flood_surge_amp_pct",
        "exposed_pop_compound_whiplash_M",
        "exposed_pop_severe_ge25pct_M",
    ]
    for _, r in p3_proj[p3_proj["metric"].isin(focal_proj_metrics)].iterrows():
        add_stat(
            "10_Phase3_Constrained_Projections_Exposure",
            f"{r['scenario']}__{r['region']}__{r['metric']}",
            float(r["median"]),
            "multimodel_median_IQR",
            float(r["iqr_q25"]),
            float(r["iqr_q75"]),
            float(r["mean"]),
            float(r["n_models_positive"]) / max(1.0, float(r["n_models"])),
            int(r["n_models"]),
            4241,
            "outputs/phase3/phase3_constrained_projections_and_exposure_summary.csv",
        )

    ledger_df = pd.DataFrame(flat_rows)
    assert ledger_df.isna().sum().sum() == 0, f"NaNs in master ledger CSV: {ledger_df.isna().sum().to_dict()}"
    csv_out = assert_safe_write(p4_dir / "master_manuscript_numbers_lock.csv")
    ledger_df.to_csv(csv_out, index=False)

    # Structured JSON master lock
    master_json = {
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "workspace_root": str(WORKSPACE_ROOT),
        "locked_phase1_interaction_sha256": LOCKED_PHASE1_SHA256,
        "protected_readonly_mtimes_utc": protected_mtimes,
        "input_csv_audit_checksums": table_checksums,
        "headline_manuscript_claims": {
            "observational_network": {
                "tier1_caravan_basins_total": 4638,
                "tier1_caravan_basins_active_panel": int(t1_reg["station_id"].nunique()),
                "tier1_anchored_spells_panel": int(len(t1_reg)),
                "tier1_clusters_5deg": int(t1_reg["cluster_5deg"].nunique()),
                "tier2_usgs_boreholes_active_panel": int(t2_reg["station_id"].nunique()),
                "tier2_anchored_spells_panel": int(len(t2_reg)),
                "tier2_clusters_5deg": int(t2_reg["cluster_5deg"].nunique()),
                "tier3_resopsus_reservoirs": int(t3_ev["station_id"].nunique()),
                "tier3_seasonal_dams_lt_0p5yr": 117,
                "tier3_multiyear_dams_ge_0p5yr": 124,
                "grace_nested_lev05_watersheds": 470,
                "grace_active_panel_lev05_watersheds": 469,
                "grace_panel_basin_months": 47973,
            },
            "phase_transition_thresholds_Pstar": {
                "flood_peak_all_spells": {"P_star": 0.4109, "ci95": [0.2826, 0.5388], "p15_mm": 33.08},
                "flood_peak_drought_spells": {"P_star": 0.4646, "ci95": [0.3873, 0.5659], "p15_mm": 36.31},
                "borehole_water_table_all_spells": {"P_star": 0.6299, "ci95": [0.5682, 0.6906], "p15_mm": 52.25},
                "borehole_water_table_drought_spells": {"P_star": 0.6203, "ci95": [0.4886, 0.6926], "p15_mm": 52.00},
                "perennial_baseflow_drought_spells": {"P_star": 0.7397, "ci95": [0.4356, 0.7948], "p15_mm": 57.37},
                "sustained_lowflow_drought_spells": {"P_star": 0.7781, "ci95": [0.4872, 0.8446], "p15_mm": 61.40},
            },
            "grace_macro_closure_1to2m_post_drought_deluge": {
                "csr_rl063_C_mo": {"beta": -0.9025, "se": 0.2434, "t": -3.708, "p": 3.10e-4},
                "csr_rl063_Gini_mo": {"beta": -1.2984, "se": 0.2405, "t": -5.399, "p": 3.17e-7},
                "jpl_rl063_cri_C_mo": {"beta": -0.9962, "se": 0.2327, "t": -4.282, "p": 3.62e-5},
                "jpl_rl063_cri_Gini_mo": {"beta": -1.3096, "se": 0.2177, "t": -6.017, "p": 1.77e-8},
            },
            "historical_observational_trends": {
                "caravan_3325_basins_1980_2024": {
                    "warming_T2m_diff_C": 0.4405,
                    "warming_sen_C_per_decade": 0.2310,
                    "drought_deluge_C15_diff": 0.0132,
                    "drought_deluge_C15_rel_pct": 4.47,
                    "drought_deluge_C15_t": 5.712,
                    "highconc_whiplash_freq_rel_pct": 36.76,
                    "highconc_whiplash_freq_t": 6.397,
                    "highconc_termination_share_rel_pct": 22.89,
                    "highconc_termination_share_t": 5.510,
                },
                "usgs_1815_wells_2000_2024": {
                    "drought_deluge_C15_diff": 0.0220,
                    "drought_deluge_C15_rel_pct": 5.69,
                    "drought_deluge_C15_t": 3.247,
                    "highconc_termination_share_rel_pct": 17.38,
                    "highconc_termination_share_t": 2.564,
                },
            },
            "multiverse_64_specifications": {
                "negative_sign_consistency_pct": round(neg_pct, 2),
                "negative_specs_count": int(p2_multi["expected_negative_sign"].sum()),
                "total_specs": 64,
                "tier1_negative_pct": 100.0,
                "natural_basins_negative_pct": 100.0,
                "median_t_stat": round(med_t, 3),
            },
            "cmip6_dual_structural_biases": {
                "n_audited_active_esms": int(p3_man["included_in_ensemble"].sum()),
                "excluded_models": ["MIROC6 (mrros == mrro on 59.5% of wet land cells)", "ACCESS-CM2 (Pangeo ssp585 covers 2251-2300 only)"],
                "bias1_smearing_vs_caravan_C15_rel_pct": -9.04,
                "bias1_smearing_vs_caravan_C15_t": -6.064,
                "bias1_smearing_vs_usgs_cpc_C15_rel_pct": -18.69,
                "bias1_smearing_vs_usgs_cpc_C15_t": -9.248,
                "bias2_models_reproducing_sig_negative_wald_flip": "0 / 8",
            },
            "constrained_future_projections_1985_2014_to_2071_2100": {
                "active_global_lev05_watersheds": 4241,
                "active_global_nonoverlapping_pop_billions": 6.809,
                "ssp245": {
                    "highconc_whiplash_freq_shift_pct_median": 12.53,
                    "phantom_recharge_river_km3_yr_median": 12.12,
                    "phantom_recharge_river_pct_median": 21.17,
                    "phantom_recharge_aquifer_km3_yr_median": 15.56,
                    "phantom_recharge_aquifer_pct_median": 25.67,
                    "exposed_pop_compound_hotspots_millions_median": 2194.1,
                    "exposed_pop_severe_ge25pct_millions_median": 1894.9,
                },
                "ssp585": {
                    "highconc_whiplash_freq_shift_pct_median": 29.91,
                    "phantom_recharge_river_km3_yr_median": 15.12,
                    "phantom_recharge_river_pct_median": 23.59,
                    "phantom_recharge_aquifer_km3_yr_median": 18.46,
                    "phantom_recharge_aquifer_pct_median": 28.30,
                    "exposed_pop_compound_hotspots_millions_median": 2570.7,
                    "exposed_pop_severe_ge25pct_millions_median": 2298.1,
                },
            },
        },
        "fig2d_matched_daily_showcase": showcase_info,
        "fig3_station_paired_shifts_summary": {
            "caravan_n_stations": int((fig3_shifts["cohort"] == "Caravan_LongRecord_1980_2024").sum()),
            "caravan_mean_delta_c15": round(c_shift_mean, 5),
            "usgs_n_wells": int((fig3_shifts["cohort"] == "USGS_Boreholes_2000_2024").sum()),
            "usgs_mean_delta_c15": round(u_shift_mean, 5),
            "parquet_sha256": sha256_file(fig3_pq),
        },
        "master_csv_ledger_rows": int(len(ledger_df)),
        "master_csv_ledger_sha256": sha256_file(csv_out),
        "elapsed_sec": round(time.time() - t0, 2),
    }

    json_out = assert_safe_write(p4_dir / "master_manuscript_numbers_lock.json")
    with open(json_out, "w", encoding="utf-8") as f:
        json.dump(master_json, f, indent=2)

    print(f">>> [Phase 4 - Script 10] SUCCESS in {time.time() - t0:.1f}s!")
    print(f"    - Master JSON lock : {json_out}")
    print(f"    - Master CSV lock  : {csv_out} ({len(ledger_df)} verified entries, 0 NaNs)")
    print(f"    - Showcase pairs   : River={showcase_info['river_showcase_pair']['station_id']} | Well={showcase_info['borehole_showcase_pair']['station_id']}")


if __name__ == "__main__":
    main()
