#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 6A — Script 18: 6-Continent Global NOAA CPC Daily Gauge Precipitation (1979-2024)
and Australian Daily River Gauges (CAMELS-AUS v2) Expansion
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY (non-biological physical datasets only).
  3. ZERO biological or surface-flux-partitioning variables anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import concurrent.futures
import json
import subprocess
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

try:
    from numba import njit
except ImportError:
    def njit(fn=None, *args, **kwargs):
        return fn if callable(fn) else (lambda f: f)

warnings.filterwarnings("ignore", category=RuntimeWarning)
warnings.filterwarnings("ignore", category=UserWarning)

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")
READONLY_SPARSE_W = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz")
READONLY_CAMELSAUS_Q = Path("/mnt/e/nw_green_blue_rewetting/data/raw/caravan/camelsaus_v2_streamflow_mmd.parquet")
READONLY_CAMELSAUS_ATTR_DIR = Path("/mnt/e/nw_green_blue_rewetting/data/raw/caravan/attributes/camelsaus")
READONLY_CAMELSAUS_SHP = Path("/mnt/e/nw_green_blue_rewetting/data/raw/caravan/shapefiles/camelsaus/camelsaus_basin_shapes.shp")
READONLY_LEV06_GPKG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev06.gpkg")
READONLY_LEV06_ATTR = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev06_attrs.csv")


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


# ==============================================================================
# 1. PARALLEL IPv4 DOWNLOADER FOR CPC GLOBAL DAILY PRECIP (1979-2024) & GHCN_CAMS
# ==============================================================================
def download_single_nc(url: str, dst: Path, min_bytes: int = 10_000_000) -> Path:
    """Thread-safe curl download ONLY (never call netCDF4/HDF5 C-library inside worker threads!)."""
    assert_safe_write(dst)
    if dst.exists() and dst.stat().st_size >= min_bytes:
        return dst

    tmp_dst = assert_safe_write(dst.with_suffix(".nc.part"))
    cmd = [
        "curl", "-4", "-fSL", "-C", "-",
        "--retry", "5", "--retry-delay", "2", "--connect-timeout", "20",
        "-o", str(tmp_dst), url,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if tmp_dst.stat().st_size < min_bytes:
        raise RuntimeError(f"Downloaded file {tmp_dst.name} too small ({tmp_dst.stat().st_size} bytes)")
    tmp_dst.replace(dst)
    return dst


def ensure_cpc_and_ghcncams_cached(cpc_dir: Path) -> Tuple[List[Path], Path, Path]:
    assert_safe_write(cpc_dir).mkdir(parents=True, exist_ok=True)
    years = list(range(1979, 2025))
    tasks = [
        (f"https://downloads.psl.noaa.gov/Datasets/cpc_global_precip/precip.{yr}.nc", cpc_dir / f"precip.{yr}.nc", 15_000_000)
        for yr in years
    ]
    ghcn_path = cpc_dir / "ghcn_cams_air.mon.mean.nc"
    tasks.append(("https://downloads.psl.noaa.gov/Datasets/ghcncams/air.mon.mean.nc", ghcn_path, 40_000_000))

    aus_meta_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "camelsaus_v2_meta")
    aus_meta_dir.mkdir(parents=True, exist_ok=True)
    aus_master_csv = aus_meta_dir / "CAMELS_AUS_Attributes_MasterTable.csv"
    if not aus_master_csv.exists() or aus_master_csv.stat().st_size < 100_000:
        subprocess.run(
            [
                "curl", "-4", "-fSL", "--retry", "4",
                "-o", str(assert_safe_write(aus_master_csv)),
                "https://zenodo.org/api/records/14289037/files/CAMELS_AUS_Attributes%26Indices_MasterTable.csv/content",
            ],
            check=True,
        )

    need_dl = [t for t in tasks if not (t[1].exists() and t[1].stat().st_size >= t[2])]
    if need_dl:
        print(f"    [Download] Fetching {len(need_dl)} NOAA PSL global NetCDF archives via IPv4 curl (4 threads)...")
        t_dl = time.time()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            futs = {ex.submit(download_single_nc, u, d, mb): d.name for u, d, mb in need_dl}
            done_cnt = 0
            for fut in concurrent.futures.as_completed(futs):
                _ = fut.result()
                done_cnt += 1
                if done_cnt % 10 == 0 or done_cnt == len(need_dl):
                    print(f"      -> Downloaded {done_cnt}/{len(need_dl)} NetCDF archives ({time.time() - t_dl:.1f}s)")
    else:
        print(f"    [Cache Hit] All 46 CPC annual NetCDFs (1979-2024) + GHCN_CAMS monthly temperature already cached!")

    # Sequential main-thread NetCDF header verification (100% HDF5 thread-safe, re-downloads if any file truncated)
    for u, d, mb in tasks:
        try:
            with xr.open_dataset(d) as ds:
                _ = list(ds.dims)
        except Exception:
            d.unlink(missing_ok=True)
            download_single_nc(u, d, mb)
            with xr.open_dataset(d) as ds:
                _ = list(ds.dims)

    cpc_files = [cpc_dir / f"precip.{yr}.nc" for yr in years]
    return cpc_files, ghcn_path, aus_master_csv


# ==============================================================================
# 2. SPARSE MAPPING MATRICES ONTO 0.5-DEG GLOBAL GRID (-89.75..89.75 x -179.75..179.75)
# ==============================================================================
def build_lev05_and_aus_sparse_matrices(
    active_meta: pd.DataFrame,
    aus_meta: pd.DataFrame,
    cpc_sample_nc: Path,
) -> Tuple[sp.csr_matrix, sp.csr_matrix]:
    """
    Constructs land-renormalized sparse projection matrices from the standardized 0.5-deg
    global grid (360 lat ascending [-89.75..89.75] x 720 lon ascending [-179.75..179.75] = 259,200)
    onto:
      (a) All 4,241 active global BasinATLAS Level-05 watersheds (W_lev05: 4241 x 259200)
      (b) All 561 Australian CAMELS-AUS v2 river catchments (W_aus: 561 x 259200)
    """
    # Load static CPC land mask from sample annual file (any cell finite on >=50% of days)
    with xr.open_dataset(cpc_sample_nc) as ds:
        lats_raw = ds["lat"].values.astype(np.float64)
        lons_raw = ds["lon"].values.astype(np.float64)
        p_raw = ds["precip"].values  # (T, 360, 720)
        assert lats_raw[0] > lats_raw[-1], "Expected descending CPC lat!"
        assert abs(lons_raw[0] - 0.25) < 1e-4, "Expected [0.25..359.75] CPC lon!"
        p_std = np.roll(p_raw[:, ::-1, :], 360, axis=2)
        valid_frac = np.mean(np.isfinite(p_std) & (p_std >= 0.0), axis=0)
        land_mask_2d = valid_frac > 0.50

    lats_0p5 = np.linspace(-89.75, 89.75, 360)
    lons_0p5 = np.linspace(-179.75, 179.75, 720)
    lon_2d, lat_2d = np.meshgrid(lons_0p5, lats_0p5)
    land_flat = land_mask_2d.ravel()
    land_idx = np.where(land_flat)[0]

    # Precompute 3D unit-sphere coordinates of valid CPC land cells for nearest-land coastal fallback
    lat_r = np.deg2rad(lat_2d.ravel()[land_idx])
    lon_r = np.deg2rad(lon_2d.ravel()[land_idx])
    land_xyz = np.column_stack([np.cos(lat_r) * np.cos(lon_r), np.cos(lat_r) * np.sin(lon_r), np.sin(lat_r)])

    def nearest_land_flat_idx(qlat: np.ndarray, qlon: np.ndarray) -> np.ndarray:
        qlat_r = np.deg2rad(qlat)
        qlon_r = np.deg2rad(qlon)
        q_xyz = np.column_stack([np.cos(qlat_r) * np.cos(qlon_r), np.cos(qlat_r) * np.sin(qlon_r), np.sin(qlat_r)])
        best = np.argmax(q_xyz @ land_xyz.T, axis=1)
        return land_idx[best]

    # (a) Level-05 4,241 active watersheds from read-only W_0p5 (4734 x 259200)
    full_meta = pd.read_csv(READONLY_META_4734, usecols=["HYBAS_ID"])
    hid_to_row = {int(h): i for i, h in enumerate(full_meta["HYBAS_ID"].values)}
    active_rows = np.array([hid_to_row[int(h)] for h in active_meta["HYBAS_ID"].values], dtype=int)

    W_4734 = sp.load_npz(READONLY_SPARSE_W).tocsr()
    W_act = W_4734[active_rows, :].multiply(land_flat[None, :]).tocsr()
    row_sums = np.asarray(W_act.sum(axis=1)).ravel()
    miss_rows = np.where(row_sums <= 1e-8)[0]
    if len(miss_rows) > 0:
        fb_idx = nearest_land_flat_idx(
            active_meta["rep_lat"].values[miss_rows],
            active_meta["rep_lon"].values[miss_rows],
        )
        W_lil = W_act.tolil()
        for r_i, c_i in zip(miss_rows, fb_idx):
            W_lil[r_i, c_i] = 1.0
        W_act = W_lil.tocsr()
        row_sums = np.asarray(W_act.sum(axis=1)).ravel()
    W_lev05 = sp.diags(1.0 / row_sums) @ W_act

    # (b) CAMELS-AUS v2 (561 catchments): polygon weights for Caravan-shapefile basins + bilinear/nearest land fallback
    shp = gpd.read_file(READONLY_CAMELSAUS_SHP)
    shp["raw_id"] = shp["gauge_id"].astype(str).str.replace("camelsaus_", "", regex=False)
    shp_map = dict(zip(shp["raw_id"], shp["geometry"]))

    # Restrict grid points to Australia bounding box for fast polygon sjoin
    aus_mask_flat = (lat_2d.ravel() >= -45.0) & (lat_2d.ravel() <= -9.0) & (lon_2d.ravel() >= 112.0) & (lon_2d.ravel() <= 155.0) & land_flat
    aus_grid_idx = np.where(aus_mask_flat)[0]
    aus_pts = gpd.GeoDataFrame(
        {"flat_idx": aus_grid_idx, "cos_w": np.cos(np.deg2rad(lat_2d.ravel()[aus_grid_idx]))},
        geometry=gpd.points_from_xy(lon_2d.ravel()[aus_grid_idx], lat_2d.ravel()[aus_grid_idx]),
        crs="EPSG:4326",
    )
    poly_join = gpd.sjoin(aus_pts, shp[["raw_id", "geometry"]], how="inner", predicate="within")
    poly_cells: Dict[str, Tuple[np.ndarray, np.ndarray]] = {}
    for rid, grp in poly_join.groupby("raw_id"):
        poly_cells[str(rid)] = (grp["flat_idx"].values.astype(int), grp["cos_w"].values.astype(np.float64))

    rows_a, cols_a, vals_a = [], [], []
    for i_g, r in enumerate(aus_meta.itertuples(index=False)):
        sid = str(r.raw_id)
        if sid in poly_cells and len(poly_cells[sid][0]) > 0:
            c_arr, w_arr = poly_cells[sid]
            w_arr = w_arr / np.sum(w_arr)
            for c_i, w_i in zip(c_arr, w_arr):
                rows_a.append(i_g)
                cols_a.append(int(c_i))
                vals_a.append(float(w_i))
        else:
            # Bilinear interpolation over valid 0.5-deg CPC Australian land cells around catchment centroid
            clat = float(r.lat_use)
            clon = float(r.lon_use)
            j_hi = int(np.clip(np.searchsorted(lats_0p5, clat, side="right"), 1, 359))
            j_lo = j_hi - 1
            k_hi = int(np.clip(np.searchsorted(lons_0p5, clon, side="right"), 1, 719))
            k_lo = k_hi - 1
            wy = float(np.clip((clat - lats_0p5[j_lo]) / 0.5, 0.0, 1.0))
            wx = float(np.clip((clon - lons_0p5[k_lo]) / 0.5, 0.0, 1.0))
            cand = [
                (j_lo * 720 + k_lo, (1.0 - wy) * (1.0 - wx)),
                (j_lo * 720 + k_hi, (1.0 - wy) * wx),
                (j_hi * 720 + k_lo, wy * (1.0 - wx)),
                (j_hi * 720 + k_hi, wy * wx),
            ]
            cand_valid = [(idx_f, w_f) for idx_f, w_f in cand if land_flat[idx_f] and w_f > 0.0]
            if cand_valid:
                w_tot = sum(w_f for _, w_f in cand_valid)
                for idx_f, w_f in cand_valid:
                    rows_a.append(i_g)
                    cols_a.append(int(idx_f))
                    vals_a.append(float(w_f / w_tot))
            else:
                fb_c = int(nearest_land_flat_idx(np.array([clat]), np.array([clon]))[0])
                rows_a.append(i_g)
                cols_a.append(fb_c)
                vals_a.append(1.0)

    W_aus = sp.csr_matrix((vals_a, (rows_a, cols_a)), shape=(len(aus_meta), 259200))
    return W_lev05.tocsr(), W_aus.tocsr()


# ==============================================================================
# 3. NUMBA FAST KERNELS FOR HYDROGRAPH SEPARATION & NON-OVERLAPPING SPELL EXTRACTION
# ==============================================================================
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


@njit
def eckhardt_filter(q: np.ndarray, alpha: float = 0.98, bfi_max: float = 0.80) -> Tuple[np.ndarray, np.ndarray]:
    n = len(q)
    qb = np.zeros(n, dtype=np.float64)
    qb[0] = min(q[0], q[0] * bfi_max)
    denom = 1.0 - alpha * bfi_max
    c1 = (1.0 - bfi_max) * alpha / denom
    c2 = (1.0 - alpha) * bfi_max / denom
    for i in range(1, n):
        v = c1 * qb[i - 1] + c2 * q[i]
        qb[i] = 0.0 if v < 0.0 else (q[i] if v > q[i] else v)
    return np.maximum(0.0, q - qb), qb


@njit
def gini_1d(x_pos: np.ndarray) -> float:
    n = len(x_pos)
    xs = np.empty(n, dtype=np.float64)
    s = 0.0
    for i in range(n):
        v = x_pos[i] if x_pos[i] > 0.0 else 0.0
        xs[i] = v
        s += v
    if s <= 1e-8:
        return np.nan
    xs.sort()
    num = 0.0
    for i in range(n):
        num += (i + 1.0) * xs[i]
    return (2.0 * num) / (n * s) - (n + 1.0) / n


@njit
def compute_seasonal_pct_numba(doys: np.ndarray, series_val: np.ndarray, min_ref: int) -> np.ndarray:
    n = len(series_val)
    pct = np.full(n, np.nan, dtype=np.float64)
    for center in range(1, 367, 10):
        # Count ref and tgt
        n_ref = 0
        for i in range(n):
            v = series_val[i]
            if np.isfinite(v):
                d = abs(doys[i] - center)
                if 366 - d < d:
                    d = 366 - d
                if d <= 30:
                    n_ref += 1
        if n_ref < min_ref:
            continue
        ref_arr = np.empty(n_ref, dtype=np.float64)
        k = 0
        for i in range(n):
            v = series_val[i]
            if np.isfinite(v):
                d = abs(doys[i] - center)
                if 366 - d < d:
                    d = 366 - d
                if d <= 30:
                    ref_arr[k] = v
                    k += 1
        ref_arr.sort()
        inv_n = 1.0 / float(n_ref)
        for i in range(n):
            v = series_val[i]
            if np.isfinite(v):
                d = abs(doys[i] - center)
                if 366 - d < d:
                    d = 366 - d
                if d <= 5:
                    # right searchsorted
                    lo = 0
                    hi = n_ref
                    while lo < hi:
                        mid = (lo + hi) // 2
                        if v < ref_arr[mid]:
                            hi = mid
                        else:
                            lo = mid + 1
                    pct[i] = float(lo) * inv_n
    return pct


@njit
def extract_met_15d_spells_single_basin(
    p_daily: np.ndarray,
    t2m_daily: np.ndarray,
    doys: np.ndarray,
    min_sep_days: int = 34,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Exact Phase 1 meteorological 15-day peak-anchored non-overlapping wet-spell extractor
    for a single Level-05 watershed across 1979-2024 (16,802 days).
    Returns:
      idx_out : 1D int64 onset indices
      metrics : 2D float64 (M, 10) -> [p15, pmax1d, c15_1d, c15_2d, gini15, n_wet_days, ptail, ant90, ant90_pct, fwd15_pct]
    """
    n = len(p_daily)
    p_clean = np.empty(n, dtype=np.float64)
    valid_p = np.zeros(n, dtype=np.bool_)
    for i in range(n):
        if np.isfinite(p_daily[i]) and p_daily[i] >= 0.0:
            p_clean[i] = p_daily[i]
            valid_p[i] = True
        else:
            p_clean[i] = 0.0

    csum = np.empty(n + 1, dtype=np.float64)
    csum[0] = 0.0
    for i in range(n):
        csum[i + 1] = csum[i] + p_clean[i]

    ant90 = np.full(n, np.nan, dtype=np.float64)
    fwd15 = np.full(n, np.nan, dtype=np.float64)
    fwd15_ge10 = np.full(n, np.nan, dtype=np.float64)
    tail18 = np.full(n, np.nan, dtype=np.float64)

    for t in range(95, n - 36):
        ant90[t] = csum[t - 1] - csum[t - 91]
        f15 = csum[t + 15] - csum[t]
        fwd15[t] = f15
        if f15 >= 10.0:
            fwd15_ge10[t] = f15
        tail18[t] = csum[t + 34] - csum[t + 15]

    ant90_pct = compute_seasonal_pct_numba(doys, ant90, 40)
    fwd15_pct = compute_seasonal_pct_numba(doys, fwd15_ge10, 30)

    elig = np.zeros(n, dtype=np.bool_)
    n_cand = 0
    for t in range(95, n - 36):
        if not valid_p[t] or p_clean[t] < 1.0 or fwd15[t] < 20.0:
            continue
        if not np.isfinite(ant90_pct[t]) or not np.isfinite(fwd15_pct[t]):
            continue
        lim_tail = 15.0 if 15.0 < 0.25 * fwd15[t] else 0.25 * fwd15[t]
        if tail18[t] > lim_tail:
            continue
        # Liquid precipitation check (spell mean T2m > 1.5 C if T2m finite)
        t_sum = 0.0
        t_cnt = 0
        for j in range(t - 5, t + 18):
            if np.isfinite(t2m_daily[j]):
                t_sum += t2m_daily[j]
                t_cnt += 1
        if t_cnt > 0 and (t_sum / float(t_cnt)) <= 1.5:
            continue
        elig[t] = True
        n_cand += 1

    if n_cand == 0:
        return np.empty(0, dtype=np.int64), np.empty((0, 10), dtype=np.float64)

    cand_idx = np.empty(n_cand, dtype=np.int64)
    cand_val = np.empty(n_cand, dtype=np.float64)
    k = 0
    for t in range(95, n - 36):
        if elig[t]:
            cand_idx[k] = t
            cand_val[k] = -fwd15[t]  # negative for ascending argsort -> descending P15
            k += 1

    order = np.argsort(cand_val)
    occupied = np.zeros(n, dtype=np.bool_)
    chosen_tmp = np.empty(n_cand, dtype=np.int64)
    m_sel = 0
    for ii in range(n_cand):
        idx = cand_idx[order[ii]]
        if occupied[idx]:
            continue
        chosen_tmp[m_sel] = idx
        m_sel += 1
        lo = idx - min_sep_days + 1
        if lo < 0:
            lo = 0
        hi = idx + min_sep_days
        if hi > n:
            hi = n
        for j in range(lo, hi):
            occupied[j] = True

    chosen = chosen_tmp[:m_sel].copy()
    chosen.sort()

    out_m = np.empty((m_sel, 10), dtype=np.float64)
    for ii in range(m_sel):
        t = chosen[ii]
        p15 = fwd15[t]
        p_win = p_clean[t : t + 15]
        pmax1 = 0.0
        pmax2 = 0.0
        n_wet = 0.0
        for j in range(15):
            v = p_win[j]
            if v >= 1.0:
                n_wet += 1.0
            if v > pmax1:
                pmax2 = pmax1
                pmax1 = v
            elif v > pmax2:
                pmax2 = v
        out_m[ii, 0] = p15
        out_m[ii, 1] = pmax1
        out_m[ii, 2] = pmax1 / p15
        out_m[ii, 3] = (pmax1 + pmax2) / p15
        out_m[ii, 4] = gini_1d(p_win)
        out_m[ii, 5] = n_wet
        out_m[ii, 6] = tail18[t]
        out_m[ii, 7] = ant90[t]
        out_m[ii, 8] = ant90_pct[t]
        out_m[ii, 9] = fwd15_pct[t]

    return chosen, out_m


# ==============================================================================
# 4. STREAM 46 YEARS OF CPC + GHCN_CAMS ONTO 4,241 LEVEL-05 BASINS & 561 AUS GAUGES
# ==============================================================================
def project_cpc_and_ghcncams_1979_2024(
    cpc_files: List[Path],
    ghcn_path: Path,
    W_lev05: sp.csr_matrix,
    W_aus: sp.csr_matrix,
    active_meta: pd.DataFrame,
    aus_meta: pd.DataFrame,
) -> Tuple[np.ndarray, pd.DatetimeIndex, np.ndarray, np.ndarray, np.ndarray]:
    """
    Streams 1979-2024 CPC daily 0.5-deg NetCDFs once, projecting dynamically with
    day-by-day valid-cell weight renormalization onto:
      - P_lev05_daily : float32 (T_days, 4241)
      - P_aus_daily   : float32 (T_days, 561)
    and extracts GHCN_CAMS monthly 2m air temperature (1979-2024) onto both domains!
    """
    npz_cache = assert_safe_write(WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_and_aus_daily_1979_2024.npz")
    npz_cache.parent.mkdir(parents=True, exist_ok=True)

    if npz_cache.exists() and npz_cache.stat().st_size > 50_000_000:
        print(f"    [Cache Hit] Loading pre-projected 1979-2024 daily CPC matrices from {npz_cache.name}...")
        z = np.load(npz_cache, allow_pickle=False)
        dates = pd.to_datetime(z["dates_int64"])
        return (
            z["p_lev05_daily"],
            dates,
            z["t2m_lev05_monthly"],
            z["p_aus_daily"],
            z["t2m_aus_monthly"],
        )

    print("    [Projection] Streaming 46 annual CPC Global 0.5-deg NetCDFs (1979-2024) onto 4,241 Level-05 basins & 561 CAMELS-AUS gauges...")
    WT_lev = W_lev05.T.tocsr()  # (259200, 4241)
    WT_aus = W_aus.T.tocsr()    # (259200, 561)

    p_lev_list: List[np.ndarray] = []
    p_aus_list: List[np.ndarray] = []
    date_list: List[pd.DatetimeIndex] = []

    t0 = time.time()
    for idx_f, nc_p in enumerate(cpc_files):
        with xr.open_dataset(nc_p) as ds:
            t_idx = pd.to_datetime(ds["time"].values)
            arr_raw = ds["precip"].values  # (T_yr, 360, 720), lat: 89.75..-89.75, lon: 0.25..359.75
            # Align to ascending lat [-89.75..89.75] and ascending lon [-179.75..179.75]
            arr_std = np.roll(arr_raw[:, ::-1, :], 360, axis=2)
            T_yr = arr_std.shape[0]
            flat = arr_std.reshape(T_yr, -1)
            fin = np.isfinite(flat) & (flat >= 0.0) & (flat < 2500.0)
            val = np.where(fin, flat, 0.0).astype(np.float32)
            fin_f = fin.astype(np.float32)

            num_lev = val @ WT_lev
            den_lev = fin_f @ WT_lev
            p_lev_yr = np.where(den_lev > 0.05, num_lev / np.maximum(den_lev, 1e-6), np.nan).astype(np.float32)

            num_aus = val @ WT_aus
            den_aus = fin_f @ WT_aus
            p_aus_yr = np.where(den_aus > 0.05, num_aus / np.maximum(den_aus, 1e-6), np.nan).astype(np.float32)

            p_lev_list.append(p_lev_yr)
            p_aus_list.append(p_aus_yr)
            date_list.append(t_idx)

        if (idx_f + 1) % 10 == 0 or (idx_f + 1) == len(cpc_files):
            print(f"      -> Projected {idx_f + 1}/{len(cpc_files)} years ({time.time() - t0:.1f}s)")

    p_lev05_daily = np.vstack(p_lev_list)
    p_aus_daily = np.vstack(p_aus_list)
    all_dates = pd.DatetimeIndex(np.concatenate([d.values for d in date_list]))

    # Project GHCN_CAMS monthly 0.5-deg global land 2m temperature (1979-01 to 2024-12 -> 552 months)
    print("    [Projection] Extracting GHCN_CAMS 0.5-deg monthly 2m air temperature (1979-2024)...")
    with xr.open_dataset(ghcn_path) as ds_t:
        t_times = pd.to_datetime(ds_t["time"].values)
        mask_79_24 = (t_times.year >= 1979) & (t_times.year <= 2024)
        sub_times = t_times[mask_79_24]
        lats_t = ds_t["lat"].values
        lons_t = ds_t["lon"].values
        air_k = ds_t["air"].isel(time=np.where(mask_79_24)[0]).values.astype(np.float64)
        # Convert Kelvin -> Celsius if mean > 150
        if np.nanmean(air_k) > 150.0:
            air_c = air_k - 273.15
        else:
            air_c = air_k
        if lats_t[0] > lats_t[-1]:
            air_c = air_c[:, ::-1, :]
        if lons_t[0] >= 0.0 and lons_t[-1] > 185.0:
            air_c = np.roll(air_c, 360, axis=2)

        flat_t = air_c.reshape(len(sub_times), -1)
        fin_t = np.isfinite(flat_t) & (flat_t > -90.0) & (flat_t < 70.0)
        val_t = np.where(fin_t, flat_t, 0.0).astype(np.float32)
        fin_tf = fin_t.astype(np.float32)

        # Map onto canonical 552 months (1979-01..2024-12)
        t2m_lev05_monthly = np.full((552, W_lev05.shape[0]), np.nan, dtype=np.float32)
        t2m_aus_monthly = np.full((552, W_aus.shape[0]), np.nan, dtype=np.float32)

        num_tl = val_t @ WT_lev
        den_tl = fin_tf @ WT_lev
        proj_tl = np.where(den_tl > 0.05, num_tl / np.maximum(den_tl, 1e-6), np.nan)

        num_ta = val_t @ WT_aus
        den_ta = fin_tf @ WT_aus
        proj_ta = np.where(den_ta > 0.05, num_ta / np.maximum(den_ta, 1e-6), np.nan)

        for ii, dt_m in enumerate(sub_times):
            m_idx = (dt_m.year - 1979) * 12 + (dt_m.month - 1)
            if 0 <= m_idx < 552:
                t2m_lev05_monthly[m_idx, :] = proj_tl[ii, :]
                t2m_aus_monthly[m_idx, :] = proj_ta[ii, :]

        # Fill any trailing month in 2024 if GHCN_CAMS lags by 1 month using basin calendar-month climatology
        for m_cal in range(12):
            rows_m = np.arange(m_cal, 552, 12)
            clim_l = np.nanmean(t2m_lev05_monthly[rows_m, :], axis=0)
            clim_a = np.nanmean(t2m_aus_monthly[rows_m, :], axis=0)
            for r_m in rows_m:
                miss_l = ~np.isfinite(t2m_lev05_monthly[r_m, :])
                if np.any(miss_l):
                    t2m_lev05_monthly[r_m, miss_l] = clim_l[miss_l]
                miss_a = ~np.isfinite(t2m_aus_monthly[r_m, :])
                if np.any(miss_a):
                    t2m_aus_monthly[r_m, miss_a] = clim_a[miss_a]

    np.savez_compressed(
        npz_cache,
        hybas_ids=active_meta["HYBAS_ID"].values.astype(np.int64),
        aus_raw_ids=aus_meta["raw_id"].astype(str).values.astype("U32"),
        dates_int64=all_dates.values.astype("datetime64[ns]").astype(np.int64),
        p_lev05_daily=p_lev05_daily,
        t2m_lev05_monthly=t2m_lev05_monthly,
        p_aus_daily=p_aus_daily,
        t2m_aus_monthly=t2m_aus_monthly,
    )
    print(f"    [Saved] Compressed daily matrix cache -> {npz_cache} ({npz_cache.stat().st_size / 1e6:.1f} MB)")
    return p_lev05_daily, all_dates, t2m_lev05_monthly, p_aus_daily, t2m_aus_monthly


# ==============================================================================
# 5. BUILD LEVEL-05 MONTHLY PANEL & 6-CONTINENT 15-DAY WET-SPELL LEDGER (1979-2024)
# ==============================================================================
@njit
def compute_monthly_metrics_all_basins(
    p_daily: np.ndarray,
    ym_idx_per_day: np.ndarray,
    n_months: int = 552,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Fast single-pass computation across (T_days, N_basins) for 552 months (1979-01..2024-12):
      p_month_mm, p_max1d_mm, c_mo, gini_mo, n_wet_days_mo, n_valid_days_mo
    """
    T, B = p_daily.shape
    p_sum = np.zeros((n_months, B), dtype=np.float32)
    p_max = np.zeros((n_months, B), dtype=np.float32)
    c_mo = np.full((n_months, B), np.nan, dtype=np.float32)
    g_mo = np.full((n_months, B), np.nan, dtype=np.float32)
    n_wet = np.zeros((n_months, B), dtype=np.int16)
    n_val = np.zeros((n_months, B), dtype=np.int16)

    # Group day ranges per month (contiguous chronological dates)
    m_start = np.full(n_months, -1, dtype=np.int32)
    m_end = np.full(n_months, -1, dtype=np.int32)
    for t in range(T):
        m = ym_idx_per_day[t]
        if 0 <= m < n_months:
            if m_start[m] == -1:
                m_start[m] = t
            m_end[m] = t + 1

    buf = np.empty(35, dtype=np.float64)
    for m in range(n_months):
        t0 = m_start[m]
        t1 = m_end[m]
        if t0 < 0:
            continue
        for b in range(B):
            s = 0.0
            mx = 0.0
            nw = 0
            nv = 0
            for t in range(t0, t1):
                v = p_daily[t, b]
                if np.isfinite(v) and v >= 0.0:
                    s += v
                    if v > mx:
                        mx = v
                    if v >= 1.0:
                        nw += 1
                    buf[nv] = v
                    nv += 1
            p_sum[m, b] = s
            p_max[m, b] = mx
            n_wet[m, b] = nw
            n_val[m, b] = nv
            if nv >= 25 and s >= 5.0:
                c_mo[m, b] = mx / s
                g_mo[m, b] = gini_1d(buf[:nv])

    return p_sum, p_max, c_mo, g_mo, n_wet, n_val


def build_lev05_monthly_and_15d_panels(
    p_lev05_daily: np.ndarray,
    dates: pd.DatetimeIndex,
    t2m_lev05_monthly: np.ndarray,
    active_meta: pd.DataFrame,
) -> Tuple[Path, Path, pd.DataFrame]:
    proc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "processed")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase6_upgrade")
    out_dir.mkdir(parents=True, exist_ok=True)

    years = dates.year.values.astype(np.int32)
    months = dates.month.values.astype(np.int32)
    doys = dates.dayofyear.values.astype(np.int32)
    ym_idx = ((years - 1979) * 12 + (months - 1)).astype(np.int32)

    print("    [Level-05 Monthly] Computing 1979-2024 monthly sub-monthly concentration (C_mo, Gini_mo) across 4,241 watersheds...")
    t_m = time.time()
    p_sum, p_max, c_mo, g_mo, n_wet, n_val = compute_monthly_metrics_all_basins(p_lev05_daily, ym_idx, 552)

    B = len(active_meta)
    M = 552
    m_grid, b_grid = np.meshgrid(np.arange(M, dtype=np.int32), np.arange(B, dtype=np.int32), indexing="ij")
    yr_col = (1979 + (m_grid // 12)).ravel()
    mo_col = (1 + (m_grid % 12)).ravel()
    ym_int_col = (yr_col * 12 + mo_col).astype(np.int32)

    df_mo = pd.DataFrame({
        "HYBAS_ID": active_meta["HYBAS_ID"].values[b_grid.ravel()].astype(np.int64),
        "year": yr_col.astype(np.int16),
        "month": mo_col.astype(np.int8),
        "ym_int": ym_int_col,
        "p_month_mm": p_sum.ravel(),
        "p_max1d_mm": p_max.ravel(),
        "c_mo": c_mo.ravel(),
        "gini_mo": g_mo.ravel(),
        "n_wet_days_mo": n_wet.ravel(),
        "n_valid_days": n_val.ravel(),
        "t2m_c": t2m_lev05_monthly.ravel(),
    })
    mo_pq = assert_safe_write(proc_dir / "phase6_cpc_lev05_monthly_1979_2024.parquet")
    df_mo.to_parquet(mo_pq, index=False)
    print(f"      -> Saved {len(df_mo):,} basin-months to {mo_pq.name} ({time.time() - t_m:.1f}s)")

    print("    [Level-05 15d Spells] Extracting 1979-2024 peak-anchored non-overlapping 15-day wet spells across 4,241 global watersheds...")
    t_ev = time.time()
    # Map monthly T2m to daily per basin
    t2m_daily_mat = t2m_lev05_monthly[ym_idx, :]  # (T_days, 4241)

    hids = active_meta["HYBAS_ID"].values.astype(np.int64)
    conts = active_meta["continent"].astype(str).values
    arids = active_meta["aridity_zone"].astype(str).values
    rlats = active_meta["rep_lat"].values.astype(np.float32)
    rlons = active_meta["rep_lon"].values.astype(np.float32)
    clusts = active_meta["cluster_5deg"].astype(str).values

    ev_chunks: List[pd.DataFrame] = []
    for b in range(B):
        chosen, mat = extract_met_15d_spells_single_basin(
            p_lev05_daily[:, b].astype(np.float64),
            t2m_daily_mat[:, b].astype(np.float64),
            doys,
            34,
        )
        if len(chosen) == 0:
            continue
        t_sp = np.array([float(np.nanmean(t2m_daily_mat[idx : idx + 15, b])) for idx in chosen], dtype=np.float32)
        mos = months[chosen]
        seas = ((mos % 12) // 3).astype(np.int8)
        ev_chunks.append(pd.DataFrame({
            "HYBAS_ID": np.full(len(chosen), hids[b], dtype=np.int64),
            "continent": conts[b],
            "aridity_zone": arids[b],
            "rep_lat": np.full(len(chosen), rlats[b], dtype=np.float32),
            "rep_lon": np.full(len(chosen), rlons[b], dtype=np.float32),
            "cluster_5deg": clusts[b],
            "onset_day_idx": chosen.astype(np.int32),
            "year": years[chosen].astype(np.int16),
            "month": mos.astype(np.int8),
            "season": seas,
            "doy": doys[chosen].astype(np.int16),
            "p15_mm": mat[:, 0].astype(np.float32),
            "p_max1d_mm": mat[:, 1].astype(np.float32),
            "c15_1d": mat[:, 2].astype(np.float32),
            "c15_2d": mat[:, 3].astype(np.float32),
            "gini15": mat[:, 4].astype(np.float32),
            "n_wet_days_15d": mat[:, 5].astype(np.float32),
            "ptail_mm": mat[:, 6].astype(np.float32),
            "ant90_mm": mat[:, 7].astype(np.float32),
            "ant90_pct": mat[:, 8].astype(np.float32),
            "fwd15_pct": mat[:, 9].astype(np.float32),
            "t2m_spell_c": t_sp,
        }))

    df_ev = pd.concat(ev_chunks, ignore_index=True)
    ev_pq = assert_safe_write(proc_dir / "phase6_cpc_lev05_15d_events_1979_2024.parquet")
    df_ev.to_parquet(ev_pq, index=False)
    print(f"      -> Extracted {len(df_ev):,} non-overlapping 15-day spells across {df_ev['HYBAS_ID'].nunique():,} watersheds ({time.time() - t_ev:.1f}s)")

    # Continental summary table (6 inhabited continents!)
    dd_mask = (df_ev["ant90_pct"] <= 0.25) & (df_ev["fwd15_pct"] >= 0.80)
    cont_rows = []
    for c_name, grp in df_ev.groupby("continent", sort=True):
        dd_g = grp[(grp["ant90_pct"] <= 0.25) & (grp["fwd15_pct"] >= 0.80)]
        cont_rows.append({
            "continent": c_name,
            "n_active_watersheds": int(grp["HYBAS_ID"].nunique()),
            "n_clusters_5deg": int(grp["cluster_5deg"].nunique()),
            "n_total_15d_spells": int(len(grp)),
            "n_post_drought_deluges": int(len(dd_g)),
            "median_p15_mm": round(float(grp["p15_mm"].median()), 2),
            "mean_drought_deluge_c15_1d": round(float(dd_g["c15_1d"].mean()), 4),
            "share_drought_deluge_c15_ge_0p40": round(float((dd_g["c15_1d"] >= 0.40).mean()), 4),
            "mean_drought_deluge_n_wet_days": round(float(dd_g["n_wet_days_15d"].mean()), 3),
        })
    dd_all = df_ev[dd_mask]
    cont_rows.append({
        "continent": "GLOBAL_6_CONTINENTS",
        "n_active_watersheds": int(df_ev["HYBAS_ID"].nunique()),
        "n_clusters_5deg": int(df_ev["cluster_5deg"].nunique()),
        "n_total_15d_spells": int(len(df_ev)),
        "n_post_drought_deluges": int(len(dd_all)),
        "median_p15_mm": round(float(df_ev["p15_mm"].median()), 2),
        "mean_drought_deluge_c15_1d": round(float(dd_all["c15_1d"].mean()), 4),
        "share_drought_deluge_c15_ge_0p40": round(float((dd_all["c15_1d"] >= 0.40).mean()), 4),
        "mean_drought_deluge_n_wet_days": round(float(dd_all["n_wet_days_15d"].mean()), 3),
    })
    cont_df = pd.DataFrame(cont_rows)
    cont_df.to_csv(assert_safe_write(out_dir / "phase6a_cpc_6continent_spell_summary.csv"), index=False)
    return mo_pq, ev_pq, cont_df


# ==============================================================================
# 6. CAMELS-AUS v2 DAILY HYDROLOGY INTEGRATION & EXPANDED GLOBAL RIVER FE AUDIT
# ==============================================================================
def prepare_camelsaus_physical_metadata(aus_master_csv: Path) -> pd.DataFrame:
    """
    Assembles strictly non-biological physical coordinates and hydrogeological attributes
    across all 561 CAMELS-AUS v2 river gauges by merging:
      - CAMELS-AUS v2 outlet/centroid coordinates & drainage area
      - Caravan CAMELS-AUS physical attributes (where overlapping)
      - BasinATLAS v10 Level-06 spatial join & physical attributes
    """
    aus_q = pd.read_parquet(READONLY_CAMELSAUS_Q, columns=["year"])
    q_cols = [c for c in pd.read_parquet(READONLY_CAMELSAUS_Q).columns if c not in ("year", "month", "day")]
    del aus_q

    m_v2 = pd.read_csv(
        aus_master_csv,
        usecols=["station_id", "station_name", "lat_outlet", "long_outlet", "lat_centroid", "long_centroid", "catchment_area"],
    )
    m_v2["raw_id"] = m_v2["station_id"].astype(str).str.strip()
    m_v2 = m_v2[m_v2["raw_id"].isin(set(q_cols))].drop_duplicates("raw_id").copy()

    # Order identically to q_cols
    m_v2 = pd.DataFrame({"raw_id": [str(c) for c in q_cols]}).merge(m_v2, on="raw_id", how="left")
    m_v2["gauge_lat"] = pd.to_numeric(m_v2["lat_outlet"], errors="coerce")
    m_v2["gauge_lon"] = pd.to_numeric(m_v2["long_outlet"], errors="coerce")
    m_v2["lat_use"] = pd.to_numeric(m_v2["lat_centroid"], errors="coerce").fillna(m_v2["gauge_lat"])
    m_v2["lon_use"] = pd.to_numeric(m_v2["long_centroid"], errors="coerce").fillna(m_v2["gauge_lon"])
    m_v2["area"] = pd.to_numeric(m_v2["catchment_area"], errors="coerce")
    m_v2["station_id"] = "camelsaus_" + m_v2["raw_id"]
    m_v2["gauge_name"] = m_v2["station_name"].fillna(m_v2["raw_id"]).astype(str)
    m_v2["country"] = "Australia"
    m_v2["subdataset"] = "camelsaus"

    # Spatial join onto BasinATLAS Level-06 physical attributes
    lev06_gdf = gpd.read_file(READONLY_LEV06_GPKG, columns=["HYBAS_ID", "geometry"])
    lev06_gdf["HYBAS_ID"] = lev06_gdf["HYBAS_ID"].astype(np.int64)
    pts = gpd.GeoDataFrame(m_v2[["raw_id", "gauge_lon", "gauge_lat"]], geometry=gpd.points_from_xy(m_v2["gauge_lon"], m_v2["gauge_lat"]), crs="EPSG:4326")
    sj = gpd.sjoin(pts, lev06_gdf, how="left", predicate="within")
    sj = sj[~sj.index.duplicated(keep="first")].copy()
    miss = sj["HYBAS_ID"].isna()
    if miss.any():
        near = gpd.sjoin_nearest(pts.loc[miss], lev06_gdf, how="left", max_distance=0.5)
        near = near[~near.index.duplicated(keep="first")]
        sj.loc[miss, "HYBAS_ID"] = near["HYBAS_ID"].values
    m_v2["HYBAS_LEV06"] = sj["HYBAS_ID"].fillna(-1).astype(np.int64)

    lev06_phys_cols = [
        "HYBAS_ID", "dor_pc_pva", "ire_pc_sse", "crp_pc_sse", "kar_pc_sse",
        "slp_dg_sav", "ari_ix_sav", "gwt_cm_sav", "cly_pc_sav", "snd_pc_sav", "slt_pc_sav", "snw_pc_syr",
    ]
    avail_l6 = [c for c in lev06_phys_cols if c in pd.read_csv(READONLY_LEV06_ATTR, nrows=1).columns]
    l6_attr = pd.read_csv(READONLY_LEV06_ATTR, usecols=avail_l6)
    l6_attr["HYBAS_ID"] = l6_attr["HYBAS_ID"].astype(np.int64)
    m_v2 = m_v2.merge(l6_attr, left_on="HYBAS_LEV06", right_on="HYBAS_ID", how="left")

    # Fill/enrich soil texture & water-table depth from Caravan attributes_hydroatlas_camelsaus.csv where overlapping
    car_ha_p = READONLY_CAMELSAUS_ATTR_DIR / "attributes_hydroatlas_camelsaus.csv"
    if car_ha_p.exists():
        want_ha = ["gauge_id", "gwt_cm_sav", "cly_pc_sav", "snd_pc_sav", "slt_pc_sav", "kar_pc_sse", "slp_dg_sav", "dor_pc_pva", "ari_ix_sav"]
        avail_ha = [c for c in want_ha if c in pd.read_csv(car_ha_p, nrows=1).columns]
        car_ha = pd.read_csv(car_ha_p, usecols=avail_ha)
        m_v2 = m_v2.merge(car_ha, left_on="station_id", right_on="gauge_id", how="left", suffixes=("", "_car"))
        for col_b in ["gwt_cm_sav", "cly_pc_sav", "snd_pc_sav", "slt_pc_sav", "kar_pc_sse", "slp_dg_sav", "dor_pc_pva", "ari_ix_sav"]:
            if col_b not in m_v2.columns and f"{col_b}_car" in m_v2.columns:
                m_v2[col_b] = m_v2[f"{col_b}_car"]
            elif col_b in m_v2.columns and f"{col_b}_car" in m_v2.columns:
                m_v2[col_b] = m_v2[col_b].fillna(m_v2[f"{col_b}_car"])

    # Standardized 5x5-deg spatial cluster ID matching locked Phase 1 convention!
    t1_sample = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier1_4638_anchored_events.parquet",
        columns=["gauge_lat", "gauge_lon", "cluster_5deg"],
    ).drop_duplicates("cluster_5deg").head(5)
    sample_cl = str(t1_sample["cluster_5deg"].iloc[0])
    lat_b = (np.floor(m_v2["gauge_lat"].values / 5.0) * 5).astype(int)
    lon_b = (np.floor(m_v2["gauge_lon"].values / 5.0) * 5).astype(int)
    if sample_cl.startswith("C5_"):
        m_v2["cluster_5deg"] = [f"C5_{la}_{lo}" for la, lo in zip(lat_b, lon_b)]
    else:
        m_v2["cluster_5deg"] = [f"lat{la}_lon{lo}" for la, lo in zip(lat_b, lon_b)]

    m_v2["dor_pct_x"] = pd.to_numeric(m_v2.get("dor_pc_pva", 0.0), errors="coerce").fillna(0.0) / 10.0
    m_v2["kar_pct_x"] = pd.to_numeric(m_v2.get("kar_pc_sse", 0.0), errors="coerce").fillna(0.0)
    m_v2["slope_deg_x"] = pd.to_numeric(m_v2.get("slp_dg_sav", np.nan), errors="coerce") / 10.0
    m_v2["ai_oudin"] = pd.to_numeric(m_v2.get("ari_ix_sav", np.nan), errors="coerce") / 100.0
    m_v2["cly_pc_sav_x"] = pd.to_numeric(m_v2.get("cly_pc_sav", np.nan), errors="coerce")
    m_v2["snd_pc_sav_x"] = pd.to_numeric(m_v2.get("snd_pc_sav", np.nan), errors="coerce")
    return m_v2


def extract_camelsaus_events_and_expand_tier1(
    aus_meta: pd.DataFrame,
    p_aus_daily: np.ndarray,
    dates_cpc: pd.DatetimeIndex,
    t2m_aus_monthly: np.ndarray,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    proc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "processed")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase6_upgrade")

    print("    [CAMELS-AUS v2] Pairing 561 Australian daily streamflow records with CPC daily gauge precip (1979-2022)...")
    aus_q_df = pd.read_parquet(READONLY_CAMELSAUS_Q)
    q_dates = pd.to_datetime(aus_q_df[["year", "month", "day"]])
    aus_q_df.index = q_dates

    # Align on overlapping daily window 1979-01-01 to 2022-12-31
    common_dates = dates_cpc.intersection(aus_q_df.index)
    cpc_pos = dates_cpc.get_indexer(common_dates)
    aus_q_sub = aus_q_df.loc[common_dates]

    ym_idx_sub = ((common_dates.year.values - 1979) * 12 + (common_dates.month.values - 1)).astype(np.int32)
    doys = common_dates.dayofyear.values.astype(np.int32)
    months = common_dates.month.values.astype(np.int32)
    years = common_dates.year.values.astype(np.int32)

    records: List[Dict[str, Any]] = []
    daily_keep_cols: Dict[str, np.ndarray] = {}
    daily_p_keep: Dict[str, np.ndarray] = {}
    qualified_gauges = 0

    for i_g, r in enumerate(aus_meta.itertuples(index=False)):
        raw_id = str(r.raw_id)
        sid = str(r.station_id)
        q = pd.to_numeric(aus_q_sub[raw_id], errors="coerce").values.astype(np.float64)
        p = p_aus_daily[cpc_pos, i_g].astype(np.float64)
        t2m = t2m_aus_monthly[ym_idx_sub, i_g].astype(np.float64)

        valid_qp = np.isfinite(q) & (q >= 0.0) & np.isfinite(p) & (p >= 0.0)
        if int(np.sum(valid_qp)) < 1800:
            continue
        qualified_gauges += 1
        daily_keep_cols[sid] = q.astype(np.float32)
        daily_p_keep[sid] = p.astype(np.float32)

        q_interp = pd.Series(np.where(q >= 0.0, q, np.nan)).interpolate(limit=2).values
        p_clean = np.where(np.isfinite(p) & (p >= 0.0), p, 0.0)

        qq_lh, qb_lh = np.full_like(q, np.nan), np.full_like(q, np.nan)
        qq_ek, qb_ek = np.full_like(q, np.nan), np.full_like(q, np.nan)
        vr = np.isfinite(q_interp)
        pad = np.concatenate([[False], vr, [False]])
        for s_seg, e_seg in zip(np.where(pad[1:] & ~pad[:-1])[0], np.where(~pad[1:] & pad[:-1])[0]):
            if e_seg - s_seg >= 365:
                qq_lh[s_seg:e_seg], qb_lh[s_seg:e_seg] = lyne_hollick_3pass(q_interp[s_seg:e_seg], 0.925)
                qq_ek[s_seg:e_seg], qb_ek[s_seg:e_seg] = eckhardt_filter(q_interp[s_seg:e_seg], 0.98, 0.80)

        n = len(p_clean)
        csum = np.concatenate([[0.0], np.cumsum(p_clean)])
        ant90 = np.full(n, np.nan)
        fwd15 = np.full(n, np.nan)
        tail18 = np.full(n, np.nan)
        idx_valid = np.arange(95, n - 36)
        ant90[idx_valid] = csum[idx_valid - 1] - csum[idx_valid - 91]
        fwd15[idx_valid] = csum[idx_valid + 15] - csum[idx_valid]
        tail18[idx_valid] = csum[idx_valid + 34] - csum[idx_valid + 15]

        ant90_pct = compute_seasonal_pct_numba(doys, ant90, 40)
        fwd15_pct = compute_seasonal_pct_numba(doys, np.where(fwd15 >= 10.0, fwd15, np.nan), 30)

        elig = np.zeros(n, dtype=np.bool_)
        for t in idx_valid:
            if p_clean[t] < 1.0 or fwd15[t] < 20.0 or not np.isfinite(ant90_pct[t]) or not np.isfinite(fwd15_pct[t]):
                continue
            if tail18[t] > min(15.0, 0.25 * fwd15[t]):
                continue
            if not np.all(valid_qp[t - 7 : t + 35]):
                continue
            tw = t2m[t - 5 : t + 18]
            if np.any(np.isfinite(tw)) and np.nanmean(tw) <= 1.5:
                continue
            elig[t] = True

        cand_idx = np.where(elig)[0]
        if len(cand_idx) == 0:
            continue
        order = cand_idx[np.argsort(fwd15[cand_idx])[::-1]]
        occupied = np.zeros(n, dtype=np.bool_)
        selected_t: List[int] = []
        for idx in order:
            if occupied[idx]:
                continue
            selected_t.append(int(idx))
            occupied[max(0, idx - 33) : min(n, idx + 34)] = True
        selected_t.sort()

        for t in selected_t:
            p15 = float(fwd15[t])
            p_win = p_clean[t : t + 15]
            pmax1 = float(np.max(p_win))
            c15_1d = pmax1 / p15
            c15_2d = float(np.sum(np.sort(p_win)[-2:])) / p15
            gini15 = gini_1d(p_win)
            n_wet = float(np.sum(p_win >= 1.0))

            qpeak_eff = float(np.max(q[t : t + 17])) / p15
            qfe_lh = float(np.sum(qq_lh[t : t + 17])) / p15
            qfe_ek = float(np.sum(qq_ek[t : t + 17])) / p15

            qb_pre = float(np.mean(qb_lh[t - 7 : t]))
            qb_post = float(np.mean(qb_lh[t + 24 : t + 35]))
            qb_lag_eff = (qb_post - qb_pre) * 15.0 / p15

            qbek_pre = float(np.mean(qb_ek[t - 7 : t]))
            qbek_post = float(np.mean(qb_ek[t + 24 : t + 35]))
            qbek_lag_eff = (qbek_post - qbek_pre) * 15.0 / p15

            q_pre_med = float(np.median(q[t - 7 : t]))
            q_post_med = float(np.median(q[t + 24 : t + 35]))
            qlow_lag_eff = (q_post_med - q_pre_med) * 15.0 / p15
            bf_fail = 1.0 if (q_post_med <= q_pre_med) else 0.0

            season = (int(months[t]) % 12) // 3
            records.append({
                "station_id": sid,
                "onset_date": str(common_dates[t].date()),
                "year": int(years[t]),
                "month": int(months[t]),
                "season": int(season),
                "doy": int(doys[t]),
                "ant90_pct": float(ant90_pct[t]),
                "fwd15_pct": float(fwd15_pct[t]),
                "p15_mm": p15,
                "p_max1d_mm": pmax1,
                "n_wet_days_15d": n_wet,
                "ptail_mm": float(tail18[t]),
                "c15_1d": c15_1d,
                "c15_2d": c15_2d,
                "gini15": gini15,
                "y_qpeak_eff": qpeak_eff,
                "y_qfe_lh": qfe_lh,
                "y_qfe_ek": qfe_ek,
                "y_qb_lag_eff": qb_lag_eff,
                "y_qbek_lag_eff": qbek_lag_eff,
                "y_qlow_lag_eff": qlow_lag_eff,
                "y_baseflow_fail": bf_fail,
            })

    # Save paired daily CAMELS-AUS Parquet for Script 20 operational false-recovery audit
    aus_daily_long = []
    for sid_k in sorted(daily_keep_cols.keys()):
        aus_daily_long.append(pd.DataFrame({
            "gauge_id": sid_k,
            "date": common_dates.values,
            "q_mm_d": daily_keep_cols[sid_k],
            "p_mm_d": daily_p_keep[sid_k],
        }))
    pd.concat(aus_daily_long, ignore_index=True).to_parquet(
        assert_safe_write(proc_dir / "phase6_camelsaus_daily_paired.parquet"), index=False
    )

    aus_ev = pd.DataFrame(records)
    meta_keep = [
        "station_id", "gauge_name", "country", "gauge_lat", "gauge_lon", "area", "subdataset",
        "cluster_5deg", "dor_pct_x", "kar_pct_x", "slope_deg_x", "ai_oudin",
        "cly_pc_sav_x", "snd_pc_sav_x", "gwt_cm_sav",
    ]
    aus_ev = aus_ev.merge(aus_meta[[c for c in meta_keep if c in aus_meta.columns]], on="station_id", how="left")
    aus_ev["fe_st_season"] = aus_ev["station_id"].astype(str) + "_S" + aus_ev["season"].astype(str)
    aus_ev["ctrl_p1"] = aus_ev["p15_mm"]
    aus_ev["ctrl_logp"] = np.log(np.maximum(aus_ev["p15_mm"], 1.0))
    aus_ev["ctrl_ptail"] = aus_ev["ptail_mm"]

    aus_ev_pq = assert_safe_write(proc_dir / "phase6_camelsaus_anchored_events.parquet")
    aus_ev.to_parquet(aus_ev_pq, index=False)
    aus_meta.to_csv(assert_safe_write(proc_dir / "phase6_camelsaus_561_meta_clean.csv"), index=False)

    print(
        f"    [CAMELS-AUS v2] Qualified gauges (>=1,800 valid Q+P days): {qualified_gauges:,} / {len(aus_meta):,} | "
        f"Active gauges with clean spells: {aus_ev['station_id'].nunique():,} | Spells: {len(aus_ev):,}"
    )

    # Combine locked Phase 1 Caravan 4,638 panel (read-only!) + CAMELS-AUS v2 into expanded 6-region global river ledger
    t1_cols = [
        "station_id", "year", "season", "ant90_pct", "fwd15_pct", "p15_mm", "ptail_mm", "c15_1d",
        "y_qpeak_eff", "y_qfe_lh", "y_qfe_ek", "y_qb_lag_eff", "y_qbek_lag_eff", "y_qlow_lag_eff", "y_baseflow_fail",
        "gauge_name", "country", "gauge_lat", "gauge_lon", "area", "subdataset",
        "cluster_5deg", "fe_st_season", "ctrl_p1", "ctrl_logp", "ctrl_ptail",
        "dor_pct_x", "kar_pct_x", "slope_deg_x", "ai_oudin", "cly_pc_sav_x", "snd_pc_sav_x", "gwt_cm_sav",
    ]
    t1_lock = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier1_4638_anchored_events.parquet",
        columns=[c for c in t1_cols if c in pd.read_parquet(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier1_4638_anchored_events.parquet", columns=["station_id"]).columns or True],
    )
    shared_cols = [c for c in t1_cols if c in t1_lock.columns and c in aus_ev.columns]
    expanded = pd.concat([t1_lock[shared_cols], aus_ev[shared_cols]], ignore_index=True)

    # Assign Mag4 & Drought_x_Mag4 strata identically to Phase 1
    expanded["mag4"] = np.select(
        [
            expanded["fwd15_pct"] < 0.50,
            expanded["fwd15_pct"] < 0.80,
            expanded["fwd15_pct"] < 0.92,
        ],
        ["1_Light_lt_P50", "2_Moderate_P50_P80", "3_Heavy_P80_P92"],
        default="4_Extreme_ge_P92",
    )
    expanded["ant_drought"] = np.where(expanded["ant90_pct"] <= 0.25, "Drought", "NonDrought")
    expanded["drought_x_mag4"] = expanded["ant_drought"] + "__" + expanded["mag4"]

    exp_pq = assert_safe_write(proc_dir / "phase6_tier1_expanded_global_river_events.parquet")
    expanded.to_parquet(exp_pq, index=False)

    total_gauges_catalog = 4638 + qualified_gauges
    active_panel_gauges = int(expanded["station_id"].nunique())
    print(
        f"    [Expanded Global River Ledger] Total qualified daily river gauges = {total_gauges_catalog:,} "
        f"(4,638 Caravan + {qualified_gauges} CAMELS-AUS v2) | Active spell-panel gauges = {active_panel_gauges:,} | "
        f"Total spells = {len(expanded):,} across {expanded['cluster_5deg'].nunique()} 5x5-deg clusters!"
    )

    # Run Pooled Within-(Station x Season) FE interaction regressions on Australia standalone & Expanded Global Panel
    fe_rows = []
    for cohort_name, df_sub in [
        ("Australia_CAMELSAUS_v2", expanded[expanded["subdataset"] == "camelsaus"]),
        (f"Expanded_Global_Rivers_{total_gauges_catalog}", expanded),
    ]:
        for spec_name, cell_col in [("Pooled_Mag4", "mag4"), ("Pooled_Drought_x_Mag4", "drought_x_mag4")]:
            for y_col in ["y_qpeak_eff", "y_qlow_lag_eff", "y_qb_lag_eff", "y_qbek_lag_eff"]:
                res_cells = run_pooled_fe_interaction(df_sub, y_col, cell_col)
                for rc in res_cells:
                    rc["cohort"] = cohort_name
                    rc["spec"] = spec_name
                    fe_rows.append(rc)

    fe_df = pd.DataFrame(fe_rows)
    fe_df.to_csv(assert_safe_write(out_dir / "phase6a_expanded_river_fe_regressions.csv"), index=False)
    return aus_ev, fe_df


def run_pooled_fe_interaction(df: pd.DataFrame, y_col: str, cell_col: str) -> List[Dict[str, Any]]:
    sub = df[["station_id", "fe_st_season", "cluster_5deg", "c15_1d", "ctrl_p1", "ctrl_logp", "ctrl_ptail", cell_col, y_col]].dropna().copy()
    # Drop singleton FE groups
    fe_cnt = sub.groupby("fe_st_season")[y_col].transform("count")
    sub = sub[fe_cnt >= 2].copy()
    cells = sorted(sub[cell_col].unique().tolist())

    x_focal_cols = []
    x_ctrl_cols = []
    for cl in cells:
        m = (sub[cell_col].values == cl).astype(np.float64)
        fc = f"c15__{cl}"
        sub[fc] = sub["c15_1d"].values * m
        x_focal_cols.append((cl, fc))
        for cn in ["ctrl_p1", "ctrl_logp", "ctrl_ptail"]:
            cc = f"{cn}__{cl}"
            sub[cc] = sub[cn].values * m
            x_ctrl_cols.append(cc)

    all_x = [fc for _, fc in x_focal_cols] + x_ctrl_cols
    all_num = [y_col] + all_x
    dm = sub[all_num] - sub.groupby("fe_st_season")[all_num].transform("mean")
    y = dm[y_col].values.astype(np.float64)
    X = dm[all_x].values.astype(np.float64)

    n_obs, k = X.shape
    n_fe = int(sub["fe_st_season"].nunique())
    n_clust = int(sub["cluster_5deg"].nunique())
    XtX_inv = np.linalg.pinv(X.T @ X)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta

    cl_codes = pd.Categorical(sub["cluster_5deg"]).codes
    cl_sums = np.zeros((n_clust, k), dtype=np.float64)
    np.add.at(cl_sums, cl_codes, X * resid[:, None])
    dof = max(1, n_obs - n_fe - k)
    c_adj = (n_clust / max(1.0, n_clust - 1.0)) * ((n_obs - 1.0) / dof)
    cov_cr1 = c_adj * (XtX_inv @ (cl_sums.T @ cl_sums) @ XtX_inv)

    out = []
    for idx_c, (cl, _) in enumerate(x_focal_cols):
        b = float(beta[idx_c])
        se = float(np.sqrt(max(cov_cr1[idx_c, idx_c], 1e-18)))
        t_val = b / se
        p_val = float(2.0 * stats.t.sf(abs(t_val), df=max(1, n_clust - 1)))
        cell_sub = sub[sub[cell_col] == cl]
        out.append({
            "y_metric": y_col,
            "cell": cl,
            "n_cell_events": int(len(cell_sub)),
            "n_panel_events": int(n_obs),
            "n_stations": int(sub["station_id"].nunique()),
            "n_clusters_5deg": int(n_clust),
            "cell_y_mean": round(float(cell_sub[y_col].mean()), 5),
            "beta_slope": round(b, 5),
            "se_cluster": round(se, 5),
            "t_stat": round(t_val, 3),
            "p_value": p_val,
        })
    return out


def main() -> None:
    t0 = time.time()
    print(">>> [Phase 6A - Script 18] Starting Global 6-Continent CPC Daily Precipitation & CAMELS-AUS v2 Expansion...")
    cpc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "cpc_global_daily")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase6_upgrade")
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Cache 46 annual CPC Global 0.5-deg NetCDFs (1979-2024) + GHCN_CAMS monthly T2m + CAMELS-AUS v2 metadata
    cpc_files, ghcn_path, aus_master_csv = ensure_cpc_and_ghcncams_cached(cpc_dir)

    # 2. Load 4,241 active global Level-05 watersheds & 561 CAMELS-AUS v2 physical metadata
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
    assert len(active_meta) == 4241, f"Expected 4,241 active Level-05 watersheds, got {len(active_meta)}"

    aus_meta = prepare_camelsaus_physical_metadata(aus_master_csv)

    # 3. Build sparse land-renormalized projection matrices & stream 1979-2024 daily grids
    W_lev05, W_aus = build_lev05_and_aus_sparse_matrices(active_meta, aus_meta, cpc_files[-1])
    p_lev05_daily, dates, t2m_lev05_monthly, p_aus_daily, t2m_aus_monthly = project_cpc_and_ghcncams_1979_2024(
        cpc_files, ghcn_path, W_lev05, W_aus, active_meta, aus_meta
    )

    # 4. Build 4,241-watershed monthly panel & 6-continent 15-day wet-spell panel (1979-2024)
    _, _, cont_df = build_lev05_monthly_and_15d_panels(p_lev05_daily, dates, t2m_lev05_monthly, active_meta)
    print("\n--- 6-Continent Global CPC 15-Day Wet-Spell Coverage (1979-2024) ---")
    print(cont_df.to_string(index=False))

    # 5. Extract CAMELS-AUS v2 hydrology events & run expanded ~5,100-basin global river FE audit
    aus_ev, fe_df = extract_camelsaus_events_and_expand_tier1(aus_meta, p_aus_daily, dates, t2m_aus_monthly)

    print("\n--- Expanded Global River & Australian CAMELS-AUS v2 Post-Drought FE Results ---")
    show_fe = fe_df[
        (fe_df["spec"] == "Pooled_Drought_x_Mag4")
        & (fe_df["cell"].str.startswith("Drought__"))
        & (fe_df["y_metric"].isin(["y_qpeak_eff", "y_qlow_lag_eff", "y_qb_lag_eff"]))
    ]
    print(show_fe[["cohort", "y_metric", "cell", "n_cell_events", "beta_slope", "t_stat", "p_value"]].to_string(index=False))

    summary_json = {
        "elapsed_sec": round(time.time() - t0, 2),
        "cpc_years": [1979, 2024],
        "cpc_total_days": int(len(dates)),
        "active_lev05_watersheds": int(len(active_meta)),
        "camelsaus_candidate_gauges": int(len(aus_meta)),
        "camelsaus_active_spell_gauges": int(aus_ev["station_id"].nunique()),
        "camelsaus_spells": int(len(aus_ev)),
        "continental_cpc_summary": cont_df.to_dict(orient="records"),
    }
    assert_safe_write(out_dir / "phase6a_script18_manifest.json").write_text(
        json.dumps(summary_json, indent=2), encoding="utf-8"
    )
    print(f"\n>>> [Phase 6A - Script 18] COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
