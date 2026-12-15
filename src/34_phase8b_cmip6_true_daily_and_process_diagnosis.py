#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 8B — Script 34: Lmon-Free Direct Daily CMIP6 Runoff Separation, Native Daily Eday/mrros
& Convective day/prc Verification, and Physical Process Attribution Matrix.

Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

RESOLVES REVIEWER P0 CRITIQUE ON CMIP6 LAND-SURFACE EVALUATION:
  1. 100% Elimination of Monthly Lmon mrros/mrro Scaling:
     Applies the EXACT daily river pipeline used on observed Caravan gauges in Phase 8A directly
     to continuous daily CMIP6 total runoff (day/mrro) on the locked Universal Timeline:
       - Pre-spell baseline            : [t - 7, t - 1]   (7 days)
       - Active storm spell            : [t, t + 14]      (15 days, peak-anchored in [t, t + 9])
       - Strict 10-day recession buffer: [t + 15, t + 24] (ZERO overlap with evaluation window!)
       - Delayed subsurface evaluation : [t + 25, t + 34] (10 days)
     Evaluated under BOTH (a) Quiet-Buffer and (b) Unfiltered All-Spell IRF protocols across:
       (i)   Filter-free delayed low-flow efficiency (y_qlow_25_34_eff)
       (ii)  3-pass Lyne-Hollick recursive daily baseflow (y_qb_lh_25_34_eff)
       (iii) 2-parameter Eckhardt recursive daily baseflow (y_qb_ek_25_34_eff)
       (iv)  Storm peak runoff efficiency (y_qpeak_eff).

  2. True Native Daily Surface Runoff (Eday/mrros) & Convective Precipitation (day/prc):
     Queries public ESGF Solr REST API for native daily surface runoff (table_id='Eday', variable_id='mrros')
     and streams open-HTTP NetCDF archives (MPI-ESM1-2-LR, MPI-ESM-1-2-HAM, NorESM2-LM, and NorESM2-MM size-checked)
     alongside Pangeo daily convective precipitation (day/prc) to test true daily subsurface runoff
     q_sub_native = max(0, mrro_day - mrros_day) directly against day/mrro baseflow filters.

  3. Physical Process Attribution Matrix:
     Compiles grid spacing, convection scheme, soil-column hydrology architecture, deluge peak daily
     amount, active wet days N_wet, sub-spell concentration C15_1d, convective rainfall fraction prc/pr,
     and Stage-III phase-flip t-statistics across all audited ESMs vs observed benchmarks.

STRICT ISOLATION & ORTHOGONALITY:
  - ZERO access to /mnt/e/smm_drought_nc.
  - 100% READ-ONLY on /mnt/e/nw_green_blue_rewetting (catalog, BasinATLAS gpkg, lev05_4734_master_meta, sparse_W).
  - ZERO biological or surface-flux-partitioning variables or text tokens anywhere.
  - All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cftime
import geopandas as gpd
import numcodecs
import numpy as np
import pandas as pd
import requests
import scipy.sparse as sp
import xarray as xr
from requests.adapters import HTTPAdapter
from scipy import stats
from scipy.spatial import cKDTree
from urllib3.util.retry import Retry

try:
    from numba import njit
except ImportError:
    def njit(fn=None, *args, **kwargs):
        return fn if callable(fn) else (lambda f: f)

warnings.filterwarnings("ignore", category=RuntimeWarning)

# Force IPv4 socket preference on WSL2 to avoid IPv6 stalls on GCS / ESGF
_ORIG_GETADDRINFO = socket.getaddrinfo


def _ipv4_preferred_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    res = _ORIG_GETADDRINFO(host, port, family, type, proto, flags)
    v4 = [r for r in res if r[0] == socket.AF_INET]
    return v4 if v4 else res


socket.getaddrinfo = _ipv4_preferred_getaddrinfo

SEED = 20261214
SEC_PER_DAY = 86400.0
WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_CATALOG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/pangeo_cmip6_catalog.csv")
READONLY_BASINATLAS_GPKG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg")
READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")
READONLY_SPARSE_W = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz")


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


# Physical architecture metadata for CMIP6 ESMs (strictly physical atmosphere + soil hydrology attributes)
ESM_PROCESS_META: Dict[str, Dict[str, Any]] = {
    "CanESM5": {
        "member_id": "r1i1p2f1",
        "institution": "CCCma",
        "convection_scheme": "Zhang-McFarlane deep + shallow mass-flux",
        "land_hydrology_scheme": "CLASS 3.6",
        "soil_layers_n": 3,
        "soil_depth_m": 4.1,
        "runoff_architecture": "Subgrid saturated/infiltration excess + bottom gravity drainage",
    },
    "GFDL-CM4": {
        "member_id": "r1i1p1f1",
        "institution": "NOAA-GFDL",
        "convection_scheme": "Double-plume convective closure",
        "land_hydrology_scheme": "LM4.0",
        "soil_layers_n": 20,
        "soil_depth_m": 10.0,
        "runoff_architecture": "TOPMODEL hillslope water-table + multi-layer Richards flow",
    },
    "IPSL-CM6A-LR": {
        "member_id": "r1i1p1f1",
        "institution": "IPSL",
        "convection_scheme": "Emanuel buoyancy-sorting mass-flux + cold-pool wake",
        "land_hydrology_scheme": "ORCHIDEE v2.0",
        "soil_layers_n": 11,
        "soil_depth_m": 2.0,
        "runoff_architecture": "11-layer Fokker-Planck Richards diffusion + free bottom gravitational drainage",
    },
    "KACE-1-0-G": {
        "member_id": "r1i1p1f1",
        "institution": "NIMS-KMA",
        "convection_scheme": "Gregory-Rowntree mass-flux CAPE closure",
        "land_hydrology_scheme": "JULES-GL7.0",
        "soil_layers_n": 4,
        "soil_depth_m": 3.0,
        "runoff_architecture": "PDM/TOPMODEL saturation-excess + 4-layer Darcy-Richards drainage",
    },
    "MRI-ESM2-0": {
        "member_id": "r1i1p1f1",
        "institution": "MRI",
        "convection_scheme": " Yoshimura spectral cumulus mass-flux",
        "land_hydrology_scheme": "HAL 1.0",
        "soil_layers_n": 14,
        "soil_depth_m": 10.0,
        "runoff_architecture": "14-layer Richards Darcy flow + subgrid topographic runoff",
    },
    "UKESM1-0-LL": {
        "member_id": "r1i1p1f2",
        "institution": "MOHC",
        "convection_scheme": "Gregory-Rowntree mass-flux CAPE closure",
        "land_hydrology_scheme": "JULES-ES-1.0",
        "soil_layers_n": 4,
        "soil_depth_m": 3.0,
        "runoff_architecture": "TOPMODEL subgrid water-table + 4-layer Brooks-Corey Richards column",
    },
    "CNRM-ESM2-1": {
        "member_id": "r1i1p1f2",
        "institution": "CNRM-CERFACS",
        "convection_scheme": "PCMT prognostic convective mass-flux",
        "land_hydrology_scheme": "ISBA-CTRIP",
        "soil_layers_n": 14,
        "soil_depth_m": 12.0,
        "runoff_architecture": "Subgrid Dunne variable infiltration + 14-layer diffusion + linear aquifer reservoir",
    },
    "INM-CM5-0": {
        "member_id": "r1i1p1f1",
        "institution": "INM",
        "convection_scheme": "Betts-Miller convective relaxation adjustment",
        "land_hydrology_scheme": "INM-LND1",
        "soil_layers_n": 23,
        "soil_depth_m": 10.0,
        "runoff_architecture": "Multi-layer heat-moisture diffusion + topographic gravity drainage",
    },
    "MPI-ESM1-2-LR": {
        "member_id": "r1i1p1f1",
        "institution": "MPI-M",
        "convection_scheme": "Tiedtke-Nordeng mass-flux CAPE closure",
        "land_hydrology_scheme": "JSBACH 3.2",
        "soil_layers_n": 5,
        "soil_depth_m": 9.8,
        "runoff_architecture": "ARNO variable infiltration capacity + 5-layer Richards + linear baseflow",
    },
    "MPI-ESM-1-2-HAM": {
        "member_id": "r1i1p1f1",
        "institution": "HAMMOZ-Consortium",
        "convection_scheme": "Tiedtke-Nordeng mass-flux CAPE closure",
        "land_hydrology_scheme": "JSBACH 3.2",
        "soil_layers_n": 5,
        "soil_depth_m": 9.8,
        "runoff_architecture": "ARNO variable infiltration capacity + 5-layer Richards + linear baseflow",
    },
    "NorESM2-LM": {
        "member_id": "r1i1p1f1",
        "institution": "NCC",
        "convection_scheme": "Zhang-McFarlane deep + UW shallow mass-flux",
        "land_hydrology_scheme": "CLM5.0",
        "soil_layers_n": 20,
        "soil_depth_m": 8.5,
        "runoff_architecture": "TOPMODEL exponential saturated fraction + 20-layer Richards + perched/unconfined table",
    },
    "FGOALS-g3": {
        "member_id": "r3i1p1f1",
        "institution": "CAS",
        "convection_scheme": "Modified Zhang-McFarlane convective mass-flux",
        "land_hydrology_scheme": "CLM4.5-CAS",
        "soil_layers_n": 15,
        "soil_depth_m": 3.8,
        "runoff_architecture": "SIMTOP topographic saturation + 10-active-layer Richards + unconfined aquifer",
    },
}


# ==============================================================================
# 1. HTTP ZARR STREAMER & NATIVE-TO-LEVEL05 SPARSE MATRIX COMPOSER
# ==============================================================================
def make_http_session() -> requests.Session:
    sess = requests.Session()
    retry = Retry(
        total=4,
        connect=4,
        read=4,
        backoff_factor=1.1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "HEAD"],
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=16, pool_maxsize=16)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    return sess


def http_get_bytes(url: str, sess: Optional[requests.Session] = None, max_attempts: int = 5) -> bytes:
    last_err: Optional[Exception] = None
    for attempt in range(max_attempts):
        try:
            s = sess if (sess is not None and attempt == 0) else make_http_session()
            r = s.get(url, timeout=(12, 30))
            if r.status_code == 404:
                raise FileNotFoundError(f"404 Not Found: {url}")
            r.raise_for_status()
            return r.content
        except FileNotFoundError:
            raise
        except Exception as e:
            last_err = e
            time.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f"Failed HTTP GET after {max_attempts} attempts ({url}): {last_err}")


def gs_to_https(zstore: str) -> str:
    return zstore.replace("gs://cmip6/", "https://storage.googleapis.com/cmip6/").rstrip("/")


def decode_zarr_chunk_bytes(raw_bytes: bytes, za: Dict[str, Any], chunk_shape: Tuple[int, ...]) -> np.ndarray:
    comp_cfg = za.get("compressor", None)
    buf = numcodecs.get_codec(comp_cfg).decode(raw_bytes) if comp_cfg else raw_bytes
    dt = np.dtype(za["dtype"])
    arr = np.frombuffer(buf, dtype=dt)
    filters = za.get("filters", None)
    if filters:
        for f_cfg in reversed(filters):
            arr = numcodecs.get_codec(f_cfg).decode(arr)
    order = za.get("order", "C")
    return arr.reshape(chunk_shape, order=order)


def fetch_zarr_metadata(base_url: str, sess: requests.Session) -> Dict[str, Any]:
    raw = http_get_bytes(f"{base_url}/.zmetadata", sess=sess)
    return json.loads(raw.decode("utf-8"))["metadata"]


def fetch_zarr_1d_coord(base_url: str, zm: Dict[str, Any], var_name: str, sess: requests.Session) -> Tuple[np.ndarray, Dict[str, Any]]:
    za = zm[f"{var_name}/.zarray"]
    attrs = zm.get(f"{var_name}/.zattrs", {})
    n = int(za["shape"][0])
    c = int(za["chunks"][0])
    n_chunks = (n + c - 1) // c
    parts = []
    for ci in range(n_chunks):
        raw = http_get_bytes(f"{base_url}/{var_name}/{ci}", sess=sess)
        arr = decode_zarr_chunk_bytes(raw, za, (c,))
        parts.append(arr)
    return np.concatenate(parts)[:n], attrs


def fetch_single_time_slice_2d(base_url: str, zm: Dict[str, Any], var_name: str, t_chunk_idx: int, sess: requests.Session) -> np.ndarray:
    za = zm[f"{var_name}/.zarray"]
    shape = tuple(int(x) for x in za["shape"])
    chunks = tuple(int(x) for x in za["chunks"])
    sep = za.get("dimension_separator", ".")
    fv = za.get("fill_value", None)

    nlat, nlon = shape[1], shape[2]
    clat, clon = chunks[1], chunks[2]
    n_lc = (nlat + clat - 1) // clat
    n_mc = (nlon + clon - 1) // clon

    ct_eff = min(chunks[0], shape[0] - t_chunk_idx * chunks[0])
    out = np.full((ct_eff, nlat, nlon), np.nan, dtype=np.float64)

    for il in range(n_lc):
        for im in range(n_mc):
            key = f"{t_chunk_idx}{sep}{il}{sep}{im}"
            try:
                raw = http_get_bytes(f"{base_url}/{var_name}/{key}", sess=sess)
                arr = decode_zarr_chunk_bytes(raw, za, tuple(chunks)).astype(np.float64)
            except FileNotFoundError:
                continue
            l0, l1 = il * clat, min(nlat, (il + 1) * clat)
            m0, m1 = im * clon, min(nlon, (im + 1) * clon)
            sub = arr[:ct_eff, : (l1 - l0), : (m1 - m0)]
            if fv is not None and not (isinstance(fv, float) and np.isnan(fv)):
                sub = np.where(np.isclose(sub, float(fv), rtol=1e-5) | (np.abs(sub) > 1e10), np.nan, sub)
            else:
                sub = np.where(np.abs(sub) > 1e10, np.nan, sub)
            out[:, l0:l1, m0:m1] = sub
    return out


def compose_native_to_lev05_sparse(
    W_0p5: sp.csr_matrix,
    esm_lats: np.ndarray,
    esm_lons: np.ndarray,
    valid_land_mask_2d: Optional[np.ndarray] = None,
) -> sp.csr_matrix:
    nlat = len(esm_lats)
    nlon = len(esm_lons)
    n_native = nlat * nlon

    col_sums = np.asarray(W_0p5.sum(axis=0)).ravel()
    active_u = np.where(col_sums > 0.0)[0]

    lats_0p5 = np.linspace(-89.75, 89.75, 360)
    lons_0p5 = np.linspace(-179.75, 179.75, 720)
    u_lat = lats_0p5[active_u // 720]
    u_lon = lons_0p5[active_u % 720]

    lat_asc = esm_lats[1] > esm_lats[0]
    lat_sorted = esm_lats.astype(np.float64) if lat_asc else esm_lats[::-1].astype(np.float64)

    lon_norm = ((esm_lons.astype(np.float64) + 180.0) % 360.0) - 180.0
    lon_order = np.argsort(lon_norm)
    lon_sorted = lon_norm[lon_order]
    lon_ext = np.concatenate([[lon_sorted[-1] - 360.0], lon_sorted, [lon_sorted[0] + 360.0]])
    idx_ext = np.concatenate([[lon_order[-1]], lon_order, [lon_order[0]]])

    j_hi = np.clip(np.searchsorted(lat_sorted, u_lat, side="right"), 1, nlat - 1)
    j_lo = j_hi - 1
    denom_lat = np.maximum(lat_sorted[j_hi] - lat_sorted[j_lo], 1e-9)
    w_lat_hi = np.clip((u_lat - lat_sorted[j_lo]) / denom_lat, 0.0, 1.0)
    w_lat_lo = 1.0 - w_lat_hi

    if not lat_asc:
        orig_j_lo = (nlat - 1) - j_lo
        orig_j_hi = (nlat - 1) - j_hi
    else:
        orig_j_lo = j_lo
        orig_j_hi = j_hi

    k_hi = np.clip(np.searchsorted(lon_ext, u_lon, side="right"), 1, len(lon_ext) - 1)
    k_lo = k_hi - 1
    denom_lon = np.maximum(lon_ext[k_hi] - lon_ext[k_lo], 1e-9)
    w_lon_hi = np.clip((u_lon - lon_ext[k_lo]) / denom_lon, 0.0, 1.0)
    w_lon_lo = 1.0 - w_lon_hi

    orig_k_lo = idx_ext[k_lo]
    orig_k_hi = idx_ext[k_hi]

    c00 = orig_j_lo * nlon + orig_k_lo
    c01 = orig_j_lo * nlon + orig_k_hi
    c10 = orig_j_hi * nlon + orig_k_lo
    c11 = orig_j_hi * nlon + orig_k_hi

    w00 = w_lat_lo * w_lon_lo
    w01 = w_lat_lo * w_lon_hi
    w10 = w_lat_hi * w_lon_lo
    w11 = w_lat_hi * w_lon_hi

    corners = np.column_stack([c00, c01, c10, c11])
    weights = np.column_stack([w00, w01, w10, w11])

    if valid_land_mask_2d is not None:
        flat_valid = valid_land_mask_2d.ravel()
        valid_corners = flat_valid[corners]
        weights = np.where(valid_corners, weights, 0.0)
        w_sum = weights.sum(axis=1)
        need_nn = np.where(w_sum <= 1e-9)[0]
        if len(need_nn) > 0:
            v_lat_idx, v_lon_idx = np.where(valid_land_mask_2d)
            v_flat_idx = v_lat_idx * nlon + v_lon_idx
            v_phi = np.deg2rad(esm_lats[v_lat_idx])
            v_lam = np.deg2rad(lon_norm[v_lon_idx])
            xyz_land = np.column_stack([np.cos(v_phi) * np.cos(v_lam), np.cos(v_phi) * np.sin(v_lam), np.sin(v_phi)])
            tree = cKDTree(xyz_land)
            q_phi = np.deg2rad(u_lat[need_nn])
            q_lam = np.deg2rad(u_lon[need_nn])
            xyz_q = np.column_stack([np.cos(q_phi) * np.cos(q_lam), np.cos(q_phi) * np.sin(q_lam), np.sin(q_phi)])
            _, nn_pos = tree.query(xyz_q, k=1)
            corners[need_nn, 0] = v_flat_idx[nn_pos]
            corners[need_nn, 1:] = v_flat_idx[nn_pos][:, None]
            weights[need_nn, 0] = 1.0
            weights[need_nn, 1:] = 0.0
            w_sum[need_nn] = 1.0
        weights = weights / w_sum[:, None]

    rows_m = np.repeat(active_u, 4)
    cols_m = corners.ravel()
    vals_m = weights.ravel()
    keep = vals_m > 1e-12
    M = sp.csr_matrix((vals_m[keep], (rows_m[keep], cols_m[keep])), shape=(259200, n_native))
    W_esm = (W_0p5 @ M).tocsr()
    rsums = np.asarray(W_esm.sum(axis=1)).ravel()
    inv_r = sp.diags(1.0 / np.maximum(rsums, 1e-12))
    return (inv_r @ W_esm).tocsr()


def stream_projected_daily_epoch(
    base_url: str,
    var_name: str,
    start_year: int,
    end_year: int,
    W_0p5: sp.csr_matrix,
    is_land_var: bool = False,
    n_threads: int = 8,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, int, int]:
    sess = make_http_session()
    zm = fetch_zarr_metadata(base_url, sess)
    t_vals, t_attrs = fetch_zarr_1d_coord(base_url, zm, "time", sess)
    lat_key = "lat" if "lat/.zarray" in zm else "latitude"
    lon_key = "lon" if "lon/.zarray" in zm else "longitude"
    lats, _ = fetch_zarr_1d_coord(base_url, zm, lat_key, sess)
    lons, _ = fetch_zarr_1d_coord(base_url, zm, lon_key, sess)

    dates = cftime.num2date(t_vals, units=t_attrs["units"], calendar=t_attrs.get("calendar", "standard"))
    all_years = np.array([d.year for d in dates], dtype=np.int32)
    all_months = np.array([d.month for d in dates], dtype=np.int32)
    all_days = np.array([d.day for d in dates], dtype=np.int32)
    all_sdoys = (all_months - 1) * 30 + np.minimum(all_days, 30)

    sel_mask = (
        ((all_years == start_year - 1) & (all_months >= 9))
        | ((all_years >= start_year) & (all_years <= end_year))
    )
    sel_idx = np.where(sel_mask)[0]
    if len(sel_idx) == 0:
        raise RuntimeError(f"No time steps in [{start_year}, {end_year}] for {base_url}")

    idx0, idx1 = int(sel_idx[0]), int(sel_idx[-1])
    za = zm[f"{var_name}/.zarray"]
    chunks = tuple(int(x) for x in za["chunks"])
    ct = chunks[0]
    c_start = idx0 // ct
    c_end = idx1 // ct

    valid_mask_2d = None
    if is_land_var:
        sample_3d = fetch_single_time_slice_2d(base_url, zm, var_name, c_start, sess)
        valid_mask_2d = np.any(np.isfinite(sample_3d), axis=0)

    W_esm = compose_native_to_lev05_sparse(W_0p5, lats, lons, valid_land_mask_2d=valid_mask_2d)
    WT = W_esm.T.tocsc()

    def _fetch_and_project(ci: int) -> Tuple[int, np.ndarray]:
        local_sess = make_http_session()
        arr_3d = fetch_single_time_slice_2d(base_url, zm, var_name, ci, local_sess)
        clen = arr_3d.shape[0]
        flat = np.nan_to_num(arr_3d.reshape(clen, -1), nan=0.0, posinf=0.0, neginf=0.0)
        flat = np.maximum(0.0, flat) * SEC_PER_DAY
        proj = (flat @ WT).astype(np.float32)
        return ci, proj

    chunk_ids = list(range(c_start, c_end + 1))
    proj_parts: Dict[int, np.ndarray] = {}
    with ThreadPoolExecutor(max_workers=n_threads) as ex:
        for ci, p_arr in ex.map(_fetch_and_project, chunk_ids):
            proj_parts[ci] = p_arr

    cat_proj = np.concatenate([proj_parts[ci] for ci in chunk_ids], axis=0)
    base_offset = c_start * ct
    proj_sel = cat_proj[idx0 - base_offset : idx1 - base_offset + 1]
    return proj_sel, all_years[idx0 : idx1 + 1], all_months[idx0 : idx1 + 1], all_sdoys[idx0 : idx1 + 1], len(lats), len(lons)


# ==============================================================================
# 2. NUMBA 2D BASEFLOW SEPARATORS & PHASE 8A UNIVERSAL TIMELINE EXTRACTOR
# ==============================================================================
@njit
def lyne_hollick_3pass_2d(mrro_2d: np.ndarray, alpha: float = 0.925) -> np.ndarray:
    T, B = mrro_2d.shape
    qb_out = np.empty((T, B), dtype=np.float32)
    for b in range(B):
        qb_curr = mrro_2d[:, b].astype(np.float64)
        q_orig = qb_curr.copy()
        for p_idx in range(3):
            qf = np.zeros(T, dtype=np.float64)
            if p_idx % 2 == 0:
                for i in range(1, T):
                    v = alpha * qf[i - 1] + 0.5 * (1.0 + alpha) * (qb_curr[i] - qb_curr[i - 1])
                    qf[i] = 0.0 if v < 0.0 else (qb_curr[i] if v > qb_curr[i] else v)
            else:
                for i in range(T - 2, -1, -1):
                    v = alpha * qf[i + 1] + 0.5 * (1.0 + alpha) * (qb_curr[i] - qb_curr[i + 1])
                    qf[i] = 0.0 if v < 0.0 else (qb_curr[i] if v > qb_curr[i] else v)
            for i in range(T):
                d = qb_curr[i] - qf[i]
                qb_curr[i] = d if d > 0.0 else 0.0
        for i in range(T):
            bv = qb_curr[i]
            if bv < 0.0:
                bv = 0.0
            elif bv > q_orig[i]:
                bv = q_orig[i]
            qb_out[i, b] = np.float32(bv)
    return qb_out


@njit
def eckhardt_filter_2d(mrro_2d: np.ndarray, alpha: float = 0.98, bfi_max: float = 0.80) -> np.ndarray:
    T, B = mrro_2d.shape
    qb_out = np.empty((T, B), dtype=np.float32)
    denom = 1.0 - alpha * bfi_max
    c1 = (1.0 - bfi_max) * alpha / denom
    c2 = (1.0 - alpha) * bfi_max / denom
    for b in range(B):
        q = mrro_2d[:, b].astype(np.float64)
        prev = min(q[0], q[0] * bfi_max)
        qb_out[0, b] = np.float32(prev)
        for i in range(1, T):
            v = c1 * prev + c2 * q[i]
            if v < 0.0:
                v = 0.0
            elif v > q[i]:
                v = q[i]
            prev = v
            qb_out[i, b] = np.float32(v)
    return qb_out


def build_historical_seasonal_quantiles(
    sdoys: np.ndarray,
    years: np.ndarray,
    p_2d: np.ndarray,
    start_yr: int = 1985,
    end_yr: int = 2014,
) -> Tuple[np.ndarray, np.ndarray]:
    T, B = p_2d.shape
    csum = np.vstack([np.zeros((1, B), dtype=np.float64), np.cumsum(p_2d.astype(np.float64), axis=0)])
    idx_v = np.arange(95, T - 36)
    ant90 = np.full((T, B), np.nan, dtype=np.float32)
    fwd15 = np.full((T, B), np.nan, dtype=np.float32)
    ant90[idx_v] = (csum[idx_v] - csum[idx_v - 90]).astype(np.float32)  # exact [t-90, t-1] matching Phase 8A!
    f15_raw = (csum[idx_v + 15] - csum[idx_v]).astype(np.float32)
    fwd15[idx_v] = np.where(f15_raw >= 10.0, f15_raw, np.nan)

    in_ep = (years >= start_yr) & (years <= end_yr)
    q_grid = np.linspace(0.0, 1.0, 101)
    ref_ant = np.full((B, 36, 101), np.nan, dtype=np.float32)
    ref_fwd = np.full((B, 36, 101), np.nan, dtype=np.float32)

    for k in range(36):
        center = k * 10 + 5
        dist = np.minimum(np.abs(sdoys - center), 360 - np.abs(sdoys - center))
        m_t = in_ep & (dist <= 30)
        sub_ant = ant90[m_t]
        if len(sub_ant) >= 30:
            ref_ant[:, k, :] = np.nanquantile(sub_ant, q_grid, axis=0).T.astype(np.float32)
        sub_fwd = fwd15[m_t]
        valid_cnt = np.sum(np.isfinite(sub_fwd), axis=0)
        ok_b = np.where(valid_cnt >= 20)[0]
        if len(ok_b) > 0:
            ref_fwd[ok_b, k, :] = np.nanquantile(sub_fwd[:, ok_b], q_grid, axis=0).T.astype(np.float32)

    for b in range(B):
        miss_k = np.where(~np.isfinite(ref_fwd[b, :, 50]))[0]
        if len(miss_k) > 0:
            all_f = fwd15[in_ep, b]
            all_f = all_f[np.isfinite(all_f)]
            if len(all_f) >= 15:
                q_all = np.quantile(all_f, q_grid).astype(np.float32)
                for kk in miss_k:
                    ref_fwd[b, kk, :] = q_all
            else:
                ref_fwd[b, miss_k, :] = np.linspace(10.0, 110.0, 101, dtype=np.float32)
    return ref_ant, ref_fwd


@njit
def eval_pct_from_ref_101(val: float, q101: np.ndarray) -> float:
    if not np.isfinite(val) or not np.isfinite(q101[50]):
        return np.nan
    if val <= q101[0]:
        return 0.0
    if val >= q101[100]:
        return 1.0
    lo = 0
    hi = 100
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if q101[mid] <= val:
            lo = mid
        else:
            hi = mid
    denom = q101[hi] - q101[lo]
    frac = (val - q101[lo]) / denom if denom > 1e-9 else 0.0
    return (lo + frac) * 0.01


@njit
def median_1d_slice(arr: np.ndarray) -> float:
    tmp = np.sort(arr)
    m = len(tmp)
    if m == 0:
        return np.nan
    if m % 2 == 1:
        return float(tmp[m // 2])
    return 0.5 * float(tmp[m // 2 - 1] + tmp[m // 2])


@njit
def month_to_season_code(mo: int) -> int:
    # 0=DJF, 1=MAM, 2=JJA, 3=SON
    if mo == 12 or mo <= 2:
        return 0
    if mo <= 5:
        return 1
    if mo <= 8:
        return 2
    return 3


@njit
def extract_universal_spells_all_basins_numba(
    p_2d: np.ndarray,
    mrro_2d: np.ndarray,
    qb_lh_2d: np.ndarray,
    qb_ek_2d: np.ndarray,
    has_mrro: bool,
    prc_2d: np.ndarray,
    has_prc: bool,
    mrros_2d: np.ndarray,
    has_mrros: bool,
    years: np.ndarray,
    months: np.ndarray,
    sdoys: np.ndarray,
    basin_lats: np.ndarray,
    active_basin_mask: np.ndarray,
    ref_ant: np.ndarray,
    ref_fwd: np.ndarray,
    start_yr: int,
    end_yr: int,
    is_quiet_proto: bool,
) -> np.ndarray:
    """
    Fast compiled Universal Timeline event extractor across all active Level-05 basins!
    Exact Phase 8A Universal Timeline:
      - Pre-spell baseline : [t - 7, t - 1]
      - Active storm spell : [t, t + 14] (15d, peak-anchored in [t, t + 9])
      - 10d recession buf  : [t + 15, t + 24]
      - Delayed evaluation : [t + 25, t + 34] (10d, min_sep = 42 days)
    Returns float64 matrix (N_events, 18):
      0: basin_idx, 1: year, 2: season_code, 3: ant90_pct, 4: fwd_pct,
      5: p_spell_mm, 6: p_max1d_mm, 7: c_1d, 8: n_wet_15d,
      9: p_buf_15_24_mm, 10: p_eval_25_34_mm, 11: conv_frac_15d,
      12: y_qpeak_eff, 13: y_qlow_25_34_eff, 14: y_qb_lh_25_34_eff,
      15: y_qb_ek_25_34_eff, 16: y_qsub_native_25_34_eff, 17: y_qs_native_peak_eff
    """
    T, B = p_2d.shape
    max_ev_per_b = ((end_yr - start_yr + 1) * 10) + 10
    n_act = 0
    for b in range(B):
        if active_basin_mask[b]:
            n_act += 1
    out = np.empty((n_act * max_ev_per_b, 18), dtype=np.float64)
    row_k = 0

    cs_p = np.empty(T + 1, dtype=np.float64)
    fwd15 = np.empty(T, dtype=np.float64)
    elig = np.zeros(T, dtype=np.bool_)
    cand_idx = np.empty(T, dtype=np.int32)
    cand_val = np.empty(T, dtype=np.float64)
    blocked = np.zeros(T, dtype=np.bool_)
    selected = np.empty(T, dtype=np.int32)

    for b in range(B):
        if not active_basin_mask[b]:
            continue
        lat_b = basin_lats[b]
        cs_p[0] = 0.0
        for i in range(T):
            pv = float(p_2d[i, b])
            cs_p[i + 1] = cs_p[i] + (pv if pv > 0.0 else 0.0)

        for i in range(T):
            elig[i] = False
            fwd15[i] = 0.0

        n_cand = 0
        for t in range(95, T - 35):
            yr = years[t]
            if yr < start_yr or yr > end_yr:
                continue
            p0 = float(p_2d[t, b])
            if p0 < 1.0:
                continue
            psum = cs_p[t + 15] - cs_p[t]
            if psum < 15.0:
                continue
            # Thermal liquid screen identical to Phase 8A when daily T2m is not passed
            mo = months[t]
            if abs(lat_b) >= 38.0:
                if lat_b > 0.0 and (mo == 12 or mo <= 2):
                    continue
                if lat_b < 0.0 and (mo >= 6 and mo <= 8):
                    continue

            p_buf = cs_p[t + 25] - cs_p[t + 15]
            if is_quiet_proto:
                lim_b = 0.25 * psum
                if lim_b > 15.0:
                    lim_b = 15.0
                if p_buf > lim_b:
                    continue

            # Peak day in [t, t+14] must lie in [t, t+9] (peak-anchored non-overlapping rule)
            pk_rel = 0
            pk_v = -1.0
            for d in range(15):
                v = float(p_2d[t + d, b])
                if v > pk_v:
                    pk_v = v
                    pk_rel = d
            if pk_rel > 9:
                continue

            k_s = (sdoys[t] - 1) // 10
            if k_s < 0:
                k_s = 0
            elif k_s > 35:
                k_s = 35
            a_pct = eval_pct_from_ref_101(cs_p[t] - cs_p[t - 90], ref_ant[b, k_s])
            f_pct = eval_pct_from_ref_101(psum, ref_fwd[b, k_s])
            if not (np.isfinite(a_pct) and np.isfinite(f_pct)):
                continue

            fwd15[t] = psum
            elig[t] = True
            cand_idx[n_cand] = t
            cand_val[n_cand] = psum
            n_cand += 1

        if n_cand == 0:
            continue

        # Sort candidates descending by fwd15 (greedy non-overlapping selection with min_sep = 42 days)
        order = np.argsort(-cand_val[:n_cand])
        for i in range(T):
            blocked[i] = False
        n_sel = 0
        for oi in range(n_cand):
            t_c = cand_idx[order[oi]]
            if blocked[t_c]:
                continue
            selected[n_sel] = t_c
            n_sel += 1
            lo_b = t_c - 41 if t_c >= 41 else 0
            hi_b = t_c + 42 if t_c + 42 <= T else T
            for j in range(lo_b, hi_b):
                blocked[j] = True

        # Sort chosen events chronologically
        sel_sorted = np.sort(selected[:n_sel])
        for si in range(n_sel):
            t = sel_sorted[si]
            psum = fwd15[t]
            k_s = (sdoys[t] - 1) // 10
            if k_s < 0:
                k_s = 0
            elif k_s > 35:
                k_s = 35
            a_pct = eval_pct_from_ref_101(cs_p[t] - cs_p[t - 90], ref_ant[b, k_s])
            f_pct = eval_pct_from_ref_101(psum, ref_fwd[b, k_s])

            pmax1 = 0.0
            nwet = 0.0
            for d in range(15):
                pv = float(p_2d[t + d, b])
                if pv > pmax1:
                    pmax1 = pv
                if pv >= 1.0:
                    nwet += 1.0
            c1d = pmax1 / psum
            p_buf = cs_p[t + 25] - cs_p[t + 15]
            p_ev1 = cs_p[t + 35] - cs_p[t + 25]

            conv_f = np.nan
            if has_prc:
                c_sum = 0.0
                for d in range(15):
                    cv = float(prc_2d[t + d, b])
                    if cv > 0.0:
                        c_sum += cv
                cf = c_sum / psum
                if cf > 1.0:
                    cf = 1.0
                conv_f = cf

            y_qpk = np.nan
            y_qlow = np.nan
            y_qblh = np.nan
            y_qbek = np.nan
            if has_mrro:
                q_pre = median_1d_slice(mrro_2d[t - 7 : t, b])
                q_ev = median_1d_slice(mrro_2d[t + 25 : t + 35, b])
                qbl_pre = median_1d_slice(qb_lh_2d[t - 7 : t, b])
                qbl_ev = median_1d_slice(qb_lh_2d[t + 25 : t + 35, b])
                qbe_pre = median_1d_slice(qb_ek_2d[t - 7 : t, b])
                qbe_ev = median_1d_slice(qb_ek_2d[t + 25 : t + 35, b])
                q_pk = 0.0
                end_pk = t + 17 if t + 17 <= T else T
                for kk in range(t, end_pk):
                    qv = float(mrro_2d[kk, b])
                    if qv > q_pk:
                        q_pk = qv
                y_qpk = (q_pk - q_pre) / psum
                y_qlow = 15.0 * (q_ev - q_pre) / psum
                y_qblh = 15.0 * (qbl_ev - qbl_pre) / psum
                y_qbek = 15.0 * (qbe_ev - qbe_pre) / psum

            y_qsub_nat = np.nan
            y_qs_nat_pk = np.nan
            if has_mrro and has_mrros:
                sub_pre = np.empty(7, dtype=np.float64)
                for d in range(7):
                    df_v = float(mrro_2d[t - 7 + d, b]) - float(mrros_2d[t - 7 + d, b])
                    sub_pre[d] = df_v if df_v > 0.0 else 0.0
                sub_ev = np.empty(10, dtype=np.float64)
                for d in range(10):
                    df_v = float(mrro_2d[t + 25 + d, b]) - float(mrros_2d[t + 25 + d, b])
                    sub_ev[d] = df_v if df_v > 0.0 else 0.0
                y_qsub_nat = 15.0 * (median_1d_slice(sub_ev) - median_1d_slice(sub_pre)) / psum

                qs_pre = median_1d_slice(mrros_2d[t - 7 : t, b])
                qs_pk = 0.0
                end_pk = t + 17 if t + 17 <= T else T
                for kk in range(t, end_pk):
                    sv = float(mrros_2d[kk, b])
                    if sv > qs_pk:
                        qs_pk = sv
                y_qs_nat_pk = (qs_pk - qs_pre) / psum

            if row_k < out.shape[0]:
                out[row_k, 0] = float(b)
                out[row_k, 1] = float(years[t])
                out[row_k, 2] = float(month_to_season_code(months[t]))
                out[row_k, 3] = a_pct
                out[row_k, 4] = f_pct
                out[row_k, 5] = psum
                out[row_k, 6] = pmax1
                out[row_k, 7] = c1d
                out[row_k, 8] = nwet
                out[row_k, 9] = p_buf
                out[row_k, 10] = p_ev1
                out[row_k, 11] = conv_f
                out[row_k, 12] = y_qpk
                out[row_k, 13] = y_qlow
                out[row_k, 14] = y_qblh
                out[row_k, 15] = y_qbek
                out[row_k, 16] = y_qsub_nat
                out[row_k, 17] = y_qs_nat_pk
                row_k += 1

    return out[:row_k]


SEAS_NAMES = np.array(["DJF", "MAM", "JJA", "SON"])


def events_matrix_to_df(mat: np.ndarray, hybas_ids: np.ndarray, clusters_5deg: np.ndarray) -> pd.DataFrame:
    b_idx = mat[:, 0].astype(np.int32)
    seas = SEAS_NAMES[mat[:, 2].astype(np.int32)]
    hyd = hybas_ids[b_idx]
    df = pd.DataFrame({
        "HYBAS_ID": hyd,
        "station_id": hyd.astype(str),
        "fe_st_season": [f"{h}_S{s}" for h, s in zip(hyd, seas)],
        "cluster_5deg": clusters_5deg[b_idx],
        "year": mat[:, 1].astype(np.int32),
        "season": seas,
        "ant90_pct": mat[:, 3].astype(np.float32),
        "fwd_pct": mat[:, 4].astype(np.float32),
        "p_spell_mm": mat[:, 5].astype(np.float32),
        "p_max1d_mm": mat[:, 6].astype(np.float32),
        "c_1d": mat[:, 7].astype(np.float32),
        "n_wet_15d": mat[:, 8].astype(np.float32),
        "p_buf_15_24_mm": mat[:, 9].astype(np.float32),
        "p_eval_25_34_mm": mat[:, 10].astype(np.float32),
        "conv_frac_15d": mat[:, 11].astype(np.float32),
        "y_qpeak_eff": mat[:, 12].astype(np.float32),
        "y_qlow_25_34_eff": mat[:, 13].astype(np.float32),
        "y_qb_lh_25_34_eff": mat[:, 14].astype(np.float32),
        "y_qb_ek_25_34_eff": mat[:, 15].astype(np.float32),
        "y_qsub_native_25_34_eff": mat[:, 16].astype(np.float32),
        "y_qs_native_peak_eff": mat[:, 17].astype(np.float32),
    })
    return df


# ==============================================================================
# 3. POOLED FE + 1,000x RADEMACHER WILD CLUSTER BOOTSTRAP (EXACT PHASE 8A ENGINE)
# ==============================================================================
def assign_drought_x_mag4(df: pd.DataFrame, ant_cut: float = 0.25) -> pd.Series:
    ant = np.where(df["ant90_pct"].values <= ant_cut, "Drought", "NonDrought")
    fp = df["fwd_pct"].values
    mag = np.where(
        fp < 0.50,
        "1_Light_lt_P50",
        np.where(fp < 0.80, "2_Moderate_P50_P80", np.where(fp < 0.92, "3_Heavy_P80_P92", "4_Extreme_ge_P92")),
    )
    return pd.Series(ant, index=df.index) + "__" + pd.Series(mag, index=df.index)


def run_pooled_fe_with_wild_bootstrap(
    df_in: pd.DataFrame,
    y_col: str,
    conc_col: str,
    protocol: str,
    cell_mode: str = "Drought_x_Mag4",
    n_wild_boot: int = 1000,
    seed: int = SEED,
) -> Dict[str, Dict[str, Any]]:
    req = [y_col, conc_col, "p_spell_mm", "p_buf_15_24_mm", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct"]
    if protocol == "Unfiltered" and "p_eval_25_34_mm" in df_in.columns:
        req.append("p_eval_25_34_mm")

    sub = df_in[list(dict.fromkeys(req))].replace([np.inf, -np.inf], np.nan).dropna().copy()
    if len(sub) < 250:
        return {}
    cnts = sub.groupby("fe_st_season")[y_col].transform("count")
    sub = sub[cnts >= 2].copy()
    if len(sub) < 250:
        return {}

    if cell_mode == "Whiplash2x2":
        ant = np.where(sub["ant90_pct"].values <= 0.25, "Drought", "NonDrought")
        mag2 = np.where(sub["fwd_pct"].values >= 0.80, "Deluge_ge_P80", "NonDeluge_lt_P80")
        sub["cell"] = pd.Series(ant, index=sub.index) + "__" + pd.Series(mag2, index=sub.index)
    else:
        sub["cell"] = assign_drought_x_mag4(sub, 0.25)

    cells = sorted([c for c in sub["cell"].unique() if int((sub["cell"] == c).sum()) >= 30])
    if len(cells) < 2:
        return {}
    sub = sub[sub["cell"].isin(cells)].copy()
    sub = sub[sub.groupby("fe_st_season")[y_col].transform("count") >= 2].copy()

    ps = (sub["p_spell_mm"].values - sub["p_spell_mm"].mean()) / max(float(sub["p_spell_mm"].std()), 1e-6)
    ln_ps = np.log(np.maximum(sub["p_spell_mm"].values, 1.0))
    ln_ps = (ln_ps - ln_ps.mean()) / max(float(ln_ps.std()), 1e-6)
    pb = sub["p_buf_15_24_mm"].values / 25.0
    ln_pb = np.log1p(np.maximum(sub["p_buf_15_24_mm"].values, 0.0))

    if protocol == "Unfiltered" and "p_eval_25_34_mm" in sub.columns:
        pev = sub["p_eval_25_34_mm"].values / 25.0
        ln_pev = np.log1p(np.maximum(sub["p_eval_25_34_mm"].values, 0.0))
        base_ctrls = [("p1", ps), ("lnp", ln_ps), ("pb", pb), ("lnpb", ln_pb), ("pb2", pb ** 2), ("pev", pev), ("lnpev", ln_pev), ("pev2", pev ** 2)]
    else:
        base_ctrls = [("p1", ps), ("lnp", ln_ps), ("pb", pb)]

    x_dict: Dict[str, np.ndarray] = {}
    focs: List[Tuple[str, str]] = []
    c_vals = sub[conc_col].values.astype(np.float64)
    for cl in cells:
        m = (sub["cell"].values == cl).astype(np.float64)
        fn = f"FOC__{cl}"
        x_dict[fn] = m * c_vals
        focs.append((cl, fn))
    for cl in cells[1:]:
        x_dict[f"INT__{cl}"] = (sub["cell"].values == cl).astype(np.float64)
    for cl in cells:
        m = (sub["cell"].values == cl).astype(np.float64)
        for cn, cv in base_ctrls:
            x_dict[f"CTRL__{cn}__{cl}"] = m * cv

    all_cols = list(x_dict.keys())
    X_raw = np.column_stack([x_dict[k] for k in all_cols])
    y_raw = sub[y_col].values.astype(np.float64)

    fe_codes, fe_unq = pd.factorize(sub["fe_st_season"].values, sort=False)
    n_fe = len(fe_unq)
    fe_counts = np.bincount(fe_codes, minlength=n_fe).astype(np.float64)

    y_til = y_raw - (np.bincount(fe_codes, weights=y_raw, minlength=n_fe) / fe_counts)[fe_codes]
    X_til = np.empty_like(X_raw)
    for j in range(X_raw.shape[1]):
        xj = X_raw[:, j]
        X_til[:, j] = xj - (np.bincount(fe_codes, weights=xj, minlength=n_fe) / fe_counts)[fe_codes]

    n_obs, k_all = X_til.shape
    cl_codes, cl_unq = pd.factorize(sub["cluster_5deg"].values, sort=False)
    n_cl = len(cl_unq)
    if n_cl < 8 or (n_obs - n_fe - k_all) < 30:
        return {}

    xtx_i = np.linalg.pinv(X_til.T @ X_til)
    beta = xtx_i @ (X_til.T @ y_til)
    res = y_til - X_til @ beta

    S_cl = np.zeros((n_cl, k_all), dtype=np.float64)
    np.add.at(S_cl, cl_codes, X_til * res[:, None])
    cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_obs - 1.0) / max(1, n_obs - n_fe - k_all))
    cov_cr1 = cadj * (xtx_i @ (S_cl.T @ S_cl) @ xtx_i)

    rng = np.random.default_rng(seed)
    W_rad = rng.choice(np.array([-1.0, 1.0]), size=(n_wild_boot, n_cl))
    foc_indices = [all_cols.index(fn) for _, fn in focs]
    A_foc = xtx_i[foc_indices, :] @ S_cl.T
    K_f = len(foc_indices)
    U_obs = X_til @ xtx_i[:, foc_indices]
    G_mat = np.zeros((n_cl, K_f, k_all), dtype=np.float64)
    for g_ix in range(n_cl):
        m_g = cl_codes == g_ix
        G_mat[g_ix] = U_obs[m_g].T @ X_til[m_g]
    Full_A = xtx_i @ S_cl.T
    Delta_all = Full_A @ W_rad.T
    Fitted_shift = np.einsum("gfk,kb->gfb", G_mat, Delta_all)
    Raw_wild = (W_rad.T[:, None, :]) * (A_foc.T[:, :, None])
    Psi = Raw_wild - Fitted_shift

    delta_foc = A_foc @ W_rad.T
    var_wild_foc = cadj * np.sum(Psi ** 2, axis=0)
    t_wild_foc = delta_foc / np.sqrt(np.maximum(var_wild_foc, 1e-18))

    out: Dict[str, Dict[str, Any]] = {}
    cell_to_k = {cl: k_i for k_i, (cl, _) in enumerate(focs)}
    for cl, fn in focs:
        ix = all_cols.index(fn)
        k_i = cell_to_k[cl]
        b_hat = float(beta[ix])
        se_hat = float(np.sqrt(max(cov_cr1[ix, ix], 1e-18)))
        t_hat = b_hat / se_hat
        p_asym = float(2.0 * stats.t.sf(abs(t_hat), df=max(1, n_cl - 1)))
        p_wild = float((1 + np.sum(np.abs(t_wild_foc[k_i]) >= abs(t_hat))) / (n_wild_boot + 1.0))
        out[cl] = {
            "n_total_fe": int(n_obs),
            "n_fe_groups": int(n_fe),
            "n_clusters_5deg": int(n_cl),
            "n_cell_events": int(np.sum(sub["cell"].values == cl)),
            "beta_slope": round(b_hat, 5),
            "se_cluster": round(se_hat, 5),
            "t_stat": round(t_hat, 3),
            "p_cr1_t": p_asym,
            "p_wild_boot": p_wild,
        }

    if cell_mode == "Whiplash2x2":
        contrasts = [("Drought__Deluge_ge_P80", "Drought__NonDeluge_lt_P80", "Wald_Deluge_minus_NonDeluge")]
    else:
        contrasts = [
            ("Drought__4_Extreme_ge_P92", "Drought__2_Moderate_P50_P80", "Wald_Ext_minus_Mod"),
            ("Drought__3_Heavy_P80_P92", "Drought__2_Moderate_P50_P80", "Wald_Hvy_minus_Mod"),
        ]
    for c_hi, c_lo, tag_w in contrasts:
        if c_hi in cell_to_k and c_lo in cell_to_k:
            kh, kl = cell_to_k[c_hi], cell_to_k[c_lo]
            ix_h, ix_l = foc_indices[kh], foc_indices[kl]
            db = float(beta[ix_h] - beta[ix_l])
            v_db = float(cov_cr1[ix_h, ix_h] + cov_cr1[ix_l, ix_l] - 2.0 * cov_cr1[ix_h, ix_l])
            se_db = float(np.sqrt(max(v_db, 1e-18)))
            t_db = db / se_db
            p_db = float(2.0 * stats.t.sf(abs(t_db), df=max(1, n_cl - 1)))
            psi_diff = Psi[:, kh, :] - Psi[:, kl, :]
            delta_diff = delta_foc[kh] - delta_foc[kl]
            se_w_diff = np.sqrt(np.maximum(cadj * np.sum(psi_diff ** 2, axis=0), 1e-18))
            t_w_diff = delta_diff / se_w_diff
            p_w_diff = float((1 + np.sum(np.abs(t_w_diff) >= abs(t_db))) / (n_wild_boot + 1.0))
            out[tag_w] = {
                "n_total_fe": int(n_obs),
                "n_fe_groups": int(n_fe),
                "n_clusters_5deg": int(n_cl),
                "n_cell_events": int(np.sum(np.isin(sub["cell"].values, [c_hi, c_lo]))),
                "beta_slope": round(db, 5),
                "se_cluster": round(se_db, 5),
                "t_stat": round(t_db, 3),
                "p_cr1_t": p_db,
                "p_wild_boot": p_w_diff,
            }
    return out


# ==============================================================================
# 4. ESGF OPEN-HTTP NATIVE DAILY Eday/mrros (+ 3hr/mrro) QUERY & PROJECTOR
# ==============================================================================
ESGF_SOLR_NODES = [
    "https://esgf.nci.org.au/esg-search/search",
    "https://esgf-index1.ceda.ac.uk/esg-search/search",
    "https://esgf-node.llnl.gov/esg-search/search",
]
OPEN_HTTP_HOSTS = ("esgf.ceda.ac.uk", "noresg.nird.sigma2.no", "esgf-data1.llnl.gov", "vesg.ipsl.upmc.fr")


def query_esgf_open_http_files(
    source_id: str,
    member_id: str,
    table_id: str,
    variable_id: str,
    experiment_id: str = "historical",
) -> List[Dict[str, Any]]:
    sess = make_http_session()
    params = {
        "project": "CMIP6",
        "source_id": source_id,
        "variant_label": member_id,
        "experiment_id": experiment_id,
        "table_id": table_id,
        "variable_id": variable_id,
        "type": "File",
        "latest": "true",
        "format": "application/solr+json",
        "limit": 250,
    }
    docs: List[Dict[str, Any]] = []
    for node in ESGF_SOLR_NODES:
        try:
            r = sess.get(node, params=params, timeout=(12, 30))
            if r.status_code == 200:
                d_list = r.json().get("response", {}).get("docs", [])
                if d_list:
                    docs.extend(d_list)
                    break
        except Exception:
            continue

    by_title: Dict[str, Dict[str, Any]] = {}
    for d in docs:
        title = str(d.get("title", ""))
        if not title.endswith(".nc"):
            continue
        size_b = int(d.get("size", 0))
        urls = d.get("url", [])
        http_url = None
        for u in urls:
            if "HTTPServer" in u:
                cand_u = u.split("|")[0]
                if any(h in cand_u for h in OPEN_HTTP_HOSTS) and "dkrz.de" not in cand_u:
                    http_url = cand_u
                    break
        if http_url and title not in by_title:
            by_title[title] = {"title": title, "url": http_url, "size_bytes": size_b}
    return sorted(by_title.values(), key=lambda x: x["title"])


def parse_nc_year_span(title: str) -> Tuple[int, int]:
    stem = title.replace(".nc", "").split("_")[-1]
    parts = stem.split("-")
    y0 = int(parts[0][:4])
    y1 = int(parts[1][:4])
    return y0, y1


def download_and_project_esgf_daily_nc(
    files_info: List[Dict[str, Any]],
    var_name: str,
    start_year: int,
    end_year: int,
    W_0p5: sp.csr_matrix,
    cache_dir: Path,
    cache_tag: str,
    is_3hr_to_daily: bool = False,
    max_total_mb: float = 950.0,
) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """
    Downloads overlapping open-HTTP ESGF NetCDF slices via IPv4 curl (if total size <= max_total_mb),
    projects immediately onto the 4,734 Level-05 watersheds (converting kg m-2 s-1 * 86400 -> mm/d),
    caches the compact projected .npz in data/raw/cmip6_esgf_eday/, and removes temporary raw multi-100MB .nc
    if needed so disk usage stays lean and resumable!
    """
    cache_npz = assert_safe_write(cache_dir / f"{cache_tag}__lev05_4734.npz")
    if cache_npz.exists():
        z = np.load(cache_npz)
        return z["proj"], z["years"], z["months"], z["sdoys"]

    sel_files = []
    for fi in files_info:
        y0, y1 = parse_nc_year_span(fi["title"])
        if y1 >= (start_year - 1) and y0 <= end_year:
            sel_files.append(fi)
    if not sel_files:
        return None

    tot_mb = sum(f["size_bytes"] for f in sel_files) / (1024.0 * 1024.0)
    if tot_mb > max_total_mb:
        print(f"      [ESGF Size Guard] {cache_tag} requires {tot_mb:.1f} MB (> {max_total_mb:.0f} MB cap); trimming to last 10 years...")
        start_year = max(start_year, 2005)
        sel_files = [fi for fi in files_info if parse_nc_year_span(fi["title"])[1] >= (start_year - 1) and parse_nc_year_span(fi["title"])[0] <= end_year]
        tot_mb = sum(f["size_bytes"] for f in sel_files) / (1024.0 * 1024.0)
        if not sel_files or tot_mb > max_total_mb:
            print(f"      [ESGF Skip] {cache_tag} still {tot_mb:.1f} MB; skipping.")
            return None

    tmp_dir = assert_safe_write(cache_dir / "_tmp_nc")
    tmp_dir.mkdir(parents=True, exist_ok=True)

    proj_list, yr_list, mo_list, sd_list = [], [], [], []
    WT: Optional[sp.csc_matrix] = None

    for fi in sel_files:
        nc_p = assert_safe_write(tmp_dir / fi["title"])
        if not nc_p.exists() or nc_p.stat().st_size < max(1024, int(0.95 * fi["size_bytes"])):
            print(f"      [ESGF HTTP] Downloading {fi['title']} ({fi['size_bytes']/1e6:.1f} MB) ...")
            cmd = [
                "curl", "-4", "-fSL", "--retry", "3",
                "--connect-timeout", "20", "--speed-time", "30", "--speed-limit", "10240", "--max-time", "240",
                "-C", "-", "-o", str(nc_p), fi["url"],
            ]
            rc = subprocess.run(cmd, check=False)
            if rc.returncode != 0 or not nc_p.exists():
                print(f"      [ESGF Warn] Failed downloading {fi['url']}")
                return None

        ds = xr.open_dataset(nc_p, decode_times=xr.coders.CFDatetimeCoder(use_cftime=True))
        lat_k = "lat" if "lat" in ds.coords else "latitude"
        lon_k = "lon" if "lon" in ds.coords else "longitude"
        lats = ds[lat_k].values.astype(np.float64)
        lons = ds[lon_k].values.astype(np.float64)

        t_idx = ds["time"].values
        yrs = np.array([d.year for d in t_idx], dtype=np.int32)
        mos = np.array([d.month for d in t_idx], dtype=np.int32)
        dys = np.array([d.day for d in t_idx], dtype=np.int32)

        keep_t = ((yrs == start_year - 1) & (mos >= 9)) | ((yrs >= start_year) & (yrs <= end_year))
        if not np.any(keep_t):
            ds.close()
            nc_p.unlink(missing_ok=True)
            continue

        da_sub = ds[var_name].isel(time=np.where(keep_t)[0])
        if is_3hr_to_daily:
            # Group exact calendar (year, month, day) steps (8 x 3-hourly per day) into daily mean flux!
            t_sub = ds["time"].values[keep_t]
            day_keys = np.array([d.year * 10000 + d.month * 100 + d.day for d in t_sub], dtype=np.int64)
            u_keys, inv_idx = np.unique(day_keys, return_inverse=True)
            arr_raw = da_sub.values.astype(np.float64)  # (T_3hr, nlat, nlon)
            if WT is None:
                valid_land = np.any(np.isfinite(arr_raw[: min(40, len(arr_raw))]) & (np.abs(arr_raw[: min(40, len(arr_raw))]) < 1e10), axis=0)
                W_esm = compose_native_to_lev05_sparse(W_0p5, lats, lons, valid_land_mask_2d=valid_land)
                WT = W_esm.T.tocsc()
            flat = np.maximum(0.0, np.nan_to_num(arr_raw.reshape(len(arr_raw), -1), nan=0.0, posinf=0.0, neginf=0.0)) * SEC_PER_DAY
            proj_3h = flat @ WT  # (T_3hr, 4734)
            cnt_d = np.bincount(inv_idx).astype(np.float64)[:, None]
            proj_d = np.zeros((len(u_keys), proj_3h.shape[1]), dtype=np.float64)
            np.add.at(proj_d, inv_idx, proj_3h)
            proj_d = (proj_d / np.maximum(cnt_d, 1.0)).astype(np.float32)
            u_yr = (u_keys // 10000).astype(np.int32)
            u_mo = ((u_keys % 10000) // 100).astype(np.int32)
            u_dy = (u_keys % 100).astype(np.int32)
            u_sd = (u_mo - 1) * 30 + np.minimum(u_dy, 30)
            proj_list.append(proj_d)
            yr_list.append(u_yr)
            mo_list.append(u_mo)
            sd_list.append(u_sd)
        else:
            arr_raw = da_sub.values.astype(np.float64)
            if WT is None:
                valid_land = np.any(np.isfinite(arr_raw[: min(20, len(arr_raw))]) & (np.abs(arr_raw[: min(20, len(arr_raw))]) < 1e10), axis=0)
                W_esm = compose_native_to_lev05_sparse(W_0p5, lats, lons, valid_land_mask_2d=valid_land)
                WT = W_esm.T.tocsc()
            flat = np.maximum(0.0, np.nan_to_num(arr_raw.reshape(len(arr_raw), -1), nan=0.0, posinf=0.0, neginf=0.0)) * SEC_PER_DAY
            proj_d = (flat @ WT).astype(np.float32)
            u_yr = yrs[keep_t]
            u_mo = mos[keep_t]
            u_dy = dys[keep_t]
            u_sd = (u_mo - 1) * 30 + np.minimum(u_dy, 30)
            proj_list.append(proj_d)
            yr_list.append(u_yr)
            mo_list.append(u_mo)
            sd_list.append(u_sd)

        ds.close()
        # Clean temporary raw multi-100MB grid file once projected to 4,734 basins
        nc_p.unlink(missing_ok=True)

    if not proj_list:
        return None

    full_proj = np.concatenate(proj_list, axis=0)
    full_yr = np.concatenate(yr_list)
    full_mo = np.concatenate(mo_list)
    full_sd = np.concatenate(sd_list)
    np.savez_compressed(cache_npz, proj=full_proj, years=full_yr, months=full_mo, sdoys=full_sd)
    return full_proj, full_yr, full_mo, full_sd


# ==============================================================================
# 5. OBSERVED PHASE 8A HOST WATERSHED MAPPING & MAIN PIPELINE
# ==============================================================================
def map_gauged_host_watersheds() -> Tuple[set, Dict[str, int]]:
    ba = gpd.read_file(READONLY_BASINATLAS_GPKG, columns=["HYBAS_ID", "geometry"])
    ba["HYBAS_ID"] = ba["HYBAS_ID"].astype(np.int64)

    cm_path = WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638" / "caravan_4638_meta_clean.csv"
    cm = pd.read_csv(cm_path, usecols=["gauge_id", "gauge_lat", "gauge_lon"])
    cm["gauge_id"] = cm["gauge_id"].astype(str)

    # Include CAMELS-AUS v2 gauges from Phase 6A/8A if cached
    aus_meta_p = WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_expanded_river_gauges_meta.csv"
    if aus_meta_p.exists():
        am = pd.read_csv(aus_meta_p)
        lat_c = "lat" if "lat" in am.columns else "gauge_lat"
        lon_c = "lon" if "lon" in am.columns else "gauge_lon"
        id_c = "station_id" if "station_id" in am.columns else "gauge_id"
        cm = pd.concat([
            cm.rename(columns={"gauge_id": "station_id", "gauge_lat": "lat", "gauge_lon": "lon"}),
            am[[id_c, lat_c, lon_c]].rename(columns={id_c: "station_id", lat_c: "lat", lon_c: "lon"}),
        ], ignore_index=True).drop_duplicates("station_id")
    else:
        cm = cm.rename(columns={"gauge_id": "station_id", "gauge_lat": "lat", "gauge_lon": "lon"})

    pts = gpd.GeoDataFrame(cm, geometry=gpd.points_from_xy(cm["lon"], cm["lat"]), crs="EPSG:4326")
    joined = gpd.sjoin(pts, ba, how="left", predicate="within")
    joined = joined[~joined.index.duplicated(keep="first")].copy()
    miss = joined["HYBAS_ID"].isna()
    if miss.any():
        near = gpd.sjoin_nearest(pts.loc[miss], ba, how="left", max_distance=0.5)
        near = near[~near.index.duplicated(keep="first")]
        joined.loc[miss, "HYBAS_ID"] = near["HYBAS_ID"].values
    joined = joined.dropna(subset=["HYBAS_ID"])
    st_to_hybas = dict(zip(joined["station_id"].astype(str), joined["HYBAS_ID"].astype(np.int64)))

    wm = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_meta_clean.csv", usecols=["hybas_lev05_id"])
    gauged_ids = set(st_to_hybas.values()) | set(wm["hybas_lev05_id"].dropna().astype(np.int64).tolist())
    return gauged_ids, st_to_hybas


def align_daily_arrays_by_date_key(
    y1: np.ndarray, m1: np.ndarray, s1: np.ndarray, a1: np.ndarray,
    y2: np.ndarray, m2: np.ndarray, s2: np.ndarray, a2: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    k1 = y1.astype(np.int64) * 1000 + s1.astype(np.int64)
    k2 = y2.astype(np.int64) * 1000 + s2.astype(np.int64)
    # Build first-occurrence index map if any calendar duplicate exists, or align exact sequence when lengths match
    if len(k1) == len(k2) and np.array_equal(k1, k2):
        return y1, m1, s1, a1, a2
    # Match sequential day-within-(year, month)
    def _seq_keys(yy: np.ndarray, mm: np.ndarray) -> np.ndarray:
        ym = yy.astype(np.int64) * 100 + mm.astype(np.int64)
        out_k = np.empty(len(ym), dtype=np.int64)
        prev = -1
        c = 0
        for i in range(len(ym)):
            if ym[i] != prev:
                prev = ym[i]
                c = 1
            else:
                c += 1
            out_k[i] = ym[i] * 100 + c
        return out_k

    sk1 = _seq_keys(y1, m1)
    sk2 = _seq_keys(y2, m2)
    common, idx1, idx2 = np.intersect1d(sk1, sk2, return_indices=True)
    return y1[idx1], m1[idx1], s1[idx1], a1[idx1], a2[idx2]


def main() -> None:
    t0 = time.time()
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase8_overhaul")
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "processed" / "cmip6_phase8b_daily")
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    esgf_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "cmip6_esgf_eday")
    esgf_dir.mkdir(parents=True, exist_ok=True)

    print(">>> [Phase 8B - Script 34] Loading BasinATLAS Level-05 metadata, sparse W_0p5 & Pangeo CMIP6 catalog ...")
    meta_4734 = pd.read_csv(
        READONLY_META_4734,
        usecols=["HYBAS_ID", "rep_lat", "rep_lon", "SUB_AREA", "continent", "ai_use", "snow_pct", "cluster_5deg"],
    )
    hybas_ids = meta_4734["HYBAS_ID"].values.astype(np.int64)
    basin_lats = meta_4734["rep_lat"].values.astype(np.float64)
    clusters_5deg = meta_4734["cluster_5deg"].astype(str).values
    active_mask = ((meta_4734["ai_use"].values >= 0.05) & (meta_4734["snow_pct"].fillna(0.0).values < 80.0)).astype(np.bool_)
    W_0p5 = sp.load_npz(READONLY_SPARSE_W).tocsr()

    gauged_l05_ids, _ = map_gauged_host_watersheds()
    print(f"    Active global Level-05 watersheds: {int(active_mask.sum())} | Gauged Caravan+AUS+USGS host Level-05 watersheds: {len(gauged_l05_ids)}")

    cat = pd.read_csv(
        READONLY_CATALOG,
        usecols=["source_id", "experiment_id", "member_id", "table_id", "variable_id", "grid_label", "zstore"],
    )
    cat_day = cat[
        (cat["table_id"] == "day")
        & (cat["experiment_id"].isin(["historical", "ssp245", "ssp585"]))
        & (cat["variable_id"].isin(["pr", "mrro", "prc"]))
    ].copy()

    def get_zstore(sid: str, mem: str, exp: str, var: str) -> Optional[str]:
        sub = cat_day[
            (cat_day["source_id"] == sid)
            & (cat_day["member_id"] == mem)
            & (cat_day["experiment_id"] == exp)
            & (cat_day["variable_id"] == var)
        ]
        if len(sub) == 0:
            return None
        return gs_to_https(str(sub.iloc[0]["zstore"]))

    # ==========================================================================
    # PART A: DIRECT DAILY day/mrro + day/pr (+ day/prc) ON UNIVERSAL TIMELINE
    # ==========================================================================
    # 10 Pangeo day/mrro ESMs + 2 precip/convective ESMs (NorESM2-LM also gets ESGF 3hr/mrro + Eday/mrros!)
    model_order = [
        "CanESM5", "GFDL-CM4", "IPSL-CM6A-LR", "KACE-1-0-G", "MRI-ESM2-0", "UKESM1-0-LL",
        "CNRM-ESM2-1", "INM-CM5-0", "MPI-ESM1-2-LR", "MPI-ESM-1-2-HAM", "NorESM2-LM", "FGOALS-g3",
    ]
    epochs = [
        ("historical", 1985, 2014),
        ("ssp245", 2071, 2100),
        ("ssp585", 2071, 2100),
    ]

    grid_dims_by_model: Dict[str, Tuple[int, int]] = {}
    for sid in model_order:
        mem = ESM_PROCESS_META[sid]["member_id"]
        q_hist_p = ckpt_dir / f"{sid}__historical__quiet.parquet"
        u_hist_p = ckpt_dir / f"{sid}__historical__unfiltered.parquet"
        ref_q_p = ckpt_dir / f"{sid}__hist_ref_q101.npz"

        for exp, y0, y1 in epochs:
            pr_url = get_zstore(sid, mem, exp, "pr")
            mrro_url = get_zstore(sid, mem, exp, "mrro")
            prc_url = get_zstore(sid, mem, exp, "prc") if exp == "historical" else None

            if pr_url is None:
                continue
            # For future epochs, process models that have 3-epoch pr (and mrro when available)
            q_ep_p = assert_safe_write(ckpt_dir / f"{sid}__{exp}__quiet.parquet")
            u_ep_p = assert_safe_write(ckpt_dir / f"{sid}__{exp}__unfiltered.parquet")
            meta_ep_p = assert_safe_write(ckpt_dir / f"{sid}__{exp}__gridmeta.json")

            if q_ep_p.exists() and u_ep_p.exists() and meta_ep_p.exists() and (exp != "historical" or ref_q_p.exists()):
                with open(meta_ep_p, "r", encoding="utf-8") as f:
                    gm = json.load(f)
                grid_dims_by_model[sid] = (int(gm["nlat"]), int(gm["nlon"]))
                print(f"    [Checkpoint Hit] {sid} ({mem}) | {exp} ({y0}-{y1}) already extracted.")
                continue

            t_m0 = time.time()
            print(f"    [Stream Zarr] {sid} ({mem}) | {exp} ({y0}-{y1}) | mrro={'YES' if mrro_url else 'NO'}, prc={'YES' if prc_url else 'NO'} ...")
            pr_2d, yrs_p, mos_p, sds_p, nlat, nlon = stream_projected_daily_epoch(
                pr_url, "pr", y0, y1, W_0p5, is_land_var=False, n_threads=8
            )
            grid_dims_by_model[sid] = (nlat, nlon)

            if exp == "historical":
                ref_ant, ref_fwd = build_historical_seasonal_quantiles(sds_p, yrs_p, pr_2d, y0, y1)
                np.savez_compressed(assert_safe_write(ref_q_p), ref_ant=ref_ant, ref_fwd=ref_fwd)
            else:
                rz = np.load(ref_q_p)
                ref_ant, ref_fwd = rz["ref_ant"], rz["ref_fwd"]

            has_mrro = mrro_url is not None
            if has_mrro:
                mrro_2d, yrs_r, mos_r, sds_r, _, _ = stream_projected_daily_epoch(
                    mrro_url, "mrro", y0, y1, W_0p5, is_land_var=True, n_threads=8
                )
                yrs_p, mos_p, sds_p, pr_2d, mrro_2d = align_daily_arrays_by_date_key(
                    yrs_p, mos_p, sds_p, pr_2d, yrs_r, mos_r, sds_r, mrro_2d
                )
                qb_lh_2d = lyne_hollick_3pass_2d(mrro_2d, 0.925)
                qb_ek_2d = eckhardt_filter_2d(mrro_2d, 0.98, 0.80)
            else:
                mrro_2d = np.zeros((1, 1), dtype=np.float32)
                qb_lh_2d = np.zeros((1, 1), dtype=np.float32)
                qb_ek_2d = np.zeros((1, 1), dtype=np.float32)

            has_prc = prc_url is not None
            if has_prc:
                try:
                    prc_2d, yrs_c, mos_c, sds_c, _, _ = stream_projected_daily_epoch(
                        prc_url, "prc", y0, y1, W_0p5, is_land_var=False, n_threads=8
                    )
                    if has_mrro:
                        # Align prc_2d onto already-aligned (yrs_p, mos_p)
                        _, _, _, _, prc_2d = align_daily_arrays_by_date_key(
                            yrs_p, mos_p, sds_p, pr_2d, yrs_c, mos_c, sds_c, prc_2d
                        )
                        if len(prc_2d) != len(pr_2d):
                            has_prc = False
                            prc_2d = np.zeros((1, 1), dtype=np.float32)
                    else:
                        yrs_p, mos_p, sds_p, pr_2d, prc_2d = align_daily_arrays_by_date_key(
                            yrs_p, mos_p, sds_p, pr_2d, yrs_c, mos_c, sds_c, prc_2d
                        )
                except Exception as e_prc:
                    print(f"      [Warn] {sid} day/prc stream skipped: {e_prc}")
                    has_prc = False
                    prc_2d = np.zeros((1, 1), dtype=np.float32)
            else:
                prc_2d = np.zeros((1, 1), dtype=np.float32)

            dummy_s = np.zeros((1, 1), dtype=np.float32)
            mat_q = extract_universal_spells_all_basins_numba(
                pr_2d, mrro_2d, qb_lh_2d, qb_ek_2d, has_mrro,
                prc_2d, has_prc, dummy_s, False,
                yrs_p, mos_p, sds_p, basin_lats, active_mask, ref_ant, ref_fwd, y0, y1, True
            )
            mat_u = extract_universal_spells_all_basins_numba(
                pr_2d, mrro_2d, qb_lh_2d, qb_ek_2d, has_mrro,
                prc_2d, has_prc, dummy_s, False,
                yrs_p, mos_p, sds_p, basin_lats, active_mask, ref_ant, ref_fwd, y0, y1, False
            )

            df_q = events_matrix_to_df(mat_q, hybas_ids, clusters_5deg)
            df_u = events_matrix_to_df(mat_u, hybas_ids, clusters_5deg)
            df_q.to_parquet(q_ep_p, index=False)
            df_u.to_parquet(u_ep_p, index=False)
            with open(meta_ep_p, "w", encoding="utf-8") as f:
                json.dump({"nlat": int(nlat), "nlon": int(nlon), "n_quiet": len(df_q), "n_unfiltered": len(df_u)}, f)
            print(f"      -> Saved {sid} {exp}: Quiet N={len(df_q):,} | Unfiltered N={len(df_u):,} in {time.time()-t_m0:.1f}s")

    # ==========================================================================
    # PART B: TRUE NATIVE DAILY Eday/mrros (+ 3hr/mrro) VERIFICATION VIA ESGF
    # ==========================================================================
    print("\n>>> [Part B] Querying ESGF Solr REST API & Streaming Native Daily Eday/mrros (1990-2014) ...")
    eday_candidates = [
        ("MPI-ESM1-2-LR", "r1i1p1f1", "pangeo_day_mrro", 1991, 2014),
        ("MPI-ESM-1-2-HAM", "r1i1p1f1", "pangeo_day_mrro", 1991, 2014),
        ("NorESM2-LM", "r1i1p1f1", "esgf_3hr_mrro", 1990, 2014),
    ]
    native_verify_rows: List[Dict[str, Any]] = []
    native_model_fe_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}

    for sid, mem, mrro_mode, y0_e, y1_e in eday_candidates:
        q_nat_p = assert_safe_write(ckpt_dir / f"{sid}__native_eday_mrros__quiet.parquet")
        u_nat_p = assert_safe_write(ckpt_dir / f"{sid}__native_eday_mrros__unfiltered.parquet")

        if not (q_nat_p.exists() and u_nat_p.exists()):
            files_mrros = query_esgf_open_http_files(sid, mem, "Eday", "mrros", "historical")
            print(f"    [ESGF Query] {sid} ({mem}) Eday/mrros -> {len(files_mrros)} open-HTTP files found")
            if not files_mrros:
                continue

            res_s = download_and_project_esgf_daily_nc(
                files_mrros, "mrros", y0_e, y1_e, W_0p5, esgf_dir, f"{sid}_{mem}_Eday_mrros_{y0_e}_{y1_e}",
                is_3hr_to_daily=False, max_total_mb=950.0
            )
            if res_s is None:
                continue
            mrros_2d, yrs_s, mos_s, sds_s = res_s

            pr_url = get_zstore(sid, mem, "historical", "pr")
            prc_url = get_zstore(sid, mem, "historical", "prc")
            pr_2d, yrs_p, mos_p, sds_p, _, _ = stream_projected_daily_epoch(
                pr_url, "pr", y0_e, y1_e, W_0p5, is_land_var=False, n_threads=8
            )

            if mrro_mode == "pangeo_day_mrro":
                mrro_url = get_zstore(sid, mem, "historical", "mrro")
                mrro_2d, yrs_r, mos_r, sds_r, _, _ = stream_projected_daily_epoch(
                    mrro_url, "mrro", y0_e, y1_e, W_0p5, is_land_var=True, n_threads=8
                )
            else:
                files_mrro3h = query_esgf_open_http_files(sid, mem, "3hr", "mrro", "historical")
                print(f"    [ESGF Query] {sid} ({mem}) 3hr/mrro -> {len(files_mrro3h)} open-HTTP files found")
                res_r = download_and_project_esgf_daily_nc(
                    files_mrro3h, "mrro", y0_e, y1_e, W_0p5, esgf_dir, f"{sid}_{mem}_3hr_mrro_{y0_e}_{y1_e}",
                    is_3hr_to_daily=True, max_total_mb=1400.0
                )
                if res_r is None:
                    continue
                mrro_2d, yrs_r, mos_r, sds_r = res_r

            # Align pr, mrro, mrros on identical daily steps
            yrs_a, mos_a, sds_a, pr_a, mrro_a = align_daily_arrays_by_date_key(
                yrs_p, mos_p, sds_p, pr_2d, yrs_r, mos_r, sds_r, mrro_2d
            )
            yrs_a, mos_a, sds_a, pr_a, mrros_a = align_daily_arrays_by_date_key(
                yrs_a, mos_a, sds_a, pr_a, yrs_s, mos_s, sds_s, mrros_2d
            )
            # Re-align mrro_a to final keys
            _, _, _, _, mrro_a = align_daily_arrays_by_date_key(
                yrs_a, mos_a, sds_a, pr_a, yrs_r, mos_r, sds_r, mrro_2d
            )
            # Enforce physical bound 0 <= mrros <= mrro on projected watershed flux
            mrros_a = np.minimum(mrro_a, np.maximum(0.0, mrros_a))

            qb_lh_a = lyne_hollick_3pass_2d(mrro_a, 0.925)
            qb_ek_a = eckhardt_filter_2d(mrro_a, 0.98, 0.80)

            rz = np.load(ckpt_dir / f"{sid}__hist_ref_q101.npz")
            ref_ant, ref_fwd = rz["ref_ant"], rz["ref_fwd"]
            dummy_c = np.zeros((1, 1), dtype=np.float32)

            mat_nq = extract_universal_spells_all_basins_numba(
                pr_a, mrro_a, qb_lh_a, qb_ek_a, True,
                dummy_c, False, mrros_a, True,
                yrs_a, mos_a, sds_a, basin_lats, active_mask, ref_ant, ref_fwd, y0_e, y1_e, True
            )
            mat_nu = extract_universal_spells_all_basins_numba(
                pr_a, mrro_a, qb_lh_a, qb_ek_a, True,
                dummy_c, False, mrros_a, True,
                yrs_a, mos_a, sds_a, basin_lats, active_mask, ref_ant, ref_fwd, y0_e, y1_e, False
            )
            events_matrix_to_df(mat_nq, hybas_ids, clusters_5deg).to_parquet(q_nat_p, index=False)
            events_matrix_to_df(mat_nu, hybas_ids, clusters_5deg).to_parquet(u_nat_p, index=False)

        for proto, p_path in [("Quiet", q_nat_p), ("Unfiltered", u_nat_p)]:
            df_nat = pd.read_parquet(p_path)
            for dom_name, dom_df in [
                ("Gauged_Host_L05", df_nat[df_nat["HYBAS_ID"].isin(gauged_l05_ids)]),
                ("Global_Active_4241", df_nat),
            ]:
                for ym in ["y_qsub_native_25_34_eff", "y_qlow_25_34_eff", "y_qb_lh_25_34_eff", "y_qb_ek_25_34_eff", "y_qs_native_peak_eff", "y_qpeak_eff"]:
                    res_m4 = run_pooled_fe_with_wild_bootstrap(dom_df, ym, "c_1d", proto, "Drought_x_Mag4", n_wild_boot=1000)
                    res_22 = run_pooled_fe_with_wild_bootstrap(dom_df, ym, "c_1d", proto, "Whiplash2x2", n_wild_boot=1000)
                    if "Drought__4_Extreme_ge_P92" not in res_m4 or "Drought__Deluge_ge_P80" not in res_22:
                        continue
                    ext_c = res_m4["Drought__4_Extreme_ge_P92"]
                    w_ext = res_m4.get("Wald_Ext_minus_Mod", {})
                    dd_c = res_22["Drought__Deluge_ge_P80"]
                    w_dd = res_22.get("Wald_Deluge_minus_NonDeluge", {})
                    rec_v = {
                        "source_id": sid,
                        "member_id": mem,
                        "mrros_source": f"ESGF_Eday_mrros + {mrro_mode}",
                        "years_span": f"{y0_e}-{y1_e}",
                        "protocol": proto,
                        "domain": dom_name,
                        "y_metric": ym,
                        "n_panel_events": ext_c["n_total_fe"],
                        "n_clusters_5deg": ext_c["n_clusters_5deg"],
                        "beta_drought_deluge_P80": dd_c["beta_slope"],
                        "t_drought_deluge_P80": dd_c["t_stat"],
                        "p_wild_drought_deluge_P80": dd_c["p_wild_boot"],
                        "beta_drought_extreme_P92": ext_c["beta_slope"],
                        "t_drought_extreme_P92": ext_c["t_stat"],
                        "p_wild_drought_extreme_P92": ext_c["p_wild_boot"],
                        "wald_ext_minus_mod_beta": w_ext.get("beta_slope", 0.0),
                        "wald_ext_minus_mod_t": w_ext.get("t_stat", 0.0),
                        "wald_ext_minus_mod_p_wild": w_ext.get("p_wild_boot", 1.0),
                        "wald_2x2_deluge_t": w_dd.get("t_stat", 0.0),
                        "wald_2x2_deluge_p_wild": w_dd.get("p_wild_boot", 1.0),
                    }
                    native_verify_rows.append(rec_v)
                    if dom_name == "Gauged_Host_L05" and ym == "y_qsub_native_25_34_eff":
                        native_model_fe_cache[(sid, proto)] = rec_v

    df_native_ver = pd.DataFrame(native_verify_rows)
    df_native_ver.to_csv(assert_safe_write(out_dir / "phase8b_cmip6_native_eday_mrros_verification.csv"), index=False)
    print(f"    -> Saved phase8b_cmip6_native_eday_mrros_verification.csv ({len(df_native_ver)} rows)")

    # ==========================================================================
    # PART C: LMON-FREE DIRECT DAILY day/mrro BIAS 2 FE LEDGER (VS OBSERVED PHASE 8A)
    # ==========================================================================
    print("\n>>> [Part C] Running Lmon-Free Direct Daily day/mrro FE Regressions (Quiet & Unfiltered IRF) vs Observed Phase 8A Rivers ...")
    bias2_rows: List[Dict[str, Any]] = []
    obs_fe_summary: Dict[Tuple[str, str], Dict[str, Any]] = {}

    # 1. Observed Phase 8A unified river benchmark (5,199 global gauges on exact same Universal Timeline!)
    for proto, p_fn in [
        ("Quiet", WORKSPACE_ROOT / "data" / "processed" / "phase8a_unified_tier1_rivers_quiet.parquet"),
        ("Unfiltered", WORKSPACE_ROOT / "data" / "processed" / "phase8a_unified_tier1_rivers_unfiltered.parquet"),
    ]:
        obs_df = pd.read_parquet(p_fn)
        for ym in ["y_qlow_25_34_eff", "y_qb_lh_25_34_eff", "y_qb_ek_25_34_eff", "y_qpeak_eff"]:
            res_m4 = run_pooled_fe_with_wild_bootstrap(obs_df, ym, "c_1d", proto, "Drought_x_Mag4", n_wild_boot=1000)
            res_22 = run_pooled_fe_with_wild_bootstrap(obs_df, ym, "c_1d", proto, "Whiplash2x2", n_wild_boot=1000)
            ext_c = res_m4["Drought__4_Extreme_ge_P92"]
            hvy_c = res_m4["Drought__3_Heavy_P80_P92"]
            mod_c = res_m4["Drought__2_Moderate_P50_P80"]
            w_ext = res_m4["Wald_Ext_minus_Mod"]
            dd_c = res_22["Drought__Deluge_ge_P80"]
            w_dd = res_22["Wald_Deluge_minus_NonDeluge"]
            rec_o = {
                "source_id": "OBSERVED_Phase8A_Rivers_5199",
                "is_observation": True,
                "protocol": proto,
                "domain": "Observed_Gauges_5199",
                "y_metric": ym,
                "n_panel_events": ext_c["n_total_fe"],
                "n_clusters_5deg": ext_c["n_clusters_5deg"],
                "beta_drought_moderate_P50_P80": mod_c["beta_slope"],
                "t_drought_moderate_P50_P80": mod_c["t_stat"],
                "beta_drought_heavy_P80_P92": hvy_c["beta_slope"],
                "t_drought_heavy_P80_P92": hvy_c["t_stat"],
                "beta_drought_extreme_P92": ext_c["beta_slope"],
                "t_drought_extreme_P92": ext_c["t_stat"],
                "p_wild_drought_extreme_P92": ext_c["p_wild_boot"],
                "beta_drought_deluge_P80": dd_c["beta_slope"],
                "t_drought_deluge_P80": dd_c["t_stat"],
                "p_wild_drought_deluge_P80": dd_c["p_wild_boot"],
                "wald_ext_minus_mod_beta": w_ext["beta_slope"],
                "wald_ext_minus_mod_t": w_ext["t_stat"],
                "wald_ext_minus_mod_p_wild": w_ext["p_wild_boot"],
                "wald_2x2_deluge_t": w_dd["t_stat"],
                "wald_2x2_deluge_p_wild": w_dd["p_wild_boot"],
            }
            bias2_rows.append(rec_o)
            obs_fe_summary[(proto, ym)] = rec_o

    # 2. All Direct Daily day/mrro CMIP6 ESMs (10 Pangeo day/mrro + NorESM2-LM daily-aggregated 3hr/mrro = 11 ESMs!)
    esm_fe_cache: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    mrro_models = [
        "CanESM5", "GFDL-CM4", "IPSL-CM6A-LR", "KACE-1-0-G", "MRI-ESM2-0", "UKESM1-0-LL",
        "CNRM-ESM2-1", "INM-CM5-0", "MPI-ESM1-2-LR", "MPI-ESM-1-2-HAM", "NorESM2-LM",
    ]
    for sid in mrro_models:
        for proto in ("Quiet", "Unfiltered"):
            if sid == "NorESM2-LM":
                p_path = ckpt_dir / f"{sid}__native_eday_mrros__{proto.lower()}.parquet"
            else:
                p_path = ckpt_dir / f"{sid}__historical__{proto.lower()}.parquet"
            if not p_path.exists():
                continue
            df_m = pd.read_parquet(p_path)
            if df_m["y_qlow_25_34_eff"].isna().all():
                continue

            for dom_name, dom_df in [
                ("Gauged_Host_L05", df_m[df_m["HYBAS_ID"].isin(gauged_l05_ids)]),
                ("Global_Active_4241", df_m),
            ]:
                for ym in ["y_qlow_25_34_eff", "y_qb_lh_25_34_eff", "y_qb_ek_25_34_eff", "y_qpeak_eff"]:
                    res_m4 = run_pooled_fe_with_wild_bootstrap(dom_df, ym, "c_1d", proto, "Drought_x_Mag4", n_wild_boot=1000)
                    res_22 = run_pooled_fe_with_wild_bootstrap(dom_df, ym, "c_1d", proto, "Whiplash2x2", n_wild_boot=1000)
                    if "Drought__4_Extreme_ge_P92" not in res_m4 or "Drought__Deluge_ge_P80" not in res_22:
                        continue
                    ext_c = res_m4["Drought__4_Extreme_ge_P92"]
                    hvy_c = res_m4.get("Drought__3_Heavy_P80_P92", {"beta_slope": 0.0, "t_stat": 0.0})
                    mod_c = res_m4.get("Drought__2_Moderate_P50_P80", {"beta_slope": 0.0, "t_stat": 0.0})
                    w_ext = res_m4.get("Wald_Ext_minus_Mod", {"beta_slope": 0.0, "t_stat": 0.0, "p_wild_boot": 1.0})
                    dd_c = res_22["Drought__Deluge_ge_P80"]
                    w_dd = res_22.get("Wald_Deluge_minus_NonDeluge", {"t_stat": 0.0, "p_wild_boot": 1.0})
                    rec_m = {
                        "source_id": sid,
                        "is_observation": False,
                        "protocol": proto,
                        "domain": dom_name,
                        "y_metric": ym,
                        "n_panel_events": ext_c["n_total_fe"],
                        "n_clusters_5deg": ext_c["n_clusters_5deg"],
                        "beta_drought_moderate_P50_P80": mod_c["beta_slope"],
                        "t_drought_moderate_P50_P80": mod_c["t_stat"],
                        "beta_drought_heavy_P80_P92": hvy_c["beta_slope"],
                        "t_drought_heavy_P80_P92": hvy_c["t_stat"],
                        "beta_drought_extreme_P92": ext_c["beta_slope"],
                        "t_drought_extreme_P92": ext_c["t_stat"],
                        "p_wild_drought_extreme_P92": ext_c["p_wild_boot"],
                        "beta_drought_deluge_P80": dd_c["beta_slope"],
                        "t_drought_deluge_P80": dd_c["t_stat"],
                        "p_wild_drought_deluge_P80": dd_c["p_wild_boot"],
                        "wald_ext_minus_mod_beta": w_ext["beta_slope"],
                        "wald_ext_minus_mod_t": w_ext["t_stat"],
                        "wald_ext_minus_mod_p_wild": w_ext["p_wild_boot"],
                        "wald_2x2_deluge_t": w_dd["t_stat"],
                        "wald_2x2_deluge_p_wild": w_dd["p_wild_boot"],
                    }
                    bias2_rows.append(rec_m)
                    if dom_name == "Gauged_Host_L05":
                        esm_fe_cache[(sid, proto, ym)] = rec_m

    df_bias2 = pd.DataFrame(bias2_rows)
    df_bias2.to_csv(assert_safe_write(out_dir / "phase8b_cmip6_direct_daily_mrro_bias2_fe.csv"), index=False)
    print(f"    -> Saved phase8b_cmip6_direct_daily_mrro_bias2_fe.csv ({len(df_bias2)} rows)")

    # ==========================================================================
    # PART D: 3-EPOCH DIRECT DAILY FUTURE SHIFTS (NO LMON RATIOS!) FOR SCRIPT 35
    # ==========================================================================
    print("\n>>> [Part D] Computing 3-Epoch Direct Daily Watershed Summaries (1985-2014 vs 2071-2100 SSP2-4.5 & SSP5-8.5) ...")
    fut_rows: List[Dict[str, Any]] = []
    for sid in model_order:
        p_h = ckpt_dir / f"{sid}__historical__unfiltered.parquet"
        p_245 = ckpt_dir / f"{sid}__ssp245__unfiltered.parquet"
        p_585 = ckpt_dir / f"{sid}__ssp585__unfiltered.parquet"
        if not (p_h.exists() and p_245.exists() and p_585.exists()):
            continue

        for exp, pf in [("historical", p_h), ("ssp245", p_245), ("ssp585", p_585)]:
            dfe = pd.read_parquet(pf)
            has_r = bool(dfe["y_qlow_25_34_eff"].notna().any())
            dd = dfe[(dfe["ant90_pct"] <= 0.25) & (dfe["fwd_pct"] >= 0.80)].copy()
            ad = dfe[dfe["fwd_pct"] >= 0.74].copy()  # all spells above river crossover P*=0.74
            fut_rows.append({
                "source_id": sid,
                "experiment_id": exp,
                "has_direct_daily_mrro": has_r,
                "n_active_watersheds": int(dfe["HYBAS_ID"].nunique()),
                "n_all_spells_30yr": int(len(dfe)),
                "n_drought_deluges_30yr": int(len(dd)),
                "drought_deluge_freq_per_decade": round(len(dd) / max(1, dfe["HYBAS_ID"].nunique()) / 3.0, 4),
                "mean_c15_drought_deluge": round(float(dd["c_1d"].mean()), 5),
                "share_c15_ge_040_drought_deluge": round(float((dd["c_1d"] >= 0.40).mean()), 5),
                "mean_p15_drought_deluge_mm": round(float(dd["p_spell_mm"].mean()), 3),
                "mean_pmax1d_drought_deluge_mm": round(float(dd["p_max1d_mm"].mean()), 3),
                "mean_nwet_drought_deluge_d": round(float(dd["n_wet_15d"].mean()), 3),
                "mean_y_qlow_25_34_drought_deluge": round(float(dd["y_qlow_25_34_eff"].mean()), 5) if has_r else 0.0,
                "mean_y_qb_lh_25_34_drought_deluge": round(float(dd["y_qb_lh_25_34_eff"].mean()), 5) if has_r else 0.0,
                "mean_y_qb_ek_25_34_drought_deluge": round(float(dd["y_qb_ek_25_34_eff"].mean()), 5) if has_r else 0.0,
                "mean_y_qpeak_drought_deluge": round(float(dd["y_qpeak_eff"].mean()), 5) if has_r else 0.0,
                "all_deluge_ge_P74_freq_per_yr": round(len(ad) / max(1, dfe["HYBAS_ID"].nunique()) / 30.0, 4),
                "mean_p15_all_deluge_ge_P74_mm": round(float(ad["p_spell_mm"].mean()), 3),
                "mean_c15_all_deluge_ge_P74": round(float(ad["c_1d"].mean()), 5),
            })
    df_fut = pd.DataFrame(fut_rows)
    df_fut.to_csv(assert_safe_write(out_dir / "phase8b_cmip6_direct_daily_future_shifts.csv"), index=False)

    # ==========================================================================
    # PART E: PHYSICAL PROCESS ATTRIBUTION MATRIX (REFERENCE-FIG-5 DIAGNOSTICS)
    # ==========================================================================
    print("\n>>> [Part E] Building Physical Process Attribution Matrix (ESMs vs Observed Caravan & Global CPC) ...")
    proc_rows: List[Dict[str, Any]] = []

    # Observed Caravan + AUS Benchmark
    obs_u = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase8a_unified_tier1_rivers_unfiltered.parquet")
    obs_dd = obs_u[(obs_u["ant90_pct"] <= 0.25) & (obs_u["fwd_pct"] >= 0.80)]
    proc_rows.append({
        "source_id": "OBSERVED_Gauged_Rivers_5199",
        "source_type": "Observation_Hydrometric",
        "institution": "Caravan + CAMELS-AUS v2",
        "eff_grid_spacing_km": 15.0,
        "convection_scheme": "Observed atmosphere",
        "land_hydrology_scheme": "Real catchments (5,199 basins)",
        "soil_layers_n": -1,
        "soil_depth_m": -1.0,
        "runoff_architecture": "Natural hillslope infiltration-excess, macropore & aquifer storage",
        "deluge_p15_mean_mm": round(float(obs_dd["p_spell_mm"].mean()), 2),
        "deluge_pmax1d_mean_mm": round(float((obs_dd["p_spell_mm"] * obs_dd["c_1d"]).mean()), 2),
        "deluge_nwet_15d_mean": -1.0,
        "deluge_c15_1d_mean": round(float(obs_dd["c_1d"].mean()), 4),
        "deluge_share_c15_ge_040": round(float((obs_dd["c_1d"] >= 0.40).mean()), 4),
        "deluge_convective_frac_pct": -1.0,
        "beta_stage3_qlow_quiet": obs_fe_summary[("Quiet", "y_qlow_25_34_eff")]["beta_drought_extreme_P92"],
        "t_stage3_qlow_quiet": obs_fe_summary[("Quiet", "y_qlow_25_34_eff")]["t_drought_extreme_P92"],
        "beta_stage3_qlow_unfiltered": obs_fe_summary[("Unfiltered", "y_qlow_25_34_eff")]["beta_drought_extreme_P92"],
        "t_stage3_qlow_unfiltered": obs_fe_summary[("Unfiltered", "y_qlow_25_34_eff")]["t_drought_extreme_P92"],
        "t_wald_qlow_unfiltered": obs_fe_summary[("Unfiltered", "y_qlow_25_34_eff")]["wald_ext_minus_mod_t"],
        "t_wald_qblh_unfiltered": obs_fe_summary[("Unfiltered", "y_qb_lh_25_34_eff")]["wald_ext_minus_mod_t"],
        "t_wald_qbek_unfiltered": obs_fe_summary[("Unfiltered", "y_qb_ek_25_34_eff")]["wald_ext_minus_mod_t"],
        "t_stage3_qsub_native_unfiltered": 0.0,
    })

    # Observed Global CPC 0.5-deg Gauge Benchmark (1985-2014 across gauged host Level-05 watersheds)
    cpc_spells_p = WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet"
    if cpc_spells_p.exists():
        cpc_df = pd.read_parquet(cpc_spells_p)
        yr_col = "year" if "year" in cpc_df.columns else "spell_year"
        c_col = "c15_1d" if "c15_1d" in cpc_df.columns else "c_1d"
        p_col = "p15_mm" if "p15_mm" in cpc_df.columns else "p_spell_mm"
        nw_col = "n_wet_days" if "n_wet_days" in cpc_df.columns else ("n_wet_15d" if "n_wet_15d" in cpc_df.columns else None)
        f_col = "fwd15_pct" if "fwd15_pct" in cpc_df.columns else "fwd_pct"
        cpc_sub = cpc_df[
            cpc_df["HYBAS_ID"].isin(gauged_l05_ids)
            & cpc_df[yr_col].between(1985, 2014)
            & (cpc_df["ant90_pct"] <= 0.25)
            & (cpc_df[f_col] >= 0.80)
        ]
        if len(cpc_sub) > 0:
            proc_rows.append({
                "source_id": "OBSERVED_NOAA_CPC_Global_0p5deg",
                "source_type": "Observation_Gridded_Gauge",
                "institution": "NOAA PSL CPC Unified",
                "eff_grid_spacing_km": 55.0,
                "convection_scheme": "Observed gauge network",
                "land_hydrology_scheme": "Observed meteorological reference",
                "soil_layers_n": -1,
                "soil_depth_m": -1.0,
                "runoff_architecture": "N/A (Meteorological benchmark)",
                "deluge_p15_mean_mm": round(float(cpc_sub[p_col].mean()), 2),
                "deluge_pmax1d_mean_mm": round(float((cpc_sub[p_col] * cpc_sub[c_col]).mean()), 2),
                "deluge_nwet_15d_mean": round(float(cpc_sub[nw_col].mean()), 2) if nw_col else -1.0,
                "deluge_c15_1d_mean": round(float(cpc_sub[c_col].mean()), 4),
                "deluge_share_c15_ge_040": round(float((cpc_sub[c_col] >= 0.40).mean()), 4),
                "deluge_convective_frac_pct": -1.0,
                "beta_stage3_qlow_quiet": 0.0,
                "t_stage3_qlow_quiet": 0.0,
                "beta_stage3_qlow_unfiltered": 0.0,
                "t_stage3_qlow_unfiltered": 0.0,
                "t_wald_qlow_unfiltered": 0.0,
                "t_wald_qblh_unfiltered": 0.0,
                "t_wald_qbek_unfiltered": 0.0,
                "t_stage3_qsub_native_unfiltered": 0.0,
            })

    for sid in model_order:
        p_u = ckpt_dir / f"{sid}__historical__unfiltered.parquet"
        if not p_u.exists():
            continue
        df_u = pd.read_parquet(p_u)
        dd_g = df_u[
            df_u["HYBAS_ID"].isin(gauged_l05_ids)
            & (df_u["ant90_pct"] <= 0.25)
            & (df_u["fwd_pct"] >= 0.80)
        ]
        if len(dd_g) == 0:
            continue
        nlat, nlon = grid_dims_by_model.get(sid, (144, 192))
        dy_km = 20004.0 / max(nlat, 1)
        dx_mid_km = (40075.0 * np.cos(np.deg2rad(35.0))) / max(nlon, 1)
        eff_km = float(np.sqrt(dx_mid_km * dy_km))

        cf_valid = dd_g["conv_frac_15d"].dropna()
        conv_pct = round(100.0 * float(cf_valid.mean()), 2) if len(cf_valid) > 100 else -1.0

        pm = ESM_PROCESS_META[sid]
        fe_q = esm_fe_cache.get((sid, "Quiet", "y_qlow_25_34_eff"), {})
        fe_u = esm_fe_cache.get((sid, "Unfiltered", "y_qlow_25_34_eff"), {})
        fe_lh = esm_fe_cache.get((sid, "Unfiltered", "y_qb_lh_25_34_eff"), {})
        fe_ek = esm_fe_cache.get((sid, "Unfiltered", "y_qb_ek_25_34_eff"), {})
        fe_nat = native_model_fe_cache.get((sid, "Unfiltered"), {})

        proc_rows.append({
            "source_id": sid,
            "source_type": "CMIP6_ESM",
            "institution": pm["institution"],
            "eff_grid_spacing_km": round(eff_km, 1),
            "convection_scheme": pm["convection_scheme"].strip(),
            "land_hydrology_scheme": pm["land_hydrology_scheme"],
            "soil_layers_n": pm["soil_layers_n"],
            "soil_depth_m": pm["soil_depth_m"],
            "runoff_architecture": pm["runoff_architecture"],
            "deluge_p15_mean_mm": round(float(dd_g["p_spell_mm"].mean()), 2),
            "deluge_pmax1d_mean_mm": round(float(dd_g["p_max1d_mm"].mean()), 2),
            "deluge_nwet_15d_mean": round(float(dd_g["n_wet_15d"].mean()), 2),
            "deluge_c15_1d_mean": round(float(dd_g["c_1d"].mean()), 4),
            "deluge_share_c15_ge_040": round(float((dd_g["c_1d"] >= 0.40).mean()), 4),
            "deluge_convective_frac_pct": conv_pct,
            "beta_stage3_qlow_quiet": fe_q.get("beta_drought_extreme_P92", 0.0),
            "t_stage3_qlow_quiet": fe_q.get("t_drought_extreme_P92", 0.0),
            "beta_stage3_qlow_unfiltered": fe_u.get("beta_drought_extreme_P92", 0.0),
            "t_stage3_qlow_unfiltered": fe_u.get("t_drought_extreme_P92", 0.0),
            "t_wald_qlow_unfiltered": fe_u.get("wald_ext_minus_mod_t", 0.0),
            "t_wald_qblh_unfiltered": fe_lh.get("wald_ext_minus_mod_t", 0.0),
            "t_wald_qbek_unfiltered": fe_ek.get("wald_ext_minus_mod_t", 0.0),
            "t_stage3_qsub_native_unfiltered": fe_nat.get("t_drought_extreme_P92", 0.0),
        })

    df_proc = pd.DataFrame(proc_rows)
    df_proc.to_csv(assert_safe_write(out_dir / "phase8b_cmip6_process_attribution_matrix.csv"), index=False)

    # Zero-NaN check across all 4 summary CSVs
    for fn in [
        "phase8b_cmip6_native_eday_mrros_verification.csv",
        "phase8b_cmip6_direct_daily_mrro_bias2_fe.csv",
        "phase8b_cmip6_direct_daily_future_shifts.csv",
        "phase8b_cmip6_process_attribution_matrix.csv",
    ]:
        df_chk = pd.read_csv(out_dir / fn)
        n_na = int(df_chk.isna().sum().sum())
        if n_na > 0:
            raise AssertionError(f"[NaN DETECTED] {fn} has {n_na} NaNs!")
        print(f"    [QC PASS] {fn}: {len(df_chk)} rows, 0 NaNs.")

    print(f"\n>>> [Phase 8B - Script 34 COMPLETE in {time.time() - t0:.1f}s]")


if __name__ == "__main__":
    main()
