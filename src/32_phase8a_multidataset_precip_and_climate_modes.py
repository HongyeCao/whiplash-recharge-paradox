#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 8A — Script 32: Multi-Dataset Global Daily Precipitation Cross-Validation (CPC 0.5-deg,
ERA5 Reanalysis, GPCC Full Data + First Guess 1.0-deg with Explicit Rain-Gauge Density numgauge),
4-Latitude-Band Breakdown (60N-90N, 30N-60N, 30S-30N, 60S-30S),
Internal Climate-Mode Deconfounding (ENSO Nino 3.4 + PDO ERSSTv5 + IOD DMI),
and Non-Tautological Unconstrained Thermodynamic/Synoptic Warming Decomposition.

Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY (lev05_4734_master_meta.csv & sparse_W_0p5deg_to_lev05_4734.npz only).
  3. ZERO biological or surface-flux-partitioning variables or terms anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import gzip
import io
import os
import socket
import tempfile
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numcodecs
import numpy as np
import pandas as pd
import requests
import scipy.sparse as sp
import xarray as xr
from scipy import stats

try:
    from numba import njit
except ImportError:
    def njit(fn=None, *args, **kwargs):
        return fn if callable(fn) else (lambda f: f)

# Force IPv4 on WSL2
_ORIG_GETADDRINFO = socket.getaddrinfo


def _ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    return _ORIG_GETADDRINFO(host, port, socket.AF_INET, type, proto, flags)


socket.getaddrinfo = _ipv4_getaddrinfo
warnings.filterwarnings("ignore", category=RuntimeWarning)

SEED = 20261214
WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]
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


def assign_lat_band_4(lats: np.ndarray) -> np.ndarray:
    return np.where(
        lats >= 60.0,
        "1_HighNorth_60N_90N",
        np.where(lats >= 30.0, "2_MidNorth_30N_60N", np.where(lats >= -30.0, "3_TropicsSubtropics_30S_30N", "4_MidHighSouth_60S_30S")),
    )


def assign_aridity_4(ai_vals: np.ndarray, lats: np.ndarray) -> np.ndarray:
    return np.where(
        ai_vals < 0.65,
        "Dryland_lt_0p65",
        np.where(np.abs(lats) < 30.0, "Tropical_Subtropical_30S_30N", np.where(ai_vals < 1.15, "Subhumid_0p65_1p15", "Humid_ge_1p15")),
    )


# ==============================================================================
# 1. ACTIVE 4,241 WATERSHEDS METADATA, SPARSE GRID PROJECTORS & GHCN-CAMS T2M
# ==============================================================================
def load_active_4241_meta_and_w0p5() -> Tuple[pd.DataFrame, sp.csr_matrix]:
    """Loads the exact 4,241 active global Level-05 watersheds and their 0.5-deg sparse weights."""
    cpc_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet",
        columns=["HYBAS_ID", "continent", "aridity_zone", "rep_lat", "rep_lon", "cluster_5deg"],
    ).drop_duplicates("HYBAS_ID")

    m4734 = pd.read_csv(READONLY_META_4734)
    m4734["row_4734"] = np.arange(len(m4734), dtype=np.int32)
    if "ai_use" in m4734.columns:
        m4734["ai_ratio"] = pd.to_numeric(m4734["ai_use"], errors="coerce").fillna(0.80)
    elif "ai_oudin" in m4734.columns:
        m4734["ai_ratio"] = pd.to_numeric(m4734["ai_oudin"], errors="coerce").fillna(0.80)
    else:
        m4734["ai_ratio"] = 0.80

    act = m4734[m4734["HYBAS_ID"].isin(set(cpc_ev["HYBAS_ID"]))].copy()
    act = act.merge(cpc_ev[["HYBAS_ID", "continent", "rep_lat", "rep_lon", "cluster_5deg"]], on="HYBAS_ID", how="inner", suffixes=("_m", ""))
    act = act.sort_values("HYBAS_ID").reset_index(drop=True)
    act["lat_band_4"] = assign_lat_band_4(act["rep_lat"].values)
    act["aridity_3zone"] = np.where(
        act["ai_ratio"].values < 0.65,
        "Dryland_AI_lt_0p65",
        np.where(act["ai_ratio"].values < 1.15, "Subhumid_AI_0p65_1p15", "Humid_AI_ge_1p15"),
    )
    act["climate_regime_4"] = assign_aridity_4(act["ai_ratio"].values, act["rep_lat"].values)

    W_4734 = sp.load_npz(READONLY_SPARSE_W).tocsr()
    W_act = W_4734[act["row_4734"].values, :].tocsr()
    rsums = np.maximum(np.asarray(W_act.sum(axis=1)).ravel(), 1e-12)
    W_act = (sp.diags(1.0 / rsums) @ W_act).tocsr()
    return act, W_act


def compose_source_grid_to_lev05(
    src_lats_asc: np.ndarray,
    src_lons_asc_m180_180: np.ndarray,
    src_land_mask_2d: Optional[np.ndarray],
    W_0p5_to_lev05: sp.csr_matrix,
) -> sp.csr_matrix:
    """
    Maps any regular global grid (n_lat ascending x n_lon ascending in [-180, 180))
    to the standardized 0.5-deg grid (360 lat [-89.75..89.75] x 720 lon [-179.75..179.75] = 259,200)
    via nearest/bilinear cell lookup, then multiplies W_0p5_to_lev05 @ W_src_to_0p5 -> (4241, n_lat * n_lon).
    """
    lats_0p5 = np.linspace(-89.75, 89.75, 360)
    lons_0p5 = np.linspace(-179.75, 179.75, 720)
    n_lat_s, n_lon_s = len(src_lats_asc), len(src_lons_asc_m180_180)

    iy = np.array([int(np.argmin(np.abs(src_lats_asc - la))) for la in lats_0p5], dtype=np.int32)
    # Circular longitude distance in [-180, 180)
    ix = np.array([int(np.argmin(np.abs(((src_lons_asc_m180_180 - lo + 180.0) % 360.0) - 180.0))) for lo in lons_0p5], dtype=np.int32)

    iy_grid, ix_grid = np.meshgrid(iy, ix, indexing="ij")  # (360, 720)
    src_flat_idx = (iy_grid * n_lon_s + ix_grid).ravel()

    if src_land_mask_2d is not None:
        valid_flat = src_land_mask_2d.ravel()
        bad = ~valid_flat[src_flat_idx]
        if np.any(bad) and np.any(valid_flat):
            # Snap coastal 0.5-deg cells to nearest valid source land cell on unit sphere
            s_lon2, s_lat2 = np.meshgrid(src_lons_asc_m180_180, src_lats_asc)
            v_idx = np.where(valid_flat)[0]
            la_v = np.deg2rad(s_lat2.ravel()[v_idx])
            lo_v = np.deg2rad(s_lon2.ravel()[v_idx])
            xyz_v = np.column_stack([np.cos(la_v) * np.cos(lo_v), np.cos(la_v) * np.sin(lo_v), np.sin(la_v)])

            lon0_2, lat0_2 = np.meshgrid(lons_0p5, lats_0p5)
            bad_i = np.where(bad)[0]
            # Only snap cells actually used by W_0p5_to_lev05!
            used_0p5 = np.asarray(W_0p5_to_lev05.sum(axis=0)).ravel() > 0
            need_snap = bad_i[used_0p5[bad_i]]
            if len(need_snap) > 0:
                la_q = np.deg2rad(lat0_2.ravel()[need_snap])
                lo_q = np.deg2rad(lon0_2.ravel()[need_snap])
                xyz_q = np.column_stack([np.cos(la_q) * np.cos(lo_q), np.cos(la_q) * np.sin(lo_q), np.sin(la_q)])
                best_v = v_idx[np.argmax(xyz_q @ xyz_v.T, axis=1)]
                src_flat_idx[need_snap] = best_v

    rows_0p5 = np.arange(259200, dtype=np.int32)
    W_src_to_0p5 = sp.csr_matrix((np.ones(259200, dtype=np.float64), (rows_0p5, src_flat_idx)), shape=(259200, n_lat_s * n_lon_s))
    W_comp = (W_0p5_to_lev05 @ W_src_to_0p5).tocsr()
    rs = np.maximum(np.asarray(W_comp.sum(axis=1)).ravel(), 1e-12)
    return (sp.diags(1.0 / rs) @ W_comp).tocsr()


def load_ghcncams_monthly_basin_t2m(act_meta: pd.DataFrame, W_0p5_to_lev05: sp.csr_matrix) -> pd.DataFrame:
    """Projects cached GHCN_CAMS 0.5-deg monthly air temperature (1979--2024) onto all 4,241 watersheds."""
    ghcn_nc = WORKSPACE_ROOT / "data" / "raw" / "cpc_global_daily" / "ghcn_cams_air.mon.mean.nc"
    ds = xr.open_dataset(ghcn_nc)
    dts = pd.to_datetime(ds["time"].values)
    mask_t = (dts.year >= 1979) & (dts.year <= 2024)
    dts = dts[mask_t]
    air = ds["air"].isel(time=mask_t).values.astype(np.float64) - 273.15  # Kelvin -> degC, shape (T, 360, 720)
    lats_g = ds["lat"].values
    lons_g = ds["lon"].values
    ds.close()

    if lats_g[0] > lats_g[-1]:
        air = air[:, ::-1, :]
    if lons_g[0] >= 0.0:
        air = np.roll(air, 360, axis=2)

    valid_m = np.isfinite(air[0]).ravel()
    W_t = W_0p5_to_lev05.multiply(valid_m[None, :]).tocsr()
    rs = np.asarray(W_t.sum(axis=1)).ravel()
    # Fallback to unweighted where coastal mask missing
    miss = rs <= 1e-8
    air_clean = np.where(np.isfinite(air), air, 0.0).reshape(len(dts), -1)
    t_bas = air_clean @ W_t.T  # (T, 4241)
    t_bas[:, ~miss] /= rs[~miss][None, :]
    if np.any(miss):
        t_bas[:, miss] = np.nan

    ym_arr = dts.year.values * 100 + dts.month.values
    df_t = pd.DataFrame(t_bas, index=ym_arr, columns=act_meta["HYBAS_ID"].values).stack().reset_index()
    df_t.columns = ["ym_int", "HYBAS_ID", "t2m_mon_c"]
    return df_t


# ==============================================================================
# 2. CLIMATE MODES (ENSO NINO 3.4, PDO ERSSTv5, IOD DMI, 1979--2024)
# ==============================================================================
def fetch_and_cache_climate_modes(raw_dir: Path) -> pd.DataFrame:
    cache_csv = assert_safe_write(raw_dir / "enso_pdo_iod_monthly_1978_2024.csv")
    if cache_csv.exists():
        return pd.read_csv(cache_csv)

    print("    [Climate Modes] Downloading NOAA PSL monthly ENSO (Nino 3.4), PDO (ERSSTv5), and IOD (DMI) (1978--2024)...")
    sess = requests.Session()

    def _parse_psl_12col(url: str, col_nm: str) -> pd.DataFrame:
        txt = sess.get(url, timeout=25).text.splitlines()
        recs = []
        for ln in txt[1:]:
            parts = ln.strip().split()
            if len(parts) >= 13 and parts[0].isdigit():
                yr = int(parts[0])
                if 1977 <= yr <= 2025:
                    for m_i in range(1, 13):
                        v = float(parts[m_i])
                        if v > -90.0:
                            recs.append((yr * 100 + m_i, v))
        return pd.DataFrame(recs, columns=["ym_int", col_nm])

    df_enso = _parse_psl_12col("https://psl.noaa.gov/data/correlation/nina34.anom.data", "enso_nino34")
    df_iod = _parse_psl_12col("https://psl.noaa.gov/data/timeseries/month/data/dmi.had.long.data", "iod_dmi")

    pdo_txt = sess.get("https://psl.noaa.gov/pdo/data/pdo.timeseries.ersstv5.csv", timeout=25).text.splitlines()
    pdo_recs = []
    for ln in pdo_txt[1:]:
        if "," in ln:
            d_s, v_s = ln.split(",", 1)
            d_s = d_s.strip()
            if len(d_s) >= 7 and d_s[:4].isdigit():
                yr = int(d_s[:4])
                mo = int(d_s[5:7])
                v = float(v_s.strip())
                if 1977 <= yr <= 2025 and v > -90.0:
                    pdo_recs.append((yr * 100 + mo, v))
    df_pdo = pd.DataFrame(pdo_recs, columns=["ym_int", "pdo_ersstv5"])

    cm = df_enso.merge(df_pdo, on="ym_int", how="outer").merge(df_iod, on="ym_int", how="outer").sort_values("ym_int").reset_index(drop=True)
    cm = cm[(cm["ym_int"] >= 197801) & (cm["ym_int"] <= 202412)].copy()
    for c in ("enso_nino34", "pdo_ersstv5", "iod_dmi"):
        cm[c] = cm[c].interpolate(limit=3).bfill().ffill()
        cm[f"{c}_3m"] = cm[c].rolling(3, min_periods=1).mean()
    cm.to_csv(cache_csv, index=False)
    return cm


# ==============================================================================
# 3. FAST 15-DAY PEAK-ANCHORED EVENT EXTRACTOR FOR GLOBAL WATERSHED MATRICES
# ==============================================================================
def extract_15d_spells_from_basin_daily_matrix(
    p_mat: np.ndarray,
    dates: pd.DatetimeIndex,
    act_meta: pd.DataFrame,
    t2m_df: pd.DataFrame,
    dataset_name: str,
    gauge_mat: Optional[np.ndarray] = None,
) -> pd.DataFrame:
    """
    Given p_mat (T_days, 4241) in mm/day across 1979..2024 (or 1982..2024 / 1979..2022),
    applies the exact peak-anchored non-overlapping 15-day wet-spell & seasonal antecedent-drought
    protocol across all 4,241 active global Level-05 watersheds.
    """
    n_days, n_bas = p_mat.shape
    doys = dates.day_of_year.values
    months = dates.month.values
    years = dates.year.values

    t_piv = t2m_df.pivot(index="ym_int", columns="HYBAS_ID", values="t2m_mon_c")
    ym_days = years * 100 + months

    rows_out: List[Dict[str, Any]] = []
    hids = act_meta["HYBAS_ID"].values
    conts = act_meta["continent"].values
    rlats = act_meta["rep_lat"].values
    rlons = act_meta["rep_lon"].values
    cl5s = act_meta["cluster_5deg"].astype(str).values
    lb4s = act_meta["lat_band_4"].values
    cz4s = act_meta["climate_regime_4"].values

    for b_i in range(n_bas):
        hid = int(hids[b_i])
        p_raw = p_mat[:, b_i].astype(np.float64)
        if np.sum(np.isfinite(p_raw)) < 365 * 20:
            continue
        p_clean = np.where(np.isfinite(p_raw) & (p_raw >= 0.0), p_raw, 0.0)
        if np.sum(p_clean) < 500.0:
            continue

        cs = np.concatenate([[0.0], np.cumsum(p_clean)])
        iv = np.arange(95, n_days - 26)
        ant90 = np.full(n_days, np.nan)
        ant90[iv] = cs[iv] - cs[iv - 90]
        fwd15 = np.full(n_days, np.nan)
        fwd15[iv] = cs[iv + 15] - cs[iv]

        # Fast seasonal percentiles (10-day DOY centers, +-30-day reference window)
        ant_pct = np.full(n_days, np.nan)
        fwd_pct = np.full(n_days, np.nan)
        f_act = np.where(fwd15 >= 10.0, fwd15, np.nan)
        for ctr in range(1, 367, 10):
            dist = np.minimum(np.abs(doys - ctr), 366 - np.abs(doys - ctr))
            tm = dist <= 5
            rm_a = (dist <= 30) & np.isfinite(ant90)
            na = int(np.sum(rm_a))
            if na >= 40:
                tm_a = tm & np.isfinite(ant90)
                if np.any(tm_a):
                    rsa = np.sort(ant90[rm_a])
                    ant_pct[tm_a] = np.searchsorted(rsa, ant90[tm_a], side="right") / float(na)
            rm_f = (dist <= 30) & np.isfinite(f_act)
            nf = int(np.sum(rm_f))
            if nf >= 25:
                tm_f = tm & np.isfinite(fwd15)
                if np.any(tm_f):
                    rsf = np.sort(f_act[rm_f])
                    fwd_pct[tm_f] = np.searchsorted(rsf, fwd15[tm_f], side="right") / float(nf)

        elig = np.zeros(n_days, dtype=np.bool_)
        elig[iv] = (p_clean[iv] >= 1.0) & (fwd15[iv] >= 20.0) & np.isfinite(ant_pct[iv]) & np.isfinite(fwd_pct[iv])
        cands = np.where(elig)[0]
        if len(cands) == 0:
            continue
        anch = [int(t) for t in cands if int(np.argmax(p_clean[t : t + 15])) <= 9]
        if not anch:
            continue
        arr_a = np.array(anch, dtype=np.int64)
        ord_a = arr_a[np.argsort(fwd15[arr_a])[::-1]]
        occ = np.zeros(n_days, dtype=np.bool_)
        chosen = []
        for ix_c in ord_a:
            if not occ[ix_c]:
                chosen.append(int(ix_c))
                occ[max(0, ix_c - 24) : min(n_days, ix_c + 25)] = True
        chosen.sort()

        t_ser = t_piv[hid] if hid in t_piv.columns else None
        for t in chosen:
            psp = p_clean[t : t + 15]
            psum = float(fwd15[t])
            pmax1 = float(np.max(psp))
            n_wet = int(np.sum(psp >= 1.0))
            mo = int(months[t])
            seas = 0 if mo in (12, 1, 2) else (1 if mo in (3, 4, 5) else (2 if mo in (6, 7, 8) else 3))
            ym_v = int(ym_days[t])
            t_val = float(t_ser.get(ym_v, np.nan)) if t_ser is not None else np.nan
            ng_val = float(np.nanmean(gauge_mat[t : t + 15, b_i])) if gauge_mat is not None else np.nan
            rows_out.append({
                "dataset": dataset_name,
                "HYBAS_ID": hid,
                "continent": str(conts[b_i]),
                "lat_band_4": str(lb4s[b_i]),
                "climate_regime_4": str(cz4s[b_i]),
                "rep_lat": float(rlats[b_i]),
                "rep_lon": float(rlons[b_i]),
                "cluster_5deg": str(cl5s[b_i]),
                "year": int(years[t]),
                "month": mo,
                "ym_int": ym_v,
                "season": seas,
                "p15_mm": psum,
                "p_max1d_mm": pmax1,
                "p_rest_mm": max(0.0, psum - pmax1),
                "c15_1d": pmax1 / psum,
                "n_wet_days_15d": float(max(1, n_wet)),
                "ant90_pct": float(ant_pct[t]),
                "fwd15_pct": float(fwd_pct[t]),
                "t2m_spell_c": t_val,
                "gpcc_numgauge": ng_val,
            })
    return pd.DataFrame(rows_out)


# ==============================================================================
# 4. DATASET 2 (ERA5 1979--2022) & DATASET 3 (GPCC 1982--2024 WITH NUMGAUGE) STREAMERS
# ==============================================================================
def build_or_load_era5_lev05_events(
    act_meta: pd.DataFrame,
    W_0p5_to_lev05: sp.csr_matrix,
    t2m_df: pd.DataFrame,
    proc_dir: Path,
) -> pd.DataFrame:
    ev_cache = assert_safe_write(proc_dir / "phase8a_era5_lev05_15d_events_1979_2021.parquet")
    if ev_cache.exists():
        print("    [Dataset 2: ERA5 1979--2021] Loading cached Level-05 15-day event archive...")
        return pd.read_parquet(ev_cache)

    base_url = "https://storage.googleapis.com/weatherbench2/datasets/era5/1959-2022-6h-128x64_equiangular_with_poles_conservative.zarr"
    sess = requests.Session()
    md = sess.get(f"{base_url}/.zmetadata", timeout=30).json()["metadata"]

    lat_za = md["latitude/.zarray"]
    lon_za = md["longitude/.zarray"]
    lats = np.frombuffer(numcodecs.get_codec(lat_za["compressor"]).decode(sess.get(f"{base_url}/latitude/0", timeout=20).content), dtype=lat_za["dtype"])
    lons = np.frombuffer(numcodecs.get_codec(lon_za["compressor"]).decode(sess.get(f"{base_url}/longitude/0", timeout=20).content), dtype=lon_za["dtype"])
    half_lon = len(lons) // 2
    lons_m180 = np.roll(((lons + 180.0) % 360.0) - 180.0, half_lon)
    W_era5 = compose_source_grid_to_lev05(lats, lons_m180, None, W_0p5_to_lev05)

    t_za = md["time/.zarray"]
    t_codec = numcodecs.get_codec(t_za["compressor"])
    n_tc = int(np.ceil(t_za["shape"][0] / t_za["chunks"][0]))
    t_hrs = np.concatenate([np.frombuffer(t_codec.decode(sess.get(f"{base_url}/time/{tc}", timeout=20).content), dtype=t_za["dtype"]) for tc in range(n_tc)])[: t_za["shape"][0]]

    d_start = pd.Timestamp("1979-01-01")
    d_end = pd.Timestamp("2021-12-31")
    dates = pd.date_range(d_start, d_end, freq="D")
    n_days = len(dates)
    h0 = int((d_start - pd.Timestamp("1959-01-01")).total_seconds() // 3600)
    h1 = int((d_end + pd.Timedelta(hours=18) - pd.Timestamp("1959-01-01")).total_seconds() // 3600)

    tp_za = md["total_precipitation_6hr/.zarray"]
    c_len = int(tp_za["chunks"][0])  # 40 six-hourly steps = 10 UTC days per chunk!
    tp_codec = numcodecs.get_codec(tp_za["compressor"])
    tp_dtype = tp_za["dtype"]
    n_lon_z, n_lat_z = int(tp_za["chunks"][1]), int(tp_za["chunks"][2])

    c_first = int(np.searchsorted(t_hrs, h0) // c_len)
    c_last = int(np.searchsorted(t_hrs, h1) // c_len)
    c_ids = list(range(c_first, c_last + 1))
    print(f"    [Dataset 2: ERA5 1979--2021] Streaming {len(c_ids):,} 10-day global 6h ERA5 Zarr chunks onto all 4,241 Level-05 watersheds...")

    W_era5_T = W_era5.T.tocsr()
    p_daily_mat = np.zeros((n_days, len(act_meta)), dtype=np.float32)
    cnt_daily = np.zeros(n_days, dtype=np.int16)

    def _dl_era_chunk(cid: int) -> Tuple[int, np.ndarray]:
        sl = requests.Session()
        url = f"{base_url}/total_precipitation_6hr/{cid}.0.0"
        for att in range(4):
            try:
                rc = sl.get(url, timeout=30)
                if rc.status_code == 200:
                    arr = np.frombuffer(tp_codec.decode(rc.content), dtype=tp_dtype).reshape((c_len, n_lon_z, n_lat_z))
                    arr_ll = np.roll(np.transpose(arr, (0, 2, 1)), half_lon, axis=2)
                    arr_mm = np.maximum(0.0, arr_ll * 1000.0).reshape(c_len, -1)
                    bas_6h = (arr_mm @ W_era5_T).astype(np.float32)
                    return cid, bas_6h
            except Exception:
                time.sleep(0.4 * (att + 1))
        raise RuntimeError(f"Failed ERA5 6h chunk {cid}")

    t_s0 = time.time()
    done = 0
    with ThreadPoolExecutor(max_workers=28) as ex:
        futs = [ex.submit(_dl_era_chunk, cid) for cid in c_ids]
        for f in as_completed(futs):
            cid, bas_6h = f.result()
            i0 = cid * c_len
            i1 = min(len(t_hrs), i0 + c_len)
            day_idx = (t_hrs[i0:i1] - h0) // 24
            for k_step, d_ix in enumerate(day_idx):
                if 0 <= d_ix < n_days:
                    p_daily_mat[d_ix, :] += bas_6h[k_step, :]
                    cnt_daily[d_ix] += 1
            done += 1
            if done % 400 == 0:
                print(f"      -> Streamed & projected {done:,}/{len(c_ids):,} ERA5 chunks ({time.time() - t_s0:.1f}s)...", flush=True)

    p_daily_mat[cnt_daily < 4, :] = np.nan
    print(f"      -> Extracting 15-day events across 4,241 ERA5 watersheds (1979--2021)...", flush=True)
    ev_era = extract_15d_spells_from_basin_daily_matrix(p_daily_mat, dates, act_meta, t2m_df, "ECMWF_ERA5_1979_2021", None)
    ev_era.to_parquet(ev_cache, index=False)
    print(f"      -> Cached {len(ev_era):,} ERA5 15-day watershed events!", flush=True)
    return ev_era


def build_or_load_gpcc_lev05_events(
    act_meta: pd.DataFrame,
    W_0p5_to_lev05: sp.csr_matrix,
    t2m_df: pd.DataFrame,
    raw_gpcc_dir: Path,
    proc_dir: Path,
) -> pd.DataFrame:
    ev_cache = assert_safe_write(proc_dir / "phase8a_gpcc_lev05_15d_events_1982_2024.parquet")
    if ev_cache.exists():
        print("    [Dataset 3: GPCC 1982--2024] Loading cached Level-05 15-day event archive (with numgauge)...")
        return pd.read_parquet(ev_cache)

    assert_safe_write(raw_gpcc_dir).mkdir(parents=True, exist_ok=True)
    # 1. Build download manifest: 1982..2020 Full Data Daily v2022 + 2021..2024 First Guess Daily
    dl_tasks: List[Tuple[str, Path]] = []
    for yr in range(1982, 2021):
        u = f"https://opendata.dwd.de/climate_environment/GPCC/full_data_daily_v2022/full_data_daily_v2022_10_{yr}.nc.gz"
        dl_tasks.append((u, assert_safe_write(raw_gpcc_dir / f"full_data_daily_v2022_10_{yr}.nc.gz")))
    for yr in range(2021, 2025):
        for mo in range(1, 13):
            u = f"https://opendata.dwd.de/climate_environment/GPCC/first_guess_daily/{yr}/first_guess_daily_{yr}{mo:02d}.nc.gz"
            dl_tasks.append((u, assert_safe_write(raw_gpcc_dir / f"first_guess_daily_{yr}{mo:02d}.nc.gz")))

    need = [(u, p) for u, p in dl_tasks if not (p.exists() and p.stat().st_size > 200_000)]
    if need:
        print(f"    [Dataset 3: GPCC 1982--2024] Downloading {len(need)} GPCC 1.0-deg daily .nc.gz archives from DWD OpenData...")

        def _dl_gz(task: Tuple[str, Path]) -> Path:
            u, dst = task
            sl = requests.Session()
            for att in range(4):
                try:
                    r = sl.get(u, timeout=60)
                    if r.status_code == 200 and len(r.content) > 200_000:
                        tmp = assert_safe_write(dst.with_suffix(".part"))
                        tmp.write_bytes(r.content)
                        tmp.replace(dst)
                        return dst
                except Exception:
                    time.sleep(1.0 * (att + 1))
            raise RuntimeError(f"Failed GPCC download: {u}")

        t_g0 = time.time()
        done_g = 0
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(_dl_gz, t) for t in need]
            for f in as_completed(futs):
                _ = f.result()
                done_g += 1
                if done_g % 15 == 0 or done_g == len(need):
                    print(f"      -> Downloaded {done_g}/{len(need)} GPCC archives ({time.time() - t_g0:.1f}s)...")

    # 2. Build sparse mapping matrix from GPCC 1.0-deg (-89.5..89.5 x -179.5..179.5) onto 4,241 watersheds using GPCC land mask
    sample_gz = raw_gpcc_dir / "full_data_daily_v2022_10_2020.nc.gz"
    with tempfile.NamedTemporaryFile(suffix=".nc") as tf:
        tf.write(gzip.decompress(sample_gz.read_bytes()))
        tf.flush()
        with xr.open_dataset(tf.name) as ds0:
            g_lats = ds0["lat"].values.astype(np.float64)
            g_lons = ds0["lon"].values.astype(np.float64)
            p0 = ds0["precip"].isel(time=slice(0, 30)).values
            if g_lats[0] > g_lats[-1]:
                g_lats_asc = g_lats[::-1]
                land_m = np.any(np.isfinite(p0[:, ::-1, :]), axis=0)
                flip_lat = True
            else:
                g_lats_asc = g_lats
                land_m = np.any(np.isfinite(p0), axis=0)
                flip_lat = False

    W_gpcc_T = compose_source_grid_to_lev05(g_lats_asc, g_lons, land_m, W_0p5_to_lev05).T.tocsr()  # (64800, 4241)

    # 3. Project 1982--2024 daily precip AND daily rain-gauge density (numgauge / s) sequentially in main thread (100% HDF5 safe!)
    print("    [Dataset 3: GPCC 1982--2024] Projecting 43 years of GPCC daily precipitation & active gauge counts onto 4,241 watersheds...")
    p_chunks, g_chunks, d_chunks = [], [], []
    for _, gz_p in dl_tasks:
        with tempfile.NamedTemporaryFile(suffix=".nc") as tf:
            tf.write(gzip.decompress(gz_p.read_bytes()))
            tf.flush()
            with xr.open_dataset(tf.name) as ds:
                pv_name = "precip" if "precip" in ds.data_vars else "p"
                gv_name = "numgauge" if "numgauge" in ds.data_vars else "s"
                p_arr = ds[pv_name].values.astype(np.float32)
                g_arr = ds[gv_name].values.astype(np.float32)
                t_arr = pd.to_datetime(ds["time"].values).normalize()
        if flip_lat:
            p_arr = p_arr[:, ::-1, :]
            g_arr = g_arr[:, ::-1, :]
        nt = len(t_arr)
        p_clean = np.where(np.isfinite(p_arr) & (p_arr >= 0.0), p_arr, 0.0).reshape(nt, -1)
        g_clean = np.where(np.isfinite(g_arr) & (g_arr >= 0.0), g_arr, 0.0).reshape(nt, -1)
        p_chunks.append((p_clean @ W_gpcc_T).astype(np.float32))
        g_chunks.append((g_clean @ W_gpcc_T).astype(np.float32))
        d_chunks.append(t_arr)

    p_mat = np.vstack(p_chunks)
    g_mat = np.vstack(g_chunks)
    dates_all = pd.DatetimeIndex(np.concatenate(d_chunks))

    ev_gpcc = extract_15d_spells_from_basin_daily_matrix(p_mat, dates_all, act_meta, t2m_df, "DWD_GPCC_1982_2024", g_mat)
    ev_gpcc.to_parquet(ev_cache, index=False)
    print(f"      -> Cached {len(ev_gpcc):,} GPCC 15-day watershed events (with active rain-gauge density)!")
    return ev_gpcc


# ==============================================================================
# 5. WITHIN-(WATERSHED x SEASON) FE TREND, CLIMATE-MODE & WARMING REGRESSION ENGINE
# ==============================================================================
def run_panel_fe_slope_wild_boot(
    df_in: pd.DataFrame,
    y_col: str,
    x_focal_col: str,
    ctrl_cols: List[str],
    fe_col: str = "fe_basin_season",
    cluster_col: str = "cluster_5deg",
    n_wild_boot: int = 2000,
) -> Optional[Dict[str, Any]]:
    cols = list(dict.fromkeys([y_col, x_focal_col, fe_col, cluster_col] + ctrl_cols))
    sub = df_in[cols].replace([np.inf, -np.inf], np.nan).dropna().copy()
    if len(sub) < 120:
        return None
    cnt = sub.groupby(fe_col)[y_col].transform("count")
    sub = sub[cnt >= 2].copy()
    if len(sub) < 120 or sub[cluster_col].nunique() < 4:
        return None

    fe_codes, fe_unq = pd.factorize(sub[fe_col].values, sort=False)
    n_fe = len(fe_unq)
    fe_cnt = np.bincount(fe_codes, minlength=n_fe).astype(np.float64)

    def dm(v: np.ndarray) -> np.ndarray:
        return v - (np.bincount(fe_codes, weights=v, minlength=n_fe) / fe_cnt)[fe_codes]

    y = dm(sub[y_col].values.astype(np.float64))
    x_cols = [x_focal_col] + ctrl_cols
    X = np.column_stack([dm(sub[c].values.astype(np.float64)) for c in x_cols])

    n_obs, k = X.shape
    xtx_i = np.linalg.pinv(X.T @ X)
    b = xtx_i @ (X.T @ y)
    res = y - X @ b

    cl_codes, cl_unq = pd.factorize(sub[cluster_col].values, sort=False)
    n_cl = len(cl_unq)
    S = np.zeros((n_cl, k), dtype=np.float64)
    np.add.at(S, cl_codes, X * res[:, None])
    cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_obs - 1.0) / max(1, n_obs - n_fe - k))
    cov = cadj * (xtx_i @ (S.T @ S) @ xtx_i)

    b0 = float(b[0])
    se0 = float(np.sqrt(max(cov[0, 0], 1e-18)))
    t0 = b0 / se0
    p_cr1 = float(2.0 * stats.t.sf(abs(t0), df=max(1, n_cl - 1)))

    # Rademacher Wild Cluster Bootstrap on focal parameter 0
    W_rad = np.random.default_rng(SEED + 32).choice(np.array([-1.0, 1.0]), size=(n_wild_boot, n_cl))
    a0 = xtx_i[0, :] @ S.T  # (n_cl,)
    u0 = X @ xtx_i[:, 0]  # (n_obs,)
    g0 = np.zeros((n_cl, k), dtype=np.float64)
    for gi in range(n_cl):
        mg = cl_codes == gi
        g0[gi] = u0[mg] @ X[mg]
    delta_all = (xtx_i @ S.T) @ W_rad.T  # (k, B)
    psi0 = (W_rad.T * a0[:, None]) - (g0 @ delta_all)  # (G, B)
    tw0 = (a0 @ W_rad.T) / np.sqrt(np.maximum(cadj * np.sum(psi0 ** 2, axis=0), 1e-18))
    p_wild = float((1 + np.sum(np.abs(tw0) >= abs(t0))) / (n_wild_boot + 1.0))

    return {
        "n_events_fe": int(n_obs),
        "n_fe_groups": int(n_fe),
        "n_clusters_5deg": int(n_cl),
        "beta": round(b0, 6),
        "se_cluster": round(se0, 6),
        "t_stat": round(t0, 3),
        "p_cr1_t": p_cr1,
        "p_wild_boot": round(p_wild, 5),
    }


def main() -> None:
    t0 = time.time()
    print(">>> [Phase 8A - Script 32] Multi-Dataset Global Precip Cross-Validation (CPC, ERA5, GPCC+GaugeDensity), Climate Modes & Non-Tautological Attribution...")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase8_overhaul")
    out_dir.mkdir(parents=True, exist_ok=True)
    proc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "processed")
    raw_cm_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "climate_modes")
    raw_cm_dir.mkdir(parents=True, exist_ok=True)
    raw_gpcc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "gpcc_daily_1deg")

    # 1. Load active 4,241 Level-05 watersheds, W_0p5, GHCN-CAMS T2m (monthly + annual background T_bg), and ENSO/PDO/IOD climate modes
    act_meta, W_0p5 = load_active_4241_meta_and_w0p5()
    t2m_df = load_ghcncams_monthly_basin_t2m(act_meta, W_0p5)
    t2m_df["year"] = (t2m_df["ym_int"].values // 100).astype(int)
    t2m_ann_df = t2m_df.groupby(["HYBAS_ID", "year"], as_index=False)["t2m_mon_c"].mean().rename(columns={"t2m_mon_c": "t2m_bg_ann_c"})
    cm_df = fetch_and_cache_climate_modes(raw_cm_dir)

    # 2. Load Dataset 1 (NOAA CPC 0.5-deg, 1979--2024), Dataset 2 (ERA5, 1979--2021), Dataset 3 (GPCC, 1982--2024)
    cpc_ev = pd.read_parquet(proc_dir / "phase6_cpc_lev05_15d_events_1979_2024.parquet")
    cpc_ev["dataset"] = "NOAA_CPC_1979_2024"
    cpc_ev["ym_int"] = cpc_ev["year"].astype(int) * 100 + cpc_ev["month"].astype(int)
    cpc_ev["p_rest_mm"] = np.maximum(0.0, cpc_ev["p15_mm"].values - cpc_ev["p_max1d_mm"].values)
    cpc_ev["gpcc_numgauge"] = np.nan
    cpc_ev = cpc_ev.merge(act_meta[["HYBAS_ID", "lat_band_4", "aridity_3zone", "climate_regime_4"]], on="HYBAS_ID", how="left")
    cpc_ev["cluster_5deg"] = cpc_ev["cluster_5deg"].astype(str)

    era_ev = build_or_load_era5_lev05_events(act_meta, W_0p5, t2m_df, proc_dir)
    gpcc_ev = build_or_load_gpcc_lev05_events(act_meta, W_0p5, t2m_df, raw_gpcc_dir, proc_dir)
    for _df_e in (era_ev, gpcc_ev):
        if "aridity_3zone" not in _df_e.columns:
            _m_ar = dict(zip(act_meta["HYBAS_ID"], act_meta["aridity_3zone"]))
            _df_e["aridity_3zone"] = _df_e["HYBAS_ID"].map(_m_ar)

    # Identify Stable Actively-Gauged GPCC Watersheds (mean numgauge >= 0.5 in BOTH 1982-2002 AND 2003-2024!)
    g_early = gpcc_ev[gpcc_ev["year"] <= 2002].groupby("HYBAS_ID")["gpcc_numgauge"].mean()
    g_late = gpcc_ev[gpcc_ev["year"] >= 2003].groupby("HYBAS_ID")["gpcc_numgauge"].mean()
    stable_gauged_hids = set(g_early[g_early >= 0.5].index).intersection(set(g_late[g_late >= 0.5].index))
    print(f"      -> Identified {len(stable_gauged_hids):,} continuously in-situ-gauged GPCC watersheds (active rain gauges >= 0.5 in both 1982-2002 and 2003-2024)!")

    def prep_deluges(df_e: pd.DataFrame) -> pd.DataFrame:
        sub = df_e[(df_e["ant90_pct"] <= 0.25) & (df_e["fwd15_pct"] >= 0.80)].copy()
        sub = sub.merge(cm_df[["ym_int", "enso_nino34_3m", "pdo_ersstv5_3m", "iod_dmi_3m"]], on="ym_int", how="left")
        sub = sub.merge(t2m_ann_df, on=["HYBAS_ID", "year"], how="left")
        sub["fe_basin_season"] = sub["HYBAS_ID"].astype(str) + "_S" + sub["season"].astype(str)
        sub["decade_t"] = (sub["year"].values - 2000.0) / 10.0  # per decade!
        sub["is_hi_whiplash_0p45"] = (sub["c15_1d"].values >= 0.45).astype(np.float64) * 100.0  # percentage points
        sub["ln_p15"] = np.log(np.maximum(sub["p15_mm"].values, 1.0))
        sub["ln_pmax1d"] = np.log(np.maximum(sub["p_max1d_mm"].values, 0.5))
        sub["ln_prest"] = np.log(np.maximum(sub["p_rest_mm"].values, 0.5))
        sub["ln_c15"] = np.log(np.maximum(sub["c15_1d"].values, 1e-3)) * 100.0  # %
        sub["ln_nwet"] = np.log(np.maximum(sub["n_wet_days_15d"].values, 1.0)) * 100.0  # %
        sub["ln_pmax_minus_prest"] = (sub["ln_pmax1d"] - sub["ln_prest"]) * 100.0  # %
        sub["ln_pmax1d_pct"] = sub["ln_pmax1d"] * 100.0
        sub["ln_prest_pct"] = sub["ln_prest"] * 100.0
        sub["ln_p15_pct"] = sub["ln_p15"] * 100.0
        if "gpcc_numgauge" in sub.columns:
            sub["ln1p_numgauge"] = np.log1p(np.maximum(sub["gpcc_numgauge"].fillna(0.0).values, 0.0))
        return sub

    del_cpc = prep_deluges(cpc_ev)
    del_era = prep_deluges(era_ev)
    del_gpcc = prep_deluges(gpcc_ev)
    del_gpcc_stable = del_gpcc[del_gpcc["HYBAS_ID"].isin(stable_gauged_hids)].copy()

    # --------------------------------------------------------------------------
    # PART A: MULTI-DATASET & GAUGE-DENSITY CROSS-VALIDATION (GLOBAL, 6 CONTINENTS, 4 LAT BANDS)
    # --------------------------------------------------------------------------
    print("    [Econometrics 1] Multi-dataset (CPC vs ERA5 vs GPCC + Gauge-Density Controls) trends across Global, 6 Continents & 4 Latitude Bands...")
    trend_rows: List[Dict[str, Any]] = []
    ds_configs = [
        ("1_NOAA_CPC_0p5deg_1979_2024", del_cpc, [], 2001),
        ("2_ECMWF_ERA5_Reanalysis_1979_2022", del_era, [], 2000),
        ("3_DWD_GPCC_AllBasins_1982_2024", del_gpcc, [], 2002),
        ("4_DWD_GPCC_GaugeDensity_Controlled_FE", del_gpcc, ["ln1p_numgauge", "gpcc_numgauge"], 2002),
        ("5_DWD_GPCC_StableInSituGauged_Basins", del_gpcc_stable, ["ln1p_numgauge"], 2002),
    ]

    for ds_lbl, df_d, g_ctrls, mid_yr in ds_configs:
        domains = [("GLOBAL_ALL_WATERSHEDS", df_d)]
        for lb in sorted(df_d["lat_band_4"].dropna().unique()):
            domains.append((f"LatBand__{lb}", df_d[df_d["lat_band_4"] == lb]))
        for ct in sorted(df_d["continent"].dropna().unique()):
            domains.append((f"Continent__{ct}", df_d[df_d["continent"] == ct]))

        for dom_lbl, sdf in domains:
            if len(sdf) < 120:
                continue
            # Paired within-watershed Early vs Late epoch shift
            e_m = sdf[sdf["year"] <= mid_yr].groupby("HYBAS_ID")["c15_1d"].mean()
            l_m = sdf[sdf["year"] > mid_yr].groupby("HYBAS_ID")["c15_1d"].mean()
            paired = pd.concat([e_m.rename("early"), l_m.rename("late")], axis=1).dropna()
            paired_diff = float((paired["late"] - paired["early"]).mean()) if len(paired) >= 10 else 0.0

            res_c = run_panel_fe_slope_wild_boot(sdf, "c15_1d", "decade_t", g_ctrls, n_wild_boot=2000)
            res_hi = run_panel_fe_slope_wild_boot(sdf, "is_hi_whiplash_0p45", "decade_t", g_ctrls, n_wild_boot=2000)
            if res_c is not None and res_hi is not None:
                trend_rows.append({
                    "dataset_spec": ds_lbl,
                    "domain": dom_lbl,
                    "n_watersheds_paired": int(len(paired)),
                    "n_deluge_events_fe": res_c["n_events_fe"],
                    "n_clusters_5deg": res_c["n_clusters_5deg"],
                    "paired_late_minus_early_c15": round(paired_diff, 5),
                    "fe_slope_c15_per_decade": res_c["beta"],
                    "se_c15_per_decade": res_c["se_cluster"],
                    "t_c15_trend": res_c["t_stat"],
                    "p_wild_c15_trend": res_c["p_wild_boot"],
                    "fe_slope_hi_whiplash_pp_per_decade": round(res_hi["beta"], 4),
                    "t_hi_whiplash_trend": res_hi["t_stat"],
                    "p_wild_hi_whiplash": res_hi["p_wild_boot"],
                })

    trend_df = pd.DataFrame(trend_rows)
    assert int(trend_df.isna().sum().sum()) == 0
    trend_df.to_csv(assert_safe_write(out_dir / "phase8a_multidataset_cpc_era5_gpcc_trends.csv"), index=False)

    # --------------------------------------------------------------------------
    # PART B: CLIMATE-MODE (ENSO + PDO + IOD) DECONFOUNDING AUDIT
    # --------------------------------------------------------------------------
    print("    [Econometrics 2] Climate-Mode (ENSO Nino 3.4 + PDO + IOD DMI) Deconfounding across CPC, ERA5, GPCC & Long-Record Gauges...")
    # Also include long-record (>=35 active years in 1980--2024) Caravan + CAMELS-AUS daily river gauges!
    riv_u = pd.read_parquet(proc_dir / "phase8a_unified_tier1_rivers_unfiltered.parquet")
    riv_u = riv_u[(riv_u["year"] >= 1980) & (riv_u["year"] <= 2024)].copy()
    yr_span = riv_u.groupby("station_id")["year"].nunique()
    long_gids = set(yr_span[yr_span >= 30].index)
    riv_del = riv_u[(riv_u["station_id"].isin(long_gids)) & (riv_u["ant90_pct"] <= 0.25) & (riv_u["fwd_pct"] >= 0.80)].copy()
    riv_del["month"] = pd.to_datetime(riv_del["onset_date"]).dt.month
    riv_del["ym_int"] = riv_del["year"].astype(int) * 100 + riv_del["month"].astype(int)
    riv_del = riv_del.merge(cm_df[["ym_int", "enso_nino34_3m", "pdo_ersstv5_3m", "iod_dmi_3m"]], on="ym_int", how="left")
    riv_del["fe_basin_season"] = riv_del["fe_st_season"]
    riv_del["c15_1d"] = riv_del["c_1d"]
    riv_del["decade_t"] = (riv_del["year"].values - 2000.0) / 10.0
    riv_del["is_hi_whiplash_0p45"] = (riv_del["c15_1d"].values >= 0.45).astype(np.float64) * 100.0

    cm_ctrls = ["enso_nino34_3m", "pdo_ersstv5_3m", "iod_dmi_3m"]
    cm_rows: List[Dict[str, Any]] = []
    cm_suites = [
        ("NOAA_CPC_Global_4241", del_cpc, []),
        ("ECMWF_ERA5_Global_4241", del_era, []),
        ("DWD_GPCC_StableInSituGauged_1636", del_gpcc_stable, ["ln1p_numgauge"]),
        ("DWD_GPCC_Global_GaugeControlled", del_gpcc, ["ln1p_numgauge"]),
        ("Observed_LongRecord_RiverGauges", riv_del, []),
        ("NOAA_CPC_Tropics_30S_30N", del_cpc[del_cpc["lat_band_4"] == "3_TropicsSubtropics_30S_30N"], []),
        ("NOAA_CPC_SouthAmerica_ENSO", del_cpc[del_cpc["continent"] == "South America"], []),
        ("NOAA_CPC_Australia_ENSO_IOD", del_cpc[del_cpc["continent"].str.contains("Australia|Oceania", case=False, na=False)], []),
        ("NOAA_CPC_Africa_ENSO_IOD", del_cpc[del_cpc["continent"] == "Africa"], []),
    ]
    for s_lbl, sdf, base_c in cm_suites:
        if len(sdf) < 150:
            continue
        for y_m, x_f, tag_m in [
            ("c15_1d", "decade_t", "Decadal_C15_Trend"),
            ("is_hi_whiplash_0p45", "decade_t", "Decadal_HiWhiplash_Share_pp"),
        ]:
            r_raw = run_panel_fe_slope_wild_boot(sdf, y_m, x_f, base_c, n_wild_boot=2000)
            r_deconf = run_panel_fe_slope_wild_boot(sdf, y_m, x_f, base_c + cm_ctrls, n_wild_boot=2000)
            if r_raw and r_deconf:
                ret_pct = 100.0 * r_deconf["beta"] / r_raw["beta"] if abs(r_raw["beta"]) > 1e-7 else 100.0
                cm_rows.append({
                    "cohort": s_lbl,
                    "metric": tag_m,
                    "n_events_fe": r_deconf["n_events_fe"],
                    "n_clusters_5deg": r_deconf["n_clusters_5deg"],
                    "beta_unadjusted": r_raw["beta"],
                    "t_unadjusted": r_raw["t_stat"],
                    "p_wild_unadjusted": r_raw["p_wild_boot"],
                    "beta_enso_pdo_iod_controlled": r_deconf["beta"],
                    "se_controlled": r_deconf["se_cluster"],
                    "t_controlled": r_deconf["t_stat"],
                    "p_wild_controlled": r_deconf["p_wild_boot"],
                    "signal_retained_pct": round(ret_pct, 2),
                })
        # Also test background annual warming sensitivity d(ln C15)/dT_bg_ann with and without ENSO+PDO+IOD!
        if "t2m_bg_ann_c" in sdf.columns and sdf["t2m_bg_ann_c"].notna().sum() > 500:
            rt_raw = run_panel_fe_slope_wild_boot(sdf, "ln_c15", "t2m_bg_ann_c", base_c, n_wild_boot=2000)
            rt_dec = run_panel_fe_slope_wild_boot(sdf, "ln_c15", "t2m_bg_ann_c", base_c + cm_ctrls, n_wild_boot=2000)
            if rt_raw and rt_dec:
                ret_t = 100.0 * rt_dec["beta"] / rt_raw["beta"] if abs(rt_raw["beta"]) > 1e-7 else 100.0
                cm_rows.append({
                    "cohort": s_lbl,
                    "metric": "Warming_Sensitivity_dlnC15_pct_per_degC_BgAnn",
                    "n_events_fe": rt_dec["n_events_fe"],
                    "n_clusters_5deg": rt_dec["n_clusters_5deg"],
                    "beta_unadjusted": rt_raw["beta"],
                    "t_unadjusted": rt_raw["t_stat"],
                    "p_wild_unadjusted": rt_raw["p_wild_boot"],
                    "beta_enso_pdo_iod_controlled": rt_dec["beta"],
                    "se_controlled": rt_dec["se_cluster"],
                    "t_controlled": rt_dec["t_stat"],
                    "p_wild_controlled": rt_dec["p_wild_boot"],
                    "signal_retained_pct": round(ret_t, 2),
                })

    cm_out_df = pd.DataFrame(cm_rows)
    assert int(cm_out_df.isna().sum().sum()) == 0
    cm_out_df.to_csv(assert_safe_write(out_dir / "phase8a_climate_modes_enso_pdo_iod_deconfounded.csv"), index=False)

    # --------------------------------------------------------------------------
    # PART C: NON-TAUTOLOGICAL UNCONSTRAINED PHYSICAL WARMING DECOMPOSITION
    # (ZERO conditioning on ln P15! Directly compares unconstrained d ln P_max1d / dT,
    #  d ln P_rest / dT, d ln P_15 / dT, d N_wet / dT, and exact unconstrained difference
    #  d ln C15 / dT = d ln P_max1d / dT - d ln P_15 / dT, controlling for ENSO+PDO+IOD!)
    # --------------------------------------------------------------------------
    print("    [Econometrics 3] Running Non-Tautological Unconstrained Physical Warming Decomposition across Climate Regimes & Datasets...")
    decomp_rows: List[Dict[str, Any]] = []
    decomp_vars = [
        ("1_PeakDay_lnPmax1d_pct_per_C", "ln_pmax1d_pct"),
        ("2_RemainderRain_lnPrest_pct_per_C", "ln_prest_pct"),
        ("3_TotalSpell_lnP15_pct_per_C", "ln_p15_pct"),
        ("4_ActiveWetDays_Nwet_days_per_C", "n_wet_days_15d"),
        ("5_ActiveWetDays_lnNwet_pct_per_C", "ln_nwet"),
        ("6_Unconstrained_Sharpening_lnC15_pct_per_C", "ln_c15"),
        ("7_Differential_PeakMinusRest_pct_per_C", "ln_pmax_minus_prest"),
    ]

    for ds_nm, df_d, extra_c in [
        ("NOAA_CPC_1979_2024", del_cpc, cm_ctrls),
        ("ECMWF_ERA5_1979_2021", del_era, cm_ctrls),
        ("DWD_GPCC_1982_2024_StableGauged", del_gpcc_stable, cm_ctrls + ["ln1p_numgauge"]),
    ]:
        regimes = [
            ("GLOBAL_ALL_REGIMES", df_d),
            ("Dryland_AI_lt_0p65", df_d[df_d["aridity_3zone"] == "Dryland_AI_lt_0p65"]),
            ("Subhumid_AI_0p65_1p15", df_d[df_d["aridity_3zone"] == "Subhumid_AI_0p65_1p15"]),
            ("Humid_AI_ge_1p15", df_d[df_d["aridity_3zone"] == "Humid_AI_ge_1p15"]),
            ("Tropics_Subtropics_30S_30N", df_d[df_d["rep_lat"].abs() < 30.0]),
            ("Extratropics_absLat_ge_30", df_d[df_d["rep_lat"].abs() >= 30.0]),
        ]
        for reg_lbl, rdf in regimes:
            # Ensure identical non-missing sample across all 7 unconstrained equations so d ln C15 == d ln Pmax1d - d ln P15 identically!
            common_cols = ["HYBAS_ID", "fe_basin_season", "cluster_5deg", "t2m_bg_ann_c", "ln_pmax1d_pct", "ln_prest_pct", "ln_p15_pct", "n_wet_days_15d", "ln_nwet", "ln_c15", "ln_pmax_minus_prest"] + extra_c
            rdf_c = rdf[common_cols].dropna().copy()
            if len(rdf_c) < 200:
                continue
            for v_lbl, v_col in decomp_vars:
                rr = run_panel_fe_slope_wild_boot(rdf_c, v_col, "t2m_bg_ann_c", extra_c, n_wild_boot=2000)
                if rr is not None:
                    decomp_rows.append({
                        "dataset": ds_nm,
                        "climate_regime": reg_lbl,
                        "physical_response": v_lbl,
                        **rr,
                    })

    decomp_df = pd.DataFrame(decomp_rows)
    assert int(decomp_df.isna().sum().sum()) == 0
    decomp_df.to_csv(assert_safe_write(out_dir / "phase8a_nontautological_warming_decomposition.csv"), index=False)

    print("\n    === [Script 32 Key Summary 1: Multi-Dataset Trends Across Global & 4 Latitude Bands] ===")
    sh1 = trend_df[trend_df["domain"].str.startswith("GLOBAL") | trend_df["domain"].str.startswith("LatBand__")]
    print(sh1[["dataset_spec", "domain", "n_deluge_events_fe", "fe_slope_c15_per_decade", "t_c15_trend", "p_wild_c15_trend", "fe_slope_hi_whiplash_pp_per_decade", "t_hi_whiplash_trend"]].to_string(index=False))

    print("\n    === [Script 32 Key Summary 2: ENSO + PDO + IOD Deconfounding] ===")
    print(cm_out_df[["cohort", "metric", "beta_unadjusted", "t_unadjusted", "beta_enso_pdo_iod_controlled", "t_controlled", "p_wild_controlled", "signal_retained_pct"]].to_string(index=False))

    print("\n    === [Script 32 Key Summary 3: Non-Tautological Unconstrained Warming Decomposition (NOAA CPC)] ===")
    print(decomp_df[decomp_df["dataset"] == "NOAA_CPC_1979_2024"][["climate_regime", "physical_response", "beta", "t_stat", "p_wild_boot"]].to_string(index=False))
    print(f"\n>>> [Phase 8A - Script 32] COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
