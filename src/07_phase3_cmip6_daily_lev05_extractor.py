#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 3 — Script 07: CMIP6 Daily Level-05 Sparse Extractor & Historical-Anchored Whiplash Protocol
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY strictly limited to:
       - data/raw/pangeo_cmip6_catalog.csv
       - data/processed/cmip6_lev05/lev05_4734_master_meta.csv (non-biological physical physical columns ONLY)
       - data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz
  3. ZERO biological or surface-flux-partitioning variables loaded, computed, or mentioned.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
  5. Per-(model, experiment) atomic checkpointing in data/processed/cmip6_daily/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import socket
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cftime
import numcodecs
import numpy as np
import pandas as pd
import requests
import scipy.sparse as sp
from requests.adapters import HTTPAdapter
from scipy.spatial import cKDTree
from urllib3.util.retry import Retry

try:
    from numba import njit
except ImportError:
    def njit(fn=None, *args, **kwargs):
        return fn if callable(fn) else (lambda f: f)

warnings.filterwarnings("ignore", category=RuntimeWarning)

# Force IPv4 socket preference on WSL2 to prevent IPv6 stalls to storage.googleapis.com
_ORIG_GETADDRINFO = socket.getaddrinfo


def _ipv4_preferred_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    res = _ORIG_GETADDRINFO(host, port, family, type, proto, flags)
    v4 = [r for r in res if r[0] == socket.AF_INET]
    return v4 if v4 else res


socket.getaddrinfo = _ipv4_preferred_getaddrinfo

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_CATALOG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/pangeo_cmip6_catalog.csv")
READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")
READONLY_SPARSE_W = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz")

SEC_PER_DAY = 86400.0


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


# ==============================================================================
# 1. RESILIENT HTTP ZARR V2 METADATA & CHUNK STREAMER
# ==============================================================================
def make_http_session() -> requests.Session:
    sess = requests.Session()
    retry = Retry(
        total=4,
        connect=4,
        read=4,
        backoff_factor=1.2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=8, pool_maxsize=8)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    return sess


def http_get_bytes(url: str, sess: Optional[requests.Session] = None, max_attempts: int = 6) -> bytes:
    last_err: Optional[Exception] = None
    for attempt in range(max_attempts):
        try:
            s = sess if (sess is not None and attempt == 0) else make_http_session()
            r = s.get(url, timeout=(15, 110))
            if r.status_code == 404:
                raise FileNotFoundError(f"404 Not Found: {url}")
            r.raise_for_status()
            return r.content
        except FileNotFoundError:
            raise
        except Exception as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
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
    full = np.concatenate(parts)[:n]
    return full, attrs


def fetch_single_time_slice_2d(base_url: str, zm: Dict[str, Any], var_name: str, t_chunk_idx: int, sess: requests.Session) -> np.ndarray:
    """Fetch 1 chunk of a 3D (time, lat, lon) variable to inspect land mask & physical sanity."""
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


# ==============================================================================
# 2. SPARSE NATIVE-ESM-TO-LEVEL05 (4,734 BASINS) MAPPING MATRIX COMPOSER
# ==============================================================================
def compose_native_to_lev05_sparse(
    W_0p5: sp.csr_matrix,
    esm_lats: np.ndarray,
    esm_lons: np.ndarray,
    valid_land_mask_2d: Optional[np.ndarray] = None,
) -> sp.csr_matrix:
    """
    Composes W_esm (4734, nlat * nlon) directly from native ESM grid cells to the 4,734
    BasinATLAS Level-05 watersheds via cyclic-longitude bilinear weights onto active 0.5-deg
    land cells, with land-mask renormalization and 3D unit-sphere nearest-land fallback for coastal cells.
    """
    nlat = len(esm_lats)
    nlon = len(esm_lons)
    n_native = nlat * nlon

    # Identify active 0.5-deg cells in W_0p5 (shape 4734 x 259200; 360 lat [-89.75..89.75] x 720 lon [-179.75..179.75])
    col_sums = np.asarray(W_0p5.sum(axis=0)).ravel()
    active_u = np.where(col_sums > 0.0)[0]

    lats_0p5 = np.linspace(-89.75, 89.75, 360)
    lons_0p5 = np.linspace(-179.75, 179.75, 720)
    u_lat = lats_0p5[active_u // 720]
    u_lon = lons_0p5[active_u % 720]

    # Ensure ascending latitude index mapping
    lat_asc = esm_lats[1] > esm_lats[0]
    lat_sorted = esm_lats.astype(np.float64) if lat_asc else esm_lats[::-1].astype(np.float64)

    # Normalize ESM longitudes to [-180, 180) and sort ascending with cyclic wrap
    lon_norm = ((esm_lons.astype(np.float64) + 180.0) % 360.0) - 180.0
    lon_order = np.argsort(lon_norm)
    lon_sorted = lon_norm[lon_order]
    lon_ext = np.concatenate([[lon_sorted[-1] - 360.0], lon_sorted, [lon_sorted[0] + 360.0]])
    idx_ext = np.concatenate([[lon_order[-1]], lon_order, [lon_order[0]]])

    # Latitude bracket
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

    # Longitude cyclic bracket
    k_hi = np.clip(np.searchsorted(lon_ext, u_lon, side="right"), 1, len(lon_ext) - 1)
    k_lo = k_hi - 1
    denom_lon = np.maximum(lon_ext[k_hi] - lon_ext[k_lo], 1e-9)
    w_lon_hi = np.clip((u_lon - lon_ext[k_lo]) / denom_lon, 0.0, 1.0)
    w_lon_lo = 1.0 - w_lon_hi

    orig_k_lo = idx_ext[k_lo]
    orig_k_hi = idx_ext[k_hi]

    # 4 bilinear corners per active 0.5-deg cell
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

        # Spherical nearest-valid-land fallback for coastal/island 0.5-deg cells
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
    # Normalize rows to 1.000000 for exact area-weighted conservation
    rsums = np.asarray(W_esm.sum(axis=1)).ravel()
    inv_r = sp.diags(1.0 / np.maximum(rsums, 1e-12))
    return (inv_r @ W_esm).tocsr()


# ==============================================================================
# 3. PARALLEL EPOCH STREAMING & PROJECTION TO (T_days, 4734)
# ==============================================================================
def stream_projected_daily_epoch(
    base_url: str,
    var_name: str,
    start_year: int,
    end_year: int,
    W_0p5: sp.csr_matrix,
    is_land_var: bool = False,
    n_threads: int = 3,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Streams ONLY the Zarr time chunks overlapping [start_year - 1 (Sep), end_year (Dec)],
    projects each chunk immediately onto the 4,734 Level-05 watersheds (converting kg m-2 s-1 * 86400 -> mm/d),
    and returns:
      proj_ts : float32 array of shape (T_sel, 4734)
      years   : int32 array (T_sel,)
      months  : int32 array (T_sel,)
      sol_doys: int32 array (T_sel,) in [1..360] uniform solar day-of-year across all calendars
    """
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
    all_sdoys = (all_months - 1) * 30 + np.minimum(all_days, 30)  # Uniform [1..360] across 360_day/noleap/gregorian

    # Include 4 months prior to start_year (start_year - 1, month >= 9) for 90-day antecedent precipitation spin-up
    sel_mask = (
        ((all_years == start_year - 1) & (all_months >= 9))
        | ((all_years >= start_year) & (all_years <= end_year))
    )
    sel_idx = np.where(sel_mask)[0]
    if len(sel_idx) == 0:
        raise RuntimeError(f"No time steps in [{start_year}, {end_year}] for {base_url}")

    idx0, idx1 = int(sel_idx[0]), int(sel_idx[-1])
    za = zm[f"{var_name}/.zarray"]
    shape = tuple(int(x) for x in za["shape"])
    chunks = tuple(int(x) for x in za["chunks"])
    ct = chunks[0]
    c_start = idx0 // ct
    c_end = idx1 // ct

    # Compose sparse native-to-Level05 projection matrix
    valid_mask_2d = None
    if is_land_var:
        sample_3d = fetch_single_time_slice_2d(base_url, zm, var_name, c_start, sess)
        valid_mask_2d = np.any(np.isfinite(sample_3d), axis=0)

    W_esm = compose_native_to_lev05_sparse(W_0p5, lats, lons, valid_land_mask_2d=valid_mask_2d)
    WT = W_esm.T.tocsc()  # shape (nlat*nlon, 4734)

    def _fetch_and_project(ci: int) -> Tuple[int, np.ndarray]:
        local_sess = make_http_session()
        arr_3d = fetch_single_time_slice_2d(base_url, zm, var_name, ci, local_sess)
        clen = arr_3d.shape[0]
        flat = np.nan_to_num(arr_3d.reshape(clen, -1), nan=0.0, posinf=0.0, neginf=0.0)
        flat = np.maximum(0.0, flat) * SEC_PER_DAY
        proj = (flat @ WT).astype(np.float32)  # (clen, 4734)
        return ci, proj

    chunk_ids = list(range(c_start, c_end + 1))
    proj_parts: Dict[int, np.ndarray] = {}
    with ThreadPoolExecutor(max_workers=n_threads) as ex:
        for ci, p_arr in ex.map(_fetch_and_project, chunk_ids):
            proj_parts[ci] = p_arr

    cat_proj = np.concatenate([proj_parts[ci] for ci in chunk_ids], axis=0)
    base_offset = c_start * ct
    rel_start = idx0 - base_offset
    rel_stop = idx1 - base_offset + 1
    proj_sel = cat_proj[rel_start:rel_stop]

    return proj_sel, all_years[idx0 : idx1 + 1], all_months[idx0 : idx1 + 1], all_sdoys[idx0 : idx1 + 1]


def stream_projected_lmon_fraction(
    mrro_lmon_url: str,
    mrros_lmon_url: str,
    start_year: int,
    end_year: int,
    W_0p5: sp.csr_matrix,
) -> Dict[Tuple[int, int], np.ndarray]:
    """
    Streams monthly Lmon mrro and mrros over [start_year - 1, end_year], projects onto the 4,734
    Level-05 basins, and returns a lookup dict {(year, month): f_surf_4734} where f_surf in [0, 1]
    is the ESM land-surface scheme's monthly surface-to-total runoff ratio.
    """
    sess = make_http_session()
    zm_r = fetch_zarr_metadata(mrro_lmon_url, sess)
    zm_s = fetch_zarr_metadata(mrros_lmon_url, sess)

    t_vals, t_attrs = fetch_zarr_1d_coord(mrro_lmon_url, zm_r, "time", sess)
    lat_key = "lat" if "lat/.zarray" in zm_r else "latitude"
    lon_key = "lon" if "lon/.zarray" in zm_r else "longitude"
    lats, _ = fetch_zarr_1d_coord(mrro_lmon_url, zm_r, lat_key, sess)
    lons, _ = fetch_zarr_1d_coord(mrro_lmon_url, zm_r, lon_key, sess)

    dates = cftime.num2date(t_vals, units=t_attrs["units"], calendar=t_attrs.get("calendar", "standard"))
    yrs = np.array([d.year for d in dates], dtype=np.int32)
    mos = np.array([d.month for d in dates], dtype=np.int32)
    sel = np.where((yrs >= start_year - 1) & (yrs <= end_year))[0]
    if len(sel) == 0:
        return {}

    i0, i1 = int(sel[0]), int(sel[-1])
    za_r = zm_r["mrro/.zarray"]
    za_s = zm_s["mrros/.zarray"]
    ct_r = int(za_r["chunks"][0])
    ct_s = int(za_s["chunks"][0])

    # Fetch required Lmon chunks (Lmon is tiny: ~5-15 MB total!)
    r_chunks = [fetch_single_time_slice_2d(mrro_lmon_url, zm_r, "mrro", ci, sess) for ci in range(i0 // ct_r, i1 // ct_r + 1)]
    s_chunks = [fetch_single_time_slice_2d(mrros_lmon_url, zm_s, "mrros", ci, sess) for ci in range(i0 // ct_s, i1 // ct_s + 1)]

    r_3d = np.concatenate(r_chunks, axis=0)[i0 - (i0 // ct_r) * ct_r : i1 - (i0 // ct_r) * ct_r + 1]
    s_3d = np.concatenate(s_chunks, axis=0)[i0 - (i0 // ct_s) * ct_s : i1 - (i0 // ct_s) * ct_s + 1]

    valid_land = np.any(np.isfinite(r_3d), axis=0)
    W_esm = compose_native_to_lev05_sparse(W_0p5, lats, lons, valid_land_mask_2d=valid_land)
    WT = W_esm.T.tocsc()

    T_m = r_3d.shape[0]
    r_proj = np.maximum(0.0, np.nan_to_num(r_3d.reshape(T_m, -1), nan=0.0)) @ WT
    s_proj = np.maximum(0.0, np.nan_to_num(s_3d.reshape(T_m, -1), nan=0.0)) @ WT
    f_surf = np.clip(s_proj / np.maximum(r_proj, 1e-12), 0.0, 1.0).astype(np.float32)

    out_map: Dict[Tuple[int, int], np.ndarray] = {}
    for idx_t in range(T_m):
        out_map[(int(yrs[i0 + idx_t]), int(mos[i0 + idx_t]))] = f_surf[idx_t]
    return out_map


# ==============================================================================
# 4. NUMBA HYDROGRAPH SEPARATION & HISTORICAL-ANCHORED SPELL PROTOCOL
# ==============================================================================
@njit
def lyne_hollick_3pass_2d(mrro_2d: np.ndarray, alpha: float = 0.925) -> Tuple[np.ndarray, np.ndarray]:
    """Vectorized 3-pass Lyne-Hollick separation across all 4,734 basins (T, B)."""
    T, B = mrro_2d.shape
    qq_out = np.empty((T, B), dtype=np.float32)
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
            qq_out[i, b] = np.float32(q_orig[i] - bv)
    return qq_out, qb_out


def build_historical_seasonal_quantiles(
    sdoys: np.ndarray,
    years: np.ndarray,
    p_2d: np.ndarray,
    start_yr: int = 1985,
    end_yr: int = 2014,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Builds 101-point (0.00..1.00) historical seasonal reference quantile tables for ant90 and fwd15 (>=10mm)
    across 36 10-day solar-DOY centers (5, 15, ..., 355) for all 4,734 Level-05 basins:
      ref_ant90 : float32 (4734, 36, 101)
      ref_fwd15 : float32 (4734, 36, 101)
    """
    T, B = p_2d.shape
    csum = np.vstack([np.zeros((1, B), dtype=np.float64), np.cumsum(p_2d.astype(np.float64), axis=0)])
    idx_v = np.arange(91, T - 35)
    ant90 = np.full((T, B), np.nan, dtype=np.float32)
    fwd15 = np.full((T, B), np.nan, dtype=np.float32)
    ant90[idx_v] = (csum[idx_v - 1] - csum[idx_v - 91]).astype(np.float32)
    f15_raw = (csum[idx_v + 15] - csum[idx_v]).astype(np.float32)
    fwd15[idx_v] = np.where(f15_raw >= 10.0, f15_raw, np.nan)

    in_ep = (years >= start_yr) & (years <= end_yr)
    q_grid = np.linspace(0.0, 1.0, 101)
    ref_ant = np.full((B, 36, 101), np.nan, dtype=np.float32)
    ref_fwd = np.full((B, 36, 101), np.nan, dtype=np.float32)

    for k in range(36):
        center = k * 10 + 5  # 5, 15, ..., 355 in [1..360]
        dist = np.minimum(np.abs(sdoys - center), 360 - np.abs(sdoys - center))
        m_t = in_ep & (dist <= 30)
        sub_ant = ant90[m_t]  # (M_days, B)
        if len(sub_ant) >= 30:
            ref_ant[:, k, :] = np.nanquantile(sub_ant, q_grid, axis=0).T.astype(np.float32)

        sub_fwd = fwd15[m_t]
        # Per-basin quantile where >=20 wet spells >=10mm exist in that 60-day seasonal window
        valid_cnt = np.sum(np.isfinite(sub_fwd), axis=0)
        ok_b = np.where(valid_cnt >= 20)[0]
        if len(ok_b) > 0:
            ref_fwd[ok_b, k, :] = np.nanquantile(sub_fwd[:, ok_b], q_grid, axis=0).T.astype(np.float32)

    # Fallback across all seasons for ultra-arid basins where a specific dry season has <20 storms >=10mm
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
    """Continuous linear interpolation of historical quantile percentile in [0, 1] (can reach 1.0 for record-breaking future deluges)."""
    if not np.isfinite(val) or not np.isfinite(q101[50]):
        return np.nan
    if val <= q101[0]:
        return 0.0
    if val >= q101[100]:
        return 1.0
    # Binary search in 101-point sorted quantile array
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
def gini_15d_numba(arr15: np.ndarray) -> float:
    s = np.sort(arr15)
    tot = 0.0
    num = 0.0
    for i in range(15):
        v = s[i] if s[i] > 0.0 else 0.0
        tot += v
        num += (2.0 * (i + 1) - 16.0) * v
    if tot <= 1e-9:
        return 0.0
    return num / (15.0 * tot)


def extract_epoch_spells_and_summary(
    source_id: str,
    experiment_id: str,
    start_yr: int,
    end_yr: int,
    years: np.ndarray,
    months: np.ndarray,
    sdoys: np.ndarray,
    p_2d: np.ndarray,
    ref_ant: np.ndarray,
    ref_fwd: np.ndarray,
    meta_df: pd.DataFrame,
    mrro_2d: Optional[np.ndarray] = None,
    lmon_fsurf_map: Optional[Dict[Tuple[int, int], np.ndarray]] = None,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Applies the EXACT locked Phase 1/2 peak-anchored non-overlapping 15-day wet-spell & seasonal
    antecedent-drought protocol across all 4,734 Level-05 basins, anchored to 1985-2014 historical quantiles.
    """
    T, B = p_2d.shape
    has_mrro = mrro_2d is not None
    has_lmon_mrros = (lmon_fsurf_map is not None) and (len(lmon_fsurf_map) > 0)

    qq_lh, qb_lh, qsurf_2d, qsub_2d = None, None, None, None
    if has_mrro:
        qq_lh, qb_lh = lyne_hollick_3pass_2d(mrro_2d, 0.925)
        if has_lmon_mrros:
            # Mass-conserving daily disaggregation matching ESM's monthly Lmon mrros/mrro ratio
            qsurf_2d = np.zeros_like(mrro_2d, dtype=np.float32)
            ym_pairs = years * 100 + months
            for ym_val in np.unique(ym_pairs):
                yr_i, mo_i = int(ym_val // 100), int(ym_val % 100)
                t_mask = np.where(ym_pairs == ym_val)[0]
                fs = lmon_fsurf_map.get((yr_i, mo_i), None)
                if fs is None:
                    qsurf_2d[t_mask] = qq_lh[t_mask]
                    continue
                q_tot_m = np.sum(mrro_2d[t_mask], axis=0)  # (B,)
                s_target = fs * q_tot_m
                qq_sum = np.sum(qq_lh[t_mask], axis=0)
                qb_sum = np.sum(qb_lh[t_mask], axis=0)

                # Case 1: S_target <= qq_sum -> scale quickflow shape down
                scale_qq = np.where(qq_sum > 1e-9, np.minimum(1.0, s_target / np.maximum(qq_sum, 1e-9)), 0.0)
                rem_s = np.maximum(0.0, s_target - qq_sum)
                scale_qb = np.where(qb_sum > 1e-9, np.minimum(1.0, rem_s / np.maximum(qb_sum, 1e-9)), 0.0)
                qsurf_2d[t_mask] = qq_lh[t_mask] * scale_qq[None, :] + qb_lh[t_mask] * scale_qb[None, :]
            qsurf_2d = np.minimum(mrro_2d, np.maximum(0.0, qsurf_2d))
            qsub_2d = np.maximum(0.0, mrro_2d - qsurf_2d)
        else:
            qsurf_2d = qq_lh
            qsub_2d = qb_lh

    hybas_ids = meta_df["HYBAS_ID"].values.astype(np.int64)
    rep_lats = pd.to_numeric(meta_df["rep_lat"], errors="coerce").fillna(0.0).values
    snow_pcts = pd.to_numeric(meta_df["snow_pct"], errors="coerce").fillna(0.0).values

    k_bin = np.clip((sdoys - 1) // 10, 0, 35)
    in_target_yrs = (years >= start_yr) & (years <= end_yr)

    event_rows: List[Dict[str, Any]] = []
    summary_rows: List[Dict[str, Any]] = []

    for b in range(B):
        p_b = p_2d[:, b].astype(np.float64)
        csum_p = np.concatenate([[0.0], np.cumsum(p_b)])

        idx_v = np.arange(91, T - 35)
        ant90_v = csum_p[idx_v - 1] - csum_p[idx_v - 91]
        fwd15_v = csum_p[idx_v + 15] - csum_p[idx_v]
        tail18_v = csum_p[idx_v + 34] - csum_p[idx_v + 15]

        # Snow-season exclusion on snow-affected high-latitude watersheds
        lat_b = float(rep_lats[b])
        snw_b = float(snow_pcts[b])
        if lat_b >= 38.0 and snw_b >= 15.0:
            snow_ok = ~np.isin(months[idx_v], [12, 1, 2])
        elif lat_b <= -38.0 and snw_b >= 15.0:
            snow_ok = ~np.isin(months[idx_v], [6, 7, 8])
        else:
            snow_ok = np.ones(len(idx_v), dtype=np.bool_)

        cand_mask = (
            in_target_yrs[idx_v]
            & snow_ok
            & (p_b[idx_v] >= 1.0)
            & (fwd15_v >= 20.0)
            & (tail18_v <= np.minimum(15.0, 0.25 * fwd15_v))
        )
        cand_pos = np.where(cand_mask)[0]

        chosen_t: List[int] = []
        if len(cand_pos) > 0:
            cand_t = idx_v[cand_pos]
            anchored = [int(t) for t in cand_t if int(np.argmax(p_b[t : t + 15])) <= 9]
            if anchored:
                anc_arr = np.array(anchored, dtype=np.int64)
                f15_anc = csum_p[anc_arr + 15] - csum_p[anc_arr]
                order = anc_arr[np.argsort(f15_anc)[::-1]]
                occupied = np.zeros(T, dtype=np.bool_)
                for idx_t in order:
                    if occupied[idx_t]:
                        continue
                    chosen_t.append(int(idx_t))
                    occupied[max(0, idx_t - 33) : min(T, idx_t + 34)] = True
                chosen_t.sort()

        hid = int(hybas_ids[b])
        b_events: List[Dict[str, Any]] = []

        for t in chosen_t:
            kb = int(k_bin[t])
            ant_val = float(csum_p[t - 1] - csum_p[t - 91])
            p15 = float(csum_p[t + 15] - csum_p[t])
            ptail = float(csum_p[t + 34] - csum_p[t + 15])

            ant_pct = float(eval_pct_from_ref_101(ant_val, ref_ant[b, kb]))
            fwd_pct = float(eval_pct_from_ref_101(p15, ref_fwd[b, kb]))
            if not (np.isfinite(ant_pct) and np.isfinite(fwd_pct)):
                continue

            p_win = p_b[t : t + 15]
            c15_1d = float(np.max(p_win)) / p15
            c15_2d = float(np.sum(np.sort(p_win)[-2:])) / p15
            gini_15 = float(gini_15d_numba(p_win))

            if has_mrro:
                q_tot = mrro_2d[:, b].astype(np.float64)
                qs_b = qsurf_2d[:, b].astype(np.float64)
                qsub_b = qsub_2d[:, b].astype(np.float64)
                qblh_b = qb_lh[:, b].astype(np.float64)

                q_pre_med = float(np.median(q_tot[t - 7 : t]))
                q_post_med = float(np.median(q_tot[t + 24 : t + 35]))
                qblh_pre = float(np.mean(qblh_b[t - 7 : t]))
                qblh_post = float(np.mean(qblh_b[t + 24 : t + 35]))
                qsub_pre = float(np.mean(qsub_b[t - 7 : t]))
                qsub_post = float(np.mean(qsub_b[t + 24 : t + 35]))

                y_qpeak = float(np.max(q_tot[t : t + 19])) / p15
                y_qspeak = float(np.max(qs_b[t : t + 19])) / p15
                y_qs_sum = float(np.sum(qs_b[t : t + 19])) / p15
                y_qlow_lag = (q_post_med - q_pre_med) * 15.0 / p15
                y_qblh_lag = (qblh_post - qblh_pre) * 15.0 / p15
                y_qsub_lag = (qsub_post - qsub_pre) * 15.0 / p15
                qsub_35d_mm = float(np.sum(qsub_b[t : t + 35]))
            else:
                y_qpeak = np.nan
                y_qspeak = np.nan
                y_qs_sum = np.nan
                y_qlow_lag = np.nan
                y_qblh_lag = np.nan
                y_qsub_lag = np.nan
                qsub_35d_mm = np.nan

            rec = {
                "HYBAS_ID": hid,
                "year": int(years[t]),
                "season": (int(months[t]) % 12) // 3,
                "ant90_pct": np.float32(ant_pct),
                "fwd15_pct": np.float32(fwd_pct),
                "p15_mm": np.float32(p15),
                "ptail_mm": np.float32(ptail),
                "c15_1d": np.float32(c15_1d),
                "c15_2d": np.float32(c15_2d),
                "gini_15d": np.float32(gini_15),
                "y_qpeak_eff": np.float32(y_qpeak),
                "y_qspeak_eff": np.float32(y_qspeak),
                "y_qs_sum_eff": np.float32(y_qs_sum),
                "y_qlow_lag_eff": np.float32(y_qlow_lag),
                "y_qblh_lag_eff": np.float32(y_qblh_lag),
                "y_qsub_lag_eff": np.float32(y_qsub_lag),
                "qsub_35d_mm": np.float32(qsub_35d_mm),
            }
            event_rows.append(rec)
            b_events.append(rec)

        # Compute 30-year (3.0 decades) basin-epoch summary metrics
        n_tot = len(b_events)
        p_ann_mean = float(np.sum(p_b[in_target_yrs]) / 30.0)
        if n_tot == 0:
            summary_rows.append({
                "source_id": source_id,
                "experiment_id": experiment_id,
                "HYBAS_ID": hid,
                "has_daily_mrro": bool(has_mrro),
                "has_valid_mrros": bool(has_lmon_mrros),
                "mean_annual_pr_mm": round(p_ann_mean, 3),
                "n_spells_30yr": 0,
                "n_deluges_p80_30yr": 0,
                "n_drought_terms_p50_30yr": 0,
                "n_drought_deluges_p80_30yr": 0,
                "n_drought_gt_pstar74_30yr": 0,
                "n_drought_gt_pstar63_30yr": 0,
                "n_highconc_whiplash_c040_30yr": 0,
                "whiplash_freq_per_decade": 0.0,
                "mean_c15_all_deluge": np.nan,
                "mean_c15_drought_deluge": np.nan,
                "share_dd_c15_ge_0p40": np.nan,
                "sum_p15_drought_deluge_mm_30yr": 0.0,
                "sum_qsub35_drought_deluge_mm_30yr": np.nan if not has_mrro else 0.0,
                "mean_qsub_lag_eff_dd": np.nan,
                "mean_qlow_lag_eff_dd": np.nan,
                "mean_qpeak_eff_dd": np.nan,
                "mean_qspeak_eff_dd": np.nan,
            })
        else:
            f_arr = np.array([float(x["fwd15_pct"]) for x in b_events])
            a_arr = np.array([float(x["ant90_pct"]) for x in b_events])
            c_arr = np.array([float(x["c15_1d"]) for x in b_events])
            p_arr = np.array([float(x["p15_mm"]) for x in b_events])

            m_del = f_arr >= 0.80
            m_dr = a_arr <= 0.25
            m_dt = m_dr & (f_arr >= 0.50)
            m_dd = m_dr & m_del
            m_p74 = m_dr & (f_arr >= 0.74)
            m_p63 = m_dr & (f_arr >= 0.63)
            m_hc = m_dd & (c_arr >= 0.40)

            if has_mrro:
                qsub_35_arr = np.array([float(x["qsub_35d_mm"]) for x in b_events])
                qsub_lag_arr = np.array([float(x["y_qsub_lag_eff"]) for x in b_events])
                qlow_lag_arr = np.array([float(x["y_qlow_lag_eff"]) for x in b_events])
                qpk_arr = np.array([float(x["y_qpeak_eff"]) for x in b_events])
                qspk_arr = np.array([float(x["y_qspeak_eff"]) for x in b_events])
                sum_qsub_dd = float(np.sum(qsub_35_arr[m_dd])) if np.any(m_dd) else 0.0
                mn_qsub_dd = float(np.mean(qsub_lag_arr[m_dd])) if np.any(m_dd) else np.nan
                mn_qlow_dd = float(np.mean(qlow_lag_arr[m_dd])) if np.any(m_dd) else np.nan
                mn_qpk_dd = float(np.mean(qpk_arr[m_dd])) if np.any(m_dd) else np.nan
                mn_qspk_dd = float(np.mean(qspk_arr[m_dd])) if np.any(m_dd) else np.nan
            else:
                sum_qsub_dd = np.nan
                mn_qsub_dd = np.nan
                mn_qlow_dd = np.nan
                mn_qpk_dd = np.nan
                mn_qspk_dd = np.nan

            summary_rows.append({
                "source_id": source_id,
                "experiment_id": experiment_id,
                "HYBAS_ID": hid,
                "has_daily_mrro": bool(has_mrro),
                "has_valid_mrros": bool(has_lmon_mrros),
                "mean_annual_pr_mm": round(p_ann_mean, 3),
                "n_spells_30yr": int(n_tot),
                "n_deluges_p80_30yr": int(np.sum(m_del)),
                "n_drought_terms_p50_30yr": int(np.sum(m_dt)),
                "n_drought_deluges_p80_30yr": int(np.sum(m_dd)),
                "n_drought_gt_pstar74_30yr": int(np.sum(m_p74)),
                "n_drought_gt_pstar63_30yr": int(np.sum(m_p63)),
                "n_highconc_whiplash_c040_30yr": int(np.sum(m_hc)),
                "whiplash_freq_per_decade": round(float(np.sum(m_dd)) / 3.0, 4),
                "mean_c15_all_deluge": float(np.mean(c_arr[m_del])) if np.any(m_del) else np.nan,
                "mean_c15_drought_deluge": float(np.mean(c_arr[m_dd])) if np.any(m_dd) else np.nan,
                "share_dd_c15_ge_0p40": float(np.mean(c_arr[m_dd] >= 0.40)) if np.any(m_dd) else np.nan,
                "sum_p15_drought_deluge_mm_30yr": float(np.sum(p_arr[m_dd])) if np.any(m_dd) else 0.0,
                "sum_qsub35_drought_deluge_mm_30yr": sum_qsub_dd,
                "mean_qsub_lag_eff_dd": mn_qsub_dd,
                "mean_qlow_lag_eff_dd": mn_qlow_dd,
                "mean_qpeak_eff_dd": mn_qpk_dd,
                "mean_qspeak_eff_dd": mn_qspk_dd,
            })

    return pd.DataFrame(event_rows), pd.DataFrame(summary_rows)


# ==============================================================================
# 5. AUTOMATED CMIP6 CATALOG AUDIT & MANIFEST BUILDER
# ==============================================================================
CANDIDATE_ENSEMBLE = [
    ("CCCma", "CanESM5", "r1i1p2f1"),
    ("IPSL", "IPSL-CM6A-LR", "r1i1p1f1"),
    ("MOHC", "UKESM1-0-LL", "r1i1p1f2"),
    ("MRI", "MRI-ESM2-0", "r1i1p1f1"),
    ("NOAA-GFDL", "GFDL-CM4", "r1i1p1f1"),
    ("NIMS-KMA", "KACE-1-0-G", "r1i1p1f1"),
    ("CNRM-CERFACS", "CNRM-ESM2-1", "r1i1p1f2"),
    ("INM", "INM-CM5-0", "r1i1p1f1"),
    ("NCC", "NorESM2-LM", "r1i1p1f1"),
    ("CAS", "FGOALS-g3", "r1i1p1f1"),
    ("CSIRO-ARCCSS", "ACCESS-CM2", "r1i1p1f1"),  # Audited & skipped: Pangeo ssp585 r1i1p1f1 covers 2251-2300 only
    ("MIROC", "MIROC6", "r1i1p1f1"),  # Audited & skipped for mrros == mrro pathology
]


def verify_store_covers_years(base_url: str, start_yr: int, end_yr: int, sess: requests.Session) -> bool:
    zm = fetch_zarr_metadata(base_url, sess)
    t_vals, t_attrs = fetch_zarr_1d_coord(base_url, zm, "time", sess)
    d0 = cftime.num2date(t_vals[0], units=t_attrs["units"], calendar=t_attrs.get("calendar", "standard"))
    d1 = cftime.num2date(t_vals[-1], units=t_attrs["units"], calendar=t_attrs.get("calendar", "standard"))
    return (d0.year <= start_yr) and (d1.year >= end_yr)


def audit_and_build_ensemble_manifest(cat: pd.DataFrame, out_csv: Path) -> pd.DataFrame:
    """
    Audits daily pr, daily mrro, daily mrros (0 stores in Pangeo-CMIP6 day table), and Lmon mrro/mrros
    physical sanity (0 <= mrros <= mrro, checking for mrros == mrro pathology) across candidate institutions.
    """
    sess = make_http_session()
    day_mrros_total = int(((cat["table_id"] == "day") & (cat["variable_id"] == "mrros")).sum())
    print(f"    Catalog check: table_id=='day' & variable_id=='mrros' global count = {day_mrros_total} (archived in Lmon).")

    rows: List[Dict[str, Any]] = []
    for inst, sid, mem in CANDIDATE_ENSEMBLE:
        s_day = cat[
            (cat["source_id"] == sid)
            & (cat["member_id"] == mem)
            & (cat["table_id"] == "day")
            & (cat["experiment_id"].isin(["historical", "ssp245", "ssp585"]))
            & (cat["variable_id"].isin(["pr", "mrro", "mrros"]))
        ].sort_values("version").drop_duplicates(["experiment_id", "variable_id"], keep="last")

        s_lmon = cat[
            (cat["source_id"] == sid)
            & (cat["member_id"] == mem)
            & (cat["table_id"] == "Lmon")
            & (cat["experiment_id"].isin(["historical", "ssp245", "ssp585"]))
            & (cat["variable_id"].isin(["mrro", "mrros"]))
        ].sort_values("version").drop_duplicates(["experiment_id", "variable_id"], keep="last")

        n_pr_day = int((s_day["variable_id"] == "pr").sum())
        n_mrro_day = int((s_day["variable_id"] == "mrro").sum())
        n_mrro_lmon = int((s_lmon["variable_id"] == "mrro").sum())
        n_mrros_lmon = int((s_lmon["variable_id"] == "mrros").sum())

        # Inspect native grid shape from historical day pr
        pr_hist = s_day[(s_day["experiment_id"] == "historical") & (s_day["variable_id"] == "pr")].iloc[0]
        zm_pr = fetch_zarr_metadata(gs_to_https(pr_hist["zstore"]), sess)
        shp = zm_pr["pr/.zarray"]["shape"]

        # Physical sanity test on mrros vs mrro (0 <= mrros <= mrro and mrros != mrro)
        mrros_status = "MISSING_MRROS"
        med_ratio = -1.0
        ident_share = -1.0
        viol_share = -1.0
        valid_mrros = False

        if n_mrro_lmon == 3 and n_mrros_lmon == 3:
            u_r = gs_to_https(s_lmon[(s_lmon["experiment_id"] == "historical") & (s_lmon["variable_id"] == "mrro")].iloc[0]["zstore"])
            u_s = gs_to_https(s_lmon[(s_lmon["experiment_id"] == "historical") & (s_lmon["variable_id"] == "mrros")].iloc[0]["zstore"])
            zm_r = fetch_zarr_metadata(u_r, sess)
            zm_s = fetch_zarr_metadata(u_s, sess)
            nc_r = (zm_r["mrro/.zarray"]["shape"][0] + zm_r["mrro/.zarray"]["chunks"][0] - 1) // zm_r["mrro/.zarray"]["chunks"][0]
            nc_s = (zm_s["mrros/.zarray"]["shape"][0] + zm_s["mrros/.zarray"]["chunks"][0] - 1) // zm_s["mrros/.zarray"]["chunks"][0]
            a_r = fetch_single_time_slice_2d(u_r, zm_r, "mrro", nc_r - 1, sess)[-60:] * SEC_PER_DAY
            a_s = fetch_single_time_slice_2d(u_s, zm_s, "mrros", nc_s - 1, sess)[-60:] * SEC_PER_DAY
            m_len = min(a_r.shape[0], a_s.shape[0])
            a_r, a_s = a_r[-m_len:], a_s[-m_len:]
            fin = np.isfinite(a_r) & np.isfinite(a_s) & (a_r > 0.01)
            if int(np.sum(fin)) > 100:
                med_ratio = float(np.median(a_s[fin] / a_r[fin]))
                ident_share = float(np.mean(np.isclose(a_r[fin], a_s[fin], rtol=1e-3)))
                viol_share = float(np.mean(a_s[fin] > a_r[fin] * 1.05))
                if ident_share >= 0.50 or med_ratio >= 0.99:
                    mrros_status = "SKIPPED_IDENTICAL_TO_MRRO"
                    valid_mrros = False
                elif viol_share > 0.05:
                    mrros_status = "SKIPPED_MRROS_EXCEEDS_MRRO"
                    valid_mrros = False
                else:
                    mrros_status = "VALID_0_LE_MRROS_LE_MRRO"
                    valid_mrros = True

        # Verify all 3 daily pr stores actually cover 1985-2014 and 2071-2100 (catches 2251-2300 extension-only stores)
        epochs_valid = False
        if n_pr_day == 3:
            pr_s245 = gs_to_https(s_day[(s_day["experiment_id"] == "ssp245") & (s_day["variable_id"] == "pr")].iloc[0]["zstore"])
            pr_s585 = gs_to_https(s_day[(s_day["experiment_id"] == "ssp585") & (s_day["variable_id"] == "pr")].iloc[0]["zstore"])
            epochs_valid = (
                verify_store_covers_years(gs_to_https(pr_hist["zstore"]), 1985, 2014, sess)
                and verify_store_covers_years(pr_s245, 2071, 2100, sess)
                and verify_store_covers_years(pr_s585, 2071, 2100, sess)
            )

        included = (n_pr_day == 3) and epochs_valid and (mrros_status != "SKIPPED_IDENTICAL_TO_MRRO")
        role = (
            "SKIPPED_SSP585_EPOCH_MISSING_2071_2100" if (n_pr_day == 3 and not epochs_valid) else
            ("SKIPPED_MRROS_PATHOLOGY" if not included else
             ("Full_3Epoch_Met_and_Partitioned_Runoff" if (n_mrro_day == 3 and valid_mrros) else
              ("Full_3Epoch_Met_and_Daily_TotalRunoff" if n_mrro_day == 3 else
               ("Full_3Epoch_Met_and_Hist_DailyRunoff" if n_mrro_day >= 1 else "Full_3Epoch_Met_Ensemble"))))
        )

        rows.append({
            "institution_id": inst,
            "source_id": sid,
            "member_id": mem,
            "grid_label": str(pr_hist["grid_label"]),
            "n_lat": int(shp[1]),
            "n_lon": int(shp[2]),
            "day_pr_exps": n_pr_day,
            "day_mrro_exps": n_mrro_day,
            "day_mrros_exps": 0,
            "lmon_mrro_exps": n_mrro_lmon,
            "lmon_mrros_exps": n_mrros_lmon,
            "mrros_over_mrro_median": round(med_ratio, 4),
            "mrros_eq_mrro_share": round(ident_share, 4),
            "mrros_gt_mrro_viol_share": round(viol_share, 4),
            "mrros_sanity_status": mrros_status,
            "included_in_ensemble": bool(included),
            "ensemble_role": role,
        })
        print(f"    Audited {inst:13s} | {sid:13s} ({mem}): day_pr={n_pr_day}/3 day_mrro={n_mrro_day}/3 | {mrros_status} -> {role}")

    man_df = pd.DataFrame(rows)
    man_df.to_csv(assert_safe_write(out_csv), index=False)
    return man_df


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--threads", type=int, default=3)
    args = parser.parse_args()

    t0 = time.time()
    p3_out = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase3")
    p3_out.mkdir(parents=True, exist_ok=True)
    ckpt_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "processed" / "cmip6_daily")
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    print(">>> [Phase 3 - Script 07] Loading read-only Pangeo CMIP6 catalog, Level-05 physical metadata & sparse W ...")
    cat = pd.read_csv(READONLY_CATALOG)
    meta_df = pd.read_csv(
        READONLY_META_4734,
        usecols=["HYBAS_ID", "SUB_AREA", "rep_lon", "rep_lat", "continent", "ai_use", "snow_pct", "cluster_5deg"],
    )
    W_0p5 = sp.load_npz(READONLY_SPARSE_W).tocsr()

    manifest_csv = p3_out / "phase3_cmip6_daily_ensemble_manifest.csv"
    man_df = audit_and_build_ensemble_manifest(cat, manifest_csv)
    active_models = man_df[man_df["included_in_ensemble"]].copy().reset_index(drop=True)
    print(f"\n>>> Selected {len(active_models)} institutionally diverse CMIP6 ESMs for daily Level-05 extraction.")

    epoch_specs = [
        ("historical", 1985, 2014),
        ("ssp245", 2071, 2100),
        ("ssp585", 2071, 2100),
    ]

    for _, mrow in active_models.iterrows():
        sid = str(mrow["source_id"])
        mem = str(mrow["member_id"])
        valid_mrros = str(mrow["mrros_sanity_status"]) == "VALID_0_LE_MRROS_LE_MRRO"

        ref_npz_path = assert_safe_write(ckpt_dir / f"{sid}__hist_ref_quantiles.npz")

        for exp_id, y_start, y_end in epoch_specs:
            done_json = assert_safe_write(ckpt_dir / f"{sid}__{exp_id}__done.json")
            ev_pq = assert_safe_write(ckpt_dir / f"{sid}__{exp_id}__events.parquet")
            bs_pq = assert_safe_write(ckpt_dir / f"{sid}__{exp_id}__basin_summary.parquet")

            if done_json.exists() and ev_pq.exists() and bs_pq.exists() and (exp_id != "historical" or ref_npz_path.exists()):
                print(f"  [SKIP CHECKPOINTED] {sid:14s} | {exp_id:10s} ({y_start}-{y_end}) already verified on disk.")
                continue

            te0 = time.time()
            s_day = cat[
                (cat["source_id"] == sid)
                & (cat["member_id"] == mem)
                & (cat["table_id"] == "day")
                & (cat["experiment_id"] == exp_id)
                & (cat["variable_id"].isin(["pr", "mrro"]))
            ].sort_values("version").drop_duplicates("variable_id", keep="last")

            pr_url = gs_to_https(s_day[s_day["variable_id"] == "pr"].iloc[0]["zstore"])
            mrro_sub = s_day[s_day["variable_id"] == "mrro"]
            has_day_mrro = not mrro_sub.empty

            print(f"  [STREAMING] {sid:14s} | {exp_id:10s} ({y_start}-{y_end}) | day_mrro={has_day_mrro} valid_mrros={valid_mrros} ...", flush=True)
            p_2d, years, months, sdoys = stream_projected_daily_epoch(
                pr_url, "pr", y_start, y_end, W_0p5, is_land_var=False, n_threads=args.threads
            )

            if exp_id == "historical":
                ref_ant, ref_fwd = build_historical_seasonal_quantiles(sdoys, years, p_2d, y_start, y_end)
                np.savez_compressed(ref_npz_path, ref_ant=ref_ant, ref_fwd=ref_fwd)
            else:
                z_ref = np.load(ref_npz_path)
                ref_ant = z_ref["ref_ant"]
                ref_fwd = z_ref["ref_fwd"]

            mrro_2d = None
            lmon_fsurf = None
            if has_day_mrro:
                mrro_url = gs_to_https(mrro_sub.iloc[0]["zstore"])
                mrro_2d, _, _, _ = stream_projected_daily_epoch(
                    mrro_url, "mrro", y_start, y_end, W_0p5, is_land_var=True, n_threads=args.threads
                )
                # Ensure exact time-axis alignment if mrro and pr had minor spin-up differences
                if mrro_2d.shape[0] != p_2d.shape[0]:
                    min_t = min(mrro_2d.shape[0], p_2d.shape[0])
                    p_2d = p_2d[-min_t:]
                    mrro_2d = mrro_2d[-min_t:]
                    years = years[-min_t:]
                    months = months[-min_t:]
                    sdoys = sdoys[-min_t:]

                if valid_mrros:
                    s_lmon = cat[
                        (cat["source_id"] == sid)
                        & (cat["member_id"] == mem)
                        & (cat["table_id"] == "Lmon")
                        & (cat["experiment_id"] == exp_id)
                        & (cat["variable_id"].isin(["mrro", "mrros"]))
                    ].sort_values("version").drop_duplicates("variable_id", keep="last")
                    if len(s_lmon) == 2:
                        u_r = gs_to_https(s_lmon[s_lmon["variable_id"] == "mrro"].iloc[0]["zstore"])
                        u_s = gs_to_https(s_lmon[s_lmon["variable_id"] == "mrros"].iloc[0]["zstore"])
                        lmon_fsurf = stream_projected_lmon_fraction(u_r, u_s, y_start, y_end, W_0p5)

            ev_df, bs_df = extract_epoch_spells_and_summary(
                sid, exp_id, y_start, y_end, years, months, sdoys, p_2d, ref_ant, ref_fwd, meta_df,
                mrro_2d=mrro_2d, lmon_fsurf_map=lmon_fsurf,
            )

            ev_df.to_parquet(ev_pq, index=False, compression="zstd")
            bs_df.to_parquet(bs_pq, index=False, compression="zstd")

            ckpt_meta = {
                "source_id": sid,
                "member_id": mem,
                "experiment_id": exp_id,
                "years": f"{y_start}-{y_end}",
                "n_events": int(len(ev_df)),
                "n_basins": int(len(bs_df)),
                "has_daily_mrro": bool(has_day_mrro),
                "has_valid_mrros": bool(lmon_fsurf is not None and len(lmon_fsurf) > 0),
                "elapsed_sec": round(time.time() - te0, 2),
                "events_sha256": hashlib.sha256(ev_pq.read_bytes()).hexdigest(),
                "summary_sha256": hashlib.sha256(bs_pq.read_bytes()).hexdigest(),
            }
            done_json.write_text(json.dumps(ckpt_meta, indent=2), encoding="utf-8")
            print(
                f"  [CHECKPOINTED] {sid:14s} | {exp_id:10s} | spells={len(ev_df):,} | "
                f"whiplash_freq_med={bs_df['whiplash_freq_per_decade'].median():.3f}/dec | {time.time()-te0:.1f}s",
                flush=True,
            )

    # Combine all 30 active basin-epoch summaries into one master Phase 3 panel for fast downstream scripts
    active_sids = set(active_models["source_id"].astype(str).tolist())
    all_bs = [
        pd.read_parquet(p)
        for p in sorted(ckpt_dir.glob("*__basin_summary.parquet"))
        if p.name.split("__")[0] in active_sids
    ]
    master_bs = pd.concat(all_bs, ignore_index=True)
    f_master = assert_safe_write(p3_out / "phase3_cmip6_lev05_all_basin_epochs.parquet")
    master_bs.to_parquet(f_master, index=False, compression="zstd")

    print(f"\n[COMPLETED] Script 07 in {(time.time() - t0)/60.0:.1f} min | Master basin-epoch rows: {len(master_bs):,}")


if __name__ == "__main__":
    main()
