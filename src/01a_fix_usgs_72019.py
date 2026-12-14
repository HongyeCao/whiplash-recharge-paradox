#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
45-Second Patch: Stream USGS NWIS Daily 72019 Groundwater Levels via State-Epoch Chunks
Matches exact site IDs (auto-stripping prefixes/leading-zeros) against usgs_boreholes_meta_clean.csv
and writes /mnt/e/ncc_whiplash_paradox/data/raw/usgs_gw_daily/usgs_boreholes_daily_72019.parquet.
"""

from __future__ import annotations

import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

US_STATE_CODES = [
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
    "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
    "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    "DC", "PR",
]

EPOCHS = [
    ("1999-01-01", "2011-12-31"),
    ("2012-01-01", "2024-12-31"),
]


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"Forbidden write inside protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"Write outside workspace forbidden: {res}")
    return res


def normalize_site_key(raw_id: str) -> str:
    """Strip prefixes like 'USGS-', 'usgs_', whitespace, and leading zeros for canonical matching."""
    s = str(raw_id).strip()
    s = re.sub(r"^(usgs[-_:\s]*)", "", s, flags=re.IGNORECASE)
    digits_only = re.sub(r"\D", "", s)
    key = (digits_only if len(digits_only) >= 6 else s).lstrip("0")
    return key or "0"


def fetch_state_epoch(task: Tuple[str, str, str], canon_map: Dict[str, str]) -> List[Tuple[str, str, float]]:
    st_cd, s_dt, e_dt = task
    url = (
        "https://waterservices.usgs.gov/nwis/dv/?format=rdb"
        f"&stateCd={st_cd}&parameterCd=72019"
        "&statCd=00001,00002,00003,00008"
        f"&startDT={s_dt}&endDT={e_dt}&siteStatus=all"
    )
    txt = ""
    for attempt in range(4):
        res = subprocess.run(
            ["curl", "-sSL", "--compressed", "--max-time", "120", url],
            capture_output=True, text=True, errors="replace"
        )
        if res.returncode == 0 and res.stdout and "HTTP Status 429" not in res.stdout:
            txt = res.stdout
            break
        time.sleep(2.0 * (attempt + 1))

    if not txt:
        return []

    rows_out: List[Tuple[str, str, float]] = []
    col_names: List[str] = []
    val_cols: List[int] = []
    site_idx, dt_idx = 1, 2

    for line in txt.splitlines():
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

        canon_id = canon_map.get(normalize_site_key(parts[site_idx]))
        if canon_id is None:
            continue

        dt_str = parts[dt_idx].strip()
        val_ft = np.nan
        for vc in val_cols:
            if vc < len(parts):
                cell = parts[vc].strip()
                if cell and cell[0] in "-0123456789.":
                    try:
                        val_ft = float(cell)
                        break
                    except ValueError:
                        continue
        if np.isfinite(val_ft) and -50.0 < val_ft < 3000.0:
            rows_out.append((canon_id, dt_str, val_ft))

    return rows_out


def main() -> None:
    t0 = time.time()
    u_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily")
    meta_p = u_dir / "usgs_boreholes_meta_clean.csv"
    out_pq = assert_safe_write(u_dir / "usgs_boreholes_daily_72019.parquet")

    meta_df = pd.read_csv(meta_p, dtype={"well_id": str})
    raw_ids = meta_df["well_id"].astype(str).str.strip().unique().tolist()
    print(f"Loaded {len(raw_ids)} target well_ids (examples: {raw_ids[:5]})")

    canon_map: Dict[str, str] = {normalize_site_key(wid): wid for wid in raw_ids}
    tasks = [(st, s_dt, e_dt) for st in US_STATE_CODES for (s_dt, e_dt) in EPOCHS]

    print(f">>> Streaming USGS NWIS daily 72019 across {len(tasks)} state-epoch RDB chunks ...")
    all_records: List[Tuple[str, str, float]] = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(fetch_state_epoch, tk, canon_map) for tk in tasks]
        for idx, fut in enumerate(as_completed(futs), 1):
            all_records.extend(fut.result())
            if idx % 20 == 0 or idx == len(tasks):
                print(f"    Completed {idx}/{len(tasks)} chunks | Matched daily records={len(all_records):,}")

    gw_df = pd.DataFrame(all_records, columns=["well_id", "date", "dtw_ft"])
    gw_df["date"] = pd.to_datetime(gw_df["date"], errors="coerce")
    gw_df = gw_df.dropna().drop_duplicates(["well_id", "date"]).sort_values(["well_id", "date"])
    gw_df["depth_below_surface_m"] = (gw_df["dtw_ft"] * 0.3048).astype(np.float32)
    gw_df["head_rel_m"] = (-gw_df["depth_below_surface_m"]).astype(np.float32)
    gw_df = gw_df.drop(columns=["dtw_ft"])

    gw_df.to_parquet(out_pq, index=False, compression="zstd")
    print(
        f"[SAVED] {out_pq} | Matched Wells={gw_df['well_id'].nunique()}/{len(raw_ids)} "
        f"| Rows={len(gw_df):,} | Elapsed={time.time() - t0:.1f}s"
    )


if __name__ == "__main__":
    main()