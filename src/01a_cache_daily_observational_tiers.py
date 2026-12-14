#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 0.2a (v1.2 — Single-Connection Anti-429 Stream Edition):
Isolated Daily Observational Data Lake Builder
  - Tier 3: ResOpsUS 241 qualified dams daily storage/inflow/outflow (1 HTTP request via curl)
  - Tier 2: USGS NWIS daily boreholes (72019) + NOAA CPC 0.25° gauge daily precip (1999-2024)
  - Tier 1: Caravan v1.5 daily streamflow + precip + temperature (1 persistent auto-resuming HTTP stream)

STRICT ISOLATION:
  - /mnt/e/smm_drought_nc         : ZERO reads, ZERO writes.
  - /mnt/e/nw_green_blue_rewetting : READ-ONLY access strictly limited to non-biological physical station metadata CSVs.
  - All outputs 100% written inside /mnt/e/ncc_whiplash_paradox/data/raw/.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import netCDF4 as nc4
import numpy as np
import pandas as pd

# ==============================================================================
# 1. HARD ISOLATION GUARDRAILS
# ==============================================================================
WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
NW_READONLY_ROOT = Path("/mnt/e/nw_green_blue_rewetting").resolve()
FORBIDDEN_WRITE_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    NW_READONLY_ROOT,
]


def assert_safe_write_path(target: Path) -> Path:
    resolved = target.resolve()
    for protected in FORBIDDEN_WRITE_ROOTS:
        if resolved == protected or protected in resolved.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {resolved}")
    if not (resolved == WORKSPACE_ROOT or WORKSPACE_ROOT in resolved.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write path outside workspace: {resolved}")
    return resolved


def download_file_with_curl(urls: List[str], dest: Path, min_bytes: int = 100_000) -> Path:
    """Single-connection resumable download via curl with automatic 429 cooldown retry."""
    dest = assert_safe_write_path(dest)
    if dest.exists() and dest.stat().st_size >= min_bytes:
        return dest

    for url in urls:
        for attempt in range(5):
            cmd = [
                "curl", "-fSL", "--compressed",
                "--retry", "4", "--retry-delay", "5",
                "-A", "Mozilla/5.0 (ncc_whiplash_research/1.2)",
                "-C", "-", "-o", str(dest), url,
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0 and dest.exists() and dest.stat().st_size >= min_bytes:
                return dest
            err_txt = (res.stderr or "").lower()
            wait_s = 35 if "429" in err_txt else (5 * (attempt + 1))
            print(f"    [curl retry {attempt+1}/5] Waiting {wait_s}s ({res.stderr.strip()[:90]}) ...")
            time.sleep(wait_s)
    raise RuntimeError(f"Failed to download {dest.name} from {urls}")


# ==============================================================================
# 2. TIER 3: RESOPSUS 241 QUALIFIED DAMS (1 SINGLE HTTP DOWNLOAD -> LOCAL PARSE)
# ==============================================================================
RESOPS_URLS = [
    "https://zenodo.org/records/5893641/files/ResOpsUS.zip?download=1",
    "https://zenodo.org/api/records/5893641/files/ResOpsUS.zip/content",
]


def cache_tier3_resopsus(raw_root: Path) -> Path:
    out_dir = assert_safe_write_path(raw_root / "resopsus_daily")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_pq = assert_safe_write_path(out_dir / "resopsus_241_daily.parquet")
    out_meta = assert_safe_write_path(out_dir / "resopsus_241_meta.csv")

    src_meta_p = NW_READONLY_ROOT / "data" / "processed" / "resopsus_qualified_dams_meta.csv"
    meta_df = pd.read_csv(src_meta_p)
    id_col = [c for c in meta_df.columns if "dam_id" in c.lower() or c.lower() == "id"][0]
    target_ids: Set[str] = set(meta_df[id_col].astype(str).str.strip())
    meta_df.to_csv(out_meta, index=False)

    if out_pq.exists() and out_pq.stat().st_size > 1_000_000:
        print(f"[Tier 3 ResOpsUS] Already cached -> {out_pq} ({out_pq.stat().st_size / 1e6:.2f} MB)")
        return out_pq

    t0 = time.time()
    local_zip = assert_safe_write_path(out_dir / "ResOpsUS.zip")
    print(f"\n>>> [Tier 3] Downloading ResOpsUS.zip in 1 single connection -> {local_zip} ...")
    download_file_with_curl(RESOPS_URLS, local_zip, min_bytes=20_000_000)

    dfs: List[pd.DataFrame] = []
    seen_ids: Set[str] = set()
    with zipfile.ZipFile(local_zip, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            low = info.filename.replace("\\", "/").lower()
            base_name = Path(low).name
            if "__macosx" in low or base_name.startswith(".") or base_name.startswith("._"):
                continue
            if "time_series_all/" in low and base_name.endswith(".csv"):
                dam_id = Path(info.filename).stem.split("_")[-1].strip()
                if dam_id not in target_ids or dam_id in seen_ids:
                    continue
                raw_bytes = zf.read(info)
                if raw_bytes[:4] == b"\x00\x05\x16\x07":
                    continue
                seen_ids.add(dam_id)
                txt = raw_bytes.decode("utf-8", errors="replace")
                df = pd.read_csv(io.StringIO(txt), low_memory=False)
                cols_low = {c.strip().lower(): c for c in df.columns}
                d_col, s_col, i_col, o_col = (
                    cols_low.get("date"), cols_low.get("storage"),
                    cols_low.get("inflow"), cols_low.get("outflow")
                )
                if not (d_col and s_col and i_col and o_col):
                    continue
                sub = pd.DataFrame({
                    "dam_id": str(dam_id),
                    "date": pd.to_datetime(df[d_col], errors="coerce"),
                    "storage_mcm": pd.to_numeric(df[s_col], errors="coerce").astype(np.float32),
                    "inflow_mcm_d": (pd.to_numeric(df[i_col], errors="coerce") * 0.0864).astype(np.float32),
                    "outflow_mcm_d": (pd.to_numeric(df[o_col], errors="coerce") * 0.0864).astype(np.float32),
                }).dropna(subset=["date"])
                sub = sub[(sub["date"] >= "1980-01-01") & (sub["date"] <= "2024-12-31")]
                if not sub.empty:
                    dfs.append(sub)

    full_df = pd.concat(dfs, ignore_index=True).sort_values(["dam_id", "date"])
    chk = full_df.dropna(subset=["storage_mcm", "inflow_mcm_d", "outflow_mcm_d"]).copy()
    chk["dS"] = chk.groupby("dam_id")["storage_mcm"].diff()
    chk["net_io"] = chk["inflow_mcm_d"] - chk["outflow_mcm_d"]
    valid_chk = chk.dropna(subset=["dS", "net_io"])
    corr_mb = valid_chk["dS"].clip(-50, 50).corr(valid_chk["net_io"].clip(-50, 50))

    full_df.to_parquet(out_pq, index=False, compression="zstd")
    print(
        f"    [SAVED] {out_pq} | Dams={full_df['dam_id'].nunique()}/241 | Rows={len(full_df):,} "
        f"| Mass-balance corr(dS, I-O)={corr_mb:.3f} | {time.time() - t0:.1f}s"
    )
    return out_pq


# ==============================================================================
# 3. TIER 2: USGS IN-SITU BOREHOLES (72019) + NOAA CPC GAUGE PRECIP
# ==============================================================================
def load_clean_usgs_meta(out_meta_path: Path) -> pd.DataFrame:
    meta_p = NW_READONLY_ROOT / "data" / "processed" / "usgs_groundwater_boreholes_meta.csv"
    ev_p = NW_READONLY_ROOT / "data" / "processed" / "events_usgs_boreholes.csv"

    df_m = pd.read_csv(meta_p, dtype={"well_id": str})
    keep_ev_cols = [
        "well_id", "state_name", "lon", "lat", "well_class", "is_high_irrigation",
        "ai_oudin", "sand_pct", "slope_deg", "kar_pct", "mean_depth_m"
    ]
    if ev_p.exists():
        ev_cols_avail = pd.read_csv(ev_p, nrows=1).columns.tolist()
        use_c = [c for c in keep_ev_cols if c in ev_cols_avail]
        df_ev = pd.read_csv(ev_p, usecols=use_c, dtype={"well_id": str}).drop_duplicates("well_id")
        new_c = ["well_id"] + [c for c in df_ev.columns if c not in df_m.columns]
        if len(new_c) > 1:
            df_m = df_m.merge(df_ev[new_c], on="well_id", how="left")

    df_m["well_id"] = df_m["well_id"].astype(str).str.strip()
    df_m.to_csv(assert_safe_write_path(out_meta_path), index=False)
    return df_m


def fetch_cpc_conus_daily_precip_at_wells(meta_df: pd.DataFrame, out_dir: Path) -> Path:
    out_pq = assert_safe_write_path(out_dir / "cpc_conus_wells_daily_precip_1999_2024.parquet")
    if out_pq.exists() and out_pq.stat().st_size > 500_000:
        print(f"[Tier 2 CPC Precip] Already cached -> {out_pq} ({out_pq.stat().st_size / 1e6:.2f} MB)")
        return out_pq

    nc_cache_dir = assert_safe_write_path(out_dir / "cpc_nc_annual")
    nc_cache_dir.mkdir(parents=True, exist_ok=True)

    lat_cands = [c for c in meta_df.columns if c.lower() in ("lat", "dec_lat_va", "latitude") or c.lower().endswith("_lat")]
    lon_cands = [c for c in meta_df.columns if c.lower() in ("lon", "dec_long_va", "dec_lon_va", "longitude") or c.lower().endswith("_lon")]
    lat_col, lon_col = lat_cands[0], lon_cands[0]

    wells = meta_df[["well_id", lat_col, lon_col]].dropna().drop_duplicates("well_id").copy()
    well_ids = wells["well_id"].values
    w_lats = pd.to_numeric(wells[lat_col], errors="coerce").values
    raw_lons = pd.to_numeric(wells[lon_col], errors="coerce").values
    valid_coord = np.isfinite(w_lats) & np.isfinite(raw_lons)
    well_ids, w_lats, raw_lons = well_ids[valid_coord], w_lats[valid_coord], raw_lons[valid_coord]
    w_lons_360 = np.where(raw_lons < 0.0, raw_lons + 360.0, raw_lons)

    print(f"\n>>> [Tier 2 Met] Fetching NOAA CPC Gauge Daily Precip (1999–2024) for {len(well_ids)} wells ...")
    years = list(range(1999, 2025))

    def download_year(yr: int) -> Path:
        local_nc = assert_safe_write_path(nc_cache_dir / f"cpc_precip_{yr}.nc")
        urls = [
            f"https://downloads.psl.noaa.gov/Datasets/cpc_us_precip/precip.V1.0.{yr}.nc",
            f"https://downloads.psl.noaa.gov/Datasets/cpc_us_precip/RT/precip.V1.0.{yr}.nc",
            f"https://downloads.psl.noaa.gov/Datasets/cpc_global_precip/precip.{yr}.nc",
        ]
        return download_file_with_curl(urls, local_nc, min_bytes=200_000)

    with ThreadPoolExecutor(max_workers=4) as ex:
        nc_files = list(ex.map(download_year, years))

    annual_frames: List[pd.DataFrame] = []
    for ncp in sorted(nc_files):
        with nc4.Dataset(ncp, "r") as ds:
            lats = np.asarray(ds.variables["lat"][:], dtype=np.float64)
            lons = np.asarray(ds.variables["lon"][:], dtype=np.float64)
            t_var = ds.variables["time"]
            dates = nc4.num2date(t_var[:], units=t_var.units)
            dt_idx = pd.to_datetime([f"{d.year:04d}-{d.month:02d}-{d.day:02d}" for d in dates])

            target_lons = w_lons_360 if np.nanmax(lons) > 185.0 else raw_lons
            lat_idx = np.abs(lats[None, :] - w_lats[:, None]).argmin(axis=1)
            lon_idx = np.abs(lons[None, :] - target_lons[:, None]).argmin(axis=1)

            pr_raw = ds.variables["precip"][:]
            pr_arr = np.ma.filled(pr_raw, np.nan).astype(np.float32)
            pr_arr[(pr_arr < 0.0) | (pr_arr > 2000.0)] = np.nan

            well_pr = pr_arr[:, lat_idx, lon_idx]
            df_yr = pd.DataFrame(well_pr, index=dt_idx, columns=well_ids)
            df_long = df_yr.reset_index().melt(id_vars="index", var_name="well_id", value_name="p_cpc_mm")
            df_long = df_long.rename(columns={"index": "date"})
            annual_frames.append(df_long)

    full_p = pd.concat(annual_frames, ignore_index=True).sort_values(["well_id", "date"])
    full_p.to_parquet(out_pq, index=False, compression="zstd")
    print(f"    [SAVED] {out_pq} | Wells={full_p['well_id'].nunique()} | Rows={len(full_p):,}")
    return out_pq


def fetch_usgs_nwis_daily_72019(meta_df: pd.DataFrame, out_dir: Path, workers: int = 6) -> Path:
    out_pq = assert_safe_write_path(out_dir / "usgs_boreholes_daily_72019.parquet")
    if out_pq.exists() and out_pq.stat().st_size > 1_000_000:
        print(f"[Tier 2 USGS 72019] Already cached -> {out_pq} ({out_pq.stat().st_size / 1e6:.2f} MB)")
        return out_pq

    raw_ids = meta_df["well_id"].astype(str).str.strip().unique().tolist()
    canon_map: Dict[str, str] = {}
    query_sites: List[str] = []
    for wid in raw_ids:
        digits = wid.lstrip("0") or "0"
        canon_map[digits] = wid
        query_sites.append(wid)
        if len(wid) == 7 or (8 < len(wid) < 15 and not wid.startswith("0")):
            padded = wid.zfill(8) if len(wid) == 7 else wid.zfill(15)
            query_sites.append(padded)
    query_sites = sorted(set(query_sites))

    batches = [query_sites[i : i + 60] for i in range(0, len(query_sites), 60)]
    print(f"\n>>> [Tier 2 GW] Streaming USGS NWIS daily 72019 across {len(raw_ids)} boreholes ({len(batches)} batches) ...")
    t0 = time.time()

    def fetch_batch(batch_sites: List[str]) -> List[Tuple[str, str, float]]:
        url = (
            "https://waterservices.usgs.gov/nwis/dv/?format=rdb"
            f"&sites={','.join(batch_sites)}"
            "&parameterCd=72019&statCd=00001,00002,00003,00008"
            "&startDT=1999-01-01&endDT=2024-12-31"
        )
        for attempt in range(4):
            res = subprocess.run(
                ["curl", "-sS", "--compressed", "--max-time", "90", url],
                capture_output=True, text=True, errors="replace"
            )
            if res.returncode == 0 and res.stdout and "HTTP Status 429" not in res.stdout:
                break
            time.sleep(2.5 * (attempt + 1))
        else:
            return []

        rows_out: List[Tuple[str, str, float]] = []
        col_names: List[str] = []
        val_cols: List[int] = []
        site_idx, dt_idx = -1, -1

        for line in res.stdout.splitlines():
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if parts[0] == "agency_cd":
                col_names = parts
                val_cols = []
                site_idx = col_names.index("site_no") if "site_no" in col_names else 1
                dt_idx = col_names.index("datetime") if "datetime" in col_names else 2
                for stat_s in ("_72019_00003", "_72019_00008", "_72019_00001", "_72019_00002"):
                    for j, cn in enumerate(col_names):
                        if cn.endswith(stat_s) and j not in val_cols:
                            val_cols.append(j)
                continue
            if not col_names or parts[0].startswith("5s") or not val_cols or len(parts) <= max(site_idx, dt_idx):
                continue

            raw_site = parts[site_idx].strip()
            canon_id = canon_map.get(raw_site.lstrip("0") or "0")
            if canon_id is None:
                continue
            dt_str = parts[dt_idx].strip()
            val_ft = np.nan
            for vc in val_cols:
                if vc < len(parts) and parts[vc].strip():
                    try:
                        val_ft = float(parts[vc].strip())
                        break
                    except ValueError:
                        continue
            if np.isfinite(val_ft) and -50.0 < val_ft < 3000.0:
                rows_out.append((canon_id, dt_str, val_ft))
        return rows_out

    all_records: List[Tuple[str, str, float]] = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(fetch_batch, b) for b in batches]
        for idx, fut in enumerate(as_completed(futs), 1):
            all_records.extend(fut.result())
            if idx % 10 == 0 or idx == len(batches):
                print(f"    Fetched {idx}/{len(batches)} USGS batches | Daily observations={len(all_records):,}")

    gw_df = pd.DataFrame(all_records, columns=["well_id", "date", "dtw_ft"])
    gw_df["date"] = pd.to_datetime(gw_df["date"], errors="coerce")
    gw_df = gw_df.dropna().drop_duplicates(["well_id", "date"]).sort_values(["well_id", "date"])
    gw_df["depth_below_surface_m"] = (gw_df["dtw_ft"] * 0.3048).astype(np.float32)
    gw_df["head_rel_m"] = (-gw_df["depth_below_surface_m"]).astype(np.float32)
    gw_df = gw_df.drop(columns=["dtw_ft"])

    gw_df.to_parquet(out_pq, index=False, compression="zstd")
    print(f"    [SAVED] {out_pq} | Wells={gw_df['well_id'].nunique()} | Rows={len(gw_df):,} | {time.time() - t0:.1f}s")
    return out_pq


# ==============================================================================
# 4. TIER 1: CARAVAN v1.5 SINGLE-CONNECTION AUTO-RESUMING HTTP STREAM
# ==============================================================================
CARAVAN_URLS = [
    "https://zenodo.org/records/14673536/files/Caravan-nc.tar.xz?download=1",
    "https://zenodo.org/records/10968468/files/Caravan-nc.tar.xz?download=1",
]


class HTTPContinuousStream(io.RawIOBase):
    """
    Opens ONE persistent sequential HTTP connection (zero rate-limit pressure!).
    If a mid-stream network glitch drops the TCP socket, transparently re-opens
    from exact byte offset `self.bytes_delivered` with Retry-After support.
    """

    def __init__(self, urls: List[str]):
        self.urls = urls
        self.url_idx = 0
        self.bytes_delivered = 0
        self.total_size = 17_030_000_000
        self.resp: Optional[Any] = None
        self._open_connection()

    def _open_connection(self) -> None:
        if self.resp is not None:
            try:
                self.resp.close()
            except Exception:
                pass
            self.resp = None

        for attempt in range(8):
            url = self.urls[self.url_idx % len(self.urls)]
            headers = {"User-Agent": "Mozilla/5.0 (ncc_whiplash_research/1.2)"}
            if self.bytes_delivered > 0:
                headers["Range"] = f"bytes={self.bytes_delivered}-"
            try:
                req = urllib.request.Request(url, headers=headers)
                resp = urllib.request.urlopen(req, timeout=60)
                if self.bytes_delivered == 0:
                    cl = resp.headers.get("Content-Length")
                    if cl and cl.isdigit():
                        self.total_size = int(cl)
                self.resp = resp
                return
            except urllib.error.HTTPError as he:
                if he.code == 429:
                    ra = he.headers.get("Retry-After")
                    wait_s = int(ra) + 3 if (ra and ra.isdigit()) else 35
                    print(f"    [Zenodo 429 cooldown] Sleeping {wait_s}s before single-stream connect ...")
                    time.sleep(wait_s)
                else:
                    self.url_idx += 1
                    time.sleep(4 * (attempt + 1))
            except Exception as exc:
                print(f"    [Stream reconnect {attempt+1}/8 at {self.bytes_delivered/1e6:.1f} MB]: {exc}")
                time.sleep(4 * (attempt + 1))
        raise RuntimeError("Could not establish persistent HTTP stream to Zenodo Caravan archive.")

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        if size == 0:
            return b""
        want = 262_144 if size < 0 else size
        for _ in range(8):
            if self.resp is None:
                self._open_connection()
            try:
                chunk = self.resp.read(want)
                if chunk:
                    self.bytes_delivered += len(chunk)
                    return chunk
                # Clean EOF check
                if self.bytes_delivered >= self.total_size - 1024:
                    return b""
                self._open_connection()
            except Exception:
                self._open_connection()
        raise RuntimeError(f"Stream interrupted permanently at byte {self.bytes_delivered}")

    def close(self) -> None:
        if self.resp is not None:
            try:
                self.resp.close()
            except Exception:
                pass
            self.resp = None
        super().close()


def check_local_sibling_caravan() -> Optional[Path]:
    for folder in [Path("/mnt/e/ResearchData"), Path("/mnt/e/global_ecohydro_recovery"),
                   Path.home() / "datasets", Path.home() / "datasets_raw"]:
        if not folder.exists():
            continue
        for cand in folder.rglob("*Caravan*nc*.tar*"):
            if cand.is_file() and cand.stat().st_size > 1_000_000_000:
                return cand
    return None


def cache_tier1_caravan(raw_root: Path, max_gauges: int = 0) -> Path:
    out_dir = assert_safe_write_path(raw_root / "caravan_daily_4638")
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_out = assert_safe_write_path(out_dir / "caravan_4638_meta_clean.csv")

    q_meta = pd.read_csv(NW_READONLY_ROOT / "data" / "raw" / "caravan" / "caravan_qualified_gauges_meta.csv")
    ev_p = NW_READONLY_ROOT / "data" / "processed" / "events_panel_a_caravan.csv"
    if ev_p.exists():
        ev_sub = pd.read_csv(
            ev_p,
            usecols=["basin_id", "basin_class", "aridity_zone", "ai_oudin", "dor_pct", "ire_pct", "kar_pct", "slope_deg"],
        ).drop_duplicates("basin_id")
        q_meta = q_meta.merge(ev_sub, left_on="gauge_id", right_on="basin_id", how="left")

    soil_frames = []
    attr_root = NW_READONLY_ROOT / "data" / "raw" / "caravan" / "attributes"
    for csv_p in sorted(attr_root.glob("*/attributes_hydroatlas_*.csv")):
        hdr = pd.read_csv(csv_p, nrows=1).columns.tolist()
        scols = ["gauge_id"] + [c for c in hdr if any(k in c.lower() for k in ("cly_pc", "snd_pc", "slt_pc", "kar_pc"))]
        if len(scols) > 1:
            soil_frames.append(pd.read_csv(csv_p, usecols=scols))
    if soil_frames:
        soil_df = pd.concat(soil_frames, ignore_index=True).drop_duplicates("gauge_id")
        q_meta = q_meta.merge(soil_df, on="gauge_id", how="left")

    q_meta.to_csv(meta_out, index=False)
    target_gauges: Set[str] = set(q_meta["gauge_id"].astype(str).str.strip())

    cached_ids: Set[str] = set()
    existing_parts = sorted(out_dir.glob("part_*.parquet"))
    for pp in existing_parts:
        s_ids = pd.read_parquet(pp, columns=["gauge_id"])["gauge_id"].unique()
        cached_ids.update(s_ids)

    goal_n = min(max_gauges, len(target_gauges)) if max_gauges > 0 else len(target_gauges)
    if len(cached_ids) >= goal_n:
        print(f"[Tier 1 Caravan] Already cached {len(cached_ids):,}/{goal_n:,} gauges in {out_dir}")
        return out_dir

    local_tar = check_local_sibling_caravan()
    part_idx = len(existing_parts)
    batch_frames: List[pd.DataFrame] = []
    t0 = time.time()

    if local_tar is not None:
        print(f"\n>>> [Tier 1] Reading local Caravan archive read-only: {local_tar} ...")
        stream_ctx: Any = open(local_tar, "rb")
        is_remote = False
    else:
        print(
            f"\n>>> [Tier 1] Opening 1 persistent HTTP stream to Zenodo Caravan v1.5 "
            f"(target={goal_n:,} gauges; already cached={len(cached_ids):,}) ..."
        )
        stream_ctx = HTTPContinuousStream(CARAVAN_URLS)
        is_remote = True

    try:
        with tarfile.open(fileobj=stream_ctx, mode="r|xz") as tf:
            for member in tf:
                if not member.isfile():
                    continue
                mname = member.name.replace("\\", "/")
                bname = Path(mname).name
                if bname.startswith(".") or bname.startswith("._") or not bname.endswith(".nc"):
                    continue
                if "timeseries/netcdf/" not in mname:
                    continue
                gid = Path(bname).stem
                if gid not in target_gauges or gid in cached_ids:
                    continue

                fobj = tf.extractfile(member)
                if fobj is None:
                    continue
                raw_nc = fobj.read()
                if raw_nc[:4] == b"\x00\x05\x16\x07":
                    continue

                with nc4.Dataset(f"{gid}.nc", mode="r", memory=raw_nc) as ds:
                    vnames = set(ds.variables.keys())
                    if "streamflow" not in vnames or "total_precipitation_sum" not in vnames:
                        continue
                    t_var = ds.variables["date"] if "date" in vnames else ds.variables["time"]
                    dates = nc4.num2date(t_var[:], units=t_var.units)
                    dt_arr = pd.to_datetime([f"{d.year:04d}-{d.month:02d}-{d.day:02d}" for d in dates])

                    q_val = np.ma.filled(ds.variables["streamflow"][:], np.nan).astype(np.float32)
                    p_val = np.ma.filled(ds.variables["total_precipitation_sum"][:], np.nan).astype(np.float32)
                    if "temperature_2m_mean" in vnames:
                        t_val = np.ma.filled(ds.variables["temperature_2m_mean"][:], np.nan).astype(np.float32)
                    else:
                        t_val = np.full_like(q_val, np.nan)

                valid_q = np.isfinite(q_val)
                if np.sum(valid_q) < 1000:
                    continue
                first_v = max(0, int(np.argmax(valid_q)) - 120)
                last_v = min(len(q_val), int(len(q_val) - np.argmax(valid_q[::-1])) + 35)

                gdf = pd.DataFrame({
                    "gauge_id": gid,
                    "date": dt_arr[first_v:last_v],
                    "q_mm_d": q_val[first_v:last_v],
                    "p_mm_d": p_val[first_v:last_v],
                    "t2m_c": t_val[first_v:last_v],
                })
                batch_frames.append(gdf)
                cached_ids.add(gid)

                if len(batch_frames) >= 250:
                    part_p = assert_safe_write_path(out_dir / f"part_{part_idx:03d}.parquet")
                    pd.concat(batch_frames, ignore_index=True).to_parquet(part_p, index=False, compression="zstd")
                    batch_frames.clear()
                    part_idx += 1
                    elapsed = time.time() - t0
                    dl_gb = (stream_ctx.bytes_delivered / 1e9) if is_remote else 0.0
                    tot_gb = (stream_ctx.total_size / 1e9) if is_remote else 0.0
                    spd = (stream_ctx.bytes_delivered / 1e6 / max(elapsed, 1.0)) if is_remote else 0.0
                    print(
                        f"    [Checkpoint] Cached {len(cached_ids):,}/{goal_n:,} gauges "
                        f"| Streamed {dl_gb:.2f}/{tot_gb:.2f} GB ({spd:.1f} MB/s) | {elapsed:.0f}s"
                    )

                if len(cached_ids) >= goal_n:
                    break
    finally:
        stream_ctx.close()

    if batch_frames:
        part_p = assert_safe_write_path(out_dir / f"part_{part_idx:03d}.parquet")
        pd.concat(batch_frames, ignore_index=True).to_parquet(part_p, index=False, compression="zstd")
        batch_frames.clear()

    print(f"    [DONE Tier 1] Total cached Caravan gauges: {len(cached_ids):,} in {out_dir} ({time.time() - t0:.1f}s)")
    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Cache isolated daily Parquet panels for Tier 1, 2, 3")
    parser.add_argument("--tiers", type=int, nargs="+", default=[3, 2, 1], choices=[1, 2, 3])
    parser.add_argument("--caravan-max-gauges", type=int, default=0)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    raw_root = assert_safe_write_path(WORKSPACE_ROOT / "data" / "raw")
    raw_root.mkdir(parents=True, exist_ok=True)

    if 3 in args.tiers:
        cache_tier3_resopsus(raw_root)

    if 2 in args.tiers:
        usgs_dir = assert_safe_write_path(raw_root / "usgs_gw_daily")
        usgs_dir.mkdir(parents=True, exist_ok=True)
        u_meta = load_clean_usgs_meta(usgs_dir / "usgs_boreholes_meta_clean.csv")
        fetch_cpc_conus_daily_precip_at_wells(u_meta, usgs_dir)
        fetch_usgs_nwis_daily_72019(u_meta, usgs_dir, workers=min(6, args.workers))

    if 1 in args.tiers:
        cache_tier1_caravan(raw_root, max_gauges=args.caravan_max_gauges)


if __name__ == "__main__":
    main()