#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 3 — Script 08: Dual Structural CMIP6 Bias Diagnosis (Meteorological Smearing & Land-Surface Insensitivity)
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

Diagnoses and tests across gauged host BasinATLAS Level-05 watersheds (5-deg spatial cluster SEs):
  1. Bias 1 (Meteorological Whiplash Smearing Bias):
     CMIP6 historical deluge sub-spell concentration C15_1d and high-concentration share (C15_1d >= 0.40)
     vs observed Caravan (4,638 river gauges in 470 L05 basins) and NOAA CPC at USGS boreholes (1,817 wells in 143 L05 basins).
  2. Bias 2 (Land-Surface Phase-Transition Insensitivity Bias):
     Pooled Within-(Basin x Season) FE interaction regressions (Pooled_Mag4, Pooled_Drought_x_Mag4, and Pooled_Deluge_P80)
     on CMIP6 daily hydrological outputs (y_qsub_lag_eff, y_qlow_lag_eff, y_qblh_lag_eff, y_qpeak_eff, y_qspeak_eff)
     contrasted against locked Phase 1/2 observational recharge phase flips.

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY strictly limited to BasinATLAS_v10_lev05.gpkg & lev05_4734_master_meta.csv.
  3. ZERO biological or surface-flux-partitioning variables loaded, computed, or mentioned.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import hashlib
import json
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy import stats

warnings.filterwarnings("ignore", category=RuntimeWarning)

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_BASINATLAS_GPKG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg")
READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


# ==============================================================================
# 1. SPATIAL MATCHING OF CARAVAN & USGS BOREHOLES TO HOST LEVEL-05 WATERSHEDS
# ==============================================================================
def build_observed_host_lev05_benchmarks(meta_4734: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Spatially matches 4,638 Caravan basins and 1,817 USGS boreholes to their host Level-05
    watersheds in lev05_4734_master_meta.csv and computes observed historical C15_1d & high-conc shares,
    plus attaches host HYBAS_ID to Tier 1 events for apples-to-apples Level-05 hydrological regressions.
    """
    ba = gpd.read_file(READONLY_BASINATLAS_GPKG, columns=["HYBAS_ID", "geometry"])
    ba["HYBAS_ID"] = ba["HYBAS_ID"].astype(np.int64)

    cm_path = WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638" / "caravan_4638_meta_clean.csv"
    cm = pd.read_csv(cm_path, usecols=["gauge_id", "gauge_lat", "gauge_lon"])
    cm["gauge_id"] = cm["gauge_id"].astype(str)
    pts = gpd.GeoDataFrame(cm, geometry=gpd.points_from_xy(cm["gauge_lon"], cm["gauge_lat"]), crs="EPSG:4326")
    joined = gpd.sjoin(pts, ba, how="left", predicate="within")
    joined = joined[~joined.index.duplicated(keep="first")].copy()
    miss = joined["HYBAS_ID"].isna()
    if miss.any():
        near = gpd.sjoin_nearest(pts.loc[miss], ba, how="left", max_distance=0.5)
        near = near[~near.index.duplicated(keep="first")]
        joined.loc[miss, "HYBAS_ID"] = near["HYBAS_ID"].values
    g_to_hybas = dict(zip(joined["gauge_id"], joined["HYBAS_ID"].astype(np.int64)))

    # Load locked Phase 1 Tier 1 & Tier 2 event panels (strictly non-biological physical physical columns!)
    p1_dir = WORKSPACE_ROOT / "outputs" / "phase1"
    t1 = pd.read_parquet(
        p1_dir / "phase1_tier1_4638_anchored_events.parquet",
        columns=[
            "station_id", "year", "season", "fe_st_season", "cluster_5deg",
            "ant90_pct", "fwd15_pct", "p15_mm", "ptail_mm", "c15_1d",
            "ctrl_p1", "ctrl_logp", "ctrl_ptail",
            "y_qpeak_eff", "y_qfe_lh", "y_qb_lag_eff", "y_qlow_lag_eff",
        ],
    )
    t1["HYBAS_ID"] = t1["station_id"].astype(str).map(g_to_hybas)
    t1 = t1.dropna(subset=["HYBAS_ID"]).copy()
    t1["HYBAS_ID"] = t1["HYBAS_ID"].astype(np.int64)

    t2 = pd.read_parquet(
        p1_dir / "phase1_tier2_1816_anchored_events.parquet",
        columns=[
            "station_id", "year", "season", "hybas_lev05_id", "cluster_5deg",
            "ant90_pct", "fwd15_pct", "p15_mm", "ptail_mm", "c15_1d", "y_dh_eff",
        ],
    )
    t2["HYBAS_ID"] = t2["hybas_lev05_id"].astype(np.int64)

    # Host Level-05 observed meteorological benchmarks (1985-2014 overlap & full record; note Caravan is 1980-2020, CPC is 1999-2024)
    def _agg_obs_host(ev_df: pd.DataFrame) -> pd.DataFrame:
        del_df = ev_df[ev_df["fwd15_pct"] >= 0.80].copy()
        dd_df = ev_df[(ev_df["ant90_pct"] <= 0.25) & (ev_df["fwd15_pct"] >= 0.80)].copy()

        g_del = del_df.groupby("HYBAS_ID", as_index=False).agg(
            obs_n_deluge=("c15_1d", "count"),
            obs_c15_all_deluge=("c15_1d", "mean"),
        )
        dd_df["is_c040"] = (dd_df["c15_1d"] >= 0.40).astype(np.float64)
        g_dd = dd_df.groupby("HYBAS_ID", as_index=False).agg(
            obs_n_drought_deluge=("c15_1d", "count"),
            obs_c15_drought_deluge=("c15_1d", "mean"),
            obs_share_dd_c040=("is_c040", "mean"),
        )
        out = g_del.merge(g_dd, on="HYBAS_ID", how="outer").merge(
            meta_4734[["HYBAS_ID", "cluster_5deg", "continent", "SUB_AREA"]], on="HYBAS_ID", how="left"
        )
        return out

    obs_caravan_l05 = _agg_obs_host(t1[t1["year"].between(1985, 2014)])
    obs_usgs_l05 = _agg_obs_host(t2)
    return obs_caravan_l05, obs_usgs_l05, t1, t2


# ==============================================================================
# 2. CLUSTER-ROBUST PAIRED DIFFERENCE TEST (BIAS 1: METEOROLOGICAL SMEARING)
# ==============================================================================
def paired_cluster_bias_test(
    df_merged: pd.DataFrame,
    esm_col: str,
    obs_col: str,
    cluster_col: str = "cluster_5deg",
) -> Dict[str, Any]:
    sub = df_merged[[esm_col, obs_col, cluster_col, "HYBAS_ID"]].replace([np.inf, -np.inf], np.nan).dropna().copy()
    n_b = len(sub)
    if n_b < 15:
        raise ValueError(f"Insufficient matched host basins ({n_b}) for paired cluster test.")

    diff = (sub[esm_col] - sub[obs_col]).values.astype(np.float64)
    obs_mean = float(sub[obs_col].mean())
    esm_mean = float(sub[esm_col].mean())
    mean_diff = float(np.mean(diff))
    rel_bias_pct = 100.0 * mean_diff / abs(obs_mean) if abs(obs_mean) > 1e-9 else 0.0
    pct_basins_neg = 100.0 * float(np.mean(diff < 0.0))

    c_codes, c_uniques = pd.factorize(sub[cluster_col], sort=True)
    n_clust = len(c_uniques)
    resid = diff - mean_diff
    c_scores = np.zeros(n_clust, dtype=np.float64)
    np.add.at(c_scores, c_codes, resid)
    se_cr1 = float(np.sqrt((n_clust / max(1.0, n_clust - 1.0)) * np.sum(c_scores ** 2) / (float(n_b) ** 2)))
    t_stat = mean_diff / max(se_cr1, 1e-15)
    p_val = float(2.0 * stats.t.sf(abs(t_stat), df=max(1, n_clust - 1)))

    return {
        "n_host_lev05_basins": int(n_b),
        "n_clusters_5deg": int(n_clust),
        "obs_mean": round(obs_mean, 5),
        "esm_mean": round(esm_mean, 5),
        "bias_esm_minus_obs": round(mean_diff, 5),
        "rel_bias_pct": round(rel_bias_pct, 2),
        "pct_basins_smeared_lt_obs": round(pct_basins_neg, 2),
        "se_cluster": round(se_cr1, 5),
        "t_stat": round(t_stat, 3),
        "p_value": p_val,
    }


# ==============================================================================
# 3. POOLED WITHIN-(BASIN x SEASON) FE INTERACTION OLS (EXACT PHASE 1 PROTOCOL)
# ==============================================================================
def prep_cmip6_fe_panel(ev_df: pd.DataFrame, meta_4734: pd.DataFrame) -> pd.DataFrame:
    out = ev_df.merge(meta_4734[["HYBAS_ID", "cluster_5deg"]], on="HYBAS_ID", how="left")
    out["fe_st_season"] = out["HYBAS_ID"].astype(str) + "_S" + out["season"].astype(str)
    p15 = out["p15_mm"].values.astype(np.float64)
    out["ctrl_p1"] = (p15 - np.nanmean(p15)) / max(float(np.nanstd(p15)), 1e-6)
    out["ctrl_logp"] = np.log(np.maximum(p15, 1e-3))
    out["ctrl_ptail"] = out["ptail_mm"].values.astype(np.float64)

    f15 = out["fwd15_pct"].values.astype(np.float64)
    a90 = out["ant90_pct"].values.astype(np.float64)
    out["mag4"] = np.where(
        f15 < 0.50, "1_Light_lt_P50",
        np.where(f15 < 0.80, "2_Moderate_P50_P80",
                 np.where(f15 < 0.92, "3_Heavy_P80_P92", "4_Extreme_ge_P92"))
    )
    out["ant_bin"] = np.where(a90 <= 0.25, "Drought", "NonDrought")
    out["joint_cell"] = out["ant_bin"] + "__" + out["mag4"]
    out["whiplash2x2"] = out["ant_bin"] + "__" + np.where(f15 >= 0.80, "Deluge_ge_P80", "NonDeluge_lt_P80")
    return out


def pooled_fe_interaction_ols(
    df: pd.DataFrame,
    y_col: str,
    focal_col: str,
    cell_col: str,
    fe_col: str = "fe_st_season",
    cluster_col: str = "cluster_5deg",
    contrast_pair: Optional[Tuple[str, str]] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Optional[Dict[str, Any]]]:
    req = [y_col, focal_col, cell_col, "ctrl_p1", "ctrl_logp", "ctrl_ptail", fe_col, cluster_col]
    sub = df[req].replace([np.inf, -np.inf], np.nan).dropna().copy()
    sub = sub[sub.groupby(fe_col)[y_col].transform("count") >= 2].copy()
    if len(sub) < 200:
        return {}, None

    cells = sorted([c for c in sub[cell_col].unique() if int((sub[cell_col] == c).sum()) >= 30])
    if not cells:
        return {}, None
    sub = sub[sub[cell_col].isin(cells)].copy()
    sub = sub[sub.groupby(fe_col)[y_col].transform("count") >= 2].copy()

    x_cols_list: List[np.ndarray] = []
    for cname in cells:
        m_b = (sub[cell_col] == cname).values
        mask = m_b.astype(np.float64)
        c_sub = sub.loc[m_b, focal_col].values
        x_cols_list.append((sub[focal_col].values - float(np.mean(c_sub))) * mask)

    for idx_c, cname in enumerate(cells):
        m_b = (sub[cell_col] == cname).values
        mask = m_b.astype(np.float64)
        if idx_c > 0:
            x_cols_list.append(mask)
        for vc in ("ctrl_p1", "ctrl_logp", "ctrl_ptail"):
            vv = sub.loc[m_b, vc].values
            if float(np.std(vv)) > 1e-7:
                x_cols_list.append((sub[vc].values - float(np.mean(vv))) * mask)

    X_raw = np.column_stack(x_cols_list)
    y_raw = sub[y_col].values.astype(np.float64)

    fe_codes, _ = pd.factorize(sub[fe_col], sort=False)
    n_fe = int(fe_codes.max() + 1)
    cnts = np.bincount(fe_codes).astype(np.float64)
    y = y_raw - (np.bincount(fe_codes, weights=y_raw) / cnts)[fe_codes]

    k = X_raw.shape[1]
    X = np.empty_like(X_raw)
    for j in range(k):
        X[:, j] = X_raw[:, j] - (np.bincount(fe_codes, weights=X_raw[:, j]) / cnts)[fe_codes]

    n_obs = len(y)
    clust_codes, clust_u = pd.factorize(sub[cluster_col], sort=True)
    n_clust = len(clust_u)
    if n_clust < 10 or (n_obs - n_fe - k) < 30:
        return {}, None

    XtX_inv = np.linalg.pinv(X.T @ X)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta

    c_scores = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(c_scores, clust_codes, X * resid[:, None])
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / max(1, n_obs - n_fe - k))
    cov_cr1 = c_adj * (XtX_inv @ (c_scores.T @ c_scores) @ XtX_inv)

    cell_out: Dict[str, Dict[str, Any]] = {}
    c_to_j: Dict[str, int] = {}
    for j, cname in enumerate(cells):
        c_to_j[cname] = j
        b_v = float(beta[j])
        se_v = float(np.sqrt(max(cov_cr1[j, j], 1e-18)))
        t_v = b_v / se_v
        p_v = float(2.0 * stats.t.sf(abs(t_v), df=max(1, n_clust - 1)))
        c_sub_df = sub[sub[cell_col] == cname]
        cell_out[cname] = {
            "n_cell_events": int(len(c_sub_df)),
            "n_panel_events": int(n_obs),
            "n_clusters_5deg": int(n_clust),
            "cell_y_mean": round(float(c_sub_df[y_col].mean()), 5),
            "beta_slope": round(b_v, 5),
            "se_cluster": round(se_v, 5),
            "t_stat": round(t_v, 3),
            "p_value": p_v,
        }

    wald = None
    if contrast_pair and contrast_pair[0] in c_to_j and contrast_pair[1] in c_to_j:
        i1, i0 = c_to_j[contrast_pair[0]], c_to_j[contrast_pair[1]]
        db = float(beta[i1] - beta[i0])
        vd = float(cov_cr1[i1, i1] + cov_cr1[i0, i0] - 2.0 * cov_cr1[i1, i0])
        sed = float(np.sqrt(max(vd, 1e-18)))
        td = db / sed
        pd_v = float(2.0 * stats.t.sf(abs(td), df=max(1, n_clust - 1)))
        wald = {
            "delta_beta": round(db, 5),
            "se_delta": round(sed, 5),
            "t_wald": round(td, 3),
            "p_wald": pd_v,
        }
    return cell_out, wald


def main() -> None:
    t0 = time.time()
    p3_out = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase3")
    p3_out.mkdir(parents=True, exist_ok=True)
    ckpt_dir = WORKSPACE_ROOT / "data" / "processed" / "cmip6_daily"

    print(">>> [Phase 3 - Script 08] Loading Level-05 physical metadata & building observed Caravan/USGS host benchmarks ...")
    meta_4734 = pd.read_csv(
        READONLY_META_4734,
        usecols=["HYBAS_ID", "SUB_AREA", "continent", "ai_use", "snow_pct", "cluster_5deg"],
    )
    obs_caravan_l05, obs_usgs_l05, t1_obs, _ = build_observed_host_lev05_benchmarks(meta_4734)
    gauged_l05_ids = set(obs_caravan_l05["HYBAS_ID"].tolist()) | set(obs_usgs_l05["HYBAS_ID"].tolist())
    active_global_ids = set(
        meta_4734.loc[(meta_4734["ai_use"] >= 0.05) & (meta_4734["snow_pct"].fillna(0) < 80.0), "HYBAS_ID"].tolist()
    )
    print(
        f"    Matched Caravan -> {len(obs_caravan_l05)} host Level-05 basins; USGS -> {len(obs_usgs_l05)} host Level-05 basins "
        f"(combined unique gauged Level-05 watersheds: {len(gauged_l05_ids)})."
    )

    # Estimate locked observational reference slopes on Drought__Deluge_ge_P80 (2x2 specification) for exact Bias 2 comparison
    t1_obs_prep = t1_obs.copy()
    t1_obs_prep["whiplash2x2"] = np.where(t1_obs_prep["ant90_pct"] <= 0.25, "Drought", "NonDrought") + "__" + np.where(
        t1_obs_prep["fwd15_pct"] >= 0.80, "Deluge_ge_P80", "NonDeluge_lt_P80"
    )
    obs_ref_rows: List[Dict[str, Any]] = []
    for ym_obs in ["y_qlow_lag_eff", "y_qb_lag_eff", "y_qpeak_eff"]:
        c22, w22 = pooled_fe_interaction_ols(
            t1_obs_prep, ym_obs, "c15_1d", "whiplash2x2", "fe_st_season", "cluster_5deg",
            contrast_pair=("Drought__Deluge_ge_P80", "Drought__NonDeluge_lt_P80"),
        )
        dd_cell = c22["Drought__Deluge_ge_P80"]
        obs_ref_rows.append({
            "source_id": "OBSERVED_Caravan_4638",
            "domain": "Gauged_Caravan_4638",
            "y_metric": ym_obs,
            "spec": "Pooled_Whiplash_2x2",
            "focal_cell": "Drought__Deluge_ge_P80",
            **dd_cell,
            **(w22 if w22 else {"delta_beta": 0.0, "se_delta": 0.0, "t_wald": 0.0, "p_wald": 1.0}),
        })

    man_df = pd.read_csv(p3_out / "phase3_cmip6_daily_ensemble_manifest.csv")
    active_models = man_df[man_df["included_in_ensemble"]].copy().reset_index(drop=True)

    # ==========================================================================
    # BIAS 1: METEOROLOGICAL WHIPLASH SMEARING BIAS (PER-MODEL & ENSEMBLE MEAN)
    # ==========================================================================
    print("\n>>> [Bias 1] Testing Meteorological Whiplash Smearing Bias across Caravan & USGS host Level-05 basins ...")
    bias1_rows: List[Dict[str, Any]] = []
    hist_summaries: List[pd.DataFrame] = []

    for _, mrow in active_models.iterrows():
        sid = str(mrow["source_id"])
        bs_hist = pd.read_parquet(ckpt_dir / f"{sid}__historical__basin_summary.parquet")
        hist_summaries.append(bs_hist)

        for net_name, obs_df in [("Caravan_470_HostL05", obs_caravan_l05), ("USGS_CPC_143_HostL05", obs_usgs_l05)]:
            m_df = obs_df.merge(bs_hist, on="HYBAS_ID", how="inner")
            for esm_c, obs_c, m_lbl in [
                ("mean_c15_all_deluge", "obs_c15_all_deluge", "AllDeluge_C15_1d"),
                ("mean_c15_drought_deluge", "obs_c15_drought_deluge", "DroughtDeluge_C15_1d"),
                ("share_dd_c15_ge_0p40", "obs_share_dd_c040", "DroughtDeluge_Share_C15_ge_0p40"),
            ]:
                res = paired_cluster_bias_test(m_df, esm_c, obs_c)
                res.update({"source_id": sid, "obs_network": net_name, "metric": m_lbl})
                bias1_rows.append(res)

    # Multi-Model Ensemble Mean Bias 1 test
    ens_hist = pd.concat(hist_summaries, ignore_index=True).groupby("HYBAS_ID", as_index=False).agg(
        mean_c15_all_deluge=("mean_c15_all_deluge", "mean"),
        mean_c15_drought_deluge=("mean_c15_drought_deluge", "mean"),
        share_dd_c15_ge_0p40=("share_dd_c15_ge_0p40", "mean"),
    )
    for net_name, obs_df in [("Caravan_470_HostL05", obs_caravan_l05), ("USGS_CPC_143_HostL05", obs_usgs_l05)]:
        m_df = obs_df.merge(ens_hist, on="HYBAS_ID", how="inner")
        for esm_c, obs_c, m_lbl in [
            ("mean_c15_all_deluge", "obs_c15_all_deluge", "AllDeluge_C15_1d"),
            ("mean_c15_drought_deluge", "obs_c15_drought_deluge", "DroughtDeluge_C15_1d"),
            ("share_dd_c15_ge_0p40", "obs_share_dd_c040", "DroughtDeluge_Share_C15_ge_0p40"),
        ]:
            res = paired_cluster_bias_test(m_df, esm_c, obs_c)
            res.update({"source_id": "CMIP6_MultiModel_Mean", "obs_network": net_name, "metric": m_lbl})
            bias1_rows.append(res)

    bias1_df = pd.DataFrame(bias1_rows)

    # ==========================================================================
    # BIAS 2: LAND-SURFACE PHASE-TRANSITION INSENSITIVITY BIAS
    # ==========================================================================
    print("\n>>> [Bias 2] Testing CMIP6 Land-Surface Phase-Transition Insensitivity (Pooled Basin x Season FE) ...")
    bias2_cell_rows: List[Dict[str, Any]] = []
    bias2_summary_rows: List[Dict[str, Any]] = list(obs_ref_rows)

    for _, mrow in active_models.iterrows():
        sid = str(mrow["source_id"])
        if int(mrow["day_mrro_exps"]) < 1:
            continue

        ev_hist = pd.read_parquet(ckpt_dir / f"{sid}__historical__events.parquet")
        if ev_hist["y_qlow_lag_eff"].notna().sum() < 500:
            continue

        ev_prep = prep_cmip6_fe_panel(ev_hist, meta_4734)
        has_valid_mrros = str(mrow["mrros_sanity_status"]) == "VALID_0_LE_MRROS_LE_MRRO"
        y_list = ["y_qsub_lag_eff", "y_qlow_lag_eff", "y_qblh_lag_eff", "y_qpeak_eff"]
        if has_valid_mrros:
            y_list.append("y_qspeak_eff")

        for dom_name, id_set in [
            ("Gauged_Host_L05_575", gauged_l05_ids),
            ("Global_Active_L05_4241", active_global_ids),
        ]:
            sub_dom = ev_prep[ev_prep["HYBAS_ID"].isin(id_set)].copy()
            for ym in y_list:
                # 1) Exact Phase 1 Pooled_Mag4
                cm4, wm4 = pooled_fe_interaction_ols(
                    sub_dom, ym, "c15_1d", "mag4",
                    contrast_pair=("4_Extreme_ge_P92", "2_Moderate_P50_P80"),
                )
                for cname, cdict in cm4.items():
                    bias2_cell_rows.append({
                        "source_id": sid, "domain": dom_name, "y_metric": ym,
                        "spec": "Pooled_Mag4", "cell": cname, **cdict,
                    })

                # 2) Exact Phase 1 Pooled_Drought_x_Mag4
                cd4, wd4 = pooled_fe_interaction_ols(
                    sub_dom, ym, "c15_1d", "joint_cell",
                    contrast_pair=("Drought__4_Extreme_ge_P92", "Drought__2_Moderate_P50_P80"),
                )
                for cname, cdict in cd4.items():
                    bias2_cell_rows.append({
                        "source_id": sid, "domain": dom_name, "y_metric": ym,
                        "spec": "Pooled_Drought_x_Mag4", "cell": cname, **cdict,
                    })

                # 3) Headline Drought__Deluge_ge_P80 (2x2 Whiplash specification)
                c22, w22 = pooled_fe_interaction_ols(
                    sub_dom, ym, "c15_1d", "whiplash2x2",
                    contrast_pair=("Drought__Deluge_ge_P80", "Drought__NonDeluge_lt_P80"),
                )
                if "Drought__Deluge_ge_P80" in c22:
                    bias2_summary_rows.append({
                        "source_id": sid,
                        "domain": dom_name,
                        "y_metric": ym,
                        "spec": "Pooled_Whiplash_2x2",
                        "focal_cell": "Drought__Deluge_ge_P80",
                        **c22["Drought__Deluge_ge_P80"],
                        **(w22 if w22 else {"delta_beta": 0.0, "se_delta": 0.0, "t_wald": 0.0, "p_wald": 1.0}),
                    })

    bias2_cells_df = pd.DataFrame(bias2_cell_rows)
    bias2_sum_df = pd.DataFrame(bias2_summary_rows)

    for nm, dfo in [("bias1_df", bias1_df), ("bias2_cells_df", bias2_cells_df), ("bias2_sum_df", bias2_sum_df)]:
        nan_cnt = int(dfo.isna().sum().sum())
        if nan_cnt > 0:
            raise ValueError(f"[AUDIT FAILURE] {nm} contains {nan_cnt} NaNs:\n{dfo.isna().sum()}")

    f_b1 = assert_safe_write(p3_out / "phase3_bias1_meteorological_smearing.csv")
    f_b2_cells = assert_safe_write(p3_out / "phase3_bias2_landsurface_fe_cells.csv")
    f_b2_sum = assert_safe_write(p3_out / "phase3_bias2_landsurface_drought_deluge_summary.csv")

    bias1_df.to_csv(f_b1, index=False)
    bias2_cells_df.to_csv(f_b2_cells, index=False)
    bias2_sum_df.to_csv(f_b2_sum, index=False)

    print("\n" + "=" * 142)
    print("1. BIAS 1 — CMIP6 HISTORICAL METEOROLOGICAL WHIPLASH SMEARING BIAS (C15_ESM minus C15_Obs)")
    print("=" * 142)
    b1_show = bias1_df[bias1_df["metric"].isin(["DroughtDeluge_C15_1d", "DroughtDeluge_Share_C15_ge_0p40"])]
    print(b1_show[[
        "source_id", "obs_network", "metric", "n_host_lev05_basins", "n_clusters_5deg",
        "obs_mean", "esm_mean", "bias_esm_minus_obs", "rel_bias_pct", "t_stat", "p_value",
    ]].to_string(index=False))

    print("\n" + "=" * 142)
    print("2. BIAS 2 — CMIP6 LAND-SURFACE PHASE-TRANSITION INSENSITIVITY BIAS (DROUGHT-ENDING DELUGE SLOPES)")
    print("=" * 142)
    b2_show = bias2_sum_df[bias2_sum_df["y_metric"].isin(["y_qsub_lag_eff", "y_qlow_lag_eff", "y_qb_lag_eff", "y_qpeak_eff"])]
    print(b2_show[[
        "source_id", "domain", "y_metric", "n_cell_events", "n_clusters_5deg",
        "cell_y_mean", "beta_slope", "se_cluster", "t_stat", "p_value", "delta_beta", "t_wald",
    ]].to_string(index=False))
    print("=" * 142)

    manifest = {
        "script": "src/08_phase3_cmip6_dual_bias_diagnosis.py",
        "elapsed_sec": round(time.time() - t0, 2),
        "zero_nan_verified": True,
        "outputs": {
            p.name: {"rows": int(len(dfo)), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            for p, dfo in [(f_b1, bias1_df), (f_b2_cells, bias2_cells_df), (f_b2_sum, bias2_sum_df)]
        },
    }
    (assert_safe_write(p3_out / "phase3_script08_manifest.json")).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[COMPLETED] Script 08 in {time.time() - t0:.1f}s | Zero NaNs verified.")


if __name__ == "__main__":
    main()
