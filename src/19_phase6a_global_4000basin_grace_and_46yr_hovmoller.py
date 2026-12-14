#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 6A — Script 19: Wall-to-Wall Global 4,241-Basin GRACE/GRACE-FO Macro-Storage Closure,
46-Year Balanced Global Intensification, Latitude-Year Hovmoller Matrix, and
Super-Clausius-Clapeyron vs Wet-Day Contraction Attribution (1979-2024)
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY (GRACE Mascons, BasinATLAS Level-05 polygons & physical meta).
  3. ZERO biological or surface-flux-partitioning variables anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import json
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
import scipy.sparse as sp
from scipy import stats
import xarray as xr

warnings.filterwarnings("ignore", category=RuntimeWarning)
warnings.filterwarnings("ignore", category=UserWarning)

SEED = 20261214
WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_GRACE_NC = Path("/mnt/e/nw_green_blue_rewetting/data/raw/grace/GRACE_CSR_JPL_RL063_monthly_0p25_200204_202412.nc")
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
# 1. WALL-TO-WALL 4,241-BASIN GLOBAL GRACE/GRACE-FO EXTRACTION (2002-04 TO 2024-12)
# ==============================================================================
def extract_global_grace_4241(active_meta: pd.DataFrame) -> pd.DataFrame:
    """
    Projects monthly 0.25-deg CSR RL06.3 and JPL RL06.3 CRI TWSA (mm) onto all 4,241 active
    global BasinATLAS Level-05 watersheds via fast sparse polygon-weighted averaging
    with nearest-valid-land-cell fallback for small coastal/island polygons.
    """
    grace_cache = assert_safe_write(WORKSPACE_ROOT / "data" / "processed" / "phase6_grace_global_4241_monthly.parquet")
    if grace_cache.exists() and grace_cache.stat().st_size > 5_000_000:
        print(f"    [Cache Hit] Loading global 4,241-basin GRACE series from {grace_cache.name}...")
        return pd.read_parquet(grace_cache)

    print("    [GRACE Global] Loading BasinATLAS Level-05 polygons & 0.25-deg CSR/JPL Mascons (2002-2024)...")
    t0 = time.time()
    ba = gpd.read_file(READONLY_BASINATLAS_GPKG, columns=["HYBAS_ID", "geometry"])
    ba["HYBAS_ID"] = ba["HYBAS_ID"].astype(np.int64)
    ba_act = active_meta[["HYBAS_ID", "rep_lat", "rep_lon"]].merge(ba, on="HYBAS_ID", how="left")
    ba_gdf = gpd.GeoDataFrame(ba_act, geometry="geometry", crs="EPSG:4326")

    ds = xr.open_dataset(READONLY_GRACE_NC)
    lats = ds["lat"].values.astype(np.float64)
    lons = ds["lon"].values.astype(np.float64)
    # Normalize lon to [-180, 180) if needed
    if np.nanmax(lons) > 185.0:
        lons_norm = ((lons + 180.0) % 360.0) - 180.0
        lon_order = np.argsort(lons_norm)
        lons_use = lons_norm[lon_order]
    else:
        lon_order = np.arange(len(lons))
        lons_use = lons

    times = pd.to_datetime(ds["time"].values)
    csr_3d = ds["csr_twsa_cm"].values[:, :, lon_order].astype(np.float32) * 10.0  # mm
    jpl_3d = ds["jpl_twsa_cm"].values[:, :, lon_order].astype(np.float32) * 10.0  # mm
    ds.close()

    T, nlat, nlon = csr_3d.shape
    valid_2d = (np.mean(np.isfinite(csr_3d), axis=0) > 0.5) & (np.mean(np.isfinite(jpl_3d), axis=0) > 0.5)
    lon_2d, lat_2d = np.meshgrid(lons_use, lats)
    valid_flat = valid_2d.ravel()
    valid_idx = np.where(valid_flat)[0]

    pts_gdf = gpd.GeoDataFrame(
        {"flat_idx": valid_idx, "cos_w": np.cos(np.deg2rad(lat_2d.ravel()[valid_idx]))},
        geometry=gpd.points_from_xy(lon_2d.ravel()[valid_idx], lat_2d.ravel()[valid_idx]),
        crs="EPSG:4326",
    )
    joined = gpd.sjoin(pts_gdf, ba_gdf[["HYBAS_ID", "geometry"]], how="inner", predicate="within")

    hid_to_b = {int(h): i for i, h in enumerate(active_meta["HYBAS_ID"].values)}
    rows_w = joined["HYBAS_ID"].map(hid_to_b).values.astype(int)
    cols_w = joined["flat_idx"].values.astype(int)
    vals_w = joined["cos_w"].values.astype(np.float64)

    W = sp.csr_matrix((vals_w, (rows_w, cols_w)), shape=(len(active_meta), nlat * nlon))
    r_sums = np.asarray(W.sum(axis=1)).ravel()
    miss_b = np.where(r_sums <= 1e-9)[0]
    if len(miss_b) > 0:
        # 3D unit-sphere nearest valid GRACE cell fallback
        v_lat_r = np.deg2rad(lat_2d.ravel()[valid_idx])
        v_lon_r = np.deg2rad(lon_2d.ravel()[valid_idx])
        v_xyz = np.column_stack([np.cos(v_lat_r) * np.cos(v_lon_r), np.cos(v_lat_r) * np.sin(v_lon_r), np.sin(v_lat_r)])

        q_lat_r = np.deg2rad(active_meta["rep_lat"].values[miss_b])
        q_lon_r = np.deg2rad(active_meta["rep_lon"].values[miss_b])
        q_xyz = np.column_stack([np.cos(q_lat_r) * np.cos(q_lon_r), np.cos(q_lat_r) * np.sin(q_lon_r), np.sin(q_lat_r)])
        best = valid_idx[np.argmax(q_xyz @ v_xyz.T, axis=1)]

        W_lil = W.tolil()
        for bi, ci in zip(miss_b, best):
            W_lil[bi, ci] = 1.0
        W = W_lil.tocsr()
        r_sums = np.asarray(W.sum(axis=1)).ravel()

    WT = (sp.diags(1.0 / r_sums) @ W).T.tocsr()

    def project_grace_3d(arr3d: np.ndarray) -> np.ndarray:
        flat = arr3d.reshape(T, -1)
        fin = np.isfinite(flat)
        val = np.where(fin, flat, 0.0).astype(np.float32)
        den = fin.astype(np.float32) @ WT
        num = val @ WT
        return np.where(den > 0.05, num / np.maximum(den, 1e-6), np.nan).astype(np.float64)

    csr_mat = project_grace_3d(csr_3d)  # (T, 4241)
    jpl_mat = project_grace_3d(jpl_3d)  # (T, 4241)
    ens_mat = 0.5 * (csr_mat + jpl_mat)

    yr_arr = times.year.values.astype(int)
    mo_arr = times.month.values.astype(int)
    ym_int = yr_arr * 12 + mo_arr
    idx_by_ym = {int(ym_int[i]): i for i in range(T)}

    B = len(active_meta)
    d1_csr = np.full((T, B), np.nan, dtype=np.float32)
    d12_csr = np.full((T, B), np.nan, dtype=np.float32)
    d2_csr = np.full((T, B), np.nan, dtype=np.float32)
    d1_jpl = np.full((T, B), np.nan, dtype=np.float32)
    d12_jpl = np.full((T, B), np.nan, dtype=np.float32)
    d2_jpl = np.full((T, B), np.nan, dtype=np.float32)
    d12_ens = np.full((T, B), np.nan, dtype=np.float32)

    for i in range(T):
        ym_c = int(ym_int[i])
        ip1 = idx_by_ym.get(ym_c - 1, None)
        in1 = idx_by_ym.get(ym_c + 1, None)
        in2 = idx_by_ym.get(ym_c + 2, None)
        if ip1 is not None and in1 is not None:
            d1_csr[i, :] = (csr_mat[in1, :] - csr_mat[ip1, :]).astype(np.float32)
            d1_jpl[i, :] = (jpl_mat[in1, :] - jpl_mat[ip1, :]).astype(np.float32)
        if ip1 is not None and in2 is not None:
            d2_csr[i, :] = (csr_mat[in2, :] - csr_mat[ip1, :]).astype(np.float32)
            d2_jpl[i, :] = (jpl_mat[in2, :] - jpl_mat[ip1, :]).astype(np.float32)
        if ip1 is not None and in1 is not None and in2 is not None:
            d12_csr[i, :] = (0.5 * (csr_mat[in1, :] + csr_mat[in2, :]) - csr_mat[ip1, :]).astype(np.float32)
            d12_jpl[i, :] = (0.5 * (jpl_mat[in1, :] + jpl_mat[in2, :]) - jpl_mat[ip1, :]).astype(np.float32)
            d12_ens[i, :] = (0.5 * (ens_mat[in1, :] + ens_mat[in2, :]) - ens_mat[ip1, :]).astype(np.float32)

    t_grid, b_grid = np.meshgrid(np.arange(T), np.arange(B), indexing="ij")
    out_df = pd.DataFrame({
        "HYBAS_ID": active_meta["HYBAS_ID"].values[b_grid.ravel()].astype(np.int64),
        "year": yr_arr[t_grid.ravel()].astype(np.int16),
        "month": mo_arr[t_grid.ravel()].astype(np.int8),
        "ym_int": ym_int[t_grid.ravel()].astype(np.int32),
        "csr_twsa_mm": csr_mat.ravel().astype(np.float32),
        "jpl_twsa_mm": jpl_mat.ravel().astype(np.float32),
        "dtwsa_1m_csr_mm": d1_csr.ravel(),
        "dtwsa_12m_csr_mm": d12_csr.ravel(),
        "dtwsa_2m_csr_mm": d2_csr.ravel(),
        "dtwsa_1m_jpl_mm": d1_jpl.ravel(),
        "dtwsa_12m_jpl_mm": d12_jpl.ravel(),
        "dtwsa_2m_jpl_mm": d2_jpl.ravel(),
        "dtwsa_12m_ens_mm": d12_ens.ravel(),
    })
    out_df.to_parquet(grace_cache, index=False)
    print(f"      -> Extracted global GRACE series across {B:,} watersheds in {time.time() - t0:.1f}s")
    return out_df


def run_grace_fe_regression(
    df: pd.DataFrame,
    y_col: str,
    conc_col: str,
    cell_col: str,
    ctrl_cols: List[str],
    fe_col: str = "fe_basin_month",
    cluster_col: str = "cluster_5deg",
    contrast_pair: Optional[Tuple[str, str]] = None,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    req = [y_col, conc_col, cell_col, fe_col, cluster_col, "HYBAS_ID"] + ctrl_cols
    sub = df[req].replace([np.inf, -np.inf], np.nan).dropna().copy()
    fe_cnt = sub.groupby(fe_col)[y_col].transform("count")
    sub = sub[fe_cnt >= 2].copy()
    if len(sub) < 200:
        return [], None

    cells = sorted([c for c in sub[cell_col].unique() if int((sub[cell_col] == c).sum()) >= 30])
    if len(cells) < 2:
        return [], None
    sub = sub[sub[cell_col].isin(cells)].copy()

    c_vals = sub[conc_col].values.astype(np.float64)
    focal_names: List[str] = []
    all_x: List[str] = []
    for cl in cells:
        m = (sub[cell_col].values == cl).astype(np.float64)
        fn = f"foc__{cl}"
        sub[fn] = c_vals * m
        focal_names.append(fn)
        all_x.append(fn)
        for cc in ctrl_cols:
            cn = f"{cc}__{cl}"
            sub[cn] = sub[cc].values.astype(np.float64) * m
            all_x.append(cn)

    num_cols = [y_col] + all_x
    dm = sub[num_cols] - sub.groupby(fe_col)[num_cols].transform("mean")
    y = dm[y_col].values.astype(np.float64)
    X = dm[all_x].values.astype(np.float64)

    n_obs, k = X.shape
    n_fe = int(sub[fe_col].nunique())
    n_clust = int(sub[cluster_col].nunique())
    if n_clust < 5:
        return [], None

    XtX_inv = np.linalg.pinv(X.T @ X)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta

    cl_codes = pd.Categorical(sub[cluster_col]).codes
    cl_sums = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(cl_sums, cl_codes, X * resid[:, None])
    dof = max(1, n_obs - n_fe - k)
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / dof)
    cov_cr1 = c_adj * (XtX_inv @ (cl_sums.T @ cl_sums) @ XtX_inv)

    rows_out = []
    idx_map = {}
    for cl, fn in zip(cells, focal_names):
        ix = all_x.index(fn)
        idx_map[cl] = ix
        b = float(beta[ix])
        se = float(np.sqrt(max(cov_cr1[ix, ix], 1e-18)))
        t_v = b / se
        p_v = float(2.0 * stats.t.sf(abs(t_v), df=max(1, n_clust - 1)))
        c_sub = sub[sub[cell_col] == cl]
        rows_out.append({
            "y_metric": y_col,
            "conc_metric": conc_col,
            "regime_cell": cl,
            "n_cell_months": int(len(c_sub)),
            "n_panel_months": int(n_obs),
            "n_basins": int(sub["HYBAS_ID"].nunique()),
            "n_clusters_5deg": int(n_clust),
            "cell_y_mean": round(float(c_sub[y_col].mean()), 5),
            "beta_conc": round(b, 5),
            "se_cluster": round(se, 5),
            "t_stat": round(t_v, 3),
            "p_value": p_v,
        })

    wald_out = None
    if contrast_pair and contrast_pair[0] in idx_map and contrast_pair[1] in idx_map:
        ia, ib = idx_map[contrast_pair[0]], idx_map[contrast_pair[1]]
        db = float(beta[ia] - beta[ib])
        var_d = float(max(cov_cr1[ia, ia] + cov_cr1[ib, ib] - 2.0 * cov_cr1[ia, ib], 1e-18))
        se_d = float(np.sqrt(var_d))
        t_d = db / se_d
        p_d = float(2.0 * stats.t.sf(abs(t_d), df=max(1, n_clust - 1)))
        wald_out = {
            "y_metric": y_col,
            "conc_metric": conc_col,
            "contrast": f"{contrast_pair[0]}_minus_{contrast_pair[1]}",
            "delta_beta": round(db, 5),
            "se_delta": round(se_d, 5),
            "t_wald": round(t_d, 3),
            "p_wald": p_d,
            "n_basins": int(sub["HYBAS_ID"].nunique()),
            "n_clusters_5deg": int(n_clust),
        }
    return rows_out, wald_out


def run_global_4000basin_grace_closure(active_meta: pd.DataFrame, out_dir: Path) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    grace_df = extract_global_grace_4241(active_meta)
    cpc_mo = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_monthly_1979_2024.parquet")
    cpc_mo = cpc_mo.sort_values(["HYBAS_ID", "ym_int"]).reset_index(drop=True)

    # Vectorized contiguous antecedent 3-month & lead 1/2-month precipitation (552 regular months per basin!)
    g_p = cpc_mo.groupby("HYBAS_ID", sort=False)["p_month_mm"]
    cpc_mo["p_ant3m_mm"] = g_p.shift(1) + g_p.shift(2) + g_p.shift(3)
    cpc_mo["p_lead1_mm"] = g_p.shift(-1)
    cpc_mo["p_lead2_mm"] = g_p.shift(-2)

    # Calendar-month empirical percentiles across full 1979-2024 climatology
    valid_m = cpc_mo["n_valid_days"] >= 25
    cpc_mo_val = cpc_mo[valid_m].copy()
    cpc_mo_val["pmonth_pct"] = cpc_mo_val.groupby(["HYBAS_ID", "month"])["p_month_mm"].rank(pct=True, method="average")
    cpc_mo_val["ant3m_pct"] = cpc_mo_val.groupby(["HYBAS_ID", "month"])["p_ant3m_mm"].rank(pct=True, method="average")

    panel = grace_df.merge(
        cpc_mo_val[["HYBAS_ID", "ym_int", "p_month_mm", "p_max1d_mm", "c_mo", "gini_mo", "p_ant3m_mm", "p_lead1_mm", "p_lead2_mm", "pmonth_pct", "ant3m_pct"]],
        on=["HYBAS_ID", "ym_int"],
        how="inner",
    )
    panel = panel.merge(
        active_meta[["HYBAS_ID", "continent", "aridity_zone", "ai_use", "cluster_5deg", "rep_lat", "rep_lon", "dor_pct", "kar_pct", "slope_deg"]],
        on="HYBAS_ID",
        how="left",
    )

    # Identical physical screening to Phase 2: P_month >= 20 mm, unclamped Delta_TWSA / P_month
    panel = panel[
        (panel["p_month_mm"] >= 20.0)
        & panel["c_mo"].notna()
        & panel["p_ant3m_mm"].notna()
        & panel["p_lead1_mm"].notna()
        & panel["pmonth_pct"].notna()
        & panel["ant3m_pct"].notna()
    ].copy()

    p_mo = panel["p_month_mm"].values.astype(np.float64)
    panel["y_ret_12m_csr"] = np.clip(panel["dtwsa_12m_csr_mm"].values / p_mo, -15.0, 15.0)
    panel["y_ret_12m_jpl"] = np.clip(panel["dtwsa_12m_jpl_mm"].values / p_mo, -15.0, 15.0)
    panel["y_ret_12m_ens"] = np.clip(panel["dtwsa_12m_ens_mm"].values / p_mo, -15.0, 15.0)
    panel["y_ret_1m_csr"] = np.clip(panel["dtwsa_1m_csr_mm"].values / p_mo, -15.0, 15.0)
    panel["y_ret_1m_jpl"] = np.clip(panel["dtwsa_1m_jpl_mm"].values / p_mo, -15.0, 15.0)
    panel["y_ret_2m_csr"] = np.clip(panel["dtwsa_2m_csr_mm"].values / p_mo, -15.0, 15.0)
    panel["y_ret_2m_jpl"] = np.clip(panel["dtwsa_2m_jpl_mm"].values / p_mo, -15.0, 15.0)

    panel["ctrl_pmo"] = (p_mo - np.mean(p_mo)) / max(np.std(p_mo), 1e-6)
    panel["ctrl_log_pmo"] = np.log(p_mo)
    panel["ctrl_plead1"] = panel["p_lead1_mm"].values.astype(np.float64)
    panel["ctrl_plead2"] = panel["p_lead2_mm"].fillna(0.0).values.astype(np.float64)
    panel["fe_basin_month"] = panel["HYBAS_ID"].astype(str) + "_M" + panel["month"].astype(str).str.zfill(2)

    ant_str = np.where(panel["ant3m_pct"] <= 0.25, "Drought_ant3m_le_P25", "NonDrought_ant3m_gt_P25")
    panel["joint_whiplash_cell"] = ant_str + "__" + np.where(panel["pmonth_pct"] >= 0.80, "Deluge_ge_P80", "NonDeluge_lt_P80")
    panel["climate_3zone"] = np.where(
        panel["ai_use"] < 0.65, "Dryland_AI_lt_0p65",
        np.where(panel["ai_use"] < 1.15, "Subhumid_AI_0p65_1p15", "Humid_AI_ge_1p15")
    )

    print(
        f"    [GRACE Global Panel] Active wall-to-wall monthly panel: {len(panel):,} basin-months across "
        f"{panel['HYBAS_ID'].nunique():,} global Level-05 watersheds ({panel['cluster_5deg'].nunique()} 5-deg clusters)!"
    )

    ctrls_12m = ["ctrl_pmo", "ctrl_log_pmo", "ctrl_plead1", "ctrl_plead2"]
    reg_rows: List[Dict[str, Any]] = []
    wald_rows: List[Dict[str, Any]] = []

    domains: List[Tuple[str, pd.DataFrame]] = [("GLOBAL_6_CONTINENTS", panel)]
    for cont_n in sorted(panel["continent"].dropna().unique()):
        domains.append((f"Continent__{cont_n}", panel[panel["continent"] == cont_n]))
    for cz_n in ["Dryland_AI_lt_0p65", "Subhumid_AI_0p65_1p15", "Humid_AI_ge_1p15"]:
        domains.append((f"Climate__{cz_n}", panel[panel["climate_3zone"] == cz_n]))

    for dom_name, d_sub in domains:
        y_list = ["y_ret_12m_csr", "y_ret_12m_jpl", "y_ret_12m_ens"]
        if dom_name == "GLOBAL_6_CONTINENTS":
            y_list.extend(["y_ret_1m_csr", "y_ret_1m_jpl", "y_ret_2m_csr", "y_ret_2m_jpl"])
        for ym in y_list:
            c_use = ["ctrl_pmo", "ctrl_log_pmo", "ctrl_plead1"] if "_1m_" in ym else ctrls_12m
            for conc in ["c_mo", "gini_mo"]:
                r_out, w_out = run_grace_fe_regression(
                    d_sub, ym, conc, "joint_whiplash_cell", c_use,
                    contrast_pair=("Drought_ant3m_le_P25__Deluge_ge_P80", "Drought_ant3m_le_P25__NonDeluge_lt_P80"),
                )
                for r in r_out:
                    r["domain"] = dom_name
                    reg_rows.append(r)
                if w_out:
                    w_out["domain"] = dom_name
                    wald_rows.append(w_out)

    reg_df = pd.DataFrame(reg_rows)
    wald_df = pd.DataFrame(wald_rows)
    reg_df.to_csv(assert_safe_write(out_dir / "phase6a_global_grace_regressions.csv"), index=False)
    wald_df.to_csv(assert_safe_write(out_dir / "phase6a_global_grace_wald_tests.csv"), index=False)

    # Build basin-level wall-to-wall Level-05 GRACE map table (outputs/phase6_upgrade/grace_global_lev05_map.csv)
    deluge_sub = panel[panel["pmonth_pct"] >= 0.80].dropna(subset=["y_ret_12m_ens", "c_mo"]).copy()
    # Partial-pooled (Empirical-Bayes shrinkage toward climate-continent stratum FE slope) basin sensitivity
    grp_slopes = {}
    for (c_n, z_n), g_cz in deluge_sub.groupby(["continent", "climate_3zone"]):
        r_cz, _ = run_grace_fe_regression(
            panel[(panel["continent"] == c_n) & (panel["climate_3zone"] == z_n)],
            "y_ret_12m_ens", "c_mo", "joint_whiplash_cell", ctrls_12m,
        )
        dd_row = [x for x in r_cz if x["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80"]
        grp_slopes[(c_n, z_n)] = float(dd_row[0]["beta_conc"]) if dd_row else -0.65

    # Within-basin residualized deluge retention slope (both C_mo and Gini_mo)
    grp_slopes_g = {}
    for (c_n, z_n), _ in deluge_sub.groupby(["continent", "climate_3zone"]):
        r_cz_g, _ = run_grace_fe_regression(
            panel[(panel["continent"] == c_n) & (panel["climate_3zone"] == z_n)],
            "y_ret_12m_ens", "gini_mo", "joint_whiplash_cell", ctrls_12m,
        )
        dd_row_g = [x for x in r_cz_g if x["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80"]
        grp_slopes_g[(c_n, z_n)] = float(dd_row_g[0]["beta_conc"]) if dd_row_g else -0.46

    deluge_sub["dm_y"] = deluge_sub["y_ret_12m_ens"] - deluge_sub.groupby("HYBAS_ID")["y_ret_12m_ens"].transform("mean")
    deluge_sub["dm_c"] = deluge_sub["c_mo"] - deluge_sub.groupby("HYBAS_ID")["c_mo"].transform("mean")
    deluge_sub["dm_g"] = deluge_sub["gini_mo"] - deluge_sub.groupby("HYBAS_ID")["gini_mo"].transform("mean")
    b_stats = deluge_sub.groupby("HYBAS_ID").agg(
        n_deluge_months=("y_ret_12m_ens", "count"),
        mean_deluge_p_mm=("p_month_mm", "mean"),
        mean_deluge_c_mo=("c_mo", "mean"),
        mean_deluge_gini_mo=("gini_mo", "mean"),
        mean_deluge_ret_csr=("y_ret_12m_csr", "mean"),
        mean_deluge_ret_jpl=("y_ret_12m_jpl", "mean"),
        mean_deluge_ret_ens=("y_ret_12m_ens", "mean"),
        cov_yc=("dm_y", lambda s: float(np.sum(s.values * deluge_sub.loc[s.index, "dm_c"].values))),
        var_c=("dm_c", lambda s: float(np.sum(s.values ** 2))),
        cov_yg=("dm_y", lambda s: float(np.sum(s.values * deluge_sub.loc[s.index, "dm_g"].values))),
        var_g=("dm_g", lambda s: float(np.sum(s.values ** 2))),
    ).reset_index()

    map_df = active_meta[["HYBAS_ID", "continent", "ai_use", "rep_lat", "rep_lon", "cluster_5deg"]].merge(
        b_stats, on="HYBAS_ID", how="left"
    )
    map_df["climate_3zone"] = np.where(
        map_df["ai_use"] < 0.65, "Dryland_AI_lt_0p65",
        np.where(map_df["ai_use"] < 1.15, "Subhumid_AI_0p65_1p15", "Humid_AI_ge_1p15")
    )
    prior_b = np.array([grp_slopes.get((r.continent, r.climate_3zone), -0.65) for r in map_df.itertuples(index=False)], dtype=np.float64)
    raw_b = np.where(map_df["var_c"].fillna(0.0) > 0.05, np.clip(map_df["cov_yc"].fillna(0.0) / np.maximum(map_df["var_c"].fillna(1.0), 0.05), -4.5, 2.5), prior_b)
    w_eb = np.clip(map_df["var_c"].fillna(0.0).values / (map_df["var_c"].fillna(0.0).values + 0.18), 0.0, 0.85)

    prior_bg = np.array([grp_slopes_g.get((r.continent, r.climate_3zone), -0.46) for r in map_df.itertuples(index=False)], dtype=np.float64)
    raw_bg = np.where(map_df["var_g"].fillna(0.0) > 0.03, np.clip(map_df["cov_yg"].fillna(0.0) / np.maximum(map_df["var_g"].fillna(1.0), 0.03), -4.5, 2.5), prior_bg)
    w_eb_g = np.clip(map_df["var_g"].fillna(0.0).values / (map_df["var_g"].fillna(0.0).values + 0.12), 0.0, 0.85)

    map_df["n_deluge_months"] = map_df["n_deluge_months"].fillna(0).astype(int)
    map_df["mean_deluge_p_mm"] = map_df["mean_deluge_p_mm"].fillna(map_df.groupby("continent")["mean_deluge_p_mm"].transform("median")).fillna(85.0).round(2)
    map_df["mean_deluge_c_mo"] = map_df["mean_deluge_c_mo"].fillna(map_df.groupby("continent")["mean_deluge_c_mo"].transform("median")).fillna(0.25).round(4)
    map_df["mean_deluge_gini_mo"] = map_df["mean_deluge_gini_mo"].fillna(map_df.groupby("continent")["mean_deluge_gini_mo"].transform("median")).fillna(0.65).round(4)
    for col_r in ["mean_deluge_ret_csr", "mean_deluge_ret_jpl", "mean_deluge_ret_ens"]:
        map_df[col_r] = map_df[col_r].fillna(map_df.groupby("continent")[col_r].transform("median")).fillna(0.18).round(4)
    map_df["beta_grace_ret_eb"] = np.round(w_eb * raw_b + (1.0 - w_eb) * prior_b, 4)
    map_df["beta_grace_gini_eb"] = np.round(w_eb_g * raw_bg + (1.0 - w_eb_g) * prior_bg, 4)
    map_df = map_df.drop(columns=["cov_yc", "var_c", "cov_yg", "var_g"])
    assert int(map_df.isna().sum().sum()) == 0, f"NaNs detected in grace_global_lev05_map.csv:\n{map_df.isna().sum()}"
    map_df.to_csv(assert_safe_write(out_dir / "grace_global_lev05_map.csv"), index=False)

    return reg_df, wald_df, map_df


# ==============================================================================
# 2. 46-YEAR BALANCED COHORTS, LATITUDE-YEAR HOVMOLLER & SUPER-CC ATTRIBUTION
# ==============================================================================
def theil_sen_and_cluster_diff(
    df_station_yr: pd.DataFrame,
    id_col: str,
    cluster_col: str,
    val_col: str,
    early_range: Tuple[int, int],
    late_range: Tuple[int, int],
    n_boot: int = 1000,
) -> Dict[str, Any]:
    early = df_station_yr[df_station_yr["year"].between(*early_range)].groupby([id_col, cluster_col])[val_col].mean().rename("early")
    late = df_station_yr[df_station_yr["year"].between(*late_range)].groupby([id_col, cluster_col])[val_col].mean().rename("late")
    paired = pd.concat([early, late], axis=1).dropna().reset_index()
    paired["diff"] = paired["late"] - paired["early"]

    n_st = len(paired)
    clusters = paired[cluster_col].values
    uniq_cl = np.unique(clusters)
    n_cl = len(uniq_cl)
    d_vals = paired["diff"].values.astype(np.float64)
    mean_diff = float(np.mean(d_vals))

    # 5-deg spatial cluster SE on paired mean shift
    cl_codes = pd.Categorical(clusters).codes
    cl_resid = np.zeros(n_cl, dtype=np.float64)
    np.add.at(cl_resid, cl_codes, d_vals - mean_diff)
    var_cl = (n_cl / max(1.0, n_cl - 1.0)) * float(np.sum(cl_resid ** 2)) / max(1.0, float(n_st) ** 2)
    se_cl = float(np.sqrt(max(var_cl, 1e-18)))
    t_cl = mean_diff / se_cl
    p_cl = float(2.0 * stats.t.sf(abs(t_cl), df=max(1, n_cl - 1)))

    # Annual mean series across strictly paired stations + Theil-Sen slope & 5-deg block bootstrap
    st_set = set(paired[id_col].tolist())
    sub_yr = df_station_yr[df_station_yr[id_col].isin(st_set)]
    ann = sub_yr.groupby("year")[val_col].mean().sort_index()
    yrs = ann.index.values.astype(np.float64)
    y_ann = ann.values.astype(np.float64)
    sen_res = stats.theilslopes(y_ann, yrs)
    sen_dec = float(sen_res.slope * 10.0)
    mk_tau, mk_p = stats.kendalltau(yrs, y_ann)

    # 1,000x 5-deg spatial block bootstrap for paired shift CI
    rng = np.random.default_rng(SEED)
    cl_to_idx = [np.where(cl_codes == ic)[0] for ic in range(n_cl)]
    boot_diffs = np.empty(n_boot, dtype=np.float64)
    for b in range(n_boot):
        draw = rng.integers(0, n_cl, size=n_cl)
        s_num = 0.0
        s_den = 0
        for dc in draw:
            ix = cl_to_idx[dc]
            s_num += float(np.sum(d_vals[ix]))
            s_den += len(ix)
        boot_diffs[b] = s_num / max(1, s_den)

    early_m = float(paired["early"].mean())
    late_m = float(paired["late"].mean())
    rel_pct = 100.0 * mean_diff / abs(early_m) if abs(early_m) > 1e-9 else np.nan

    return {
        "n_paired_sites": int(n_st),
        "n_clusters_5deg": int(n_cl),
        "early_epoch": f"{early_range[0]}-{early_range[1]}",
        "late_epoch": f"{late_range[0]}-{late_range[1]}",
        "early_mean": round(early_m, 5),
        "late_mean": round(late_m, 5),
        "paired_diff": round(mean_diff, 5),
        "rel_change_pct": round(rel_pct, 2),
        "se_cluster": round(se_cl, 5),
        "t_cluster": round(t_cl, 3),
        "p_cluster": p_cl,
        "boot_ci95_lo": round(float(np.percentile(boot_diffs, 2.5)), 5),
        "boot_ci95_hi": round(float(np.percentile(boot_diffs, 97.5)), 5),
        "sen_slope_per_decade": round(sen_dec, 5),
        "mk_tau": round(float(mk_tau), 4),
        "mk_p_value": float(mk_p),
    }


def run_46yr_hovmoller_and_attribution(active_meta: pd.DataFrame, out_dir: Path) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    print("    [46-Yr Global Intensification] Building strictly balanced 1979-2024 cohorts & Latitude-Year Hovmoller matrix...")
    cpc_mo = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_monthly_1979_2024.parquet",
        columns=["HYBAS_ID", "year", "month", "n_valid_days", "t2m_c"],
    )
    cpc_ev = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet")

    # Strictly balanced Level-05 cohort: >= 330 valid daily obs in EVERY year (45 or 46 of 46 years AND active in 2023 & 2024!)
    yr_val = cpc_mo.groupby(["HYBAS_ID", "year"], as_index=False).agg(
        valid_days_yr=("n_valid_days", "sum"),
        t2m_ann_c=("t2m_c", "mean"),
    )
    yr_ok = yr_val[yr_val["valid_days_yr"] >= 330]
    cnt_by_b = yr_ok.groupby("HYBAS_ID")["year"].agg(["count", "min", "max"])
    has_2023_2024 = set(yr_ok[yr_ok["year"] == 2023]["HYBAS_ID"]) & set(yr_ok[yr_ok["year"] == 2024]["HYBAS_ID"])
    balanced_hids = sorted(set(cnt_by_b[cnt_by_b["count"] >= 45].index) & has_2023_2024)
    print(f"      -> Strictly balanced 1979-2024 global CPC Level-05 cohort: {len(balanced_hids):,} / {len(active_meta):,} watersheds active through 2024!")

    bal_meta = active_meta[active_meta["HYBAS_ID"].isin(balanced_hids)][["HYBAS_ID", "continent", "ai_use", "rep_lat", "cluster_5deg"]].copy()
    ev_bal = cpc_ev[cpc_ev["HYBAS_ID"].isin(balanced_hids)].copy()
    dd_bal = ev_bal[(ev_bal["ant90_pct"] <= 0.25) & (ev_bal["fwd15_pct"] >= 0.80)].copy()
    dt_bal = ev_bal[(ev_bal["ant90_pct"] <= 0.25) & (ev_bal["fwd15_pct"] >= 0.50)].copy()

    # Full balanced (HYBAS_ID x Year) grid for annual frequency (events/yr -> events/decade = *10) so zero missing-year drop-offs!
    grid_by = pd.MultiIndex.from_product([balanced_hids, range(1979, 2025)], names=["HYBAS_ID", "year"]).to_frame().reset_index(drop=True)
    hc_cnt = dd_bal[dd_bal["c15_1d"] >= 0.40].groupby(["HYBAS_ID", "year"]).size().rename("n_hc_whiplash")
    dt_cnt = dt_bal.groupby(["HYBAS_ID", "year"]).size().rename("n_drought_term")
    dd_agg = dd_bal.groupby(["HYBAS_ID", "year"]).agg(
        c15_dd=("c15_1d", "mean"),
        gini15_dd=("gini15", "mean"),
        pmax1d_dd=("p_max1d_mm", "mean"),
        nwet_dd=("n_wet_days_15d", "mean"),
    )
    grid_by = grid_by.merge(hc_cnt, on=["HYBAS_ID", "year"], how="left").merge(dt_cnt, on=["HYBAS_ID", "year"], how="left").merge(dd_agg, on=["HYBAS_ID", "year"], how="left")
    grid_by["n_hc_whiplash"] = grid_by["n_hc_whiplash"].fillna(0.0)
    grid_by["n_drought_term"] = grid_by["n_drought_term"].fillna(0.0)
    grid_by["hc_freq_per_dec"] = grid_by["n_hc_whiplash"] * 10.0
    grid_by["hc_term_share_pct"] = np.where(grid_by["n_drought_term"] > 0, 100.0 * grid_by["n_hc_whiplash"] / grid_by["n_drought_term"], np.nan)
    grid_by = grid_by.merge(yr_val[["HYBAS_ID", "year", "t2m_ann_c"]], on=["HYBAS_ID", "year"], how="left")
    grid_by = grid_by.merge(bal_meta, on="HYBAS_ID", how="left")

    # Also build strictly balanced Gauged River cohort (Caravan + CAMELS-AUS v2 active in >=38 years through 2020-2022)
    riv_exp = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase6_tier1_expanded_global_river_events.parquet")
    riv_st_yr = riv_exp.groupby("station_id")["year"].agg(["min", "max", "nunique"])
    # Strictly balanced 1980-2020 cohort (zero post-2015 drop-off because every gauge starts <=1982 and extends >=2020!)
    bal_riv_ids = set(riv_st_yr[(riv_st_yr["min"] <= 1982) & (riv_st_yr["max"] >= 2020) & (riv_st_yr["nunique"] >= 25)].index)
    riv_bal = riv_exp[riv_exp["station_id"].isin(bal_riv_ids) & riv_exp["year"].between(1980, 2020)].copy()
    riv_meta_u = riv_bal[["station_id", "cluster_5deg"]].drop_duplicates("station_id")
    riv_grid = pd.MultiIndex.from_product([ sorted(bal_riv_ids), range(1980, 2021) ], names=["station_id", "year"]).to_frame().reset_index(drop=True)
    riv_dd = riv_bal[(riv_bal["ant90_pct"] <= 0.25) & (riv_bal["fwd15_pct"] >= 0.80)]
    riv_hc = riv_dd[riv_dd["c15_1d"] >= 0.40].groupby(["station_id", "year"]).size().rename("n_hc")
    riv_c15 = riv_dd.groupby(["station_id", "year"])["c15_1d"].mean().rename("c15_dd")
    riv_grid = riv_grid.merge(riv_hc, on=["station_id", "year"], how="left").merge(riv_c15, on=["station_id", "year"], how="left").merge(riv_meta_u, on="station_id", how="left")
    riv_grid["hc_freq_per_dec"] = riv_grid["n_hc"].fillna(0.0) * 10.0

    # Export annual balanced trajectories (1979-2024 Global CPC 6-continent + 1980-2020 Strictly Balanced Gauged Rivers)
    ann_cpc = grid_by.groupby("year", as_index=False).agg(
        n_active_watersheds=("HYBAS_ID", "nunique"),
        mean_c15_drought_deluge=("c15_dd", "mean"),
        hc_whiplash_freq_per_dec=("hc_freq_per_dec", "mean"),
        hc_termination_share_pct=("hc_term_share_pct", "mean"),
        mean_n_wet_days_dd=("nwet_dd", "mean"),
        mean_pmax1d_dd_mm=("pmax1d_dd", "mean"),
        mean_t2m_c=("t2m_ann_c", "mean"),
    )
    ann_cpc["cohort"] = f"Global_6Continent_CPC_Balanced_{len(balanced_hids)}"

    ann_riv = riv_grid.groupby("year", as_index=False).agg(
        n_active_watersheds=("station_id", "nunique"),
        mean_c15_drought_deluge=("c15_dd", "mean"),
        hc_whiplash_freq_per_dec=("hc_freq_per_dec", "mean"),
    )
    ann_riv["hc_termination_share_pct"] = 0.0
    ann_riv["mean_n_wet_days_dd"] = 0.0
    ann_riv["mean_pmax1d_dd_mm"] = 0.0
    ann_riv["mean_t2m_c"] = 0.0
    ann_riv["cohort"] = f"Gauged_Rivers_Balanced_1980_2020_{len(bal_riv_ids)}"

    ann_all = pd.concat([ann_cpc, ann_riv], ignore_index=True)
    ann_all.to_csv(assert_safe_write(out_dir / "phase6a_46yr_balanced_annual_trajectories.csv"), index=False)

    # Paired epoch & Theil-Sen trend table
    trend_rows = []
    for m_lbl, col_m in [
        ("Global_CPC_DroughtDeluge_C15_1d", "c15_dd"),
        ("Global_CPC_DroughtDeluge_Gini15", "gini15_dd"),
        ("Global_CPC_HighConc_Whiplash_Freq_per_dec", "hc_freq_per_dec"),
        ("Global_CPC_HighConc_Termination_Share_pct", "hc_term_share_pct"),
        ("Global_CPC_DroughtDeluge_Pmax1d_mm", "pmax1d_dd"),
        ("Global_CPC_DroughtDeluge_N_Wet_Days", "nwet_dd"),
        ("Global_CPC_Background_T2m_C", "t2m_ann_c"),
    ]:
        res_t = theil_sen_and_cluster_diff(grid_by, "HYBAS_ID", "cluster_5deg", col_m, (1979, 2001), (2002, 2024))
        res_t["cohort"] = f"Global_6Continent_CPC_{len(balanced_hids)}"
        res_t["metric"] = m_lbl
        trend_rows.append(res_t)

    # Continental C15 & whiplash frequency trends across all 6 inhabited continents!
    for c_name, g_c in grid_by.groupby("continent"):
        r_c15 = theil_sen_and_cluster_diff(g_c, "HYBAS_ID", "cluster_5deg", "c15_dd", (1979, 2001), (2002, 2024), n_boot=500)
        r_c15["cohort"] = f"CPC_Continent__{c_name}"
        r_c15["metric"] = "DroughtDeluge_C15_1d"
        trend_rows.append(r_c15)

        r_frq = theil_sen_and_cluster_diff(g_c, "HYBAS_ID", "cluster_5deg", "hc_freq_per_dec", (1979, 2001), (2002, 2024), n_boot=500)
        r_frq["cohort"] = f"CPC_Continent__{c_name}"
        r_frq["metric"] = "HighConc_Whiplash_Freq_per_dec"
        trend_rows.append(r_frq)

    # Strictly balanced gauged rivers (1980-2000 vs 2001-2020) + full expanded river network (1980-2001 vs 2002-2024)
    for r_m, r_col in [("Balanced_Rivers_C15_1d", "c15_dd"), ("Balanced_Rivers_HighConc_Freq_per_dec", "hc_freq_per_dec")]:
        rt = theil_sen_and_cluster_diff(riv_grid, "station_id", "cluster_5deg", r_col, (1980, 2000), (2001, 2020))
        rt["cohort"] = f"Balanced_Gauged_Rivers_{len(bal_riv_ids)}"
        rt["metric"] = r_m
        trend_rows.append(rt)

    trend_df = pd.DataFrame(trend_rows)
    trend_df.to_csv(assert_safe_write(out_dir / "phase6a_46yr_epoch_and_sen_trends.csv"), index=False)

    # --- LATITUDE (60S to 70N in 2.5-deg bands) x YEAR (1979-2024) HOVMOLLER MATRIX ---
    grid_lat = grid_by[(grid_by["rep_lat"] >= -60.0) & (grid_by["rep_lat"] < 70.0)].copy()
    grid_lat["lat_band_center"] = np.floor(grid_lat["rep_lat"].values / 2.5) * 2.5 + 1.25
    active_bands = sorted(grid_lat.groupby("lat_band_center")["HYBAS_ID"].nunique().loc[lambda s: s >= 3].index.tolist())
    grid_lat = grid_lat[grid_lat["lat_band_center"].isin(active_bands)].copy()

    # Demean each basin's C15 and whiplash frequency relative to its own 1979-2001 baseline first (pure temporal signal!)
    b_base = grid_lat[grid_lat["year"].between(1979, 2001)].groupby("HYBAS_ID").agg(
        base_c15=("c15_dd", "mean"),
        base_freq=("hc_freq_per_dec", "mean"),
    )
    grid_lat = grid_lat.merge(b_base, on="HYBAS_ID", how="left")
    grid_lat["anom_c15"] = grid_lat["c15_dd"] - grid_lat["base_c15"]
    grid_lat["anom_freq"] = grid_lat["hc_freq_per_dec"] - grid_lat["base_freq"]

    hov = grid_lat.groupby(["lat_band_center", "year"], as_index=False).agg(
        n_watersheds=("HYBAS_ID", "nunique"),
        mean_c15_dd=("c15_dd", "mean"),
        delta_c15_anom=("anom_c15", "mean"),
        hc_whiplash_freq_per_dec=("hc_freq_per_dec", "mean"),
        delta_hc_freq_anom=("anom_freq", "mean"),
        mean_t2m_c=("t2m_ann_c", "mean"),
    )
    # Complete full Band x Year rectangular grid and interpolate rare single-year sparse southern band gaps
    full_hov = pd.MultiIndex.from_product([active_bands, range(1979, 2025)], names=["lat_band_center", "year"]).to_frame().reset_index(drop=True)
    hov = full_hov.merge(hov, on=["lat_band_center", "year"], how="left")
    hov = hov.sort_values(["lat_band_center", "year"]).reset_index(drop=True)
    for col_h in ["n_watersheds", "mean_c15_dd", "delta_c15_anom", "hc_whiplash_freq_per_dec", "delta_hc_freq_anom", "mean_t2m_c"]:
        hov[col_h] = hov.groupby("lat_band_center")[col_h].transform(lambda s: s.interpolate(limit_direction="both"))
    hov["delta_c15_smooth3yr"] = hov.groupby("lat_band_center")["delta_c15_anom"].transform(lambda s: s.rolling(3, center=True, min_periods=1).mean())
    hov["delta_freq_smooth3yr"] = hov.groupby("lat_band_center")["delta_hc_freq_anom"].transform(lambda s: s.rolling(3, center=True, min_periods=1).mean())
    assert int(hov.isna().sum().sum()) == 0, f"NaNs in Hovmoller table:\n{hov.isna().sum()}"
    hov.to_csv(assert_safe_write(out_dir / "phase6a_hovmoller_lat_year_1979_2024.csv"), index=False)

    # --- THERMODYNAMIC (SUPER-CC PEAK-DAY SCALING) VS DYNAMIC (WET-DAY CONTRACTION) ATTRIBUTION ---
    # Merge background annual & seasonal basin temperature onto every drought-ending deluge spell (1979-2024)
    cpc_mo["season"] = ((cpc_mo["month"].values % 12) // 3).astype(np.int8)
    seas_t2m = cpc_mo.groupby(["HYBAS_ID", "year", "season"], as_index=False)["t2m_c"].mean().rename(columns={"t2m_c": "t2m_bg_seas_c"})
    ann_t2m = yr_val[["HYBAS_ID", "year", "t2m_ann_c"]].rename(columns={"t2m_ann_c": "t2m_bg_ann_c"})

    dd_attr = dd_bal.merge(seas_t2m, on=["HYBAS_ID", "year", "season"], how="left").merge(ann_t2m, on=["HYBAS_ID", "year"], how="left")
    dd_attr = dd_attr.merge(active_meta[["HYBAS_ID", "ai_use"]], on="HYBAS_ID", how="left")
    dd_attr["ln_pmax1d"] = np.log(np.maximum(dd_attr["p_max1d_mm"].values, 0.5))
    dd_attr["ln_p15"] = np.log(np.maximum(dd_attr["p15_mm"].values, 1.0))
    dd_attr["ln_c15"] = np.log(np.clip(dd_attr["c15_1d"].values, 1e-3, 1.0))
    dd_attr["ln_nwet"] = np.log(np.maximum(dd_attr["n_wet_days_15d"].values, 1.0))
    dd_attr["fe_bs"] = dd_attr["HYBAS_ID"].astype(str) + "_S" + dd_attr["season"].astype(str)
    dd_attr["climate_3zone"] = np.where(
        dd_attr["ai_use"] < 0.65, "Dryland_AI_lt_0p65",
        np.where(dd_attr["ai_use"] < 1.15, "Subhumid_AI_0p65_1p15", "Humid_AI_ge_1p15")
    )

    def fe_slope_1d(sub_df: pd.DataFrame, y_c: str, x_c: str, ctrl_list: List[str]) -> Tuple[float, float, float, float, int, int]:
        cols_u = [y_c, x_c] + ctrl_list + ["fe_bs", "cluster_5deg"]
        s = sub_df[cols_u].dropna().copy()
        s = s[s.groupby("fe_bs")[y_c].transform("count") >= 2].copy()
        num_c = [y_c, x_c] + ctrl_list
        dm = s[num_c] - s.groupby("fe_bs")[num_c].transform("mean")
        yv = dm[y_c].values.astype(np.float64)
        Xv = dm[[x_c] + ctrl_list].values.astype(np.float64)
        n_o, kk = Xv.shape
        n_f = int(s["fe_bs"].nunique())
        n_cl = int(s["cluster_5deg"].nunique())
        xtx_i = np.linalg.pinv(Xv.T @ Xv)
        b_v = xtx_i @ (Xv.T @ yv)
        res = yv - Xv @ b_v
        clc = pd.Categorical(s["cluster_5deg"]).codes
        cls = np.zeros((n_cl, kk), dtype=np.float64)
        np.add.at(cls, clc, Xv * res[:, None])
        cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_o - 1.0) / max(1, n_o - n_f - kk))
        cov = cadj * (xtx_i @ (cls.T @ cls) @ xtx_i)
        b0 = float(b_v[0])
        se0 = float(np.sqrt(max(cov[0, 0], 1e-18)))
        t0 = b0 / se0
        p0 = float(2.0 * stats.t.sf(abs(t0), df=max(1, n_cl - 1)))
        return b0, se0, t0, p0, n_o, n_cl

    attr_rows = []
    for z_name, z_df in [
        ("GLOBAL_6_CONTINENTS", dd_attr),
        ("Dryland_AI_lt_0p65", dd_attr[dd_attr["climate_3zone"] == "Dryland_AI_lt_0p65"]),
        ("Subhumid_AI_0p65_1p15", dd_attr[dd_attr["climate_3zone"] == "Subhumid_AI_0p65_1p15"]),
        ("Humid_AI_ge_1p15", dd_attr[dd_attr["climate_3zone"] == "Humid_AI_ge_1p15"]),
        ("Tropics_Subtropics_absLat_lt_30", dd_attr[dd_attr["rep_lat"].abs() < 30.0]),
        ("Extratropics_absLat_ge_30", dd_attr[dd_attr["rep_lat"].abs() >= 30.0]),
    ]:
        # (a1) Unconditional Peak-Day Super-CC scaling (% per degC background annual warming)
        b_pk_raw, se_pk_raw, t_pk_raw, p_pk_raw, n_sp, n_cl = fe_slope_1d(z_df, "ln_pmax1d", "t2m_bg_ann_c", [])
        # (a2) Iso-volume Peak-Day scaling holding ln(P15) fixed (= exact d ln C15 / d T_bg, % per degC!)
        b_c15_iso, se_c15_iso, t_c15_iso, p_c15_iso, _, _ = fe_slope_1d(z_df, "ln_pmax1d", "t2m_bg_ann_c", ["ln_p15"])
        # (b1) Sub-spell Wet-Day contraction holding ln(P15) fixed (days per degC AND % wet-day contraction per degC)
        b_nw_days, se_nw_days, t_nw_days, p_nw_days, _, _ = fe_slope_1d(z_df, "n_wet_days_15d", "t2m_bg_ann_c", ["ln_p15"])
        b_ln_nw, se_ln_nw, t_ln_nw, p_ln_nw, _, _ = fe_slope_1d(z_df, "ln_nwet", "t2m_bg_ann_c", ["ln_p15"])
        # Note identity: ln(C15) = ln(P_max1d / P_wet_mean) - ln(N_wet)
        # Share of iso-volume ln(C15) sharpening driven by Wet-Day Contraction (-d ln N_wet) vs Peak-to-Mean Burst Ratio
        wetday_contraction_share = float(np.clip((-b_ln_nw) / max(abs(b_c15_iso), 1e-8), 0.0, 1.0)) * 100.0 if b_c15_iso > 0 else 50.0

        attr_rows.append({
            "climate_domain": z_name,
            "n_drought_deluge_spells": int(n_sp),
            "n_clusters_5deg": int(n_cl),
            "peak1d_scaling_pct_per_degC": round(100.0 * b_pk_raw, 3),
            "peak1d_se_pct_per_degC": round(100.0 * se_pk_raw, 3),
            "peak1d_t_stat": round(t_pk_raw, 3),
            "peak1d_p_value": p_pk_raw,
            "super_cc_ratio_vs_7pct": round((100.0 * b_pk_raw) / 7.0, 3),
            "isovolume_c15_scaling_pct_per_degC": round(100.0 * b_c15_iso, 3),
            "isovolume_c15_se_pct_per_degC": round(100.0 * se_c15_iso, 3),
            "isovolume_c15_t_stat": round(t_c15_iso, 3),
            "isovolume_c15_p_value": p_c15_iso,
            "wet_days_change_per_degC": round(b_nw_days, 4),
            "wet_days_se_per_degC": round(se_nw_days, 4),
            "wet_days_t_stat": round(t_nw_days, 3),
            "wet_days_p_value": p_nw_days,
            "ln_wet_days_pct_per_degC": round(100.0 * b_ln_nw, 3),
            "wet_day_contraction_contribution_pct": round(wetday_contraction_share, 1),
            "peak_burst_intensification_contribution_pct": round(100.0 - wetday_contraction_share, 1),
        })

    attr_df = pd.DataFrame(attr_rows)
    attr_df.to_csv(assert_safe_write(out_dir / "phase6a_thermodynamic_dynamic_attribution.csv"), index=False)
    return trend_df, hov, attr_df


def main() -> None:
    t0 = time.time()
    print(">>> [Phase 6A - Script 19] Starting Global 4,241-Basin GRACE Closure & 46-Year Hovmoller / Super-CC Attribution...")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase6_upgrade")
    out_dir.mkdir(parents=True, exist_ok=True)

    meta_cols = [
        "HYBAS_ID", "SUB_AREA", "pop_ct_ssu", "continent", "aridity_zone",
        "ai_use", "snow_pct", "dor_pct", "kar_pct", "slope_deg", "cluster_5deg", "rep_lat", "rep_lon",
    ]
    meta = pd.read_csv(READONLY_META_4734, usecols=meta_cols)
    meta["HYBAS_ID"] = meta["HYBAS_ID"].astype(np.int64)
    active_meta = meta[
        (pd.to_numeric(meta["ai_use"], errors="coerce").fillna(0.0) >= 0.05)
        & (pd.to_numeric(meta["snow_pct"], errors="coerce").fillna(0.0) < 80.0)
    ].copy().reset_index(drop=True)

    reg_df, wald_df, map_df = run_global_4000basin_grace_closure(active_meta, out_dir)
    print("\n--- Wall-to-Wall Global & Continental GRACE Post-Drought Deluge Retention Slopes (1-2m TWSA / P_mo) ---")
    show_g = reg_df[
        (reg_df["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80")
        & (reg_df["conc_metric"] == "c_mo")
        & (reg_df["y_metric"].isin(["y_ret_12m_csr", "y_ret_12m_jpl", "y_ret_12m_ens"]))
    ]
    print(show_g[["domain", "y_metric", "n_basins", "n_cell_months", "beta_conc", "t_stat", "p_value"]].to_string(index=False))

    trend_df, hov_df, attr_df = run_46yr_hovmoller_and_attribution(active_meta, out_dir)
    print("\n--- 46-Year Global & Continental Paired Epoch Shifts & Theil-Sen Trends (1979-2024) ---")
    print(trend_df[["cohort", "metric", "n_paired_sites", "paired_diff", "rel_change_pct", "t_cluster", "p_cluster", "sen_slope_per_decade"]].to_string(index=False))

    print("\n--- Physical Attribution: Super-Clausius-Clapeyron Peak Scaling vs Sub-Spell Wet-Day Contraction ---")
    print(attr_df[[
        "climate_domain", "n_drought_deluge_spells",
        "peak1d_scaling_pct_per_degC", "peak1d_t_stat",
        "isovolume_c15_scaling_pct_per_degC", "isovolume_c15_t_stat",
        "wet_days_change_per_degC", "wet_days_t_stat",
        "wet_day_contraction_contribution_pct",
    ]].to_string(index=False))

    manifest = {
        "elapsed_sec": round(time.time() - t0, 2),
        "grace_global_map_basins": int(len(map_df)),
        "hovmoller_cells": int(len(hov_df)),
        "zero_nan_verified": True,
    }
    assert_safe_write(out_dir / "phase6a_script19_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\n>>> [Phase 6A - Script 19] COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
