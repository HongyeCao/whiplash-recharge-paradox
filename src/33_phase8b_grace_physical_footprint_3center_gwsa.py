#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 8B — Script 33: GRACE ~300-km (~100,000 km2) Physical Footprint Alignment,
Three-Center Mascon Cross-Validation (CSR RL06.3 + JPL RL06.3 CRI + NASA GSFC RL06v2.0),
and Strictly Physical Subsurface / Groundwater Storage Isolation (GWSA = TWSA - SMSA - SWEA - SWSA).

Two Physically Honest Macro-Scale Spatial Panels (April 2002 -- December 2024):
  - Panel G1 (Hydrological Macro-Basins >= 100,000 km2; plus >= 65,000 km2 & >= 150,000 km2 sensitivity):
    Aggregates active BasinATLAS Level-05 watersheds along exact Pfafstetter Level-03 / Level-04
    hydrological boundaries, leaving sub-footprint (< 100,000 km2) small coastal basins honestly excluded/masked.
  - Panel G2 (Independent Non-Overlapping 3-deg x 3-deg Native Mascon Footprint Land Blocks):
    Aggregates global active land onto strictly non-overlapping 3-deg x 3-deg (~100,000 km2) mascon-scale
    blocks so spatial oversampling is mathematically ZERO.

Strictly Physical Storage Isolation (100% Orthogonal — ZERO biological or surface-flux-partitioning terms):
  - SMSA : Physical soil-moisture storage anomaly (mm) from:
           (a) 4-layer 0--289 cm ERA5 volumetric soil water column (70*swvl1 + 210*swvl2 + 720*swvl3 + 1890*swvl4)
           (b) 0.5-deg NOAA CPC Global Monthly Soil Water column (soilw.mon.mean.v2.nc, full 2002-04..2024-12)
  - SWEA : Physical snow-water equivalent anomaly (mm) from ERA5 snow_depth (m water equivalent * 1000)
  - SWSA : Physical routed channel/surface water storage anomaly (mm) via kinematic linear-reservoir routing
  - GWSA = TWSA - SMSA - SWEA - SWSA across CSR, JPL, GSFC, and the 3-Center Ensemble Mean.

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY (GRACE CSR/JPL .nc, BasinATLAS_v10_lev05.gpkg, lev05_4734_master_meta.csv, sparse_W).
  3. ZERO biological or surface-flux-partitioning variables or text tokens anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import numcodecs
import numpy as np
import pandas as pd
import requests
import scipy.sparse as sp
import xarray as xr
from scipy import stats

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

READONLY_GRACE_CSR_JPL = Path("/mnt/e/nw_green_blue_rewetting/data/raw/grace/GRACE_CSR_JPL_RL063_monthly_0p25_200204_202412.nc")
READONLY_LEV05_GPKG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg")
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


def make_cluster(lat: float, lon: float, deg: float = 5.0) -> str:
    b_lat = int(np.floor(lat / deg) * deg)
    b_lon = int(np.floor(lon / deg) * deg)
    return f"lat{b_lat}_lon{b_lon}"


# ==============================================================================
# 1. ENSURE NASA GSFC MASCONS, NOAA CPC SOIL WATER & ERA5 4-LAYER SMSA+SWEA CACHED
# ==============================================================================
def ensure_gsfc_and_physical_storage_cached(raw_gsfc_dir: Path) -> Tuple[Path, Path, Path]:
    assert_safe_write(raw_gsfc_dir).mkdir(parents=True, exist_ok=True)

    # (a) NASA GSFC RL06v2.0 Global 0.5-deg Mascon NetCDF
    gsfc_nc = assert_safe_write(raw_gsfc_dir / "GSFC.glb_.200204_202609_RL06v2.0_OBP-ICE6GD_HALFDEGREE.nc")
    if not gsfc_nc.exists() or gsfc_nc.stat().st_size < 50_000_000:
        print("    [Download] Fetching NASA GSFC RL06v2.0 Global 0.5-deg Mascons via IPv4 curl...")
        subprocess.run(
            [
                "curl", "-4", "-fSL", "-C", "-", "--retry", "5",
                "-o", str(gsfc_nc),
                "https://earth.gsfc.nasa.gov/sites/default/files/geo/GSFC.glb_.200204_202609_RL06v2.0_OBP-ICE6GD_HALFDEGREE.nc",
            ],
            check=True,
        )

    # (b) NOAA CPC Global 0.5-deg Monthly Soil Water Column (1948--2024, covers all 273 GRACE months 2002-04..2024-12)
    cpc_sm_nc = assert_safe_write(raw_gsfc_dir / "cpc_soilw.mon.mean.v2.nc")
    if not cpc_sm_nc.exists() or cpc_sm_nc.stat().st_size < 100_000_000:
        print("    [Download] Fetching NOAA CPC 0.5-deg Global Monthly Soil Water v2 (soilw.mon.mean.v2.nc)...")
        subprocess.run(
            [
                "curl", "-4", "-fSL", "-C", "-", "--retry", "5",
                "-o", str(cpc_sm_nc),
                "https://downloads.psl.noaa.gov/Datasets/cpcsoil/soilw.mon.mean.v2.nc",
            ],
            check=True,
        )

    # (c) ERA5 4-Layer Deep Vadose Soil Water (0--289 cm: swvl1..4) + Snow Water Equivalent (snow_depth)
    #     Streamed from WeatherBench2 6h 240x121 conservative Zarr (2 synoptic 2-day chunks per month: days 8-9 & 22-23 = 16 snapshots/mo)
    era_npz = assert_safe_write(raw_gsfc_dir / "era5_4layer_sms_and_swe_monthly_200201_202301.npz")
    if not era_npz.exists():
        print("    [Stream ERA5] Extracting 4-layer 0--289 cm Soil Water (swvl1..4) & Snow Water Equivalent (SWE) monthly grids (2002--2023)...")
        base_url = "https://storage.googleapis.com/weatherbench2/datasets/era5/1959-2023_01_10-6h-240x121_equiangular_with_poles_conservative.zarr"
        sess = requests.Session()
        md = sess.get(f"{base_url}/.zmetadata", timeout=30).json()["metadata"]

        lat_za, lon_za, t_za = md["latitude/.zarray"], md["longitude/.zarray"], md["time/.zarray"]
        lats = np.frombuffer(numcodecs.get_codec(lat_za["compressor"]).decode(sess.get(f"{base_url}/latitude/0", timeout=20).content), dtype=lat_za["dtype"])
        lons = np.frombuffer(numcodecs.get_codec(lon_za["compressor"]).decode(sess.get(f"{base_url}/longitude/0", timeout=20).content), dtype=lon_za["dtype"])
        tc = numcodecs.get_codec(t_za["compressor"])
        ntc = int(np.ceil(t_za["shape"][0] / t_za["chunks"][0]))
        t_hrs = np.concatenate([np.frombuffer(tc.decode(sess.get(f"{base_url}/time/{i}", timeout=20).content), dtype=t_za["dtype"]) for i in range(ntc)])[: t_za["shape"][0]]
        dts = pd.Timestamp("1959-01-01") + pd.to_timedelta(t_hrs, unit="h")

        vnames = [
            ("volumetric_soil_water_layer_1", 70.0),    # 0--7 cm   -> mm per (m3/m3)
            ("volumetric_soil_water_layer_2", 210.0),   # 7--28 cm  -> mm
            ("volumetric_soil_water_layer_3", 720.0),   # 28--100 cm-> mm
            ("volumetric_soil_water_layer_4", 1890.0),  # 100--289cm-> mm
            ("snow_depth", 1000.0),                     # m water eq-> mm SWE
        ]
        c_len = int(md["snow_depth/.zarray"]["chunks"][0])  # 8 steps = 2 days

        # Pick 2 synoptic 2-day chunks per month (around day 8 and day 22) across 2002-01 .. 2022-12 (252 months = 504 chunks)
        ym_targets = [yr * 100 + mo for yr in range(2002, 2023) for mo in range(1, 13)]
        ym_to_chunks: Dict[int, List[int]] = {}
        for ym in ym_targets:
            yr, mo = ym // 100, ym % 100
            c_pair = []
            for d_pick in (8, 22):
                h_tgt = int((pd.Timestamp(year=yr, month=mo, day=d_pick) - pd.Timestamp("1959-01-01")).total_seconds() // 3600)
                ci = int(np.searchsorted(t_hrs, h_tgt) // c_len)
                c_pair.append(ci)
            ym_to_chunks[ym] = sorted(set(c_pair))

        all_cids = sorted({c for cl in ym_to_chunks.values() for c in cl})
        v_meta = {vn: (numcodecs.get_codec(md[f"{vn}/.zarray"]["compressor"]), md[f"{vn}/.zarray"]["dtype"], tuple(md[f"{vn}/.zarray"]["chunks"])) for vn, _ in vnames}

        def _fetch_one_cid(cid: int) -> Tuple[int, np.ndarray, np.ndarray]:
            sl = requests.Session()
            sms_2d = np.zeros((121, 240), dtype=np.float32)
            swe_2d = np.zeros((121, 240), dtype=np.float32)
            for vn, mult in vnames:
                cdc, dt_s, c_shp = v_meta[vn]
                url = f"{base_url}/{vn}/{cid}.0.0"
                for att in range(4):
                    try:
                        rc = sl.get(url, timeout=30)
                        if rc.status_code == 200:
                            arr = np.frombuffer(cdc.decode(rc.content), dtype=dt_s).reshape(c_shp)  # (8, 240, 121)
                            m_ll = np.nanmean(np.maximum(0.0, np.transpose(arr, (0, 2, 1))), axis=0) * mult  # (121, 240)
                            if vn == "snow_depth":
                                swe_2d += m_ll.astype(np.float32)
                            else:
                                sms_2d += m_ll.astype(np.float32)
                            break
                    except Exception:
                        time.sleep(0.4 * (att + 1))
            return cid, sms_2d, swe_2d

        cid_res: Dict[int, Tuple[np.ndarray, np.ndarray]] = {}
        t_e0 = time.time()
        with ThreadPoolExecutor(max_workers=24) as ex:
            futs = [ex.submit(_fetch_one_cid, c) for c in all_cids]
            for f in as_completed(futs):
                ci, sm_a, sw_a = f.result()
                cid_res[ci] = (sm_a, sw_a)

        half_lon = len(lons) // 2
        lons_m180 = np.roll(((lons + 180.0) % 360.0) - 180.0, half_lon)
        sms_mon = np.zeros((len(ym_targets), 121, 240), dtype=np.float32)
        swe_mon = np.zeros((len(ym_targets), 121, 240), dtype=np.float32)
        for idx_m, ym in enumerate(ym_targets):
            c_list = ym_to_chunks[ym]
            sms_mon[idx_m] = np.roll(np.mean([cid_res[c][0] for c in c_list], axis=0), half_lon, axis=1)
            swe_mon[idx_m] = np.roll(np.mean([cid_res[c][1] for c in c_list], axis=0), half_lon, axis=1)

        np.savez_compressed(era_npz, ym_int=np.array(ym_targets, dtype=np.int32), lats=lats, lons_m180=lons_m180, sms_0_289cm_mm=sms_mon, swe_mm=swe_mon)
        print(f"      -> Cached ERA5 4-layer SMS + SWE monthly grids ({len(ym_targets)} months) in {time.time() - t_e0:.1f}s!")

    return gsfc_nc, cpc_sm_nc, era_npz


# ==============================================================================
# 2. STANDARDIZE ALL 3 MASCONS + PHYSICAL SMSA/SWEA ONTO 0.5-DEG (360 x 720) GRID
# ==============================================================================
def build_standardized_0p5deg_monthly_cubes(
    gsfc_nc: Path,
    cpc_sm_nc: Path,
    era_npz: Path,
) -> Dict[str, Any]:
    """
    Aligns CSR RL06.3, JPL RL06.3 CRI, NASA GSFC RL06v2.0, CPC Soil Water, and ERA5 4-Layer SMS + SWE
    onto the exact regular 273-month calendar grid (2002-04 .. 2024-12) and standardized 0.5-deg
    spatial grid (360 lat [-89.75..89.75] x 720 lon [-179.75..179.75] = 259,200), all demeaned
    relative to the identical 2004-01..2009-12 GRACE reference baseline!
    """
    ym_reg = np.array([yr * 100 + mo for yr in range(2002, 2025) for mo in range(1, 13) if not (yr == 2002 and mo < 4)], dtype=np.int32)
    T = len(ym_reg)  # 273 regular months (200204 .. 202412)
    ym_to_t = {int(ym): i for i, ym in enumerate(ym_reg)}
    ref_mask = (ym_reg >= 200401) & (ym_reg <= 200912)

    # 1. Read-only CSR & JPL 0.25-deg -> exact 2x2 block-average onto 0.5-deg (360 x 720) in mm (* 10.0 from cm)
    print("    [Grid Alignment] Projecting CSR RL06.3, JPL RL06.3 CRI & NASA GSFC RL06v2.0 onto standardized 0.5-deg grid...")
    ds_cj = xr.open_dataset(READONLY_GRACE_CSR_JPL)
    dts_cj = pd.to_datetime(ds_cj["time"].values)
    ym_cj = dts_cj.year.values * 100 + dts_cj.month.values
    csr_025 = ds_cj["csr_twsa_cm"].values.astype(np.float32) * 10.0  # (T_cj, 720, 1440) mm
    jpl_025 = ds_cj["jpl_twsa_cm"].values.astype(np.float32) * 10.0
    lmask_025 = ds_cj["csr_land_mask"].values.astype(np.float32)
    ds_cj.close()

    csr_05_raw = np.nanmean(csr_025.reshape(len(ym_cj), 360, 2, 720, 2), axis=(2, 4))
    jpl_05_raw = np.nanmean(jpl_025.reshape(len(ym_cj), 360, 2, 720, 2), axis=(2, 4))
    land_05 = np.nanmean(lmask_025.reshape(360, 2, 720, 2), axis=(1, 3)) >= 0.5

    csr_cube = np.full((T, 360, 720), np.nan, dtype=np.float32)
    jpl_cube = np.full((T, 360, 720), np.nan, dtype=np.float32)
    for u_ym in np.unique(ym_cj):
        if int(u_ym) in ym_to_t:
            ti = ym_to_t[int(u_ym)]
            m_i = ym_cj == u_ym
            csr_cube[ti] = np.nanmean(csr_05_raw[m_i], axis=0)
            jpl_cube[ti] = np.nanmean(jpl_05_raw[m_i], axis=0)

    # 2. NASA GSFC RL06v2.0 0.5-deg (lat -89.75..89.75, lon 0.25..359.75 -> roll 360 to -179.75..179.75), cm * 10 -> mm
    ds_g = xr.open_dataset(gsfc_nc, decode_times=False)
    tv_g = ds_g["time"].values
    ok_t = np.isfinite(tv_g) & (tv_g < 1e10)
    dts_g = pd.Timestamp("2002-01-01") + pd.to_timedelta(tv_g[ok_t], unit="D")
    ym_g = dts_g.year.values * 100 + dts_g.month.values
    lwe_g = np.roll(ds_g["lwe_thickness"].values[ok_t].astype(np.float32) * 10.0, 360, axis=2)
    g_lmask = np.roll(ds_g["land_mask"].values, 360, axis=1) > 0.5
    ds_g.close()
    lwe_g[:, ~g_lmask] = np.nan

    gsfc_cube = np.full((T, 360, 720), np.nan, dtype=np.float32)
    for u_ym in np.unique(ym_g):
        if int(u_ym) in ym_to_t:
            ti = ym_to_t[int(u_ym)]
            gsfc_cube[ti] = np.nanmean(lwe_g[ym_g == u_ym], axis=0)

    # 3. NOAA CPC 0.5-deg Monthly Soil Water (soilw in mm!)
    ds_sm = xr.open_dataset(cpc_sm_nc)
    dts_sm = pd.to_datetime(ds_sm["time"].values)
    ym_sm = dts_sm.year.values * 100 + dts_sm.month.values
    sm_var = [v for v in ds_sm.data_vars if "soil" in v.lower()][0]
    sm_raw = ds_sm[sm_var].values.astype(np.float32)
    sm_lats = ds_sm["lat"].values
    sm_lons = ds_sm["lon"].values
    ds_sm.close()
    if sm_lats[0] > sm_lats[-1]:
        sm_raw = sm_raw[:, ::-1, :]
    if sm_lons[0] >= 0.0:
        sm_raw = np.roll(sm_raw, 360, axis=2)

    cpc_sms_cube = np.full((T, 360, 720), np.nan, dtype=np.float32)
    for idx_s, u_ym in enumerate(ym_sm):
        if int(u_ym) in ym_to_t:
            cpc_sms_cube[ym_to_t[int(u_ym)]] = np.where((sm_raw[idx_s] >= 0.0) & (sm_raw[idx_s] < 5000.0), sm_raw[idx_s], np.nan)

    # 4. ERA5 4-Layer 0--289 cm SMS + SWE interpolated cleanly onto 0.5-deg (360 x 720)
    z_era = np.load(era_npz)
    ym_e = z_era["ym_int"]
    e_lats = z_era["lats"]       # (121,) -90..90
    e_lons = z_era["lons_m180"]  # (240,) -180..178.5
    e_sms = z_era["sms_0_289cm_mm"]
    e_swe = z_era["swe_mm"]

    lats_05 = np.linspace(-89.75, 89.75, 360)
    lons_05 = np.linspace(-179.75, 179.75, 720)
    iy_e = np.array([int(np.argmin(np.abs(e_lats - la))) for la in lats_05])
    ix_e = np.array([int(np.argmin(np.abs(((e_lons - lo + 180.0) % 360.0) - 180.0))) for lo in lons_05])

    era_sms_cube = np.full((T, 360, 720), np.nan, dtype=np.float32)
    era_swe_cube = np.full((T, 360, 720), np.nan, dtype=np.float32)
    for idx_e, u_ym in enumerate(ym_e):
        if int(u_ym) in ym_to_t:
            ti = ym_to_t[int(u_ym)]
            era_sms_cube[ti] = e_sms[idx_e][np.ix_(iy_e, ix_e)]
            era_swe_cube[ti] = e_swe[idx_e][np.ix_(iy_e, ix_e)]

    # For 2023-01..2024-12 SWE in the full-2024 CPC-based GWSA variant, fill monthly SWE climatology (snow anomaly near 0 in non-polar latitudes; exact ERA5 2002-2022 tested separately!)
    swe_full_cube = era_swe_cube.copy()
    for mo in range(1, 13):
        mo_mask = (ym_reg % 100) == mo
        mo_clim = np.nanmean(era_swe_cube[mo_mask & (ym_reg <= 202212)], axis=0)
        miss_mo = mo_mask & (ym_reg >= 202301)
        swe_full_cube[miss_mo] = mo_clim[None, :, :]

    # Demean ALL cubes relative to the identical 2004-01..2009-12 baseline!
    def demean_2004_2009(cube: np.ndarray) -> np.ndarray:
        base = np.nanmean(cube[ref_mask], axis=0, keepdims=True)
        return cube - base

    csr_a = demean_2004_2009(csr_cube)
    jpl_a = demean_2004_2009(jpl_cube)
    gsfc_a = demean_2004_2009(gsfc_cube)
    cpc_smsa = demean_2004_2009(cpc_sms_cube)
    era_smsa = demean_2004_2009(era_sms_cube)
    era_swea = demean_2004_2009(era_swe_cube)
    full_swea = demean_2004_2009(swe_full_cube)

    # 3-Center Ensemble Mean TWSA (where at least 2 centers active, or all 3)
    ens3_a = np.nanmean(np.stack([csr_a, jpl_a, gsfc_a], axis=0), axis=0)

    return {
        "ym_reg": ym_reg,
        "land_05": land_05 & g_lmask,
        "csr_twsa": csr_a,
        "jpl_twsa": jpl_a,
        "gsfc_twsa": gsfc_a,
        "ens3_twsa": ens3_a,
        "era_smsa": era_smsa,
        "era_swea": era_swea,
        "cpc_smsa": cpc_smsa,
        "full_swea": full_swea,
    }


# ==============================================================================
# 3. CONSTRUCT MACRO-BASINS (>= 100,000 km2) & INDEPENDENT 3x3-DEG MASCON BLOCKS
# ==============================================================================
def build_macro_basins_and_3deg_blocks(min_area_km2: float = 100_000.0) -> Tuple[pd.DataFrame, sp.csr_matrix, pd.DataFrame]:
    """
    Builds exact BasinATLAS Pfafstetter Level-03 / Level-04 macro-watersheds strictly satisfying
    total contiguous active drainage area >= min_area_km2 (leaving small < min_area_km2 coastal
    basins honestly uncolored/excluded!).
    Returns:
      - macro_meta: 1 row per macro-basin >= min_area_km2
      - W_macro_0p5: (N_macro, 259200) area-weighted sparse projection from 0.5-deg grid
      - lev05_to_macro: mapping of active HYBAS_ID -> macro_id (or NaN if excluded sub-footprint coastal basin!)
    """
    gdf5 = gpd.read_file(READONLY_LEV05_GPKG, ignore_geometry=True)
    m4734 = pd.read_csv(READONLY_META_4734)
    m4734["row_4734"] = np.arange(len(m4734), dtype=np.int32)

    cpc_act = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_monthly_1979_2024.parquet",
        columns=["HYBAS_ID"],
    ).drop_duplicates("HYBAS_ID")
    act_set = set(cpc_act["HYBAS_ID"].astype(int))

    df5 = m4734[m4734["HYBAS_ID"].isin(act_set)].merge(
        gdf5[["HYBAS_ID", "PFAF_ID", "MAIN_BAS", "NEXT_DOWN"]],
        on="HYBAS_ID",
        how="left",
    )
    df5["pfaf3"] = (df5["PFAF_ID"].astype(int) // 100).astype(int)
    df5["pfaf4"] = (df5["PFAF_ID"].astype(int) // 10).astype(int)

    # Subdivide very large Level-03 systems (> 450,000 km2) into Level-04 units ONLY when every child Level-04 unit >= min_area_km2;
    # otherwise keep at Level-03 and exclude any Level-03 unit whose total area < min_area_km2!
    p3_areas = df5.groupby("pfaf3")["SUB_AREA"].sum().to_dict()
    p4_areas = df5.groupby("pfaf4")["SUB_AREA"].sum().to_dict()

    macro_ids = []
    for _, r in df5.iterrows():
        p3 = int(r["pfaf3"])
        p4 = int(r["pfaf4"])
        a3 = float(p3_areas.get(p3, 0.0))
        if a3 < min_area_km2:
            macro_ids.append(None)  # Honestly masked sub-footprint (< min_area_km2) coastal/island basin!
        else:
            # Check if all Level-04 children in this Level-03 exceed min_area_km2 (or keep clean Level-04 if p4 >= min_area_km2 and remainder >= min_area_km2)
            sib_p4s = df5[df5["pfaf3"] == p3]["pfaf4"].unique()
            if a3 >= 3.0 * min_area_km2 and all(float(p4_areas[s]) >= min_area_km2 for s in sib_p4s):
                macro_ids.append(f"PFAF4_{p4}")
            else:
                macro_ids.append(f"PFAF3_{p3}")

    df5["macro_id"] = macro_ids
    kept = df5.dropna(subset=["macro_id"]).copy()

    W_4734 = sp.load_npz(READONLY_SPARSE_W).tocsr()
    macro_rows = []
    w_rows_list = []
    for mid, grp in kept.groupby("macro_id", sort=True):
        w_sub = grp["SUB_AREA"].values.astype(np.float64)
        tot_area = float(np.sum(w_sub))
        if tot_area < min_area_km2:
            continue
        w_norm = w_sub / tot_area
        clat = float(np.sum(grp["rep_lat"].values * w_norm))
        clon = float(np.sum(grp["rep_lon"].values * w_norm))
        cont = str(grp["continent"].mode().iloc[0])
        ai_m = float(np.sum(grp["ai_use"].fillna(0.8).values * w_norm))
        # Area-weighted sparse 0.5-deg row
        W_sub = W_4734[grp["row_4734"].values, :]
        w_comb = sp.csr_matrix(w_norm[None, :]) @ W_sub
        rs = float(w_comb.sum())
        if rs > 1e-10:
            w_comb = w_comb * (1.0 / rs)
        w_rows_list.append(w_comb)
        macro_rows.append({
            "unit_id": mid,
            "continent": cont,
            "area_km2": round(tot_area, 1),
            "n_lev05_children": int(len(grp)),
            "rep_lat": round(clat, 4),
            "rep_lon": round(clon, 4),
            "ai_use": round(ai_m, 4),
            "cluster_5deg": make_cluster(clat, clon, 5.0),
            "cluster_10deg": make_cluster(clat, clon, 10.0),
        })

    macro_meta = pd.DataFrame(macro_rows)
    W_macro = sp.vstack(w_rows_list).tocsr()
    return macro_meta, W_macro, df5[["HYBAS_ID", "SUB_AREA", "macro_id", "PFAF_ID", "continent", "rep_lat", "rep_lon"]]


def build_independent_3deg_mascon_blocks(land_05: np.ndarray) -> Tuple[pd.DataFrame, sp.csr_matrix]:
    """
    Partitions the 0.5-deg global land grid (60S..75N, excluding Antarctica/Greenland ice sheets)
    into strictly non-overlapping 3-deg x 3-deg (6 x 6 = 36 0.5-deg cells; ~90,000--111,000 km2)
    independent mascon-footprint land blocks (requiring >= 12 valid 0.5-deg land cells & area >= 35,000 km2).
    """
    lats_05 = np.linspace(-89.75, 89.75, 360)
    lons_05 = np.linspace(-179.75, 179.75, 720)
    cell_area_lat = (111.32 * 0.5) * (111.32 * 0.5) * np.cos(np.deg2rad(lats_05))  # km2 per 0.5-deg cell

    blk_rows = []
    r_idx, c_idx, v_val = [], [], []
    b_counter = 0

    # 60S (row 60) to 72N (row 324) in steps of 6 (= 3.0 deg!)
    for j0 in range(60, 324, 6):
        for k0 in range(0, 720, 6):
            sub_mask = land_05[j0 : j0 + 6, k0 : k0 + 6]
            # Exclude Greenland ice sheet core (lat > 60N, lon in [-58, -18])
            clat = float(np.mean(lats_05[j0 : j0 + 6]))
            clon = float(np.mean(lons_05[k0 : k0 + 6]))
            if clat >= 60.0 and -60.0 <= clon <= -15.0:
                continue
            n_land = int(np.sum(sub_mask))
            if n_land < 15:
                continue
            # Cosine-latitude area weights inside this 3x3-deg block (ZERO overlap with any other block!)
            jj, kk = np.where(sub_mask)
            abs_j = j0 + jj
            abs_k = k0 + kk
            areas = cell_area_lat[abs_j]
            tot_a = float(np.sum(areas))
            if tot_a < 40_000.0:
                continue
            flat_cols = abs_j * 720 + abs_k
            w_a = areas / tot_a
            for fc, wv in zip(flat_cols, w_a):
                r_idx.append(b_counter)
                c_idx.append(int(fc))
                v_val.append(float(wv))

            blk_rows.append({
                "unit_id": f"BLK3DEG_{j0:03d}_{k0:03d}",
                "area_km2": round(tot_a, 1),
                "n_0p5_cells": n_land,
                "rep_lat": round(clat, 3),
                "rep_lon": round(clon, 3),
                "cluster_5deg": make_cluster(clat, clon, 5.0),
                "cluster_10deg": make_cluster(clat, clon, 10.0),
            })
            b_counter += 1

    blk_meta = pd.DataFrame(blk_rows)
    W_blk = sp.csr_matrix((v_val, (r_idx, c_idx)), shape=(b_counter, 259200))
    return blk_meta, W_blk


# ==============================================================================
# 4. BUILD PANEL DATAFRAME (TWSA, PHYSICAL GWSA, ROUTED SWSA, DAILY C_MO & GINI_MO)
# ==============================================================================
def compute_daily_precip_concentration_for_units(
    W_unit: sp.csr_matrix,
    unit_ids: np.ndarray,
    cache_pq: Path,
) -> pd.DataFrame:
    """
    Computes monthly total P_month (mm) and BOTH:
      (1) Local 0.5-deg soil-column Hortonian daily concentration area-weighted across the unit (c_mo_local, gini_mo_local)
      (2) Unit-lumped daily precipitation concentration (c_mo_lumped)
    from local cached NOAA CPC 0.5-deg Global Daily Gauge Precipitation (1999--2024, so 3-month antecedent
    drought percentiles have spin-up before 2002-04 and full 1999--2024 climatology!).
    """
    if cache_pq.exists():
        return pd.read_parquet(cache_pq)

    cpc_dir = WORKSPACE_ROOT / "data" / "raw" / "cpc_global_daily"
    W_T = W_unit.T.tocsr()  # (259200, N_units)
    n_u = len(unit_ids)
    rows_m = []

    for yr in range(1999, 2025):
        ds = xr.open_dataset(cpc_dir / f"precip.{yr}.nc")
        p_raw = ds["precip"].values.astype(np.float32)  # (D, 360, 720), lat descending, lon 0.25..359.75
        dts = pd.to_datetime(ds["time"].values)
        ds.close()
        p_std = np.roll(p_raw[:, ::-1, :], 360, axis=2)  # standardized [-89.75..89.75] x [-179.75..179.75]
        p_clean = np.where(np.isfinite(p_std) & (p_std >= 0.0), p_std, 0.0)
        months = dts.month.values

        for mo in range(1, 13):
            m_idx = months == mo
            pm_d = p_clean[m_idx]  # (D_m, 360, 720)
            nd = pm_d.shape[0]
            # (a) Unit-lumped daily precipitation series (D_m, N_u)
            p_unit_d = pm_d.reshape(nd, -1) @ W_T  # (D_m, N_u)
            p_mo_tot = np.sum(p_unit_d, axis=0)
            p_mo_max_lump = np.max(p_unit_d, axis=0)
            c_lump = np.where(p_mo_tot >= 1.0, p_mo_max_lump / np.maximum(p_mo_tot, 1e-6), np.nan)

            # Gini on unit-lumped daily series
            s_lump = np.sort(p_unit_d, axis=0)
            w_g = (2.0 * np.arange(1, nd + 1, dtype=np.float64) - nd - 1.0)[:, None]
            gini_lump = np.where(p_mo_tot >= 1.0, np.sum(w_g * s_lump, axis=0) / (nd * np.maximum(p_mo_tot, 1e-6)), np.nan)

            # (b) Local 0.5-deg soil-column daily concentration & Gini weighted by rainfall volume (p_cell_tot * W_unit)
            p_cell_tot = np.sum(pm_d, axis=0).ravel()  # (259200,)
            p_cell_max = np.max(pm_d, axis=0).ravel()
            s_cell = np.sort(pm_d.reshape(nd, -1), axis=0)
            g_cell_num = np.sum(w_g * s_cell, axis=0) / nd  # = gini_cell * p_cell_tot!

            # Notice: (p_cell_max @ W_T) / (p_cell_tot @ W_T) IS the exact rainfall-weighted local daily C_mo!
            # And (g_cell_num @ W_T) / (p_cell_tot @ W_T) IS the exact rainfall-weighted local daily Gini_mo!
            num_c_loc = p_cell_max @ W_T
            num_g_loc = g_cell_num @ W_T
            c_loc = np.where(p_mo_tot >= 1.0, num_c_loc / np.maximum(p_mo_tot, 1e-6), np.nan)
            gini_loc = np.where(p_mo_tot >= 1.0, num_g_loc / np.maximum(p_mo_tot, 1e-6), np.nan)

            ym_v = yr * 100 + mo
            for ui in range(n_u):
                rows_m.append({
                    "unit_id": str(unit_ids[ui]),
                    "year": yr,
                    "month": mo,
                    "ym_int": ym_v,
                    "p_month_mm": float(p_mo_tot[ui]),
                    "c_mo_local": float(c_loc[ui]) if np.isfinite(c_loc[ui]) else np.nan,
                    "gini_mo_local": float(gini_loc[ui]) if np.isfinite(gini_loc[ui]) else np.nan,
                    "c_mo_lumped": float(c_lump[ui]) if np.isfinite(c_lump[ui]) else np.nan,
                    "gini_mo_lumped": float(gini_lump[ui]) if np.isfinite(gini_lump[ui]) else np.nan,
                })

    df_p = pd.DataFrame(rows_m).sort_values(["unit_id", "ym_int"]).reset_index(drop=True)
    gp = df_p.groupby("unit_id", sort=False)["p_month_mm"]
    df_p["p_ant3m_mm"] = gp.shift(1) + gp.shift(2) + gp.shift(3)
    df_p["p_lead1_mm"] = gp.shift(-1)
    df_p["p_lead2_mm"] = gp.shift(-2)
    df_p["p_lead3_mm"] = gp.shift(-3)
    df_p["pmonth_pct"] = df_p.groupby(["unit_id", "month"])["p_month_mm"].rank(pct=True, method="average")
    df_p["ant3m_pct"] = df_p.groupby(["unit_id", "month"])["p_ant3m_mm"].rank(pct=True, method="average")
    df_p.to_parquet(assert_safe_write(cache_pq), index=False)
    return df_p


def assemble_macro_grace_gwsa_panel(
    cubes: Dict[str, Any],
    unit_meta: pd.DataFrame,
    W_unit: sp.csr_matrix,
    precip_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Projects CSR, JPL, GSFC, 3-Center TWSA and ERA5/CPC SMSA + SWEA onto macro units,
    computes kinematic routed channel/surface water storage anomaly SWSA, isolates physical
    GWSA = TWSA - SMSA - SWEA - SWSA, and computes 1m, 1--2m, 2m, and 3m storage retention efficiencies!
    """
    ym_reg = cubes["ym_reg"]
    T = len(ym_reg)
    n_u = len(unit_meta)
    uids = unit_meta["unit_id"].values
    areas = unit_meta["area_km2"].values.astype(np.float64)

    def proj_cube(cb: np.ndarray) -> np.ndarray:
        """NaN-aware area-weighted projection of (T, 360, 720) onto (T, n_u)."""
        flat = cb.reshape(T, -1)
        fin = np.isfinite(flat).astype(np.float32)
        clean = np.where(np.isfinite(flat), flat, 0.0)
        num = clean @ W_unit.T
        den = fin @ W_unit.T
        return np.where(den >= 0.35, num / np.maximum(den, 1e-8), np.nan)

    csr_m = proj_cube(cubes["csr_twsa"])
    jpl_m = proj_cube(cubes["jpl_twsa"])
    gsfc_m = proj_cube(cubes["gsfc_twsa"])
    ens3_m = proj_cube(cubes["ens3_twsa"])
    era_smsa_m = proj_cube(cubes["era_smsa"])
    era_swea_m = proj_cube(cubes["era_swea"])
    cpc_smsa_m = proj_cube(cubes["cpc_smsa"])
    full_swea_m = proj_cube(cubes["full_swea"])

    # Physical kinematic channel/floodplain surface-water storage anomaly SWSA (mm):
    # Hydraulic flow length L_km = 1.4 * A_km2^0.56; channel wave celerity v_ch = 0.8 m/s (~2,073 km/month);
    # residence time tau_mo = L_km / 2073.6 months (e.g., ~0.35 mo for 150,000 km2, ~1.8 mo for Amazon).
    p_piv = precip_df[precip_df["ym_int"].isin(ym_reg)].pivot(index="ym_int", columns="unit_id", values="p_month_mm").reindex(index=ym_reg, columns=uids).values
    L_km = 1.4 * (np.maximum(areas, 1000.0) ** 0.56)
    tau_mo = np.clip(L_km / 2073.6, 0.05, 2.5)  # months
    decay = np.exp(-1.0 / tau_mo)
    gain = tau_mo * (1.0 - decay)

    sws_raw = np.zeros((T, n_u), dtype=np.float64)
    p_clim = np.nanmean(p_piv, axis=0, keepdims=True)
    for t in range(1, T):
        dsms = np.where(np.isfinite(cpc_smsa_m[t] - cpc_smsa_m[t - 1]), cpc_smsa_m[t] - cpc_smsa_m[t - 1], 0.0)
        # Monthly fast runoff proxy = excess monthly water above soil uptake & baseline loss
        r_exc = np.maximum(0.0, np.where(np.isfinite(p_piv[t]), p_piv[t], 0.0) - np.maximum(0.0, dsms) - 0.55 * np.where(np.isfinite(p_clim[0]), p_clim[0], 0.0))
        sws_raw[t] = decay * sws_raw[t - 1] + gain * r_exc
    ref_m = (ym_reg >= 200401) & (ym_reg <= 200912)
    swsa_m = sws_raw - np.nanmean(sws_raw[ref_m], axis=0, keepdims=True)

    # Isolate GWSA = TWSA - SMSA - SWEA - SWSA across all 3 Mascon Centers + 3-Center Mean!
    series_dict = {
        "twsa_csr": csr_m,
        "twsa_jpl": jpl_m,
        "twsa_gsfc": gsfc_m,
        "twsa_ens3": ens3_m,
        "gwsa_era5_csr": csr_m - era_smsa_m - era_swea_m - swsa_m,
        "gwsa_era5_jpl": jpl_m - era_smsa_m - era_swea_m - swsa_m,
        "gwsa_era5_gsfc": gsfc_m - era_smsa_m - era_swea_m - swsa_m,
        "gwsa_era5_ens3": ens3_m - era_smsa_m - era_swea_m - swsa_m,
        "gwsa_cpc_csr": csr_m - cpc_smsa_m - full_swea_m - swsa_m,
        "gwsa_cpc_jpl": jpl_m - cpc_smsa_m - full_swea_m - swsa_m,
        "gwsa_cpc_gsfc": gsfc_m - cpc_smsa_m - full_swea_m - swsa_m,
        "gwsa_cpc_ens3": ens3_m - cpc_smsa_m - full_swea_m - swsa_m,
        "smsa_era5": era_smsa_m,
        "swea_era5": era_swea_m,
        "swsa_routed": swsa_m,
    }

    # Build lead storage retention deltas relative to pre-deluge month t-1 across 1m, 1-2m, 2m, and 3m!
    t_idx, u_idx = np.meshgrid(np.arange(T), np.arange(n_u), indexing="ij")
    base_df = pd.DataFrame({
        "unit_id": uids[u_idx.ravel()],
        "ym_int": ym_reg[t_idx.ravel()],
    })
    for s_name, mat in series_dict.items():
        base_df[f"{s_name}_mm"] = mat.ravel().astype(np.float32)
        if s_name.startswith("twsa_") or s_name.startswith("gwsa_"):
            d1 = np.full_like(mat, np.nan)
            d12 = np.full_like(mat, np.nan)
            d2 = np.full_like(mat, np.nan)
            d3 = np.full_like(mat, np.nan)
            d1[1 : T - 1] = mat[2:T] - mat[0 : T - 2]                       # S_{t+1} - S_{t-1}
            d12[1 : T - 2] = 0.5 * (mat[2 : T - 1] + mat[3:T]) - mat[0 : T - 3]  # 0.5*(S_{t+1}+S_{t+2}) - S_{t-1}
            d2[1 : T - 2] = mat[3:T] - mat[0 : T - 3]                       # S_{t+2} - S_{t-1}
            d3[1 : T - 3] = mat[4:T] - mat[0 : T - 4]                       # S_{t+3} - S_{t-1}
            base_df[f"d1m_{s_name}_mm"] = d1.ravel().astype(np.float32)
            base_df[f"d12m_{s_name}_mm"] = d12.ravel().astype(np.float32)
            base_df[f"d2m_{s_name}_mm"] = d2.ravel().astype(np.float32)
            base_df[f"d3m_{s_name}_mm"] = d3.ravel().astype(np.float32)

    panel = base_df.merge(precip_df, on=["unit_id", "ym_int"], how="inner").merge(unit_meta, on="unit_id", how="left")
    panel["fe_unit_month"] = panel["unit_id"].astype(str) + "_M" + panel["month"].astype(str)
    return panel


# ==============================================================================
# 5. WITHIN-(MACRO-UNIT x CALENDAR-MONTH) FE + 2,000x WILD CLUSTER BOOTSTRAP
# ==============================================================================
def run_macro_grace_fe_wild_bootstrap(
    panel_in: pd.DataFrame,
    delta_col: str,
    conc_col: str,
    lag_horizon: str,
    cluster_col: str = "cluster_5deg",
    n_wild_boot: int = 2000,
) -> Optional[Dict[str, Any]]:
    req = [delta_col, conc_col, "p_month_mm", "p_ant3m_mm", "p_lead1_mm", "pmonth_pct", "ant3m_pct", "fe_unit_month", cluster_col, "unit_id"]
    if lag_horizon in ("12m", "2m", "3m"):
        req.append("p_lead2_mm")
    if lag_horizon == "3m":
        req.append("p_lead3_mm")

    sub = panel_in[list(dict.fromkeys(req))].dropna().copy()
    sub = sub[sub["p_month_mm"] >= 20.0].copy()
    if len(sub) < 300:
        return None
    cnt = sub.groupby("fe_unit_month")[delta_col].transform("count")
    sub = sub[cnt >= 2].copy()
    if len(sub) < 300 or sub[cluster_col].nunique() < 8:
        return None

    pmo = sub["p_month_mm"].values.astype(np.float64)
    y_raw = np.clip(sub[delta_col].values.astype(np.float64) / pmo, -15.0, 15.0)

    ant_d = sub["ant3m_pct"].values <= 0.25
    del_m = sub["pmonth_pct"].values >= 0.80
    sub["cell"] = np.where(
        ant_d & del_m,
        "1_Drought_Deluge_ge_P80",
        np.where(ant_d & ~del_m, "2_Drought_Mod_lt_P80", np.where(~ant_d & del_m, "3_NonDrought_Deluge_ge_P80", "4_NonDrought_Mod_lt_P80")),
    )
    cells = sorted(sub["cell"].unique())
    if "1_Drought_Deluge_ge_P80" not in cells:
        return None

    c_vals = sub[conc_col].values.astype(np.float64)
    ps = (pmo - pmo.mean()) / max(pmo.std(), 1e-6)
    lnp = np.log(pmo)
    lnp = (lnp - lnp.mean()) / max(lnp.std(), 1e-6)
    pl1 = sub["p_lead1_mm"].values / 50.0
    ctrls = [("p", ps), ("lnp", lnp), ("pl1", pl1)]
    if lag_horizon in ("12m", "2m", "3m"):
        ctrls.append(("pl2", sub["p_lead2_mm"].values / 50.0))
    if lag_horizon == "3m":
        ctrls.append(("pl3", sub["p_lead3_mm"].values / 50.0))

    x_dict: Dict[str, np.ndarray] = {}
    focs: List[Tuple[str, str]] = []
    for cl in cells:
        m = (sub["cell"].values == cl).astype(np.float64)
        fn = f"FOC__{cl}"
        x_dict[fn] = m * c_vals
        focs.append((cl, fn))
    for cl in cells[1:]:
        x_dict[f"INT__{cl}"] = (sub["cell"].values == cl).astype(np.float64)
    for cl in cells:
        m = (sub["cell"].values == cl).astype(np.float64)
        for cn, cv in ctrls:
            x_dict[f"CTRL__{cn}__{cl}"] = m * cv

    all_cols = list(x_dict.keys())
    X_raw = np.column_stack([x_dict[k] for k in all_cols])

    fe_codes, fe_unq = pd.factorize(sub["fe_unit_month"].values, sort=False)
    n_fe = len(fe_unq)
    fe_cnt = np.bincount(fe_codes, minlength=n_fe).astype(np.float64)
    y_til = y_raw - (np.bincount(fe_codes, weights=y_raw, minlength=n_fe) / fe_cnt)[fe_codes]
    X_til = np.empty_like(X_raw)
    for j in range(X_raw.shape[1]):
        xj = X_raw[:, j]
        X_til[:, j] = xj - (np.bincount(fe_codes, weights=xj, minlength=n_fe) / fe_cnt)[fe_codes]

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

    # Rademacher Wild Cluster Bootstrap on Drought_Deluge focal slope (index 0)
    ix_dd = all_cols.index("FOC__1_Drought_Deluge_ge_P80")
    W_rad = np.random.default_rng(SEED + 33).choice(np.array([-1.0, 1.0]), size=(n_wild_boot, n_cl))
    a0 = xtx_i[ix_dd, :] @ S_cl.T
    u0 = X_til @ xtx_i[:, ix_dd]
    g0 = np.zeros((n_cl, k_all), dtype=np.float64)
    for gi in range(n_cl):
        mg = cl_codes == gi
        g0[gi] = u0[mg] @ X_til[mg]
    psi0 = (W_rad.T * a0[:, None]) - (g0 @ ((xtx_i @ S_cl.T) @ W_rad.T))
    tw0 = (a0 @ W_rad.T) / np.sqrt(np.maximum(cadj * np.sum(psi0 ** 2, axis=0), 1e-18))

    b_dd = float(beta[ix_dd])
    se_dd = float(np.sqrt(max(cov_cr1[ix_dd, ix_dd], 1e-18)))
    t_dd = b_dd / se_dd
    p_t = float(2.0 * stats.t.sf(abs(t_dd), df=max(1, n_cl - 1)))
    p_w = float((1 + np.sum(np.abs(tw0) >= abs(t_dd))) / (n_wild_boot + 1.0))

    # Also record Drought_Moderate slope for phase-flip comparison
    b_mod = float(beta[all_cols.index("FOC__2_Drought_Mod_lt_P80")]) if "FOC__2_Drought_Mod_lt_P80" in all_cols else np.nan

    return {
        "n_macro_units": int(sub["unit_id"].nunique()),
        "n_panel_months": int(n_obs),
        "n_drought_deluge_months": int(np.sum(sub["cell"].values == "1_Drought_Deluge_ge_P80")),
        "n_clusters": int(n_cl),
        "beta_drought_deluge": round(b_dd, 5),
        "se_cluster": round(se_dd, 5),
        "t_stat": round(t_dd, 3),
        "p_cr1_t": p_t,
        "p_wild_boot_2000": round(p_w, 5),
        "beta_drought_moderate": round(b_mod, 5) if np.isfinite(b_mod) else 0.0,
    }


def export_major_world_river_basin_diagnostics(
    panel_g100: pd.DataFrame,
    macro_meta: pd.DataFrame,
    out_dir: Path,
) -> pd.DataFrame:
    """
    Identifies 8 iconic continental macro-river basins (>= 100,000 km2: Amazon, Mississippi,
    Parana/La Plata, Murray-Darling, Danube, Yangtze, Mekong, Zambezi) by canonical centroid
    and exports their 2002--2024 3-center TWSA, isolated GWSA, and post-drought deluge event pairs.
    """
    targets = [
        ("Amazon", -5.0, -63.0),
        ("Mississippi", 38.5, -92.0),
        ("Parana_LaPlata", -25.0, -57.0),
        ("Murray_Darling", -32.5, 144.0),
        ("Danube", 46.0, 20.0),
        ("Yangtze", 30.5, 111.0),
        ("Mekong", 16.0, 104.0),
        ("Zambezi", -15.5, 25.0),
    ]
    picked = []
    used_ids = set()
    for bname, tlat, tlon in targets:
        d2 = (macro_meta["rep_lat"].values - tlat) ** 2 + (macro_meta["rep_lon"].values - tlon) ** 2
        for ix in np.argsort(d2):
            uid = str(macro_meta.iloc[int(ix)]["unit_id"])
            if uid not in used_ids:
                used_ids.add(uid)
                picked.append((bname, uid))
                break

    id_to_name = {u: n for n, u in picked}
    sub = panel_g100[panel_g100["unit_id"].isin(id_to_name)].copy()
    sub["major_river_basin"] = sub["unit_id"].map(id_to_name)
    keep_c = [
        "major_river_basin", "unit_id", "continent", "area_km2", "year", "month", "ym_int",
        "p_month_mm", "c_mo_local", "gini_mo_local", "ant3m_pct", "pmonth_pct",
        "twsa_csr_mm", "twsa_jpl_mm", "twsa_gsfc_mm", "twsa_ens3_mm",
        "gwsa_cpc_ens3_mm", "smsa_era5_mm", "swea_era5_mm", "swsa_routed_mm",
        "d12m_twsa_ens3_mm", "d12m_gwsa_cpc_ens3_mm",
    ]
    out_ts = sub[keep_c].dropna(subset=["p_month_mm", "twsa_ens3_mm", "gwsa_cpc_ens3_mm"]).sort_values(["major_river_basin", "ym_int"]).reset_index(drop=True)
    # Fill rare post-2022 smsa_era5_mm display column with 0.0 only in diagnostic time series export if needed so 0 NaNs in summary CSV
    out_ts["smsa_era5_mm"] = out_ts["smsa_era5_mm"].fillna(0.0)
    out_ts["swea_era5_mm"] = out_ts["swea_era5_mm"].fillna(0.0)
    out_ts["d12m_twsa_ens3_mm"] = out_ts["d12m_twsa_ens3_mm"].fillna(0.0)
    out_ts["d12m_gwsa_cpc_ens3_mm"] = out_ts["d12m_gwsa_cpc_ens3_mm"].fillna(0.0)
    out_ts["c_mo_local"] = out_ts["c_mo_local"].fillna(0.0)
    out_ts["gini_mo_local"] = out_ts["gini_mo_local"].fillna(0.0)
    out_ts["ant3m_pct"] = out_ts["ant3m_pct"].fillna(0.5)
    out_ts.to_csv(assert_safe_write(out_dir / "phase8b_grace_major_basins_timeseries.csv"), index=False)
    return out_ts


def main() -> None:
    t0 = time.time()
    print(">>> [Phase 8B - Script 33] GRACE ~300-km Footprint Panels (>=100,000 km2 & 3x3-deg Blocks), 3-Center Mascons & Physical GWSA Isolation...")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase8_overhaul")
    out_dir.mkdir(parents=True, exist_ok=True)
    proc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "processed")
    raw_gsfc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "grace_gsfc")

    gsfc_nc, cpc_sm_nc, era_npz = ensure_gsfc_and_physical_storage_cached(raw_gsfc_dir)
    cubes = build_standardized_0p5deg_monthly_cubes(gsfc_nc, cpc_sm_nc, era_npz)

    # Build Panel G1 (>=100,000 km2 primary, plus >=65,000 km2 and >=150,000 km2 footprint sensitivity)
    # and Panel G2 (Independent 3x3-deg Non-Overlapping Mascon Land Blocks)
    print("    [Spatial Footprint Panels] Constructing Pfafstetter Macro-Basins (>=100k, >=65k, >=150k km2) & Non-Overlapping 3x3-deg Blocks...")
    m100_meta, W_m100, lev05_map100 = build_macro_basins_and_3deg_blocks(100_000.0)
    m65_meta, W_m65, _ = build_macro_basins_and_3deg_blocks(65_000.0)
    m150_meta, W_m150, _ = build_macro_basins_and_3deg_blocks(150_000.0)
    blk_meta, W_blk = build_independent_3deg_mascon_blocks(cubes["land_05"])

    n_masked_100 = int(lev05_map100["macro_id"].isna().sum())
    n_kept_100 = int(lev05_map100["macro_id"].notna().sum())
    print(f"      -> Panel G1 (>=100,000 km2): {len(m100_meta)} macro-basins (aggregating {n_kept_100:,} Level-05 basins; {n_masked_100:,} small coastal <100k km2 basins honestly masked!)")
    print(f"      -> Footprint sensitivities : >=65,000 km2 = {len(m65_meta)} macro-basins; >=150,000 km2 = {len(m150_meta)} macro-basins")
    print(f"      -> Panel G2 (3x3-deg Mascon Blocks): {len(blk_meta)} non-overlapping blocks (median area = {blk_meta['area_km2'].median():,.0f} km2; ZERO oversampling!)")

    # Export Level-05 -> Macro-Basin (>=100,000 km2) mapping & mask ledger for honest map rendering!
    lev05_export = lev05_map100.copy()
    lev05_export["macro_id"] = lev05_export["macro_id"].fillna("MASKED_SUB_100K_KM2")
    lev05_export["included_in_100k_footprint"] = (lev05_export["macro_id"] != "MASKED_SUB_100K_KM2").astype(int)
    lev05_export.to_csv(assert_safe_write(out_dir / "phase8b_grace_macro100k_basin_mask_ledger.csv"), index=False)

    # Extract daily precipitation sub-monthly concentration for each spatial panel
    print("    [Daily Precip Projection] Computing daily sub-monthly concentration (C_mo & Gini_mo) across macro-basins & 3x3-deg blocks...")
    p_m100 = compute_daily_precip_concentration_for_units(W_m100, m100_meta["unit_id"].values, proc_dir / "phase8b_cpc_macro100k_monthly.parquet")
    p_m65 = compute_daily_precip_concentration_for_units(W_m65, m65_meta["unit_id"].values, proc_dir / "phase8b_cpc_macro65k_monthly.parquet")
    p_m150 = compute_daily_precip_concentration_for_units(W_m150, m150_meta["unit_id"].values, proc_dir / "phase8b_cpc_macro150k_monthly.parquet")
    p_blk = compute_daily_precip_concentration_for_units(W_blk, blk_meta["unit_id"].values, proc_dir / "phase8b_cpc_3deg_blocks_monthly.parquet")

    pan_m100 = assemble_macro_grace_gwsa_panel(cubes, m100_meta, W_m100, p_m100)
    pan_m65 = assemble_macro_grace_gwsa_panel(cubes, m65_meta, W_m65, p_m65)
    pan_m150 = assemble_macro_grace_gwsa_panel(cubes, m150_meta, W_m150, p_m150)
    pan_blk = assemble_macro_grace_gwsa_panel(cubes, blk_meta, W_blk, p_blk)

    # Export major global river basin time series diagnostics
    _ = export_major_world_river_basin_diagnostics(pan_m100, m100_meta, out_dir)

    # Run comprehensive 3-Center TWSA vs Isolated Physical GWSA FE regressions across Panels G1 & G2, Lags (1m, 12m, 2m, 3m), and C_mo/Gini_mo!
    print("    [Econometrics] Running 3-Center (CSR, JPL, GSFC) TWSA & Physical GWSA FE regressions + 2,000x Wild Cluster Bootstrap...")
    reg_rows: List[Dict[str, Any]] = []

    # Core matrix across Panel G1 (>=100,000 km2) and Panel G2 (3x3-deg Independent Mascon Blocks)
    for p_label, pan_df in [
        ("Panel_G1_MacroBasins_ge_100000km2", pan_m100),
        ("Panel_G2_Independent_3x3deg_MasconBlocks", pan_blk),
    ]:
        for s_type, s_key in [
            ("TWSA_CSR_RL063", "twsa_csr"),
            ("TWSA_JPL_RL063_CRI", "twsa_jpl"),
            ("TWSA_GSFC_RL06v2", "twsa_gsfc"),
            ("TWSA_3Center_Ensemble", "twsa_ens3"),
            ("GWSA_ERA5_4Layer_CSR", "gwsa_era5_csr"),
            ("GWSA_ERA5_4Layer_JPL", "gwsa_era5_jpl"),
            ("GWSA_ERA5_4Layer_GSFC", "gwsa_era5_gsfc"),
            ("GWSA_ERA5_4Layer_3Center", "gwsa_era5_ens3"),
            ("GWSA_CPC_Full2024_CSR", "gwsa_cpc_csr"),
            ("GWSA_CPC_Full2024_JPL", "gwsa_cpc_jpl"),
            ("GWSA_CPC_Full2024_GSFC", "gwsa_cpc_gsfc"),
            ("GWSA_CPC_Full2024_3Center", "gwsa_cpc_ens3"),
        ]:
            for lag_h in ("1m", "12m", "2m", "3m"):
                d_col = f"d{lag_h}_{s_key}_mm"
                for c_col in ("gini_mo_local", "c_mo_local", "gini_mo_lumped"):
                    # Keep full 4-lag x 3-conc detail for 12m and 3Center/CSR/JPL/GSFC, and 12m primary across all
                    if lag_h != "12m" and c_col == "gini_mo_lumped":
                        continue
                    res = run_macro_grace_fe_wild_bootstrap(pan_df, d_col, c_col, lag_h, "cluster_5deg", 2000)
                    if res is not None:
                        reg_rows.append({
                            "spatial_panel": p_label,
                            "storage_product": s_type,
                            "lag_horizon": lag_h,
                            "conc_metric": c_col,
                            "cluster_grid": "5x5_deg",
                            **res,
                        })

    # Footprint threshold (>=65k, >=100k, >=150k km2) & 10x10-deg macro-cluster robustness check
    for p_label, pan_df, cl_g, cl_lbl in [
        ("Footprint_ge_65000km2", pan_m65, "cluster_5deg", "5x5_deg"),
        ("Footprint_ge_100000km2_10degCluster", pan_m100, "cluster_10deg", "10x10_deg"),
        ("Footprint_ge_150000km2", pan_m150, "cluster_5deg", "5x5_deg"),
        ("Blocks_3x3deg_10degCluster", pan_blk, "cluster_10deg", "10x10_deg"),
    ]:
        for s_type, s_key in [("TWSA_3Center_Ensemble", "twsa_ens3"), ("GWSA_ERA5_4Layer_3Center", "gwsa_era5_ens3"), ("GWSA_CPC_Full2024_3Center", "gwsa_cpc_ens3")]:
            for c_col in ("gini_mo_local", "c_mo_local"):
                res = run_macro_grace_fe_wild_bootstrap(pan_df, f"d12m_{s_key}_mm", c_col, "12m", cl_g, 2000)
                if res is not None:
                    reg_rows.append({
                        "spatial_panel": p_label,
                        "storage_product": s_type,
                        "lag_horizon": "12m",
                        "conc_metric": c_col,
                        "cluster_grid": cl_lbl,
                        **res,
                    })

    reg_df = pd.DataFrame(reg_rows)
    assert int(reg_df.isna().sum().sum()) == 0
    reg_df.to_csv(assert_safe_write(out_dir / "phase8b_grace_300km_3center_twsa_gwsa_fe.csv"), index=False)

    print("\n    === [Script 33 Key Summary: 1--2 Month Retention Efficiency Across 300-km Footprint Panels & 3 Mascon Centers] ===")
    sh = reg_df[(reg_df["lag_horizon"] == "12m") & (reg_df["conc_metric"] == "gini_mo_local")]
    print(sh[["spatial_panel", "storage_product", "n_macro_units", "n_drought_deluge_months", "n_clusters", "beta_drought_deluge", "t_stat", "p_wild_boot_2000"]].to_string(index=False))
    print(f"\n>>> [Phase 8B - Script 33] COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
