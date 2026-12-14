#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 3 — Script 09: Observationally Constrained Whiplash Projections, 'Phantom Recharge' Deficit & Global Population Exposure
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

Across all active global BasinATLAS Level-05 watersheds (excluding hyper-arid deserts ai_use < 0.05
and permanent ice sheets snow_pct >= 80%, N = 4,241 watersheds, 121.48M km2, 6.809B non-overlapping people):
  (a) Multi-model median, mean, IQR (Q25-Q75), and P10-P90 projected changes (1985-2014 -> 2071-2100,
      SSP2-4.5 and SSP5-8.5) in drought-to-deluge whiplash frequency (all & high-concentration C15 >= 0.40),
      sub-spell rainfall concentration Delta_C15_1d, and share of drought terminations crossing locked
      recharge-collapse thresholds (P* = 0.74 for river baseflow; P* = 0.63 for aquifer recharge).
  (b) Observationally constrained 'Phantom Recharge' volumetric deficit (km3/yr and % overestimated by
      raw unconstrained ESMs) and compound post-drought flash-flood surge amplification + exposed human
      population (summing strictly non-overlapping pop_ct_ssu * 1000.0; never double-counting pop_ct_usu).

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY strictly limited to lev05_4734_master_meta.csv & BasinATLAS_v10_lev05.gpkg.
  3. ZERO biological or surface-flux-partitioning variables loaded, computed, or mentioned.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import hashlib
import json
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List

import geopandas as gpd
import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=RuntimeWarning)

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")
READONLY_BASINATLAS_GPKG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg")

# Locked Phase 1/2 Empirical Observational Sensitivities:
BETA_OBS_RIVER_REC45 = 3.0 * (-0.06747)    # -0.20241 mm/mm per unit C15_1d (45d integrated Caravan low-flow recession)
BETA_OBS_AQUIFER_SY08 = 0.08 * (-3.09799)  # -0.24784 mm/mm per unit C15_1d (USGS borehole dH/P * unconfined Sy = 0.08)
BETA_OBS_QPEAK_DD = 0.02525
MEAN_OBS_QPEAK_SOAK = 0.0310
C15_SOAK_REF = 0.20


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


def build_climate_zone_observed_c15_prior(meta_df: pd.DataFrame) -> Dict[int, float]:
    p1_dir = WORKSPACE_ROOT / "outputs" / "phase1"
    ba = gpd.read_file(READONLY_BASINATLAS_GPKG, columns=["HYBAS_ID", "geometry"])
    ba["HYBAS_ID"] = ba["HYBAS_ID"].astype(np.int64)

    cm = pd.read_csv(
        WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638" / "caravan_4638_meta_clean.csv",
        usecols=["gauge_id", "gauge_lat", "gauge_lon"],
    )
    pts = gpd.GeoDataFrame(cm, geometry=gpd.points_from_xy(cm["gauge_lon"], cm["gauge_lat"]), crs="EPSG:4326")
    joined = gpd.sjoin(pts, ba, how="left", predicate="within")
    joined = joined[~joined.index.duplicated(keep="first")]
    g_map = dict(zip(joined["gauge_id"].astype(str), joined["HYBAS_ID"].fillna(-1).astype(np.int64)))

    t1 = pd.read_parquet(
        p1_dir / "phase1_tier1_4638_anchored_events.parquet",
        columns=["station_id", "year", "ant90_pct", "fwd15_pct", "c15_1d"],
    )
    t1["HYBAS_ID"] = t1["station_id"].astype(str).map(g_map)
    t1_dd = t1[(t1["HYBAS_ID"] > 0) & (t1["year"].between(1985, 2014)) & (t1["ant90_pct"] <= 0.25) & (t1["fwd15_pct"] >= 0.80)]

    t2 = pd.read_parquet(
        p1_dir / "phase1_tier2_1816_anchored_events.parquet",
        columns=["hybas_lev05_id", "ant90_pct", "fwd15_pct", "c15_1d"],
    )
    t2_dd = t2[(t2["ant90_pct"] <= 0.25) & (t2["fwd15_pct"] >= 0.80)].rename(columns={"hybas_lev05_id": "HYBAS_ID"})
    t2_dd["HYBAS_ID"] = t2_dd["HYBAS_ID"].astype(np.int64)

    obs_dd = pd.concat([t1_dd[["HYBAS_ID", "c15_1d"]], t2_dd[["HYBAS_ID", "c15_1d"]]], ignore_index=True)
    direct_map = obs_dd.groupby("HYBAS_ID")["c15_1d"].mean().to_dict()

    m_aug = meta_df[["HYBAS_ID", "ai_use", "rep_lat"]].copy()
    m_aug["ai_bin"] = pd.cut(
        m_aug["ai_use"].fillna(0.5),
        bins=[-1.0, 0.20, 0.50, 0.65, 1.0, 100.0],
        labels=["Arid", "Semiarid", "DrySubhumid", "MoistSubhumid", "Humid"],
    )
    m_aug["lat_bin"] = pd.cut(
        m_aug["rep_lat"].abs().fillna(30.0),
        bins=[-1.0, 23.5, 45.0, 90.0],
        labels=["Tropical", "Subtropical_Mid", "HighLat"],
    )
    m_aug["obs_c15"] = m_aug["HYBAS_ID"].map(direct_map)

    zone_means = m_aug.groupby(["ai_bin", "lat_bin"], observed=False)["obs_c15"].mean().to_dict()
    global_obs_mean = float(obs_dd["c15_1d"].mean())

    out_prior: Dict[int, float] = {}
    for row in m_aug.itertuples(index=False):
        if pd.notna(row.obs_c15):
            out_prior[int(row.HYBAS_ID)] = float(row.obs_c15)
        else:
            zv = zone_means.get((row.ai_bin, row.lat_bin), np.nan)
            out_prior[int(row.HYBAS_ID)] = float(zv) if pd.notna(zv) else global_obs_mean
    return out_prior


def extract_exact_event_collapse_counts(ckpt_dir: Path, models: List[str]) -> pd.DataFrame:
    """
    Computes exact per-(source_id, experiment_id, HYBAS_ID) counts of high-concentration (C15_1d >= 0.40)
    drought terminations crossing our locked Phase 2 recharge-collapse thresholds (P* = 0.74 river baseflow,
    P* = 0.63 aquifer recharge, and P80 severe deluge) directly from the checkpointed event files.
    """
    chunks: List[pd.DataFrame] = []
    for sid in models:
        for exp in ["historical", "ssp245", "ssp585"]:
            ev = pd.read_parquet(
                ckpt_dir / f"{sid}__{exp}__events.parquet",
                columns=["HYBAS_ID", "ant90_pct", "fwd15_pct", "c15_1d"],
            )
            dt = ev[(ev["ant90_pct"] <= 0.25) & (ev["fwd15_pct"] >= 0.50)].copy()
            dt["hc_p74"] = ((dt["fwd15_pct"] >= 0.74) & (dt["c15_1d"] >= 0.40)).astype(np.int32)
            dt["hc_p63"] = ((dt["fwd15_pct"] >= 0.63) & (dt["c15_1d"] >= 0.40)).astype(np.int32)
            dt["hc_p80"] = ((dt["fwd15_pct"] >= 0.80) & (dt["c15_1d"] >= 0.40)).astype(np.int32)
            agg = dt.groupby("HYBAS_ID", as_index=False).agg(
                n_hc_pstar74_30yr=("hc_p74", "sum"),
                n_hc_pstar63_30yr=("hc_p63", "sum"),
                n_hc_p80_30yr=("hc_p80", "sum"),
            )
            agg["source_id"] = sid
            agg["experiment_id"] = exp
            chunks.append(agg)
    return pd.concat(chunks, ignore_index=True)


def summarize_ensemble_dist(vals: np.ndarray) -> Dict[str, float]:
    v = np.asarray(vals, dtype=np.float64)
    v = v[np.isfinite(v)]
    return {
        "median": round(float(np.median(v)), 4),
        "mean": round(float(np.mean(v)), 4),
        "iqr_q25": round(float(np.percentile(v, 25)), 4),
        "iqr_q75": round(float(np.percentile(v, 75)), 4),
        "p10": round(float(np.percentile(v, 10)), 4),
        "p90": round(float(np.percentile(v, 90)), 4),
        "n_models_positive": int(np.sum(v > 0.0)),
    }


def main() -> None:
    t0 = time.time()
    p3_out = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase3")
    p3_out.mkdir(parents=True, exist_ok=True)
    ckpt_dir = WORKSPACE_ROOT / "data" / "processed" / "cmip6_daily"

    print(">>> [Phase 3 - Script 09] Loading Level-05 physical metadata & CMIP6 30-year epoch summaries ...")
    meta_cols = [
        "HYBAS_ID", "SUB_AREA", "pop_ct_ssu", "pop_ct_usu",
        "continent", "ai_use", "snow_pct", "dor_pct", "kar_pct", "slope_deg",
        "cluster_5deg", "rep_lat", "rep_lon",
    ]
    meta = pd.read_csv(READONLY_META_4734, usecols=meta_cols)
    meta["HYBAS_ID"] = meta["HYBAS_ID"].astype(np.int64)
    # Strictly non-overlapping sub-basin human population (persons = pop_ct_ssu * 1000.0; NEVER sum pop_ct_usu!)
    meta["pop_nonoverlap_persons"] = pd.to_numeric(meta["pop_ct_ssu"], errors="coerce").fillna(0.0) * 1000.0
    meta["sub_area_km2"] = pd.to_numeric(meta["SUB_AREA"], errors="coerce").fillna(0.0)

    meta["is_active_domain"] = (pd.to_numeric(meta["ai_use"], errors="coerce").fillna(0.0) >= 0.05) & (
        pd.to_numeric(meta["snow_pct"], errors="coerce").fillna(0.0) < 80.0
    )
    active_meta = meta[meta["is_active_domain"]].copy().reset_index(drop=True)
    print(
        f"    Active global domain: {len(active_meta):,} / {len(meta):,} Level-05 watersheds | "
        f"Area: {active_meta['sub_area_km2'].sum()/1e6:.2f}M km2 | "
        f"Non-overlapping Population: {active_meta['pop_nonoverlap_persons'].sum()/1e9:.3f}B people."
    )

    obs_c15_prior = build_climate_zone_observed_c15_prior(meta)
    active_meta["obs_c15_prior"] = active_meta["HYBAS_ID"].map(obs_c15_prior)

    b2_df = pd.read_csv(p3_out / "phase3_bias2_landsurface_drought_deluge_summary.csv")
    b2_g = b2_df[(b2_df["domain"] == "Global_Active_L05_4241") & (b2_df["y_metric"] == "y_qsub_lag_eff")]
    esm_beta_map = dict(zip(b2_g["source_id"], pd.to_numeric(b2_g["beta_slope"], errors="coerce").fillna(0.0)))

    man_df = pd.read_csv(p3_out / "phase3_cmip6_daily_ensemble_manifest.csv")
    models = man_df.loc[man_df["included_in_ensemble"], "source_id"].tolist()

    hc_counts = extract_exact_event_collapse_counts(ckpt_dir, models)
    master_bs = pd.read_parquet(p3_out / "phase3_cmip6_lev05_all_basin_epochs.parquet").merge(
        hc_counts, on=["source_id", "experiment_id", "HYBAS_ID"], how="left"
    )
    for c_hc in ["n_hc_pstar74_30yr", "n_hc_pstar63_30yr", "n_hc_p80_30yr"]:
        master_bs[c_hc] = master_bs[c_hc].fillna(0).astype(np.int32)

    hist_runoff_bs = master_bs[(master_bs["experiment_id"] == "historical") & (master_bs["has_daily_mrro"])].copy()
    hist_runoff_bs["eta_sub"] = np.where(
        hist_runoff_bs["sum_p15_drought_deluge_mm_30yr"] > 1.0,
        np.clip(hist_runoff_bs["sum_qsub35_drought_deluge_mm_30yr"] / hist_runoff_bs["sum_p15_drought_deluge_mm_30yr"], 0.02, 0.90),
        np.nan,
    )
    basin_eta_prior = hist_runoff_bs.groupby("HYBAS_ID")["eta_sub"].median().to_dict()
    global_eta_med = float(np.nanmedian(list(basin_eta_prior.values())))

    # ==========================================================================
    # BUILD MODEL x SCENARIO x BASIN CONSTRAINED PROJECTION PANEL
    # ==========================================================================
    hist_all = master_bs[master_bs["experiment_id"] == "historical"].copy()
    proj_records: List[pd.DataFrame] = []

    for scen in ["ssp245", "ssp585"]:
        fut_all = master_bs[master_bs["experiment_id"] == scen].copy()
        m_pair = active_meta.merge(
            hist_all.add_suffix("_hist"), left_on="HYBAS_ID", right_on="HYBAS_ID_hist", how="inner"
        ).merge(
            fut_all.add_suffix("_fut"),
            left_on=["HYBAS_ID", "source_id_hist"],
            right_on=["HYBAS_ID_fut", "source_id_fut"],
            how="inner",
        )
        m_pair["source_id"] = m_pair["source_id_hist"]
        m_pair["scenario"] = scen

        m_pair["freq_hist_dec"] = m_pair["whiplash_freq_per_decade_hist"]
        m_pair["freq_fut_dec"] = m_pair["whiplash_freq_per_decade_fut"]
        m_pair["delta_freq_dec"] = m_pair["freq_fut_dec"] - m_pair["freq_hist_dec"]

        m_pair["hc_freq_hist_dec"] = m_pair["n_highconc_whiplash_c040_30yr_hist"].values.astype(np.float64) / 3.0
        m_pair["hc_freq_fut_dec"] = m_pair["n_highconc_whiplash_c040_30yr_fut"].values.astype(np.float64) / 3.0
        m_pair["delta_hc_freq_dec"] = m_pair["hc_freq_fut_dec"] - m_pair["hc_freq_hist_dec"]

        c15_h = m_pair["mean_c15_drought_deluge_hist"].fillna(m_pair["mean_c15_all_deluge_hist"]).fillna(0.24)
        c15_f = m_pair["mean_c15_drought_deluge_fut"].fillna(m_pair["mean_c15_all_deluge_fut"]).fillna(c15_h)
        m_pair["c15_dd_hist"] = c15_h
        m_pair["c15_dd_fut"] = c15_f
        m_pair["delta_c15_dd"] = c15_f - c15_h

        m_pair["c15_fut_constrained"] = np.clip(m_pair["obs_c15_prior"] + m_pair["delta_c15_dd"], 0.15, 0.95)
        m_pair["c15_hist_constrained"] = np.clip(m_pair["obs_c15_prior"], 0.15, 0.95)

        p_dd_yr_mm = m_pair["sum_p15_drought_deluge_mm_30yr_fut"].values.astype(np.float64) / 30.0
        p_dd_hist_yr_mm = m_pair["sum_p15_drought_deluge_mm_30yr_hist"].values.astype(np.float64) / 30.0
        area_km2 = m_pair["sub_area_km2"].values.astype(np.float64)
        vol_p_dd_km3_yr = p_dd_yr_mm * area_km2 * 1e-6

        eta_prior_arr = m_pair["HYBAS_ID"].map(basin_eta_prior).fillna(global_eta_med).values.astype(np.float64)
        qsub_fut_yr_mm = np.where(
            m_pair["has_daily_mrro_fut"].values & m_pair["sum_qsub35_drought_deluge_mm_30yr_fut"].notna().values,
            m_pair["sum_qsub35_drought_deluge_mm_30yr_fut"].fillna(0.0).values / 30.0,
            p_dd_yr_mm * eta_prior_arr,
        )
        raw_qsub_km3_yr = qsub_fut_yr_mm * area_km2 * 1e-6

        beta_esm_45 = np.array([3.0 * esm_beta_map.get(s, 0.0) for s in m_pair["source_id"]], dtype=np.float64)
        slope_gap_river = np.maximum(0.0, beta_esm_45 - BETA_OBS_RIVER_REC45)
        slope_gap_aquifer = np.maximum(0.0, beta_esm_45 - BETA_OBS_AQUIFER_SY08)

        excess_c15 = np.maximum(0.0, m_pair["c15_fut_constrained"].values - C15_SOAK_REF)

        phantom_river_km3_yr = np.minimum(0.85 * raw_qsub_km3_yr, vol_p_dd_km3_yr * slope_gap_river * excess_c15)
        phantom_aquifer_km3_yr = np.minimum(0.85 * raw_qsub_km3_yr, vol_p_dd_km3_yr * slope_gap_aquifer * excess_c15)

        m_pair["vol_deluge_rain_km3_yr"] = vol_p_dd_km3_yr
        m_pair["raw_esm_qsub_km3_yr"] = raw_qsub_km3_yr
        m_pair["constrained_river_qsub_km3_yr"] = raw_qsub_km3_yr - phantom_river_km3_yr
        m_pair["phantom_recharge_river_km3_yr"] = phantom_river_km3_yr
        m_pair["constrained_aquifer_qsub_km3_yr"] = raw_qsub_km3_yr - phantom_aquifer_km3_yr
        m_pair["phantom_recharge_aquifer_km3_yr"] = phantom_aquifer_km3_yr

        qpk_eff_hist = MEAN_OBS_QPEAK_SOAK + BETA_OBS_QPEAK_DD * np.maximum(0.0, m_pair["c15_hist_constrained"].values - C15_SOAK_REF)
        qpk_eff_fut = MEAN_OBS_QPEAK_SOAK + BETA_OBS_QPEAK_DD * excess_c15
        m_pair["compound_flood_index_hist"] = p_dd_hist_yr_mm * qpk_eff_hist
        m_pair["compound_flood_index_fut"] = p_dd_yr_mm * qpk_eff_fut

        keep_c = [
            "source_id", "scenario", "HYBAS_ID", "continent", "sub_area_km2", "pop_nonoverlap_persons",
            "has_daily_mrro_fut",
            "freq_hist_dec", "freq_fut_dec", "delta_freq_dec",
            "hc_freq_hist_dec", "hc_freq_fut_dec", "delta_hc_freq_dec",
            "c15_dd_hist", "c15_dd_fut", "delta_c15_dd", "c15_fut_constrained",
            "n_drought_terms_p50_30yr_hist", "n_drought_terms_p50_30yr_fut",
            "n_drought_gt_pstar74_30yr_hist", "n_drought_gt_pstar74_30yr_fut",
            "n_drought_gt_pstar63_30yr_hist", "n_drought_gt_pstar63_30yr_fut",
            "n_hc_pstar74_30yr_hist", "n_hc_pstar74_30yr_fut",
            "n_hc_pstar63_30yr_hist", "n_hc_pstar63_30yr_fut",
            "n_hc_p80_30yr_hist", "n_hc_p80_30yr_fut",
            "vol_deluge_rain_km3_yr", "raw_esm_qsub_km3_yr",
            "constrained_river_qsub_km3_yr", "phantom_recharge_river_km3_yr",
            "constrained_aquifer_qsub_km3_yr", "phantom_recharge_aquifer_km3_yr",
            "compound_flood_index_hist", "compound_flood_index_fut",
        ]
        proj_records.append(m_pair[keep_c])

    proj_panel = pd.concat(proj_records, ignore_index=True)

    # ==========================================================================
    # AGGREGATE GLOBAL & CONTINENTAL MULTI-MODEL TABLES (MEDIAN, MEAN, IQR, P10-P90)
    # ==========================================================================
    regions = ["GLOBAL_ACTIVE_4241"] + sorted(active_meta["continent"].dropna().unique().tolist())
    global_table_rows: List[Dict[str, Any]] = []
    per_model_global_rows: List[Dict[str, Any]] = []

    for scen in ["ssp245", "ssp585"]:
        sc_df = proj_panel[proj_panel["scenario"] == scen]
        for reg in regions:
            reg_df = sc_df if reg == "GLOBAL_ACTIVE_4241" else sc_df[sc_df["continent"] == reg]
            reg_meta = active_meta if reg == "GLOBAL_ACTIVE_4241" else active_meta[active_meta["continent"] == reg]
            tot_area_mkm2 = float(reg_meta["sub_area_km2"].sum()) / 1e6
            tot_pop_m = float(reg_meta["pop_nonoverlap_persons"].sum()) / 1e6

            m_stats: List[Dict[str, Any]] = []
            for sid, m_sub in reg_df.groupby("source_id", sort=True):
                w_area = m_sub["sub_area_km2"].values.astype(np.float64)
                w_sum = max(float(np.sum(w_area)), 1.0)

                f_h = float(np.sum(m_sub["freq_hist_dec"].values * w_area) / w_sum)
                f_f = float(np.sum(m_sub["freq_fut_dec"].values * w_area) / w_sum)

                hcf_h = float(np.sum(m_sub["hc_freq_hist_dec"].values * w_area) / w_sum)
                hcf_f = float(np.sum(m_sub["hc_freq_fut_dec"].values * w_area) / w_sum)
                rel_hcf_pct = 100.0 * (hcf_f - hcf_h) / max(hcf_h, 1e-6)

                dc15 = float(np.sum(m_sub["delta_c15_dd"].values * w_area) / w_sum)

                # Exact pooled drought-termination denominators (eliminates 0/0 zero-filling bias in wet-trending basins)
                dt_sum_h = max(float(m_sub["n_drought_terms_p50_30yr_hist"].sum()), 1.0)
                dt_sum_f = max(float(m_sub["n_drought_terms_p50_30yr_fut"].sum()), 1.0)

                s74_all_h = 100.0 * float(m_sub["n_drought_gt_pstar74_30yr_hist"].sum()) / dt_sum_h
                s74_all_f = 100.0 * float(m_sub["n_drought_gt_pstar74_30yr_fut"].sum()) / dt_sum_f
                s63_all_h = 100.0 * float(m_sub["n_drought_gt_pstar63_30yr_hist"].sum()) / dt_sum_h
                s63_all_f = 100.0 * float(m_sub["n_drought_gt_pstar63_30yr_fut"].sum()) / dt_sum_f

                hc74_h = 100.0 * float(m_sub["n_hc_pstar74_30yr_hist"].sum()) / dt_sum_h
                hc74_f = 100.0 * float(m_sub["n_hc_pstar74_30yr_fut"].sum()) / dt_sum_f
                hc63_h = 100.0 * float(m_sub["n_hc_pstar63_30yr_hist"].sum()) / dt_sum_h
                hc63_f = 100.0 * float(m_sub["n_hc_pstar63_30yr_fut"].sum()) / dt_sum_f
                hc80_h = 100.0 * float(m_sub["n_hc_p80_30yr_hist"].sum()) / dt_sum_h
                hc80_f = 100.0 * float(m_sub["n_hc_p80_30yr_fut"].sum()) / dt_sum_f

                raw_q = float(m_sub["raw_esm_qsub_km3_yr"].sum())
                ph_riv = float(m_sub["phantom_recharge_river_km3_yr"].sum())
                ph_aqu = float(m_sub["phantom_recharge_aquifer_km3_yr"].sum())
                ph_riv_pct = 100.0 * ph_riv / max(raw_q, 1e-6)
                ph_aqu_pct = 100.0 * ph_aqu / max(raw_q, 1e-6)

                cf_h = float(np.sum(m_sub["compound_flood_index_hist"].values * w_area) / w_sum)
                cf_f = float(np.sum(m_sub["compound_flood_index_fut"].values * w_area) / w_sum)
                cf_amp_pct = 100.0 * (cf_f - cf_h) / max(cf_h, 1e-6)

                # Exposed population (millions, strictly non-overlapping pop_ct_ssu * 1000.0):
                # 1) Basins with intensifying high-conc whiplash OR whiplash frequency + phantom recharge loss + compound flood amplification
                hot_mask = (
                    ((m_sub["delta_hc_freq_dec"].values > 0.0) | (m_sub["delta_freq_dec"].values > 0.0))
                    & (m_sub["phantom_recharge_river_km3_yr"].values > 0.0)
                    & (m_sub["compound_flood_index_fut"].values > m_sub["compound_flood_index_hist"].values)
                )
                sev_mask = hot_mask & (
                    m_sub["compound_flood_index_fut"].values >= 1.25 * np.maximum(m_sub["compound_flood_index_hist"].values, 1e-6)
                )

                pop_hot_m = float(m_sub.loc[hot_mask, "pop_nonoverlap_persons"].sum()) / 1e6
                pop_sev_m = float(m_sub.loc[sev_mask, "pop_nonoverlap_persons"].sum()) / 1e6

                rec_m = {
                    "scenario": scen,
                    "region": reg,
                    "source_id": str(sid),
                    "has_direct_daily_mrro": bool(m_sub["has_daily_mrro_fut"].iloc[0]),
                    "freq_all_whiplash_hist_dec": f_h,
                    "freq_all_whiplash_fut_dec": f_f,
                    "delta_freq_all_whiplash_dec": f_f - f_h,
                    "freq_highconc_whiplash_hist_dec": hcf_h,
                    "freq_highconc_whiplash_fut_dec": hcf_f,
                    "delta_freq_highconc_whiplash_dec": hcf_f - hcf_h,
                    "rel_delta_freq_highconc_pct": rel_hcf_pct,
                    "delta_c15_1d": dc15,
                    "share_all_pstar74_fut_pct": s74_all_f,
                    "delta_share_all_pstar74_pp": s74_all_f - s74_all_h,
                    "share_all_pstar63_fut_pct": s63_all_f,
                    "delta_share_all_pstar63_pp": s63_all_f - s63_all_h,
                    "share_highconc_pstar74_hist_pct": hc74_h,
                    "share_highconc_pstar74_fut_pct": hc74_f,
                    "delta_share_highconc_pstar74_pp": hc74_f - hc74_h,
                    "share_highconc_pstar63_hist_pct": hc63_h,
                    "share_highconc_pstar63_fut_pct": hc63_f,
                    "delta_share_highconc_pstar63_pp": hc63_f - hc63_h,
                    "share_highconc_p80_fut_pct": hc80_f,
                    "delta_share_highconc_p80_pp": hc80_f - hc80_h,
                    "raw_esm_deluge_qsub_km3_yr": raw_q,
                    "phantom_recharge_river_km3_yr": ph_riv,
                    "phantom_recharge_river_pct": ph_riv_pct,
                    "phantom_recharge_aquifer_km3_yr": ph_aqu,
                    "phantom_recharge_aquifer_pct": ph_aqu_pct,
                    "compound_flood_surge_amp_pct": cf_amp_pct,
                    "exposed_pop_compound_whiplash_M": pop_hot_m,
                    "exposed_pop_severe_ge25pct_M": pop_sev_m,
                }
                m_stats.append(rec_m)
                if reg == "GLOBAL_ACTIVE_4241":
                    per_model_global_rows.append({k: (round(v, 4) if isinstance(v, float) else v) for k, v in rec_m.items()})

            mdf = pd.DataFrame(m_stats)
            for metric_key in [
                "freq_all_whiplash_hist_dec", "freq_all_whiplash_fut_dec", "delta_freq_all_whiplash_dec",
                "freq_highconc_whiplash_hist_dec", "freq_highconc_whiplash_fut_dec",
                "delta_freq_highconc_whiplash_dec", "rel_delta_freq_highconc_pct",
                "delta_c15_1d",
                "share_all_pstar74_fut_pct", "delta_share_all_pstar74_pp",
                "share_all_pstar63_fut_pct", "delta_share_all_pstar63_pp",
                "share_highconc_pstar74_hist_pct", "share_highconc_pstar74_fut_pct", "delta_share_highconc_pstar74_pp",
                "share_highconc_pstar63_hist_pct", "share_highconc_pstar63_fut_pct", "delta_share_highconc_pstar63_pp",
                "share_highconc_p80_fut_pct", "delta_share_highconc_p80_pp",
                "raw_esm_deluge_qsub_km3_yr",
                "phantom_recharge_river_km3_yr", "phantom_recharge_river_pct",
                "phantom_recharge_aquifer_km3_yr", "phantom_recharge_aquifer_pct",
                "compound_flood_surge_amp_pct",
                "exposed_pop_compound_whiplash_M", "exposed_pop_severe_ge25pct_M",
            ]:
                dist = summarize_ensemble_dist(mdf[metric_key].values)
                global_table_rows.append({
                    "scenario": scen,
                    "region": reg,
                    "n_models": int(len(mdf)),
                    "region_area_Mkm2": round(tot_area_mkm2, 3),
                    "region_total_pop_M": round(tot_pop_m, 2),
                    "metric": metric_key,
                    **dist,
                })

            if reg == "GLOBAL_ACTIVE_4241":
                mdf_dir = mdf[mdf["has_direct_daily_mrro"]]
                for metric_key in [
                    "raw_esm_deluge_qsub_km3_yr",
                    "phantom_recharge_river_km3_yr", "phantom_recharge_river_pct",
                    "phantom_recharge_aquifer_km3_yr", "phantom_recharge_aquifer_pct",
                ]:
                    dist_d = summarize_ensemble_dist(mdf_dir[metric_key].values)
                    global_table_rows.append({
                        "scenario": scen,
                        "region": "GLOBAL_DIRECT_DAILY_MRRO_6MODELS",
                        "n_models": int(len(mdf_dir)),
                        "region_area_Mkm2": round(tot_area_mkm2, 3),
                        "region_total_pop_M": round(tot_pop_m, 2),
                        "metric": metric_key,
                        **dist_d,
                    })

    basin_med = proj_panel.groupby(["scenario", "HYBAS_ID", "continent"], as_index=False).agg(
        sub_area_km2=("sub_area_km2", "first"),
        pop_nonoverlap_persons=("pop_nonoverlap_persons", "first"),
        med_freq_hist_dec=("freq_hist_dec", "median"),
        med_freq_fut_dec=("freq_fut_dec", "median"),
        med_delta_freq_dec=("delta_freq_dec", "median"),
        med_hc_freq_hist_dec=("hc_freq_hist_dec", "median"),
        med_hc_freq_fut_dec=("hc_freq_fut_dec", "median"),
        med_delta_hc_freq_dec=("delta_hc_freq_dec", "median"),
        med_delta_c15_dd=("delta_c15_dd", "median"),
        med_raw_esm_qsub_km3_yr=("raw_esm_qsub_km3_yr", "median"),
        med_phantom_river_km3_yr=("phantom_recharge_river_km3_yr", "median"),
        med_phantom_aquifer_km3_yr=("phantom_recharge_aquifer_km3_yr", "median"),
        med_compound_flood_hist=("compound_flood_index_hist", "median"),
        med_compound_flood_fut=("compound_flood_index_fut", "median"),
        model_agreement_hc_freq_inc_share=("delta_hc_freq_dec", lambda s: float(np.mean(s > 0.0))),
    )

    summary_df = pd.DataFrame(global_table_rows)
    per_model_df = pd.DataFrame(per_model_global_rows)

    for nm, dfo in [("summary_df", summary_df), ("per_model_df", per_model_df), ("basin_med", basin_med)]:
        nan_cnt = int(dfo.isna().sum().sum())
        if nan_cnt > 0:
            raise ValueError(f"[AUDIT FAILURE] {nm} contains {nan_cnt} NaNs:\n{dfo.isna().sum()}")

    f_sum = assert_safe_write(p3_out / "phase3_constrained_projections_and_exposure_summary.csv")
    f_mod = assert_safe_write(p3_out / "phase3_per_model_global_projections.csv")
    f_bas = assert_safe_write(p3_out / "phase3_lev05_multimodel_median_map_table.csv")

    summary_df.to_csv(f_sum, index=False)
    per_model_df.to_csv(f_mod, index=False)
    basin_med.to_csv(f_bas, index=False)

    print("\n" + "=" * 145)
    print("GLOBAL MULTI-MODEL CONSTRAINED PROJECTIONS, PHANTOM RECHARGE & POPULATION EXPOSURE (1985-2014 -> 2071-2100)")
    print("=" * 145)
    g_show = summary_df[summary_df["region"].isin(["GLOBAL_ACTIVE_4241", "GLOBAL_DIRECT_DAILY_MRRO_6MODELS"])]
    print(g_show[[
        "scenario", "region", "n_models", "metric", "median", "mean", "iqr_q25", "iqr_q75", "p10", "p90", "n_models_positive",
    ]].to_string(index=False))
    print("=" * 145)

    manifest = {
        "script": "src/09_phase3_constrained_projections_and_exposure.py",
        "elapsed_sec": round(time.time() - t0, 2),
        "n_active_basins": int(len(active_meta)),
        "active_area_Mkm2": round(float(active_meta["sub_area_km2"].sum() / 1e6), 4),
        "active_nonoverlap_pop_B": round(float(active_meta["pop_nonoverlap_persons"].sum() / 1e9), 4),
        "zero_nan_verified": True,
        "outputs": {
            p.name: {"rows": int(len(dfo)), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            for p, dfo in [(f_sum, summary_df), (f_mod, per_model_df), (f_bas, basin_med)]
        },
    }
    (assert_safe_write(p3_out / "phase3_script09_manifest.json")).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[COMPLETED] Script 09 in {time.time() - t0:.1f}s | Zero NaNs verified.")


if __name__ == "__main__":
    main()
