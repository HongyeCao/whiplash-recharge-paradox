#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fast Local Incremental Extractor for Remaining Caravan v1.5 Gauges (1,200 -> 4,638)
Pipes local Caravan-nc.tar.xz through native `xz -dc` and writes sharded Parquet
exclusively inside /mnt/e/ncc_whiplash_paradox/data/raw/caravan_daily_4638/.
"""

from __future__ import annotations

import subprocess
import tarfile
import time
from pathlib import Path
from typing import List, Set

import netCDF4 as nc4
import numpy as np
import pandas as pd

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"Forbidden write inside protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"Write outside workspace forbidden: {res}")
    return res


def main() -> None:
    tar_xz_path = WORKSPACE_ROOT / "data" / "raw" / "Caravan-nc.tar.xz"
    if not tar_xz_path.is_file():
        raise FileNotFoundError(f"Archive not found: {tar_xz_path}")

    out_dir = assert_safe_write(WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638")
    meta_p = out_dir / "caravan_4638_meta_clean.csv"
    q_meta = pd.read_csv(meta_p)
    target_gauges: Set[str] = set(q_meta["gauge_id"].astype(str).str.strip())

    cached_ids: Set[str] = set()
    existing_parts = sorted(out_dir.glob("part_*.parquet"))
    for pp in existing_parts:
        cached_ids.update(pd.read_parquet(pp, columns=["gauge_id"])["gauge_id"].unique())

    print(f">>> Local archive : {tar_xz_path} ({tar_xz_path.stat().st_size / 1e9:.2f} GB)")
    print(f">>> Cached so far : {len(cached_ids):,} / {len(target_gauges):,} gauges")
    if len(cached_ids) >= len(target_gauges):
        print("[DONE] All 4,638 gauges are already cached!")
        return

    t0 = time.time()
    part_idx = len(existing_parts)
    batch_frames: List[pd.DataFrame] = []

    xz_proc = subprocess.Popen(
        ["xz", "-dc", str(tar_xz_path)],
        stdout=subprocess.PIPE,
        bufsize=8 * 1024 * 1024,
    )
    assert xz_proc.stdout is not None

    try:
        with tarfile.open(fileobj=xz_proc.stdout, mode="r|") as tf:
            for member in tf:
                if not member.isfile():
                    continue
                mname = member.name.replace(chr(92), "/")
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
                    t_val = (
                        np.ma.filled(ds.variables["temperature_2m_mean"][:], np.nan).astype(np.float32)
                        if "temperature_2m_mean" in vnames
                        else np.full_like(q_val, np.nan)
                    )

                valid_q = np.isfinite(q_val)
                if np.sum(valid_q) < 1000:
                    continue
                first_v = max(0, int(np.argmax(valid_q)) - 120)
                last_v = min(len(q_val), int(len(q_val) - np.argmax(valid_q[::-1])) + 35)

                batch_frames.append(pd.DataFrame({
                    "gauge_id": gid,
                    "date": dt_arr[first_v:last_v],
                    "q_mm_d": q_val[first_v:last_v],
                    "p_mm_d": p_val[first_v:last_v],
                    "t2m_c": t_val[first_v:last_v],
                }))
                cached_ids.add(gid)

                if len(batch_frames) >= 250:
                    part_p = assert_safe_write(out_dir / f"part_{part_idx:03d}.parquet")
                    pd.concat(batch_frames, ignore_index=True).to_parquet(part_p, index=False, compression="zstd")
                    batch_frames.clear()
                    part_idx += 1
                    print(f"    [Extracted] {len(cached_ids):,} / {len(target_gauges):,} gauges | {time.time() - t0:.1f}s")

                if len(cached_ids) >= len(target_gauges):
                    break
    except Exception as exc:
        if len(cached_ids) < len(target_gauges):
            raise exc
    finally:
        try:
            xz_proc.terminate()
            xz_proc.wait(timeout=5)
        except Exception:
            pass

    if batch_frames:
        part_p = assert_safe_write(out_dir / f"part_{part_idx:03d}.parquet")
        pd.concat(batch_frames, ignore_index=True).to_parquet(part_p, index=False, compression="zstd")
        batch_frames.clear()

    print(f"[COMPLETE] Cached {len(cached_ids):,} / {len(target_gauges):,} Caravan gauges in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
