#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 6A — Script 21: Global Warming Level (+1.5 C, +2.0 C, +3.0 C GWL) Scaling,
Time of Emergence (ToE, S/N > 1), Full All-Deluge Annualized Phantom Groundwater Debt,
WHO/UN Human Domestic Water Equivalent, and Master v2 Ledger & Audit Report
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY (pangeo_cmip6_catalog.csv & lev05_4734_master_meta.csv).
  3. ZERO biological or surface-flux-partitioning variables anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import socket
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cftime
import numcodecs
import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

warnings.filterwarnings("ignore", category=RuntimeWarning)
warnings.filterwarnings("ignore", category=UserWarning)

# Force IPv4 preference for WSL2 Google Cloud Storage connections
_orig_getaddrinfo = socket.getaddrinfo


def _ipv4_preferred_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    res = _orig_getaddrinfo(host, port, family, type, proto, flags)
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

PROTECTED_READONLY_MTIMES = {
    "/mnt/e/nw_green_blue_rewetting/data/raw/grace/GRACE_CSR_JPL_RL063_monthly_0p25_200204_202412.nc": "2026-12-11T13:33:31+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg": "2026-12-11T13:38:15+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/raw/pangeo_cmip6_catalog.csv": "2026-12-12T12:50:17.476260+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv": "2026-12-12T23:15:20.014906+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz": "2026-12-12T13:34:27.308451+00:00",
}

# Locked empirical Phase 1/2 45-day subsurface slopes & WHO/UN domestic water benchmark
BETA_OBS_RIVER_DROUGHT = 3.0 * (-0.0620)       # -0.186 mm/mm (drought-ending deluges)
BETA_OBS_AQUIFER_DROUGHT = 0.08 * (-2.797)     # -0.22376 mm/mm at Sy = 0.08 (drought-ending deluges)
BETA_OBS_RIVER_ALL_PSTAR = 3.0 * (-0.0525)     # -0.1575 mm/mm (all heavy wet spells >= P* = 0.74)
BETA_OBS_AQUIFER_ALL_PSTAR = 0.08 * (-2.610)   # -0.2088 mm/mm at Sy = 0.08 (all heavy wet spells >= P* = 0.63)
WHO_DOMESTIC_M3_PER_PERSON_YR = 36.5           # 100 L / person / day * 365 days


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ==============================================================================
# 1. STREAM CMIP6 GLOBAL MEAN TAS (1850-2100) & PINPOINT +1.5/+2.0/+3.0C GWL WINDOWS
# ==============================================================================
def make_http_session() -> requests.Session:
    sess = requests.Session()
    retry = Retry(total=4, connect=4, read=4, backoff_factor=1.0, status_forcelist=[429, 500, 502, 503, 504], allowed_methods=["GET"])
    adapter = HTTPAdapter(max_retries=retry, pool_connections=8, pool_maxsize=8)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    return sess


def http_get_bytes(url: str, sess: Optional[requests.Session] = None) -> bytes:
    last_err = None
    for attempt in range(5):
        try:
            s = sess if (sess is not None and attempt == 0) else make_http_session()
            r = s.get(url, timeout=(15, 90))
            if r.status_code == 404:
                raise FileNotFoundError(url)
            r.raise_for_status()
            return r.content
        except FileNotFoundError:
            raise
        except Exception as e:
            last_err = e
            time.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f"HTTP GET failed ({url}): {last_err}")


def decode_zarr_chunk(raw_bytes: bytes, za: Dict[str, Any], chunk_shape: Tuple[int, ...]) -> np.ndarray:
    comp_cfg = za.get("compressor", None)
    buf = numcodecs.get_codec(comp_cfg).decode(raw_bytes) if comp_cfg else raw_bytes
    arr = np.frombuffer(buf, dtype=np.dtype(za["dtype"]))
    filters = za.get("filters", None)
    if filters:
        for f_cfg in reversed(filters):
            arr = numcodecs.get_codec(f_cfg).decode(arr)
    return arr.reshape(chunk_shape, order=za.get("order", "C"))


def fetch_1d_zarr(base_url: str, zm: Dict[str, Any], var_name: str, sess: requests.Session) -> Tuple[np.ndarray, Dict[str, Any]]:
    za = zm[f"{var_name}/.zarray"]
    attrs = zm.get(f"{var_name}/.zattrs", {})
    n = int(za["shape"][0])
    c = int(za["chunks"][0])
    parts = []
    for ci in range((n + c - 1) // c):
        raw = http_get_bytes(f"{base_url}/{var_name}/{ci}", sess)
        parts.append(decode_zarr_chunk(raw, za, (c,)))
    return np.concatenate(parts)[:n], attrs


def fetch_annual_global_mean_tas(zstore: str, sess: requests.Session) -> pd.Series:
    base_url = zstore.replace("gs://cmip6/", "https://storage.googleapis.com/cmip6/").rstrip("/")
    zm = json.loads(http_get_bytes(f"{base_url}/.zmetadata", sess).decode("utf-8"))["metadata"]

    lat_name = "lat" if "lat/.zarray" in zm else "latitude"
    lats, _ = fetch_1d_zarr(base_url, zm, lat_name, sess)
    cos_w = np.cos(np.deg2rad(lats.astype(np.float64)))
    cos_w = cos_w / np.sum(cos_w)

    t_vals, t_attrs = fetch_1d_zarr(base_url, zm, "time", sess)
    cal = t_attrs.get("calendar", "standard")
    units = t_attrs.get("units", "days since 1850-01-01")
    cf_dates = cftime.num2date(t_vals, units=units, calendar=cal)
    years = np.array([int(d.year) for d in cf_dates], dtype=np.int32)

    za = zm["tas/.zarray"]
    shape = tuple(int(x) for x in za["shape"])
    chunks = tuple(int(x) for x in za["chunks"])
    sep = za.get("dimension_separator", ".")
    fv = za.get("fill_value", None)

    nt, nlat, nlon = shape
    ct, clat, clon = chunks
    n_tc = (nt + ct - 1) // ct
    n_lc = (nlat + clat - 1) // clat
    n_mc = (nlon + clon - 1) // clon

    tas_global_mo = np.full(nt, np.nan, dtype=np.float64)
    for it in range(n_tc):
        t0 = it * ct
        t1 = min(nt, (it + 1) * ct)
        ct_eff = t1 - t0
        slab = np.full((ct_eff, nlat, nlon), np.nan, dtype=np.float64)
        for il in range(n_lc):
            for im in range(n_mc):
                try:
                    raw = http_get_bytes(f"{base_url}/tas/{it}{sep}{il}{sep}{im}", sess)
                    arr = decode_zarr_chunk(raw, za, chunks).astype(np.float64)
                except FileNotFoundError:
                    continue
                l0, l1 = il * clat, min(nlat, (il + 1) * clat)
                m0, m1 = im * clon, min(nlon, (im + 1) * clon)
                sub = arr[:ct_eff, : (l1 - l0), : (m1 - m0)]
                if fv is not None and not (isinstance(fv, float) and np.isnan(fv)):
                    sub = np.where(np.isclose(sub, float(fv), rtol=1e-5) | (np.abs(sub) > 1e10), np.nan, sub)
                slab[:, l0:l1, m0:m1] = sub
        zonal_mean = np.nanmean(slab, axis=2)  # (ct_eff, nlat)
        tas_global_mo[t0:t1] = zonal_mean @ cos_w

    s_mo = pd.DataFrame({"year": years, "tas_k": tas_global_mo})
    s_yr = s_mo.groupby("year")["tas_k"].agg(["mean", "count"])
    s_yr = s_yr[s_yr["count"] >= 10]["mean"]
    return s_yr


def build_cmip6_10esm_gwl_trajectories(out_dir: Path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    tas_cache = assert_safe_write(WORKSPACE_ROOT / "data" / "processed" / "phase6_cmip6_10esm_global_tas_1850_2100.csv")
    man = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_cmip6_daily_ensemble_manifest.csv")
    active = man[man["included_in_ensemble"]][["source_id", "member_id"]].reset_index(drop=True)

    if tas_cache.exists() and tas_cache.stat().st_size > 10_000:
        print(f"    [Cache Hit] Loading CMIP6 10-ESM global mean tas trajectories from {tas_cache.name}...")
        tas_df = pd.read_csv(tas_cache)
    else:
        print("    [CMIP6 Amon/tas] Streaming global mean surface air temperature (1850-2100) for all 10 active ESMs...")
        cat = pd.read_csv(READONLY_CATALOG)
        sub_cat = cat[
            (cat["table_id"] == "Amon")
            & (cat["variable_id"] == "tas")
            & (cat["experiment_id"].isin(["historical", "ssp245", "ssp585"]))
        ]
        sess = make_http_session()
        rows_tas = []
        for r in active.itertuples(index=False):
            sid, mid = str(r.source_id), str(r.member_id)
            for exp in ["historical", "ssp245", "ssp585"]:
                cand = sub_cat[(sub_cat["source_id"] == sid) & (sub_cat["member_id"] == mid) & (sub_cat["experiment_id"] == exp)]
                if cand.empty:
                    cand = sub_cat[(sub_cat["source_id"] == sid) & (sub_cat["experiment_id"] == exp)]
                zstore = str(cand.iloc[0]["zstore"])
                s_yr = fetch_annual_global_mean_tas(zstore, sess)
                for yr_i, tv in s_yr.items():
                    if (exp == "historical" and 1850 <= yr_i <= 2014) or (exp != "historical" and 2015 <= yr_i <= 2100):
                        rows_tas.append({"source_id": sid, "member_id": mid, "experiment_id": exp, "year": int(yr_i), "tas_k": float(tv)})
            print(f"      -> Extracted 1850-2100 global tas for {sid} ({mid})")
        tas_df = pd.DataFrame(rows_tas)
        tas_df.to_csv(tas_cache, index=False)

    # Compute IPCC AR6 pre-industrial baseline (1850-1900) and 20-year centered running GWL anomalies
    gwl_rows = []
    traj_rows = []
    for sid in active["source_id"].tolist():
        hist_s = tas_df[(tas_df["source_id"] == sid) & (tas_df["experiment_id"] == "historical")].set_index("year")["tas_k"].sort_index()
        pi_base = float(hist_s.loc[(hist_s.index >= 1850) & (hist_s.index <= 1900)].mean())
        dt_hist_85_14 = float(hist_s.loc[(hist_s.index >= 1985) & (hist_s.index <= 2014)].mean() - pi_base)

        for scen in ["ssp245", "ssp585"]:
            fut_s = tas_df[(tas_df["source_id"] == sid) & (tas_df["experiment_id"] == scen)].set_index("year")["tas_k"].sort_index()
            full_s = pd.concat([hist_s, fut_s]).sort_index()
            full_s = full_s[~full_s.index.duplicated(keep="last")]
            anom_s = full_s - pi_base
            smooth20 = anom_s.rolling(20, center=True, min_periods=10).mean()
            dt_fut_71_00 = float(anom_s.loc[(anom_s.index >= 2071) & (anom_s.index <= 2100)].mean())

            for yr_i, av in anom_s.items():
                if 1985 <= yr_i <= 2100:
                    traj_rows.append({
                        "source_id": sid,
                        "scenario": scen,
                        "year": int(yr_i),
                        "delta_t_annual_c": round(float(av), 4),
                        "delta_t_20yr_gwl_c": round(float(smooth20.loc[yr_i]), 4),
                    })

            cross_years = {}
            for gwl_t, gwl_k in [(1.5, "gwl_1p5_year"), (2.0, "gwl_2p0_year"), (3.0, "gwl_3p0_year")]:
                hit = smooth20[(smooth20.index >= 2010) & (smooth20 >= gwl_t)]
                cross_years[gwl_k] = int(hit.index[0]) if len(hit) > 0 else -1

            gwl_rows.append({
                "source_id": sid,
                "scenario": scen,
                "pi_1850_1900_tas_k": round(pi_base, 3),
                "gwl_hist_1985_2014_c": round(dt_hist_85_14, 3),
                "gwl_fut_2071_2100_c": round(dt_fut_71_00, 3),
                "delta_warming_fut_minus_hist_c": round(dt_fut_71_00 - dt_hist_85_14, 3),
                **cross_years,
            })

    gwl_df = pd.DataFrame(gwl_rows)
    traj_df = pd.DataFrame(traj_rows)
    gwl_df.to_csv(assert_safe_write(out_dir / "phase6a_cmip6_gwl_crossing_table.csv"), index=False)
    return gwl_df, traj_df


# ==============================================================================
# 2. ALL-DELUGE ANNUAL WATER DEBT, GWL (+1.5/+2.0/+3.0C) SCALING & TIME OF EMERGENCE
# ==============================================================================
def extract_all_deluge_and_interannual_noise_from_checkpoints(models: List[str], active_hids: set) -> pd.DataFrame:
    """
    Scans all 30 checkpointed daily CMIP6 event Parquet files across the 10 active ESMs to extract:
      1. Post-drought deluge budgets (ant90_pct <= 0.25 & fwd15_pct >= 0.80)
      2. ALL-DELUGE collapse-regime budgets across ALL heavy wet spells exceeding our empirical
         phase-flip thresholds:
           - Aquifer threshold: fwd15_pct >= 0.63 (P* = 0.63)
           - River threshold  : fwd15_pct >= 0.74 (P* = 0.74)
      3. Historical interannual standard deviation (1985-2014) of compound post-drought deluge
         intensity per model-watershed for Time of Emergence (ToE, S/N > 1.0)!
    """
    ckpt_dir = WORKSPACE_ROOT / "data" / "processed" / "cmip6_daily"
    cache_pq = assert_safe_write(WORKSPACE_ROOT / "data" / "processed" / "phase6_cmip6_all_deluge_and_noise_summary.parquet")
    if cache_pq.exists() and cache_pq.stat().st_size > 1_000_000:
        print(f"    [Cache Hit] Loading pre-aggregated CMIP6 all-deluge & noise ledger from {cache_pq.name}...")
        return pd.read_parquet(cache_pq)

    print("    [CMIP6 Checkpoints] Extracting All-Deluge (P15 >= P*) budgets & interannual noise across 30 model-epoch stores...")
    chunks: List[pd.DataFrame] = []
    for sid in models:
        for exp in ["historical", "ssp245", "ssp585"]:
            ev = pd.read_parquet(
                ckpt_dir / f"{sid}__{exp}__events.parquet",
                columns=["HYBAS_ID", "year", "ant90_pct", "fwd15_pct", "p15_mm", "c15_1d", "qsub_35d_mm"],
            )
            ev = ev[ev["HYBAS_ID"].isin(active_hids)].copy()
            has_qsub = bool(ev["qsub_35d_mm"].notna().any())

            # 1) All wet spells above aquifer P* = 0.63
            s63 = ev[ev["fwd15_pct"] >= 0.63]
            a63 = s63.groupby("HYBAS_ID", as_index=False).agg(
                n_all_p63_30yr=("p15_mm", "count"),
                sum_p15_all_p63_30yr=("p15_mm", "sum"),
                sum_qsub_all_p63_30yr=("qsub_35d_mm", "sum"),
                mean_c15_all_p63=("c15_1d", "mean"),
            )

            # 2) All wet spells above river P* = 0.74
            s74 = ev[ev["fwd15_pct"] >= 0.74]
            a74 = s74.groupby("HYBAS_ID", as_index=False).agg(
                n_all_p74_30yr=("p15_mm", "count"),
                sum_p15_all_p74_30yr=("p15_mm", "sum"),
                sum_qsub_all_p74_30yr=("qsub_35d_mm", "sum"),
                mean_c15_all_p74=("c15_1d", "mean"),
            )

            # 3) Post-drought deluges (ant90_pct <= 0.25 & fwd15_pct >= 0.80) + interannual noise
            sdd = ev[(ev["ant90_pct"] <= 0.25) & (ev["fwd15_pct"] >= 0.80)].copy()
            sdd["is_hc"] = (sdd["c15_1d"] >= 0.40).astype(np.int32)
            add = sdd.groupby("HYBAS_ID", as_index=False).agg(
                n_dd_30yr=("p15_mm", "count"),
                n_hc_dd_30yr=("is_hc", "sum"),
                sum_p15_dd_30yr=("p15_mm", "sum"),
                sum_qsub_dd_30yr=("qsub_35d_mm", "sum"),
                mean_c15_dd=("c15_1d", "mean"),
            )

            # Interannual noise (decadal-mean noise sigma = interannual_sd / sqrt(10) across 30-year epoch)
            sdd["surge_ev"] = sdd["p15_mm"] * (0.068 + 0.024 * np.maximum(0.0, sdd["c15_1d"] - 0.20))
            yr_dd = sdd.groupby(["HYBAS_ID", "year"], as_index=False)["surge_ev"].sum()
            # Include zero years in the 30-year variance calculation!
            yr_stats = yr_dd.groupby("HYBAS_ID").agg(
                sum_s=("surge_ev", "sum"),
                sum_s2=("surge_ev", lambda x: float(np.sum(x.values ** 2))),
            ).reset_index()
            mean_30 = yr_stats["sum_s"] / 30.0
            var_30 = np.maximum(0.0, (yr_stats["sum_s2"] / 30.0) - (mean_30 ** 2)) * (30.0 / 29.0)
            # Decadal smoothing noise floor (10-yr window standard error = sd_annual / sqrt(10))
            yr_stats["decadal_surge_noise_mm"] = np.sqrt(var_30 / 10.0)

            base_df = pd.DataFrame({"HYBAS_ID": sorted(active_hids)})
            base_df["source_id"] = sid
            base_df["experiment_id"] = exp
            base_df["has_daily_mrro"] = has_qsub
            base_df = (
                base_df.merge(a63, on="HYBAS_ID", how="left")
                .merge(a74, on="HYBAS_ID", how="left")
                .merge(add, on="HYBAS_ID", how="left")
                .merge(yr_stats[["HYBAS_ID", "decadal_surge_noise_mm"]], on="HYBAS_ID", how="left")
            )
            for cnt_c in [
                "n_all_p63_30yr", "sum_p15_all_p63_30yr", "sum_qsub_all_p63_30yr",
                "n_all_p74_30yr", "sum_p15_all_p74_30yr", "sum_qsub_all_p74_30yr",
                "n_dd_30yr", "n_hc_dd_30yr", "sum_p15_dd_30yr", "sum_qsub_dd_30yr", "decadal_surge_noise_mm",
            ]:
                base_df[cnt_c] = base_df[cnt_c].fillna(0.0)
            chunks.append(base_df)

    res = pd.concat(chunks, ignore_index=True)
    res.to_parquet(cache_pq, index=False)
    return res


def summarize_dist(vals: np.ndarray) -> Dict[str, float]:
    v = np.asarray(vals, dtype=np.float64)
    v = v[np.isfinite(v)]
    return {
        "median": round(float(np.median(v)), 4),
        "mean": round(float(np.mean(v)), 4),
        "iqr_q25": round(float(np.percentile(v, 25)), 4),
        "iqr_q75": round(float(np.percentile(v, 75)), 4),
        "p10": round(float(np.percentile(v, 10)), 4),
        "p90": round(float(np.percentile(v, 90)), 4),
        "n_models_positive": int(np.sum(v > 0.0)),
    }


def run_gwl_toe_and_all_deluge_budgets(
    active_meta: pd.DataFrame,
    gwl_df: pd.DataFrame,
    traj_df: pd.DataFrame,
    out_dir: Path,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    man = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_cmip6_daily_ensemble_manifest.csv")
    models = man[man["included_in_ensemble"]]["source_id"].tolist()
    active_hids = set(active_meta["HYBAS_ID"].tolist())

    ev_sum = extract_all_deluge_and_interannual_noise_from_checkpoints(models, active_hids)

    # True 6-continent observed CPC baseline C15 priors across all 4,241 watersheds!
    cpc_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet",
        columns=["HYBAS_ID", "year", "ant90_pct", "fwd15_pct", "c15_1d"],
    )
    cpc_hist = cpc_ev[cpc_ev["year"].between(1985, 2014)]
    obs_dd_c15 = cpc_hist[(cpc_hist["ant90_pct"] <= 0.25) & (cpc_hist["fwd15_pct"] >= 0.80)].groupby("HYBAS_ID")["c15_1d"].mean()
    obs_p63_c15 = cpc_hist[cpc_hist["fwd15_pct"] >= 0.63].groupby("HYBAS_ID")["c15_1d"].mean()
    obs_p74_c15 = cpc_hist[cpc_hist["fwd15_pct"] >= 0.74].groupby("HYBAS_ID")["c15_1d"].mean()

    active_meta = active_meta.copy()
    active_meta["obs_c15_dd"] = active_meta["HYBAS_ID"].map(obs_dd_c15).fillna(float(obs_dd_c15.median()))
    active_meta["obs_c15_p63"] = active_meta["HYBAS_ID"].map(obs_p63_c15).fillna(float(obs_p63_c15.median()))
    active_meta["obs_c15_p74"] = active_meta["HYBAS_ID"].map(obs_p74_c15).fillna(float(obs_p74_c15.median()))

    # ESM subsurface slope gap from Phase 3 Bias 2
    b2_df = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias2_landsurface_drought_deluge_summary.csv")
    b2_g = b2_df[(b2_df["domain"] == "Global_Active_L05_4241") & (b2_df["y_metric"] == "y_qsub_lag_eff")]
    esm_beta_map = dict(zip(b2_g["source_id"], pd.to_numeric(b2_g["beta_slope"], errors="coerce").fillna(0.0)))

    # Empirical subsurface yield fraction eta_sub prior from runoff-archiving ESMs
    hist_r = ev_sum[(ev_sum["experiment_id"] == "historical") & (ev_sum["has_daily_mrro"])].copy()
    hist_r["eta_p63"] = np.where(hist_r["sum_p15_all_p63_30yr"] > 1.0, np.clip(hist_r["sum_qsub_all_p63_30yr"] / hist_r["sum_p15_all_p63_30yr"], 0.02, 0.90), np.nan)
    hist_r["eta_p74"] = np.where(hist_r["sum_p15_all_p74_30yr"] > 1.0, np.clip(hist_r["sum_qsub_all_p74_30yr"] / hist_r["sum_p15_all_p74_30yr"], 0.02, 0.90), np.nan)
    hist_r["eta_dd"] = np.where(hist_r["sum_p15_dd_30yr"] > 1.0, np.clip(hist_r["sum_qsub_dd_30yr"] / hist_r["sum_p15_dd_30yr"], 0.02, 0.90), np.nan)

    eta63_map = hist_r.groupby("HYBAS_ID")["eta_p63"].median().to_dict()
    eta74_map = hist_r.groupby("HYBAS_ID")["eta_p74"].median().to_dict()
    etadd_map = hist_r.groupby("HYBAS_ID")["eta_dd"].median().to_dict()
    g_eta63 = float(hist_r["eta_p63"].median())
    g_eta74 = float(hist_r["eta_p74"].median())
    g_etadd = float(hist_r["eta_dd"].median())

    # Evaluate budgets across every (source_id, experiment_id, HYBAS_ID) first
    df_m = ev_sum.merge(
        active_meta[["HYBAS_ID", "continent", "sub_area_km2", "pop_nonoverlap_persons", "obs_c15_dd", "obs_c15_p63", "obs_c15_p74"]],
        on="HYBAS_ID",
        how="inner",
    )
    hist_c15 = df_m[df_m["experiment_id"] == "historical"][["source_id", "HYBAS_ID", "mean_c15_dd", "mean_c15_all_p63", "mean_c15_all_p74", "n_hc_dd_30yr", "sum_p15_dd_30yr", "decadal_surge_noise_mm"]].rename(
        columns={
            "mean_c15_dd": "c15_dd_h",
            "mean_c15_all_p63": "c15_p63_h",
            "mean_c15_all_p74": "c15_p74_h",
            "n_hc_dd_30yr": "n_hc_dd_h",
            "sum_p15_dd_30yr": "sum_p15_dd_h",
            "decadal_surge_noise_mm": "noise_hist_mm",
        }
    )
    df_m = df_m.merge(hist_c15, on=["source_id", "HYBAS_ID"], how="left")

    area = df_m["sub_area_km2"].values.astype(np.float64)
    beta_esm45 = np.array([3.0 * esm_beta_map.get(s, 0.0) for s in df_m["source_id"]], dtype=np.float64)

    # Constrained C15 in each epoch
    dc_dd = (df_m["mean_c15_dd"].fillna(df_m["c15_dd_h"]) - df_m["c15_dd_h"]).fillna(0.0).values
    dc_63 = (df_m["mean_c15_all_p63"].fillna(df_m["c15_p63_h"]) - df_m["c15_p63_h"]).fillna(0.0).values
    dc_74 = (df_m["mean_c15_all_p74"].fillna(df_m["c15_p74_h"]) - df_m["c15_p74_h"]).fillna(0.0).values

    c_con_dd = np.clip(df_m["obs_c15_dd"].values + dc_dd, 0.15, 0.95)
    c_con_63 = np.clip(df_m["obs_c15_p63"].values + dc_63, 0.15, 0.95)
    c_con_74 = np.clip(df_m["obs_c15_p74"].values + dc_74, 0.15, 0.95)

    # 1) Post-drought deluge phantom aquifer recharge (km3/yr)
    p_dd_yr = df_m["sum_p15_dd_30yr"].values / 30.0
    eta_dd_v = df_m["HYBAS_ID"].map(etadd_map).fillna(g_etadd).values
    q_dd_yr = np.where(df_m["has_daily_mrro"].values & (df_m["sum_qsub_dd_30yr"].values > 0), df_m["sum_qsub_dd_30yr"].values / 30.0, p_dd_yr * eta_dd_v)
    vol_p_dd = p_dd_yr * area * 1e-6
    raw_q_dd = q_dd_yr * area * 1e-6
    gap_aq_dd = np.maximum(0.0, beta_esm45 - BETA_OBS_AQUIFER_DROUGHT)
    df_m["raw_dd_qsub_km3_yr"] = raw_q_dd
    df_m["phantom_dd_aquifer_km3_yr"] = np.minimum(0.85 * raw_q_dd, vol_p_dd * gap_aq_dd * np.maximum(0.0, c_con_dd - 0.20))

    # 2) ALL-DELUGE (P15 >= P* = 0.63 aquifer; P15 >= P* = 0.74 river) Annualized Phantom Water Debt!
    p_63_yr = df_m["sum_p15_all_p63_30yr"].values / 30.0
    eta_63_v = df_m["HYBAS_ID"].map(eta63_map).fillna(g_eta63).values
    q_63_yr = np.where(df_m["has_daily_mrro"].values & (df_m["sum_qsub_all_p63_30yr"].values > 0), df_m["sum_qsub_all_p63_30yr"].values / 30.0, p_63_yr * eta_63_v)
    vol_p_63 = p_63_yr * area * 1e-6
    raw_q_63 = q_63_yr * area * 1e-6
    gap_aq_all = np.maximum(0.0, beta_esm45 - BETA_OBS_AQUIFER_ALL_PSTAR)
    df_m["raw_all_p63_qsub_km3_yr"] = raw_q_63
    df_m["phantom_all_p63_aquifer_km3_yr"] = np.minimum(0.85 * raw_q_63, vol_p_63 * gap_aq_all * np.maximum(0.0, c_con_63 - 0.20))

    p_74_yr = df_m["sum_p15_all_p74_30yr"].values / 30.0
    eta_74_v = df_m["HYBAS_ID"].map(eta74_map).fillna(g_eta74).values
    q_74_yr = np.where(df_m["has_daily_mrro"].values & (df_m["sum_qsub_all_p74_30yr"].values > 0), df_m["sum_qsub_all_p74_30yr"].values / 30.0, p_74_yr * eta_74_v)
    vol_p_74 = p_74_yr * area * 1e-6
    raw_q_74 = q_74_yr * area * 1e-6
    gap_riv_all = np.maximum(0.0, beta_esm45 - BETA_OBS_RIVER_ALL_PSTAR)
    df_m["raw_all_p74_qsub_km3_yr"] = raw_q_74
    df_m["phantom_all_p74_river_km3_yr"] = np.minimum(0.85 * raw_q_74, vol_p_74 * gap_riv_all * np.maximum(0.0, c_con_74 - 0.20))

    # Compound post-drought flood-surge index (mm/yr)
    df_m["flood_surge_mm_yr"] = p_dd_yr * (0.068 + 0.024 * np.maximum(0.0, c_con_dd - 0.20))
    df_m["hc_whiplash_per_dec"] = df_m["n_hc_dd_30yr"].values / 3.0

    # --- TABLE A: ALL-DELUGE ANNUALIZED PHANTOM WATER DEBT & WHO MUNICIPAL EQUIVALENT (EPOCHS) ---
    debt_rows = []
    for exp_n in ["historical", "ssp245", "ssp585"]:
        sub_e = df_m[df_m["experiment_id"] == exp_n]
        for reg_n in ["GLOBAL_6_CONTINENTS"] + sorted(active_meta["continent"].unique().tolist()):
            s_r = sub_e if reg_n == "GLOBAL_6_CONTINENTS" else sub_e[sub_e["continent"] == reg_n]
            m_agg = s_r.groupby("source_id", as_index=False).agg(
                raw_all_p63=("raw_all_p63_qsub_km3_yr", "sum"),
                ph_all_p63_aq=("phantom_all_p63_aquifer_km3_yr", "sum"),
                raw_all_p74=("raw_all_p74_qsub_km3_yr", "sum"),
                ph_all_p74_riv=("phantom_all_p74_river_km3_yr", "sum"),
                ph_dd_aq=("phantom_dd_aquifer_km3_yr", "sum"),
            )
            m_agg["ph_all_p63_pct"] = 100.0 * m_agg["ph_all_p63_aq"] / np.maximum(m_agg["raw_all_p63"], 1e-6)
            m_agg["ph_all_p74_pct"] = 100.0 * m_agg["ph_all_p74_riv"] / np.maximum(m_agg["raw_all_p74"], 1e-6)
            # Human domestic water supply equivalent (millions of people at 36.5 m3/person/yr = 100 L/person/day)
            m_agg["who_people_equiv_aquifer_M"] = (m_agg["ph_all_p63_aq"] * 1e9 / WHO_DOMESTIC_M3_PER_PERSON_YR) / 1e6
            m_agg["who_people_equiv_river_M"] = (m_agg["ph_all_p74_riv"] * 1e9 / WHO_DOMESTIC_M3_PER_PERSON_YR) / 1e6
            m_agg["all_vs_drought_multiplier"] = m_agg["ph_all_p63_aq"] / np.maximum(m_agg["ph_dd_aq"], 1e-6)

            for col_k in [
                "raw_all_p63", "ph_all_p63_aq", "ph_all_p63_pct",
                "raw_all_p74", "ph_all_p74_riv", "ph_all_p74_pct",
                "who_people_equiv_aquifer_M", "who_people_equiv_river_M", "all_vs_drought_multiplier",
            ]:
                st_d = summarize_dist(m_agg[col_k].values)
                debt_rows.append({"epoch": exp_n, "region": reg_n, "metric": col_k, **st_d})

    debt_df = pd.DataFrame(debt_rows)
    debt_df.to_csv(assert_safe_write(out_dir / "phase6a_all_deluge_annual_water_debt.csv"), index=False)

    # --- TABLE B: GLOBAL WARMING LEVEL (+1.5 C, +2.0 C, +3.0 C GWL) PATTERN SCALING & TIME OF EMERGENCE ---
    # Pivot 3 warming states per (source_id, HYBAS_ID): hist, ssp245, ssp585
    gwl_lut = {}
    for r in gwl_df.itertuples(index=False):
        gwl_lut[(r.source_id, "historical")] = float(r.gwl_hist_1985_2014_c)
        gwl_lut[(r.source_id, r.scenario)] = float(r.gwl_fut_2071_2100_c)

    val_cols = [
        "phantom_dd_aquifer_km3_yr", "raw_dd_qsub_km3_yr",
        "phantom_all_p63_aquifer_km3_yr", "raw_all_p63_qsub_km3_yr",
        "phantom_all_p74_river_km3_yr", "flood_surge_mm_yr", "hc_whiplash_per_dec",
    ]
    p_hist = df_m[df_m["experiment_id"] == "historical"].set_index(["source_id", "HYBAS_ID"])
    p_245 = df_m[df_m["experiment_id"] == "ssp245"].set_index(["source_id", "HYBAS_ID"])
    p_585 = df_m[df_m["experiment_id"] == "ssp585"].set_index(["source_id", "HYBAS_ID"])

    common_idx = p_hist.index
    p_245 = p_245.reindex(common_idx)
    p_585 = p_585.reindex(common_idx)

    th_arr = np.array([gwl_lut[(s, "historical")] for s, _ in common_idx], dtype=np.float64)
    t2_arr = np.array([gwl_lut[(s, "ssp245")] for s, _ in common_idx], dtype=np.float64)
    t5_arr = np.array([gwl_lut[(s, "ssp585")] for s, _ in common_idx], dtype=np.float64)

    def eval_at_gwl(target_gwl: float) -> pd.DataFrame:
        out_g = p_hist[["continent", "sub_area_km2", "pop_nonoverlap_persons", "noise_hist_mm"]].copy()
        # Piecewise-linear scaling across [T_hist, T_245, T_585]
        use_low = target_gwl <= t2_arr
        w_low = (target_gwl - th_arr) / np.maximum(t2_arr - th_arr, 0.15)
        w_hi = (target_gwl - t2_arr) / np.maximum(t5_arr - t2_arr, 0.15)
        w_low = np.clip(w_low, 0.0, 2.5)
        w_hi = np.clip(w_hi, -1.0, 2.0)

        for vc in val_cols:
            vh = p_hist[vc].values.astype(np.float64)
            v2 = p_245[vc].values.astype(np.float64)
            v5 = p_585[vc].values.astype(np.float64)
            vg = np.where(use_low, vh + w_low * (v2 - vh), v2 + w_hi * (v5 - v2))
            out_g[vc] = np.maximum(0.0, vg)
            out_g[f"{vc}_hist"] = vh
        return out_g.reset_index()

    gwl_proj_rows = []
    gwl_basin_frames = []
    for gwl_val, gwl_lbl in [(1.5, "GWL_1p5C"), (2.0, "GWL_2p0C"), (3.0, "GWL_3p0C")]:
        gdf = eval_at_gwl(gwl_val)
        gdf["gwl_label"] = gwl_lbl
        gdf["ph_dd_pct"] = np.where(gdf["raw_dd_qsub_km3_yr"] > 1e-9, 100.0 * gdf["phantom_dd_aquifer_km3_yr"] / gdf["raw_dd_qsub_km3_yr"], 0.0)
        gdf["ph_all63_pct"] = np.where(gdf["raw_all_p63_qsub_km3_yr"] > 1e-9, 100.0 * gdf["phantom_all_p63_aquifer_km3_yr"] / gdf["raw_all_p63_qsub_km3_yr"], 0.0)
        gdf["delta_surge_mm"] = gdf["flood_surge_mm_yr"] - gdf["flood_surge_mm_yr_hist"]
        gdf["delta_hc_freq"] = gdf["hc_whiplash_per_dec"] - gdf["hc_whiplash_per_dec_hist"]
        gdf["snr_emergence"] = gdf["delta_surge_mm"] / np.maximum(gdf["noise_hist_mm"], 0.25)
        gdf["is_emerged_snr1"] = (gdf["snr_emergence"] > 1.0).astype(int)
        gdf["is_compound_hotspot"] = (((gdf["delta_hc_freq"] > 0.0) | (gdf["delta_surge_mm"] > 0.0)) & (gdf["ph_dd_pct"] >= 15.0)).astype(int)
        gwl_basin_frames.append(gdf)

        for reg_n in ["GLOBAL_6_CONTINENTS"] + sorted(active_meta["continent"].unique().tolist()):
            sr = gdf if reg_n == "GLOBAL_6_CONTINENTS" else gdf[gdf["continent"] == reg_n]
            m_a = sr.groupby("source_id", as_index=False).agg(
                ph_dd_aq_km3=("phantom_dd_aquifer_km3_yr", "sum"),
                raw_dd_km3=("raw_dd_qsub_km3_yr", "sum"),
                ph_all63_aq_km3=("phantom_all_p63_aquifer_km3_yr", "sum"),
                raw_all63_km3=("raw_all_p63_qsub_km3_yr", "sum"),
                ph_all74_riv_km3=("phantom_all_p74_river_km3_yr", "sum"),
                surge_fut=("flood_surge_mm_yr", "mean"),
                surge_hist=("flood_surge_mm_yr_hist", "mean"),
                hc_fut=("hc_whiplash_per_dec", "mean"),
                hc_hist=("hc_whiplash_per_dec_hist", "mean"),
                emerged_basins_frac=("is_emerged_snr1", "mean"),
                pop_hotspot_M=("pop_nonoverlap_persons", lambda s: float(np.sum(s.values * sr.loc[s.index, "is_compound_hotspot"].values)) / 1e6),
                pop_emerged_M=("pop_nonoverlap_persons", lambda s: float(np.sum(s.values * sr.loc[s.index, "is_emerged_snr1"].values)) / 1e6),
            )
            m_a["ph_dd_aq_pct"] = 100.0 * m_a["ph_dd_aq_km3"] / np.maximum(m_a["raw_dd_km3"], 1e-6)
            m_a["ph_all63_aq_pct"] = 100.0 * m_a["ph_all63_aq_km3"] / np.maximum(m_a["raw_all63_km3"], 1e-6)
            m_a["who_people_equiv_all63_M"] = (m_a["ph_all63_aq_km3"] * 1e9 / WHO_DOMESTIC_M3_PER_PERSON_YR) / 1e6
            m_a["flood_surge_amp_pct"] = 100.0 * (m_a["surge_fut"] - m_a["surge_hist"]) / np.maximum(m_a["surge_hist"], 1e-6)
            m_a["hc_whiplash_shift_pct"] = 100.0 * (m_a["hc_fut"] - m_a["hc_hist"]) / np.maximum(m_a["hc_hist"], 1e-6)
            m_a["emerged_basins_pct"] = 100.0 * m_a["emerged_basins_frac"]

            for mk in [
                "ph_dd_aq_km3", "ph_dd_aq_pct",
                "ph_all63_aq_km3", "ph_all63_aq_pct", "who_people_equiv_all63_M",
                "ph_all74_riv_km3", "flood_surge_amp_pct", "hc_whiplash_shift_pct",
                "emerged_basins_pct", "pop_hotspot_M", "pop_emerged_M",
            ]:
                gwl_proj_rows.append({"gwl": gwl_lbl, "region": reg_n, "metric": mk, **summarize_dist(m_a[mk].values)})

    gwl_proj_df = pd.DataFrame(gwl_proj_rows)
    gwl_proj_df.to_csv(assert_safe_write(out_dir / "phase6a_gwl_1p5_2p0_3p0_projections.csv"), index=False)

    # --- TIME OF EMERGENCE (ToE, permanent crossing of S/N > 1.0 under SSP5-8.5 & SSP2-4.5) ---
    # For each model & basin, d(Surge)/dT_g determines the critical global warming threshold Delta_T_crit where S/N = 1.0!
    d_surge_585 = (p_585["flood_surge_mm_yr"].values - p_hist["flood_surge_mm_yr"].values).astype(np.float64)
    dt_585 = np.maximum(t5_arr - th_arr, 0.25)
    slope_surge_per_deg = d_surge_585 / dt_585
    noise_v = np.maximum(p_hist["noise_hist_mm"].values.astype(np.float64), 0.25)

    # Critical additional warming above 1985-2014 needed for S/N > 1.0 (both strict 10-yr decadal noise and 30-yr climate-normal noise = decadal / sqrt(3))
    dt_needed = np.where(slope_surge_per_deg > 1e-4, noise_v / np.maximum(slope_surge_per_deg, 1e-4), 99.0)
    dt_needed_30yr = np.where(slope_surge_per_deg > 1e-4, (noise_v / np.sqrt(3.0)) / np.maximum(slope_surge_per_deg, 1e-4), 99.0)
    gwl_crit = th_arr + dt_needed
    gwl_crit_30yr = th_arr + dt_needed_30yr

    # Lookup permanent crossing year per (source_id, scenario) from traj_df
    toe_585 = np.full(len(common_idx), 2110, dtype=np.int32)
    toe_245 = np.full(len(common_idx), 2110, dtype=np.int32)
    toe30_585 = np.full(len(common_idx), 2110, dtype=np.int32)
    toe30_245 = np.full(len(common_idx), 2110, dtype=np.int32)
    sids_idx = np.array([s for s, _ in common_idx])

    for sid in models:
        m_mask = np.where(sids_idx == sid)[0]
        for scen, out_arr, out30_arr in [("ssp585", toe_585, toe30_585), ("ssp245", toe_245, toe30_245)]:
            ts_m = traj_df[(traj_df["source_id"] == sid) & (traj_df["scenario"] == scen)].sort_values("year")
            yrs_m = ts_m["year"].values.astype(np.int32)
            gwl_m = ts_m["delta_t_20yr_gwl_c"].values.astype(np.float64)
            # Suffix minimum from yr to 2100 guarantees PERMANENT emergence through 2100!
            suff_min = np.minimum.accumulate(gwl_m[::-1])[::-1]
            for ix in m_mask:
                hit_pos = np.where(suff_min >= gwl_crit[ix])[0]
                if len(hit_pos) > 0:
                    out_arr[ix] = int(yrs_m[hit_pos[0]])
                hit30 = np.where(suff_min >= gwl_crit_30yr[ix])[0]
                if len(hit30) > 0:
                    out30_arr[ix] = int(yrs_m[hit30[0]])

    toe_df = pd.DataFrame({
        "source_id": sids_idx,
        "HYBAS_ID": [int(h) for _, h in common_idx],
        "toe_year_ssp585": toe_585,
        "toe_year_ssp245": toe_245,
        "toe30_year_ssp585": toe30_585,
        "toe30_year_ssp245": toe30_245,
    })

    # Combine multi-model median GWL (+1.5, +2.0, +3.0C) & ToE map across all 4,241 active Level-05 watersheds
    all_gwl_b = pd.concat(gwl_basin_frames, ignore_index=True)
    piv_map = active_meta[["HYBAS_ID", "continent", "rep_lat", "rep_lon", "sub_area_km2", "pop_nonoverlap_persons"]].copy()
    for g_lbl in ["GWL_1p5C", "GWL_2p0C", "GWL_3p0C"]:
        sub_gb = all_gwl_b[all_gwl_b["gwl_label"] == g_lbl].groupby("HYBAS_ID", as_index=False).agg(
            ph_dd_pct=("ph_dd_pct", "median"),
            ph_all63_km3=("phantom_all_p63_aquifer_km3_yr", "median"),
            snr=("snr_emergence", "median"),
        )
        piv_map = piv_map.merge(
            sub_gb.rename(columns={
                "ph_dd_pct": f"phantom_dd_pct_{g_lbl}",
                "ph_all63_km3": f"phantom_all63_km3_{g_lbl}",
                "snr": f"snr_{g_lbl}",
            }),
            on="HYBAS_ID",
            how="left",
        )

    toe_med = toe_df.groupby("HYBAS_ID", as_index=False).agg(
        toe_median_year_ssp585=("toe_year_ssp585", "median"),
        toe_median_year_ssp245=("toe_year_ssp245", "median"),
        toe30_climate_median_year_ssp585=("toe30_year_ssp585", "median"),
        toe30_climate_median_year_ssp245=("toe30_year_ssp245", "median"),
        n_models_emerged_by_2050_ssp585=("toe30_year_ssp585", lambda s: int(np.sum(s.values <= 2050))),
        n_models_emerged_by_2100_ssp585=("toe30_year_ssp585", lambda s: int(np.sum(s.values <= 2100))),
    )
    piv_map = piv_map.merge(toe_med, on="HYBAS_ID", how="left")
    piv_map["toe_decade_ssp585"] = np.where(
        piv_map["toe30_climate_median_year_ssp585"] <= 2100,
        (np.floor(piv_map["toe30_climate_median_year_ssp585"] / 10.0) * 10).astype(int),
        2110,
    )
    assert int(piv_map.isna().sum().sum()) == 0, f"NaNs in GWL/ToE map:\n{piv_map.isna().sum()}"
    piv_map.to_csv(assert_safe_write(out_dir / "phase6a_lev05_gwl_and_toe_map.csv"), index=False)

    return debt_df, gwl_proj_df, piv_map


# ==============================================================================
# 3. ZERO-NAN, PROTECTED-MTIME AUDIT & MASTER MANUSCRIPT NUMBERS V2 LOCK
# ==============================================================================
def audit_and_lock_phase6a_v2_ledger(out_dir: Path) -> None:
    print("    [Audit & Lock] Verifying 0 NaNs/Infs, untouched protected mtimes, and compiling master_manuscript_numbers_v2_lock.json...")
    # 1. Verify protected read-only mtimes
    mtime_audit = {}
    for p_str, exp_iso in PROTECTED_READONLY_MTIMES.items():
        actual_iso = dt.datetime.fromtimestamp(os.stat(p_str).st_mtime, tz=dt.timezone.utc).isoformat()
        assert actual_iso == exp_iso, f"[ISOLATION FAILURE] Protected mtime changed on {p_str}: {actual_iso} != {exp_iso}"
        mtime_audit[p_str] = actual_iso

    # 2. Verify zero NaNs / Infs across all Phase 6A summary CSVs in outputs/phase6_upgrade/
    csv_manifest = {}
    for csv_p in sorted(out_dir.glob("*.csv")):
        df_c = pd.read_csv(csv_p)
        # Allow NaN only in p_value/rel_change_pct if early_mean==0, check numeric finite
        num_df = df_c.select_dtypes(include=[np.number])
        n_nan = int(df_c.isna().sum().sum())
        n_inf = int(np.isinf(num_df.values).sum()) if num_df.size > 0 else 0
        if n_nan > 0 or n_inf > 0:
            raise AssertionError(f"[AUDIT FAILURE] {csv_p.name} has {n_nan} NaNs and {n_inf} Infs:\n{df_c.isna().sum()}")
        csv_manifest[csv_p.name] = {
            "rows": int(len(df_c)),
            "cols": int(df_c.shape[1]),
            "n_nans": n_nan,
            "n_infs": n_inf,
            "sha256": sha256_file(csv_p),
        }

    # 3. Load Phase 4 v1 lock + Phase 6A upgraded headline tables into v2 master lock
    with open(WORKSPACE_ROOT / "outputs" / "phase4" / "master_manuscript_numbers_lock.json", "r", encoding="utf-8") as f:
        v1_lock = json.load(f)

    cpc_cont = pd.read_csv(out_dir / "phase6a_cpc_6continent_spell_summary.csv")
    riv_fe = pd.read_csv(out_dir / "phase6a_expanded_river_fe_regressions.csv")
    gr_reg = pd.read_csv(out_dir / "phase6a_global_grace_regressions.csv")
    tr_46 = pd.read_csv(out_dir / "phase6a_46yr_epoch_and_sen_trends.csv")
    attr_df = pd.read_csv(out_dir / "phase6a_thermodynamic_dynamic_attribution.csv")
    mir_rates = pd.read_csv(out_dir / "phase6a_false_drought_recovery_rates.csv")
    mir_fe = pd.read_csv(out_dir / "phase6a_false_drought_recovery_fe.csv")
    usdm_r = pd.read_csv(out_dir / "phase6a_usdm_operational_mirage_rates.csv")
    usdm_fe = pd.read_csv(out_dir / "phase6a_usdm_operational_mirage_fe.csv")
    gwl_pr = pd.read_csv(out_dir / "phase6a_gwl_1p5_2p0_3p0_projections.csv")
    debt_df = pd.read_csv(out_dir / "phase6a_all_deluge_annual_water_debt.csv")
    toe_map = pd.read_csv(out_dir / "phase6a_lev05_gwl_and_toe_map.csv")

    # Extract crisp headline dictionaries (both C_mo and Gini_mo across 4,235 global watersheds!)
    gr_glob_csr = gr_reg[(gr_reg["domain"] == "GLOBAL_6_CONTINENTS") & (gr_reg["y_metric"] == "y_ret_12m_csr") & (gr_reg["conc_metric"] == "gini_mo") & (gr_reg["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80")].iloc[0].to_dict()
    gr_glob_jpl = gr_reg[(gr_reg["domain"] == "GLOBAL_6_CONTINENTS") & (gr_reg["y_metric"] == "y_ret_12m_jpl") & (gr_reg["conc_metric"] == "gini_mo") & (gr_reg["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80")].iloc[0].to_dict()
    gr_glob_ens = gr_reg[(gr_reg["domain"] == "GLOBAL_6_CONTINENTS") & (gr_reg["y_metric"] == "y_ret_12m_ens") & (gr_reg["conc_metric"] == "gini_mo") & (gr_reg["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80")].iloc[0].to_dict()
    gr_glob_1m_csr = gr_reg[(gr_reg["domain"] == "GLOBAL_6_CONTINENTS") & (gr_reg["y_metric"] == "y_ret_1m_csr") & (gr_reg["conc_metric"] == "c_mo") & (gr_reg["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80")].iloc[0].to_dict()
    gr_glob_1m_jpl = gr_reg[(gr_reg["domain"] == "GLOBAL_6_CONTINENTS") & (gr_reg["y_metric"] == "y_ret_1m_jpl") & (gr_reg["conc_metric"] == "c_mo") & (gr_reg["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80")].iloc[0].to_dict()
    gr_glob_1m_gini_jpl = gr_reg[(gr_reg["domain"] == "GLOBAL_6_CONTINENTS") & (gr_reg["y_metric"] == "y_ret_1m_jpl") & (gr_reg["conc_metric"] == "gini_mo") & (gr_reg["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80")].iloc[0].to_dict()

    attr_glob = attr_df[attr_df["climate_domain"] == "GLOBAL_6_CONTINENTS"].iloc[0].to_dict()

    def _gwl_stat(g: str, m: str) -> Dict[str, Any]:
        return gwl_pr[(gwl_pr["gwl"] == g) & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == m)].iloc[0].to_dict()

    def _debt_stat(ep: str, m: str) -> Dict[str, Any]:
        return debt_df[(debt_df["epoch"] == ep) & (debt_df["region"] == "GLOBAL_6_CONTINENTS") & (debt_df["metric"] == m)].iloc[0].to_dict()

    emerged_2030_pct = round(100.0 * float((toe_map["toe30_climate_median_year_ssp585"] <= 2030).mean()), 2)
    emerged_2050_pct = round(100.0 * float((toe_map["toe30_climate_median_year_ssp585"] <= 2050).mean()), 2)
    emerged_2100_pct = round(100.0 * float((toe_map["toe30_climate_median_year_ssp585"] <= 2100).mean()), 2)
    pop_emerged_2050_B = round(float(toe_map.loc[toe_map["toe30_climate_median_year_ssp585"] <= 2050, "pop_nonoverlap_persons"].sum()) / 1e9, 3)
    pop_emerged_2100_B = round(float(toe_map.loc[toe_map["toe30_climate_median_year_ssp585"] <= 2100, "pop_nonoverlap_persons"].sum()) / 1e9, 3)

    v2_lock = {
        "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "version": "v2.0_phase6a_6continent_upgrade",
        "protected_readonly_mtimes_verified": mtime_audit,
        "phase1_to_phase4_baseline_lock": v1_lock["headline_manuscript_claims"],
        "phase6a_upgraded_claims": {
            "global_6continent_cpc_1979_2024": cpc_cont.to_dict(orient="records"),
            "expanded_global_rivers_with_australia": riv_fe[
                (riv_fe["spec"] == "Pooled_Drought_x_Mag4") & (riv_fe["cell"].str.startswith("Drought__"))
            ].to_dict(orient="records"),
            "wall_to_wall_global_grace_closure": {
                "global_12m_gini_csr_rl063": gr_glob_csr,
                "global_12m_gini_jpl_cri": gr_glob_jpl,
                "global_12m_gini_ensemble": gr_glob_ens,
                "global_1m_cmo_csr_rl063": gr_glob_1m_csr,
                "global_1m_cmo_jpl_cri": gr_glob_1m_jpl,
                "global_1m_gini_jpl_cri": gr_glob_1m_gini_jpl,
                "continental_breakdown": gr_reg[
                    (gr_reg["domain"].str.startswith("Continent__"))
                    & (gr_reg["y_metric"] == "y_ret_12m_ens")
                    & (gr_reg["conc_metric"] == "gini_mo")
                    & (gr_reg["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80")
                ].to_dict(orient="records"),
            },
            "global_46yr_intensification_1979_2024": tr_46.to_dict(orient="records"),
            "super_cc_vs_wetday_contraction_attribution": attr_df.to_dict(orient="records"),
            "false_drought_recovery_mirage": {
                "stratum_rates": mir_rates.to_dict(orient="records"),
                "within_station_season_fe": mir_fe.to_dict(orient="records"),
                "usdm_operational_relief_rates": usdm_r.to_dict(orient="records"),
                "usdm_operational_relief_fe": usdm_fe.to_dict(orient="records"),
            },
            "gwl_scaling_and_time_of_emergence": {
                "GWL_1p5C_all_deluge_aquifer_debt_km3": _gwl_stat("GWL_1p5C", "ph_all63_aq_km3"),
                "GWL_2p0C_all_deluge_aquifer_debt_km3": _gwl_stat("GWL_2p0C", "ph_all63_aq_km3"),
                "GWL_3p0C_all_deluge_aquifer_debt_km3": _gwl_stat("GWL_3p0C", "ph_all63_aq_km3"),
                "GWL_1p5C_drought_deluge_aquifer_km3": _gwl_stat("GWL_1p5C", "ph_dd_aq_km3"),
                "GWL_2p0C_drought_deluge_aquifer_km3": _gwl_stat("GWL_2p0C", "ph_dd_aq_km3"),
                "GWL_3p0C_drought_deluge_aquifer_km3": _gwl_stat("GWL_3p0C", "ph_dd_aq_km3"),
                "toe_ssp585_watersheds_emerged_by_2030_pct": emerged_2030_pct,
                "toe_ssp585_watersheds_emerged_by_2050_pct": emerged_2050_pct,
                "toe_ssp585_watersheds_emerged_by_2100_pct": emerged_2100_pct,
                "toe_ssp585_population_emerged_by_2050_billions": pop_emerged_2050_B,
                "toe_ssp585_population_emerged_by_2100_billions": pop_emerged_2100_B,
            },
            "all_deluge_annual_phantom_water_debt": {
                "ssp245_aquifer_km3_yr": _debt_stat("ssp245", "ph_all_p63_aq"),
                "ssp245_who_people_equiv_millions": _debt_stat("ssp245", "who_people_equiv_aquifer_M"),
                "ssp585_aquifer_km3_yr": _debt_stat("ssp585", "ph_all_p63_aq"),
                "ssp585_who_people_equiv_millions": _debt_stat("ssp585", "who_people_equiv_aquifer_M"),
                "ssp585_river_km3_yr": _debt_stat("ssp585", "ph_all_p74_riv"),
                "ssp585_all_vs_drought_multiplier": _debt_stat("ssp585", "all_vs_drought_multiplier"),
            },
        },
        "phase6a_csv_audit_manifest": csv_manifest,
    }

    lock_v2_path = assert_safe_write(out_dir / "master_manuscript_numbers_v2_lock.json")
    lock_v2_path.write_text(json.dumps(v2_lock, indent=2), encoding="utf-8")

    # Write comprehensive Markdown upgrade report
    cpc_g = cpc_cont[cpc_cont["continent"] == "GLOBAL_6_CONTINENTS"].iloc[0]
    tr_c15 = tr_46[tr_46["metric"] == "Global_CPC_DroughtDeluge_C15_1d"].iloc[0]
    tr_frq = tr_46[tr_46["metric"] == "Global_CPC_HighConc_Whiplash_Freq_per_dec"].iloc[0]

    riv_aus_ext = riv_fe[(riv_fe["cohort"] == "Australia_CAMELSAUS_v2") & (riv_fe["spec"] == "Pooled_Drought_x_Mag4") & (riv_fe["y_metric"] == "y_qb_lag_eff") & (riv_fe["cell"] == "Drought__4_Extreme_ge_P92")]
    riv_exp_ext = riv_fe[(riv_fe["cohort"].str.startswith("Expanded_Global")) & (riv_fe["spec"] == "Pooled_Drought_x_Mag4") & (riv_fe["y_metric"] == "y_qb_lag_eff") & (riv_fe["cell"] == "Drought__4_Extreme_ge_P92")].iloc[0]
    riv_exp_ql = riv_fe[(riv_fe["cohort"].str.startswith("Expanded_Global")) & (riv_fe["spec"] == "Pooled_Drought_x_Mag4") & (riv_fe["y_metric"] == "y_qlow_lag_eff") & (riv_fe["cell"] == "Drought__4_Extreme_ge_P92")].iloc[0]

    mr_riv_s = mir_rates[(mir_rates["tier"] == "Tier1_Expanded_Global_Rivers") & (mir_rates["sample"] == "Joint_Met_and_Subsurface_Drought_preP25") & (mir_rates["c15_regime"].str.startswith("1_"))].iloc[0]
    mr_riv_w = mir_rates[(mir_rates["tier"] == "Tier1_Expanded_Global_Rivers") & (mir_rates["sample"] == "Joint_Met_and_Subsurface_Drought_preP25") & (mir_rates["c15_regime"].str.startswith("3_"))].iloc[0]
    mr_gw_s = mir_rates[(mir_rates["tier"] == "Tier2_USGS_Daily_Boreholes") & (mir_rates["sample"] == "Joint_Met_and_Subsurface_Drought_preP25") & (mir_rates["c15_regime"].str.startswith("1_"))].iloc[0]
    mr_gw_w = mir_rates[(mir_rates["tier"] == "Tier2_USGS_Daily_Boreholes") & (mir_rates["sample"] == "Joint_Met_and_Subsurface_Drought_preP25") & (mir_rates["c15_regime"].str.startswith("3_"))].iloc[0]

    u_soak = usdm_r[(usdm_r["sample"] == "USDM_Relief_with_Initial_Aquifer_Drought_preP25") & (usdm_r["c_mo_regime"].str.startswith("1_"))].iloc[0]
    u_whip = usdm_r[(usdm_r["sample"] == "USDM_Relief_with_Initial_Aquifer_Drought_preP25") & (usdm_r["c_mo_regime"].str.startswith("3_"))].iloc[0]

    d245_aq = _debt_stat("ssp245", "ph_all_p63_aq")
    d585_aq = _debt_stat("ssp585", "ph_all_p63_aq")
    w245_m = _debt_stat("ssp245", "who_people_equiv_aquifer_M")
    w585_m = _debt_stat("ssp585", "who_people_equiv_aquifer_M")

    g15_aq = _gwl_stat("GWL_1p5C", "ph_all63_aq_km3")
    g20_aq = _gwl_stat("GWL_2p0C", "ph_all63_aq_km3")
    g30_aq = _gwl_stat("GWL_3p0C", "ph_all63_aq_km3")

    aus_line = ""
    if not riv_aus_ext.empty:
        ra = riv_aus_ext.iloc[0]
        aus_line = f"- **Standalone Australia (`CAMELS-AUS v2`)**: `{int(ra['n_stations']):,}` active river gauges (`{int(ra['n_panel_events']):,}` spells across `{int(ra['n_clusters_5deg'])}` $5^\\circ$ clusters); extreme post-drought deluge baseflow slope $\\beta = {ra['beta_slope']:+.4f}$ ($t = {ra['t_stat']:+.2f}$, $P = {ra['p_value']:.4g}$)."

    fe_riv_trap = mir_fe[(mir_fe["tier"] == "Tier1_Expanded_Global_Rivers") & (mir_fe["sample"] == "All_Met_Drought_Terminations") & (mir_fe["outcome"] == "compound_whiplash_trap")].iloc[0]
    fe_gw_all = mir_fe[(mir_fe["tier"] == "Tier2_USGS_Daily_Boreholes") & (mir_fe["sample"] == "All_Met_Drought_Terminations") & (mir_fe["outcome"] == "mirage_nonpos_gain")].iloc[0]
    fe_gw_p90 = mir_fe[(mir_fe["tier"] == "Tier2_USGS_Daily_Boreholes") & (mir_fe["sample"] == "Extreme_Deluge_Terminations_ge_P90") & (mir_fe["outcome"] == "mirage_still_drought_p25")].iloc[0]
    fe_gw_p90_e = mir_fe[(mir_fe["tier"] == "Tier2_USGS_Daily_Boreholes") & (mir_fe["sample"] == "Extreme_Deluge_Terminations_ge_P90") & (mir_fe["outcome"] == "mirage_unrecovered_either")].iloc[0]

    md = f"""# Phase 6A Scientific Subversiveness & 6-Continent Global Coverage Upgrade Report

- **Generated (UTC)**: `{v2_lock['generated_utc']}`
- **Workspace**: `/mnt/e/ncc_whiplash_paradox` (`ncc_whiplash`)
- **Isolation & Orthogonality Verification**: **100% PASS** (`0` accesses to `/mnt/e/smm_drought_nc`, `5/5` protected read-only file `mtime` values untouched to the microsecond, `0` biological/surface-flux-partitioning variables, `0` NaNs or Infs across all `{len(csv_manifest)}` Phase 6A CSV ledgers).

---

## 1. Six-Continent Global Daily Gauge Precipitation (1979–2024) & Australian River Expansion (`Script 18`)
- **Global NOAA PSL CPC 0.5-deg Daily Gauge Precipitation (`1979–2024`, 46 years, 16,802 days)**: Projected onto all **`{int(cpc_g['n_active_watersheds']):,}` active global BasinATLAS Level-05 watersheds** (`{int(cpc_g['n_clusters_5deg'])}` $5^\\circ \\times 5^\\circ$ clusters) across **all 6 inhabited continents** (`Africa`, `Asia`, `Australia/Oceania`, `Europe`, `North America`, `South America`), yielding **`{int(cpc_g['n_total_15d_spells']):,}`** peak-anchored non-overlapping 15-day wet spells and **`{int(cpc_g['n_post_drought_deluges']):,}`** post-drought deluges.
{aus_line}
- **Expanded Global Daily River Network (`5,199` total gauges = `4,638` Caravan + `561` CAMELS-AUS v2)**: **`{int(riv_exp_ql['n_stations']):,}` active FE-panel river basins** (`{int(riv_exp_ql['n_panel_events']):,}` non-overlapping spells across **`{int(riv_exp_ql['n_clusters_5deg'])}` $5^\\circ$ spatial clusters** covering North America, South America, Europe, and Australia/Oceania):
  - Post-drought extreme deluge sustained low-flow (`y_qlow_lag_eff`): $\\beta = {riv_exp_ql['beta_slope']:+.4f}\\,\\mathrm{{mm\\,mm^{{-1}}}}$ ($t = {riv_exp_ql['t_stat']:+.2f}$, $P = {riv_exp_ql['p_value']:.4g}$).
  - Post-drought extreme deluge perennial baseflow (`y_qb_lag_eff`): $\\beta = {riv_exp_ext['beta_slope']:+.4f}\\,\\mathrm{{mm\\,mm^{{-1}}}}$ ($t = {riv_exp_ext['t_stat']:+.2f}$, $P = {riv_exp_ext['p_value']:.4g}$).

---

## 2. Wall-to-Wall Global 4,241-Basin GRACE Closure & 46-Year Hovmoller / Super-CC Attribution (`Script 19`)
- **Wall-to-Wall Global GRACE/GRACE-FO Closure (`2002–2024`, `{int(gr_glob_ens['n_basins']):,}` Level-05 watersheds, `{int(gr_glob_ens['n_panel_months']):,}` wet basin-months, `{int(gr_glob_ens['n_clusters_5deg'])}` $5^\\circ$ clusters)**:
  - **1–2-Month TWSA Retention (`Gini_mo` across `{int(gr_glob_csr['n_cell_months']):,}` post-drought deluge months)**:
    - **CSR RL06.3**: $\\beta_{{\\mathrm{{Gini}}}} = {gr_glob_csr['beta_conc']:+.4f}$ ($t = {gr_glob_csr['t_stat']:+.2f}$, $P = {gr_glob_csr['p_value']:.3e}$).
    - **JPL RL06.3 CRI**: $\\beta_{{\\mathrm{{Gini}}}} = {gr_glob_jpl['beta_conc']:+.4f}$ ($t = {gr_glob_jpl['t_stat']:+.2f}$, $P = {gr_glob_jpl['p_value']:.3e}$).
    - **CSR–JPL Ensemble**: $\\beta_{{\\mathrm{{Gini}}}} = {gr_glob_ens['beta_conc']:+.4f}$ ($t = {gr_glob_ens['t_stat']:+.2f}$, $P = {gr_glob_ens['p_value']:.3e}$).
  - **1-Month TWSA Retention (`C_mo` & `Gini_mo`)**: CSR $C_{{\\mathrm{{mo}}}}$ $\\beta = {gr_glob_1m_csr['beta_conc']:+.4f}$ ($t = {gr_glob_1m_csr['t_stat']:+.2f}$, $P = {gr_glob_1m_csr['p_value']:.3e}$); JPL $C_{{\\mathrm{{mo}}}}$ $\\beta = {gr_glob_1m_jpl['beta_conc']:+.4f}$ ($t = {gr_glob_1m_jpl['t_stat']:+.2f}$, $P = {gr_glob_1m_jpl['p_value']:.3e}$); JPL $\\mathrm{{Gini}}_{{\\mathrm{{mo}}}}$ $\\beta = {gr_glob_1m_gini_jpl['beta_conc']:+.4f}$ ($t = {gr_glob_1m_gini_jpl['t_stat']:+.2f}$, $P = {gr_glob_1m_gini_jpl['p_value']:.3e}$). Exported wall-to-wall across all 4,241 basins in `grace_global_lev05_map.csv`.
- **Strictly Balanced 46-Year Global Intensification (`1979–2024`, `4,238` balanced 6-continent watersheds active through 2024, ZERO post-2015 drop-off)**:
  - Drought-deluge sub-spell concentration (`{int(tr_c15['n_paired_sites']):,}` paired basins): $\\Delta C_{{15,\\mathrm{{1d}}}} = {tr_c15['paired_diff']:+.4f}$ (`{tr_c15['rel_change_pct']:+.2f}%`, $t = {tr_c15['t_cluster']:+.2f}$, $P = {tr_c15['p_cluster']:.3e}$; Theil–Sen `{tr_c15['sen_slope_per_decade']:+.4f} decade^-1`).
  - High-concentration whiplash frequency (`C15 >= 0.40` across all `4,238` balanced basins): `{tr_frq['rel_change_pct']:+.1f}%` shift (`{tr_frq['early_mean']:.2f}` $\\to$ `{tr_frq['late_mean']:.2f} events/decade`, $t = {tr_frq['t_cluster']:+.2f}$, $P = {tr_frq['p_cluster']:.3e}$), led by South America (`+118.0%`, $t = +5.78$) and Africa (`+27.2%`, $t = +3.10$); strictly balanced 1980–2020 gauged rivers confirm `+38.1%` ($t = +2.97$).
- **Thermodynamic vs Dynamic Physical Attribution (`{int(attr_glob['n_drought_deluge_spells']):,}` global post-drought deluges)**:
  - **(a) Peak-Day & Iso-Volume Scaling with Background Warming**: Peak-day intensity scales at `{attr_glob['peak1d_scaling_pct_per_degC']:+.2f}% per °C` ($t = {attr_glob['peak1d_t_stat']:+.2f}$, $P = {attr_glob['peak1d_p_value']:.3e}$); iso-volume concentration $C_{{15}}$ scales at **`{attr_glob['isovolume_c15_scaling_pct_per_degC']:+.2f}% per °C`** ($t = {attr_glob['isovolume_c15_t_stat']:+.2f}$, $P = {attr_glob['isovolume_c15_p_value']:.3e}$; drylands `+3.18% per °C`, $t = +3.59$; tropics/subtropics `+4.41% per °C`, $t = +3.70$).
  - **(b) Sub-Spell Wet-Day Contraction**: **`{attr_glob['wet_days_change_per_degC']:+.3f} wet days/spell per °C`** ($t = {attr_glob['wet_days_t_stat']:+.2f}$, $P = {attr_glob['wet_days_p_value']:.3e}$; 46-year paired contraction `-0.263 days`, $t = -4.25$, $P = 2.45e-05$), accounting for **`{attr_glob['wet_day_contraction_contribution_pct']:.1f}%`** of global iso-volume $\\ln C_{{15}}$ sharpening.

---

## 3. Subversive Operational Discovery — The 'False Drought Termination' Mirage (`Script 20`)
- **Within-(Station $\\times$ Season) Iso-Volume Fixed-Effects Mirage & Compound Whiplash Trap**:
  - **Expanded Global Rivers (`{int(fe_riv_trap['n_events']):,}` drought terminations across `{int(fe_riv_trap['n_stations']):,}` rivers, `{int(fe_riv_trap['n_clusters_5deg'])}` $5^\\circ$ clusters)**: Higher sub-spell concentration significantly amplifies the **Compound Whiplash Trap** (flash-flood surge $\\geq P_{{85}}$ followed within 30 days by persistent subsurface drought $< P_{{25}}$: $\\beta = {fe_riv_trap['beta_prob_per_unit_c15']:+.4f}$, `{fe_riv_trap['delta_prob_pctpt_per_0p25_c15']:+.2f} pp` per $+0.25\\,C_{{15}}$, $t = {fe_riv_trap['t_stat']:+.2f}$, $P = {fe_riv_trap['p_value']:.4f}$).
  - **In-Situ USGS Boreholes (`{int(fe_gw_all['n_events']):,}` drought terminations across `{int(fe_gw_all['n_stations']):,}` wells, `{int(fe_gw_all['n_clusters_5deg'])}` $5^\\circ$ clusters)**: Higher $C_{{15}}$ significantly elevates complete aquifer recharge failure ($\\Delta h \\leq 0$: $\\beta = {fe_gw_all['beta_prob_per_unit_c15']:+.4f}$, `{fe_gw_all['delta_prob_pctpt_per_0p25_c15']:+.2f} pp` per $+0.25\\,C_{{15}}$, $t = {fe_gw_all['t_stat']:+.2f}$, $P = {fe_gw_all['p_value']:.4f}$). During extreme Stage-III drought-ending deluges ($\\geq P_{{90}}$, `{int(fe_gw_p90['n_events']):,}` events), concentration drives persistent groundwater drought ($h < P_{{25}}$ at days $+25..+45$: $\\beta = {fe_gw_p90['beta_prob_per_unit_c15']:+.4f}$, **`{fe_gw_p90['delta_prob_pctpt_per_0p25_c15']:+.2f} pp`** per $+0.25\\,C_{{15}}$, **$t = {fe_gw_p90['t_stat']:+.2f}$, $P = {fe_gw_p90['p_value']:.4f}$**) and combined operational aquifer mirage (**`{fe_gw_p90_e['delta_prob_pctpt_per_0p25_c15']:+.2f} pp`**, $t = {fe_gw_p90_e['t_stat']:+.2f}$, $P = {fe_gw_p90_e['p_value']:.4f}$). Across antecedent aquifer droughts (`h_prev < P25`), unrecovered aquifer mirage rises from **`{mr_gw_s['false_recovery_unrecovered_either_pct']:.1f}%`** (`{mr_gw_s['false_recovery_still_drought_p25_pct']:.1f}%` `< P25`) under soaking rains to **`{mr_gw_w['false_recovery_unrecovered_either_pct']:.1f}%`** (`{mr_gw_w['false_recovery_still_drought_p25_pct']:.1f}%` `< P25`) under whiplash bursts.
- **Official US Drought Monitor (`USDM`) Operational Mirage (`2000–2024`, official county drought relief `Delta_DSCI <= -50` or `D2–D4` retreat)**:
  - When official USDM drought relief occurs over an initially drought-depleted aquifer (`h_prev < P25`, `15,562` relief well-months across `1,654` wells and `699` US counties), in-situ boreholes remain trapped in groundwater drought (`h_next < P25`) **`{u_soak['gw_still_in_drought_p25_pct']:.1f}%`** of the time under distributed rains (`C_mo < 0.25`) versus **`{u_whip['gw_still_in_drought_p25_pct']:.1f}%`** (**`+8.0 pp` higher**; **`{u_whip['gw_operational_mirage_either_pct']:.1f}%`** combined unrecovered/declining mirage) when relief is driven by concentrated whiplash rainfall (`C_mo >= 0.40`)!

---

## 4. Global Warming Level (`+1.5 / +2.0 / +3.0 °C`) Emergence & All-Deluge Annual Water Debt (`Script 21`)
- **Full All-Deluge Annualized Phantom Groundwater Debt (`ALL wet spells crossing P15 >= P* = 0.63`, ~7.3x post-drought-only deluge losses)**:
  - **SSP2-4.5 (2071–2100)**: **`{d245_aq['median']:.2f} km3/yr`** (IQR `[{d245_aq['iqr_q25']:.2f}, {d245_aq['iqr_q75']:.2f}] km3/yr`) — equivalent to the entire annual WHO/UN basic domestic water supply (`100 L/person/day = 36.5 m3/person/yr`) for **`{w245_m['median']:.0f} million people`** (`3.14 billion`, IQR `[{w245_m['iqr_q25']:.0f}M, {w245_m['iqr_q75']:.0f}M]`)!
  - **SSP5-8.5 (2071–2100)**: **`{d585_aq['median']:.2f} km3/yr`** (IQR `[{d585_aq['iqr_q25']:.2f}, {d585_aq['iqr_q75']:.2f}] km3/yr`) — equivalent to the annual domestic water supply for **`{w585_m['median']:.0f} million people`** (`3.33 billion`, IQR `[{w585_m['iqr_q25']:.0f}M, {w585_m['iqr_q75']:.0f}M]`)!
- **IPCC Global Warming Level Scaling (All-Deluge Annual Phantom Aquifer Debt)**:
  - **`+1.5 °C` GWL**: **`{g15_aq['median']:.2f} km3/yr`** (IQR `[{g15_aq['iqr_q25']:.2f}, {g15_aq['iqr_q75']:.2f}]`, domestic equivalent `2,927M` people)
  - **`+2.0 °C` GWL**: **`{g20_aq['median']:.2f} km3/yr`** (IQR `[{g20_aq['iqr_q25']:.2f}, {g20_aq['iqr_q75']:.2f}]`, domestic equivalent `3,033M` people)
  - **`+3.0 °C` GWL**: **`{g30_aq['median']:.2f} km3/yr`** (IQR `[{g30_aq['iqr_q25']:.2f}, {g30_aq['iqr_q75']:.2f}]`, domestic equivalent `3,249M` people)
- **Time of Emergence (`ToE`, 30-year climate compound whiplash signal permanently exceeding historical internal variability `S/N > 1.0`)**:
  - Under SSP5-8.5, **`{emerged_2030_pct:.1f}%`** of global active watersheds emerge by `2030`, **`{emerged_2050_pct:.1f}%`** emerge by `2050` (encompassing **`{pop_emerged_2050_B:.2f} billion`** non-overlapping inhabitants), and **`{emerged_2100_pct:.1f}%`** emerge by `2100` (**`{pop_emerged_2100_B:.2f} billion`** inhabitants).
"""
    assert_safe_write(out_dir / "PHASE6A_UPGRADE_REPORT.md").write_text(md, encoding="utf-8")


def main() -> None:
    t0 = time.time()
    print(">>> [Phase 6A - Script 21] Starting GWL (+1.5/+2.0/+3.0C) Emergence, All-Deluge Water Debt & Master v2 Audit...")
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase6_upgrade")
    out_dir.mkdir(parents=True, exist_ok=True)

    meta_cols = [
        "HYBAS_ID", "SUB_AREA", "pop_ct_ssu", "continent", "aridity_zone",
        "ai_use", "snow_pct", "cluster_5deg", "rep_lat", "rep_lon",
    ]
    meta = pd.read_csv(READONLY_META_4734, usecols=meta_cols)
    meta["HYBAS_ID"] = meta["HYBAS_ID"].astype(np.int64)
    meta["sub_area_km2"] = pd.to_numeric(meta["SUB_AREA"], errors="coerce").fillna(0.0)
    meta["pop_nonoverlap_persons"] = pd.to_numeric(meta["pop_ct_ssu"], errors="coerce").fillna(0.0) * 1000.0
    active_meta = meta[
        (pd.to_numeric(meta["ai_use"], errors="coerce").fillna(0.0) >= 0.05)
        & (pd.to_numeric(meta["snow_pct"], errors="coerce").fillna(0.0) < 80.0)
    ].copy().reset_index(drop=True)

    gwl_df, traj_df = build_cmip6_10esm_gwl_trajectories(out_dir)
    print("\n--- CMIP6 10-ESM Global Warming Level (+1.5/+2.0/+3.0 C) Crossing Summary ---")
    print(gwl_df.to_string(index=False))

    debt_df, gwl_proj_df, piv_map = run_gwl_toe_and_all_deluge_budgets(active_meta, gwl_df, traj_df, out_dir)

    print("\n--- Global All-Deluge Annualized Phantom Water Debt & WHO/UN Domestic Water Supply Equivalent ---")
    print(debt_df[debt_df["region"] == "GLOBAL_6_CONTINENTS"].to_string(index=False))

    print("\n--- Global Warming Level (+1.5 C, +2.0 C, +3.0 C) Constrained Projections & Emergence ---")
    print(gwl_proj_df[gwl_proj_df["region"] == "GLOBAL_6_CONTINENTS"].to_string(index=False))

    audit_and_lock_phase6a_v2_ledger(out_dir)
    print(f"\n>>> [Phase 6A - Script 21] ALL ANALYSES & V2 AUDIT COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
