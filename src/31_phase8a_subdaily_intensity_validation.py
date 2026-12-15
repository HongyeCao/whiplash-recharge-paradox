#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 8A — Script 31: Sub-Daily (1h / 3h / 6h vs 24h) Hortonian Infiltration-Excess Validation.

Dual Independent Sub-Daily Validation Architecture:
  1. Tier A (In-Situ 1-Hour WMO/NOAA/DWD/BoM Weather-Station Rain-Gauge Cohort, 2001--2024):
     Spatially pairs >= 500--650 stratified river catchments & monitoring boreholes (within <= 35 km)
     to continuous long-record in-situ hourly rain gauges from the WMO/Meteostat global archive.
  2. Tier B (Wall-to-Wall Global 1-Hour ERA5 Reanalysis Cohort, 2001--2022):
     Streams continuous 1-hour global ERA5 total precipitation across all 950+ host grid cells covering
     ALL 5,199 global river catchments and ALL 1,817 USGS boreholes (>230,000 storm events).

Computes event-level C_1h, C_3h, C_6h, C_24h_rolling, and calendar-day C_{15,1d} on the Universal
Timeline [t-7..t+34], quantifies Pearson r & Spearman rho across climate regimes, and estimates
standardized (per +1 SD) Within-(Station x Season) FE regressions under Quiet & Unfiltered IRF
protocols with 5-deg spatial-cluster SEs and 2,000x Rademacher Wild Cluster Bootstrap P-values.

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : ZERO writes.
  3. ZERO biological or surface-flux-partitioning variables or terms anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import gzip
import io
import json
import os
import socket
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numcodecs
import numpy as np
import pandas as pd
import requests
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


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


def haversine_km_vec(lat1: float, lon1: float, lat2: np.ndarray, lon2: np.ndarray) -> np.ndarray:
    r = 6371.0
    p1 = np.radians(lat1)
    p2 = np.radians(lat2)
    dp = np.radians(lat2 - lat1)
    dl = np.radians(lon2 - lon1)
    a = np.sin(dp * 0.5) ** 2 + np.cos(p1) * np.cos(p2) * (np.sin(dl * 0.5) ** 2)
    return 2.0 * r * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


@njit
def compute_subdaily_concentrations_360h(h_arr: np.ndarray) -> Tuple[float, float, float, float, float, float, int]:
    """
    Given 360 hourly precipitation values (15 days x 24 hours) for [t, t+14]:
    Returns (p15_mm, c_1h, c_3h, c_6h, c_24h_roll, c_24h_cal, n_valid_hours).
    """
    n = len(h_arr)
    clean = np.zeros(n, dtype=np.float64)
    n_val = 0
    tot = 0.0
    for i in range(n):
        v = h_arr[i]
        if np.isfinite(v) and v >= 0.0:
            clean[i] = v
            tot += v
            n_val += 1
    if n_val < 300 or tot < 10.0:
        return tot, np.nan, np.nan, np.nan, np.nan, np.nan, n_val

    cs = np.zeros(n + 1, dtype=np.float64)
    for i in range(n):
        cs[i + 1] = cs[i] + clean[i]

    mx1 = 0.0
    for i in range(n):
        if clean[i] > mx1:
            mx1 = clean[i]

    mx3 = 0.0
    for i in range(n - 2):
        s3 = cs[i + 3] - cs[i]
        if s3 > mx3:
            mx3 = s3

    mx6 = 0.0
    for i in range(n - 5):
        s6 = cs[i + 6] - cs[i]
        if s6 > mx6:
            mx6 = s6

    mx24r = 0.0
    for i in range(n - 23):
        s24 = cs[i + 24] - cs[i]
        if s24 > mx24r:
            mx24r = s24

    mx24c = 0.0
    for d in range(15):
        sc = cs[(d + 1) * 24] - cs[d * 24]
        if sc > mx24c:
            mx24c = sc

    return tot, mx1 / tot, mx3 / tot, mx6 / tot, mx24r / tot, mx24c / tot, n_val


# ==============================================================================
# 1. TIER A: IN-SITU 1-HOUR WMO/METEOSTAT RAIN-GAUGE BENCHMARK (2001--2024)
# ==============================================================================
def build_insitu_hourly_gauge_cohort(
    all_sites: pd.DataFrame,
    raw_dir: Path,
    max_dist_km: float = 35.0,
    target_sites: int = 600,
) -> Tuple[pd.DataFrame, Dict[str, np.ndarray], pd.Timestamp]:
    """
    Matches river gauges & boreholes within <= 35 km of long-record WMO/ASOS/DWD/BoM
    hourly weather stations (bulk.meteostat.net/v2/), stratified across climate zones & continents,
    and builds a dense hourly precipitation matrix (hours since 2001-01-01 00:00 to 2024-12-31 23:00).
    """
    base_dt = pd.Timestamp("2001-01-01 00:00:00")
    end_dt = pd.Timestamp("2024-12-31 23:00:00")
    n_hours = int((end_dt - base_dt).total_seconds() // 3600) + 1  # 210,384 hours

    cache_npz = assert_safe_write(raw_dir / "meteostat_insitu_1h_2001_2024.npz")
    cache_map = assert_safe_write(raw_dir / "meteostat_site_to_wmo_gauge_map.csv")
    if cache_npz.exists() and cache_map.exists():
        print("    [Tier A In-Situ 1h Gauges] Loading cached WMO/ASOS/DWD/BoM hourly rain-gauge archive...")
        map_df = pd.read_csv(cache_map)
        z = np.load(cache_npz, allow_pickle=True)
        g_ids = [str(x) for x in z["wmo_ids"]]
        mat = z["hourly_mm"]  # (n_gauges, n_hours) float32
        hr_dict = {gid: mat[i] for i, gid in enumerate(g_ids)}
        return map_df, hr_dict, base_dt

    print("    [Tier A In-Situ 1h Gauges] Fetching WMO/Meteostat global hourly station inventory...")
    sess = requests.Session()
    rm = sess.get("https://bulk.meteostat.net/v2/stations/lite.json.gz", timeout=30)
    sts = json.loads(gzip.decompress(rm.content).decode("utf-8"))

    wmo_rows = []
    for x in sts:
        hr_inv = x.get("inventory", {}).get("hourly", {})
        s0, s1 = hr_inv.get("start"), hr_inv.get("end")
        loc = x.get("location", {})
        if s0 and s1 and s0 <= "2004-01-01" and s1 >= "2022-06-01" and loc.get("latitude") is not None and loc.get("longitude") is not None:
            wmo_rows.append({
                "wmo_id": str(x["id"]),
                "wmo_country": str(x.get("country", "")),
                "wmo_lat": float(loc["latitude"]),
                "wmo_lon": float(loc["longitude"]),
            })
    wmo_df = pd.DataFrame(wmo_rows)
    w_lats = wmo_df["wmo_lat"].values
    w_lons = wmo_df["wmo_lon"].values

    matched = []
    for _, sr in all_sites.iterrows():
        dists = haversine_km_vec(float(sr["lat"]), float(sr["lon"]), w_lats, w_lons)
        bi = int(np.argmin(dists))
        if float(dists[bi]) <= max_dist_km:
            matched.append({
                **sr.to_dict(),
                "wmo_id": str(wmo_df.iloc[bi]["wmo_id"]),
                "wmo_country": str(wmo_df.iloc[bi]["wmo_country"]),
                "dist_to_1h_gauge_km": round(float(dists[bi]), 2),
            })
    m_df = pd.DataFrame(matched)
    # Spatially stratify across (tier, cluster_5deg) so all continents, drylands, tropics & aquifers are well represented
    m_df = m_df.sort_values("dist_to_1h_gauge_km", ascending=True)
    m_df["rk_cl"] = m_df.groupby(["tier_type", "cluster_5deg"])["dist_to_1h_gauge_km"].rank(method="first")
    sel_df = m_df.sort_values(["rk_cl", "dist_to_1h_gauge_km"]).head(target_sites).copy()
    unq_wmo = sorted(sel_df["wmo_id"].unique())
    print(f"      -> Matched {len(sel_df)} hydrological stations (<= {max_dist_km:.0f} km) to {len(unq_wmo)} unique WMO hourly gauges; downloading 1h archives...")

    def _dl_wmo(wid: str) -> Optional[Tuple[str, np.ndarray]]:
        sl = requests.Session()
        url = f"https://bulk.meteostat.net/v2/hourly/{wid}.csv.gz"
        for att in range(3):
            try:
                r = sl.get(url, timeout=35)
                if r.status_code != 200 or len(r.content) < 500:
                    return None
                raw_b = gzip.decompress(r.content)
                dfh = pd.read_csv(
                    io.BytesIO(raw_b),
                    header=None,
                    usecols=[0, 1, 5],
                    names=["date", "hour", "prcp"],
                    dtype={"date": str, "hour": np.int32},
                )
                dfh["prcp"] = pd.to_numeric(dfh["prcp"], errors="coerce")
                dfh = dfh[(dfh["date"] >= "2001-01-01") & (dfh["date"] <= "2024-12-31")].dropna(subset=["prcp"])
                if len(dfh) < 24 * 365 * 6:  # require >= 6 full years of non-null hourly prcp readings!
                    return None
                d_idx = (pd.to_datetime(dfh["date"]) - base_dt).dt.days.values * 24 + dfh["hour"].values
                ok = (d_idx >= 0) & (d_idx < n_hours) & (dfh["prcp"].values >= 0.0) & (dfh["prcp"].values < 350.0)
                arr = np.full(n_hours, np.nan, dtype=np.float32)
                arr[d_idx[ok]] = dfh["prcp"].values[ok].astype(np.float32)
                if float(np.nansum(arr)) < 500.0:
                    return None
                return wid, arr
            except Exception:
                time.sleep(0.5 * (att + 1))
        return None

    hr_dict: Dict[str, np.ndarray] = {}
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(_dl_wmo, w) for w in unq_wmo]
        for f in as_completed(futs):
            res = f.result()
            if res is not None:
                hr_dict[res[0]] = res[1]

    valid_wmos = sorted(hr_dict.keys())
    sel_df = sel_df[sel_df["wmo_id"].isin(valid_wmos)].copy()
    mat_out = np.vstack([hr_dict[w] for w in valid_wmos])
    np.savez_compressed(cache_npz, wmo_ids=np.array(valid_wmos), hourly_mm=mat_out)
    sel_df.to_csv(cache_map, index=False)
    print(f"      -> Cached {len(valid_wmos)} verified in-situ 1h rain gauges paired with {len(sel_df)} hydrological stations!")
    return sel_df, hr_dict, base_dt


# ==============================================================================
# 2. TIER B: WALL-TO-WALL GLOBAL 1-HOUR ERA5 REANALYSIS (2001--2022, ALL 7,016 STATIONS)
# ==============================================================================
def build_era5_global_1h_cell_archive(
    all_sites: pd.DataFrame,
    raw_dir: Path,
) -> Tuple[pd.DataFrame, np.ndarray, pd.Timestamp]:
    """
    Streams WeatherBench2 1-hour global ERA5 total_precipitation (240x121 conservative grid,
    chunks=[48, 240, 121], 2001-01-01 to 2022-12-31) across all unique host grid cells
    covering ALL 5,199 river catchments and ALL 1,817 USGS boreholes, and caches compressed .npz.
    """
    base_dt = pd.Timestamp("2001-01-01 00:00:00")
    end_dt = pd.Timestamp("2022-12-31 23:00:00")
    n_hours = int((end_dt - base_dt).total_seconds() // 3600) + 1  # 192,840 hours

    cache_npz = assert_safe_write(raw_dir / "era5_wb2_1h_hostcells_2001_2022.npz")
    cache_map = assert_safe_write(raw_dir / "era5_wb2_site_to_cell_map.csv")

    base_url = "https://storage.googleapis.com/weatherbench2/datasets/era5/1959-2023_01_10-1h-240x121_equiangular_with_poles_conservative.zarr"
    sess = requests.Session()
    md = sess.get(f"{base_url}/.zmetadata", timeout=30).json()["metadata"]

    lat_za = md["latitude/.zarray"]
    lon_za = md["longitude/.zarray"]
    lats = np.frombuffer(numcodecs.get_codec(lat_za["compressor"]).decode(sess.get(f"{base_url}/latitude/0", timeout=20).content), dtype=lat_za["dtype"])
    lons = np.frombuffer(numcodecs.get_codec(lon_za["compressor"]).decode(sess.get(f"{base_url}/longitude/0", timeout=20).content), dtype=lon_za["dtype"])

    site_df = all_sites.copy()
    lon360 = site_df["lon"].values % 360.0
    site_df["ix_lon"] = [int(np.argmin(np.abs(lons - lo))) for lo in lon360]
    site_df["iy_lat"] = [int(np.argmin(np.abs(lats - la))) for la in site_df["lat"].values]
    site_df["cell_key"] = site_df["ix_lon"].astype(str) + "_" + site_df["iy_lat"].astype(str)

    unq_cells = site_df[["cell_key", "ix_lon", "iy_lat"]].drop_duplicates("cell_key").sort_values("cell_key").reset_index(drop=True)
    unq_cells["cell_col_idx"] = np.arange(len(unq_cells), dtype=np.int32)
    site_df = site_df.merge(unq_cells[["cell_key", "cell_col_idx"]], on="cell_key", how="left")

    if cache_npz.exists() and cache_map.exists():
        print("    [Tier B Global 1h ERA5] Loading cached 2001--2022 1h ERA5 host-cell matrix...")
        z = np.load(cache_npz)
        return pd.read_csv(cache_map), z["hourly_mm"], base_dt

    # Decode time coordinate (hours since 1959-01-01)
    t_za = md["time/.zarray"]
    t_codec = numcodecs.get_codec(t_za["compressor"])
    n_t_chunks = int(np.ceil(t_za["shape"][0] / t_za["chunks"][0]))
    t_parts = []
    for tc in range(n_t_chunks):
        tb = t_codec.decode(sess.get(f"{base_url}/time/{tc}", timeout=20).content)
        t_parts.append(np.frombuffer(tb, dtype=t_za["dtype"]))
    t_hours_since_1959 = np.concatenate(t_parts)[: t_za["shape"][0]]
    h_start = int((base_dt - pd.Timestamp("1959-01-01 00:00:00")).total_seconds() // 3600)
    h_end = int((end_dt - pd.Timestamp("1959-01-01 00:00:00")).total_seconds() // 3600)

    tp_za = md["total_precipitation/.zarray"]
    c_len = int(tp_za["chunks"][0])  # 48
    tp_codec = numcodecs.get_codec(tp_za["compressor"])
    tp_dtype = tp_za["dtype"]
    tp_shape_lon, tp_shape_lat = int(tp_za["chunks"][1]), int(tp_za["chunks"][2])

    c_first = int(np.searchsorted(t_hours_since_1959, h_start) // c_len)
    c_last = int(np.searchsorted(t_hours_since_1959, h_end) // c_len)
    chunk_ids = list(range(c_first, c_last + 1))

    ix_vec = unq_cells["ix_lon"].values
    iy_vec = unq_cells["iy_lat"].values
    n_cells = len(unq_cells)
    print(f"    [Tier B Global 1h ERA5] Streaming {len(chunk_ids):,} 48-hour global Zarr chunks (2001--2022) onto {n_cells} host grid cells (covering {len(site_df):,} stations)...")

    out_mat = np.full((n_hours, n_cells), np.nan, dtype=np.float32)

    def _fetch_chunk(cid: int) -> Tuple[int, np.ndarray]:
        sl = requests.Session()
        url = f"{base_url}/total_precipitation/{cid}.0.0"
        for att in range(4):
            try:
                rc = sl.get(url, timeout=30)
                if rc.status_code == 200:
                    dec = tp_codec.decode(rc.content)
                    arr3 = np.frombuffer(dec, dtype=tp_dtype).reshape((c_len, tp_shape_lon, tp_shape_lat))
                    # Extract only our n_cells columns and convert m -> mm (* 1000.0), clamping >= 0
                    sub_c = np.maximum(0.0, arr3[:, ix_vec, iy_vec] * 1000.0).astype(np.float32)
                    return cid, sub_c
            except Exception:
                time.sleep(0.4 * (att + 1))
        raise RuntimeError(f"Failed to download ERA5 1h chunk {cid}")

    t_dl0 = time.time()
    done_cnt = 0
    with ThreadPoolExecutor(max_workers=28) as ex:
        futs = [ex.submit(_fetch_chunk, cid) for cid in chunk_ids]
        for f in as_completed(futs):
            cid, sub_c = f.result()
            i0 = cid * c_len
            i1 = min(len(t_hours_since_1959), i0 + c_len)
            hrs = t_hours_since_1959[i0:i1] - h_start
            valid_m = (hrs >= 0) & (hrs < n_hours)
            if np.any(valid_m):
                out_mat[hrs[valid_m], :] = sub_c[: (i1 - i0)][valid_m, :]
            done_cnt += 1
            if done_cnt % 1000 == 0:
                print(f"      -> Streamed {done_cnt:,}/{len(chunk_ids):,} 48h chunks ({time.time() - t_dl0:.1f}s)...")

    np.savez_compressed(cache_npz, hourly_mm=out_mat)
    site_df.to_csv(cache_map, index=False)
    print(f"      -> Cached global 1h ERA5 matrix {out_mat.shape} in {time.time() - t_dl0:.1f}s!")
    return site_df, out_mat, base_dt


# ==============================================================================
# 3. ATTACH SUB-DAILY BURST METRICS & ESTIMATE STANDARDIZED FE REGRESSIONS
# ==============================================================================
def attach_subdaily_to_events(
    ev_df: pd.DataFrame,
    mode: str,
    site_map: pd.DataFrame,
    hr_source: Any,
    base_dt: pd.Timestamp,
    max_year: int,
) -> pd.DataFrame:
    sub = ev_df[(ev_df["year"] >= 2001) & (ev_df["year"] <= max_year)].copy()
    if mode == "insitu_wmo":
        m_dict = dict(zip(site_map["station_id"].astype(str), site_map["wmo_id"].astype(str)))
        sub = sub[sub["station_id"].astype(str).isin(m_dict)].copy()
    else:
        m_dict = dict(zip(site_map["station_id"].astype(str), site_map["cell_col_idx"].astype(int)))
        sub = sub[sub["station_id"].astype(str).isin(m_dict)].copy()

    onset_days = (pd.to_datetime(sub["onset_date"]) - base_dt).dt.days.values
    st_ids = sub["station_id"].astype(str).values

    n_ev = len(sub)
    p15_h = np.full(n_ev, np.nan)
    c1h = np.full(n_ev, np.nan)
    c3h = np.full(n_ev, np.nan)
    c6h = np.full(n_ev, np.nan)
    c24r = np.full(n_ev, np.nan)
    c24c = np.full(n_ev, np.nan)

    n_tot_h = hr_source.shape[0] if mode != "insitu_wmo" else len(next(iter(hr_source.values())))

    for i in range(n_ev):
        h0 = int(onset_days[i]) * 24
        h1 = h0 + 360
        if h0 < 0 or h1 > n_tot_h:
            continue
        if mode == "insitu_wmo":
            wid = m_dict[st_ids[i]]
            h_slice = hr_source[wid][h0:h1].astype(np.float64)
        else:
            col_i = m_dict[st_ids[i]]
            h_slice = hr_source[h0:h1, col_i].astype(np.float64)
        tot, v1, v3, v6, v24r, v24c, _ = compute_subdaily_concentrations_360h(h_slice)
        p15_h[i], c1h[i], c3h[i], c6h[i], c24r[i], c24c[i] = tot, v1, v3, v6, v24r, v24c

    sub["p15_subdaily_mm"] = p15_h
    sub["c_1h"] = c1h
    sub["c_3h"] = c3h
    sub["c_6h"] = c6h
    sub["c_24h_roll"] = c24r
    sub["c_24h_cal"] = c24c
    return sub.dropna(subset=["c_1h", "c_3h", "c_6h", "c_24h_roll", "c_1d"]).copy()


def run_standardized_subdaily_fe(
    df_in: pd.DataFrame,
    y_col: str,
    conc_col: str,
    protocol: str,
    n_wild_boot: int = 2000,
) -> Dict[str, Dict[str, Any]]:
    """
    Standardizes conc_col by its sample SD so +1 SD burst-concentration slopes and t-statistics
    are directly comparable across 1h, 3h, 6h, 24h_rolling, and 24h_calendar!
    """
    req = [y_col, conc_col, "p_spell_mm", "p_buf_15_24_mm", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct"]
    if protocol == "Unfiltered" and "p_eval_25_34_mm" in df_in.columns:
        req.append("p_eval_25_34_mm")
    sub = df_in[list(dict.fromkeys(req))].dropna().copy()
    if len(sub) < 250:
        return {}
    cnts = sub.groupby("fe_st_season")[y_col].transform("count")
    sub = sub[cnts >= 2].copy()
    if len(sub) < 250 or sub["cluster_5deg"].nunique() < 5:
        return {}

    sd_c = float(sub[conc_col].std())
    if sd_c < 1e-6:
        return {}
    c_std = (sub[conc_col].values.astype(np.float64)) / sd_c  # per +1 SD of conc_col!

    fp = sub["fwd_pct"].values
    ant = np.where(sub["ant90_pct"].values <= 0.25, "Drought", "NonDrought")
    # Use 3 clean magnitude regimes (<P50, P50-P80, Deluge >=P80) AND 4-tier (>=P92) when sample large
    if len(sub) >= 15000:
        mag = np.where(fp < 0.50, "1_Light_lt_P50", np.where(fp < 0.80, "2_Moderate_P50_P80", np.where(fp < 0.92, "3_Heavy_P80_P92", "4_Extreme_ge_P92")))
    else:
        mag = np.where(fp < 0.50, "1_Light_lt_P50", np.where(fp < 0.80, "2_Moderate_P50_P80", "3_Deluge_ge_P80"))
    sub["cell"] = pd.Series(ant, index=sub.index) + "__" + pd.Series(mag, index=sub.index)
    cells = sorted(sub["cell"].unique())

    ps = (sub["p_spell_mm"].values - sub["p_spell_mm"].mean()) / max(sub["p_spell_mm"].std(), 1e-6)
    lnp = np.log(np.maximum(sub["p_spell_mm"].values, 1.0))
    lnp = (lnp - lnp.mean()) / max(lnp.std(), 1e-6)
    pb = sub["p_buf_15_24_mm"].values / 25.0

    if protocol == "Unfiltered" and "p_eval_25_34_mm" in sub.columns:
        pev = sub["p_eval_25_34_mm"].values / 25.0
        ctrls = [("p1", ps), ("lnp", lnp), ("pb", pb), ("lnpb", np.log1p(np.maximum(sub["p_buf_15_24_mm"].values, 0.0))), ("pev", pev), ("lnpev", np.log1p(np.maximum(sub["p_eval_25_34_mm"].values, 0.0)))]
    else:
        ctrls = [("p1", ps), ("lnp", lnp), ("pb", pb)]

    x_dict: Dict[str, np.ndarray] = {}
    focs: List[Tuple[str, str]] = []
    for cl in cells:
        m = (sub["cell"].values == cl).astype(np.float64)
        fn = f"FOC__{cl}"
        x_dict[fn] = m * c_std
        focs.append((cl, fn))
    for cl in cells[1:]:
        x_dict[f"INT__{cl}"] = (sub["cell"].values == cl).astype(np.float64)
    for cl in cells:
        m = (sub["cell"].values == cl).astype(np.float64)
        for cn, cv in ctrls:
            x_dict[f"CTRL__{cn}__{cl}"] = m * cv

    all_cols = list(x_dict.keys())
    X_raw = np.column_stack([x_dict[k] for k in all_cols])
    y_raw = sub[y_col].values.astype(np.float64)

    fe_codes, fe_unq = pd.factorize(sub["fe_st_season"].values, sort=False)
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

    cl_codes, cl_unq = pd.factorize(sub["cluster_5deg"].values, sort=False)
    n_cl = len(cl_unq)
    S_cl = np.zeros((n_cl, k_all), dtype=np.float64)
    np.add.at(S_cl, cl_codes, X_til * res[:, None])
    cadj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_obs - 1.0) / max(1, n_obs - n_fe - k_all))
    cov_cr1 = cadj * (xtx_i @ (S_cl.T @ S_cl) @ xtx_i)

    W_rad = np.random.default_rng(SEED + 31).choice(np.array([-1.0, 1.0]), size=(n_wild_boot, n_cl))
    foc_indices = [all_cols.index(fn) for _, fn in focs]
    K_f = len(foc_indices)
    A_foc = xtx_i[foc_indices, :] @ S_cl.T
    U_obs = X_til @ xtx_i[:, foc_indices]
    G_mat = np.zeros((n_cl, K_f, k_all), dtype=np.float64)
    for g_ix in range(n_cl):
        mg = cl_codes == g_ix
        G_mat[g_ix] = U_obs[mg].T @ X_til[mg]
    Psi = (W_rad.T[:, None, :]) * (A_foc.T[:, :, None]) - np.einsum("gfk,kb->gfb", G_mat, (xtx_i @ S_cl.T) @ W_rad.T)
    delta_foc = A_foc @ W_rad.T
    t_wild = delta_foc / np.sqrt(np.maximum(cadj * np.sum(Psi ** 2, axis=0), 1e-18))

    out: Dict[str, Dict[str, Any]] = {}
    n_st = int(sub["fe_st_season"].str.split("_S").str[0].nunique())
    for ki, (cl, fn) in enumerate(focs):
        if not cl.startswith("Drought__"):
            continue
        ix = all_cols.index(fn)
        bh = float(beta[ix])
        seh = float(np.sqrt(max(cov_cr1[ix, ix], 1e-18)))
        th = bh / seh
        pt = float(2.0 * stats.t.sf(abs(th), df=max(1, n_cl - 1)))
        pw = float((1 + np.sum(np.abs(t_wild[ki]) >= abs(th))) / (n_wild_boot + 1.0))
        out[cl] = {
            "n_stations_fe": n_st,
            "n_total_fe": int(n_obs),
            "n_clusters_5deg": int(n_cl),
            "n_cell_events": int(np.sum(sub["cell"].values == cl)),
            "conc_sd": round(sd_c, 5),
            "beta_per_1sd": round(bh, 5),
            "beta_per_unit": round(bh / sd_c, 5),
            "se_per_1sd": round(seh, 5),
            "t_stat": round(th, 3),
            "p_cr1_t": pt,
            "p_wild_boot": round(pw, 5),
        }
    return out


def main() -> None:
    t0 = time.time()
    print(">>> [Phase 8A - Script 31] Sub-Daily (1h / 3h / 6h vs 24h) Hortonian Infiltration-Excess Validation...")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase8_overhaul")
    out_dir.mkdir(parents=True, exist_ok=True)
    proc_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "processed")
    raw_sub_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "subdaily_hourly_precip")
    raw_sub_dir.mkdir(parents=True, exist_ok=True)

    # 1. Load Universal Timeline river & borehole panels + coordinates & climate zone attributes
    riv_q = pd.read_parquet(proc_dir / "phase8a_unified_tier1_rivers_quiet.parquet")
    riv_u = pd.read_parquet(proc_dir / "phase8a_unified_tier1_rivers_unfiltered.parquet")
    gw_q = pd.read_parquet(proc_dir / "phase8a_unified_tier2_wells_quiet.parquet")
    gw_u = pd.read_parquet(proc_dir / "phase8a_unified_tier2_wells_unfiltered.parquet")

    car_meta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638" / "caravan_4638_meta_clean.csv")
    car_meta["station_id"] = car_meta["gauge_id"].astype(str)
    car_meta["ai_ratio"] = pd.to_numeric(car_meta["ai_oudin"], errors="coerce").fillna(0.85)

    aus_meta = pd.read_csv(proc_dir / "phase6_camelsaus_561_meta_clean.csv")
    aus_meta["station_id"] = aus_meta["station_id"].astype(str)
    aus_ai_col = "ari_ix_sav" if "ari_ix_sav" in aus_meta.columns else ("ai_use" if "ai_use" in aus_meta.columns else None)
    if aus_ai_col == "ari_ix_sav":
        aus_meta["ai_ratio"] = pd.to_numeric(aus_meta["ari_ix_sav"], errors="coerce").fillna(80.0) / 100.0
    elif aus_ai_col == "ai_use":
        aus_meta["ai_ratio"] = pd.to_numeric(aus_meta["ai_use"], errors="coerce").fillna(0.80)
    else:
        aus_meta["ai_ratio"] = 0.70

    gw_meta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_meta_clean.csv")
    gw_meta["station_id"] = gw_meta["well_id"].astype(str)
    gw_meta["ai_ratio"] = pd.to_numeric(gw_meta["ai_oudin"], errors="coerce").fillna(0.80)

    all_sites = pd.concat([
        pd.DataFrame({
            "station_id": car_meta["station_id"],
            "tier_type": "River",
            "lat": car_meta["gauge_lat"].astype(float),
            "lon": car_meta["gauge_lon"].astype(float),
            "cluster_5deg": [f"lat{int(np.floor(la/5)*5)}_lon{int(np.floor(lo/5)*5)}" for la, lo in zip(car_meta["gauge_lat"], car_meta["gauge_lon"])],
            "ai_ratio": car_meta["ai_ratio"].astype(float),
        }),
        pd.DataFrame({
            "station_id": aus_meta["station_id"],
            "tier_type": "River",
            "lat": aus_meta["gauge_lat"].astype(float),
            "lon": aus_meta["gauge_lon"].astype(float),
            "cluster_5deg": aus_meta["cluster_5deg"].astype(str),
            "ai_ratio": aus_meta["ai_ratio"].astype(float),
        }),
        pd.DataFrame({
            "station_id": gw_meta["station_id"],
            "tier_type": "Borehole",
            "lat": gw_meta["lat"].astype(float),
            "lon": gw_meta["lon"].astype(float),
            "cluster_5deg": gw_meta["cluster_5deg"].astype(str),
            "ai_ratio": gw_meta["ai_ratio"].astype(float),
        }),
    ], ignore_index=True).drop_duplicates("station_id")

    all_sites["climate_regime"] = np.where(
        all_sites["ai_ratio"] < 0.65,
        "Dryland_Arid_SemiArid",
        np.where(np.abs(all_sites["lat"]) < 28.0, "Tropical_Subtropical", np.where(all_sites["ai_ratio"] < 1.15, "Subhumid_Temperate", "Humid_MidHighLat")),
    )
    clim_map = dict(zip(all_sites["station_id"], all_sites["climate_regime"]))

    # 2. Build Tier A (In-Situ 1h WMO/Meteostat Rain Gauges, 2001--2024) & Tier B (Global 1h ERA5, 2001--2022)
    wmo_map, wmo_hr_dict, wmo_base = build_insitu_hourly_gauge_cohort(all_sites, raw_sub_dir, max_dist_km=35.0, target_sites=600)
    era_map, era_hr_mat, era_base = build_era5_global_1h_cell_archive(all_sites, raw_sub_dir)

    print("    [Matching Events] Computing 1h, 3h, 6h, 24h_rolling & 24h_calendar burst concentrations on Universal Timeline events...")
    riv_u_wmo = attach_subdaily_to_events(riv_u, "insitu_wmo", wmo_map, wmo_hr_dict, wmo_base, 2024)
    gw_u_wmo = attach_subdaily_to_events(gw_u, "insitu_wmo", wmo_map, wmo_hr_dict, wmo_base, 2024)

    riv_q_era = attach_subdaily_to_events(riv_q, "era5_1h", era_map, era_hr_mat, era_base, 2022)
    riv_u_era = attach_subdaily_to_events(riv_u, "era5_1h", era_map, era_hr_mat, era_base, 2022)
    gw_q_era = attach_subdaily_to_events(gw_q, "era5_1h", era_map, era_hr_mat, era_base, 2022)
    gw_u_era = attach_subdaily_to_events(gw_u, "era5_1h", era_map, era_hr_mat, era_base, 2022)

    print(f"      -> Tier A In-Situ 1h WMO Gauge Matched Events: Rivers={len(riv_u_wmo):,} ({riv_u_wmo['station_id'].nunique()} basins), Boreholes={len(gw_u_wmo):,} ({gw_u_wmo['station_id'].nunique()} wells)")
    print(f"      -> Tier B Global 1h ERA5 Matched Events      : Rivers Unfiltered={len(riv_u_era):,} ({riv_u_era['station_id'].nunique():,} basins), Boreholes Unfiltered={len(gw_u_era):,} ({gw_u_era['station_id'].nunique():,} wells)")

    # 3. Cross-Scale Correlations (1h, 3h, 6h, 24h_rolling vs 24h calendar C_{15,1d}) globally & by climate zone
    corr_rows: List[Dict[str, Any]] = []
    for src_lbl, df_src, ref_24_col in [
        ("InSitu_1h_WMO_Gauges_Rivers_and_Wells", pd.concat([riv_u_wmo[["station_id", "ant90_pct", "fwd_pct", "c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal", "c_1d"]], gw_u_wmo[["station_id", "ant90_pct", "fwd_pct", "c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal", "c_1d"]]], ignore_index=True), "c_24h_cal"),
        ("InSitu_1h_WMO_vs_CatchmentDaily_C15", pd.concat([riv_u_wmo[["station_id", "ant90_pct", "fwd_pct", "c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal", "c_1d"]], gw_u_wmo[["station_id", "ant90_pct", "fwd_pct", "c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal", "c_1d"]]], ignore_index=True), "c_1d"),
        ("Global_1h_ERA5_SameGrid_24h", pd.concat([riv_u_era[["station_id", "ant90_pct", "fwd_pct", "c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal", "c_1d"]], gw_u_era[["station_id", "ant90_pct", "fwd_pct", "c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal", "c_1d"]]], ignore_index=True), "c_24h_cal"),
        ("Global_1h_ERA5_vs_Observed_Gauge_C15", pd.concat([riv_u_era[["station_id", "ant90_pct", "fwd_pct", "c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal", "c_1d"]], gw_u_era[["station_id", "ant90_pct", "fwd_pct", "c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal", "c_1d"]]], ignore_index=True), "c_1d"),
    ]:
        df_src = df_src.copy()
        df_src["climate_regime"] = df_src["station_id"].map(clim_map).fillna("Subhumid_Temperate")
        subsets = [
            ("All_Active_Spells", df_src),
            ("PostDrought_Deluges_ant90_le_P25_fwd_ge_P80", df_src[(df_src["ant90_pct"] <= 0.25) & (df_src["fwd_pct"] >= 0.80)]),
        ]
        for cz in sorted(df_src["climate_regime"].unique()):
            subsets.append((f"Deluge__{cz}", df_src[(df_src["ant90_pct"] <= 0.25) & (df_src["fwd_pct"] >= 0.80) & (df_src["climate_regime"] == cz)]))
        for sub_lbl, sdf in subsets:
            if len(sdf) < 50:
                continue
            for sub_col in ("c_1h", "c_3h", "c_6h", "c_24h_roll"):
                r_p = float(np.corrcoef(sdf[sub_col].values, sdf[ref_24_col].values)[0, 1])
                r_s = float(stats.spearmanr(sdf[sub_col].values, sdf[ref_24_col].values).statistic)
                corr_rows.append({
                    "source_comparison": src_lbl,
                    "sample_regime": sub_lbl,
                    "subdaily_metric": sub_col,
                    "reference_24h_metric": ref_24_col,
                    "n_events": int(len(sdf)),
                    "n_stations": int(sdf["station_id"].nunique()),
                    "subdaily_mean": round(float(sdf[sub_col].mean()), 4),
                    "ref24h_mean": round(float(sdf[ref_24_col].mean()), 4),
                    "pearson_r": round(r_p, 4),
                    "spearman_rho": round(r_s, 4),
                })
    corr_df = pd.DataFrame(corr_rows)
    assert int(corr_df.isna().sum().sum()) == 0
    corr_df.to_csv(assert_safe_write(out_dir / "phase8a_subdaily_1h_3h_6h_correlations.csv"), index=False)

    # 4. Standardized (+1 SD) Within-(Station x Season) FE Regressions across 1h, 3h, 6h, 24h_rolling, and 24h_calendar!
    print("    [Econometrics] Running standardized (+1 SD) 1h / 3h / 6h / 24h Within-(Station x Season) FE regressions + 2,000x Wild Bootstrap...")
    fe_rows: List[Dict[str, Any]] = []
    fe_suites = [
        ("InSitu_1h_WMO_Gauges_Rivers", "Unfiltered", riv_u_wmo, "y_qpeak_eff"),
        ("InSitu_1h_WMO_Gauges_Rivers", "Unfiltered", riv_u_wmo, "y_qlow_25_34_eff"),
        ("InSitu_1h_WMO_Gauges_Rivers", "Unfiltered", riv_u_wmo, "y_qb_lh_25_34_eff"),
        ("InSitu_1h_WMO_Gauges_Boreholes", "Unfiltered", gw_u_wmo, "y_dh_25_34_eff"),
        ("Global_1h_ERA5_Rivers_5199", "Quiet", riv_q_era, "y_qpeak_eff"),
        ("Global_1h_ERA5_Rivers_5199", "Quiet", riv_q_era, "y_qlow_25_34_eff"),
        ("Global_1h_ERA5_Rivers_5199", "Unfiltered", riv_u_era, "y_qlow_25_34_eff"),
        ("Global_1h_ERA5_Rivers_5199", "Quiet", riv_q_era, "y_qb_lh_25_34_eff"),
        ("Global_1h_ERA5_Rivers_5199", "Unfiltered", riv_u_era, "y_qb_lh_25_34_eff"),
        ("Global_1h_ERA5_Boreholes_1817", "Quiet", gw_q_era, "y_dh_25_34_eff"),
        ("Global_1h_ERA5_Boreholes_1817", "Unfiltered", gw_u_era, "y_dh_25_34_eff"),
    ]
    for coh_l, pr_l, df_s, ym in fe_suites:
        for cc in ("c_1h", "c_3h", "c_6h", "c_24h_roll", "c_24h_cal", "c_1d"):
            res = run_standardized_subdaily_fe(df_s, ym, cc, pr_l, n_wild_boot=2000)
            for cell_k, rv in res.items():
                fe_rows.append({
                    "cohort": coh_l,
                    "protocol": pr_l,
                    "y_metric": ym,
                    "burst_timescale": cc,
                    "drought_magnitude_cell": cell_k,
                    **rv,
                })
    fe_df = pd.DataFrame(fe_rows)
    assert int(fe_df.isna().sum().sum()) == 0
    fe_df.to_csv(assert_safe_write(out_dir / "phase8a_subdaily_1h_3h_6h_fe_regressions.csv"), index=False)

    print("\n    === [Script 31 Key Summary: Sub-Daily (1h, 3h, 6h) vs 24h Correlations] ===")
    print(corr_df[corr_df["sample_regime"] == "PostDrought_Deluges_ant90_le_P25_fwd_ge_P80"].to_string(index=False))
    print("\n    === [Script 31 Key Summary: Standardized (+1 SD) Stage-III FE Slopes Across 1h, 3h, 6h, 24h] ===")
    del_fe = fe_df[fe_df["drought_magnitude_cell"].isin(["Drought__3_Deluge_ge_P80", "Drought__4_Extreme_ge_P92"])]
    print(del_fe[["cohort", "protocol", "y_metric", "burst_timescale", "drought_magnitude_cell", "n_cell_events", "beta_per_1sd", "t_stat", "p_wild_boot"]].to_string(index=False))
    print(f"\n>>> [Phase 8A - Script 31] COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
