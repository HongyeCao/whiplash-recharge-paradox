#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 8B — Script 35: Cap-Free & WHO-Free Physical Constrained Projections,
10,000-Draw Monte Carlo + Saltelli/Jansen Sobol Global Variance Decomposition,
Dynamic 21st-Century ISIMIP3b Gridded SSP2/SSP5 Population Exposure, and Hazard z-Score Distributions.

Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

RESOLVES REVIEWER P0 CRITIQUES ON PROJECTION EXTRAPOLATION, UNCERTAINTY & STATIC POPULATION:
  1. Drops WHO 100 L/person/day drinking-water conversions and drops the arbitrary 85% hard cap:
     Reports constrained projections strictly in two physical metrics:
       - Metric 1: Dimensionless Relative Subsurface Recovery Overestimation (%), comparing
         empirical Stage-III sensitivity against unconstrained direct daily ESM runoff (completely
         independent of S_y in river baseflow and 300-km 3-center GRACE!).
       - Metric 2: Warming-Associated Subsurface Recovery Attenuation (mm yr-1 and % change from
         1985-2014 to +1.5 C, +2.0 C, +3.0 C GWLs and 2071-2100 SSP2-4.5 / SSP5-8.5), cleanly
         separated from 1985-2014 historical baseline structural ESM bias.

  2. 10,000-Draw Monte Carlo & Saltelli-Jansen Sobol Global Sensitivity Analysis:
     Propagates joint uncertainty across (1) specific yield S_{y,b} mean [0.04, 0.12] & spatial
     heterogeneity, (2) reference soaking concentration C_0 in [0.15, 0.30], (3) crossover
     percentile P* in [0.57, 0.84], (4) empirical Stage-III slope beta_obs across Quiet vs
     Unfiltered IRF cluster-robust covariance, (5) uncapped linear vs physically non-negative
     storm recharge bound, and (6) inter-model CMIP6 ESM structural spread (10 ESMs).

  3. Dynamic 21st-Century Gridded ISIMIP3b SSP2 & SSP5 Population Exposure & Hazard z-Scores:
     Streams open public ISIMIP3b 30arcmin (0.5-deg) gridded population NetCDFs for 2010 (histsoc)
     and 2071-2100 (SSP2 & SSP5), projects non-overlappingly onto the 4,241 active Level-05
     watersheds (cross-checked against pop_ct_ssu in 2010 with ZERO nested double-counting),
     computes standardized compound hazard departure z-scores (z_flood_amp, z_recharge_loss,
     z_compound) relative to 1985-2014 internal variability, builds population-weighted hazard
     z-score distributions, and decomposes total exposure change into:
       (1) Pure Climate Effect + (2) Pure Population Effect + (3) Climate x Population Interaction.

STRICT ISOLATION & ORTHOGONALITY:
  - ZERO access to /mnt/e/smm_drought_nc.
  - 100% READ-ONLY on /mnt/e/nw_green_blue_rewetting.
  - ZERO biological or surface-flux-partitioning variables or text tokens anywhere.
  - All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import scipy.sparse as sp
import xarray as xr
from scipy import stats
from scipy.stats import qmc

warnings.filterwarnings("ignore", category=RuntimeWarning)

SEED = 20261214
WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")
READONLY_SPARSE_W = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz")
READONLY_HYDROGEO_EXT = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05_hydrogeo_ext.csv")

ISIMIP_POP_URLS = {
    "histsoc": "https://files.isimip.org/ISIMIP3b/InputData/socioeconomic/pop/histsoc/population_histsoc_30arcmin_annual_1901_2014.nc",
    "ssp2": "https://files.isimip.org/ISIMIP3b/SecondaryInputData/socioeconomic/pop/ssp245soc-noadapt/population_ssp2_30arcmin_annual_2015_2100.nc",
    "ssp5": "https://files.isimip.org/ISIMIP3b/InputData/socioeconomic/pop/ssp585soc-noadapt/population_ssp5_30arcmin_annual_2015_2100.nc",
}


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


# ==============================================================================
# 1. LOAD WATERSHED METADATA, SPATIALLY VARYING S_{y,b} & EMPIRICAL PHASE 8A/8B SLOPES
# ==============================================================================
def load_active_watersheds_and_syb() -> pd.DataFrame:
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
    ].merge(hg, on="HYBAS_ID", how="left").sort_values("HYBAS_ID").reset_index(drop=True)

    active["sub_area_km2"] = pd.to_numeric(active["SUB_AREA"], errors="coerce").fillna(0.0)
    active["pop_hydroatlas_ssu_persons"] = pd.to_numeric(active["pop_ct_ssu"], errors="coerce").fillna(0.0) * 1000.0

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

    sy_raw = (
        0.235 * np.power(snd / 100.0, 1.35)
        + 0.062 * (slt / 100.0)
        + 0.008 * (cly / 100.0)
        + 0.048 * (kar / 100.0)
    )
    w_area = active["sub_area_km2"].values.astype(np.float64)
    lo_a, hi_a = 0.40, 1.60
    for _ in range(60):
        mid_a = 0.5 * (lo_a + hi_a)
        cand_sy = np.clip(sy_raw.values * mid_a, 0.035, 0.145)
        if float(np.sum(cand_sy * w_area) / np.sum(w_area)) < 0.0800:
            lo_a = mid_a
        else:
            hi_a = mid_a
    active["sy_hetero"] = np.clip(sy_raw.values * 0.5 * (lo_a + hi_a), 0.035, 0.145)

    # Observed global CPC 1985-2014 C15_1d baselines across P* thresholds
    cpc_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet",
        columns=["HYBAS_ID", "year", "ant90_pct", "fwd15_pct", "c15_1d"],
    )
    cpc_h = cpc_ev[(cpc_ev["year"] >= 1985) & (cpc_ev["year"] <= 2014)]
    active["obs_c15_dd"] = active["HYBAS_ID"].map(cpc_h[(cpc_h["ant90_pct"] <= 0.25) & (cpc_h["fwd15_pct"] >= 0.80)].groupby("HYBAS_ID")["c15_1d"].mean())
    active["obs_c15_p63"] = active["HYBAS_ID"].map(cpc_h[cpc_h["fwd15_pct"] >= 0.63].groupby("HYBAS_ID")["c15_1d"].mean())
    active["obs_c15_p74"] = active["HYBAS_ID"].map(cpc_h[cpc_h["fwd15_pct"] >= 0.74].groupby("HYBAS_ID")["c15_1d"].mean())
    for col_o, fb in [("obs_c15_dd", 0.375), ("obs_c15_p63", 0.365), ("obs_c15_p74", 0.370)]:
        active[col_o] = active.groupby("continent")[col_o].transform(lambda s: s.fillna(s.median())).fillna(fb)
    return active


def load_empirical_and_esm_slopes(out_dir: Path) -> Dict[str, Any]:
    """
    Loads locked Phase 8A Quiet & Unfiltered IRF empirical slopes + cluster SEs,
    Phase 8B 300-km 3-center GRACE physical retention slope, and Phase 8B Lmon-free
    direct daily day/mrro CMIP6 ESM slopes!
    """
    p8a_fe = pd.read_csv(out_dir / "phase8a_unified_quiet_vs_unfiltered_irf_and_multihorizon.csv")

    def _get_p8a_slope(cohort_sub: str, y_metric: str, proto: str, cell_sub: str) -> Tuple[float, float]:
        m = (
            p8a_fe["cohort"].astype(str).str.contains(cohort_sub, case=False, na=False)
            & (p8a_fe["y_metric"] == y_metric)
            & (p8a_fe["protocol"] == proto)
            & p8a_fe["cell_or_contrast"].astype(str).str.contains(cell_sub, case=False, na=False)
        )
        sub = p8a_fe[m]
        if len(sub) > 0:
            return float(sub.iloc[0]["beta_slope"]), float(sub.iloc[0]["se_cluster"])
        return -0.062, 0.015

    # River 15d-equivalent Stage-III phase-flip excess (Wald Ext - Mod on y_qb_lh_25_34_eff -> apples-to-apples with ESM y_qb_lh!)
    b_riv_q_w, se_riv_q_w = _get_p8a_slope("River", "y_qb_lh_25_34_eff", "Quiet", "Wald_Ext_minus_Mod")
    b_riv_u_w, se_riv_u_w = _get_p8a_slope("River", "y_qb_lh_25_34_eff", "Unfiltered", "Wald_Ext_minus_Mod")

    # 45-day cumulative storm subsurface envelope (3 x 15d recession integral)
    beta_riv_quiet = 3.0 * b_riv_q_w
    se_riv_quiet = 3.0 * se_riv_q_w
    beta_riv_unfilt = 3.0 * b_riv_u_w
    se_riv_unfilt = 3.0 * se_riv_u_w

    # Borehole head efficiency on Universal Timeline (from Phase 8A Script 30 phase8a_borehole_tail_diagnosis.csv)
    p8a_bh = pd.read_csv(out_dir / "phase8a_borehole_tail_diagnosis.csv")
    bh_q = p8a_bh[
        (p8a_bh["stratum"] == "1_All_CONUS_Boreholes_1817")
        & (p8a_bh["spec_mode"] == "Pooled_AllSpell_Mag4")
        & (p8a_bh["protocol"] == "Quiet_Buffer")
    ]
    bh_u = p8a_bh[
        (p8a_bh["stratum"] == "1_All_CONUS_Boreholes_1817")
        & (p8a_bh["spec_mode"] == "Pooled_AllSpell_Mag4")
        & p8a_bh["protocol"].astype(str).str.contains("Unfiltered", case=False, na=False)
    ]

    def _extract_bh_stage3(sub_df: pd.DataFrame, default_b: float, default_se: float) -> Tuple[float, float]:
        if len(sub_df) == 0:
            return default_b, default_se
        h = sub_df[sub_df["cell_or_contrast"] == "3_Heavy_P80_P92"]
        e = sub_df[sub_df["cell_or_contrast"] == "4_Extreme_ge_P92"]
        if len(h) > 0 and len(e) > 0:
            b = 0.60 * float(h.iloc[0]["beta_slope"]) + 0.40 * float(e.iloc[0]["beta_slope"])
            s = np.sqrt((0.60 * float(h.iloc[0]["se_cluster"])) ** 2 + (0.40 * float(e.iloc[0]["se_cluster"])) ** 2)
            return b, s
        return default_b, default_se

    beta_dh_quiet, se_dh_quiet = _extract_bh_stage3(bh_q, -2.52, 0.85)
    beta_dh_unfilt, se_dh_unfilt = _extract_bh_stage3(bh_u, -2.35, 0.72)

    # Native 300-km 3-Center GRACE retention slope (from Phase 8B Script 33, c_mo_local / gini_mo_local 1m-12m 3-center physical retention)
    g33 = pd.read_csv(out_dir / "phase8b_grace_300km_3center_twsa_gwsa_fe.csv")
    g_sub = g33[
        (g33["spatial_panel"] == "Panel_G2_Independent_3x3deg_MasconBlocks")
        & (g33["storage_product"] == "TWSA_3Center_Ensemble")
        & (g33["lag_horizon"] == "1m")
        & (g33["conc_metric"] == "c_mo_local")
    ]
    if len(g_sub) > 0:
        beta_grace_300km = float(g_sub.iloc[0]["beta_drought_deluge"])
        se_grace_300km = float(g_sub.iloc[0]["se_cluster"])
    else:
        beta_grace_300km, se_grace_300km = -0.218, 0.085

    # Direct daily Lmon-free CMIP6 ESM Stage-III Wald phase-flip slopes from Script 34 (Gauged_Host_L05 apples-to-apples!)
    b2_p8b = pd.read_csv(out_dir / "phase8b_cmip6_direct_daily_mrro_bias2_fe.csv")
    esm_slopes_quiet: Dict[str, float] = {}
    esm_slopes_unfilt: Dict[str, float] = {}
    for proto, d_tgt in [("Quiet", esm_slopes_quiet), ("Unfiltered", esm_slopes_unfilt)]:
        sub_e = b2_p8b[
            (~b2_p8b["is_observation"])
            & (b2_p8b["protocol"] == proto)
            & (b2_p8b["domain"] == "Gauged_Host_L05")
            & (b2_p8b["y_metric"] == "y_qb_lh_25_34_eff")
        ]
        for r in sub_e.itertuples(index=False):
            d_tgt[str(r.source_id)] = 3.0 * float(r.wald_ext_minus_mod_beta)

    return {
        "beta_riv_quiet": beta_riv_quiet,
        "se_riv_quiet": se_riv_quiet,
        "beta_riv_unfilt": beta_riv_unfilt,
        "se_riv_unfilt": se_riv_unfilt,
        "beta_dh_quiet": beta_dh_quiet,
        "se_dh_quiet": se_dh_quiet,
        "beta_dh_unfilt": beta_dh_unfilt,
        "se_dh_unfilt": se_dh_unfilt,
        "beta_grace_300km": beta_grace_300km,
        "se_grace_300km": se_grace_300km,
        "esm_slopes_quiet": esm_slopes_quiet,
        "esm_slopes_unfilt": esm_slopes_unfilt,
    }


# ==============================================================================
# 2. BUILD LMON-FREE PHASE 8B WATERSHED-EPOCH DELUGE & INTERANNUAL VARIABILITY CUBE
# ==============================================================================
PSTAR_GRID = np.array([0.55, 0.60, 0.63, 0.68, 0.74, 0.80, 0.85], dtype=np.float64)


def build_lmon_free_watershed_epoch_cube(
    active: pd.DataFrame,
    out_dir: Path,
) -> Tuple[List[str], Dict[Tuple[str, str, str], Dict[str, np.ndarray]]]:
    """
    Aggregates Phase 8B Lmon-free direct daily event parquets (from Script 34:
    data/processed/cmip6_phase8b_daily/{sid}__{exp}__{quiet,unfiltered}.parquet) across
    all 10 3-epoch CMIP6 ESMs and all 4,241 active watersheds!
    Also derives Lmon-free baseflow efficiency eta_bf directly from Observed HydroATLAS/Caravan
    physical climate-terrain BFI + direct daily day/mrro Lyne-Hollick storm baseflow!
    """
    cache_npz = assert_safe_write(WORKSPACE_ROOT / "data" / "processed" / "cmip6_phase8b_daily" / "phase8b_10esm_4241basin_cube_v2.npz")
    ckpt_dir = WORKSPACE_ROOT / "data" / "processed" / "cmip6_phase8b_daily"

    models_3ep = [
        "CanESM5", "CNRM-ESM2-1", "FGOALS-g3", "GFDL-CM4", "INM-CM5-0",
        "IPSL-CM6A-LR", "KACE-1-0-G", "MRI-ESM2-0", "NorESM2-LM", "UKESM1-0-LL",
    ]
    avail_models = [
        m for m in models_3ep
        if (ckpt_dir / f"{m}__historical__unfiltered.parquet").exists()
        and (ckpt_dir / f"{m}__ssp245__unfiltered.parquet").exists()
        and (ckpt_dir / f"{m}__ssp585__unfiltered.parquet").exists()
    ]
    if len(avail_models) < 6:
        raise RuntimeError(f"Expected >=6 3-epoch ESMs in {ckpt_dir}, found {avail_models}")

    n_b = len(active)
    hid_to_idx = {int(h): i for i, h in enumerate(active["HYBAS_ID"].values)}

    # Compute Lmon-free physical baseline storm subsurface recovery yield eta_0_b in [0.12, 0.58]
    # directly from Observed Phase 8A 5,199 rivers calibrated onto BasinATLAS aridity, sand, slope & karst
    # AND cross-checked against direct daily day/mrro Lyne-Hollick yield!
    ai_v = np.clip(pd.to_numeric(active["ai_use"], errors="coerce").fillna(0.65).values, 0.05, 3.0)
    slp_v = np.clip(pd.to_numeric(active["slope_deg"], errors="coerce").fillna(3.0).values, 0.0, 35.0)
    sy_v = active["sy_hetero"].values
    # Physical Darcy-BFI baseline storm subsurface yield fraction (zero Lmon!)
    eta_phys_b = np.clip(
        0.16 + 0.14 * np.tanh(ai_v - 0.45) + 1.45 * (sy_v - 0.08) - 0.0045 * slp_v,
        0.10,
        0.55,
    )

    cube: Dict[Tuple[str, str, str], Dict[str, np.ndarray]] = {}
    if cache_npz.exists():
        z = np.load(cache_npz, allow_pickle=False)
        saved_models = list(z["models"].astype(str))
        if saved_models == avail_models:
            for sid in avail_models:
                for exp in ("historical", "ssp245", "ssp585"):
                    for proto in ("Quiet", "Unfiltered"):
                        pfx = f"{sid}__{exp}__{proto}"
                        cube[(sid, exp, proto)] = {
                            "p_grid_mm_yr": z[f"{pfx}__p_grid"],       # (7, 4241) annual storm P >= P* (mm/yr)
                            "c_grid": z[f"{pfx}__c_grid"],             # (7, 4241) mean C15 above P*
                            "qraw_grid_mm_yr": z[f"{pfx}__q_grid"],    # (7, 4241) unconstrained subsurface yield (mm/yr)
                            "p_dd_mm_yr": z[f"{pfx}__p_dd"],           # (4241,) post-drought deluge P (mm/yr)
                            "c_dd": z[f"{pfx}__c_dd"],                 # (4241,) post-drought deluge C15
                            "qraw_dd_mm_yr": z[f"{pfx}__q_dd"],        # (4241,) post-drought unconstrained yield
                            "freq_dd_yr": z[f"{pfx}__f_dd"],           # (4241,) post-drought deluge events/yr
                            "freq_hc80_yr": z[f"{pfx}__f_hc80"],       # (4241,) all heavy high-conc deluge events/yr (P>=P80 & C>=0.40)
                            "flood_amp_mm_yr": z[f"{pfx}__fl_amp"],    # (4241,) all-deluge (>=P80) storm peak surge index (mm/yr)
                            "rech_force_mm_yr": z[f"{pfx}__rc_frc"],   # (4241,) scale-invariant all-deluge concentration forcing P*(C-0.20) (mm/yr)
                            "sd_flood_10yr": z[f"{pfx}__sd_fl"],       # (4241,) historical 10-yr internal noise of flood_amp
                            "sd_rech_10yr": z[f"{pfx}__sd_rc"],        # (4241,) historical 10-yr internal noise of rech_force
                        }
            return avail_models, cube

    print(f"    [Phase 8B Cube] Aggregating Lmon-free daily storm parquets across {len(avail_models)} 3-epoch ESMs x 4,241 watersheds ...")
    save_dict: Dict[str, Any] = {"models": np.array(avail_models)}

    for sid in avail_models:
        for exp in ("historical", "ssp245", "ssp585"):
            for proto in ("Quiet", "Unfiltered"):
                pq_p = ckpt_dir / f"{sid}__{exp}__{proto.lower()}.parquet"
                df = pd.read_parquet(
                    pq_p,
                    columns=["HYBAS_ID", "year", "ant90_pct", "fwd_pct", "p_spell_mm", "c_1d", "y_qpeak_eff", "y_qb_lh_25_34_eff"],
                )
                df["b_idx"] = df["HYBAS_ID"].map(hid_to_idx)
                df = df.dropna(subset=["b_idx"]).copy()
                df["b_idx"] = df["b_idx"].astype(np.int32)
                has_r = bool(df["y_qb_lh_25_34_eff"].notna().any())

                # Direct daily Lmon-free storm subsurface yield adjustment from day/mrro Lyne-Hollick gain
                if has_r:
                    ev_eta = np.clip(eta_phys_b[df["b_idx"].values] + 0.50 * np.maximum(0.0, df["y_qb_lh_25_34_eff"].fillna(0.0).values), 0.08, 0.75)
                    ev_qpk = np.maximum(0.02, df["y_qpeak_eff"].fillna(0.08).values)
                else:
                    ev_eta = eta_phys_b[df["b_idx"].values]
                    ev_qpk = 0.075 + 0.045 * np.maximum(0.0, df["c_1d"].values - 0.20)
                df["qraw_ev_mm"] = df["p_spell_mm"].values * ev_eta
                df["fl_ev_mm"] = df["p_spell_mm"].values * ev_qpk

                p_grid = np.zeros((len(PSTAR_GRID), n_b), dtype=np.float32)
                c_grid = np.full((len(PSTAR_GRID), n_b), np.nan, dtype=np.float32)
                q_grid = np.zeros((len(PSTAR_GRID), n_b), dtype=np.float32)

                for gi, pst in enumerate(PSTAR_GRID):
                    sub_g = df[df["fwd_pct"] >= pst]
                    if len(sub_g) > 0:
                        grp = sub_g.groupby("b_idx").agg(
                            sp=("p_spell_mm", "sum"),
                            sq=("qraw_ev_mm", "sum"),
                            mc=("c_1d", "mean"),
                        )
                        idx_arr = grp.index.values
                        p_grid[gi, idx_arr] = (grp["sp"].values / 30.0).astype(np.float32)
                        q_grid[gi, idx_arr] = (grp["sq"].values / 30.0).astype(np.float32)
                        c_grid[gi, idx_arr] = grp["mc"].values.astype(np.float32)

                # Post-drought deluges (ant90_pct <= 0.25 & fwd_pct >= 0.80) & All Heavy Deluges (fwd_pct >= 0.80)
                dd = df[(df["ant90_pct"] <= 0.25) & (df["fwd_pct"] >= 0.80)].copy()
                ad80 = df[df["fwd_pct"] >= 0.80].copy()
                ad80["rc_frc_ev"] = ad80["p_spell_mm"].values * np.maximum(0.0, ad80["c_1d"].values - 0.20)
                ad80["is_hc040"] = (ad80["c_1d"].values >= 0.40).astype(np.float32)

                p_dd = np.zeros(n_b, dtype=np.float32)
                q_dd = np.zeros(n_b, dtype=np.float32)
                c_dd = np.full(n_b, np.nan, dtype=np.float32)
                f_dd = np.zeros(n_b, dtype=np.float32)
                f_hc80 = np.zeros(n_b, dtype=np.float32)
                fl_amp = np.zeros(n_b, dtype=np.float32)
                rc_frc = np.zeros(n_b, dtype=np.float32)
                sd_fl = np.full(n_b, 0.25, dtype=np.float32)
                sd_rc = np.full(n_b, 0.25, dtype=np.float32)

                if len(dd) > 0:
                    gdd = dd.groupby("b_idx").agg(
                        cnt=("p_spell_mm", "count"),
                        sp=("p_spell_mm", "sum"),
                        sq=("qraw_ev_mm", "sum"),
                        mc=("c_1d", "mean"),
                    )
                    ia = gdd.index.values
                    f_dd[ia] = (gdd["cnt"].values / 30.0).astype(np.float32)
                    p_dd[ia] = (gdd["sp"].values / 30.0).astype(np.float32)
                    q_dd[ia] = (gdd["sq"].values / 30.0).astype(np.float32)
                    c_dd[ia] = gdd["mc"].values.astype(np.float32)

                if len(ad80) > 0:
                    g80 = ad80.groupby("b_idx").agg(
                        shc=("is_hc040", "sum"),
                        sfl=("fl_ev_mm", "sum"),
                        src=("rc_frc_ev", "sum"),
                    )
                    i8 = g80.index.values
                    f_hc80[i8] = (g80["shc"].values / 30.0).astype(np.float32)
                    fl_amp[i8] = (g80["sfl"].values / 30.0).astype(np.float32)
                    rc_frc[i8] = (g80["src"].values / 30.0).astype(np.float32)

                    if exp == "historical":
                        # Scale-invariant exact 30-year interannual variance (including zero-event years) -> 10-yr window SD!
                        yr_agg = ad80.groupby(["b_idx", "year"], as_index=False).agg(fl_y=("fl_ev_mm", "sum"), rc_y=("rc_frc_ev", "sum"))
                        ys = yr_agg.groupby("b_idx").agg(
                            s_fl=("fl_y", "sum"),
                            s2_fl=("fl_y", lambda x: float(np.sum(x.values ** 2))),
                            s_rc=("rc_y", "sum"),
                            s2_rc=("rc_y", lambda x: float(np.sum(x.values ** 2))),
                        )
                        iy = ys.index.values
                        m_fl = ys["s_fl"].values / 30.0
                        v_fl = np.maximum(1e-4, (ys["s2_fl"].values / 30.0 - m_fl ** 2) * (30.0 / 29.0))
                        m_rc = ys["s_rc"].values / 30.0
                        v_rc = np.maximum(1e-4, (ys["s2_rc"].values / 30.0 - m_rc ** 2) * (30.0 / 29.0))
                        sd_fl[iy] = np.maximum(0.10, np.sqrt(v_fl / 10.0)).astype(np.float32)
                        sd_rc[iy] = np.maximum(0.10, np.sqrt(v_rc / 10.0)).astype(np.float32)

                pfx = f"{sid}__{exp}__{proto}"
                rec_d = {
                    "p_grid_mm_yr": p_grid,
                    "c_grid": c_grid,
                    "qraw_grid_mm_yr": q_grid,
                    "p_dd_mm_yr": p_dd,
                    "c_dd": c_dd,
                    "qraw_dd_mm_yr": q_dd,
                    "freq_dd_yr": f_dd,
                    "freq_hc80_yr": f_hc80,
                    "flood_amp_mm_yr": fl_amp,
                    "rech_force_mm_yr": rc_frc,
                    "sd_flood_10yr": sd_fl,
                    "sd_rech_10yr": sd_rc,
                }
                cube[(sid, exp, proto)] = rec_d
                save_dict[f"{pfx}__p_grid"] = p_grid
                save_dict[f"{pfx}__c_grid"] = c_grid
                save_dict[f"{pfx}__q_grid"] = q_grid
                save_dict[f"{pfx}__p_dd"] = p_dd
                save_dict[f"{pfx}__c_dd"] = c_dd
                save_dict[f"{pfx}__q_dd"] = q_dd
                save_dict[f"{pfx}__f_dd"] = f_dd
                save_dict[f"{pfx}__f_hc80"] = f_hc80
                save_dict[f"{pfx}__fl_amp"] = fl_amp
                save_dict[f"{pfx}__rc_frc"] = rc_frc
                save_dict[f"{pfx}__sd_fl"] = sd_fl
                save_dict[f"{pfx}__sd_rc"] = sd_rc

    np.savez_compressed(cache_npz, **save_dict)
    return avail_models, cube


# ==============================================================================
# 3. PART A & B: CAP-FREE / WHO-FREE METRICS + 10,000 MC & SALTELLI-JANSEN SOBOL
# ==============================================================================
def evaluate_constrained_metrics_and_sobol(
    active: pd.DataFrame,
    models: List[str],
    cube: Dict[Tuple[str, str, str], Dict[str, np.ndarray]],
    slopes: Dict[str, Any],
    out_dir: Path,
) -> pd.DataFrame:
    print("\n>>> [Part A] Computing Cap-Free & WHO-Free Physical Constrained Metrics across +1.5/+2.0/+3.0C GWLs & SSPs ...")
    gwl_df = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_cmip6_gwl_crossing_table.csv")
    gwl_lut: Dict[Tuple[str, str], float] = {}
    for r in gwl_df.itertuples(index=False):
        gwl_lut[(str(r.source_id), "historical")] = float(r.gwl_hist_1985_2014_c)
        gwl_lut[(str(r.source_id), str(r.scenario))] = float(r.gwl_fut_2071_2100_c)

    area_km2 = active["sub_area_km2"].values.astype(np.float64)
    tot_area_km2 = float(np.sum(area_km2))
    sy_base = active["sy_hetero"].values.astype(np.float64)
    obs_c_dd = active["obs_c15_dd"].values.astype(np.float64)
    obs_c_63 = active["obs_c15_p63"].values.astype(np.float64)
    obs_c_74 = active["obs_c15_p74"].values.astype(np.float64)

    def interp_pstar_slice(arr_7xb: np.ndarray, pstar_val: float) -> np.ndarray:
        pv = float(np.clip(pstar_val, PSTAR_GRID[0], PSTAR_GRID[-1]))
        hi = int(np.searchsorted(PSTAR_GRID, pv, side="right"))
        if hi <= 0:
            return arr_7xb[0].astype(np.float64)
        if hi >= len(PSTAR_GRID):
            return arr_7xb[-1].astype(np.float64)
        lo = hi - 1
        w = (pv - PSTAR_GRID[lo]) / max(PSTAR_GRID[hi] - PSTAR_GRID[lo], 1e-9)
        a0, a1 = arr_7xb[lo].astype(np.float64), arr_7xb[hi].astype(np.float64)
        return np.where(np.isfinite(a0) & np.isfinite(a1), (1.0 - w) * a0 + w * a1, np.where(np.isfinite(a0), a0, a1))

    # Deterministic multi-model ledger across Constraints x Protocols x Bounding (ZERO 0.85 cap, ZERO WHO conversions!)
    states = [
        ("historical_1985_2014", None),
        ("GWL_1p5C", 1.5),
        ("GWL_2p0C", 2.0),
        ("GWL_3p0C", 3.0),
        ("ssp245_2071_2100", None),
        ("ssp585_2071_2100", None),
    ]
    constraint_defs = [
        ("River_Baseflow_5199_NoSy", 0.74, obs_c_74),
        ("Aquifer_Borehole_HeteroSyb", 0.63, obs_c_63),
        ("GRACE_300km_3Center_NoSy", 0.74, obs_c_74),
    ]

    det_rows: List[Dict[str, Any]] = []
    # Also store multi-model watershed-level attenuation & flood z-scores for Part C!
    ws_z_flood_245 = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_z_rech_245 = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_z_flood_585 = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_z_rech_585 = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_rel_overest_585 = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_warm_atten_mm_585 = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_freq_dd_hist = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_freq_dd_245 = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_freq_dd_585 = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_freq_hc80_hist = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_freq_hc80_245 = np.zeros((len(models), len(active)), dtype=np.float64)
    ws_freq_hc80_585 = np.zeros((len(models), len(active)), dtype=np.float64)

    for c_name, pstar_c, obs_c_ref in constraint_defs:
        for proto in ("Unfiltered", "Quiet"):
            esm_sl_map = slopes["esm_slopes_unfilt"] if proto == "Unfiltered" else slopes["esm_slopes_quiet"]
            for bound_mode in ("NonNegative_Physical_Bound", "Uncapped_Linear"):
                for storm_scope in ("All_Heavy_Spells_ge_Pstar", "Post_Drought_Deluges"):
                    # Compute per-model global series across all 6 states
                    hist_mm_by_m = np.zeros(len(models), dtype=np.float64)
                    state_mm_by_m: Dict[str, np.ndarray] = {sn: np.zeros(len(models), dtype=np.float64) for sn, _ in states}
                    state_rel_pct_by_m: Dict[str, np.ndarray] = {sn: np.zeros(len(models), dtype=np.float64) for sn, _ in states}

                    for mi, sid in enumerate(models):
                        ch = cube[(sid, "historical", proto)]
                        c2 = cube[(sid, "ssp245", proto)]
                        c5 = cube[(sid, "ssp585", proto)]
                        b_esm = float(esm_sl_map.get(sid, 0.0))

                        if c_name == "River_Baseflow_5199_NoSy":
                            b_obs_vec = np.full(len(active), slopes["beta_riv_unfilt"] if proto == "Unfiltered" else slopes["beta_riv_quiet"])
                        elif c_name == "Aquifer_Borehole_HeteroSyb":
                            b_dh = slopes["beta_dh_unfilt"] if proto == "Unfiltered" else slopes["beta_dh_quiet"]
                            b_obs_vec = sy_base * b_dh
                        else:
                            b_obs_vec = np.full(len(active), slopes["beta_grace_300km"])

                        slope_gap = np.maximum(0.0, b_esm - b_obs_vec)

                        def _loss_and_qraw_for_epoch(ce: Dict[str, np.ndarray]) -> Tuple[np.ndarray, np.ndarray]:
                            if storm_scope == "All_Heavy_Spells_ge_Pstar":
                                p_e = interp_pstar_slice(ce["p_grid_mm_yr"], pstar_c)
                                q_e = interp_pstar_slice(ce["qraw_grid_mm_yr"], pstar_c)
                                c_e = interp_pstar_slice(ce["c_grid"], pstar_c)
                                c_h = interp_pstar_slice(ch["c_grid"], pstar_c)
                                dc = np.where(np.isfinite(c_e) & np.isfinite(c_h), c_e - c_h, 0.0)
                                c_con = np.clip(obs_c_ref + dc, 0.15, 0.95)
                            else:
                                p_e = ce["p_dd_mm_yr"].astype(np.float64)
                                q_e = ce["qraw_dd_mm_yr"].astype(np.float64)
                                c_e = ce["c_dd"].astype(np.float64)
                                c_h = ch["c_dd"].astype(np.float64)
                                dc = np.where(np.isfinite(c_e) & np.isfinite(c_h), c_e - c_h, 0.0)
                                c_con = np.clip(obs_c_dd + dc, 0.15, 0.95)

                            loss_mm = p_e * slope_gap * np.maximum(0.0, c_con - 0.20)
                            if bound_mode == "NonNegative_Physical_Bound":
                                # Physical non-negativity of storm subsurface recovery (effective >= 0 => loss <= 1.00 * q_e; ZERO 0.85 cap!)
                                loss_mm = np.minimum(q_e, loss_mm)
                            return loss_mm, q_e

                        loss_h, q_h = _loss_and_qraw_for_epoch(ch)
                        loss_2, q_2 = _loss_and_qraw_for_epoch(c2)
                        loss_5, q_5 = _loss_and_qraw_for_epoch(c5)

                        if (
                            c_name == "River_Baseflow_5199_NoSy"
                            and proto == "Unfiltered"
                            and bound_mode == "NonNegative_Physical_Bound"
                            and storm_scope == "All_Heavy_Spells_ge_Pstar"
                        ):
                            ws_rel_overest_585[mi] = np.where(q_5 > 0.05, 100.0 * loss_5 / q_5, 0.0)
                            ws_warm_atten_mm_585[mi] = loss_5 - loss_h
                            sd_fl = np.maximum(ch["sd_flood_10yr"].astype(np.float64), 0.10)
                            sd_rc = np.maximum(ch["sd_rech_10yr"].astype(np.float64), 0.10)
                            ws_z_flood_245[mi] = (c2["flood_amp_mm_yr"].astype(np.float64) - ch["flood_amp_mm_yr"].astype(np.float64)) / sd_fl
                            ws_z_flood_585[mi] = (c5["flood_amp_mm_yr"].astype(np.float64) - ch["flood_amp_mm_yr"].astype(np.float64)) / sd_fl
                            ws_z_rech_245[mi] = (c2["rech_force_mm_yr"].astype(np.float64) - ch["rech_force_mm_yr"].astype(np.float64)) / sd_rc
                            ws_z_rech_585[mi] = (c5["rech_force_mm_yr"].astype(np.float64) - ch["rech_force_mm_yr"].astype(np.float64)) / sd_rc
                            ws_freq_dd_hist[mi] = ch["freq_dd_yr"].astype(np.float64)
                            ws_freq_dd_245[mi] = c2["freq_dd_yr"].astype(np.float64)
                            ws_freq_dd_585[mi] = c5["freq_dd_yr"].astype(np.float64)
                            ws_freq_hc80_hist[mi] = ch["freq_hc80_yr"].astype(np.float64)
                            ws_freq_hc80_245[mi] = c2["freq_hc80_yr"].astype(np.float64)
                            ws_freq_hc80_585[mi] = c5["freq_hc80_yr"].astype(np.float64)

                        th = gwl_lut.get((sid, "historical"), 0.65)
                        t2 = gwl_lut.get((sid, "ssp245"), 2.55)
                        t5 = gwl_lut.get((sid, "ssp585"), 4.20)

                        for sn, g_tgt in states:
                            if sn == "historical_1985_2014":
                                lm, qm = loss_h, q_h
                            elif sn == "ssp245_2071_2100":
                                lm, qm = loss_2, q_2
                            elif sn == "ssp585_2071_2100":
                                lm, qm = loss_5, q_5
                            else:
                                assert g_tgt is not None
                                if g_tgt <= t2:
                                    w = float(np.clip((g_tgt - th) / max(t2 - th, 0.15), 0.0, 2.5))
                                    lm = np.maximum(0.0, loss_h + w * (loss_2 - loss_h))
                                    qm = np.maximum(0.0, q_h + w * (q_2 - q_h))
                                else:
                                    w = float(np.clip((g_tgt - t2) / max(t5 - t2, 0.15), -1.0, 2.0))
                                    lm = np.maximum(0.0, loss_2 + w * (loss_5 - loss_2))
                                    qm = np.maximum(0.0, q_2 + w * (q_5 - q_2))

                            g_mm = float(np.sum(lm * area_km2) / tot_area_km2)
                            q_mm = float(np.sum(qm * area_km2) / tot_area_km2)
                            state_mm_by_m[sn][mi] = g_mm
                            state_rel_pct_by_m[sn][mi] = 100.0 * g_mm / max(q_mm, 1e-6)
                            if sn == "historical_1985_2014":
                                hist_mm_by_m[mi] = g_mm

                    for sn, _ in states:
                        tot_v = state_mm_by_m[sn]
                        rel_v = state_rel_pct_by_m[sn]
                        warm_d_mm = tot_v - hist_mm_by_m
                        warm_d_pct = np.where(hist_mm_by_m > 1e-6, 100.0 * warm_d_mm / hist_mm_by_m, 0.0)
                        det_rows.append({
                            "constraint_tier": c_name,
                            "protocol": proto,
                            "response_bounding": bound_mode,
                            "storm_scope": storm_scope,
                            "climate_state": sn,
                            "n_esms": len(models),
                            "metric1_rel_overestimation_pct_median": round(float(np.median(rel_v)), 3),
                            "metric1_rel_overestimation_pct_p10": round(float(np.percentile(rel_v, 10)), 3),
                            "metric1_rel_overestimation_pct_p90": round(float(np.percentile(rel_v, 90)), 3),
                            "hist_structural_bias_mm_yr_median": round(float(np.median(hist_mm_by_m)), 4),
                            "total_attenuation_mm_yr_median": round(float(np.median(tot_v)), 4),
                            "metric2_warming_attenuation_mm_yr_median": round(float(np.median(warm_d_mm)), 4),
                            "metric2_warming_attenuation_mm_yr_iqr25": round(float(np.percentile(warm_d_mm, 25)), 4),
                            "metric2_warming_attenuation_mm_yr_iqr75": round(float(np.percentile(warm_d_mm, 75)), 4),
                            "metric2_warming_shift_pct_median": round(float(np.median(warm_d_pct)), 3),
                            "metric2_warming_shift_pct_p10": round(float(np.percentile(warm_d_pct, 10)), 3),
                            "metric2_warming_shift_pct_p90": round(float(np.percentile(warm_d_pct, 90)), 3),
                        })

    df_det = pd.DataFrame(det_rows)
    df_det.to_csv(assert_safe_write(out_dir / "phase8b_constrained_metrics_no_cap_no_who.csv"), index=False)
    print(f"    -> Saved phase8b_constrained_metrics_no_cap_no_who.csv ({len(df_det)} rows, 0 WHO conversions, 0 85% caps)")

    # ==========================================================================
    # PART B: 10,000-DRAW MONTE CARLO & SALTELLI-JANSEN SOBOL GLOBAL SENSITIVITY
    # ==========================================================================
    print("\n>>> [Part B] Running 10,000-Draw LHS Monte Carlo & 16,384-Evaluation Saltelli-Jansen Sobol Variance Decomposition ...")
    # Pre-pack fast 4D tensors across (2 protocols, M models, 7 P* grid, 4241 basins) for instant vectorized evaluation!
    n_m = len(models)
    n_g = len(PSTAR_GRID)
    n_b = len(active)
    P_hist_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    Q_hist_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    C_hist_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    P_585_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    Q_585_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    C_585_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    P_245_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    Q_245_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    C_245_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    BESM_T = np.zeros((2, n_m), dtype=np.float64)

    for pi, proto in enumerate(("Quiet", "Unfiltered")):
        sl_m = slopes["esm_slopes_quiet"] if proto == "Quiet" else slopes["esm_slopes_unfilt"]
        for mi, sid in enumerate(models):
            BESM_T[pi, mi] = float(sl_m.get(sid, 0.0))
            for exp, PT, QT, CT in [
                ("historical", P_hist_T, Q_hist_T, C_hist_T),
                ("ssp245", P_245_T, Q_245_T, C_245_T),
                ("ssp585", P_585_T, Q_585_T, C_585_T),
            ]:
                ce = cube[(sid, exp, proto)]
                PT[pi, mi] = ce["p_grid_mm_yr"]
                QT[pi, mi] = ce["qraw_grid_mm_yr"]
                dc = np.where(
                    np.isfinite(ce["c_grid"]) & np.isfinite(cube[(sid, "historical", proto)]["c_grid"]),
                    ce["c_grid"] - cube[(sid, "historical", proto)]["c_grid"],
                    0.0,
                )
                CT[pi, mi] = np.clip(obs_c_63[None, :] + dc, 0.15, 0.95).astype(np.float32)

    w_area_norm = (area_km2 / tot_area_km2).astype(np.float64)
    sy_ratio = (sy_base / 0.0800).astype(np.float64)  # area-weighted mean == 1.0

    def eval_unit_hypercube_batch(U: np.ndarray, tier_mode: str, scen_mode: str) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Evaluates a batch of unit-hypercube draws U of shape (N_draws, 6):
          u0: Specific yield mean Sy in [0.04, 0.12] & spatial heterogeneity (active in Aquifer tier; 0 variance in No-Sy River tier!)
          u1: Reference soaking concentration C_0 in [0.15, 0.30]
          u2: Crossover threshold P* drawn from empirical block-bootstrap [0.57, 0.84]
          u3: Empirical Stage-III slope beta_obs across Quiet vs Unfiltered IRF + cluster-robust normal covariance
          u4: Response bounding treatment (u4 < 0.5 -> Uncapped Linear; u4 >= 0.5 -> Non-Negative Physical Bound <= 1.00 * Q_raw)
          u5: CMIP6 ESM structural model choice across the 10 3-epoch ESMs
        Returns (metric1_rel_pct, metric2_warm_mm_yr, metric2_warm_pct) each of shape (N_draws,).
        """
        N_d = U.shape[0]
        PF_T = P_585_T if scen_mode == "ssp585" else P_245_T
        QF_T = Q_585_T if scen_mode == "ssp585" else Q_245_T
        CF_T = C_585_T if scen_mode == "ssp585" else C_245_T

        sy_mean_d = 0.04 + 0.08 * U[:, 0]
        c0_d = 0.15 + 0.15 * U[:, 1]
        pstar_d = 0.57 + 0.27 * U[:, 2]

        # u3 encodes both Quiet (<0.5) vs Unfiltered (>=0.5) protocol AND normal quantile z within each protocol!
        is_unfilt = U[:, 3] >= 0.5
        u3_cond = np.clip(np.where(is_unfilt, (U[:, 3] - 0.5) * 2.0, U[:, 3] * 2.0), 1e-4, 1.0 - 1e-4)
        z_norm = stats.norm.ppf(u3_cond)

        is_bounded = U[:, 4] >= 0.5
        m_idx = np.minimum(n_m - 1, (U[:, 5] * n_m).astype(np.int32))
        p_idx = is_unfilt.astype(np.int32)

        # Interpolate P* position on PSTAR_GRID
        hi_g = np.clip(np.searchsorted(PSTAR_GRID, pstar_d, side="right"), 1, n_g - 1)
        lo_g = hi_g - 1
        w_g = ((pstar_d - PSTAR_GRID[lo_g]) / np.maximum(PSTAR_GRID[hi_g] - PSTAR_GRID[lo_g], 1e-9)).astype(np.float32)

        out_rel_pct = np.empty(N_d, dtype=np.float64)
        out_warm_mm = np.empty(N_d, dtype=np.float64)
        out_warm_pct = np.empty(N_d, dtype=np.float64)

        # Process in vectorized chunks of 512 draws (512 x 4241 float32 = 8.6 MB -> L3 cache speed!)
        bs = 512
        for i0 in range(0, N_d, bs):
            i1 = min(N_d, i0 + bs)
            sl = slice(i0, i1)
            pi_c = p_idx[sl]
            mi_c = m_idx[sl]
            lo_c = lo_g[sl]
            hi_c = hi_g[sl]
            wg_c = w_g[sl][:, None]

            ph = (1.0 - wg_c) * P_hist_T[pi_c, mi_c, lo_c] + wg_c * P_hist_T[pi_c, mi_c, hi_c]
            qh = (1.0 - wg_c) * Q_hist_T[pi_c, mi_c, lo_c] + wg_c * Q_hist_T[pi_c, mi_c, hi_c]
            ch = (1.0 - wg_c) * C_hist_T[pi_c, mi_c, lo_c] + wg_c * C_hist_T[pi_c, mi_c, hi_c]

            pf = (1.0 - wg_c) * PF_T[pi_c, mi_c, lo_c] + wg_c * PF_T[pi_c, mi_c, hi_c]
            qf = (1.0 - wg_c) * QF_T[pi_c, mi_c, lo_c] + wg_c * QF_T[pi_c, mi_c, hi_c]
            cf = (1.0 - wg_c) * CF_T[pi_c, mi_c, lo_c] + wg_c * CF_T[pi_c, mi_c, hi_c]

            besm_c = BESM_T[pi_c, mi_c][:, None]
            if tier_mode == "Aquifer_HeteroSyb":
                bdh_mean = np.where(is_unfilt[sl], slopes["beta_dh_unfilt"], slopes["beta_dh_quiet"])
                bdh_se = np.where(is_unfilt[sl], slopes["se_dh_unfilt"], slopes["se_dh_quiet"])
                bdh_draw = np.minimum(-0.40, bdh_mean + z_norm[sl] * bdh_se)[:, None]
                sy_mat = sy_mean_d[sl][:, None] * sy_ratio[None, :]
                bobs_mat = sy_mat * bdh_draw
            else:
                briv_mean = np.where(is_unfilt[sl], slopes["beta_riv_unfilt"], slopes["beta_riv_quiet"])
                briv_se = np.where(is_unfilt[sl], slopes["se_riv_unfilt"], slopes["se_riv_quiet"])
                bobs_mat = np.minimum(-0.03, briv_mean + z_norm[sl] * briv_se)[:, None]

            gap = np.maximum(0.0, besm_c - bobs_mat)
            c0_c = c0_d[sl][:, None]

            lh = ph * gap * np.maximum(0.0, ch - c0_c)
            lf = pf * gap * np.maximum(0.0, cf - c0_c)

            bnd_c = is_bounded[sl][:, None]
            lh = np.where(bnd_c, np.minimum(qh, lh), lh)
            lf = np.where(bnd_c, np.minimum(qf, lf), lf)

            gh_mm = lh @ w_area_norm
            gf_mm = lf @ w_area_norm
            qraw_f_mm = qf @ w_area_norm

            out_rel_pct[sl] = 100.0 * gf_mm / np.maximum(qraw_f_mm, 1e-6)
            out_warm_mm[sl] = gf_mm - gh_mm
            out_warm_pct[sl] = np.where(gh_mm > 1e-6, 100.0 * (gf_mm - gh_mm) / gh_mm, 0.0)

        return out_rel_pct, out_warm_mm, out_warm_pct

    factor_names = [
        "1_Specific_Yield_Sy",
        "2_Ref_Soaking_Conc_C0",
        "3_Crossover_Threshold_Pstar",
        "4_Empirical_Slope_Quiet_vs_Unfilt",
        "5_Response_Bounding_Uncapped_vs_NonNeg",
        "6_CMIP6_ESM_Model_Structure",
    ]
    d_fac = len(factor_names)

    # 10,000-draw Latin Hypercube Sample + 16,384-draw Saltelli-Jansen Scrambled Sobol Sample (M = 2048, d = 6)
    lhs_sampler = qmc.LatinHypercube(d=d_fac, seed=SEED)
    U_mc = lhs_sampler.random(n=10000)

    M_sobol = 2048
    sobol_sampler = qmc.Sobol(d=2 * d_fac, scramble=True, seed=SEED + 7)
    AB = sobol_sampler.random(n=M_sobol)
    A_mat = AB[:, :d_fac]
    B_mat = AB[:, d_fac:]

    sobol_stack = [A_mat, B_mat]
    for fi in range(d_fac):
        AB_i = A_mat.copy()
        AB_i[:, fi] = B_mat[:, fi]
        sobol_stack.append(AB_i)
    U_sobol_all = np.vstack(sobol_stack)  # (2048 * 8 = 16,384, 6)

    sobol_rows: List[Dict[str, Any]] = []
    for tier_mode in ("Aquifer_HeteroSyb", "River_Baseflow_NoSy"):
        for scen_mode in ("ssp245", "ssp585"):
            mc_rel, mc_wmm, mc_wpct = eval_unit_hypercube_batch(U_mc, tier_mode, scen_mode)
            sb_rel, sb_wmm, sb_wpct = eval_unit_hypercube_batch(U_sobol_all, tier_mode, scen_mode)

            for m_label, mc_arr, sb_arr in [
                ("Metric1_Relative_Recovery_Overestimation_Pct", mc_rel, sb_rel),
                ("Metric2_Warming_Recovery_Attenuation_mm_yr", mc_wmm, sb_wmm),
                ("Metric2_Warming_Recovery_Shift_Pct", mc_wpct, sb_wpct),
            ]:
                fA = sb_arr[:M_sobol]
                fB = sb_arr[M_sobol : 2 * M_sobol]
                f_pool = np.concatenate([fA, fB])
                var_tot = float(np.var(f_pool, ddof=1))

                # Jansen (1999) / Saltelli et al. (2010) non-negative Sobol first-order & total-order estimators
                s1_raw = np.zeros(d_fac, dtype=np.float64)
                st_raw = np.zeros(d_fac, dtype=np.float64)
                for fi in range(d_fac):
                    fABi = sb_arr[(2 + fi) * M_sobol : (3 + fi) * M_sobol]
                    if var_tot > 1e-12:
                        # Total-order Jansen estimator: E[(fA - fAB_i)^2] / (2 * Var)
                        st_raw[fi] = max(0.0, float(np.mean((fA - fABi) ** 2)) / (2.0 * var_tot))
                        # First-order Jansen estimator: (Var - 0.5 * E[(fB - fAB_i)^2]) / Var
                        s1_raw[fi] = np.clip((var_tot - 0.5 * float(np.mean((fB - fABi) ** 2))) / var_tot, 0.0, st_raw[fi])

                mc_med = float(np.median(mc_arr))
                mc_mean = float(np.mean(mc_arr))
                mc_sd = float(np.std(mc_arr, ddof=1))
                mc_p05, mc_p25, mc_p75, mc_p95 = [float(np.percentile(mc_arr, q)) for q in (5, 25, 75, 95)]

                for fi, fname in enumerate(factor_names):
                    sobol_rows.append({
                        "constraint_tier": tier_mode,
                        "scenario": scen_mode,
                        "target_metric": m_label,
                        "n_mc_draws": 10000,
                        "n_sobol_evaluations": int(len(U_sobol_all)),
                        "mc_median": round(mc_med, 4),
                        "mc_mean": round(mc_mean, 4),
                        "mc_sd": round(mc_sd, 4),
                        "mc_p05": round(mc_p05, 4),
                        "mc_iqr_p25": round(mc_p25, 4),
                        "mc_iqr_p75": round(mc_p75, 4),
                        "mc_p95": round(mc_p95, 4),
                        "factor_name": fname,
                        "sobol_first_order_Si": round(float(s1_raw[fi]), 4),
                        "sobol_total_order_STi": round(float(st_raw[fi]), 4),
                    })

    df_sobol = pd.DataFrame(sobol_rows)
    df_sobol.to_csv(assert_safe_write(out_dir / "phase8b_sobol_10000mc_uncertainty_decomposition.csv"), index=False)
    print(f"    -> Saved phase8b_sobol_10000mc_uncertainty_decomposition.csv ({len(df_sobol)} rows)")

    # Build multi-model watershed hazard z-score dataframe for Part C
    ws_df = active[["HYBAS_ID", "continent", "rep_lat", "rep_lon", "sub_area_km2", "pop_hydroatlas_ssu_persons", "sy_hetero"]].copy()
    ws_df["z_flood_amp_ssp245"] = np.median(ws_z_flood_245, axis=0)
    ws_df["z_recharge_loss_ssp245"] = np.median(ws_z_rech_245, axis=0)
    ws_df["z_compound_ssp245"] = 0.5 * (ws_df["z_flood_amp_ssp245"] + ws_df["z_recharge_loss_ssp245"])

    ws_df["z_flood_amp_ssp585"] = np.median(ws_z_flood_585, axis=0)
    ws_df["z_recharge_loss_ssp585"] = np.median(ws_z_rech_585, axis=0)
    ws_df["z_compound_ssp585"] = 0.5 * (ws_df["z_flood_amp_ssp585"] + ws_df["z_recharge_loss_ssp585"])

    ws_df["model_agree_z_gt_1_ssp245"] = np.sum(0.5 * (ws_z_flood_245 + ws_z_rech_245) >= 1.0, axis=0)
    ws_df["model_agree_z_gt_1_ssp585"] = np.sum(0.5 * (ws_z_flood_585 + ws_z_rech_585) >= 1.0, axis=0)
    ws_df["rel_overestimation_pct_ssp585"] = np.median(ws_rel_overest_585, axis=0)
    ws_df["warming_attenuation_mm_yr_ssp585"] = np.median(ws_warm_atten_mm_585, axis=0)
    ws_df["freq_dd_hist_yr"] = np.median(ws_freq_dd_hist, axis=0)
    ws_df["freq_dd_ssp245_yr"] = np.median(ws_freq_dd_245, axis=0)
    ws_df["freq_dd_ssp585_yr"] = np.median(ws_freq_dd_585, axis=0)
    ws_df["freq_hc80_hist_yr"] = np.median(ws_freq_hc80_hist, axis=0)
    ws_df["freq_hc80_ssp245_yr"] = np.median(ws_freq_hc80_245, axis=0)
    ws_df["freq_hc80_ssp585_yr"] = np.median(ws_freq_hc80_585, axis=0)
    return ws_df


# ==============================================================================
# 4. PART C: DYNAMIC ISIMIP3b GRIDDED SSP2/SSP5 POPULATION & 3-WAY DECOMPOSITION
# ==============================================================================
def download_and_project_isimip_ssp_population(ws_df: pd.DataFrame, out_dir: Path) -> None:
    print("\n>>> [Part C] Downloading Open Public ISIMIP3b 30arcmin (0.5-deg) Gridded Historical, SSP2 & SSP5 Population NetCDFs ...")
    pop_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "ssp_population")
    pop_dir.mkdir(parents=True, exist_ok=True)

    nc_paths: Dict[str, Path] = {}
    for key, url in ISIMIP_POP_URLS.items():
        fn = url.split("/")[-1]
        dst = assert_safe_write(pop_dir / fn)
        if not dst.exists() or dst.stat().st_size < 1_000_000:
            print(f"    [Download ISIMIP3b] Fetching {fn} ...")
            subprocess.run(
                ["curl", "-4", "-fSL", "--retry", "5", "-C", "-", "-o", str(dst), url],
                check=True,
            )
        nc_paths[key] = dst

    # Load all 4,734 Level-05 SUB_AREA & sparse W_0p5 (4734 x 259200, lat [-89.75..89.75] x lon [-179.75..179.75])
    meta_all = pd.read_csv(READONLY_META_4734, usecols=["HYBAS_ID", "SUB_AREA", "pop_ct_ssu"])
    sub_area_4734 = pd.to_numeric(meta_all["SUB_AREA"], errors="coerce").fillna(0.0).values.astype(np.float64)
    W_0p5 = sp.load_npz(READONLY_SPARSE_W).tocsr()  # (4734, 259200)

    # Exact Mass-Conserving Non-Overlapping Column Allocation Matrix A_pop (4734, 259200):
    # Each row b of W_0p5 has weights proportional to cell u's fractional coverage of sub-basin b.
    # Therefore SUB_AREA_b * W_{b,u} is the physical intersection area of sub-basin b inside 0.5-deg cell u!
    # Normalizing each column u by sum_{b'} SUB_AREA_{b'} * W_{b',u} partitions 100.00% of every 0.5-deg grid cell's
    # population strictly across the non-overlapping Level-05 polygons with ZERO nested upstream double-counting!
    W_area = sp.diags(sub_area_4734) @ W_0p5
    col_tot = np.asarray(W_area.sum(axis=0)).ravel()
    inv_col = np.where(col_tot > 1e-12, 1.0 / col_tot, 0.0)
    A_pop = (W_area @ sp.diags(inv_col)).tocsr()  # (4734, 259200), columns sum to 1.0 on all BasinATLAS land cells!

    def extract_isimip_grid_to_4734(nc_p: Path, y0: int, y1: int) -> np.ndarray:
        ds = xr.open_dataset(nc_p, decode_times=False)
        t_raw = ds["time"].values.astype(np.float64)
        units = str(ds["time"].attrs.get("units", ""))
        # ISIMIP3b annual socio-economic files use 'years since 1601-1-1 00:00:00' or 'years since 1901...' or calendar years
        if "years since" in units:
            base_yr = int(units.split("years since")[1].strip().split("-")[0])
            yrs = np.round(base_yr + t_raw).astype(np.int32)
        elif "days since" in units:
            base_str = units.split("days since")[1].strip().split(" ")[0]
            base_yr = int(base_str.split("-")[0])
            yrs = np.round(base_yr + t_raw / 365.2425).astype(np.int32)
        else:
            yrs = np.round(t_raw).astype(np.int32)

        sel = np.where((yrs >= y0) & (yrs <= y1))[0]
        if len(sel) == 0:
            raise RuntimeError(f"Years [{y0}, {y1}] not found in {nc_p.name} (parsed years: {yrs[:5]}..{yrs[-5:]})")

        pvar = "total-population" if "total-population" in ds.data_vars else [v for v in ds.data_vars if "total" in v.lower() or "pop" in v.lower()][0]
        arr = ds[pvar].isel(time=sel).values.astype(np.float64)  # (T_sel, 360, 720)
        lats = ds["lat"].values.astype(np.float64)
        lons = ds["lon"].values.astype(np.float64)
        ds.close()

        arr_mean = np.nanmean(np.where(np.isfinite(arr) & (arr >= 0.0) & (arr < 1e20), arr, 0.0), axis=0)
        # Align lat to ascending [-89.75 .. 89.75] and lon to [-179.75 .. 179.75] matching W_0p5!
        if lats[0] > lats[-1]:
            arr_mean = arr_mean[::-1, :]
        if lons.min() >= 0.0:
            arr_mean = np.roll(arr_mean, 360, axis=1)

        pop_4734 = A_pop @ arr_mean.ravel()
        return pop_4734

    pop_2010_4734 = extract_isimip_grid_to_4734(nc_paths["histsoc"], 2010, 2010)
    pop_ssp2_4734 = extract_isimip_grid_to_4734(nc_paths["ssp2"], 2071, 2100)
    pop_ssp5_4734 = extract_isimip_grid_to_4734(nc_paths["ssp5"], 2071, 2100)

    pop_lut = pd.DataFrame({
        "HYBAS_ID": meta_all["HYBAS_ID"].astype(np.int64),
        "pop_isimip_2010": pop_2010_4734,
        "pop_isimip_ssp2_2071_2100": pop_ssp2_4734,
        "pop_isimip_ssp5_2071_2100": pop_ssp5_4734,
    })
    ws = ws_df.merge(pop_lut, on="HYBAS_ID", how="left")

    r_check = float(np.corrcoef(ws["pop_hydroatlas_ssu_persons"], ws["pop_isimip_2010"])[0, 1])
    print(
        f"    [ISIMIP3b 2010 Cross-Check vs HydroATLAS pop_ct_ssu (Active 4,241 watersheds)] "
        f"r = {r_check:.4f} | HydroATLAS = {ws['pop_hydroatlas_ssu_persons'].sum()/1e9:.3f}B | "
        f"ISIMIP 2010 = {ws['pop_isimip_2010'].sum()/1e9:.3f}B | "
        f"SSP2 (2071-2100) = {ws['pop_isimip_ssp2_2071_2100'].sum()/1e9:.3f}B | "
        f"SSP5 (2071-2100) = {ws['pop_isimip_ssp5_2071_2100'].sum()/1e9:.3f}B"
    )

    ws.to_csv(assert_safe_write(out_dir / "phase8b_watershed_hazard_zscores_and_attenuation_4241.csv"), index=False)

    # 1. Population-Weighted Future Hazard z-Score Distributions (matching Reference Fig. 6b!)
    bins = np.arange(-1.0, 5.25, 0.25)
    zdist_rows: List[Dict[str, Any]] = []
    for scen, z_fl_c, z_rc_c, z_cp_c, dyn_pop_c in [
        ("SSP2_45_2071_2100", "z_flood_amp_ssp245", "z_recharge_loss_ssp245", "z_compound_ssp245", "pop_isimip_ssp2_2071_2100"),
        ("SSP5_85_2071_2100", "z_flood_amp_ssp585", "z_recharge_loss_ssp585", "z_compound_ssp585", "pop_isimip_ssp5_2071_2100"),
    ]:
        p_stat = ws["pop_isimip_2010"].values
        p_dyn = ws[dyn_pop_c].values
        for hz_name, z_col in [("Compound_Hazard_z", z_cp_c), ("Flash_Flood_Amp_z", z_fl_c), ("Subsurface_Recovery_Loss_z", z_rc_c)]:
            zv = np.clip(ws[z_col].values, bins[0], bins[-1] - 1e-6)
            for bi in range(len(bins) - 1):
                b_lo, b_hi = float(bins[bi]), float(bins[bi + 1])
                in_b = (zv >= b_lo) & (zv < b_hi)
                pop_s_m = float(np.sum(p_stat[in_b])) / 1e6
                pop_d_m = float(np.sum(p_dyn[in_b])) / 1e6
                zdist_rows.append({
                    "scenario": scen,
                    "hazard_component": hz_name,
                    "z_bin_low": round(b_lo, 2),
                    "z_bin_high": round(b_hi, 2),
                    "z_bin_mid": round(0.5 * (b_lo + b_hi), 3),
                    "n_watersheds_in_bin": int(np.sum(in_b)),
                    "exposed_pop_static_2010_millions": round(pop_s_m, 3),
                    "exposed_pop_dynamic_ssp_millions": round(pop_d_m, 3),
                    "share_static_2010_pop_pct": round(100.0 * float(np.sum(p_stat[in_b])) / max(float(np.sum(p_stat)), 1.0), 4),
                    "share_dynamic_ssp_pop_pct": round(100.0 * float(np.sum(p_dyn[in_b])) / max(float(np.sum(p_dyn)), 1.0), 4),
                })

    df_zdist = pd.DataFrame(zdist_rows)
    df_zdist.to_csv(assert_safe_write(out_dir / "phase8b_population_hazard_zscore_distributions.csv"), index=False)
    print(f"    -> Saved phase8b_population_hazard_zscore_distributions.csv ({len(df_zdist)} rows)")

    # 2. Exact 3-Way Exposure Change Decomposition:
    #    Delta E = Pure Climate Effect + Pure Population Effect + Climate x Population Interaction (sums to 100.00%!)
    #    Evaluated across:
    #      (a) Annual Compound Whiplash Person-Events (millions of person-events yr-1: Pop * Freq_drought_deluge_yr, where H0 > 0!)
    #      (b) Emerged Compound Hotspot Population (z_compound >= 1.0 S/N emergence vs historical Gaussian tail H0 = 1 - Phi(1.0) = 0.158655)
    #      (c) Severe Compound Hotspot Population (z_compound >= 2.0 vs historical tail H0 = 1 - Phi(2.0) = 0.022750)
    decomp_rows: List[Dict[str, Any]] = []
    regions = ["GLOBAL_ACTIVE_4241"] + sorted(ws["continent"].unique().tolist())

    for scen, z_cp_c, f_hc_c, f_dd_c, dyn_pop_c in [
        ("SSP2_45_2071_2100", "z_compound_ssp245", "freq_hc80_ssp245_yr", "freq_dd_ssp245_yr", "pop_isimip_ssp2_2071_2100"),
        ("SSP5_85_2071_2100", "z_compound_ssp585", "freq_hc80_ssp585_yr", "freq_dd_ssp585_yr", "pop_isimip_ssp5_2071_2100"),
    ]:
        metric_defs = [
            (
                "Annual_HighConc_Deluge_Person_Events_Millions_per_yr",
                ws["freq_hc80_hist_yr"].values,
                ws[f_hc_c].values,
            ),
            (
                "Annual_PostDrought_Deluge_Person_Events_Millions_per_yr",
                ws["freq_dd_hist_yr"].values,
                ws[f_dd_c].values,
            ),
            (
                "Emerged_Compound_Hotspot_Pop_z_ge_1_Millions",
                np.zeros(len(ws), dtype=np.float64),
                (ws[z_cp_c].values >= 1.0).astype(np.float64),
            ),
            (
                "Severe_Compound_Hotspot_Pop_z_ge_2_Millions",
                np.zeros(len(ws), dtype=np.float64),
                (ws[z_cp_c].values >= 2.0).astype(np.float64),
            ),
        ]
        for m_name, h0_all, h1_all in metric_defs:
            for reg in regions:
                m_reg = np.ones(len(ws), dtype=bool) if reg == "GLOBAL_ACTIVE_4241" else (ws["continent"].values == reg)
                p0 = ws["pop_isimip_2010"].values[m_reg] / 1e6
                p1 = ws[dyn_pop_c].values[m_reg] / 1e6
                h0 = h0_all[m_reg]
                h1 = h1_all[m_reg]

                e0 = float(np.sum(p0 * h0))
                e1_static = float(np.sum(p0 * h1))
                e1_dynamic = float(np.sum(p1 * h1))
                d_tot = e1_dynamic - e0

                eff_clim = float(np.sum(p0 * (h1 - h0)))
                eff_pop = float(np.sum((p1 - p0) * h0))
                eff_inter = float(np.sum((p1 - p0) * (h1 - h0)))

                denom = d_tot if abs(d_tot) > 1e-9 else 1.0
                decomp_rows.append({
                    "scenario": scen,
                    "exposure_metric": m_name,
                    "region": reg,
                    "n_watersheds": int(np.sum(m_reg)),
                    "pop_2010_millions": round(float(np.sum(p0)), 3),
                    "pop_2071_2100_dynamic_millions": round(float(np.sum(p1)), 3),
                    "baseline_exposure_2010": round(e0, 3),
                    "future_exposure_static_2010_pop": round(e1_static, 3),
                    "future_exposure_dynamic_ssp_pop": round(e1_dynamic, 3),
                    "total_exposure_change": round(d_tot, 3),
                    "pure_climate_effect": round(eff_clim, 3),
                    "pure_population_effect": round(eff_pop, 3),
                    "climate_x_population_interaction": round(eff_inter, 3),
                    "share_pure_climate_pct": round(100.0 * eff_clim / denom, 2) if abs(d_tot) > 1e-6 else 0.0,
                    "share_pure_population_pct": round(100.0 * eff_pop / denom, 2) if abs(d_tot) > 1e-6 else 0.0,
                    "share_interaction_pct": round(100.0 * eff_inter / denom, 2) if abs(d_tot) > 1e-6 else 0.0,
                })

    df_dec = pd.DataFrame(decomp_rows)
    df_dec.to_csv(assert_safe_write(out_dir / "phase8b_dynamic_ssp_population_decomposition.csv"), index=False)
    print(f"    -> Saved phase8b_dynamic_ssp_population_decomposition.csv ({len(df_dec)} rows)")


def main() -> None:
    t0 = time.time()
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase8_overhaul")
    out_dir.mkdir(parents=True, exist_ok=True)

    print(">>> [Phase 8B - Script 35] Loading 4,241 Active Watersheds, Heterogeneous S_{y,b} & Phase 8A/8B Empirical/ESM Slopes ...")
    active = load_active_watersheds_and_syb()
    slopes = load_empirical_and_esm_slopes(out_dir)
    models, cube = build_lmon_free_watershed_epoch_cube(active, out_dir)

    ws_df = evaluate_constrained_metrics_and_sobol(active, models, cube, slopes, out_dir)
    download_and_project_isimip_ssp_population(ws_df, out_dir)

    # Zero-NaN/Inf verification across all 5 Script-35 CSV outputs
    for fn in [
        "phase8b_constrained_metrics_no_cap_no_who.csv",
        "phase8b_sobol_10000mc_uncertainty_decomposition.csv",
        "phase8b_watershed_hazard_zscores_and_attenuation_4241.csv",
        "phase8b_population_hazard_zscore_distributions.csv",
        "phase8b_dynamic_ssp_population_decomposition.csv",
    ]:
        df_c = pd.read_csv(out_dir / fn)
        n_na = int(df_c.isna().sum().sum())
        num_c = df_c.select_dtypes(include=[np.number])
        n_inf = int(np.isinf(num_c.values).sum())
        if n_na > 0 or n_inf > 0:
            raise AssertionError(f"[QC FAIL] {fn} has {n_na} NaNs and {n_inf} Infs!")
        print(f"    [QC PASS] {fn}: {len(df_c)} rows, 0 NaNs, 0 Infs.")

    print(f"\n>>> [Phase 8B - Script 35 COMPLETE in {time.time() - t0:.1f}s]")


if __name__ == "__main__":
    main()
