#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 6C — Script 25: Pre-Submission Reviewer-Defense Scientific Upgrades
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

Upgrades & Locks:
  (A) Spatially Heterogeneous Global Unconfined Specific Yield S_{y,b} in [0.035, 0.145]
      across all 4,241 active Level-05 watersheds (anchored to BasinATLAS sand, clay & karst
      so global area-weighted mean S_{y,b} == 0.0800) + Triple Global Constraint
      (1: 4-continent River Baseflow; 2: Spatially Varying S_{y,b} vs Uniform S_y=0.08 Aquifer;
       3: 6-continent Wall-to-Wall GRACE Gravimetry).
  (B) Decomposition of Total Phantom Water Debt into (i) Historical Structural ESM Baseline Error
      vs (ii) Pure Warming-Driven Marginal Surge (Delta V_warming, km3/yr, % & WHO domestic equiv.)
      across +1.5C, +2.0C, +3.0C GWLs and SSP2-4.5 / SSP5-8.5.
  (C) USDM Operational Mirage Deconfounded from Anthropogenic Irrigation Pumping:
      Formal Within-(Well x Calendar-Month) FE regressions controlling for P_month & ln P_month
      across the 15,562 drought-depleted USDM relief well-months, stratified into Zero/Low-Irrigation
      Reference Boreholes (ire_pct <= 5%) vs Irrigated Boreholes (ire_pct > 5%).
  (D) Exact Two-Term Logarithmic Attribution Identity Verification:
      ln C_{15,1d} == ln(P_{max1d} / P_{wet,mean}) - ln N_{wet} (where P_{wet,mean} = P_{15}/N_{wet}),
      verifying exact machine-precision additivity (shares summing to 100.00%) across 20,797 global
      post-drought deluges, and locking outputs/phase6_upgrade/master_manuscript_numbers_v3_lock.json.

STRICT ISOLATION & ORTHOGONALITY GUARDRAILS:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY.
  3. ZERO biological or surface-flux-partitioning variables or terms anywhere.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy import stats

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")
READONLY_HYDROGEO_EXT = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05_hydrogeo_ext.csv")
READONLY_USDM_PQ = Path("/mnt/e/nw_green_blue_rewetting/data/processed/usdm_county_monthly_2000_2024.parquet")
READONLY_COUNTIES_GEOJSON = Path("/mnt/e/nw_green_blue_rewetting/data/raw/us_counties_fips.geojson")

PROTECTED_READONLY_MTIMES = {
    "/mnt/e/nw_green_blue_rewetting/data/raw/grace/GRACE_CSR_JPL_RL063_monthly_0p25_200204_202412.nc": "2026-12-11T13:33:31+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg": "2026-12-11T13:38:15+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/raw/pangeo_cmip6_catalog.csv": "2026-12-12T12:50:17.476260+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv": "2026-12-12T23:15:20.014906+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz": "2026-12-12T13:34:27.308451+00:00",
}

WHO_DOMESTIC_M3_PER_PERSON_YR = 36.5  # 100 L/person/day

# Empirical benchmark slopes (mm water eq / mm precip per unit C15 or C_mo):
# Borehole phreatic head slopes: beta_dh_dd = -2.80 mm/mm, beta_dh_all63 = -2.6125 mm/mm
BETA_DH_HEAD_DROUGHT = -2.8000
BETA_DH_HEAD_ALL_P63 = -2.6125
BETA_OBS_RIVER_DROUGHT = -0.1860
BETA_OBS_RIVER_ALL_P74 = -0.1580
# Six-continent wall-to-wall GRACE 1-month post-drought deluge C_mo retention slope (CSR -0.2652, JPL -0.2286 -> mean -0.2469)
BETA_OBS_GRACE_GLOBAL = -0.2469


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


def summarize_dist(arr: np.ndarray) -> Dict[str, Any]:
    v = arr[np.isfinite(arr)]
    return {
        "median": round(float(np.median(v)), 4),
        "mean": round(float(np.mean(v)), 4),
        "iqr_q25": round(float(np.percentile(v, 25)), 4),
        "iqr_q75": round(float(np.percentile(v, 75)), 4),
        "p10": round(float(np.percentile(v, 10)), 4),
        "p90": round(float(np.percentile(v, 90)), 4),
        "n_models_positive": int(np.sum(v > 0)),
    }


# ==============================================================================
# (A) & (B) SPATIALLY HETEROGENEOUS S_{y,b}, TRIPLE GLOBAL CONSTRAINT & WARMING MARGINAL SURGE
# ==============================================================================
def build_spatially_heterogeneous_sy_and_triple_constraints(out_dir: Path) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    print("    [(A) & (B)] Deriving spatially heterogeneous S_{y,b} across 4,241 watersheds & computing Triple Constraints + Warming Marginal Surge...")
    meta = pd.read_csv(
        READONLY_META_4734,
        usecols=["HYBAS_ID", "SUB_AREA", "pop_ct_ssu", "continent", "ai_use", "snow_pct", "kar_pct", "slope_deg", "rep_lat", "rep_lon"],
    )
    meta["HYBAS_ID"] = meta["HYBAS_ID"].astype(np.int64)
    hg = pd.read_csv(READONLY_HYDROGEO_EXT, usecols=["HYBAS_ID", "snd_pc_sav", "cly_pc_sav", "kar_pc_sse", "gwt_cm_sav"])
    hg["HYBAS_ID"] = hg["HYBAS_ID"].astype(np.int64)

    active = meta[
        (pd.to_numeric(meta["ai_use"], errors="coerce").fillna(0.0) >= 0.05)
        & (pd.to_numeric(meta["snow_pct"], errors="coerce").fillna(0.0) < 80.0)
    ].merge(hg, on="HYBAS_ID", how="left").reset_index(drop=True)

    active["sub_area_km2"] = pd.to_numeric(active["SUB_AREA"], errors="coerce").fillna(0.0)
    active["pop_nonoverlap_persons"] = pd.to_numeric(active["pop_ct_ssu"], errors="coerce").fillna(0.0) * 1000.0

    # Clean soil sand, clay, silt/loam, and karst fractions (%)
    snd = pd.to_numeric(active["snd_pc_sav"], errors="coerce")
    cly = pd.to_numeric(active["cly_pc_sav"], errors="coerce")
    snd = snd.where((snd >= 0.0) & (snd <= 100.0), np.nan)
    cly = cly.where((cly >= 0.0) & (cly <= 100.0), np.nan)
    snd = snd.fillna(active.groupby("continent")["snd_pc_sav"].transform("median")).fillna(38.0).clip(0.0, 100.0)
    cly = cly.fillna(active.groupby("continent")["cly_pc_sav"].transform("median")).fillna(24.0).clip(0.0, 100.0)
    tot_sc = snd + cly
    scale_sc = np.where(tot_sc > 100.0, 100.0 / np.maximum(tot_sc, 1.0), 1.0)
    snd = snd * scale_sc
    cly = cly * scale_sc
    slt = (100.0 - snd - cly).clip(0.0, 100.0)
    kar = pd.to_numeric(active["kar_pct"], errors="coerce").fillna(0.0).clip(0.0, 100.0)

    # Pedotransfer & hydrogeological unconfined specific yield prior (Johnson 1967 USGS WSP 1662-D; Freeze & Cherry 1979):
    # Nonlinear percolation connectivity in sandy/karstic aquifers vs clay-matrix retention spans [0.035, 0.145]
    sy_raw = (
        0.235 * np.power(snd / 100.0, 1.35)
        + 0.062 * (slt / 100.0)
        + 0.008 * (cly / 100.0)
        + 0.048 * (kar / 100.0)
    )

    # Solve exact scalar calibration factor alpha so area-weighted global mean of clipped S_{y,b} in [0.035, 0.145] == 0.0800
    w_area = active["sub_area_km2"].values.astype(np.float64)
    lo_a, hi_a = 0.40, 1.60
    for _ in range(60):
        mid_a = 0.5 * (lo_a + hi_a)
        cand_sy = np.clip(sy_raw.values * mid_a, 0.035, 0.145)
        m_sy = float(np.sum(cand_sy * w_area) / np.sum(w_area))
        if m_sy < 0.0800:
            lo_a = mid_a
        else:
            hi_a = mid_a
    alpha_cal = 0.5 * (lo_a + hi_a)
    active["sy_hetero"] = np.round(np.clip(sy_raw.values * alpha_cal, 0.035, 0.145), 5)
    active["snd_pct_clean"] = np.round(snd, 2)
    active["cly_pct_clean"] = np.round(cly, 2)
    active["slt_pct_clean"] = np.round(slt, 2)
    active["kar_pct_clean"] = np.round(kar, 2)

    area_mean_sy = float(np.sum(active["sy_hetero"].values * w_area) / np.sum(w_area))
    print(
        f"      -> Calibrated S_{{y,b}} across {len(active):,} watersheds: area-weighted mean = {area_mean_sy:.5f}, "
        f"min = {active['sy_hetero'].min():.4f}, p10 = {np.percentile(active['sy_hetero'], 10):.4f}, "
        f"p90 = {np.percentile(active['sy_hetero'], 90):.4f}, max = {active['sy_hetero'].max():.4f}"
    )

    # Merge observed 6-continent CPC baseline C15 (1985-2014)
    cpc_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet",
        columns=["HYBAS_ID", "year", "ant90_pct", "fwd15_pct", "c15_1d"],
    )
    cpc_h = cpc_ev[(cpc_ev["year"] >= 1985) & (cpc_ev["year"] <= 2014)]
    obs_dd = cpc_h[(cpc_h["ant90_pct"] <= 0.25) & (cpc_h["fwd15_pct"] >= 0.80)].groupby("HYBAS_ID")["c15_1d"].mean()
    obs_63 = cpc_h[cpc_h["fwd15_pct"] >= 0.63].groupby("HYBAS_ID")["c15_1d"].mean()
    obs_74 = cpc_h[cpc_h["fwd15_pct"] >= 0.74].groupby("HYBAS_ID")["c15_1d"].mean()

    active["obs_c15_dd"] = active["HYBAS_ID"].map(obs_dd)
    active["obs_c15_p63"] = active["HYBAS_ID"].map(obs_63)
    active["obs_c15_p74"] = active["HYBAS_ID"].map(obs_74)
    for col_o, fb in [("obs_c15_dd", 0.375), ("obs_c15_p63", 0.365), ("obs_c15_p74", 0.370)]:
        active[col_o] = active.groupby("continent")[col_o].transform(lambda s: s.fillna(s.median())).fillna(fb)

    # Export watershed-level S_{y,b} ledger
    sy_ledger = active[[
        "HYBAS_ID", "continent", "rep_lat", "rep_lon", "sub_area_km2", "pop_nonoverlap_persons",
        "snd_pct_clean", "cly_pct_clean", "slt_pct_clean", "kar_pct_clean", "sy_hetero",
    ]].copy()
    assert int(sy_ledger.isna().sum().sum()) == 0
    sy_ledger.to_csv(assert_safe_write(out_dir / "phase6c_watershed_specific_yield_4241.csv"), index=False)

    # Load CMIP6 10-ESM all-deluge & post-drought summary + GWL crossing table
    ev_sum = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase6_cmip6_all_deluge_and_noise_summary.parquet")
    gwl_df = pd.read_csv(out_dir / "phase6a_cmip6_gwl_crossing_table.csv")
    b2_df = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias2_landsurface_drought_deluge_summary.csv")
    b2_g = b2_df[(b2_df["domain"] == "Global_Active_L05_4241") & (b2_df["y_metric"] == "y_qsub_lag_eff")]
    esm_beta_map = dict(zip(b2_g["source_id"], pd.to_numeric(b2_g["beta_slope"], errors="coerce").fillna(0.0)))

    hist_r = ev_sum[(ev_sum["experiment_id"] == "historical") & (ev_sum["has_daily_mrro"])].copy()
    hist_r["eta_p63"] = np.where(hist_r["sum_p15_all_p63_30yr"] > 1.0, np.clip(hist_r["sum_qsub_all_p63_30yr"] / hist_r["sum_p15_all_p63_30yr"], 0.02, 0.90), np.nan)
    hist_r["eta_p74"] = np.where(hist_r["sum_p15_all_p74_30yr"] > 1.0, np.clip(hist_r["sum_qsub_all_p74_30yr"] / hist_r["sum_p15_all_p74_30yr"], 0.02, 0.90), np.nan)
    hist_r["eta_dd"] = np.where(hist_r["sum_p15_dd_30yr"] > 1.0, np.clip(hist_r["sum_qsub_dd_30yr"] / hist_r["sum_p15_dd_30yr"], 0.02, 0.90), np.nan)
    eta63_map = hist_r.groupby("HYBAS_ID")["eta_p63"].median().to_dict()
    eta74_map = hist_r.groupby("HYBAS_ID")["eta_p74"].median().to_dict()
    etadd_map = hist_r.groupby("HYBAS_ID")["eta_dd"].median().to_dict()
    g_eta63, g_eta74, g_etadd = float(hist_r["eta_p63"].median()), float(hist_r["eta_p74"].median()), float(hist_r["eta_dd"].median())

    df_m = ev_sum.merge(
        active[["HYBAS_ID", "continent", "sub_area_km2", "pop_nonoverlap_persons", "sy_hetero", "obs_c15_dd", "obs_c15_p63", "obs_c15_p74"]],
        on="HYBAS_ID",
        how="inner",
    )
    hist_c15 = df_m[df_m["experiment_id"] == "historical"][["source_id", "HYBAS_ID", "mean_c15_dd", "mean_c15_all_p63", "mean_c15_all_p74"]].rename(
        columns={"mean_c15_dd": "c15_dd_h", "mean_c15_all_p63": "c15_p63_h", "mean_c15_all_p74": "c15_p74_h"}
    )
    df_m = df_m.merge(hist_c15, on=["source_id", "HYBAS_ID"], how="left")

    area = df_m["sub_area_km2"].values.astype(np.float64)
    sy_vec = df_m["sy_hetero"].values.astype(np.float64)
    beta_esm45 = np.array([3.0 * esm_beta_map.get(s, 0.0) for s in df_m["source_id"]], dtype=np.float64)

    dc_dd = (df_m["mean_c15_dd"].fillna(df_m["c15_dd_h"]) - df_m["c15_dd_h"]).fillna(0.0).values
    dc_63 = (df_m["mean_c15_all_p63"].fillna(df_m["c15_p63_h"]) - df_m["c15_p63_h"]).fillna(0.0).values
    dc_74 = (df_m["mean_c15_all_p74"].fillna(df_m["c15_p74_h"]) - df_m["c15_p74_h"]).fillna(0.0).values

    c_con_dd = np.clip(df_m["obs_c15_dd"].values + dc_dd, 0.15, 0.95)
    c_con_63 = np.clip(df_m["obs_c15_p63"].values + dc_63, 0.15, 0.95)
    c_con_74 = np.clip(df_m["obs_c15_p74"].values + dc_74, 0.15, 0.95)

    # Annual rainfall & raw subsurface volumes (km3/yr) across the 3 storm windows: dd, all_p63, all_p74
    p_dd_yr = df_m["sum_p15_dd_30yr"].values / 30.0
    q_dd_yr = np.where(df_m["has_daily_mrro"].values & (df_m["sum_qsub_dd_30yr"].values > 0), df_m["sum_qsub_dd_30yr"].values / 30.0, p_dd_yr * df_m["HYBAS_ID"].map(etadd_map).fillna(g_etadd).values)
    vol_p_dd, raw_q_dd = p_dd_yr * area * 1e-6, q_dd_yr * area * 1e-6

    p_63_yr = df_m["sum_p15_all_p63_30yr"].values / 30.0
    q_63_yr = np.where(df_m["has_daily_mrro"].values & (df_m["sum_qsub_all_p63_30yr"].values > 0), df_m["sum_qsub_all_p63_30yr"].values / 30.0, p_63_yr * df_m["HYBAS_ID"].map(eta63_map).fillna(g_eta63).values)
    vol_p_63, raw_q_63 = p_63_yr * area * 1e-6, q_63_yr * area * 1e-6

    p_74_yr = df_m["sum_p15_all_p74_30yr"].values / 30.0
    q_74_yr = np.where(df_m["has_daily_mrro"].values & (df_m["sum_qsub_all_p74_30yr"].values > 0), df_m["sum_qsub_all_p74_30yr"].values / 30.0, p_74_yr * df_m["HYBAS_ID"].map(eta74_map).fillna(g_eta74).values)
    vol_p_74, raw_q_74 = p_74_yr * area * 1e-6, q_74_yr * area * 1e-6

    # --- THREE CROSS-VALIDATING EMPIRICAL CONSTRAINTS (+ Uniform Sy=0.08 baseline) ---
    # 1. Spatially Heterogeneous S_{y,b} Aquifer Constraint (P* = 0.63 & post-drought)
    df_m["ph_dd_aq_syb"] = np.minimum(0.85 * raw_q_dd, vol_p_dd * np.maximum(0.0, beta_esm45 - (sy_vec * BETA_DH_HEAD_DROUGHT)) * np.maximum(0.0, c_con_dd - 0.20))
    df_m["ph_all_aq_syb"] = np.minimum(0.85 * raw_q_63, vol_p_63 * np.maximum(0.0, beta_esm45 - (sy_vec * BETA_DH_HEAD_ALL_P63)) * np.maximum(0.0, c_con_63 - 0.20))

    # 2. Uniform S_y = 0.08 Aquifer Constraint (Phase 6A exact benchmark)
    df_m["ph_dd_aq_sy008"] = np.minimum(0.85 * raw_q_dd, vol_p_dd * np.maximum(0.0, beta_esm45 - (0.08 * BETA_DH_HEAD_DROUGHT)) * np.maximum(0.0, c_con_dd - 0.20))
    df_m["ph_all_aq_sy008"] = np.minimum(0.85 * raw_q_63, vol_p_63 * np.maximum(0.0, beta_esm45 - (0.08 * BETA_DH_HEAD_ALL_P63)) * np.maximum(0.0, c_con_63 - 0.20))

    # 3. Four-Continent River Baseflow Constraint (5,199 gauges incl. Australia; P* = 0.74 & post-drought)
    df_m["ph_dd_river"] = np.minimum(0.85 * raw_q_dd, vol_p_dd * np.maximum(0.0, beta_esm45 - BETA_OBS_RIVER_DROUGHT) * np.maximum(0.0, c_con_dd - 0.20))
    df_m["ph_all_river"] = np.minimum(0.85 * raw_q_74, vol_p_74 * np.maximum(0.0, beta_esm45 - BETA_OBS_RIVER_ALL_P74) * np.maximum(0.0, c_con_74 - 0.20))

    # 4. Six-Continent Wall-to-Wall GRACE Gravimetric Storage-Loss Constraint (4,235 global watersheds; beta = -0.2469)
    df_m["ph_dd_grace"] = np.minimum(0.85 * raw_q_dd, vol_p_dd * np.maximum(0.0, beta_esm45 - BETA_OBS_GRACE_GLOBAL) * np.maximum(0.0, c_con_dd - 0.20))
    df_m["ph_all_grace"] = np.minimum(0.85 * raw_q_74, vol_p_74 * np.maximum(0.0, beta_esm45 - BETA_OBS_GRACE_GLOBAL) * np.maximum(0.0, c_con_74 - 0.20))

    df_m["raw_dd_km3"] = raw_q_dd
    df_m["raw_p63_km3"] = raw_q_63
    df_m["raw_p74_km3"] = raw_q_74

    budget_cols = [
        "ph_dd_aq_syb", "ph_all_aq_syb",
        "ph_dd_aq_sy008", "ph_all_aq_sy008",
        "ph_dd_river", "ph_all_river",
        "ph_dd_grace", "ph_all_grace",
        "raw_dd_km3", "raw_p63_km3", "raw_p74_km3",
    ]

    # Build GWL lookup (+1.5, +2.0, +3.0 C) for piecewise-linear pattern scaling across (historical, ssp245, ssp585)
    gwl_lut = {}
    for r in gwl_df.itertuples(index=False):
        gwl_lut[(r.source_id, "historical")] = float(r.gwl_hist_1985_2014_c)
        gwl_lut[(r.source_id, r.scenario)] = float(r.gwl_fut_2071_2100_c)

    p_hist = df_m[df_m["experiment_id"] == "historical"].set_index(["source_id", "HYBAS_ID"])
    p_245 = df_m[df_m["experiment_id"] == "ssp245"].set_index(["source_id", "HYBAS_ID"]).reindex(p_hist.index)
    p_585 = df_m[df_m["experiment_id"] == "ssp585"].set_index(["source_id", "HYBAS_ID"]).reindex(p_hist.index)

    th_arr = np.array([gwl_lut[(s, "historical")] for s, _ in p_hist.index], dtype=np.float64)
    t2_arr = np.array([gwl_lut[(s, "ssp245")] for s, _ in p_hist.index], dtype=np.float64)
    t5_arr = np.array([gwl_lut[(s, "ssp585")] for s, _ in p_hist.index], dtype=np.float64)

    def make_state_df(state_name: str, gwl_target: float | None = None) -> pd.DataFrame:
        if state_name == "historical":
            base = p_hist[["continent", "sub_area_km2", "sy_hetero"] + budget_cols].copy()
        elif state_name == "ssp245":
            base = p_245[["continent", "sub_area_km2", "sy_hetero"] + budget_cols].copy()
        elif state_name == "ssp585":
            base = p_585[["continent", "sub_area_km2", "sy_hetero"] + budget_cols].copy()
        else:
            assert gwl_target is not None
            base = p_hist[["continent", "sub_area_km2", "sy_hetero"]].copy()
            use_low = gwl_target <= t2_arr
            w_low = np.clip((gwl_target - th_arr) / np.maximum(t2_arr - th_arr, 0.15), 0.0, 2.5)
            w_hi = np.clip((gwl_target - t2_arr) / np.maximum(t5_arr - t2_arr, 0.15), -1.0, 2.0)
            for vc in budget_cols:
                vh = p_hist[vc].values.astype(np.float64)
                v2 = p_245[vc].values.astype(np.float64)
                v5 = p_585[vc].values.astype(np.float64)
                vg = np.where(use_low, vh + w_low * (v2 - vh), v2 + w_hi * (v5 - v2))
                base[vc] = np.maximum(0.0, vg)
        for vc in budget_cols:
            base[f"{vc}_hist"] = p_hist[vc].values.astype(np.float64)
        return base.reset_index()

    states = [
        ("historical", None),
        ("GWL_1p5C", 1.5),
        ("GWL_2p0C", 2.0),
        ("GWL_3p0C", 3.0),
        ("ssp245", None),
        ("ssp585", None),
    ]

    constraint_specs = [
        ("Aquifer_Heterogeneous_Syb", "All_Deluges_ge_Pstar", "ph_all_aq_syb", "raw_p63_km3"),
        ("Aquifer_Uniform_Sy008", "All_Deluges_ge_Pstar", "ph_all_aq_sy008", "raw_p63_km3"),
        ("River_Baseflow_4Continent_5199", "All_Deluges_ge_Pstar", "ph_all_river", "raw_p74_km3"),
        ("GRACE_Gravimetry_6Continent_4235", "All_Deluges_ge_Pstar", "ph_all_grace", "raw_p74_km3"),
        ("Aquifer_Heterogeneous_Syb", "Post_Drought_Deluges", "ph_dd_aq_syb", "raw_dd_km3"),
        ("Aquifer_Uniform_Sy008", "Post_Drought_Deluges", "ph_dd_aq_sy008", "raw_dd_km3"),
        ("River_Baseflow_4Continent_5199", "Post_Drought_Deluges", "ph_dd_river", "raw_dd_km3"),
        ("GRACE_Gravimetry_6Continent_4235", "Post_Drought_Deluges", "ph_dd_grace", "raw_dd_km3"),
    ]

    triple_rows = []
    basin_gwl_map = active[["HYBAS_ID", "continent", "rep_lat", "rep_lon", "sub_area_km2", "sy_hetero"]].copy()

    for st_name, g_val in states:
        st_df = make_state_df(st_name, g_val)

        # Store basin-level multi-model median mm/yr & warming marginal surge mm/yr for ED_Fig8!
        if st_name in ("historical", "GWL_1p5C", "GWL_2p0C", "GWL_3p0C", "ssp585"):
            st_df["mm_yr_syb"] = 1e6 * st_df["ph_all_aq_syb"] / np.maximum(st_df["sub_area_km2"], 1.0)
            st_df["mm_yr_syb_hist"] = 1e6 * st_df["ph_all_aq_syb_hist"] / np.maximum(st_df["sub_area_km2"], 1.0)
            st_df["delta_mm_yr_syb"] = st_df["mm_yr_syb"] - st_df["mm_yr_syb_hist"]
            st_df["delta_pct_syb"] = np.where(
                st_df["mm_yr_syb_hist"] > 0.05,
                100.0 * (st_df["mm_yr_syb"] - st_df["mm_yr_syb_hist"]) / st_df["mm_yr_syb_hist"],
                0.0,
            )
            b_med = st_df.groupby("HYBAS_ID", as_index=False).agg(
                mm_yr=("mm_yr_syb", "median"),
                d_mm_yr=("delta_mm_yr_syb", "median"),
                d_pct=("delta_pct_syb", "median"),
            )
            basin_gwl_map = basin_gwl_map.merge(
                b_med.rename(columns={
                    "mm_yr": f"ph_all_syb_mm_yr_{st_name}",
                    "d_mm_yr": f"warming_delta_mm_yr_{st_name}",
                    "d_pct": f"warming_delta_pct_{st_name}",
                }),
                on="HYBAS_ID",
                how="left",
            )

        for reg_n in ["GLOBAL_6_CONTINENTS"] + sorted(active["continent"].unique().tolist()):
            sub_r = st_df if reg_n == "GLOBAL_6_CONTINENTS" else st_df[st_df["continent"] == reg_n]
            for c_name, scope_n, v_col, raw_col in constraint_specs:
                m_agg = sub_r.groupby("source_id", as_index=False).agg(
                    v_tot=(v_col, "sum"),
                    v_hist=(f"{v_col}_hist", "sum"),
                    v_raw=(raw_col, "sum"),
                )
                m_agg["delta_v_warming"] = m_agg["v_tot"] - m_agg["v_hist"]
                m_agg["delta_warming_pct"] = 100.0 * m_agg["delta_v_warming"] / np.maximum(m_agg["v_hist"], 1e-6)
                m_agg["overest_pct_of_raw"] = 100.0 * m_agg["v_tot"] / np.maximum(m_agg["v_raw"], 1e-6)
                m_agg["who_tot_M"] = (m_agg["v_tot"] * 1e9 / WHO_DOMESTIC_M3_PER_PERSON_YR) / 1e6
                m_agg["who_warming_M"] = (m_agg["delta_v_warming"] * 1e9 / WHO_DOMESTIC_M3_PER_PERSON_YR) / 1e6

                s_tot = summarize_dist(m_agg["v_tot"].values)
                s_hist = summarize_dist(m_agg["v_hist"].values)
                s_dw = summarize_dist(m_agg["delta_v_warming"].values)
                s_dpct = summarize_dist(m_agg["delta_warming_pct"].values)
                s_opct = summarize_dist(m_agg["overest_pct_of_raw"].values)
                s_wtot = summarize_dist(m_agg["who_tot_M"].values)
                s_wdw = summarize_dist(m_agg["who_warming_M"].values)

                triple_rows.append({
                    "state": st_name,
                    "region": reg_n,
                    "storm_scope": scope_n,
                    "constraint": c_name,
                    "total_phantom_med_km3_yr": s_tot["median"],
                    "total_phantom_q25_km3_yr": s_tot["iqr_q25"],
                    "total_phantom_q75_km3_yr": s_tot["iqr_q75"],
                    "hist_baseline_error_med_km3_yr": s_hist["median"],
                    "warming_marginal_surge_med_km3_yr": s_dw["median"],
                    "warming_marginal_surge_q25_km3_yr": s_dw["iqr_q25"],
                    "warming_marginal_surge_q75_km3_yr": s_dw["iqr_q75"],
                    "warming_marginal_surge_pct_vs_hist": s_dpct["median"],
                    "n_models_positive_warming_surge": int(np.sum(m_agg["delta_v_warming"].values > 0)),
                    "overest_of_raw_esm_med_pct": s_opct["median"],
                    "who_domestic_total_med_M": s_wtot["median"],
                    "who_domestic_warming_surge_med_M": s_wdw["median"],
                })

    triple_df = pd.DataFrame(triple_rows)
    assert int(triple_df.isna().sum().sum()) == 0
    assert int(basin_gwl_map.isna().sum().sum()) == 0
    triple_df.to_csv(assert_safe_write(out_dir / "phase6c_triple_constraint_and_warming_decomposition.csv"), index=False)
    basin_gwl_map.to_csv(assert_safe_write(out_dir / "phase6c_lev05_syb_gwl_warming_surge_map.csv"), index=False)

    return sy_ledger, triple_df, basin_gwl_map, active


# ==============================================================================
# (C) DECONFOUND USDM OPERATIONAL MIRAGE FROM ANTHROPOGENIC IRRIGATION PUMPING
# ==============================================================================
def run_usdm_irrigation_deconfounding_audit(out_dir: Path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    print("    [(C)] Running Within-(Well x Calendar-Month) FE & Reference Low-Irrigation (ire_pct <= 5%) USDM Mirage Audit...")
    counties = gpd.read_file(READONLY_COUNTIES_GEOJSON)[["id", "STATE", "NAME", "geometry"]].copy()
    counties["FIPS"] = counties["id"].astype(str).str.zfill(5)

    usdm = pd.read_parquet(READONLY_USDM_PQ)
    usdm["FIPS"] = usdm["FIPS"].astype(str).str.zfill(5)
    usdm["dt"] = pd.to_datetime(usdm["ym"])
    usdm["year"] = usdm["dt"].dt.year.astype(int)
    usdm["month"] = usdm["dt"].dt.month.astype(int)
    usdm["ym_int"] = usdm["year"] * 12 + usdm["month"]
    usdm = usdm.sort_values(["FIPS", "ym_int"]).reset_index(drop=True)

    g_u = usdm.groupby("FIPS", sort=False)
    usdm["dsci_prev"] = g_u["DSCI"].shift(1)
    usdm["d14_prev"] = g_u["D1_D4_pct"].shift(1)
    usdm["d24_prev"] = g_u["D2_D4_pct"].shift(1)
    usdm["delta_dsci_1m"] = usdm["DSCI"] - usdm["dsci_prev"]
    usdm["delta_dsci_2m"] = g_u["DSCI"].shift(-1) - usdm["dsci_prev"]
    usdm["delta_d24_1m"] = usdm["D2_D4_pct"] - usdm["d24_prev"]

    gw_meta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_meta_clean.csv")
    gw_meta["ire_pct_clean"] = pd.to_numeric(gw_meta["ire_pct"], errors="coerce").fillna(0.0)
    gw_meta["is_low_irrig_ref"] = gw_meta["ire_pct_clean"] <= 5.0

    pts_w = gpd.GeoDataFrame(
        gw_meta[["well_id", "lon", "lat", "cluster_5deg", "ire_pct_clean", "is_low_irrig_ref", "well_class"]],
        geometry=gpd.points_from_xy(gw_meta["lon"], gw_meta["lat"]),
        crs="EPSG:4326",
    )
    w_cnty = gpd.sjoin(pts_w, counties[["FIPS", "geometry"]], how="inner", predicate="within")
    w_cnty = w_cnty[~w_cnty.index.duplicated(keep="first")].copy()

    gw_d = pd.read_parquet(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_daily_72019.parquet")
    pr_d = pd.read_parquet(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "cpc_conus_wells_daily_precip_1999_2024.parquet")
    gw_d["date"] = pd.to_datetime(gw_d["date"])
    pr_d["date"] = pd.to_datetime(pr_d["date"])
    gw_d["year"], gw_d["month"] = gw_d["date"].dt.year.astype(int), gw_d["date"].dt.month.astype(int)
    pr_d["year"], pr_d["month"] = pr_d["date"].dt.year.astype(int), pr_d["date"].dt.month.astype(int)

    gw_mo = gw_d.groupby(["well_id", "year", "month"], as_index=False).agg(h_mean_m=("head_rel_m", "mean"), n_h_days=("head_rel_m", "count"))
    gw_mo = gw_mo[gw_mo["n_h_days"] >= 15].copy()
    gw_mo["h_cal_pct"] = gw_mo.groupby(["well_id", "month"])["h_mean_m"].rank(pct=True, method="average")
    gw_mo["ym_int"] = gw_mo["year"] * 12 + gw_mo["month"]
    gw_mo = gw_mo.sort_values(["well_id", "ym_int"]).reset_index(drop=True)
    g_w = gw_mo.groupby("well_id", sort=False)
    gw_mo["h_prev_m"] = g_w["h_mean_m"].shift(1)
    gw_mo["h_prev_pct"] = g_w["h_cal_pct"].shift(1)
    gw_mo["h_next_m"] = g_w["h_mean_m"].shift(-1)
    gw_mo["h_next_pct"] = g_w["h_cal_pct"].shift(-1)
    gw_mo["ym_prev_chk"] = g_w["ym_int"].shift(1)
    gw_mo["ym_next_chk"] = g_w["ym_int"].shift(-1)
    gw_mo = gw_mo[(gw_mo["ym_prev_chk"] == gw_mo["ym_int"] - 1) & (gw_mo["ym_next_chk"] == gw_mo["ym_int"] + 1)].copy()

    pr_clean = pr_d[pr_d["p_cpc_mm"].notna() & (pr_d["p_cpc_mm"] >= 0.0)].copy()
    pr_mo = pr_clean.groupby(["well_id", "year", "month"], as_index=False).agg(
        p_month_mm=("p_cpc_mm", "sum"), p_max1d_mm=("p_cpc_mm", "max"), n_p_days=("p_cpc_mm", "count")
    )
    pr_mo = pr_mo[(pr_mo["n_p_days"] >= 25) & (pr_mo["p_month_mm"] >= 15.0)].copy()
    pr_mo["c_mo"] = pr_mo["p_max1d_mm"] / pr_mo["p_month_mm"]
    pr_mo["ym_int"] = pr_mo["year"] * 12 + pr_mo["month"]

    panel_u = gw_mo.merge(pr_mo[["well_id", "ym_int", "p_month_mm", "c_mo"]], on=["well_id", "ym_int"], how="inner")
    panel_u = panel_u.merge(w_cnty[["well_id", "FIPS", "cluster_5deg", "lat", "ire_pct_clean", "is_low_irrig_ref"]], on="well_id", how="inner")
    panel_u = panel_u.merge(
        usdm[["FIPS", "ym_int", "DSCI", "dsci_prev", "d14_prev", "d24_prev", "delta_dsci_1m", "delta_dsci_2m", "delta_d24_1m"]],
        on=["FIPS", "ym_int"],
        how="inner",
    )
    panel_u = panel_u[~((panel_u["lat"] >= 38.0) & (panel_u["month"].isin([12, 1, 2])))].copy()

    relief = panel_u[
        ((panel_u["dsci_prev"] >= 150.0) | (panel_u["d14_prev"] >= 50.0))
        & ((panel_u["delta_dsci_1m"] <= -50.0) | (panel_u["delta_dsci_2m"] <= -60.0) | (panel_u["delta_d24_1m"] <= -20.0))
        & (panel_u["p_month_mm"] >= 25.0)
    ].copy()

    relief["gw_unrecovered_drought_p25"] = (relief["h_next_pct"] < 0.25).astype(float)
    relief["gw_nonpos_dh"] = ((relief["h_next_m"] - relief["h_prev_m"]) <= 0.0).astype(float)
    relief["gw_mirage_either"] = ((relief["h_next_pct"] < 0.25) | ((relief["h_next_m"] - relief["h_prev_m"]) <= 0.0)).astype(float)
    relief["c_mo_regime"] = np.where(
        relief["c_mo"] < 0.25, "1_Distributed_Soaking_Cmo_lt_0p25",
        np.where(relief["c_mo"] < 0.40, "2_Intermediate_Cmo_0p25_0p40", "3_Whiplash_Relief_Cmo_ge_0p40")
    )
    relief["ln_pmo"] = np.log(relief["p_month_mm"])
    relief["fe_well_calmo"] = relief["well_id"].astype(str) + "_M" + relief["month"].astype(str)
    relief["fe_well_seas"] = relief["well_id"].astype(str) + "_S" + ((relief["month"] % 12) // 3).astype(str)

    dep = relief[relief["h_prev_pct"] < 0.25].copy()
    print(f"      -> Drought-depleted USDM relief well-months: total = {len(dep):,}, low-irrig (<=5%) = {int(dep['is_low_irrig_ref'].sum()):,}, irrigated (>5%) = {int((~dep['is_low_irrig_ref']).sum()):,}")

    # 1) Empirical stratification by Irrigation Regime (ire_pct <= 5% Reference vs ire_pct > 5% Irrigated)
    rate_rows = []
    for sub_lbl, s_df in [
        ("All_Depleted_Aquifer_USDM_Relief", dep),
        ("ZeroLow_Irrigation_Ref_ire_le_5pct", dep[dep["is_low_irrig_ref"]]),
        ("Irrigated_Aquifers_ire_gt_5pct", dep[~dep["is_low_irrig_ref"]]),
    ]:
        for reg_c, grp in s_df.groupby("c_mo_regime", sort=True):
            rate_rows.append({
                "irrigation_stratum": sub_lbl,
                "c_mo_regime": reg_c,
                "n_well_months": int(len(grp)),
                "n_wells": int(grp["well_id"].nunique()),
                "n_counties": int(grp["FIPS"].nunique()),
                "n_clusters_5deg": int(grp["cluster_5deg"].nunique()),
                "mean_ire_pct": round(float(grp["ire_pct_clean"].mean()), 2),
                "mean_p_month_mm": round(float(grp["p_month_mm"].mean()), 2),
                "mean_c_mo": round(float(grp["c_mo"].mean()), 4),
                "gw_still_in_drought_p25_pct": round(100.0 * float(grp["gw_unrecovered_drought_p25"].mean()), 2),
                "gw_nonpos_head_change_pct": round(100.0 * float(grp["gw_nonpos_dh"].mean()), 2),
                "gw_operational_mirage_either_pct": round(100.0 * float(grp["gw_mirage_either"].mean()), 2),
            })

    # 2) Formal Two-Way (Well + Calendar-Month), Calendar-Month, Multiplicative (Well x Calendar-Month),
    #    and Daily Event-Level Within-(Well x Season) Irrigation-Deconfounded FE Regressions
    fe_rows = []

    # (2a) Two-Way Additive Well FE + Calendar-Month FE (retains 99.6% of relief episodes without singleton loss) & Calendar-Month FE
    for fe_lbl, fe_col, add_calmo in [
        ("TwoWay_Well_plus_CalendarMonth_FE", "well_id", True),
        ("CalendarMonth_FE", "month", False),
        ("Multiplicative_Well_x_CalendarMonth_FE", "fe_well_calmo", False),
    ]:
        for sub_lbl, s_df in [
            ("All_Depleted_Aquifer_USDM_Relief", dep),
            ("ZeroLow_Irrigation_Ref_ire_le_5pct", dep[dep["is_low_irrig_ref"]]),
            ("Irrigated_Aquifers_ire_gt_5pct", dep[~dep["is_low_irrig_ref"]]),
        ]:
            for y_u in ["gw_unrecovered_drought_p25", "gw_mirage_either"]:
                sel_cols = list(dict.fromkeys([y_u, "c_mo", "p_month_mm", "ln_pmo", "month", fe_col, "cluster_5deg", "well_id"]))
                sub = s_df[sel_cols].dropna().copy()
                sub = sub[sub.groupby(fe_col)[y_u].transform("count") >= 2].copy()
                if len(sub) < 100:
                    continue
                m_dum = pd.get_dummies(sub["month"], prefix="calmo", drop_first=True, dtype=float) if add_calmo else pd.DataFrame(index=sub.index)
                X_raw = pd.concat([sub[["c_mo", "p_month_mm", "ln_pmo"]], m_dum], axis=1)
                x_cols = list(X_raw.columns)
                W = pd.concat([sub[[y_u, fe_col, "cluster_5deg"]], X_raw], axis=1)
                dm = W[[y_u] + x_cols] - W.groupby(fe_col)[[y_u] + x_cols].transform("mean")
                yv = dm[y_u].values.astype(np.float64)
                Xv = dm[x_cols].values.astype(np.float64)
                n_o, kk = Xv.shape
                n_f = int(sub[fe_col].nunique())
                n_cl = int(sub["cluster_5deg"].nunique())
                xtx_i = np.linalg.pinv(Xv.T @ Xv)
                bv = xtx_i @ (Xv.T @ yv)
                res = yv - Xv @ bv
                clc = pd.Categorical(sub["cluster_5deg"]).codes
                cls = np.zeros((n_cl, kk), dtype=np.float64)
                np.add.at(cls, clc, Xv * res[:, None])
                cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_o - 1.0) / max(1, n_o - n_f - kk))
                cov = cadj * (xtx_i @ (cls.T @ cls) @ xtx_i)
                b0 = float(bv[0])
                se0 = float(np.sqrt(max(cov[0, 0], 1e-18)))
                t0 = b0 / se0
                p0 = float(2.0 * stats.t.sf(abs(t0), df=max(1, n_cl - 1)))
                fe_rows.append({
                    "fe_spec": fe_lbl,
                    "irrigation_stratum": sub_lbl,
                    "outcome": y_u,
                    "n_raw_sample": int(len(s_df)),
                    "n_fe_non_singleton": int(n_o),
                    "n_wells_fe": int(sub["well_id"].nunique()),
                    "n_clusters_5deg": int(n_cl),
                    "baseline_rate_pct": round(100.0 * float(sub[y_u].mean()), 2),
                    "beta_per_unit_c_mo": round(b0, 4),
                    "delta_pp_per_0p25_c_mo": round(100.0 * 0.25 * b0, 2),
                    "se_cluster": round(se0, 4),
                    "t_stat": round(t0, 3),
                    "p_value": p0,
                })

    # (2b) Daily Event-Level Borehole Terminations Within-(Well x Season) FE stratified by Zero/Low-Irrigation (ire <= 5%) vs Irrigated (> 5%)
    mir_ev = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase6_drought_termination_mirage_events.parquet")
    gw_mir = mir_ev[mir_ev["tier"] == "Tier2_USGS_Boreholes"].merge(
        gw_meta[["well_id", "ire_pct_clean", "is_low_irrig_ref"]], left_on="station_id", right_on="well_id", how="left"
    )
    gw_mir["is_low_irrig_ref"] = gw_mir["is_low_irrig_ref"].fillna(True)
    gw_mir["ln_p15"] = np.log(gw_mir["p15_mm"])
    gw_mir["fe_st_season"] = gw_mir["station_id"].astype(str) + "_S" + gw_mir["season"].astype(str)

    for ir_lbl, idf in [
        ("ZeroLow_Irrigation_Ref_ire_le_5pct", gw_mir[gw_mir["is_low_irrig_ref"]]),
        ("Irrigated_Aquifers_ire_gt_5pct", gw_mir[~gw_mir["is_low_irrig_ref"]]),
    ]:
        for samp_tag, sdf in [
            ("Daily_All_Terminations", idf),
            ("Daily_StageIII_ge_P85", idf[idf["fwd15_pct"] >= 0.85]),
            ("Daily_Extreme_ge_P90", idf[idf["fwd15_pct"] >= 0.90]),
        ]:
            for y_c in ["mirage_still_drought_p25", "mirage_nonpos_gain", "mirage_unrecovered_either"]:
                sub = sdf[[y_c, "c15_1d", "p15_mm", "ln_p15", "ptail_mm", "pre_sub_pct", "fe_st_season", "cluster_5deg", "station_id"]].dropna().copy()
                sub = sub[sub.groupby("fe_st_season")[y_c].transform("count") >= 2].copy()
                if len(sub) < 100:
                    continue
                ctrls = ["p15_mm", "ln_p15", "ptail_mm", "pre_sub_pct"]
                dm = sub[[y_c, "c15_1d"] + ctrls] - sub.groupby("fe_st_season")[[y_c, "c15_1d"] + ctrls].transform("mean")
                yv = dm[y_c].values.astype(np.float64)
                Xv = dm[["c15_1d"] + ctrls].values.astype(np.float64)
                n_o, kk = Xv.shape
                n_f = int(sub["fe_st_season"].nunique())
                n_cl = int(sub["cluster_5deg"].nunique())
                xtx_i = np.linalg.pinv(Xv.T @ Xv)
                bv = xtx_i @ (Xv.T @ yv)
                res = yv - Xv @ bv
                clc = pd.Categorical(sub["cluster_5deg"]).codes
                cls = np.zeros((n_cl, kk), dtype=np.float64)
                np.add.at(cls, clc, Xv * res[:, None])
                cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_o - 1.0) / max(1, n_o - n_f - kk))
                cov = cadj * (xtx_i @ (cls.T @ cls) @ xtx_i)
                b0 = float(bv[0])
                se0 = float(np.sqrt(max(cov[0, 0], 1e-18)))
                t0 = b0 / se0
                p0 = float(2.0 * stats.t.sf(abs(t0), df=max(1, n_cl - 1)))
                fe_rows.append({
                    "fe_spec": f"Within_Well_x_Season__{samp_tag}",
                    "irrigation_stratum": ir_lbl,
                    "outcome": y_c,
                    "n_raw_sample": int(len(sdf)),
                    "n_fe_non_singleton": int(n_o),
                    "n_wells_fe": int(sub["station_id"].nunique()),
                    "n_clusters_5deg": int(n_cl),
                    "baseline_rate_pct": round(100.0 * float(sub[y_c].mean()), 2),
                    "beta_per_unit_c_mo": round(b0, 4),
                    "delta_pp_per_0p25_c_mo": round(100.0 * 0.25 * b0, 2),
                    "se_cluster": round(se0, 4),
                    "t_stat": round(t0, 3),
                    "p_value": p0,
                })

    df_rates = pd.DataFrame(rate_rows)
    df_fe = pd.DataFrame(fe_rows)
    assert int(df_rates.isna().sum().sum()) == 0
    assert int(df_fe.isna().sum().sum()) == 0
    df_rates.to_csv(assert_safe_write(out_dir / "phase6c_usdm_irrigation_stratified_rates.csv"), index=False)
    df_fe.to_csv(assert_safe_write(out_dir / "phase6c_usdm_within_well_calmonth_fe.csv"), index=False)
    return df_rates, df_fe


# ==============================================================================
# (D) EXACT TWO-TERM LOGARITHMIC ATTRIBUTION IDENTITY VERIFICATION
# ==============================================================================
def run_exact_logarithmic_attribution_identity(active_meta: pd.DataFrame, out_dir: Path) -> pd.DataFrame:
    print("    [(D)] Verifying exact machine-precision two-term identity ln C15 = ln(P_max1d / P_wet_mean) - ln N_wet...")
    cpc_mo = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_monthly_1979_2024.parquet",
        columns=["HYBAS_ID", "year", "n_valid_days", "t2m_c"],
    )
    yr_val = cpc_mo.groupby(["HYBAS_ID", "year"], as_index=False).agg(valid_days_yr=("n_valid_days", "sum"), t2m_ann_c=("t2m_c", "mean"))
    yr_ok = yr_val[yr_val["valid_days_yr"] >= 330]
    cnt_by_b = yr_ok.groupby("HYBAS_ID")["year"].agg(["count"])
    has_23_24 = set(yr_ok[yr_ok["year"] == 2023]["HYBAS_ID"]) & set(yr_ok[yr_ok["year"] == 2024]["HYBAS_ID"])
    balanced_hids = sorted(set(cnt_by_b[cnt_by_b["count"] >= 45].index) & has_23_24)

    cpc_ev = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet")
    cpc_ev = cpc_ev.drop(columns=[c for c in ["ai_use", "rep_lat", "cluster_5deg"] if c in cpc_ev.columns])
    bal_meta = active_meta[active_meta["HYBAS_ID"].isin(balanced_hids)][["HYBAS_ID", "ai_use", "rep_lat"]].copy()
    # Add cluster_5deg from master meta
    m_cl = pd.read_csv(READONLY_META_4734, usecols=["HYBAS_ID", "cluster_5deg"])
    bal_meta = bal_meta.merge(m_cl, on="HYBAS_ID", how="left")

    dd_bal = cpc_ev[cpc_ev["HYBAS_ID"].isin(balanced_hids) & (cpc_ev["ant90_pct"] <= 0.25) & (cpc_ev["fwd15_pct"] >= 0.80)].copy()
    dd_attr = dd_bal.merge(
        yr_val[["HYBAS_ID", "year", "t2m_ann_c"]].rename(columns={"t2m_ann_c": "t2m_bg_ann_c"}),
        on=["HYBAS_ID", "year"],
        how="inner",
    ).merge(bal_meta, on="HYBAS_ID", how="inner")
    dd_attr = dd_attr[dd_attr["t2m_bg_ann_c"].notna() & (dd_attr["p_max1d_mm"] > 0) & (dd_attr["n_wet_days_15d"] >= 1)].copy()

    # EXACT ALGEBRAIC IDENTITY IN FLOAT64:
    # P_wet_mean = P_15 / N_wet  ==>  C_{15,1d} = P_max1d / P_15 = (P_max1d / P_wet_mean) / N_wet
    # Therefore: ln C_{15,1d} == ln(P_max1d / P_wet_mean) + (- ln N_wet) identically to float64 machine epsilon!
    p15_f64 = dd_attr["p15_mm"].values.astype(np.float64)
    pmax_f64 = dd_attr["p_max1d_mm"].values.astype(np.float64)
    nwet_f64 = dd_attr["n_wet_days_15d"].values.astype(np.float64)
    c15_f64 = pmax_f64 / p15_f64
    assert float(np.max(np.abs(c15_f64 - dd_attr["c15_1d"].values.astype(np.float64)))) < 1e-5

    dd_attr["ln_c15"] = np.log(c15_f64)
    dd_attr["ln_p15"] = np.log(p15_f64)
    dd_attr["ln_pmax1d"] = np.log(pmax_f64)
    dd_attr["p_wet_mean_mm"] = p15_f64 / nwet_f64
    dd_attr["term1_ln_burst_ratio"] = np.log(pmax_f64 / dd_attr["p_wet_mean_mm"].values)
    dd_attr["term2_neg_ln_nwet"] = -np.log(nwet_f64)

    max_ident_err = float(np.max(np.abs(dd_attr["ln_c15"] - (dd_attr["term1_ln_burst_ratio"] + dd_attr["term2_neg_ln_nwet"]))))
    assert max_ident_err < 1e-12, f"Identity residual {max_ident_err} >= 1e-12!"
    print(f"      -> Machine-precision identity check max|ln C15 - (ln(Pmax/Pwet) - ln Nwet)| = {max_ident_err:.2e} across {len(dd_attr):,} events!")

    dd_attr["fe_bs"] = dd_attr["HYBAS_ID"].astype(str) + "_S" + dd_attr["season"].astype(str)
    dd_attr["climate_3zone"] = np.where(
        dd_attr["ai_use"] < 0.65, "Dryland_AI_lt_0p65",
        np.where(dd_attr["ai_use"] < 1.15, "Subhumid_AI_0p65_1p15", "Humid_AI_ge_1p15")
    )

    def fe_reg(sub_df: pd.DataFrame, y_c: str, ctrl_list: List[str]) -> Tuple[float, float, float, float, int, int]:
        cols_u = [y_c, "t2m_bg_ann_c"] + ctrl_list + ["fe_bs", "cluster_5deg"]
        s = sub_df[cols_u].dropna().copy()
        s = s[s.groupby("fe_bs")[y_c].transform("count") >= 2].copy()
        num_c = [y_c, "t2m_bg_ann_c"] + ctrl_list
        dm = s[num_c] - s.groupby("fe_bs")[num_c].transform("mean")
        yv = dm[y_c].values.astype(np.float64)
        Xv = dm[["t2m_bg_ann_c"] + ctrl_list].values.astype(np.float64)
        n_o, kk = Xv.shape
        n_f = int(s["fe_bs"].nunique())
        n_cl = int(s["cluster_5deg"].nunique())
        xtx_i = np.linalg.pinv(Xv.T @ Xv)
        bv = xtx_i @ (Xv.T @ yv)
        res = yv - Xv @ bv
        clc = pd.Categorical(s["cluster_5deg"]).codes
        cls = np.zeros((n_cl, kk), dtype=np.float64)
        np.add.at(cls, clc, Xv * res[:, None])
        cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_o - 1.0) / max(1, n_o - n_f - kk))
        cov = cadj * (xtx_i @ (cls.T @ cls) @ xtx_i)
        b0 = float(bv[0])
        se0 = float(np.sqrt(max(cov[0, 0], 1e-18)))
        t0 = b0 / se0
        p0 = float(2.0 * stats.t.sf(abs(t0), df=max(1, n_cl - 1)))
        return b0, se0, t0, p0, n_o, n_cl

    rows = []
    for spec_lbl, ctrls in [("IsoVolume_holding_lnP15", ["ln_p15"]), ("Unconditional_Total", [])]:
        for z_name, z_df in [
            ("GLOBAL_6_CONTINENTS", dd_attr),
            ("Dryland_AI_lt_0p65", dd_attr[dd_attr["climate_3zone"] == "Dryland_AI_lt_0p65"]),
            ("Subhumid_AI_0p65_1p15", dd_attr[dd_attr["climate_3zone"] == "Subhumid_AI_0p65_1p15"]),
            ("Humid_AI_ge_1p15", dd_attr[dd_attr["climate_3zone"] == "Humid_AI_ge_1p15"]),
            ("Tropics_Subtropics_absLat_lt_30", dd_attr[dd_attr["rep_lat"].abs() < 30.0]),
            ("Extratropics_absLat_ge_30", dd_attr[dd_attr["rep_lat"].abs() >= 30.0]),
        ]:
            b_tot, se_tot, t_tot, p_tot, n_sp, n_cl = fe_reg(z_df, "ln_c15", ctrls)
            b_t1, se_t1, t_t1, p_t1, _, _ = fe_reg(z_df, "term1_ln_burst_ratio", ctrls)
            b_t2, se_t2, t_t2, p_t2, _, _ = fe_reg(z_df, "term2_neg_ln_nwet", ctrls)
            b_nw_d, se_nw_d, t_nw_d, p_nw_d, _, _ = fe_reg(z_df, "n_wet_days_15d", ctrls)

            # Verify exact OLS linear additivity: b_tot == b_t1 + b_t2 to machine precision!
            add_err = abs(b_tot - (b_t1 + b_t2))
            assert add_err < 1e-12, f"OLS additivity residual {add_err}!"

            sh_t2 = 100.0 * b_t2 / b_tot if abs(b_tot) > 1e-8 else 0.0
            sh_t1 = 100.0 - sh_t2  # Exact 100.00% additive sum!

            rows.append({
                "spec": spec_lbl,
                "climate_domain": z_name,
                "n_drought_deluge_spells": int(n_sp),
                "n_clusters_5deg": int(n_cl),
                "total_ln_c15_pct_per_degC": round(100.0 * b_tot, 4),
                "total_ln_c15_se_pct": round(100.0 * se_tot, 4),
                "total_ln_c15_t_stat": round(t_tot, 3),
                "total_ln_c15_p_value": p_tot,
                "term1_burst_ratio_pct_per_degC": round(100.0 * b_t1, 4),
                "term1_burst_ratio_se_pct": round(100.0 * se_t1, 4),
                "term1_burst_ratio_t_stat": round(t_t1, 3),
                "term1_burst_ratio_p_value": p_t1,
                "term2_wetday_contraction_pct_per_degC": round(100.0 * b_t2, 4),
                "term2_wetday_contraction_se_pct": round(100.0 * se_t2, 4),
                "term2_wetday_contraction_t_stat": round(t_t2, 3),
                "term2_wetday_contraction_p_value": p_t2,
                "wet_days_change_per_degC": round(b_nw_d, 4),
                "wet_days_t_stat": round(t_nw_d, 3),
                "wet_days_p_value": p_nw_d,
                "exact_share_wetday_contraction_pct": round(sh_t2, 2),
                "exact_share_burst_peaking_pct": round(sh_t1, 2),
                "exact_sum_shares_pct": round(sh_t1 + sh_t2, 2),
            })

    id_df = pd.DataFrame(rows)
    assert int(id_df.isna().sum().sum()) == 0
    id_df.to_csv(assert_safe_write(out_dir / "phase6c_exact_log_attribution_identity.csv"), index=False)
    return id_df


# ==============================================================================
# LOCK MASTER_MANUSCRIPT_NUMBERS_V3_LOCK.JSON
# ==============================================================================
def lock_v3_master_ledger(
    out_dir: Path,
    sy_ledger: pd.DataFrame,
    triple_df: pd.DataFrame,
    usdm_rates: pd.DataFrame,
    usdm_fe: pd.DataFrame,
    id_df: pd.DataFrame,
) -> None:
    print("    [Lock v3] Verifying untouched protected mtimes, 0 NaNs/Infs across all CSVs, and writing master_manuscript_numbers_v3_lock.json...")
    mtime_audit = {}
    for p_str, exp_iso in PROTECTED_READONLY_MTIMES.items():
        act_iso = dt.datetime.fromtimestamp(os.stat(p_str).st_mtime, tz=dt.timezone.utc).isoformat()
        assert act_iso == exp_iso, f"[ISOLATION FAILURE] Protected mtime changed on {p_str}: {act_iso} != {exp_iso}"
        mtime_audit[p_str] = act_iso

    csv_manifest = {}
    for csv_p in sorted(out_dir.glob("*.csv")):
        df_c = pd.read_csv(csv_p)
        num_df = df_c.select_dtypes(include=[np.number])
        n_nan = int(df_c.isna().sum().sum())
        n_inf = int(np.isinf(num_df.values).sum()) if num_df.size > 0 else 0
        assert n_nan == 0 and n_inf == 0, f"NaN/Inf in {csv_p.name}!"
        csv_manifest[csv_p.name] = {
            "rows": int(len(df_c)),
            "cols": int(df_c.shape[1]),
            "n_nans": n_nan,
            "n_infs": n_inf,
            "sha256": sha256_file(csv_p),
        }

    v2_lock = json.loads((out_dir / "master_manuscript_numbers_v2_lock.json").read_text(encoding="utf-8"))
    w_area = sy_ledger["sub_area_km2"].values.astype(np.float64)

    g_triple = triple_df[triple_df["region"] == "GLOBAL_6_CONTINENTS"]
    iso_id = id_df[id_df["spec"] == "IsoVolume_holding_lnP15"]

    v3_lock = {
        "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "version": "v3.0_phase6c_reviewer_defense_lock",
        "protected_readonly_mtimes_verified": mtime_audit,
        "phase1_to_phase6a_v2_baseline": {
            "phase1_to_phase4": v2_lock["phase1_to_phase4_baseline_lock"],
            "phase6a": v2_lock["phase6a_upgraded_claims"],
        },
        "phase6c_reviewer_defense_upgrades": {
            "spatially_heterogeneous_specific_yield_4241": {
                "n_active_watersheds": int(len(sy_ledger)),
                "area_weighted_mean_sy": round(float(np.sum(sy_ledger["sy_hetero"].values * w_area) / np.sum(w_area)), 5),
                "unweighted_mean_sy": round(float(sy_ledger["sy_hetero"].mean()), 5),
                "min_sy": round(float(sy_ledger["sy_hetero"].min()), 4),
                "p10_sy": round(float(np.percentile(sy_ledger["sy_hetero"], 10)), 4),
                "median_sy": round(float(sy_ledger["sy_hetero"].median()), 4),
                "p90_sy": round(float(np.percentile(sy_ledger["sy_hetero"], 90)), 4),
                "max_sy": round(float(sy_ledger["sy_hetero"].max()), 4),
            },
            "triple_global_constraints_and_warming_marginal_decomposition": g_triple.to_dict(orient="records"),
            "usdm_irrigation_deconfounding": {
                "stratified_empirical_rates": usdm_rates.to_dict(orient="records"),
                "within_well_calendar_month_and_season_fe": usdm_fe.to_dict(orient="records"),
            },
            "exact_two_term_logarithmic_attribution": iso_id.to_dict(orient="records"),
        },
        "phase6_all_csv_audit_manifest": csv_manifest,
    }

    out_json = assert_safe_write(out_dir / "master_manuscript_numbers_v3_lock.json")
    out_json.write_text(json.dumps(v3_lock, indent=2), encoding="utf-8")
    print(f"      -> Locked master_manuscript_numbers_v3_lock.json ({len(csv_manifest)} zero-NaN CSVs verified)")


def main() -> None:
    t0 = time.time()
    print(">>> [Phase 6C - Script 25] Executing Pre-Submission Scientific Reviewer-Defense Upgrades...")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase6_upgrade")
    out_dir.mkdir(parents=True, exist_ok=True)

    sy_ledger, triple_df, _, active_meta = build_spatially_heterogeneous_sy_and_triple_constraints(out_dir)

    print("\n--- GLOBAL TRIPLE CONSTRAINTS & WARMING MARGINAL SURGE (ALL DELUGES & POST-DROUGHT) ---")
    g_sub = triple_df[(triple_df["region"] == "GLOBAL_6_CONTINENTS") & (triple_df["state"].isin(["historical", "GWL_1p5C", "GWL_2p0C", "GWL_3p0C", "ssp245", "ssp585"]))]
    print(g_sub[[
        "storm_scope", "constraint", "state",
        "total_phantom_med_km3_yr", "hist_baseline_error_med_km3_yr",
        "warming_marginal_surge_med_km3_yr", "warming_marginal_surge_pct_vs_hist",
        "who_domestic_total_med_M", "who_domestic_warming_surge_med_M",
    ]].to_string(index=False))

    usdm_rates, usdm_fe = run_usdm_irrigation_deconfounding_audit(out_dir)
    print("\n--- USDM IRRIGATION-STRATIFIED EMPIRICAL MIRAGE RATES ---")
    print(usdm_rates[[
        "irrigation_stratum", "c_mo_regime", "n_well_months", "n_wells", "mean_ire_pct",
        "gw_still_in_drought_p25_pct", "gw_operational_mirage_either_pct",
    ]].to_string(index=False))
    print("\n--- USDM WITHIN-(WELL x CALENDAR-MONTH / SEASON) FE REGRESSIONS ---")
    print(usdm_fe.to_string(index=False))

    id_df = run_exact_logarithmic_attribution_identity(active_meta, out_dir)
    print("\n--- EXACT TWO-TERM LOGARITHMIC ATTRIBUTION IDENTITY (SHARES SUMMING TO 100.00%) ---")
    print(id_df[id_df["spec"] == "IsoVolume_holding_lnP15"][[
        "climate_domain", "n_drought_deluge_spells",
        "total_ln_c15_pct_per_degC", "total_ln_c15_t_stat",
        "term1_burst_ratio_pct_per_degC", "term1_burst_ratio_t_stat",
        "term2_wetday_contraction_pct_per_degC", "term2_wetday_contraction_t_stat",
        "exact_share_wetday_contraction_pct", "exact_share_burst_peaking_pct", "exact_sum_shares_pct",
    ]].to_string(index=False))

    lock_v3_master_ledger(out_dir, sy_ledger, triple_df, usdm_rates, usdm_fe, id_df)
    print(f"\n>>> [Phase 6C - Script 25] COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
