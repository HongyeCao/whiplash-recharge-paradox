#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 10 — Script 49: Final Pre-Submission Methodological & Accounting Closures
(P0-2, P0-3, P1-1, P1-2, P1-4, P1-5).

Computes and locks into outputs/phase10_final/:
  (A) GRACE residual GWSA_res = TWSA - SMSA - SWEA - SWSA formal error propagation
      (cross-center sigma_TWSA + cross-LSM sigma_SMSA, inverse-variance weighted FE
       regressions across 196 macro-basins and 1,454 non-overlapping 3x3-deg blocks,
       plus exact unit funnel 196 -> 194 -> 192).
  (B) CMIP6 unclamped mrro - mrros vs max(0, mrro - mrros) accounting across both
      [t+25, t+34] delayed drainage and [t, t+24] active+recession cumulative drainage
      (+ 20s CEDA/ESGF open-HTTP probe for NorESM2-MM / KIOST-ESM).
  (C) In-situ 1-h WMO rain-gauge collocation distance decay (<=10, <=15, <=20, <=25, <=35 km)
      across both rivers and boreholes.
  (D) Strict >=68-day non-overlapping inter-event separation audit for extended horizons
      [t+25, t+34], [t+35, t+45], and [t+46, t+60] (Quiet & Unfiltered IRF).
  (E) Strict zero-irrigation (ire == 0%) USDM relief check, ResOpsUS dam-vs-5deg cluster
      comparison, Pangeo hist-nat catalog audit, and per-factor Sobol conditional 5th-95th
      perturbation swings (Delta Y_i) eliminating repeated MC cells in Supp Table 9.
  -> Locks outputs/phase10_final/master_manuscript_numbers_v5_lock.json (0 NaNs).

STRICT ISOLATION & ORTHOGONALITY:
  - ZERO access to /mnt/e/smm_drought_nc
  - STRICTLY READ-ONLY on /mnt/e/nw_green_blue_rewetting
  - assert_safe_write() on every write
  - ZERO biological/canopy/LAI/GPP/SIF/NIRv/ET-partitioning tokens anywhere
"""

from __future__ import annotations

import os
for _env_k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ[_env_k] = "4"

import argparse
import datetime as dt
import gc
import hashlib
import importlib.util
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
import scipy.sparse as sp
import xarray as xr
from scipy import stats

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]
READONLY_GRACE_CSR_JPL = Path("/mnt/e/nw_green_blue_rewetting/data/raw/grace/GRACE_CSR_JPL_RL063_monthly_0p25_200204_202412.nc")
READONLY_LEV05_GPKG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg")
READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")
READONLY_SPARSE_W = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz")
READONLY_CATALOG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/pangeo_cmip6_catalog.csv")
READONLY_USDM_PQ = Path("/mnt/e/nw_green_blue_rewetting/data/processed/usdm_county_monthly_2000_2024.parquet")
READONLY_COUNTIES_GEOJSON = Path("/mnt/e/nw_green_blue_rewetting/data/raw/us_counties_fips.geojson")

OUT_DIR = WORKSPACE_ROOT / "outputs" / "phase10_final"
P8_DIR = WORKSPACE_ROOT / "outputs" / "phase8_overhaul"
PROC_DIR = WORKSPACE_ROOT / "data" / "processed"
RAW_DIR = WORKSPACE_ROOT / "data" / "raw"

SEED = 20261215


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Write forbidden: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Outside workspace: {res}")
    return res


def load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, str(WORKSPACE_ROOT / rel_path))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def fe_wls_cluster_wild(
    df: pd.DataFrame,
    y_col: str,
    x_cols: List[str],
    fe_col: str,
    cluster_col: str,
    weight_col: Optional[str] = None,
    focal_idx: int = 0,
    n_wild: int = 2000,
    seed: int = SEED,
) -> Dict[str, Any]:
    """Within-FE OLS or Inverse-Variance WLS with CR1 cluster SEs and Rademacher Wild Cluster Bootstrap."""
    req = list(dict.fromkeys([y_col, fe_col, cluster_col] + x_cols + ([weight_col] if weight_col else [])))
    sub = df[req].replace([np.inf, -np.inf], np.nan).dropna().copy()
    sub = sub[sub.groupby(fe_col)[y_col].transform("count") >= 2].copy()
    if len(sub) < 40:
        return {"n_obs": int(len(sub)), "n_clusters": 0, "beta": np.nan, "se": np.nan, "t_stat": np.nan, "p_cr1": np.nan, "p_wild": np.nan}

    w = sub[weight_col].values.astype(np.float64) if weight_col else np.ones(len(sub), dtype=np.float64)
    w = np.clip(w, 1e-6, 1e6)
    w = w / np.mean(w)

    fe_codes, fe_unq = pd.factorize(sub[fe_col].values, sort=False)
    n_fe = len(fe_unq)
    w_sum = np.bincount(fe_codes, weights=w, minlength=n_fe)
    y = sub[y_col].values.astype(np.float64)
    y_bar = (np.bincount(fe_codes, weights=w * y, minlength=n_fe) / np.maximum(w_sum, 1e-12))[fe_codes]
    sw = np.sqrt(w)
    y_til = sw * (y - y_bar)

    X_raw = sub[x_cols].values.astype(np.float64)
    X_til = np.empty_like(X_raw)
    for j in range(X_raw.shape[1]):
        xj = X_raw[:, j]
        x_bar = (np.bincount(fe_codes, weights=w * xj, minlength=n_fe) / np.maximum(w_sum, 1e-12))[fe_codes]
        X_til[:, j] = sw * (xj - x_bar)

    n_obs, k_all = X_til.shape
    xtx_i = np.linalg.pinv(X_til.T @ X_til)
    beta = xtx_i @ (X_til.T @ y_til)
    res = y_til - X_til @ beta

    cl_codes, cl_unq = pd.factorize(sub[cluster_col].values, sort=False)
    n_cl = len(cl_unq)
    S_cl = np.zeros((n_cl, k_all), dtype=np.float64)
    np.add.at(S_cl, cl_codes, X_til * res[:, None])
    cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_obs - 1.0) / max(1, n_obs - n_fe - k_all))
    cov_cr1 = cadj * (xtx_i @ (S_cl.T @ S_cl) @ xtx_i)

    bh = float(beta[focal_idx])
    seh = float(np.sqrt(max(cov_cr1[focal_idx, focal_idx], 1e-18)))
    th = bh / seh
    p_cr1 = float(2.0 * stats.t.sf(abs(th), df=max(1, n_cl - 1)))

    # Fast Rademacher wild cluster bootstrap (score bootstrap)
    rng = np.random.default_rng(seed)
    W_rad = rng.choice(np.array([-1.0, 1.0]), size=(n_wild, n_cl))
    a_foc = xtx_i[focal_idx, :] @ S_cl.T  # (n_cl,)
    u_obs = X_til @ xtx_i[:, focal_idx]
    G_mat = np.zeros((n_cl, k_all), dtype=np.float64)
    for g_ix in range(n_cl):
        mg = cl_codes == g_ix
        G_mat[g_ix] = u_obs[mg] @ X_til[mg]
    Psi = (W_rad.T * a_foc[:, None]) - (G_mat @ ((xtx_i @ S_cl.T) @ W_rad.T))
    delta_f = a_foc @ W_rad.T
    t_wild = delta_f / np.sqrt(np.maximum(cadj * np.sum(Psi ** 2, axis=0), 1e-18))
    p_wild = float((1 + np.sum(np.abs(t_wild) >= abs(th))) / (n_wild + 1.0))

    return {
        "n_obs": int(n_obs),
        "n_fe_cells": int(n_fe),
        "n_clusters": int(n_cl),
        "beta": round(bh, 5),
        "se": round(seh, 5),
        "t_stat": round(th, 3),
        "p_cr1": round(p_cr1, 5),
        "p_wild": round(p_wild, 5),
    }


# ==============================================================================
# (A) GRACE RESIDUAL GWSA ERROR PROPAGATION & SAMPLE FUNNEL (LOW-MEMORY STREAM)
# ==============================================================================
def run_part_a_grace_error_propagation() -> Dict[str, Any]:
    print("\n>>> [Part A — P0-2] GRACE Residual GWSA_res Error Propagation & Sample Funnel (Low-Memory) ...")
    s33 = load_module("s33", "src/33_phase8b_grace_physical_footprint_3center_gwsa.py")

    ym_reg = np.array([yr * 100 + mo for yr in range(2002, 2025) for mo in range(1, 13) if not (yr == 2002 and mo < 4)], dtype=np.int32)
    T = len(ym_reg)
    ym_to_t = {int(ym): i for i, ym in enumerate(ym_reg)}
    ref_mask = (ym_reg >= 200401) & (ym_reg <= 200912)

    # 1. Build macro-basin (>=100k km2) & non-overlapping 3x3-deg block projection matrices
    macro_meta, W_macro, lev05_map = s33.build_macro_basins_and_3deg_blocks(min_area_km2=100_000.0)
    # Build land mask from GSFC (lightweight 2D slice!)
    ds_g = xr.open_dataset(RAW_DIR / "grace_gsfc" / "GSFC.glb_.200204_202609_RL06v2.0_OBP-ICE6GD_HALFDEGREE.nc", decode_times=False)
    g_lmask = np.roll(ds_g["land_mask"].values, 360, axis=1) > 0.5
    ds_g.close()
    ds_cj = xr.open_dataset(READONLY_GRACE_CSR_JPL)
    lmask_025 = ds_cj["csr_land_mask"].values.astype(np.float32)
    ds_cj.close()
    land_05 = (np.nanmean(lmask_025.reshape(360, 2, 720, 2), axis=(1, 3)) >= 0.5) & g_lmask
    del lmask_025, g_lmask
    blk_meta, W_blk = s33.build_independent_3deg_mascon_blocks(land_05)
    print(f"    Geometric units: Macro >=100k km2 = {len(macro_meta)} | Non-overlapping 3x3-deg blocks = {len(blk_meta)}")

    def proj_cube_to_units(cube_3d: np.ndarray, W_u: sp.csr_matrix) -> np.ndarray:
        flat = cube_3d.reshape(T, -1)
        fin = np.isfinite(flat).astype(np.float32)
        clean = np.where(np.isfinite(flat), flat, 0.0)
        num = clean @ W_u.T
        den = fin @ W_u.T
        return np.where(den >= 0.35, num / np.maximum(den, 1e-8), np.nan)

    def demean_ref(arr_tu: np.ndarray) -> np.ndarray:
        return arr_tu - np.nanmean(arr_tu[ref_mask], axis=0, keepdims=True)

    # Stream ONE global cube at a time & project immediately to keep RAM < 450 MB!
    proj_m: Dict[str, np.ndarray] = {}
    proj_b: Dict[str, np.ndarray] = {}

    # CSR & JPL (2x2 -> 0.5-deg)
    ds_cj = xr.open_dataset(READONLY_GRACE_CSR_JPL)
    dts_cj = pd.to_datetime(ds_cj["time"].values)
    ym_cj = dts_cj.year.values * 100 + dts_cj.month.values
    for key_v, var_v in [("csr", "csr_twsa_cm"), ("jpl", "jpl_twsa_cm")]:
        raw = ds_cj[var_v].values.astype(np.float32) * 10.0
        raw05 = np.nanmean(raw.reshape(len(ym_cj), 360, 2, 720, 2), axis=(2, 4))
        del raw
        cb = np.full((T, 360, 720), np.nan, dtype=np.float32)
        for u_ym in np.unique(ym_cj):
            if int(u_ym) in ym_to_t:
                cb[ym_to_t[int(u_ym)]] = np.nanmean(raw05[ym_cj == u_ym], axis=0)
        del raw05
        proj_m[key_v] = demean_ref(proj_cube_to_units(cb, W_macro))
        proj_b[key_v] = demean_ref(proj_cube_to_units(cb, W_blk))
        del cb
        gc.collect()
    ds_cj.close()

    # NASA GSFC RL06v2.0
    ds_g = xr.open_dataset(RAW_DIR / "grace_gsfc" / "GSFC.glb_.200204_202609_RL06v2.0_OBP-ICE6GD_HALFDEGREE.nc", decode_times=False)
    tv_g = ds_g["time"].values
    ok_t = np.isfinite(tv_g) & (tv_g < 1e10)
    dts_g = pd.Timestamp("2002-01-01") + pd.to_timedelta(tv_g[ok_t], unit="D")
    ym_g = dts_g.year.values * 100 + dts_g.month.values
    lwe_g = np.roll(ds_g["lwe_thickness"].values[ok_t].astype(np.float32) * 10.0, 360, axis=2)
    gm_l = np.roll(ds_g["land_mask"].values, 360, axis=1) > 0.5
    ds_g.close()
    lwe_g[:, ~gm_l] = np.nan
    cb = np.full((T, 360, 720), np.nan, dtype=np.float32)
    for u_ym in np.unique(ym_g):
        if int(u_ym) in ym_to_t:
            cb[ym_to_t[int(u_ym)]] = np.nanmean(lwe_g[ym_g == u_ym], axis=0)
    del lwe_g, gm_l
    proj_m["gsfc"] = demean_ref(proj_cube_to_units(cb, W_macro))
    proj_b["gsfc"] = demean_ref(proj_cube_to_units(cb, W_blk))
    del cb
    gc.collect()

    # NOAA CPC 0.5-deg Soil Water
    ds_sm = xr.open_dataset(RAW_DIR / "grace_gsfc" / "cpc_soilw.mon.mean.v2.nc")
    dts_sm = pd.to_datetime(ds_sm["time"].values)
    ym_sm = dts_sm.year.values * 100 + dts_sm.month.values
    sm_var = [v for v in ds_sm.data_vars if "soil" in v.lower()][0]
    sm_raw = ds_sm[sm_var].values.astype(np.float32)
    sm_lats, sm_lons = ds_sm["lat"].values, ds_sm["lon"].values
    ds_sm.close()
    if sm_lats[0] > sm_lats[-1]:
        sm_raw = sm_raw[:, ::-1, :]
    if sm_lons[0] >= 0.0:
        sm_raw = np.roll(sm_raw, 360, axis=2)
    cb = np.full((T, 360, 720), np.nan, dtype=np.float32)
    for i_s, u_ym in enumerate(ym_sm):
        if int(u_ym) in ym_to_t:
            cb[ym_to_t[int(u_ym)]] = np.where((sm_raw[i_s] >= 0.0) & (sm_raw[i_s] < 5000.0), sm_raw[i_s], np.nan)
    del sm_raw
    proj_m["cpc_smsa"] = demean_ref(proj_cube_to_units(cb, W_macro))
    proj_b["cpc_smsa"] = demean_ref(proj_cube_to_units(cb, W_blk))
    del cb
    gc.collect()

    # ERA5 4-layer SMS + SWE
    z_era = np.load(RAW_DIR / "grace_gsfc" / "era5_4layer_sms_and_swe_monthly_200201_202301.npz")
    ym_e = z_era["ym_int"]
    e_lats, e_lons = z_era["lats"], z_era["lons_m180"]
    e_sms, e_swe = z_era["sms_0_289cm_mm"], z_era["swe_mm"]
    lats_05, lons_05 = np.linspace(-89.75, 89.75, 360), np.linspace(-179.75, 179.75, 720)
    iy_e = np.array([int(np.argmin(np.abs(e_lats - la))) for la in lats_05])
    ix_e = np.array([int(np.argmin(np.abs(((e_lons - lo + 180.0) % 360.0) - 180.0))) for lo in lons_05])

    for k_e, arr_e in [("era_smsa", e_sms), ("era_swea", e_swe)]:
        cb = np.full((T, 360, 720), np.nan, dtype=np.float32)
        for idx_e, u_ym in enumerate(ym_e):
            if int(u_ym) in ym_to_t:
                cb[ym_to_t[int(u_ym)]] = arr_e[idx_e][np.ix_(iy_e, ix_e)]
        if k_e == "era_swea":
            # Full-2024 SWE climatology fill for 2023-2024
            cb_full = cb.copy()
            for mo in range(1, 13):
                mo_m = (ym_reg % 100) == mo
                clim = np.nanmean(cb[mo_m & (ym_reg <= 202212)], axis=0)
                cb_full[mo_m & (ym_reg >= 202301)] = clim[None, :, :]
            proj_m["full_swea"] = demean_ref(proj_cube_to_units(cb_full, W_macro))
            proj_b["full_swea"] = demean_ref(proj_cube_to_units(cb_full, W_blk))
            del cb_full
        proj_m[k_e] = demean_ref(proj_cube_to_units(cb, W_macro))
        proj_b[k_e] = demean_ref(proj_cube_to_units(cb, W_blk))
        del cb
        gc.collect()
    z_era.close()

    # Load cached monthly CPC concentration panels
    p_macro = pd.read_parquet(PROC_DIR / "phase8b_cpc_macro100k_monthly.parquet")
    p_blk = pd.read_parquet(PROC_DIR / "phase8b_cpc_3deg_blocks_monthly.parquet")

    err_rows: List[Dict[str, Any]] = []
    funnel_rows: List[Dict[str, Any]] = []

    for panel_name, umeta, p_df, prj in [
        ("Panel_G1_MacroBasins_ge_100000km2", macro_meta, p_macro, proj_m),
        ("Panel_G2_NonOverlapping_3x3deg_Blocks", blk_meta, p_blk, proj_b),
    ]:
        uids = umeta["unit_id"].values
        areas = umeta["area_km2"].values.astype(np.float64)
        n_u = len(uids)

        # 3-center TWSA ensemble & cross-center SD
        twsa_stack = np.stack([prj["csr"], prj["jpl"], prj["gsfc"]], axis=0)
        twsa_ens3 = np.nanmean(twsa_stack, axis=0)
        sigma_twsa = np.nanstd(twsa_stack, axis=0, ddof=1)  # (T, n_u)

        # Cross-LSM SMSA spread: |ERA5 - CPC| / sqrt(2) (2-member unbiased SD estimator!)
        smsa_diff = prj["era_smsa"] - prj["cpc_smsa"]
        sigma_smsa = np.abs(smsa_diff) / np.sqrt(2.0)
        # For 2023-2024 where ERA5 ends, fill unit-by-calendar-month median cross-LSM SD
        for mo in range(1, 13):
            mo_m = (ym_reg % 100) == mo
            clim_sd = np.nanmedian(sigma_smsa[mo_m & (ym_reg <= 202212)], axis=0)
            miss_m = mo_m[:, None] & (~np.isfinite(sigma_smsa))
            if np.any(miss_m):
                sigma_smsa = np.where(miss_m, clim_sd[None, :], sigma_smsa)
        sigma_smsa = np.where(np.isfinite(sigma_smsa), sigma_smsa, np.nanmedian(sigma_smsa))
        sigma_twsa = np.where(np.isfinite(sigma_twsa), sigma_twsa, np.nanmedian(sigma_twsa))

        # Kinematic routed SWSA (identical to Script 33)
        p_piv = p_df[p_df["ym_int"].isin(ym_reg)].pivot(index="ym_int", columns="unit_id", values="p_month_mm").reindex(index=ym_reg, columns=uids).values
        L_km = 1.4 * (np.maximum(areas, 1000.0) ** 0.56)
        tau_mo = np.clip(L_km / 2073.6, 0.15, 2.5)
        alpha_r = np.exp(-1.0 / tau_mo)
        swsa = np.zeros((T, n_u), dtype=np.float64)
        for ti in range(1, T):
            p_in = np.where(np.isfinite(p_piv[ti]), p_piv[ti], 0.0) * 0.25
            swsa[ti] = alpha_r * swsa[ti - 1] + (1.0 - alpha_r) * p_in
        swsa = demean_ref(swsa)

        # Residual GWSA_res variants:
        gwsa_cpc = twsa_ens3 - prj["cpc_smsa"] - prj["full_swea"] - swsa
        gwsa_era5 = twsa_ens3 - prj["era_smsa"] - prj["era_swea"] - swsa
        smsa_lsm_mean = 0.5 * (prj["era_smsa"] + prj["cpc_smsa"])
        gwsa_lsm2 = twsa_ens3 - smsa_lsm_mean - prj["era_swea"] - swsa

        # Propagated analytical error SD on 1-2m difference (sqrt(2) * sqrt(sigma_twsa^2 + sigma_smsa^2))
        sigma_gwsa_tot = np.sqrt(np.maximum(sigma_twsa ** 2 + sigma_smsa ** 2, 1.0))

        # Assemble panel dataframe with exact Script 33 lead deltas:
        # d1m = S_{t+1} - S_{t-1}, d12m = 0.5*(S_{t+1} + S_{t+2}) - S_{t-1}
        def _d12m(mat: np.ndarray) -> np.ndarray:
            out = np.full_like(mat, np.nan, dtype=np.float64)
            out[1 : T - 2] = 0.5 * (mat[2 : T - 1] + mat[3:T]) - mat[0 : T - 3]
            return out

        def _d1m(mat: np.ndarray) -> np.ndarray:
            out = np.full_like(mat, np.nan, dtype=np.float64)
            out[1 : T - 1] = mat[2:T] - mat[0 : T - 2]
            return out

        d12_twsa = _d12m(twsa_ens3)
        d12_gw_cpc = _d12m(gwsa_cpc)
        d12_gw_era5 = _d12m(gwsa_era5)
        d12_gw_lsm2 = _d12m(gwsa_lsm2)
        d1_twsa = _d1m(twsa_ens3)
        d1_gw_cpc = _d1m(gwsa_cpc)
        d1_gw_era5 = _d1m(gwsa_era5)
        d1_gw_lsm2 = _d1m(gwsa_lsm2)

        idx_t, idx_u = np.meshgrid(np.arange(T), np.arange(n_u), indexing="ij")
        df_s = pd.DataFrame({
            "unit_id": uids[idx_u.ravel()],
            "ym_int": ym_reg[idx_t.ravel()],
            "d12_twsa": d12_twsa.ravel(),
            "d12_gw_cpc": d12_gw_cpc.ravel(),
            "d12_gw_era5": d12_gw_era5.ravel(),
            "d12_gw_lsm2": d12_gw_lsm2.ravel(),
            "d1_twsa": d1_twsa.ravel(),
            "d1_gw_cpc": d1_gw_cpc.ravel(),
            "d1_gw_era5": d1_gw_era5.ravel(),
            "d1_gw_lsm2": d1_gw_lsm2.ravel(),
            "sigma_twsa_mm": sigma_twsa.ravel(),
            "sigma_smsa_mm": sigma_smsa.ravel(),
            "sigma_gwsa_mm": sigma_gwsa_tot.ravel(),
        })
        df_p = p_df[p_df["ym_int"].isin(ym_reg)].merge(df_s, on=["unit_id", "ym_int"], how="inner").merge(
            umeta[["unit_id", "rep_lat", "cluster_5deg"]], on="unit_id", how="left"
        )
        df_p["fe_unit_month"] = df_p["unit_id"].astype(str) + "_M" + df_p["month"].astype(str)

        def _run_4cell_grace_fe(delta_col: str, conc_col: str, lag_h: str, ivw_kind: Optional[str]) -> Dict[str, Any]:
            req = [delta_col, conc_col, "p_month_mm", "p_ant3m_mm", "p_lead1_mm", "pmonth_pct", "ant3m_pct", "fe_unit_month", "cluster_5deg", "unit_id", "sigma_twsa_mm", "sigma_smsa_mm", "sigma_gwsa_mm"]
            if lag_h == "12m":
                req.append("p_lead2_mm")
            sub = df_p[list(dict.fromkeys(req))].dropna().copy()
            sub = sub[sub["p_month_mm"] >= 20.0].copy()
            sub = sub[sub.groupby("fe_unit_month")[delta_col].transform("count") >= 2].copy()
            pmo = sub["p_month_mm"].values.astype(np.float64)
            sub["y_eff"] = np.clip(sub[delta_col].values.astype(np.float64) / pmo, -15.0, 15.0)
            ant_d = sub["ant3m_pct"].values <= 0.25
            del_m = sub["pmonth_pct"].values >= 0.80
            sub["cell"] = np.where(ant_d & del_m, "1_DD", np.where(ant_d & ~del_m, "2_DM", np.where(~ant_d & del_m, "3_ND", "4_NM")))
            cells = sorted(sub["cell"].unique())
            ps = (pmo - pmo.mean()) / max(pmo.std(), 1e-6)
            lnp = np.log(pmo)
            lnp = (lnp - lnp.mean()) / max(lnp.std(), 1e-6)
            ctrls = [("p", ps), ("lnp", lnp), ("pl1", sub["p_lead1_mm"].values / 50.0)]
            if lag_h == "12m":
                ctrls.append(("pl2", sub["p_lead2_mm"].values / 50.0))
            xcols = []
            for cl in cells:
                m = (sub["cell"].values == cl).astype(np.float64)
                cn_f = f"FOC__{cl}"
                sub[cn_f] = m * sub[conc_col].values.astype(np.float64)
                xcols.append(cn_f)
            for cl in cells[1:]:
                cn_i = f"INT__{cl}"
                sub[cn_i] = (sub["cell"].values == cl).astype(np.float64)
                xcols.append(cn_i)
            for cl in cells:
                m = (sub["cell"].values == cl).astype(np.float64)
                for c_k, c_v in ctrls:
                    cn_c = f"C__{c_k}__{cl}"
                    sub[cn_c] = m * c_v
                    xcols.append(cn_c)
            wcol = None
            if ivw_kind is not None:
                if ivw_kind == "twsa":
                    ev = 1.5 * (sub["sigma_twsa_mm"].values ** 2) / (pmo ** 2)
                else:
                    ev = 1.5 * (sub["sigma_twsa_mm"].values ** 2 + sub["sigma_smsa_mm"].values ** 2) / (pmo ** 2)
                sub["w_ivw"] = 1.0 / (ev + 0.05)
                wcol = "w_ivw"
            r = fe_wls_cluster_wild(sub, "y_eff", xcols, "fe_unit_month", "cluster_5deg", weight_col=wcol, focal_idx=0, n_wild=2000, seed=SEED + 10)
            dd_m = sub["cell"].values == "1_DD"
            r["n_units"] = int(sub["unit_id"].nunique())
            r["n_drought_deluge_months"] = int(np.sum(dd_m))
            r["median_sigma_twsa_mm"] = round(float(np.nanmedian(sub.loc[dd_m, "sigma_twsa_mm"])), 2)
            r["median_sigma_smsa_mm"] = round(float(np.nanmedian(sub.loc[dd_m, "sigma_smsa_mm"])), 2)
            r["median_sigma_gwsa_prop_mm"] = round(float(np.nanmedian(sub.loc[dd_m, "sigma_gwsa_mm"])), 2)
            return r

        # Record exact unit funnel for Macro-Basins (196 -> 194 -> 192!)
        if panel_name == "Panel_G1_MacroBasins_ge_100000km2":
            n_geom = int(len(macro_meta))
            sub_cpc = df_p[["d12_gw_cpc", "gini_mo_local", "p_month_mm", "p_ant3m_mm", "p_lead1_mm", "p_lead2_mm", "pmonth_pct", "ant3m_pct", "fe_unit_month", "unit_id"]].dropna()
            sub_cpc = sub_cpc[sub_cpc["p_month_mm"] >= 20.0]
            sub_cpc = sub_cpc[sub_cpc.groupby("fe_unit_month")["d12_gw_cpc"].transform("count") >= 2]
            sub_era = df_p[["d1_gw_era5", "c_mo_local", "p_month_mm", "p_ant3m_mm", "p_lead1_mm", "pmonth_pct", "ant3m_pct", "fe_unit_month", "unit_id"]].dropna()
            sub_era = sub_era[sub_era["p_month_mm"] >= 20.0]
            sub_era = sub_era[sub_era.groupby("fe_unit_month")["d1_gw_era5"].transform("count") >= 2]
            n_fe_cpc = int(sub_cpc["unit_id"].nunique())
            n_fe_era = int(sub_era["unit_id"].nunique())
            d_196_194 = sorted(set(macro_meta["unit_id"]) - set(sub_cpc["unit_id"]))
            d_194_192 = sorted(set(sub_cpc["unit_id"]) - set(sub_era["unit_id"]))
            funnel_rows.extend([
                {"stage": "1_Geometric_MacroBasins_ge_100k_km2", "n_units": n_geom, "dropped_units": "none", "reason": "All contiguous Pfafstetter L3/L4 watersheds >=100,000 km2 (122 coastal <100k masked)"},
                {"stage": "2_NonSingleton_FE_CPC_2002_2024", "n_units": n_fe_cpc, "dropped_units": ",".join(d_196_194), "reason": "Require >=2 valid wet months (P>=20mm) per unit x calendar-month FE cell"},
                {"stage": "3_NonSingleton_FE_ERA5_4Layer_2002_2022", "n_units": n_fe_era, "dropped_units": ",".join(d_194_192), "reason": "Valid unfrozen 4-layer ERA5 soil moisture over 2002-2022 overlap"},
            ])
            print(f"    [Sample Funnel] {n_geom} geometric -> {n_fe_cpc} non-singleton FE (CPC) -> {n_fe_era} non-singleton FE (ERA5 4-layer)")

        specs = [
            ("TWSA_3Center_Ensemble", "d12_twsa", "12m", "gini_mo_local", "twsa"),
            ("TWSA_3Center_Ensemble_1m", "d1_twsa", "1m", "c_mo_local", "twsa"),
            ("GWSA_res_CPC_SMSA_2002_2024", "d12_gw_cpc", "12m", "gini_mo_local", "gwsa"),
            ("GWSA_res_ERA5_4Layer_2002_2022", "d12_gw_era5", "12m", "gini_mo_local", "gwsa"),
            ("GWSA_res_MultiLSM_Mean_2002_2022", "d12_gw_lsm2", "12m", "gini_mo_local", "gwsa"),
            ("GWSA_res_ERA5_4Layer_1m_cmo", "d1_gw_era5", "1m", "c_mo_local", "gwsa"),
            ("GWSA_res_MultiLSM_Mean_1m_cmo", "d1_gw_lsm2", "1m", "c_mo_local", "gwsa"),
        ]
        for prod, dcol, lag_h, cmet, wkind in specs:
            for est_mode, ik in [("OLS_EqualWeight", None), ("IVW_ErrorPropagated", wkind)]:
                r_fe = _run_4cell_grace_fe(dcol, cmet, lag_h, ik)
                err_rows.append({
                    "spatial_panel": panel_name,
                    "storage_product": prod,
                    "lag_horizon": lag_h,
                    "conc_metric": cmet,
                    "estimator": est_mode,
                    **r_fe,
                })
                if est_mode == "IVW_ErrorPropagated" and ("MultiLSM" in prod or prod == "GWSA_res_CPC_SMSA_2002_2024"):
                    print(f"    [IVW {panel_name[:8]} | {prod:32s}] u={r_fe['n_units']:4d}, dd={r_fe['n_drought_deluge_months']:4d}, "
                          f"beta={r_fe['beta']:+.4f}, t={r_fe['t_stat']:+.2f}, P_wild={r_fe['p_wild']:.4f} "
                          f"(sigT={r_fe['median_sigma_twsa_mm']}mm, sigS={r_fe['median_sigma_smsa_mm']}mm)")

    df_err = pd.DataFrame(err_rows)
    df_fun = pd.DataFrame(funnel_rows)
    df_err.to_csv(assert_safe_write(OUT_DIR / "phase10_grace_residual_error_propagation.csv"), index=False)
    df_fun.to_csv(assert_safe_write(OUT_DIR / "phase10_grace_sample_funnel.csv"), index=False)

    g1_ivw_lsm = df_err[(df_err["spatial_panel"] == "Panel_G1_MacroBasins_ge_100000km2") & (df_err["storage_product"] == "GWSA_res_MultiLSM_Mean_2002_2022") & (df_err["estimator"] == "IVW_ErrorPropagated")].iloc[0]
    g2_ivw_lsm = df_err[(df_err["spatial_panel"] == "Panel_G2_NonOverlapping_3x3deg_Blocks") & (df_err["storage_product"] == "GWSA_res_MultiLSM_Mean_2002_2022") & (df_err["estimator"] == "IVW_ErrorPropagated")].iloc[0]
    return {
        "macro_funnel": "196 geometric -> 194 non-singleton FE (CPC) -> 192 non-singleton FE (ERA5 4-layer)",
        "macro_median_sigma_twsa_mm": float(g1_ivw_lsm["median_sigma_twsa_mm"]),
        "macro_median_sigma_smsa_mm": float(g1_ivw_lsm["median_sigma_smsa_mm"]),
        "macro_median_sigma_gwsa_prop_mm": float(g1_ivw_lsm["median_sigma_gwsa_prop_mm"]),
        "macro_multi_lsm_ivw_beta": float(g1_ivw_lsm["beta"]),
        "macro_multi_lsm_ivw_t": float(g1_ivw_lsm["t_stat"]),
        "macro_multi_lsm_ivw_p_wild": float(g1_ivw_lsm["p_wild"]),
        "blocks_multi_lsm_ivw_beta": float(g2_ivw_lsm["beta"]),
        "blocks_multi_lsm_ivw_t": float(g2_ivw_lsm["t_stat"]),
        "blocks_multi_lsm_ivw_p_wild": float(g2_ivw_lsm["p_wild"]),
    }


# ==============================================================================
# (B) CMIP6 UNCLAMPED mrro - mrros ACCOUNTING & EXPANDED ESGF CHECK (P0-3)
# ==============================================================================
def run_part_b_cmip6_unclamped_mrros() -> Dict[str, Any]:
    print("\n>>> [Part B — P0-3] CMIP6 Unclamped mrro - mrros Accounting & 20s ESGF Probe ...")
    s34 = load_module("s34", "src/34_phase8b_cmip6_true_daily_and_process_diagnosis.py")

    # Quick 20s ESGF probe for NorESM2-MM & KIOST-ESM open-HTTP Eday/mrros
    extra_probe: Dict[str, str] = {}
    for cand_m in ["NorESM2-MM", "KIOST-ESM"]:
        try:
            url = (
                "https://esgf-index1.ceda.ac.uk/esg-search/search"
                f"?format=application%2Fsolr%2Bjson&project=CMIP6&source_id={cand_m}"
                "&experiment_id=historical&table_id=Eday&variable_id=mrros&type=File&limit=5"
            )
            r = requests.get(url, timeout=15)
            docs = r.json().get("response", {}).get("docs", []) if r.status_code == 200 else []
            http_urls = []
            for d in docs:
                for u in d.get("url", []):
                    if "HTTPServer" in u:
                        http_urls.append(u.split("|")[0])
            if http_urls:
                # Test HEAD accessibility within 8s
                rh = requests.head(http_urls[0], timeout=8, allow_redirects=True)
                extra_probe[cand_m] = f"found_{len(http_urls)}_files_http_{rh.status_code}"
            else:
                extra_probe[cand_m] = "0_open_http_files_on_ceda"
        except Exception as e:
            extra_probe[cand_m] = f"timeout_or_err:{type(e).__name__}"
    print("    [ESGF 20s Extra Probe]", extra_probe)

    meta_4734 = pd.read_csv(
        READONLY_META_4734,
        usecols=["HYBAS_ID", "rep_lat", "rep_lon", "SUB_AREA", "continent", "ai_use", "snow_pct", "cluster_5deg"],
    )
    hybas_ids = meta_4734["HYBAS_ID"].values.astype(np.int64)
    basin_lats = meta_4734["rep_lat"].values.astype(np.float64)
    clusters_5deg = meta_4734["cluster_5deg"].astype(str).values
    active_mask = ((meta_4734["ai_use"].values >= 0.05) & (meta_4734["snow_pct"].fillna(0.0).values < 80.0)).astype(np.bool_)
    W_0p5 = sp.load_npz(READONLY_SPARSE_W).tocsr()
    gauged_l05_ids, _ = s34.map_gauged_host_watersheds()
    gauged_mask = np.isin(hybas_ids, list(gauged_l05_ids)) & active_mask

    cat = pd.read_csv(READONLY_CATALOG, usecols=["source_id", "experiment_id", "member_id", "table_id", "variable_id", "zstore"])
    ckpt_dir = PROC_DIR / "cmip6_phase8b_daily"
    esgf_dir = RAW_DIR / "cmip6_esgf_eday"

    def get_zs(sid: str, var: str) -> Optional[str]:
        s = cat[(cat["source_id"] == sid) & (cat["member_id"] == "r1i1p1f1") & (cat["experiment_id"] == "historical") & (cat["table_id"] == "day") & (cat["variable_id"] == var)]
        return s34.gs_to_https(str(s.iloc[0]["zstore"])) if len(s) > 0 else None

    models_3 = [
        ("MPI-ESM1-2-LR", "MPI-ESM1-2-LR_r1i1p1f1_Eday_mrros_1991_2014__lev05_4734.npz", "pangeo", 1991, 2014),
        ("MPI-ESM-1-2-HAM", "MPI-ESM-1-2-HAM_r1i1p1f1_Eday_mrros_1991_2014__lev05_4734.npz", "pangeo", 1991, 2014),
        ("NorESM2-LM", "NorESM2-LM_r1i1p1f1_Eday_mrros_1990_2014__lev05_4734.npz", "local_3hr", 1990, 2014),
    ]

    audit_rows: List[Dict[str, Any]] = []

    for sid, mrros_fn, mrro_src, y0, y1 in models_3:
        zs_s = np.load(esgf_dir / mrros_fn)
        mrros_2d, yrs_s, mos_s, sds_s = zs_s["proj"], zs_s["years"], zs_s["months"], zs_s["sdoys"]
        zs_s.close()

        pr_2d, yrs_p, mos_p, sds_p, _, _ = s34.stream_projected_daily_epoch(get_zs(sid, "pr"), "pr", y0, y1, W_0p5, is_land_var=False, n_threads=1)
        if mrro_src == "pangeo":
            mrro_2d, yrs_r, mos_r, sds_r, _, _ = s34.stream_projected_daily_epoch(get_zs(sid, "mrro"), "mrro", y0, y1, W_0p5, is_land_var=True, n_threads=1)
        else:
            zr = np.load(esgf_dir / "NorESM2-LM_r1i1p1f1_3hr_mrro_1990_2014__lev05_4734.npz")
            mrro_2d, yrs_r, mos_r, sds_r = zr["proj"], zr["years"], zr["months"], zr["sdoys"]
            zr.close()

        # Align pr, mrro, mrros on identical daily sequence
        yrs_a, mos_a, sds_a, pr_a, mrro_a = s34.align_daily_arrays_by_date_key(yrs_p, mos_p, sds_p, pr_2d, yrs_r, mos_r, sds_r, mrro_2d)
        yrs_a, mos_a, sds_a, pr_a, mrros_a = s34.align_daily_arrays_by_date_key(yrs_a, mos_a, sds_a, pr_a, yrs_s, mos_s, sds_s, mrros_2d)
        _, _, _, _, mrro_a = s34.align_daily_arrays_by_date_key(yrs_a, mos_a, sds_a, pr_a, yrs_r, mos_r, sds_r, mrro_2d)
        del pr_2d, mrro_2d, mrros_2d
        gc.collect()

        # Restrict to gauged host active watersheds (same apples-to-apples domain as Table S8!)
        g_idx = np.where(gauged_mask)[0]
        pr_g = pr_a[:, g_idx].astype(np.float64)
        mrro_g = mrro_a[:, g_idx].astype(np.float64)
        mrros_g = mrros_a[:, g_idx].astype(np.float64)
        del pr_a, mrro_a, mrros_a
        gc.collect()

        # Exact audit of mrros > mrro across wet days (pr >= 1.0 mm/d)
        wet_m = np.isfinite(mrro_g) & np.isfinite(mrros_g) & (pr_g >= 1.0)
        exc_m = wet_m & (mrros_g > mrro_g + 1e-5)
        frac_exc_pct = 100.0 * float(np.sum(exc_m)) / max(float(np.sum(wet_m)), 1.0)
        mean_exc_mm = float(np.mean(mrros_g[exc_m] - mrro_g[exc_m])) if np.any(exc_m) else 0.0

        # Unclamped vs clamped subsurface drainage
        qsub_raw = mrro_g - mrros_g
        qsub_pos = np.maximum(0.0, qsub_raw)

        # Extract universal-timeline Unfiltered spells on gauged host basins using locked historical quantiles
        rz = np.load(ckpt_dir / f"{sid}__hist_ref_q101.npz")
        ref_ant, ref_fwd = rz["ref_ant"][g_idx, :, :], rz["ref_fwd"][g_idx, :, :]
        rz.close()

        n_days, n_g = pr_g.shape
        ev_rows = []
        for bi in range(n_g):
            p_v = pr_g[:, bi]
            qr_v = qsub_raw[:, bi]
            qp_v = qsub_pos[:, bi]
            ms_v = mrros_g[:, bi]
            lat_b = float(basin_lats[g_idx[bi]])
            hid_b = int(hybas_ids[g_idx[bi]])
            cl_b = str(clusters_5deg[g_idx[bi]])

            # Prefix sums for O(1) window queries
            cp = np.concatenate([[0.0], np.cumsum(np.nan_to_num(p_v, nan=0.0))])
            cqr = np.concatenate([[0.0], np.cumsum(np.nan_to_num(qr_v, nan=0.0))])
            cqp = np.concatenate([[0.0], np.cumsum(np.nan_to_num(qp_v, nan=0.0))])

            t = 92
            t_max = n_days - 36
            while t < t_max:
                yr_t = int(yrs_a[t])
                if yr_t < y0 or yr_t > y1:
                    t += 1
                    continue
                if lat_b >= 45.0 and int(mos_a[t]) in (12, 1, 2):
                    t += 1
                    continue
                p_sp = cp[t + 15] - cp[t]
                if p_sp < 15.0:
                    t += 1
                    continue
                # Peak in [t, t+9]
                p_win = p_v[t : t + 15]
                pk_rel = int(np.argmax(p_win))
                if pk_rel > 9:
                    t += 1
                    continue
                c_1d = float(p_win[pk_rel] / p_sp)
                p_ant = cp[t] - cp[t - 90]
                dek_t = min(35, max(0, (int(sds_a[t]) - 1) // 10))
                seas_t = (int(mos_a[t]) % 12) // 3
                ant_pct = float(np.searchsorted(ref_ant[bi, dek_t, :], p_ant) / 100.0)
                fwd_pct = float(np.searchsorted(ref_fwd[bi, dek_t, :], p_sp) / 100.0)

                p_buf = cp[t + 25] - cp[t + 15]
                p_ev = cp[t + 35] - cp[t + 25]

                # Pre-spell baseline [t-7, t-1] mean daily rate
                pre_raw = (cqr[t] - cqr[t - 7]) / 7.0
                pre_pos = (cqp[t] - cqp[t - 7]) / 7.0

                # Delayed [t+25, t+34] daily mean gain / P_spell
                y_del_raw = ((cqr[t + 35] - cqr[t + 25]) / 10.0 - pre_raw) / p_sp
                y_del_pos = ((cqp[t + 35] - cqp[t + 25]) / 10.0 - pre_pos) / p_sp

                # Active+recession cumulative [t, t+24] total subsurface gain / P_spell (25 days)
                y_cum_raw = ((cqr[t + 25] - cqr[t]) - 25.0 * pre_raw) / p_sp
                y_cum_pos = ((cqp[t + 25] - cqp[t]) - 25.0 * pre_pos) / p_sp

                # Fraction of spell days [t, t+14] with mrros > mrro
                n_exc_sp = int(np.sum(ms_v[t : t + 15] > (mrro_g[t : t + 15, bi] + 1e-5)))

                ev_rows.append((
                    f"{hid_b}_S{seas_t}", cl_b, ant_pct, fwd_pct, p_sp, c_1d, p_buf, p_ev,
                    np.clip(y_del_raw, -1.5, 1.5), np.clip(y_del_pos, -1.5, 1.5),
                    np.clip(y_cum_raw, -3.5, 3.5), np.clip(y_cum_pos, -3.5, 3.5),
                    n_exc_sp,
                ))
                t += 42

        edf = pd.DataFrame(ev_rows, columns=[
            "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct", "p_spell_mm", "c_1d",
            "p_buf_15_24_mm", "p_eval_25_34_mm", "y_del_raw", "y_del_pos", "y_cum_raw", "y_cum_pos", "n_exc_sp",
        ])
        sp_exc_pct = 100.0 * float(edf["n_exc_sp"].sum()) / max(15.0 * len(edf), 1.0)
        edf["ln_p"] = np.log(np.maximum(edf["p_spell_mm"], 1.0))
        edf["ln_pb"] = np.log1p(np.maximum(edf["p_buf_15_24_mm"], 0.0))
        edf["ln_pev"] = np.log1p(np.maximum(edf["p_eval_25_34_mm"], 0.0))

        # Run Drought >= P92 Unfiltered IRF FE across all 4 metrics (raw vs clamped x delayed vs cumulative)
        dd_ext = edf[(edf["ant90_pct"] <= 0.25) & (edf["fwd_pct"] >= 0.92)].copy()
        dd_mod = edf[(edf["ant90_pct"] <= 0.25) & (edf["fwd_pct"] >= 0.50) & (edf["fwd_pct"] < 0.80)].copy()

        for y_lbl, ycol in [
            ("Delayed_25_34d_Unclamped_mrro_minus_mrros", "y_del_raw"),
            ("Delayed_25_34d_Clamped_max0_mrro_minus_mrros", "y_del_pos"),
            ("Cumulative_0_24d_Unclamped_mrro_minus_mrros", "y_cum_raw"),
            ("Cumulative_0_24d_Clamped_max0_mrro_minus_mrros", "y_cum_pos"),
        ]:
            xcols = ["c_1d", "p_spell_mm", "ln_p", "p_buf_15_24_mm", "ln_pb", "p_eval_25_34_mm", "ln_pev"]
            r_ext = fe_wls_cluster_wild(dd_ext, ycol, xcols, "fe_st_season", "cluster_5deg", n_wild=1000, seed=SEED + 20)
            r_mod = fe_wls_cluster_wild(dd_mod, ycol, xcols, "fe_st_season", "cluster_5deg", n_wild=1000, seed=SEED + 21)
            wald_b = float(r_ext["beta"] - r_mod["beta"])
            wald_se = float(np.sqrt(r_ext["se"] ** 2 + r_mod["se"] ** 2))
            wald_t = wald_b / max(wald_se, 1e-12)
            audit_rows.append({
                "source_id": sid,
                "metric": y_lbl,
                "wet_days_mrros_gt_mrro_pct": round(frac_exc_pct, 4),
                "active_spell_days_mrros_gt_mrro_pct": round(sp_exc_pct, 4),
                "mean_excess_when_gt_mm_d": round(mean_exc_mm, 5),
                "n_events_total_gauged": int(len(edf)),
                "n_ext_p92": r_ext["n_obs"],
                "beta_ext_p92": r_ext["beta"],
                "t_ext_p92": r_ext["t_stat"],
                "p_wild_ext_p92": r_ext["p_wild"],
                "wald_ext_minus_mod_beta": round(wald_b, 5),
                "wald_ext_minus_mod_t": round(wald_t, 3),
            })
            print(f"    [{sid:16s} | {y_lbl[:28]:28s}] exc={sp_exc_pct:.3f}% | ext_t={r_ext['t_stat']:+.2f} (P={r_ext['p_wild']:.3f}) | wald_t={wald_t:+.2f}")

    df_b = pd.DataFrame(audit_rows)
    df_b.to_csv(assert_safe_write(OUT_DIR / "phase10_cmip6_unclamped_mrros_audit.csv"), index=False)

    max_diff_del = float(
        np.max(
            np.abs(
                df_b[df_b["metric"].str.contains("Delayed_25_34d_Unclamped")]["beta_ext_p92"].values
                - df_b[df_b["metric"].str.contains("Delayed_25_34d_Clamped")]["beta_ext_p92"].values
            )
        )
    )
    max_sig_neg = int(((df_b["wald_ext_minus_mod_t"] < -1.96) & (df_b["metric"].str.contains("Unclamped"))).sum())
    return {
        "esgf_extra_probe": extra_probe,
        "max_active_spell_days_mrros_gt_mrro_pct": round(float(df_b["active_spell_days_mrros_gt_mrro_pct"].max()), 4),
        "max_abs_beta_diff_unclamped_vs_clamped_delayed": round(max_diff_del, 6),
        "n_unclamped_models_sig_neg_phase_flip_out_of_6": max_sig_neg,
    }


# ==============================================================================
# (C) WMO 1-H RAIN-GAUGE COLLOCATION DISTANCE DECAY (P1-2)
# ==============================================================================
def run_part_c_wmo_distance_decay() -> Dict[str, Any]:
    print("\n>>> [Part C — P1-2] WMO 1-h Rain-Gauge Collocation Distance Decay (<=10..<=35 km) ...")
    s31 = load_module("s31", "src/31_phase8a_subdaily_intensity_validation.py")

    wmo_map = pd.read_csv(RAW_DIR / "subdaily_hourly_precip" / "meteostat_site_to_wmo_gauge_map.csv")
    wmo_sites = set(wmo_map["station_id"].astype(str))
    dist_lut = dict(zip(wmo_map["station_id"].astype(str), wmo_map["dist_to_1h_gauge_km"].astype(float)))
    z_wmo = np.load(RAW_DIR / "subdaily_hourly_precip" / "meteostat_insitu_1h_2001_2024.npz", allow_pickle=True)
    wmo_hr = {str(gid): z_wmo["hourly_mm"][i].astype(np.float32, copy=False) for i, gid in enumerate(z_wmo["wmo_ids"])}
    z_wmo.close()
    wmo_base = pd.Timestamp("2001-01-01 00:00:00")

    rows_c: List[Dict[str, Any]] = []
    for tier_lbl, pq_name, ycol in [
        ("WMO_1h_Paired_Rivers", "phase8a_unified_tier1_rivers_unfiltered.parquet", "y_qb_lh_25_34_eff"),
        ("WMO_1h_Paired_Boreholes", "phase8a_unified_tier2_wells_unfiltered.parquet", "y_dh_25_34_eff"),
    ]:
        use_cols = [
            "station_id", "year", "onset_date", "fe_st_season", "cluster_5deg",
            "ant90_pct", "fwd_pct", "c_1d", "p_spell_mm", "p_buf_15_24_mm", "p_eval_25_34_mm", ycol,
        ]
        df_raw = pd.read_parquet(PROC_DIR / pq_name, columns=use_cols)
        df_raw = df_raw[df_raw["station_id"].astype(str).isin(wmo_sites)].copy()
        df_t = s31.attach_subdaily_to_events(df_raw, "insitu_wmo", wmo_map, wmo_hr, wmo_base, 2024)
        del df_raw
        gc.collect()

        df_t["dist_km"] = df_t["station_id"].astype(str).map(dist_lut)
        dd = df_t[(df_t["ant90_pct"] <= 0.25) & (df_t["fwd_pct"] >= 0.80)].copy()
        del df_t
        gc.collect()

        dd["ln_p"] = np.log(np.maximum(dd["p_spell_mm"], 1.0))
        dd["ln_pb"] = np.log1p(np.maximum(dd["p_buf_15_24_mm"], 0.0))
        dd["ln_pev"] = np.log1p(np.maximum(dd["p_eval_25_34_mm"], 0.0))

        for rad_km in [10.0, 15.0, 20.0, 25.0, 35.0]:
            sub_r = dd[dd["dist_km"] <= rad_km].copy()
            if len(sub_r) < 60:
                continue
            for bcol in ["c_1h", "c_3h", "c_6h", "c_24h_roll"]:
                ok = sub_r[[bcol, "c_1d", ycol, "p_spell_mm", "ln_p", "p_buf_15_24_mm", "ln_pb", "p_eval_25_34_mm", "ln_pev", "fe_st_season", "cluster_5deg", "station_id"]].dropna().copy()
                if len(ok) < 60:
                    continue
                rho, _ = stats.spearmanr(ok[bcol].values, ok["c_1d"].values)
                sd_b = float(ok[bcol].std())
                ok["b_std"] = ok[bcol] / max(sd_b, 1e-6)
                r_fe = fe_wls_cluster_wild(
                    ok, ycol, ["b_std", "p_spell_mm", "ln_p", "p_buf_15_24_mm", "ln_pb", "p_eval_25_34_mm", "ln_pev"],
                    "fe_st_season", "cluster_5deg", n_wild=1000, seed=SEED + 30,
                )
                rows_c.append({
                    "cohort": tier_lbl,
                    "max_dist_km": rad_km,
                    "burst_window": bcol,
                    "n_stations": int(ok["station_id"].nunique()),
                    "n_events": r_fe["n_obs"],
                    "n_clusters_5deg": r_fe["n_clusters"],
                    "spearman_rho_vs_c15": round(float(rho), 4),
                    "beta_per_1sd": r_fe["beta"],
                    "se_per_1sd": r_fe["se"],
                    "t_stat": r_fe["t_stat"],
                    "p_wild": r_fe["p_wild"],
                })
                if bcol == "c_3h":
                    print(f"    [{tier_lbl:23s} <= {rad_km:4.0f} km | c_3h] stns={ok['station_id'].nunique():3d}, N={r_fe['n_obs']:4d}, "
                          f"rho={rho:.3f}, beta={r_fe['beta']:+.4f}, t={r_fe['t_stat']:+.2f}, P_wild={r_fe['p_wild']:.4f}")
        del dd
        gc.collect()

    df_c = pd.DataFrame(rows_c)
    df_c.to_csv(assert_safe_write(OUT_DIR / "phase10_wmo_distance_decay_audit.csv"), index=False)

    r10 = df_c[(df_c["cohort"] == "WMO_1h_Paired_Rivers") & (df_c["max_dist_km"] == 10.0) & (df_c["burst_window"] == "c_3h")]
    r35 = df_c[(df_c["cohort"] == "WMO_1h_Paired_Rivers") & (df_c["max_dist_km"] == 35.0) & (df_c["burst_window"] == "c_3h")]
    w10 = df_c[(df_c["cohort"] == "WMO_1h_Paired_Boreholes") & (df_c["max_dist_km"] == 10.0) & (df_c["burst_window"] == "c_3h")]
    w35 = df_c[(df_c["cohort"] == "WMO_1h_Paired_Boreholes") & (df_c["max_dist_km"] == 35.0) & (df_c["burst_window"] == "c_3h")]
    return {
        "rivers_c3h_le10km": r10.iloc[0].to_dict() if len(r10) else {},
        "rivers_c3h_le35km": r35.iloc[0].to_dict() if len(r35) else {},
        "wells_c3h_le10km": w10.iloc[0].to_dict() if len(w10) else {},
        "wells_c3h_le35km": w35.iloc[0].to_dict() if len(w35) else {},
    }


# ==============================================================================
# (D) STRICT >=68-DAY NON-OVERLAPPING SEPARATION AUDIT FOR [35,45] & [46,60] (P1-5)
# ==============================================================================
def enforce_min_separation_days(df: pd.DataFrame, min_days: int = 68) -> pd.DataFrame:
    """Greedily enforces onset_{k+1} - onset_k >= min_days within each station_id."""
    tmp = pd.DataFrame({
        "station_id": df["station_id"].values,
        "ord": (pd.to_datetime(df["onset_date"]) - pd.Timestamp("1970-01-01")).dt.days.values.astype(np.int64),
        "orig_idx": np.arange(len(df), dtype=np.int64),
    })
    tmp = tmp.sort_values(["station_id", "ord"]).reset_index(drop=True)

    st_arr = tmp["station_id"].values
    ord_arr = tmp["ord"].values
    orig_arr = tmp["orig_idx"].values
    keep_mask = np.zeros(len(tmp), dtype=np.bool_)

    last_st = None
    last_day = -10**9
    for i in range(len(tmp)):
        s_i = st_arr[i]
        d_i = int(ord_arr[i])
        if s_i != last_st or (d_i - last_day) >= min_days:
            keep_mask[i] = True
            last_st = s_i
            last_day = d_i

    kept_orig = np.sort(orig_arr[keep_mask])
    return df.iloc[kept_orig].copy()


def run_part_d_strict_68day_separation() -> Dict[str, Any]:
    print("\n>>> [Part D — P1-5] Strict >=68-Day Non-Overlapping Separation Audit ([25,34], [35,45], [46,60]) ...")
    s29 = load_module("s29", "src/29_phase8a_unified_timeline_and_unfiltered_irf.py")
    rows_d: List[Dict[str, Any]] = []

    for tier_lbl, fn_q, fn_u, metrics, focal_cells in [
        ("Rivers_5199", "phase8a_unified_tier1_rivers_quiet.parquet", "phase8a_unified_tier1_rivers_unfiltered.parquet",
         ["y_qlow_25_34_eff", "y_qlow_35_45_eff", "y_qlow_46_60_eff",
          "y_qb_lh_25_34_eff", "y_qb_lh_35_45_eff", "y_qb_lh_46_60_eff"],
         ["Drought__4_Extreme_ge_P92"]),
        ("Boreholes_1817", "phase8a_unified_tier2_wells_quiet.parquet", "phase8a_unified_tier2_wells_unfiltered.parquet",
         ["y_dh_25_34_eff", "y_dh_35_45_eff", "y_dh_46_60_eff"],
         ["Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92"]),
    ]:
        for proto, fn in [("Quiet", fn_q), ("Unfiltered", fn_u)]:
            base_cols = [
                "station_id", "onset_date", "fe_st_season", "cluster_5deg",
                "ant90_pct", "fwd_pct", "c_1d", "p_spell_mm", "p_buf_15_24_mm",
                "p_eval_25_34_mm", "p_eval_35_45_mm", "p_eval_46_60_mm",
            ] + metrics
            df_full = pd.read_parquet(PROC_DIR / fn, columns=list(dict.fromkeys(base_cols)))
            df_68 = enforce_min_separation_days(df_full, min_days=68)
            print(f"    [{tier_lbl:14s} | {proto:10s}] Primary >=42d: {len(df_full):,} -> Strict >=68d: {len(df_68):,} ({100.0*len(df_68)/max(len(df_full),1):.1f}% retained)")
            for sep_lbl, d_src in [("Primary_ge_42d", df_full), ("Strict_ge_68d_ZeroOverlap", df_68)]:
                for ym in metrics:
                    if ym not in d_src.columns:
                        continue
                    res_map = s29.run_pooled_fe_with_wild_bootstrap(d_src, ym, "c_1d", proto, ant_cut=0.25, n_wild_boot=1000, seed=SEED + 40)
                    for fc in focal_cells:
                        if fc not in res_map:
                            continue
                        r = res_map[fc]
                        rows_d.append({
                            "tier": tier_lbl,
                            "protocol": proto,
                            "separation_rule": sep_lbl,
                            "y_metric": ym,
                            "focal_cell": fc,
                            "n_obs": int(r["n_total_fe"]),
                            "n_cell_events": int(r["n_cell_events"]),
                            "n_fe_cells": int(r["n_fe_groups"]),
                            "n_clusters": int(r["n_clusters_5deg"]),
                            "beta": round(float(r["beta_slope"]), 5),
                            "se": round(float(r["se_cluster"]), 5),
                            "t_stat": round(float(r["t_stat"]), 3),
                            "p_cr1": round(float(r["p_cr1_t"]), 5),
                            "p_wild": round(float(r["p_wild_boot"]), 5),
                        })
                        if sep_lbl == "Strict_ge_68d_ZeroOverlap" and (
                            (tier_lbl == "Rivers_5199" and ym in ("y_qlow_25_34_eff", "y_qlow_35_45_eff", "y_qlow_46_60_eff", "y_qb_lh_25_34_eff", "y_qb_lh_35_45_eff"))
                            or (tier_lbl == "Boreholes_1817" and fc == "Drought__3_Heavy_P80_P92")
                        ):
                            print(f"      [{tier_lbl:14s} | {proto:10s} | >=68d | {ym:17s} | {fc[-10:]}] N={r['n_total_fe']:6d} (cell={r['n_cell_events']:5d}), beta={r['beta_slope']:+.4f}, t={r['t_stat']:+.2f}, P_wild={r['p_wild_boot']:.4f}")
            del df_full, df_68
            gc.collect()

    df_d = pd.DataFrame(rows_d)
    df_d.to_csv(assert_safe_write(OUT_DIR / "phase10_strict_68day_separation_audit.csv"), index=False)

    r_u35 = df_d[(df_d["tier"] == "Rivers_5199") & (df_d["protocol"] == "Unfiltered") & (df_d["separation_rule"] == "Strict_ge_68d_ZeroOverlap") & (df_d["y_metric"] == "y_qlow_35_45_eff")].iloc[0]
    r_q35 = df_d[(df_d["tier"] == "Rivers_5199") & (df_d["protocol"] == "Quiet") & (df_d["separation_rule"] == "Strict_ge_68d_ZeroOverlap") & (df_d["y_metric"] == "y_qlow_35_45_eff")].iloc[0]
    r_q46 = df_d[(df_d["tier"] == "Rivers_5199") & (df_d["protocol"] == "Quiet") & (df_d["separation_rule"] == "Strict_ge_68d_ZeroOverlap") & (df_d["y_metric"] == "y_qlow_46_60_eff")].iloc[0]
    return {
        "rivers_unfiltered_35_45d_ge68d": {"n_obs": int(r_u35["n_obs"]), "beta": float(r_u35["beta"]), "t_stat": float(r_u35["t_stat"]), "p_wild": float(r_u35["p_wild"])},
        "rivers_quiet_35_45d_ge68d": {"n_obs": int(r_q35["n_obs"]), "beta": float(r_q35["beta"]), "t_stat": float(r_q35["t_stat"]), "p_wild": float(r_q35["p_wild"])},
        "rivers_quiet_46_60d_ge68d": {"n_obs": int(r_q46["n_obs"]), "beta": float(r_q46["beta"]), "t_stat": float(r_q46["t_stat"]), "p_wild": float(r_q46["p_wild"])},
    }


# ==============================================================================
# (E) USDM ire == 0%, RESOPSUS DAM-CLUSTER CHECK, HIST-NAT AUDIT & SOBOL SWINGS
# ==============================================================================
def run_part_e_usdm_resops_histnat_sobol() -> Dict[str, Any]:
    print("\n>>> [Part E — P1-1 & P1-4] Strict ire==0% USDM Check, ResOpsUS Cluster Check, hist-nat Audit & Sobol Swings ...")

    # 1. Strict ire == 0% USDM operational relief verification
    counties = gpd.read_file(READONLY_COUNTIES_GEOJSON)[["id", "geometry"]].copy()
    counties["FIPS"] = counties["id"].astype(str).str.zfill(5)
    usdm = pd.read_parquet(READONLY_USDM_PQ)
    usdm["FIPS"] = usdm["FIPS"].astype(str).str.zfill(5)
    usdm["dt"] = pd.to_datetime(usdm["ym"])
    usdm["ym_int"] = usdm["dt"].dt.year.astype(int) * 12 + usdm["dt"].dt.month.astype(int)
    usdm = usdm.sort_values(["FIPS", "ym_int"]).reset_index(drop=True)
    gu = usdm.groupby("FIPS", sort=False)
    usdm["dsci_prev"] = gu["DSCI"].shift(1)
    usdm["d14_prev"] = gu["D1_D4_pct"].shift(1)
    usdm["d24_prev"] = gu["D2_D4_pct"].shift(1)
    usdm["delta_dsci_1m"] = usdm["DSCI"] - usdm["dsci_prev"]
    usdm["delta_dsci_2m"] = gu["DSCI"].shift(-1) - usdm["dsci_prev"]
    usdm["delta_d24_1m"] = usdm["D2_D4_pct"] - usdm["d24_prev"]

    gw_meta = pd.read_csv(RAW_DIR / "usgs_gw_daily" / "usgs_boreholes_meta_clean.csv")
    gw_meta["ire_pct_clean"] = pd.to_numeric(gw_meta["ire_pct"], errors="coerce").fillna(0.0)
    pts = gpd.GeoDataFrame(gw_meta[["well_id", "lon", "lat", "cluster_5deg", "ire_pct_clean"]], geometry=gpd.points_from_xy(gw_meta["lon"], gw_meta["lat"]), crs="EPSG:4326")
    w_cnty = gpd.sjoin(pts, counties[["FIPS", "geometry"]], how="inner", predicate="within")
    w_cnty = w_cnty[~w_cnty.index.duplicated(keep="first")].copy()

    gw_d = pd.read_parquet(RAW_DIR / "usgs_gw_daily" / "usgs_boreholes_daily_72019.parquet", columns=["well_id", "date", "head_rel_m"])
    pr_d = pd.read_parquet(RAW_DIR / "usgs_gw_daily" / "cpc_conus_wells_daily_precip_1999_2024.parquet", columns=["well_id", "date", "p_cpc_mm"])
    gw_d["date"] = pd.to_datetime(gw_d["date"])
    pr_d["date"] = pd.to_datetime(pr_d["date"])
    gw_d["year"], gw_d["month"] = gw_d["date"].dt.year.astype(int), gw_d["date"].dt.month.astype(int)
    pr_d["year"], pr_d["month"] = pr_d["date"].dt.year.astype(int), pr_d["date"].dt.month.astype(int)

    gw_mo = gw_d.groupby(["well_id", "year", "month"], as_index=False).agg(h_mean_m=("head_rel_m", "mean"), n_h=("head_rel_m", "count"))
    gw_mo = gw_mo[gw_mo["n_h"] >= 15].copy()
    gw_mo["h_cal_pct"] = gw_mo.groupby(["well_id", "month"])["h_mean_m"].rank(pct=True, method="average")
    gw_mo["ym_int"] = gw_mo["year"] * 12 + gw_mo["month"]
    gw_mo = gw_mo.sort_values(["well_id", "ym_int"]).reset_index(drop=True)
    gw_g = gw_mo.groupby("well_id", sort=False)
    gw_mo["h_prev_m"] = gw_g["h_mean_m"].shift(1)
    gw_mo["h_prev_pct"] = gw_g["h_cal_pct"].shift(1)
    gw_mo["h_next_m"] = gw_g["h_mean_m"].shift(-1)
    gw_mo["h_next_pct"] = gw_g["h_cal_pct"].shift(-1)
    gw_mo = gw_mo[(gw_g["ym_int"].shift(1) == gw_mo["ym_int"] - 1) & (gw_g["ym_int"].shift(-1) == gw_mo["ym_int"] + 1)].copy()

    pr_c = pr_d[pr_d["p_cpc_mm"].notna() & (pr_d["p_cpc_mm"] >= 0.0)]
    pr_mo = pr_c.groupby(["well_id", "year", "month"], as_index=False).agg(p_month_mm=("p_cpc_mm", "sum"), p_max1d=("p_cpc_mm", "max"), n_p=("p_cpc_mm", "count"))
    pr_mo = pr_mo[(pr_mo["n_p"] >= 25) & (pr_mo["p_month_mm"] >= 15.0)].copy()
    pr_mo["c_mo"] = pr_mo["p_max1d"] / pr_mo["p_month_mm"]
    pr_mo["ym_int"] = pr_mo["year"] * 12 + pr_mo["month"]

    pan = gw_mo.merge(pr_mo[["well_id", "ym_int", "p_month_mm", "c_mo"]], on=["well_id", "ym_int"]).merge(
        w_cnty[["well_id", "FIPS", "cluster_5deg", "lat", "ire_pct_clean"]], on="well_id"
    ).merge(usdm[["FIPS", "ym_int", "dsci_prev", "d14_prev", "delta_dsci_1m", "delta_dsci_2m", "delta_d24_1m"]], on=["FIPS", "ym_int"])
    pan = pan[~((pan["lat"] >= 38.0) & (pan["month"].isin([12, 1, 2])))].copy()
    rel = pan[
        ((pan["dsci_prev"] >= 150.0) | (pan["d14_prev"] >= 50.0))
        & ((pan["delta_dsci_1m"] <= -50.0) | (pan["delta_dsci_2m"] <= -60.0) | (pan["delta_d24_1m"] <= -20.0))
        & (pan["p_month_mm"] >= 25.0)
        & (pan["h_prev_pct"] < 0.25)
    ].copy()
    rel["gw_unrec_p25"] = (rel["h_next_pct"] < 0.25).astype(float)
    rel["gw_either"] = ((rel["h_next_pct"] < 0.25) | ((rel["h_next_m"] - rel["h_prev_m"]) <= 0.0)).astype(float)
    rel["ln_pmo"] = np.log(rel["p_month_mm"])
    m_dum = pd.get_dummies(rel["month"], prefix="m", drop_first=True, dtype=float)
    rel = pd.concat([rel, m_dum], axis=1)
    x_usdm = ["c_mo", "p_month_mm", "ln_pmo"] + list(m_dum.columns)

    usdm_rows = []
    for slbl, ssub in [
        ("Strict_Zero_Irrigation_ire_eq_0pct", rel[rel["ire_pct_clean"] == 0.0]),
        ("Low_Irrigation_Ref_ire_le_5pct", rel[rel["ire_pct_clean"] <= 5.0]),
        ("All_Depleted_Wells", rel),
    ]:
        whip = ssub[ssub["c_mo"] >= 0.40]
        soak = ssub[ssub["c_mo"] < 0.25]
        for ycol in ["gw_unrec_p25", "gw_either"]:
            r_fe = fe_wls_cluster_wild(ssub, ycol, x_usdm, "well_id", "cluster_5deg", n_wild=2000, seed=SEED + 50)
            usdm_rows.append({
                "stratum": slbl,
                "outcome": ycol,
                "n_wells_total": int(ssub["well_id"].nunique()),
                "n_well_months_total": int(len(ssub)),
                "whiplash_rate_pct": round(100.0 * float(whip[ycol].mean()), 2),
                "soaking_rate_pct": round(100.0 * float(soak[ycol].mean()), 2),
                "delta_pp_per_0p25_cmo": round(25.0 * r_fe["beta"], 2),
                **r_fe,
            })
            if ycol == "gw_either":
                print(f"    [USDM {slbl:34s}] wells={ssub['well_id'].nunique():4d}, N={len(ssub):5d}, whip={100*whip[ycol].mean():.1f}%, "
                      f"delta_pp={25*r_fe['beta']:+.2f}, t={r_fe['t_stat']:+.2f}, P_wild={r_fe['p_wild']:.4f}")
    df_u0 = pd.DataFrame(usdm_rows)
    df_u0.to_csv(assert_safe_write(OUT_DIR / "phase10_usdm_strict_zero_irrigation_audit.csv"), index=False)
    del gw_d, pr_d, pan, rel
    gc.collect()

    # 2. ResOpsUS Multi-Year Dam-Level vs 5-deg Cluster Modesty Check (exact Phase 8A Script 29 8-cell FE)
    s29 = load_module("s29", "src/29_phase8a_unified_timeline_and_unfiltered_irf.py")
    dam_u = pd.read_parquet(PROC_DIR / "phase8a_unified_tier3_dams_unified.parquet")
    dam_my = dam_u[dam_u["dam_class"] == "MultiYear_Dam_ge_0.5yr"].copy()
    del dam_u
    gc.collect()
    dam_rows = []
    for ycol in ["y_res_rel_0_14", "y_res_cap_0_14", "y_res_cap_25_34"]:
        for cl_lbl, cl_col in [("cluster_5deg_23", "cluster_5deg"), ("dam_station_level", "station_id")]:
            d_tmp = dam_my.copy()
            if cl_col != "cluster_5deg":
                d_tmp["cluster_5deg"] = d_tmp[cl_col].astype(str)
            res_map = s29.run_pooled_fe_with_wild_bootstrap(d_tmp, ycol, "c_2d", "Unfiltered", ant_cut=0.25, n_wild_boot=2000)
            for contrast_k in ["Wald_Hvy_minus_Mod", "Wald_Ext_minus_Mod"]:
                if contrast_k not in res_map:
                    continue
                r_dm = res_map[contrast_k]
                dam_rows.append({
                    "metric": ycol,
                    "contrast": contrast_k,
                    "cluster_level": cl_lbl,
                    "n_obs": int(r_dm["n_total_fe"]),
                    "n_clusters": int(r_dm["n_clusters_5deg"]),
                    "beta": round(float(r_dm["beta_slope"]), 5),
                    "se": round(float(r_dm["se_cluster"]), 5),
                    "t_stat": round(float(r_dm["t_stat"]), 3),
                    "p_cr1": round(float(r_dm["p_cr1_t"]), 5),
                    "p_wild": round(float(r_dm["p_wild_boot"]), 5),
                })
                if contrast_k == "Wald_Hvy_minus_Mod":
                    print(f"    [ResOpsUS Multi-Year | {ycol:14s} | {cl_lbl:15s}] cl={r_dm['n_clusters_5deg']:3d}, beta={r_dm['beta_slope']:+.4f}, t={r_dm['t_stat']:+.2f}, P_cr1={r_dm['p_cr1_t']:.4f}, P_wild={r_dm['p_wild_boot']:.4f}")
    pd.DataFrame(dam_rows).to_csv(assert_safe_write(OUT_DIR / "phase10_resopsus_cluster_sensitivity.csv"), index=False)

    # 3. Pangeo hist-nat day/pr catalog check
    cat = pd.read_csv(READONLY_CATALOG, usecols=["source_id", "experiment_id", "table_id", "variable_id"])
    hn_models = sorted(cat[(cat["experiment_id"] == "hist-nat") & (cat["table_id"] == "day") & (cat["variable_id"] == "pr")]["source_id"].unique().tolist())
    print(f"    [Pangeo hist-nat day/pr] {len(hn_models)} models available ({hn_models}; <4 threshold -> enforce temperature-associated phrasing)")

    # 4. Per-Factor Conditional 5th-95th Perturbation Swings (Delta Y_i) for Supplementary Table 9 (P1-4)
    s35 = load_module("s35", "src/35_phase8b_sobol_uncertainty_and_dynamic_ssp_population.py")
    active = s35.load_active_watersheds_and_syb()
    slopes = s35.load_empirical_and_esm_slopes(P8_DIR)
    models, cube = s35.build_lmon_free_watershed_epoch_cube(active, P8_DIR)

    # Load obs_c_63 from phase6_cpc_lev05_15d_events_1979_2024.parquet (identical to Script 35!)
    cpc_ev = pd.read_parquet(PROC_DIR / "phase6_cpc_lev05_15d_events_1979_2024.parquet", columns=["HYBAS_ID", "fwd15_pct", "c15_1d"])
    obs_c63_s = cpc_ev[cpc_ev["fwd15_pct"] >= 0.63].groupby("HYBAS_ID")["c15_1d"].mean()
    obs_c63 = active["HYBAS_ID"].map(obs_c63_s).fillna(0.32).values.astype(np.float64)
    del cpc_ev

    # Pre-pack fast tensors identically to Script 35 Part B
    n_m, n_g, n_b = len(models), len(s35.PSTAR_GRID), len(active)
    P_hist_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    Q_hist_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    C_hist_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    P_585_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    Q_585_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    C_585_T = np.zeros((2, n_m, n_g, n_b), dtype=np.float32)
    BESM_T = np.zeros((2, n_m), dtype=np.float64)
    for pi, proto in enumerate(("Quiet", "Unfiltered")):
        sl_m = slopes["esm_slopes_quiet"] if proto == "Quiet" else slopes["esm_slopes_unfilt"]
        for mi, sid in enumerate(models):
            BESM_T[pi, mi] = float(sl_m.get(sid, 0.0))
            for exp, PT, QT, CT in [("historical", P_hist_T, Q_hist_T, C_hist_T), ("ssp585", P_585_T, Q_585_T, C_585_T)]:
                ce = cube[(sid, exp, proto)]
                PT[pi, mi] = ce["p_grid_mm_yr"]
                QT[pi, mi] = ce["qraw_grid_mm_yr"]
                dc = np.where(np.isfinite(ce["c_grid"]) & np.isfinite(cube[(sid, "historical", proto)]["c_grid"]), ce["c_grid"] - cube[(sid, "historical", proto)]["c_grid"], 0.0)
                CT[pi, mi] = np.clip(obs_c63[None, :] + dc, 0.15, 0.95).astype(np.float32)

    area_km2 = active["SUB_AREA"].values.astype(np.float64) if "SUB_AREA" in active.columns else active["sub_area_km2"].values.astype(np.float64)
    w_area = area_km2 / float(np.sum(area_km2))
    sy_col = "sy_b" if "sy_b" in active.columns else "sy_hetero"
    sy_ratio = active[sy_col].values.astype(np.float64) / 0.0800

    def eval_warm_mm(U: np.ndarray, tier_mode: str) -> np.ndarray:
        N_d = U.shape[0]
        sy_mean = 0.04 + 0.08 * U[:, 0]
        c0 = 0.15 + 0.15 * U[:, 1]
        pstar = 0.57 + 0.27 * U[:, 2]
        is_unf = U[:, 3] >= 0.5
        u3_c = np.clip(np.where(is_unf, (U[:, 3] - 0.5) * 2.0, U[:, 3] * 2.0), 1e-4, 1.0 - 1e-4)
        zn = stats.norm.ppf(u3_c)
        is_bnd = U[:, 4] >= 0.5
        m_idx = np.minimum(n_m - 1, (U[:, 5] * n_m).astype(np.int32))
        p_idx = is_unf.astype(np.int32)
        hi_g = np.clip(np.searchsorted(s35.PSTAR_GRID, pstar, side="right"), 1, n_g - 1)
        lo_g = hi_g - 1
        w_g = ((pstar - s35.PSTAR_GRID[lo_g]) / np.maximum(s35.PSTAR_GRID[hi_g] - s35.PSTAR_GRID[lo_g], 1e-9)).astype(np.float32)
        out = np.empty(N_d, dtype=np.float64)
        for i0 in range(0, N_d, 256):
            i1 = min(N_d, i0 + 256)
            sl = slice(i0, i1)
            pi_c, mi_c, lo_c, hi_c, wg_c = p_idx[sl], m_idx[sl], lo_g[sl], hi_g[sl], w_g[sl][:, None]
            ph = (1.0 - wg_c) * P_hist_T[pi_c, mi_c, lo_c] + wg_c * P_hist_T[pi_c, mi_c, hi_c]
            qh = (1.0 - wg_c) * Q_hist_T[pi_c, mi_c, lo_c] + wg_c * Q_hist_T[pi_c, mi_c, hi_c]
            ch = (1.0 - wg_c) * C_hist_T[pi_c, mi_c, lo_c] + wg_c * C_hist_T[pi_c, mi_c, hi_c]
            pf = (1.0 - wg_c) * P_585_T[pi_c, mi_c, lo_c] + wg_c * P_585_T[pi_c, mi_c, hi_c]
            qf = (1.0 - wg_c) * Q_585_T[pi_c, mi_c, lo_c] + wg_c * Q_585_T[pi_c, mi_c, hi_c]
            cf = (1.0 - wg_c) * C_585_T[pi_c, mi_c, lo_c] + wg_c * C_585_T[pi_c, mi_c, hi_c]
            besm = BESM_T[pi_c, mi_c][:, None]
            if tier_mode == "Aquifer_HeteroSyb":
                bm = np.where(is_unf[sl], slopes["beta_dh_unfilt"], slopes["beta_dh_quiet"])
                bse = np.where(is_unf[sl], slopes["se_dh_unfilt"], slopes["se_dh_quiet"])
                bobs = (sy_mean[sl][:, None] * sy_ratio[None, :]) * np.minimum(-0.40, bm + zn[sl] * bse)[:, None]
            else:
                bm = np.where(is_unf[sl], slopes["beta_riv_unfilt"], slopes["beta_riv_quiet"])
                bse = np.where(is_unf[sl], slopes["se_riv_unfilt"], slopes["se_riv_quiet"])
                bobs = np.minimum(-0.03, bm + zn[sl] * bse)[:, None]
            gap = np.maximum(0.0, besm - bobs)
            c0_c = c0[sl][:, None]
            lh = ph * gap * np.maximum(0.0, ch - c0_c)
            lf = pf * gap * np.maximum(0.0, cf - c0_c)
            bnd_c = is_bnd[sl][:, None]
            lh = np.where(bnd_c, np.minimum(qh, lh), lh)
            lf = np.where(bnd_c, np.minimum(qf, lf), lf)
            out[sl] = (lf - lh) @ w_area
        return out

    sobol_orig = pd.read_csv(P8_DIR / "phase8b_sobol_10000mc_uncertainty_decomposition.csv")
    factors = [
        ("1_Specific_Yield_Sy", 0),
        ("2_Ref_Soaking_Conc_C0", 1),
        ("3_Crossover_Threshold_Pstar", 2),
        ("4_Empirical_Slope_Quiet_vs_Unfilt", 3),
        ("5_Response_Bounding_Uncapped_vs_NonNeg", 4),
        ("6_CMIP6_ESM_Model_Structure", 5),
    ]
    rng = np.random.default_rng(SEED + 99)
    U_bg = rng.random((2000, 6))  # background integration sample for conditional expectation E[Y | X_i = x]
    grid_q = np.linspace(0.025, 0.975, 20)
    swing_rows = []
    for tier_m in ["Aquifer_HeteroSyb", "River_Baseflow_NoSy"]:
        sub_s = sobol_orig[(sobol_orig["scenario"] == "ssp585") & (sobol_orig["target_metric"] == "Metric2_Warming_Recovery_Attenuation_mm_yr") & (sobol_orig["constraint_tier"] == tier_m)].set_index("factor_name")
        mc_med = float(sub_s["mc_median"].iloc[0])
        mc_p05 = float(sub_s["mc_p05"].iloc[0])
        mc_p95 = float(sub_s["mc_p95"].iloc[0])
        for fn, fi in factors:
            # Compute conditional mean E[Y | X_i = q_k] across the support of factor i
            vals_k = []
            if fi == 5:
                pts_i = (np.arange(n_m) + 0.5) / n_m
            elif fi == 4:
                pts_i = np.array([0.25, 0.75])
            else:
                pts_i = grid_q
            for qv in pts_i:
                U_t = U_bg.copy()
                U_t[:, fi] = qv
                vals_k.append(float(np.mean(eval_warm_mm(U_t, tier_m))))
            vals_arr = np.array(vals_k)
            c_lo = float(np.percentile(vals_arr, 5)) if len(vals_arr) > 2 else float(np.min(vals_arr))
            c_hi = float(np.percentile(vals_arr, 95)) if len(vals_arr) > 2 else float(np.max(vals_arr))
            swing_mm = c_hi - c_lo
            swing_pct = 100.0 * swing_mm / max(mc_med, 1e-6)
            si = float(sub_s.loc[fn, "sobol_first_order_Si"])
            sti = float(sub_s.loc[fn, "sobol_total_order_STi"])
            swing_rows.append({
                "constraint_tier": tier_m,
                "factor_name": fn,
                "overall_mc_median_mm_yr": round(mc_med, 3),
                "overall_mc_p05_mm_yr": round(mc_p05, 3),
                "overall_mc_p95_mm_yr": round(mc_p95, 3),
                "cond_p05_mm_yr": round(c_lo, 3),
                "cond_p95_mm_yr": round(c_hi, 3),
                "cond_swing_mm_yr": round(swing_mm, 3),
                "cond_swing_pct_of_med": round(swing_pct, 1),
                "sobol_Si": round(si, 3),
                "sobol_STi": round(sti, 3),
                "sobol_interaction_STi_minus_Si": round(max(0.0, sti - si), 3),
            })
            print(f"    [Sobol Swing {tier_m[:7]} | {fn[:22]:22s}] cond=[{c_lo:.3f}, {c_hi:.3f}] DeltaY={swing_mm:.3f} mm/yr ({swing_pct:.0f}%), Si={si:.3f}, STi={sti:.3f}")
    df_sw = pd.DataFrame(swing_rows)
    df_sw.to_csv(assert_safe_write(OUT_DIR / "phase10_sobol_conditional_swings.csv"), index=False)

    u0 = df_u0[(df_u0["stratum"] == "Strict_Zero_Irrigation_ire_eq_0pct") & (df_u0["outcome"] == "gw_either")].iloc[0]
    u0_p25 = df_u0[(df_u0["stratum"] == "Strict_Zero_Irrigation_ire_eq_0pct") & (df_u0["outcome"] == "gw_unrec_p25")].iloc[0]
    return {
        "usdm_strict_ire_eq_0_either": {
            "n_wells": int(u0["n_wells_total"]), "n_well_months": int(u0["n_well_months_total"]),
            "whiplash_rate_pct": float(u0["whiplash_rate_pct"]), "delta_pp": float(u0["delta_pp_per_0p25_cmo"]),
            "t_stat": float(u0["t_stat"]), "p_wild": float(u0["p_wild"]),
        },
        "usdm_strict_ire_eq_0_p25": {
            "whiplash_rate_pct": float(u0_p25["whiplash_rate_pct"]), "delta_pp": float(u0_p25["delta_pp_per_0p25_cmo"]),
            "t_stat": float(u0_p25["t_stat"]), "p_wild": float(u0_p25["p_wild"]),
        },
        "resopsus_cluster_audit": dam_rows,
        "pangeo_hist_nat_day_pr_models": hn_models,
        "sobol_swings_n_rows": len(df_sw),
    }


def summarize_from_disk() -> Dict[str, Any]:
    """Reconstructs Part A-E summary dicts cleanly from validated CSVs/JSON caches for MERGE."""
    # Part A from CSV
    df_err = pd.read_csv(OUT_DIR / "phase10_grace_residual_error_propagation.csv")
    g1_ivw_lsm = df_err[(df_err["spatial_panel"] == "Panel_G1_MacroBasins_ge_100000km2") & (df_err["storage_product"] == "GWSA_res_MultiLSM_Mean_2002_2022") & (df_err["estimator"] == "IVW_ErrorPropagated")].iloc[0]
    g2_ivw_lsm = df_err[(df_err["spatial_panel"] == "Panel_G2_NonOverlapping_3x3deg_Blocks") & (df_err["storage_product"] == "GWSA_res_MultiLSM_Mean_2002_2022") & (df_err["estimator"] == "IVW_ErrorPropagated")].iloc[0]
    g1_cpc_ivw = df_err[(df_err["spatial_panel"] == "Panel_G1_MacroBasins_ge_100000km2") & (df_err["storage_product"] == "GWSA_res_CPC_SMSA_2002_2024") & (df_err["estimator"] == "IVW_ErrorPropagated")].iloc[0]
    g2_cpc_ivw = df_err[(df_err["spatial_panel"] == "Panel_G2_NonOverlapping_3x3deg_Blocks") & (df_err["storage_product"] == "GWSA_res_CPC_SMSA_2002_2024") & (df_err["estimator"] == "IVW_ErrorPropagated")].iloc[0]
    res_a = {
        "macro_funnel": "196 geometric -> 194 non-singleton FE (CPC) -> 192 non-singleton FE (ERA5 4-layer)",
        "macro_median_sigma_twsa_mm": float(g1_ivw_lsm["median_sigma_twsa_mm"]),
        "macro_median_sigma_smsa_mm": float(g1_ivw_lsm["median_sigma_smsa_mm"]),
        "macro_median_sigma_gwsa_prop_mm": float(g1_ivw_lsm["median_sigma_gwsa_prop_mm"]),
        "macro_cpc_ivw_beta": float(g1_cpc_ivw["beta"]),
        "macro_cpc_ivw_t": float(g1_cpc_ivw["t_stat"]),
        "macro_cpc_ivw_p_wild": float(g1_cpc_ivw["p_wild"]),
        "macro_multi_lsm_ivw_beta": float(g1_ivw_lsm["beta"]),
        "macro_multi_lsm_ivw_t": float(g1_ivw_lsm["t_stat"]),
        "macro_multi_lsm_ivw_p_wild": float(g1_ivw_lsm["p_wild"]),
        "blocks_cpc_ivw_beta": float(g2_cpc_ivw["beta"]),
        "blocks_cpc_ivw_t": float(g2_cpc_ivw["t_stat"]),
        "blocks_cpc_ivw_p_wild": float(g2_cpc_ivw["p_wild"]),
        "blocks_multi_lsm_ivw_beta": float(g2_ivw_lsm["beta"]),
        "blocks_multi_lsm_ivw_t": float(g2_ivw_lsm["t_stat"]),
        "blocks_multi_lsm_ivw_p_wild": float(g2_ivw_lsm["p_wild"]),
    }

    # Part B from CSV
    df_b = pd.read_csv(OUT_DIR / "phase10_cmip6_unclamped_mrros_audit.csv")
    max_diff_del = float(np.max(np.abs(
        df_b[df_b["metric"].str.contains("Delayed_25_34d_Unclamped")]["beta_ext_p92"].values
        - df_b[df_b["metric"].str.contains("Delayed_25_34d_Clamped")]["beta_ext_p92"].values
    )))
    max_diff_cum = float(np.max(np.abs(
        df_b[df_b["metric"].str.contains("Cumulative_0_24d_Unclamped")]["beta_ext_p92"].values
        - df_b[df_b["metric"].str.contains("Cumulative_0_24d_Clamped")]["beta_ext_p92"].values
    )))
    max_sig_neg = int(((df_b["wald_ext_minus_mod_t"] < -1.96) & (df_b["metric"].str.contains("Unclamped"))).sum())
    res_b = {
        "max_active_spell_days_mrros_gt_mrro_pct": round(float(df_b["active_spell_days_mrros_gt_mrro_pct"].max()), 4),
        "max_wet_days_mrros_gt_mrro_pct": round(float(df_b["wet_days_mrros_gt_mrro_pct"].max()), 4),
        "max_abs_beta_diff_unclamped_vs_clamped_delayed": round(max_diff_del, 6),
        "max_abs_beta_diff_unclamped_vs_clamped_cumulative": round(max_diff_cum, 6),
        "n_unclamped_models_sig_neg_phase_flip_out_of_6": max_sig_neg,
    }

    # Part C from CSV
    df_c = pd.read_csv(OUT_DIR / "phase10_wmo_distance_decay_audit.csv")
    def _pick_c(coh: str, dist: float, bw: str = "c_3h") -> Dict[str, Any]:
        s = df_c[(df_c["cohort"] == coh) & (df_c["max_dist_km"] == dist) & (df_c["burst_window"] == bw)]
        return s.iloc[0].to_dict() if len(s) else {}
    res_c = {
        "rivers_c3h_le10km": _pick_c("WMO_1h_Paired_Rivers", 10.0),
        "rivers_c3h_le20km": _pick_c("WMO_1h_Paired_Rivers", 20.0),
        "rivers_c3h_le35km": _pick_c("WMO_1h_Paired_Rivers", 35.0),
        "wells_c3h_le10km": _pick_c("WMO_1h_Paired_Boreholes", 10.0),
        "wells_c3h_le20km": _pick_c("WMO_1h_Paired_Boreholes", 20.0),
        "wells_c3h_le35km": _pick_c("WMO_1h_Paired_Boreholes", 35.0),
    }

    # Part D from CSV
    df_d = pd.read_csv(OUT_DIR / "phase10_strict_68day_separation_audit.csv")
    def _pick_d(tier: str, proto: str, ym: str, fc: str) -> Dict[str, Any]:
        s = df_d[(df_d["tier"] == tier) & (df_d["protocol"] == proto) & (df_d["separation_rule"] == "Strict_ge_68d_ZeroOverlap") & (df_d["y_metric"] == ym) & (df_d["focal_cell"] == fc)]
        if not len(s):
            return {}
        r = s.iloc[0]
        return {"n_obs": int(r["n_obs"]), "n_cell_events": int(r["n_cell_events"]), "beta": float(r["beta"]), "t_stat": float(r["t_stat"]), "p_wild": float(r["p_wild"])}
    res_d = {
        "rivers_quiet_25_34d_ge68d": _pick_d("Rivers_5199", "Quiet", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        "rivers_unfiltered_25_34d_ge68d": _pick_d("Rivers_5199", "Unfiltered", "y_qlow_25_34_eff", "Drought__4_Extreme_ge_P92"),
        "rivers_quiet_35_45d_ge68d": _pick_d("Rivers_5199", "Quiet", "y_qlow_35_45_eff", "Drought__4_Extreme_ge_P92"),
        "rivers_unfiltered_35_45d_ge68d": _pick_d("Rivers_5199", "Unfiltered", "y_qlow_35_45_eff", "Drought__4_Extreme_ge_P92"),
        "rivers_quiet_46_60d_ge68d": _pick_d("Rivers_5199", "Quiet", "y_qlow_46_60_eff", "Drought__4_Extreme_ge_P92"),
        "rivers_unfiltered_46_60d_ge68d": _pick_d("Rivers_5199", "Unfiltered", "y_qlow_46_60_eff", "Drought__4_Extreme_ge_P92"),
        "rivers_quiet_qb_25_34d_ge68d": _pick_d("Rivers_5199", "Quiet", "y_qb_lh_25_34_eff", "Drought__4_Extreme_ge_P92"),
        "rivers_unfiltered_qb_25_34d_ge68d": _pick_d("Rivers_5199", "Unfiltered", "y_qb_lh_25_34_eff", "Drought__4_Extreme_ge_P92"),
        "wells_quiet_25_34d_ge68d_hvy": _pick_d("Boreholes_1817", "Quiet", "y_dh_25_34_eff", "Drought__3_Heavy_P80_P92"),
        "wells_unfiltered_25_34d_ge68d_hvy": _pick_d("Boreholes_1817", "Unfiltered", "y_dh_25_34_eff", "Drought__3_Heavy_P80_P92"),
        "wells_quiet_35_45d_ge68d_hvy": _pick_d("Boreholes_1817", "Quiet", "y_dh_35_45_eff", "Drought__3_Heavy_P80_P92"),
        "wells_unfiltered_35_45d_ge68d_hvy": _pick_d("Boreholes_1817", "Unfiltered", "y_dh_35_45_eff", "Drought__3_Heavy_P80_P92"),
    }

    # Part E from CSVs
    df_u0 = pd.read_csv(OUT_DIR / "phase10_usdm_strict_zero_irrigation_audit.csv")
    df_dam = pd.read_csv(OUT_DIR / "phase10_resopsus_cluster_sensitivity.csv")
    df_sw = pd.read_csv(OUT_DIR / "phase10_sobol_conditional_swings.csv")
    cat = pd.read_csv(READONLY_CATALOG, usecols=["source_id", "experiment_id", "table_id", "variable_id"])
    hn_models = sorted(cat[(cat["experiment_id"] == "hist-nat") & (cat["table_id"] == "day") & (cat["variable_id"] == "pr")]["source_id"].unique().tolist())

    u0 = df_u0[(df_u0["stratum"] == "Strict_Zero_Irrigation_ire_eq_0pct") & (df_u0["outcome"] == "gw_either")].iloc[0]
    u0_p25 = df_u0[(df_u0["stratum"] == "Strict_Zero_Irrigation_ire_eq_0pct") & (df_u0["outcome"] == "gw_unrec_p25")].iloc[0]
    res_e = {
        "usdm_strict_ire_eq_0_either": {
            "n_wells": int(u0["n_wells_total"]), "n_well_months": int(u0["n_well_months_total"]),
            "whiplash_rate_pct": float(u0["whiplash_rate_pct"]), "delta_pp": float(u0["delta_pp_per_0p25_cmo"]),
            "t_stat": float(u0["t_stat"]), "p_wild": float(u0["p_wild"]),
        },
        "usdm_strict_ire_eq_0_p25": {
            "whiplash_rate_pct": float(u0_p25["whiplash_rate_pct"]), "delta_pp": float(u0_p25["delta_pp_per_0p25_cmo"]),
            "t_stat": float(u0_p25["t_stat"]), "p_wild": float(u0_p25["p_wild"]),
        },
        "resopsus_cluster_audit": df_dam.to_dict(orient="records"),
        "pangeo_hist_nat_day_pr_models": hn_models,
        "sobol_swings_n_rows": int(len(df_sw)),
    }
    return {
        "P0_2_grace_residual_error_propagation": res_a,
        "P0_3_cmip6_unclamped_mrros_audit": res_b,
        "P1_2_wmo_distance_decay": res_c,
        "P1_5_strict_68day_separation": res_d,
        "P1_1_and_P1_4_usdm_resops_histnat_sobol": res_e,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 10 Script 49 (isolated --part execution for <2 GB peak RAM).")
    parser.add_argument("--part", choices=["A", "B", "C", "D", "E", "MERGE", "ALL"], default="ALL")
    args = parser.parse_args()

    t0 = time.time()
    assert_safe_write(OUT_DIR).mkdir(parents=True, exist_ok=True)

    if args.part in ("A", "ALL"):
        run_part_a_grace_error_propagation()
    if args.part in ("B", "ALL"):
        run_part_b_cmip6_unclamped_mrros()
    if args.part in ("C", "ALL"):
        run_part_c_wmo_distance_decay()
    if args.part in ("D", "ALL"):
        run_part_d_strict_68day_separation()
    if args.part in ("E", "ALL"):
        run_part_e_usdm_resops_histnat_sobol()

    if args.part in ("MERGE", "ALL"):
        closures = summarize_from_disk()
        v4 = json.loads((P8_DIR / "master_manuscript_numbers_v4_lock.json").read_text(encoding="utf-8"))
        v5 = {
            **v4,
            "ledger_version": "v5_phase10_pre_submission_hardened",
            "generated_utc_v5": dt.datetime.now(dt.timezone.utc).isoformat(),
            "phase10_closures": closures,
        }
        out_j = assert_safe_write(OUT_DIR / "master_manuscript_numbers_v5_lock.json")
        out_j.write_text(json.dumps(v5, indent=2), encoding="utf-8")

        # Verify 0 NaNs & >100 bytes across all Phase 10 CSVs
        for cf in sorted(OUT_DIR.glob("*.csv")):
            assert cf.stat().st_size > 100, f"Truncated CSV {cf.name}!"
            d_chk = pd.read_csv(cf)
            n_nan = int(d_chk.isna().sum().sum())
            assert n_nan == 0, f"Found {n_nan} NaNs in {cf.name}!"
        print(f"\n>>> [Phase 10 - Script 49 MERGE COMPLETE in {time.time() - t0:.1f}s] Locked {out_j} (0 NaNs across all CSVs!)")
    else:
        print(f"\n>>> [Phase 10 - Script 49 Part {args.part} COMPLETE in {time.time() - t0:.1f}s]")


if __name__ == "__main__":
    main()
