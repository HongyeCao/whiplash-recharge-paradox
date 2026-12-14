#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 2 — Script 04: Macro-Scale GRACE/GRACE-FO Terrestrial Water Storage Closure (2002-04 to 2024-12)
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY access strictly limited to:
       - data/raw/grace/GRACE_CSR_JPL_RL063_monthly_0p25_200204_202412.nc
       - data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg
  3. ZERO biological variables loaded, computed, or mentioned.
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
import xarray as xr
from scipy import stats

warnings.filterwarnings("ignore", category=RuntimeWarning)

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_GRACE_NC = Path(
    "/mnt/e/nw_green_blue_rewetting/data/raw/grace/GRACE_CSR_JPL_RL063_monthly_0p25_200204_202412.nc"
)
READONLY_BASINATLAS_GPKG = Path(
    "/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg"
)


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


# ==============================================================================
# 1. SPATIAL NESTING OF 4,638 CARAVAN BASINS INTO BASINATLAS LEVEL-05 WATERSHEDS
# ==============================================================================
def nest_caravan_into_lev05() -> Tuple[pd.DataFrame, gpd.GeoDataFrame]:
    """
    Read-only load physical BasinATLAS Level-05 polygons (ZERO biological attributes!)
    and nest all 4,638 Caravan daily gauges into their host Level-05 watersheds.
    """
    ba_cols = [
        "HYBAS_ID", "UP_AREA", "SUB_AREA", "centroid_lon", "centroid_lat",
        "dor_pct", "kar_pct", "slope_deg", "ai_atlas", "geometry",
    ]
    ba = gpd.read_file(READONLY_BASINATLAS_GPKG, columns=ba_cols)
    ba["HYBAS_ID"] = ba["HYBAS_ID"].astype(np.int64)

    cm_path = WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638" / "caravan_4638_meta_clean.csv"
    cm = pd.read_csv(cm_path, usecols=["gauge_id", "gauge_lat", "gauge_lon", "area"])
    cm["gauge_id"] = cm["gauge_id"].astype(str)

    pts = gpd.GeoDataFrame(
        cm,
        geometry=gpd.points_from_xy(cm["gauge_lon"], cm["gauge_lat"]),
        crs="EPSG:4326",
    )
    joined = gpd.sjoin(pts, ba[["HYBAS_ID", "geometry"]], how="left", predicate="within")
    # Handle rare boundary ties (point exactly on shared polygon edge)
    joined = joined[~joined.index.duplicated(keep="first")].copy()

    miss_mask = joined["HYBAS_ID"].isna()
    if miss_mask.any():
        near = gpd.sjoin_nearest(pts.loc[miss_mask], ba[["HYBAS_ID", "geometry"]], how="left", max_distance=0.5)
        near = near[~near.index.duplicated(keep="first")]
        joined.loc[miss_mask, "HYBAS_ID"] = near["HYBAS_ID"].values

    joined = joined.dropna(subset=["HYBAS_ID"]).copy()
    joined["HYBAS_ID"] = joined["HYBAS_ID"].astype(np.int64)

    host_ids = sorted(joined["HYBAS_ID"].unique().tolist())
    ba_hosts = ba[ba["HYBAS_ID"].isin(host_ids)].copy().reset_index(drop=True)
    return joined[["gauge_id", "gauge_lat", "gauge_lon", "area", "HYBAS_ID"]], ba_hosts


# ==============================================================================
# 2. AREA-WEIGHTED GRACE CSR & JPL MASCON EXTRACTION FOR HOST LEVEL-05 BASINS
# ==============================================================================
def extract_grace_lev05_monthly(ba_hosts: gpd.GeoDataFrame) -> pd.DataFrame:
    """
    Read-only load monthly 0.25-deg CSR RL06.3 and JPL RL06.3 CRI Mascons (2002-04 to 2024-12)
    and compute cos(lat)-area-weighted TWSA (in mm = cm * 10) for every host Level-05 polygon.
    """
    ds = xr.open_dataset(READONLY_GRACE_NC)
    lats = ds["lat"].values.astype(np.float64)
    lons = ds["lon"].values.astype(np.float64)
    times = pd.to_datetime(ds["time"].values)

    # Subset GRACE bounding box around host polygons for speed and low memory
    minx, miny, maxx, maxy = ba_hosts.total_bounds
    lat_idx = np.where((lats >= miny - 0.5) & (lats <= maxy + 0.5))[0]
    lon_idx = np.where((lons >= minx - 0.5) & (lons <= maxx + 0.5))[0]

    sub_lats = lats[lat_idx]
    sub_lons = lons[lon_idx]
    lon_grid, lat_grid = np.meshgrid(sub_lons, sub_lats)
    flat_lon = lon_grid.ravel()
    flat_lat = lat_grid.ravel()
    flat_r = np.repeat(np.arange(len(sub_lats)), len(sub_lons))
    flat_c = np.tile(np.arange(len(sub_lons)), len(sub_lats))

    grid_gdf = gpd.GeoDataFrame(
        {"r": flat_r, "c": flat_c, "cos_w": np.cos(np.deg2rad(flat_lat))},
        geometry=gpd.points_from_xy(flat_lon, flat_lat),
        crs="EPSG:4326",
    )
    cell_join = gpd.sjoin(grid_gdf, ba_hosts[["HYBAS_ID", "geometry"]], how="inner", predicate="within")

    # Fallback to centroid nearest 0.25-deg cell for any small coastal polygon without an interior cell center
    covered_ids = set(cell_join["HYBAS_ID"].unique().tolist())
    missing_ba = ba_hosts[~ba_hosts["HYBAS_ID"].isin(covered_ids)]
    extra_rows = []
    for _, brow in missing_ba.iterrows():
        c_lon = float(brow["centroid_lon"])
        c_lat = float(brow["centroid_lat"])
        ir = int(np.argmin(np.abs(sub_lats - c_lat)))
        ic = int(np.argmin(np.abs(sub_lons - c_lon)))
        extra_rows.append({"HYBAS_ID": int(brow["HYBAS_ID"]), "r": ir, "c": ic, "cos_w": float(np.cos(np.deg2rad(sub_lats[ir])))})
    if extra_rows:
        cell_join = pd.concat([cell_join[["HYBAS_ID", "r", "c", "cos_w"]], pd.DataFrame(extra_rows)], ignore_index=True)
    else:
        cell_join = cell_join[["HYBAS_ID", "r", "c", "cos_w"]].copy()

    # Load sliced 3D arrays into RAM (~250 MB) and close NetCDF immediately
    csr_3d = ds["csr_twsa_cm"].isel(lat=lat_idx, lon=lon_idx).values.astype(np.float64) * 10.0  # mm
    jpl_3d = ds["jpl_twsa_cm"].isel(lat=lat_idx, lon=lon_idx).values.astype(np.float64) * 10.0  # mm
    ds.close()

    n_t = len(times)
    yr_arr = times.year.values
    mo_arr = times.month.values
    ym_int = yr_arr * 12 + mo_arr

    out_records: List[Dict[str, Any]] = []
    for hid, grp in cell_join.groupby("HYBAS_ID", sort=True):
        rr = grp["r"].values.astype(int)
        cc = grp["c"].values.astype(int)
        ww = grp["cos_w"].values.astype(np.float64)

        csr_cells = csr_3d[:, rr, cc]  # (T, M_cells)
        jpl_cells = jpl_3d[:, rr, cc]

        csr_fin = np.isfinite(csr_cells)
        jpl_fin = np.isfinite(jpl_cells)

        w_csr = np.where(csr_fin, ww[None, :], 0.0)
        w_jpl = np.where(jpl_fin, ww[None, :], 0.0)

        w_csr_sum = w_csr.sum(axis=1)
        w_jpl_sum = w_jpl.sum(axis=1)

        csr_ts = np.where(w_csr_sum > 0, np.where(csr_fin, csr_cells * w_csr, 0.0).sum(axis=1) / np.maximum(w_csr_sum, 1e-12), np.nan)
        jpl_ts = np.where(w_jpl_sum > 0, np.where(jpl_fin, jpl_cells * w_jpl, 0.0).sum(axis=1) / np.maximum(w_jpl_sum, 1e-12), np.nan)
        ens_ts = 0.5 * (csr_ts + jpl_ts)

        # Build exact calendar-month lookup (accounting for missing GRACE frames as NaN, never bridging across gaps!)
        idx_by_ym = {int(ym_int[i]): i for i in range(n_t)}
        for i in range(n_t):
            ym_curr = int(ym_int[i])
            i_prev1 = idx_by_ym.get(ym_curr - 1, None)
            i_next1 = idx_by_ym.get(ym_curr + 1, None)
            i_next2 = idx_by_ym.get(ym_curr + 2, None)

            def _d1(arr: np.ndarray) -> float:
                if i_prev1 is None or i_next1 is None:
                    return np.nan
                return float(arr[i_next1] - arr[i_prev1])

            def _d12(arr: np.ndarray) -> float:
                if i_prev1 is None or i_next1 is None or i_next2 is None:
                    return np.nan
                return float(0.5 * (arr[i_next1] + arr[i_next2]) - arr[i_prev1])

            def _d2(arr: np.ndarray) -> float:
                if i_prev1 is None or i_next2 is None:
                    return np.nan
                return float(arr[i_next2] - arr[i_prev1])

            out_records.append({
                "HYBAS_ID": int(hid),
                "year": int(yr_arr[i]),
                "month": int(mo_arr[i]),
                "ym_index": ym_curr,
                "n_grace_cells": int(len(rr)),
                "csr_twsa_mm": float(csr_ts[i]),
                "jpl_twsa_mm": float(jpl_ts[i]),
                "dtwsa_1m_csr_mm": _d1(csr_ts),
                "dtwsa_12m_csr_mm": _d12(csr_ts),
                "dtwsa_2m_csr_mm": _d2(csr_ts),
                "dtwsa_1m_jpl_mm": _d1(jpl_ts),
                "dtwsa_12m_jpl_mm": _d12(jpl_ts),
                "dtwsa_2m_jpl_mm": _d2(jpl_ts),
                "dtwsa_12m_ens_mm": _d12(ens_ts),
            })

    return pd.DataFrame(out_records)


# ==============================================================================
# 3. DAILY-TO-MONTHLY RAINFALL CONCENTRATION (C_mo & Gini_mo) FROM NESTED CARAVAN
# ==============================================================================
def compute_daily_gini_by_month(df_daily: pd.DataFrame, val_col: str) -> pd.Series:
    """
    Exact daily Lorenz Gini coefficient of precipitation within each (HYBAS_ID, year, month)
    across all D observed days in the month:
      Gini = sum_{i=1}^D (2*i - D - 1) * p_(i) / (D * sum_{i=1}^D p_(i))
    """
    df_s = df_daily.sort_values(["HYBAS_ID", "year", "month", val_col]).copy()
    grp = df_s.groupby(["HYBAS_ID", "year", "month"], sort=False)
    rank_i = grp.cumcount().values.astype(np.float64) + 1.0
    D = grp[val_col].transform("count").values.astype(np.float64)
    p_val = df_s[val_col].values.astype(np.float64)
    df_s["_w_num"] = (2.0 * rank_i - D - 1.0) * p_val

    agg = df_s.groupby(["HYBAS_ID", "year", "month"], sort=False).agg(
        w_num=("_w_num", "sum"),
        p_sum=(val_col, "sum"),
        n_days=(val_col, "count"),
        p_max1d=(val_col, "max"),
    )
    gini = np.where(agg["p_sum"].values > 1e-6, agg["w_num"].values / (agg["n_days"].values * agg["p_sum"].values), np.nan)
    agg["gini_mo"] = np.clip(gini, 0.0, 1.0)
    return agg.reset_index()


def build_lev05_monthly_precip_panel(nest_map: pd.DataFrame) -> pd.DataFrame:
    """
    Aggregate nested daily Caravan precipitation (1980-01 to 2024-12) to host Level-05 daily
    watershed precipitation (area-weighted across nested Caravan gauges), then compute monthly
    P_month, C_mo = P_max1d / P_month, Gini_mo, gauge-level mean C_mo_gauge, and 1980-2024
    calendar-month percentiles for antecedent 3-month P and current P_month.
    """
    c_dir = WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638"
    shards = sorted(c_dir.glob("part_*.parquet"))

    g_to_h = dict(zip(nest_map["gauge_id"], nest_map["HYBAS_ID"]))
    area_clean = pd.to_numeric(nest_map["area"], errors="coerce").fillna(100.0).clip(lower=1.0)
    g_to_w = dict(zip(nest_map["gauge_id"], area_clean))

    daily_chunks: List[pd.DataFrame] = []
    gauge_mo_chunks: List[pd.DataFrame] = []

    for sp in shards:
        df = pd.read_parquet(sp, columns=["gauge_id", "date", "p_mm_d"])
        df = df[(df["date"] >= "1980-01-01") & df["p_mm_d"].notna() & (df["p_mm_d"] >= 0.0)].copy()
        if df.empty:
            continue
        df["HYBAS_ID"] = df["gauge_id"].map(g_to_h)
        df = df.dropna(subset=["HYBAS_ID"]).copy()
        df["HYBAS_ID"] = df["HYBAS_ID"].astype(np.int64)
        df["w_area"] = df["gauge_id"].map(g_to_w).astype(np.float64)
        df["wp"] = df["p_mm_d"].astype(np.float64) * df["w_area"]

        # 1) Host-basin daily area-weighted sum components
        d_agg = df.groupby(["HYBAS_ID", "date"], sort=False).agg(
            wp_sum=("wp", "sum"),
            w_sum=("w_area", "sum"),
            n_gauges=("p_mm_d", "count"),
        ).reset_index()
        daily_chunks.append(d_agg)

        # 2) Gauge-level monthly C_mo_gauge (avoids spatial smoothing across large L05 polygons)
        df["year"] = df["date"].dt.year
        df["month"] = df["date"].dt.month
        g_mo = df.groupby(["HYBAS_ID", "gauge_id", "year", "month"], sort=False).agg(
            p_mo=("p_mm_d", "sum"),
            p_max1d=("p_mm_d", "max"),
            n_d=("p_mm_d", "count"),
        ).reset_index()
        g_mo = g_mo[(g_mo["n_d"] >= 28) & (g_mo["p_mo"] > 0.0)].copy()
        g_mo["c_mo_g"] = g_mo["p_max1d"] / g_mo["p_mo"]
        g_mo_b = g_mo.groupby(["HYBAS_ID", "year", "month"], sort=False).agg(
            c_mo_gauge_mean=("c_mo_g", "mean"),
            n_active_gauges=("c_mo_g", "count"),
        ).reset_index()
        gauge_mo_chunks.append(g_mo_b)

    # Combine across shards (a single Level-05 watershed can span multiple shards!)
    d_all = pd.concat(daily_chunks, ignore_index=True)
    d_basin = d_all.groupby(["HYBAS_ID", "date"], sort=False).agg(
        wp_sum=("wp_sum", "sum"),
        w_sum=("w_sum", "sum"),
        n_gauges=("n_gauges", "sum"),
    ).reset_index()
    d_basin["p_basin_d"] = d_basin["wp_sum"] / np.maximum(d_basin["w_sum"], 1e-9)
    d_basin["year"] = d_basin["date"].dt.year
    d_basin["month"] = d_basin["date"].dt.month

    mo_agg = compute_daily_gini_by_month(d_basin, "p_basin_d")
    mo_agg = mo_agg[mo_agg["n_days"] >= 28].copy()
    mo_agg = mo_agg.rename(columns={"p_sum": "p_month_mm"})
    mo_agg["c_mo"] = np.where(mo_agg["p_month_mm"] > 0.0, mo_agg["p_max1d"] / mo_agg["p_month_mm"], np.nan)

    g_all = pd.concat(gauge_mo_chunks, ignore_index=True)
    g_all["wc"] = g_all["c_mo_gauge_mean"] * g_all["n_active_gauges"]
    g_basin = g_all.groupby(["HYBAS_ID", "year", "month"], sort=False).agg(
        wc_sum=("wc", "sum"),
        n_active_gauges=("n_active_gauges", "sum"),
    ).reset_index()
    g_basin["c_mo_gauge"] = g_basin["wc_sum"] / np.maximum(g_basin["n_active_gauges"], 1)

    mo = mo_agg.merge(g_basin[["HYBAS_ID", "year", "month", "c_mo_gauge", "n_active_gauges"]], on=["HYBAS_ID", "year", "month"], how="left")
    mo["ym_index"] = mo["year"] * 12 + mo["month"]
    mo = mo.sort_values(["HYBAS_ID", "ym_index"]).reset_index(drop=True)

    # Compute exact contiguous antecedent 3-month precip (t-3, t-2, t-1) and lead precip (t+1, t+2)
    records_panel: List[pd.DataFrame] = []
    for hid, bdf in mo.groupby("HYBAS_ID", sort=False):
        bdf = bdf.set_index("ym_index").sort_index()
        full_idx = np.arange(int(bdf.index.min()), int(bdf.index.max()) + 1)
        bdf_re = bdf.reindex(full_idx)
        p_s = bdf_re["p_month_mm"]

        bdf_re["p_ant3m_mm"] = p_s.shift(1) + p_s.shift(2) + p_s.shift(3)
        bdf_re["p_lead1_mm"] = p_s.shift(-1)
        bdf_re["p_lead2_mm"] = p_s.shift(-2)

        bdf_valid = bdf_re.dropna(subset=["year", "month", "p_month_mm"]).copy()
        bdf_valid["HYBAS_ID"] = int(hid)
        bdf_valid["year"] = bdf_valid["year"].astype(int)
        bdf_valid["month"] = bdf_valid["month"].astype(int)

        # Within-(Basin x Calendar-Month) empirical percentiles across full 1980-2024 climatology
        bdf_valid["pmonth_pct"] = bdf_valid.groupby("month")["p_month_mm"].rank(pct=True, method="average")
        bdf_valid["ant3m_pct"] = bdf_valid.groupby("month")["p_ant3m_mm"].rank(pct=True, method="average")
        records_panel.append(bdf_valid.reset_index())

    return pd.concat(records_panel, ignore_index=True)


# ==============================================================================
# 4. JOINT WITHIN-(BASIN x CALENDAR-MONTH) FE PANEL REGRESSION (5-DEG CLUSTER SEs)
# ==============================================================================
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
    """
    Jointly absorbs (Basin x Calendar-Month) fixed effects across the full GRACE panel while
    estimating cell-specific daily rainfall concentration slopes (C_mo or Gini_mo) AND
    cell-specific volume & lead-month precip controls (P_month, log P_month, P_{t+1}, [P_{t+2}]),
    reporting 5-deg spatial-cluster robust standard errors and two-sided t-distribution P-values.
    """
    req = [y_col, conc_col, cell_col, fe_col, cluster_col, "HYBAS_ID"] + ctrl_cols
    sub = df[req].replace([np.inf, -np.inf], np.nan).dropna().copy()
    fe_cnt = sub.groupby(fe_col)[y_col].transform("count")
    sub = sub[fe_cnt >= 2].copy()
    if len(sub) < 200:
        return [], None

    cells = sorted([c for c in sub[cell_col].unique() if int((sub[cell_col] == c).sum()) >= 30])
    if not cells:
        return [], None
    sub = sub[sub[cell_col].isin(cells)].copy()
    fe_cnt2 = sub.groupby(fe_col)[y_col].transform("count")
    sub = sub[fe_cnt2 >= 2].copy()

    slope_names: List[str] = []
    other_names: List[str] = []

    for idx_c, cname in enumerate(cells):
        m_bool = (sub[cell_col] == cname).values
        mask = m_bool.astype(np.float64)
        c_sub = sub.loc[m_bool]

        sname = f"slp__{cname}"
        sub[sname] = (sub[conc_col].values - float(c_sub[conc_col].mean())) * mask
        slope_names.append(sname)

        if idx_c > 0:
            iname = f"int__{cname}"
            sub[iname] = mask
            other_names.append(iname)

        for vc in ctrl_cols:
            v_mean = float(c_sub[vc].mean())
            if float(c_sub[vc].std()) > 1e-7:
                vname = f"{vc}__{cname}"
                sub[vname] = (sub[vc].values - v_mean) * mask
                other_names.append(vname)

    x_names = slope_names + other_names
    all_num = [y_col] + x_names
    dm = sub[all_num] - sub.groupby(fe_col)[all_num].transform("mean")
    y = dm[y_col].values.astype(np.float64)
    X = dm[x_names].values.astype(np.float64)

    n_obs, k = X.shape
    n_fe = int(sub[fe_col].nunique())
    n_clust = int(sub[cluster_col].nunique())
    n_basins = int(sub["HYBAS_ID"].nunique())
    if n_clust < 10 or (n_obs - n_fe - k) < 30:
        return [], None

    XtX_inv = np.linalg.pinv(X.T @ X)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta

    clust_codes = pd.Categorical(sub[cluster_col]).codes
    clust_sums = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(clust_sums, clust_codes, X * resid[:, None])

    dof_resid = max(1, n_obs - n_fe - k)
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / dof_resid)
    cov_cr1 = c_adj * (XtX_inv @ (clust_sums.T @ clust_sums) @ XtX_inv)

    rows: List[Dict[str, Any]] = []
    c_to_j: Dict[str, int] = {}
    for j, cname in enumerate(cells):
        c_to_j[cname] = j
        b_val = float(beta[j])
        se_val = float(np.sqrt(max(cov_cr1[j, j], 1e-18)))
        t_val = b_val / se_val
        p_val = float(2.0 * stats.t.sf(abs(t_val), df=max(1, n_clust - 1)))
        c_sub = sub[sub[cell_col] == cname]
        rows.append({
            "y_metric": y_col,
            "conc_metric": conc_col,
            "regime_cell": cname,
            "n_cell_months": int(len(c_sub)),
            "n_panel_months": int(n_obs),
            "n_lev05_basins": int(n_basins),
            "n_clusters_5deg": int(n_clust),
            "cell_y_mean": round(float(c_sub[y_col].mean()), 5),
            "beta_conc": round(b_val, 5),
            "se_cluster": round(se_val, 5),
            "t_stat": round(t_val, 3),
            "p_value": p_val,
            "effect_per_0p20_conc": round(b_val * 0.20, 5),
        })

    wald = None
    if contrast_pair and contrast_pair[0] in c_to_j and contrast_pair[1] in c_to_j:
        i1, i0 = c_to_j[contrast_pair[0]], c_to_j[contrast_pair[1]]
        db = float(beta[i1] - beta[i0])
        vd = float(cov_cr1[i1, i1] + cov_cr1[i0, i0] - 2.0 * cov_cr1[i1, i0])
        sed = float(np.sqrt(max(vd, 1e-18)))
        td = db / sed
        pd_val = float(2.0 * stats.t.sf(abs(td), df=max(1, n_clust - 1)))
        wald = {
            "y_metric": y_col,
            "conc_metric": conc_col,
            "contrast": f"{contrast_pair[0]} minus {contrast_pair[1]}",
            "delta_beta": round(db, 5),
            "se_delta": round(sed, 5),
            "t_wald": round(td, 3),
            "p_wald": pd_val,
            "n_clusters_5deg": int(n_clust),
        }
    return rows, wald


def main() -> None:
    t0 = time.time()
    p2_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase2")
    p2_dir.mkdir(parents=True, exist_ok=True)

    print(">>> [Phase 2 - Script 04] Nesting 4,638 Caravan basins into BasinATLAS Level-05 watersheds ...")
    nest_map, ba_hosts = nest_caravan_into_lev05()
    print(f"    Matched {len(nest_map):,} Caravan basins into {len(ba_hosts):,} host BasinATLAS Level-05 watersheds.")

    print(">>> Extracting cos(lat)-weighted monthly CSR RL06.3 & JPL RL06.3 CRI GRACE TWSA (2002-04 to 2024-12) ...")
    grace_df = extract_grace_lev05_monthly(ba_hosts)
    print(f"    Extracted {len(grace_df):,} basin-month GRACE records.")

    print(">>> Aggregating daily nested Caravan precip to monthly P_month, C_mo, and Gini_mo ...")
    prec_df = build_lev05_monthly_precip_panel(nest_map)
    print(f"    Built {len(prec_df):,} historical Level-05 basin-month precip records.")

    # Merge GRACE + Nested Caravan Monthly Precip + Host BasinATLAS physical metadata
    ba_meta = ba_hosts.drop(columns=["geometry"]).copy()
    blat = (np.floor(pd.to_numeric(ba_meta["centroid_lat"], errors="coerce") / 5.0) * 5).fillna(0).astype(int)
    blon = (np.floor(pd.to_numeric(ba_meta["centroid_lon"], errors="coerce") / 5.0) * 5).fillna(0).astype(int)
    ba_meta["cluster_5deg"] = blat.astype(str) + "_" + blon.astype(str)

    panel = grace_df.merge(prec_df, on=["HYBAS_ID", "year", "month", "ym_index"], how="inner")
    panel = panel.merge(ba_meta, on="HYBAS_ID", how="left")

    # Require P_month >= 20 mm (eliminates dry-month 1/P division explosion; ZERO >=0 clamping on Delta_TWSA!)
    panel = panel[
        (panel["p_month_mm"] >= 20.0)
        & panel["p_ant3m_mm"].notna()
        & panel["p_lead1_mm"].notna()
        & panel["ant3m_pct"].notna()
        & panel["pmonth_pct"].notna()
    ].copy()

    # Unclamped terrestrial water storage retention efficiencies (Delta_TWSA / P_month, mm/mm)
    p_mo = panel["p_month_mm"].values.astype(np.float64)
    panel["y_ret_12m_csr"] = panel["dtwsa_12m_csr_mm"].values / p_mo
    panel["y_ret_12m_jpl"] = panel["dtwsa_12m_jpl_mm"].values / p_mo
    panel["y_ret_12m_ens"] = panel["dtwsa_12m_ens_mm"].values / p_mo
    panel["y_ret_1m_csr"] = panel["dtwsa_1m_csr_mm"].values / p_mo
    panel["y_ret_1m_jpl"] = panel["dtwsa_1m_jpl_mm"].values / p_mo
    panel["y_ret_2m_csr"] = panel["dtwsa_2m_csr_mm"].values / p_mo
    panel["y_ret_2m_jpl"] = panel["dtwsa_2m_jpl_mm"].values / p_mo

    # Flexible volume & lead-precip controls
    panel["ctrl_pmo"] = (p_mo - np.mean(p_mo)) / max(np.std(p_mo), 1e-6)
    panel["ctrl_log_pmo"] = np.log(p_mo)
    panel["ctrl_plead1"] = panel["p_lead1_mm"].values.astype(np.float64)
    panel["ctrl_plead2"] = panel["p_lead2_mm"].fillna(0.0).values.astype(np.float64)

    panel["fe_basin_month"] = panel["HYBAS_ID"].astype(str) + "_M" + panel["month"].astype(str).str.zfill(2)

    # Regime classifications:
    # 1) 4-way Antecedent (Drought ant3m <= P25 vs NonDrought > P25) x Current Volume (NonDeluge < P80 vs Deluge >= P80)
    ant_str = np.where(panel["ant3m_pct"] <= 0.25, "Drought_ant3m_le_P25", "NonDrought_ant3m_gt_P25")
    mag_str = np.where(
        panel["pmonth_pct"] < 0.50, "1_Light_lt_P50",
        np.where(panel["pmonth_pct"] < 0.80, "2_Moderate_P50_P80", "3_Deluge_ge_P80")
    )
    panel["mag3_cell"] = mag_str
    panel["joint_whiplash_cell"] = ant_str + "__" + np.where(panel["pmonth_pct"] >= 0.80, "Deluge_ge_P80", "NonDeluge_lt_P80")
    panel["joint_mag3_cell"] = ant_str + "__" + mag_str

    print(
        f"    Active GRACE x Caravan monthly panel (P_month >= 20 mm): {len(panel):,} basin-months across "
        f"{panel['HYBAS_ID'].nunique()} Level-05 basins ({panel['cluster_5deg'].nunique()} 5-deg clusters)."
    )

    f_panel = assert_safe_write(p2_dir / "phase2_grace_lev05_monthly_panel.parquet")
    panel.to_parquet(f_panel, index=False, compression="zstd")

    # Run Within-(Basin x Calendar-Month) FE regressions across CSR RL06.3 and JPL RL06.3 CRI
    reg_rows: List[Dict[str, Any]] = []
    wald_rows: List[Dict[str, Any]] = []

    y_specs = [
        ("y_ret_12m_csr", ["ctrl_pmo", "ctrl_log_pmo", "ctrl_plead1", "ctrl_plead2"]),
        ("y_ret_12m_jpl", ["ctrl_pmo", "ctrl_log_pmo", "ctrl_plead1", "ctrl_plead2"]),
        ("y_ret_12m_ens", ["ctrl_pmo", "ctrl_log_pmo", "ctrl_plead1", "ctrl_plead2"]),
        ("y_ret_1m_csr", ["ctrl_pmo", "ctrl_log_pmo", "ctrl_plead1"]),
        ("y_ret_1m_jpl", ["ctrl_pmo", "ctrl_log_pmo", "ctrl_plead1"]),
        ("y_ret_2m_csr", ["ctrl_pmo", "ctrl_log_pmo", "ctrl_plead1", "ctrl_plead2"]),
        ("y_ret_2m_jpl", ["ctrl_pmo", "ctrl_log_pmo", "ctrl_plead1", "ctrl_plead2"]),
    ]

    for ym, ctrls in y_specs:
        for conc in ["c_mo", "gini_mo", "c_mo_gauge"]:
            # Spec 1: Post-Drought Deluge vs Non-Deluge (2x2 Joint Whiplash Cell)
            r1, w1 = run_grace_fe_regression(
                panel, ym, conc, "joint_whiplash_cell", ctrls,
                contrast_pair=("Drought_ant3m_le_P25__Deluge_ge_P80", "Drought_ant3m_le_P25__NonDeluge_lt_P80"),
            )
            for r in r1:
                r["spec"] = "Joint_2x2_AntDrought_x_DelugeP80"
                reg_rows.append(r)
            if w1:
                w1["spec"] = "Joint_2x2_AntDrought_x_DelugeP80"
                wald_rows.append(w1)

            # Spec 2: 3-tier volume transition (Light <P50, Moderate P50-P80, Deluge >=P80)
            if ym in ("y_ret_12m_csr", "y_ret_12m_jpl", "y_ret_1m_csr", "y_ret_1m_jpl"):
                r2, w2 = run_grace_fe_regression(
                    panel, ym, conc, "mag3_cell", ctrls,
                    contrast_pair=("3_Deluge_ge_P80", "2_Moderate_P50_P80"),
                )
                for r in r2:
                    r["spec"] = "Pooled_Mag3_AllAntecedent"
                    reg_rows.append(r)
                if w2:
                    w2["spec"] = "Pooled_Mag3_AllAntecedent"
                    wald_rows.append(w2)

                r3, w3 = run_grace_fe_regression(
                    panel, ym, conc, "joint_mag3_cell", ctrls,
                    contrast_pair=("Drought_ant3m_le_P25__3_Deluge_ge_P80", "Drought_ant3m_le_P25__2_Moderate_P50_P80"),
                )
                for r in r3:
                    r["spec"] = "Joint_2x3_AntDrought_x_Mag3"
                    reg_rows.append(r)
                if w3:
                    w3["spec"] = "Joint_2x3_AntDrought_x_Mag3"
                    wald_rows.append(w3)

    reg_df = pd.DataFrame(reg_rows)
    wald_df = pd.DataFrame(wald_rows)

    for nm, dfo in [("reg_df", reg_df), ("wald_df", wald_df)]:
        nan_cnt = int(dfo.isna().sum().sum())
        if nan_cnt > 0:
            raise ValueError(f"[AUDIT FAILURE] {nm} has {nan_cnt} NaNs:\n{dfo.isna().sum()}")

    f_reg = assert_safe_write(p2_dir / "phase2_grace_macro_closure_regressions.csv")
    f_wld = assert_safe_write(p2_dir / "phase2_grace_macro_closure_wald_tests.csv")
    reg_df.to_csv(f_reg, index=False)
    wald_df.to_csv(f_wld, index=False)

    print("\n" + "=" * 142)
    print("1. GRACE CSR RL06.3 & JPL RL06.3 CRI MACRO-SCALE STORAGE RETENTION EFFICIENCY (POST-DROUGHT DELUGE MONTHS)")
    print("=" * 142)
    focus = reg_df[
        (reg_df["spec"] == "Joint_2x2_AntDrought_x_DelugeP80")
        & (reg_df["regime_cell"].isin(["Drought_ant3m_le_P25__Deluge_ge_P80", "Drought_ant3m_le_P25__NonDeluge_lt_P80"]))
    ]
    cols_show = [
        "y_metric", "conc_metric", "regime_cell", "n_cell_months", "n_lev05_basins",
        "n_clusters_5deg", "cell_y_mean", "beta_conc", "se_cluster", "t_stat", "p_value",
    ]
    print(focus[cols_show].to_string(index=False))

    print("\n" + "=" * 142)
    print("2. GRACE WALD PHASE-FLIP CONTRASTS (DELUGE vs MODERATE / NON-DELUGE)")
    print("=" * 142)
    print(wald_df.to_string(index=False))
    print("=" * 142)

    manifest = {
        "script": "src/04_phase2_grace_macro_closure.py",
        "elapsed_sec": round(time.time() - t0, 2),
        "n_caravan_nested": int(len(nest_map)),
        "n_lev05_basins": int(panel["HYBAS_ID"].nunique()),
        "n_clusters_5deg": int(panel["cluster_5deg"].nunique()),
        "zero_nan_verified": True,
        "outputs": {
            p.name: {
                "rows": int(len(dfo)),
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            }
            for p, dfo in [(f_panel, panel), (f_reg, reg_df), (f_wld, wald_df)]
        },
    }
    f_man = assert_safe_write(p2_dir / "phase2_script04_manifest.json")
    f_man.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[COMPLETED] Script 04 in {time.time() - t0:.1f}s | Zero NaNs verified | Manifest: {f_man}")


if __name__ == "__main__":
    main()
