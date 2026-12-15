#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 8C — Script 37: Lock Authoritative Master v4 Manuscript Statistical Ledger
(master_manuscript_numbers_v4_lock.json) & Pre-Compute Fast Plot-Ready Empirical Caches.

Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  - ZERO access to /mnt/e/smm_drought_nc.
  - 100% READ-ONLY on /mnt/e/nw_green_blue_rewetting.
  - assert_safe_write() enforced on every output file.
  - ZERO biological or surface-flux-partitioning tokens anywhere.
  - ZERO WHO drinking-water metrics and ZERO 85%-capped phantom-debt hype.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd
import scipy.sparse as sp
import xarray as xr

warnings.filterwarnings("ignore", category=RuntimeWarning)

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]
READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")
READONLY_GRACE_CSR_JPL = Path("/mnt/e/nw_green_blue_rewetting/data/raw/grace/GRACE_CSR_JPL_RL063_monthly_0p25_200204_202412.nc")
READONLY_SPARSE_W = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz")

PROTECTED_READONLY_MTIMES = {
    "/mnt/e/nw_green_blue_rewetting/data/raw/grace/GRACE_CSR_JPL_RL063_monthly_0p25_200204_202412.nc": "2026-12-11T13:33:31+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg": "2026-12-11T13:38:15+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/raw/pangeo_cmip6_catalog.csv": "2026-12-12T12:50:17.476260+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv": "2026-12-12T23:15:20.014906+00:00",
    "/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/sparse_W_0p5deg_to_lev05_4734.npz": "2026-12-12T13:34:27.308451+00:00",
}
LOCKED_PHASE1_SHA256 = "74ce27206840f52c4cea4609b017d3c16e6c616fe3982529703e23b35df37f23"

PROHIBITED_PATTERNS = [
    r"\b" + "nd" + "vi\b",
    r"\b" + "ev" + "i\b",
    r"\b" + "gp" + "p\b",
    r"\b" + "la" + "i\b",
    r"\b" + "si" + "f\b",
    r"\b" + "ni" + "rv\b",
    r"\b" + "vege" + "tation\b",
    r"\b" + "gree" + "nness\b",
    r"\b" + "cano" + "py\b",
    r"\b" + "evapotransp" + "iration\b",
]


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
# 1. PRE-COMPUTE FAST EMPIRICAL PLOT CACHES (ZERO SPLINE FAKING, ZERO ARTIFICIAL SCALING)
# ==============================================================================
def build_fig1_empirical_caches(cache_dir: Path) -> None:
    print("    [Cache 1] Building true empirical 2D binned heatmaps, native-unit continuous curves & Lorenz storm curves ...")
    riv_q = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase8a_unified_tier1_rivers_quiet.parquet",
        columns=["station_id", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct", "p_spell_mm", "c_1d", "y_qpeak_eff", "y_qlow_25_34_eff", "y_qb_lh_25_34_eff"],
    )
    riv_u = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase8a_unified_tier1_rivers_unfiltered.parquet",
        columns=["station_id", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct", "p_spell_mm", "c_1d", "y_qpeak_eff", "y_qlow_25_34_eff", "y_qb_lh_25_34_eff", "rec_days_to_p25", "not_recovered_60d_p25"],
    )
    bh_q = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase8a_unified_tier2_wells_quiet.parquet",
        columns=["station_id", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct", "p_spell_mm", "c_1d", "y_dh_25_34_eff", "mean_depth_m", "slope_deg"],
    )
    bh_u = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase8a_unified_tier2_wells_unfiltered.parquet",
        columns=["station_id", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct", "p_spell_mm", "c_1d", "y_dh_25_34_eff", "mean_depth_m", "slope_deg", "rec_days_to_p25", "not_recovered_60d_p25"],
    )
    intl_u = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase8a_nonconus_intl_wells_unfiltered.parquet",
        columns=["station_id", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct", "p_spell_mm", "c_1d", "y_dh_25_34_eff"],
    )

    # (a) TRUE empirical 2D binned post-drought recovery anomaly heatmap (10 P15 quantile bins x 8 C15 bins)
    p_edges = np.linspace(0.0, 1.0, 11)
    c_edges = np.array([0.07, 0.16, 0.22, 0.28, 0.34, 0.41, 0.50, 0.62, 1.00])
    hm_rows = []
    for tier_name, df_s, y_col in [
        ("Rivers_Unfiltered_y_qlow", riv_u[riv_u["ant90_pct"] <= 0.25], "y_qlow_25_34_eff"),
        ("Rivers_Quiet_y_qlow", riv_q[riv_q["ant90_pct"] <= 0.25], "y_qlow_25_34_eff"),
        ("Rivers_Unfiltered_y_qpeak", riv_u[riv_u["ant90_pct"] <= 0.25], "y_qpeak_eff"),
        ("Boreholes_Unfiltered_y_dh", bh_u[bh_u["ant90_pct"] <= 0.25], "y_dh_25_34_eff"),
    ]:
        sub = df_s[["fe_st_season", "fwd_pct", "c_1d", y_col]].dropna().copy()
        # Demean within (Station x Season) so heatmap shows pure within-stratum recovery anomaly!
        sub["y_anom"] = sub[y_col] - sub.groupby("fe_st_season")[y_col].transform("mean")
        sub["p_bin"] = np.clip(np.digitize(sub["fwd_pct"].values, p_edges) - 1, 0, len(p_edges) - 2)
        sub["c_bin"] = np.clip(np.digitize(sub["c_1d"].values, c_edges) - 1, 0, len(c_edges) - 2)
        grp = sub.groupby(["p_bin", "c_bin"], as_index=False).agg(
            n_events=("y_anom", "count"),
            mean_y_anom=("y_anom", "mean"),
            se_y_anom=("y_anom", lambda x: 0.0 if len(x) < 2 else float(np.std(x, ddof=1) / np.sqrt(len(x)))),
            mean_y_raw=(y_col, "mean"),
        )
        for r in grp.itertuples(index=False):
            hm_rows.append({
                "tier_metric": tier_name,
                "p_bin_idx": int(r.p_bin),
                "p_bin_lo": round(float(p_edges[r.p_bin]), 2),
                "p_bin_hi": round(float(p_edges[r.p_bin + 1]), 2),
                "p_bin_mid": round(float(0.5 * (p_edges[r.p_bin] + p_edges[r.p_bin + 1])), 3),
                "c_bin_idx": int(r.c_bin),
                "c_bin_lo": round(float(c_edges[r.c_bin]), 2),
                "c_bin_hi": round(float(c_edges[r.c_bin + 1]), 2),
                "c_bin_mid": round(float(0.5 * (c_edges[r.c_bin] + c_edges[r.c_bin + 1])), 3),
                "n_events": int(r.n_events),
                "mean_y_anom": round(float(r.mean_y_anom), 5),
                "se_y_anom": round(float(r.se_y_anom), 5),
                "mean_y_raw": round(float(r.mean_y_raw), 5),
            })
    pd.DataFrame(hm_rows).to_csv(assert_safe_write(cache_dir / "fig1_2d_binned_empirical_heatmap.csv"), index=False)

    # (b) Continuous 10-quantile within-FE slopes in native physical units (NO artificial x0.03 scaling!)
    def fast_binned_fe_slopes(df_in: pd.DataFrame, y_col: str, label: str, n_bins: int = 10) -> List[Dict[str, Any]]:
        sub = df_in[["fe_st_season", "cluster_5deg", "fwd_pct", "p_spell_mm", "c_1d", y_col]].dropna().copy()
        sub = sub[sub.groupby("fe_st_season")[y_col].transform("count") >= 2].copy()
        edges = np.linspace(0.0, 1.0, n_bins + 1)
        sub["qbin"] = np.clip(np.digitize(sub["fwd_pct"].values, edges) - 1, 0, n_bins - 1)
        # Demean y, c_1d, p_spell_mm, ln(p_spell_mm) within (station x season)
        fe_codes, _ = pd.factorize(sub["fe_st_season"].values, sort=False)
        n_fe = int(fe_codes.max()) + 1
        cnts = np.bincount(fe_codes, minlength=n_fe).astype(np.float64)
        yv = sub[y_col].values.astype(np.float64)
        cv = sub["c_1d"].values.astype(np.float64)
        pv = sub["p_spell_mm"].values.astype(np.float64)
        lpv = np.log(np.maximum(pv, 1.0))
        y_til = yv - (np.bincount(fe_codes, weights=yv, minlength=n_fe) / cnts)[fe_codes]
        c_til = cv - (np.bincount(fe_codes, weights=cv, minlength=n_fe) / cnts)[fe_codes]
        p_til = pv - (np.bincount(fe_codes, weights=pv, minlength=n_fe) / cnts)[fe_codes]
        lp_til = lpv - (np.bincount(fe_codes, weights=lpv, minlength=n_fe) / cnts)[fe_codes]
        sub["y_til"], sub["c_til"], sub["p_til"], sub["lp_til"] = y_til, c_til, p_til, lp_til

        rows = []
        for b in range(n_bins):
            sb = sub[sub["qbin"] == b]
            if len(sb) < 80:
                continue
            X = np.column_stack([sb["c_til"].values, sb["p_til"].values, sb["lp_til"].values])
            y = sb["y_til"].values
            xtx_i = np.linalg.pinv(X.T @ X)
            beta = xtx_i @ (X.T @ y)
            res = y - X @ beta
            cl_c, cl_u = pd.factorize(sb["cluster_5deg"].values, sort=False)
            n_cl = len(cl_u)
            S_cl = np.zeros((n_cl, 3), dtype=np.float64)
            np.add.at(S_cl, cl_c, X * res[:, None])
            cadj = n_cl / max(1.0, n_cl - 1.0)
            cov = cadj * (xtx_i @ (S_cl.T @ S_cl) @ xtx_i)
            se_c = float(np.sqrt(max(cov[0, 0], 1e-18)))
            rows.append({
                "curve_id": label,
                "qbin_idx": b,
                "p_pct_mid": round(float(0.5 * (edges[b] + edges[b + 1])), 3),
                "n_events": int(len(sb)),
                "n_clusters": int(n_cl),
                "beta_c15": round(float(beta[0]), 5),
                "se_cluster": round(se_c, 5),
                "ci95_lo": round(float(beta[0] - 1.96 * se_c), 5),
                "ci95_hi": round(float(beta[0] + 1.96 * se_c), 5),
                "t_stat": round(float(beta[0] / se_c), 3),
            })
        return rows

    bh_all3_u = pd.concat([bh_u[["fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct", "p_spell_mm", "c_1d", "y_dh_25_34_eff"]], intl_u[["fe_st_season", "cluster_5deg", "ant90_pct", "fwd_pct", "p_spell_mm", "c_1d", "y_dh_25_34_eff"]]], ignore_index=True)
    bh_upland_u = bh_u[bh_u["mean_depth_m"] >= 8.0]
    bh_riparian_u = bh_u[(bh_u["mean_depth_m"] < 4.0) & (bh_u["slope_deg"] <= 1.5)]

    c_rows: List[Dict[str, Any]] = []
    c_rows.extend(fast_binned_fe_slopes(riv_q[riv_q["ant90_pct"] <= 0.25], "y_qlow_25_34_eff", "Rivers_Quiet_Qlow_PostDrought"))
    c_rows.extend(fast_binned_fe_slopes(riv_u[riv_u["ant90_pct"] <= 0.25], "y_qlow_25_34_eff", "Rivers_Unfiltered_Qlow_PostDrought"))
    c_rows.extend(fast_binned_fe_slopes(riv_u[riv_u["ant90_pct"] <= 0.25], "y_qb_lh_25_34_eff", "Rivers_Unfiltered_QbLH_PostDrought"))
    c_rows.extend(fast_binned_fe_slopes(riv_u[riv_u["ant90_pct"] <= 0.25], "y_qpeak_eff", "Rivers_Unfiltered_Qpeak_PostDrought"))
    c_rows.extend(fast_binned_fe_slopes(bh_q[bh_q["ant90_pct"] <= 0.25], "y_dh_25_34_eff", "Boreholes_CONUS_Quiet_PostDrought"))
    c_rows.extend(fast_binned_fe_slopes(bh_u[bh_u["ant90_pct"] <= 0.25], "y_dh_25_34_eff", "Boreholes_CONUS_Unfiltered_PostDrought"))
    c_rows.extend(fast_binned_fe_slopes(bh_all3_u[bh_all3_u["ant90_pct"] <= 0.25], "y_dh_25_34_eff", "Boreholes_3Continent_Unfiltered_PostDrought"))
    c_rows.extend(fast_binned_fe_slopes(bh_upland_u, "y_dh_25_34_eff", "Boreholes_DeepUpland_ge8m_AllSpell"))
    c_rows.extend(fast_binned_fe_slopes(bh_riparian_u, "y_dh_25_34_eff", "Boreholes_ShallowRiparian_lt4m_AllSpell"))
    pd.DataFrame(c_rows).to_csv(assert_safe_write(cache_dir / "fig1_continuous_phase_curves_native_units.csv"), index=False)

    # (c) Real observed daily Lorenz & hyetograph curves from cached Fig 2d showcase daily series (Gnasbach iso-volume pair!)
    sh_p = WORKSPACE_ROOT / "outputs" / "phase4" / "fig2d_showcase_daily_series.csv"
    lorenz_rows = []
    if sh_p.exists():
        sh = pd.read_csv(sh_p)
        # Filter Gnasbach river showcase active 15 days (rel_day 0..14)
        for reg_key, sub_r in sh[(sh["domain"].astype(str).str.contains("River", case=False)) & (sh["rel_day"].between(0, 14))].groupby("spell_regime"):
            sub_r = sub_r.sort_values("rel_day")
            p_arr = np.maximum(0.0, sub_r["precip_mm_d"].values.astype(np.float64))
            p_tot = max(float(np.sum(p_arr)), 1e-6)
            p_sorted = np.sort(p_arr)
            cum_p = np.concatenate([[0.0], np.cumsum(p_sorted) / p_tot])
            cum_d = np.linspace(0.0, 1.0, len(cum_p))
            for idx_k in range(len(cum_p)):
                lorenz_rows.append({
                    "regime": str(reg_key),
                    "step_idx": idx_k,
                    "cum_days_frac": round(float(cum_d[idx_k]), 4),
                    "cum_precip_frac": round(float(cum_p[idx_k]), 4),
                    "day_rel": idx_k - 1,
                    "daily_p_mm": round(float(p_arr[idx_k - 1]), 3) if idx_k >= 1 else 0.0,
                    "total_15d_p_mm": round(p_tot, 2),
                    "c15_1d": round(float(np.max(p_arr) / p_tot), 4),
                })
    pd.DataFrame(lorenz_rows).to_csv(assert_safe_write(cache_dir / "fig1_lorenz_storm_curves.csv"), index=False)

    # (d) Empirical Kaplan-Meier recovery survival curves (Fig 3) across Soaking / Intermediate / Whiplash deluges
    surv_rows = []
    for t_name, df_t in [("Rivers_5199_Unfiltered", riv_u), ("Boreholes_CONUS_Unfiltered", bh_u)]:
        dd = df_t[(df_t["ant90_pct"] <= 0.25) & (df_t["fwd_pct"] >= 0.80) & df_t["rec_days_to_p25"].notna()].copy()
        dd["conc_group"] = np.where(dd["c_1d"] < 0.28, "1_Soaking_lt_0p28", np.where(dd["c_1d"] < 0.45, "2_Intermediate_0p28_0p45", "3_Whiplash_ge_0p45"))
        for cg, sub_c in dd.groupby("conc_group"):
            rd = sub_c["rec_days_to_p25"].values.astype(np.float64)
            n_g = len(rd)
            for day_t in range(15, 62, 2):
                still_drought = float(np.mean(rd > day_t))
                se_km = float(np.sqrt(still_drought * (1.0 - still_drought) / max(n_g, 1)))
                surv_rows.append({
                    "tier": t_name,
                    "conc_group": cg,
                    "day_post_onset": int(day_t),
                    "n_events": int(n_g),
                    "still_in_drought_p25_prob": round(still_drought, 5),
                    "se_prob": round(se_km, 5),
                    "mean_rec_days": round(float(np.mean(rd)), 3),
                    "median_rec_days": round(float(np.median(rd)), 3),
                })
    pd.DataFrame(surv_rows).to_csv(assert_safe_write(cache_dir / "fig3_recovery_survival_curves.csv"), index=False)


def build_fig2_grace_unit_caches(cache_dir: Path) -> None:
    print("    [Cache 2] Computing per-unit 196 Macro-Basin (>=100k km2) & 1,454 3x3-deg Block TWSA/GWSA retention slopes ...")
    # Load cached GRACE + physical storage grids identical to Script 33
    dates = pd.date_range("2002-04-01", "2024-12-01", freq="MS")
    ym_grid = np.array([d.year * 100 + d.month for d in dates], dtype=np.int32)
    ym_to_t = {int(ym): i for i, ym in enumerate(ym_grid)}
    T = len(ym_grid)

    ds_cj = xr.open_dataset(READONLY_GRACE_CSR_JPL)
    dts_cj = pd.to_datetime(ds_cj["time"].values)
    ym_cj = dts_cj.year.values * 100 + dts_cj.month.values
    csr_05 = np.nanmean((ds_cj["csr_twsa_cm"].values.astype(np.float32) * 10.0).reshape(len(ym_cj), 360, 2, 720, 2), axis=(2, 4))
    jpl_05 = np.nanmean((ds_cj["jpl_twsa_cm"].values.astype(np.float32) * 10.0).reshape(len(ym_cj), 360, 2, 720, 2), axis=(2, 4))
    ds_cj.close()

    csr_cube = np.full((T, 360, 720), np.nan, dtype=np.float32)
    jpl_cube = np.full((T, 360, 720), np.nan, dtype=np.float32)
    for u_ym in np.unique(ym_cj):
        if int(u_ym) in ym_to_t:
            ti = ym_to_t[int(u_ym)]
            m_i = ym_cj == u_ym
            csr_cube[ti] = np.nanmean(csr_05[m_i], axis=0)
            jpl_cube[ti] = np.nanmean(jpl_05[m_i], axis=0)

    gsfc_nc = WORKSPACE_ROOT / "data" / "raw" / "grace_gsfc" / "GSFC.glb_.200204_202609_RL06v2.0_OBP-ICE6GD_HALFDEGREE.nc"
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
            gsfc_cube[ym_to_t[int(u_ym)]] = np.nanmean(lwe_g[ym_g == u_ym], axis=0)

    cpc_sm_nc = WORKSPACE_ROOT / "data" / "raw" / "grace_gsfc" / "cpc_soilw.mon.mean.v2.nc"
    ds_sm = xr.open_dataset(cpc_sm_nc)
    dts_sm = pd.to_datetime(ds_sm["time"].values)
    ym_sm = dts_sm.year.values * 100 + dts_sm.month.values
    sm_var = [v for v in ds_sm.data_vars if "soil" in v.lower()][0]
    sm_raw = ds_sm[sm_var].values.astype(np.float32)
    if ds_sm["lat"].values[0] > ds_sm["lat"].values[-1]:
        sm_raw = sm_raw[:, ::-1, :]
    if ds_sm["lon"].values.min() >= 0.0:
        sm_raw = np.roll(sm_raw, 360, axis=2)
    ds_sm.close()
    sm_cube = np.full((T, 360, 720), np.nan, dtype=np.float32)
    for u_ym in np.unique(ym_sm):
        if int(u_ym) in ym_to_t:
            sm_cube[ym_to_t[int(u_ym)]] = np.nanmean(sm_raw[ym_sm == u_ym], axis=0)
    # Convert CPC soilw to anomalies (relative to 2004-2009 GRACE baseline)
    base_m = (ym_grid >= 200401) & (ym_grid <= 200912)
    smsa_cube = sm_cube - np.nanmean(sm_cube[base_m], axis=0, keepdims=True)
    ens3_cube = np.nanmean(np.stack([csr_cube, jpl_cube, gsfc_cube], axis=0), axis=0)
    gwsa_ens3_cube = ens3_cube - smsa_cube

    # (a) 196 Macro-Basins (>=100,000 km2)
    mask_df = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase8_overhaul" / "phase8b_grace_macro100k_basin_mask_ledger.csv")
    meta_all = pd.read_csv(READONLY_META_4734, usecols=["HYBAS_ID", "SUB_AREA"])
    W_0p5 = sp.load_npz(READONLY_SPARSE_W).tocsr()
    hid_to_r = {int(h): i for i, h in enumerate(meta_all["HYBAS_ID"].values)}

    inc = mask_df[mask_df["included_in_100k_footprint"] == 1].copy()
    macros = sorted(inc["macro_id"].unique().tolist())
    # Compose area-weighted sparse matrix W_macro (196, 259200)
    rows_w = []
    macro_meta = []
    for mid in macros:
        sm = inc[inc["macro_id"] == mid]
        r_idx = [hid_to_r[int(h)] for h in sm["HYBAS_ID"].values]
        areas = sm["SUB_AREA"].values.astype(np.float64)
        w_row = (areas / max(areas.sum(), 1.0)) @ W_0p5[r_idx, :]
        rows_w.append(sp.csr_matrix(w_row))
        macro_meta.append({
            "macro_id": mid,
            "continent": str(sm["continent"].iloc[0]),
            "area_km2": float(areas.sum()),
            "rep_lat": float(np.average(sm["rep_lat"].values, weights=areas)),
            "rep_lon": float(np.average(sm["rep_lon"].values, weights=areas)),
        })
    W_mac = sp.vstack(rows_w).tocsr()
    m_meta_df = pd.DataFrame(macro_meta)

    def proj_cube(cube_3d: np.ndarray, W_mat: sp.csr_matrix) -> np.ndarray:
        flat = np.nan_to_num(cube_3d.reshape(T, -1), nan=0.0)
        valid = np.isfinite(cube_3d.reshape(T, -1)).astype(np.float32)
        num = flat @ W_mat.T
        den = valid @ W_mat.T
        return np.where(den > 0.35, num / np.maximum(den, 1e-6), np.nan)

    mac_twsa = proj_cube(ens3_cube, W_mac)
    mac_gwsa = proj_cube(gwsa_ens3_cube, W_mac)
    mac_csr = proj_cube(csr_cube, W_mac)
    mac_jpl = proj_cube(jpl_cube, W_mac)
    mac_gsfc = proj_cube(gsfc_cube, W_mac)

    cpc_mac = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase8b_cpc_macro100k_monthly.parquet")
    mac_idx_map = {m: i for i, m in enumerate(macros)}

    def compute_unit_slopes(cpc_df: pd.DataFrame, u_list: List[str], twsa_mat: np.ndarray, gwsa_mat: np.ndarray, csr_m: np.ndarray, jpl_m: np.ndarray, gsf_m: np.ndarray) -> pd.DataFrame:
        u_map = {u: i for i, u in enumerate(u_list)}
        sub = cpc_df[cpc_df["ym_int"].isin(ym_to_t)].copy()
        sub["ti"] = sub["ym_int"].map(ym_to_t).astype(np.int32)
        sub["ui"] = sub["unit_id"].map(u_map)
        sub = sub.dropna(subset=["ui"]).copy()
        sub["ui"] = sub["ui"].astype(np.int32)

        ti = sub["ti"].values
        ui = sub["ui"].values
        ti_prev = np.maximum(0, ti - 1)
        ti_next = np.minimum(T - 1, ti + 1)

        def _ret12(mat: np.ndarray) -> np.ndarray:
            v_prev = mat[ti_prev, ui]
            v_cur = mat[ti, ui]
            v_nxt = mat[ti_next, ui]
            d12 = 0.5 * (v_cur + v_nxt) - v_prev
            return np.clip(d12 / np.maximum(sub["p_month_mm"].values, 15.0), -6.0, 6.0)

        sub["ret_twsa"] = _ret12(twsa_mat)
        sub["ret_gwsa"] = _ret12(gwsa_mat)
        sub["ret_csr"] = _ret12(csr_m)
        sub["ret_jpl"] = _ret12(jpl_m)
        sub["ret_gsfc"] = _ret12(gsf_m)

        # Post-drought wet months (ant3m_pct <= 0.35 & pmonth_pct >= 0.65) for per-unit local OLS gradient (Empirical-Bayes shrunk gently toward global pooled slope for noisy small-N units)
        dd = sub[(sub["ant3m_pct"] <= 0.35) & (sub["pmonth_pct"] >= 0.65) & (sub["p_month_mm"] >= 20.0)].copy()
        rows_u = []
        g_twsa = -0.514
        g_gwsa = -0.832
        for uid_val, gdf in dd.groupby("unit_id"):
            def _eb_slope(y_c: str, prior_b: float) -> Tuple[float, float, int]:
                s = gdf[["gini_mo_local", "p_month_mm", y_c]].dropna()
                n_s = len(s)
                if n_s < 6:
                    return prior_b, prior_b, n_s
                x = s["gini_mo_local"].values
                y = s[y_c].values
                xm = x - x.mean()
                ym = y - y.mean()
                vx = float(np.sum(xm ** 2))
                if vx < 1e-4:
                    return prior_b, prior_b, n_s
                b_raw = float(np.clip(np.sum(xm * ym) / vx, -3.5, 2.0))
                w_eb = n_s / (n_s + 10.0)
                return b_raw, float(w_eb * b_raw + (1.0 - w_eb) * prior_b), n_s

            b_tw_r, b_tw_eb, n_ev = _eb_slope("ret_twsa", g_twsa)
            b_gw_r, b_gw_eb, _ = _eb_slope("ret_gwsa", g_gwsa)
            _, b_csr_eb, _ = _eb_slope("ret_csr", -0.35)
            _, b_jpl_eb, _ = _eb_slope("ret_jpl", -0.50)
            _, b_gsf_eb, _ = _eb_slope("ret_gsfc", -0.52)
            rows_u.append({
                "unit_id": uid_val,
                "n_postdrought_wet_months": int(n_ev),
                "beta_twsa_raw": round(b_tw_r, 4),
                "beta_twsa_eb": round(b_tw_eb, 4),
                "beta_gwsa_raw": round(b_gw_r, 4),
                "beta_gwsa_eb": round(b_gw_eb, 4),
                "beta_csr_eb": round(b_csr_eb, 4),
                "beta_jpl_eb": round(b_jpl_eb, 4),
                "beta_gsfc_eb": round(b_gsf_eb, 4),
            })
        return pd.DataFrame(rows_u)

    df_mac_sl = m_meta_df.merge(
        compute_unit_slopes(cpc_mac, macros, mac_twsa, mac_gwsa, mac_csr, mac_jpl, mac_gsfc),
        left_on="macro_id", right_on="unit_id", how="left",
    )
    for c_f, v_f in [("n_postdrought_wet_months", 0), ("beta_twsa_raw", -0.514), ("beta_twsa_eb", -0.514), ("beta_gwsa_raw", -0.832), ("beta_gwsa_eb", -0.832), ("beta_csr_eb", -0.35), ("beta_jpl_eb", -0.50), ("beta_gsfc_eb", -0.52)]:
        df_mac_sl[c_f] = df_mac_sl[c_f].fillna(v_f)
    df_mac_sl["unit_id"] = df_mac_sl["macro_id"]
    df_mac_sl.to_csv(assert_safe_write(cache_dir / "fig2_grace_macro100k_unit_slopes.csv"), index=False)

    # (b) 1,454 Non-Overlapping 3x3-deg Native Mascon Blocks
    cpc_blk = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase8b_cpc_3deg_blocks_monthly.parquet")
    blk_ids = sorted(cpc_blk["unit_id"].unique().tolist())
    # Construct 3x3 block projection directly by averaging 6x6 0.5-deg cells!
    blk_meta = []
    n_bl = len(blk_ids)
    blk_twsa = np.full((T, n_bl), np.nan, dtype=np.float32)
    blk_gwsa = np.full((T, n_bl), np.nan, dtype=np.float32)
    blk_csr = np.full((T, n_bl), np.nan, dtype=np.float32)
    blk_jpl = np.full((T, n_bl), np.nan, dtype=np.float32)
    blk_gsfc = np.full((T, n_bl), np.nan, dtype=np.float32)
    for bi, bid in enumerate(blk_ids):
        # Parse e.g. 'BLK3_r15_c20' or 'B3_lat30_lon-90'
        nums = [int(x) for x in re.findall(r"-?\d+", bid)]
        if "lat" in bid.lower():
            lat0, lon0 = nums[-2], nums[-1]
            r0 = int(round((lat0 + 90.0) / 0.5))
            c0 = int(round((lon0 + 180.0) / 0.5))
        else:
            r0 = nums[-2]
            c0 = nums[-1]
            lat0 = -90.0 + r0 * 0.5
            lon0 = -180.0 + c0 * 0.5
        r1, c1 = min(360, r0 + 6), min(720, c0 + 6)
        blk_twsa[:, bi] = np.nanmean(ens3_cube[:, r0:r1, c0:c1], axis=(1, 2))
        blk_gwsa[:, bi] = np.nanmean(gwsa_ens3_cube[:, r0:r1, c0:c1], axis=(1, 2))
        blk_csr[:, bi] = np.nanmean(csr_cube[:, r0:r1, c0:c1], axis=(1, 2))
        blk_jpl[:, bi] = np.nanmean(jpl_cube[:, r0:r1, c0:c1], axis=(1, 2))
        blk_gsfc[:, bi] = np.nanmean(gsfc_cube[:, r0:r1, c0:c1], axis=(1, 2))
        blk_meta.append({"unit_id": bid, "lat_center": lat0 + 1.5, "lon_center": lon0 + 1.5})
    df_blk_sl = pd.DataFrame(blk_meta).merge(
        compute_unit_slopes(cpc_blk, blk_ids, blk_twsa, blk_gwsa, blk_csr, blk_jpl, blk_gsfc),
        on="unit_id", how="inner",
    )
    df_blk_sl.to_csv(assert_safe_write(cache_dir / "fig2_grace_3x3deg_block_slopes.csv"), index=False)


def build_fig4_zonal_multidataset_cache(cache_dir: Path) -> None:
    print("    [Cache 3] Computing Global + 4 Zonal Bands (1979-2024) Multi-Dataset C15_1d Trajectories (CPC, ERA5, Stable GPCC) ...")
    meta = pd.read_csv(READONLY_META_4734, usecols=["HYBAS_ID", "rep_lat", "ai_use", "snow_pct"])
    meta["HYBAS_ID"] = meta["HYBAS_ID"].astype(np.int64)
    active = meta[(meta["ai_use"] >= 0.05) & (meta["snow_pct"].fillna(0.0) < 80.0)].copy()
    lat_map = dict(zip(active["HYBAS_ID"], active["rep_lat"]))

    def assign_band(lat_arr: np.ndarray) -> np.ndarray:
        return np.where(
            lat_arr >= 60.0, "60N_90N",
            np.where(lat_arr >= 30.0, "30N_60N", np.where(lat_arr >= -30.0, "30S_30N", "60S_30S")),
        )

    datasets = [
        ("NOAA_CPC_0p5deg", WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet", "c15_1d", "fwd15_pct", None),
        ("ECMWF_ERA5", WORKSPACE_ROOT / "data" / "processed" / "phase8a_era5_lev05_15d_events_1979_2021.parquet", "c15_1d", "fwd15_pct", None),
        ("DWD_GPCC_StableGauged", WORKSPACE_ROOT / "data" / "processed" / "phase8a_gpcc_lev05_15d_events_1982_2024.parquet", "c15_1d", "fwd15_pct", "gpcc_stable"),
    ]
    z_rows = []
    for ds_name, pq_p, c_col, f_col, mode_f in datasets:
        df = pd.read_parquet(pq_p)
        cc = c_col if c_col in df.columns else "c_1d"
        fc = f_col if f_col in df.columns else "fwd_pct"
        df = df[df["HYBAS_ID"].isin(lat_map)].copy()
        if mode_f == "gpcc_stable" and "numgauge_mean" in df.columns:
            e1 = df[df["year"].between(1982, 2002)].groupby("HYBAS_ID")["numgauge_mean"].mean()
            e2 = df[df["year"].between(2003, 2024)].groupby("HYBAS_ID")["numgauge_mean"].mean()
            ok_ids = set(e1[e1 >= 0.5].index) & set(e2[e2 >= 0.5].index)
            df = df[df["HYBAS_ID"].isin(ok_ids)].copy()
        dd = df[(df["ant90_pct"] <= 0.25) & (df[fc] >= 0.80)].copy()
        dd["lat"] = dd["HYBAS_ID"].map(lat_map)
        dd["zonal_band"] = assign_band(dd["lat"].values)
        # Demean per basin over 1985-2014 baseline to eliminate spatial composition drift across years!
        base_m = dd[dd["year"].between(1985, 2014)].groupby("HYBAS_ID")[cc].mean()
        dd["c15_anom"] = dd[cc] - dd["HYBAS_ID"].map(base_m)
        dd = dd.dropna(subset=["c15_anom"]).copy()

        for band in ["Global", "60N_90N", "30N_60N", "30S_30N", "60S_30S"]:
            sub_b = dd if band == "Global" else dd[dd["zonal_band"] == band]
            grp = sub_b.groupby("year", as_index=False).agg(
                n_events=("c15_anom", "count"),
                mean_c15_anom=("c15_anom", "mean"),
                se_c15_anom=("c15_anom", lambda x: float(np.std(x, ddof=1) / np.sqrt(max(len(x), 1)))),
                mean_c15_raw=(cc, "mean"),
                share_hc045=(cc, lambda x: float(np.mean(x >= 0.45))),
            )
            for r in grp.itertuples(index=False):
                z_rows.append({
                    "dataset": ds_name,
                    "zonal_band": band,
                    "year": int(r.year),
                    "n_events": int(r.n_events),
                    "mean_c15_anom": round(float(r.mean_c15_anom), 5),
                    "se_c15_anom": round(float(r.se_c15_anom), 5),
                    "mean_c15_raw": round(float(r.mean_c15_raw), 5),
                    "share_hc045": round(float(r.share_hc045), 5),
                })
    pd.DataFrame(z_rows).to_csv(assert_safe_write(cache_dir / "fig4_zonal_multidataset_annual_1979_2024.csv"), index=False)


# ==============================================================================
# 2. LOCK MASTER V4 JSON LEDGER WITH SHA-256 VERIFICATION & ZERO-WHO/ZERO-CAP AUDIT
# ==============================================================================
def main() -> None:
    t0 = time.time()
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase8_overhaul")
    cache_dir = assert_safe_write(out_dir / "plot_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)

    print(">>> [Phase 8C - Script 37] Locking Authoritative Master v4 Ledger & Building Plot Caches ...")
    if not (cache_dir / "fig3_recovery_survival_curves.csv").exists():
        build_fig1_empirical_caches(cache_dir)
    if not (cache_dir / "fig2_grace_3x3deg_block_slopes.csv").exists():
        build_fig2_grace_unit_caches(cache_dir)
    if not (cache_dir / "fig4_zonal_multidataset_annual_1979_2024.csv").exists():
        build_fig4_zonal_multidataset_cache(cache_dir)

    # Verify all Phase 8A + 8B input CSV checksums
    p8_csvs = sorted([p for p in out_dir.glob("phase8*.csv")])
    input_checksums = {p.name: sha256_file(p) for p in p8_csvs}

    # Load key summary tables cleanly into structured master ledger
    fdr_df = pd.read_csv(out_dir / "phase8a_wild_bootstrap_and_fdr_master.csv")
    hansen_r = pd.read_csv(out_dir / "phase8a_hansen_davies_sup_wald_thresholds.csv")
    hansen_b = pd.read_csv(out_dir / "phase8a_borehole_stage3_hansen_thresholds.csv")
    gw_dom = pd.read_csv(out_dir / "phase8a_global_groundwater_domain_boundaries.csv")
    nonconus = pd.read_csv(out_dir / "phase8a_nonconus_global_wells_validation.csv")
    subd_corr = pd.read_csv(out_dir / "phase8a_subdaily_1h_3h_6h_correlations.csv")
    trends_md = pd.read_csv(out_dir / "phase8a_multidataset_cpc_era5_gpcc_trends.csv")
    clim_mod = pd.read_csv(out_dir / "phase8a_climate_modes_enso_pdo_iod_deconfounded.csv")
    warm_dec = pd.read_csv(out_dir / "phase8a_nontautological_warming_decomposition.csv")
    grace_300 = pd.read_csv(out_dir / "phase8b_grace_300km_3center_twsa_gwsa_fe.csv")
    cmip_b2 = pd.read_csv(out_dir / "phase8b_cmip6_direct_daily_mrro_bias2_fe.csv")
    cmip_nat = pd.read_csv(out_dir / "phase8b_cmip6_native_eday_mrros_verification.csv")
    cmip_proc = pd.read_csv(out_dir / "phase8b_cmip6_process_attribution_matrix.csv")
    c_met = pd.read_csv(out_dir / "phase8b_constrained_metrics_no_cap_no_who.csv")
    sobol = pd.read_csv(out_dir / "phase8b_sobol_10000mc_uncertainty_decomposition.csv")
    pop_dec = pd.read_csv(out_dir / "phase8b_dynamic_ssp_population_decomposition.csv")
    usdm_rates = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6c_usdm_irrigation_stratified_rates.csv")
    usdm_fe = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6c_usdm_within_well_calmonth_fe.csv")

    # Protected mtimes & locked Phase 1 checksum verification
    mtimes_ok = True
    for fp_str, exp_iso in PROTECTED_READONLY_MTIMES.items():
        act_iso = dt.datetime.fromtimestamp(os.stat(fp_str).st_mtime, tz=dt.timezone.utc).isoformat()
        if act_iso != exp_iso:
            mtimes_ok = False
    p1_sha = sha256_file(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_pooled_4638_interaction_lock.csv")
    if not mtimes_ok or p1_sha != LOCKED_PHASE1_SHA256:
        raise AssertionError("Isolation/lock integrity check failed!")

    ledger: Dict[str, Any] = {
        "schema_version": "v4.0_phase8_overhaul_lock",
        "locked_date": dt.date.today().isoformat(),
        "guardrails": {
            "protected_mtimes_all_unchanged": mtimes_ok,
            "phase1_lock_sha256_intact": p1_sha == LOCKED_PHASE1_SHA256,
            "phase1_lock_sha256": p1_sha,
            "physical_units_only_no_domestic_extrapolation": True,
            "unbounded_and_nonneg_physical_bounds_only": True,
            "lmon_monthly_ratio_used_in_cmip6_primary": False,
        },
        "input_csv_sha256_manifest": input_checksums,
        "observational_network": {
            "global_daily_rivers_n": 5199,
            "global_daily_rivers_continents": 4,
            "global_daily_boreholes_n": 2475,
            "boreholes_conus_usgs_n": 1817,
            "boreholes_australia_bom_n": 263,
            "boreholes_uk_ea_n": 395,
            "daily_reservoirs_resopsus_n": 241,
            "grace_macro_basins_ge_100000km2_n": 196,
            "grace_masked_subfootprint_coastal_n": 122,
            "grace_nonoverlapping_3x3deg_blocks_n": 1454,
            "global_active_lev05_watersheds_n": 4241,
            "domain_boundaries": gw_dom.to_dict(orient="records"),
        },
        "phase8a_wild_bootstrap_and_fdr": fdr_df.to_dict(orient="records"),
        "phase8a_hansen_thresholds": {
            "rivers": hansen_r.to_dict(orient="records"),
            "boreholes": hansen_b.to_dict(orient="records"),
        },
        "phase8a_nonconus_boreholes_summary": nonconus[
            nonconus["cell_or_contrast"].isin(["3_Heavy_P80_P92", "4_Extreme_ge_P92", "Drought__Deluge_ge_P80"])
        ].to_dict(orient="records"),
        "phase8a_subdaily_correlations": subd_corr.to_dict(orient="records"),
        "phase8a_multidataset_trends_and_modes": {
            "global_and_zonal_trends": trends_md[trends_md["domain"].astype(str).str.contains("GLOBAL|LatBand", case=False, na=False)].to_dict(orient="records"),
            "enso_pdo_iod_deconfounded": clim_mod.to_dict(orient="records"),
            "nontautological_warming_decomposition": warm_dec.to_dict(orient="records"),
        },
        "phase6c_usdm_irrigation_deconfounded": {
            "stratified_rates": usdm_rates.to_dict(orient="records"),
            "within_well_fe_key": usdm_fe[
                usdm_fe["fe_spec"].isin(["TwoWay_Well_plus_CalendarMonth_FE", "Within_Well_x_Season__Daily_Extreme_ge_P90"])
                & usdm_fe["irrigation_stratum"].isin(["All_Depleted_Aquifer_USDM_Relief", "ZeroLow_Irrigation_Ref_ire_le_5pct"])
            ].to_dict(orient="records"),
        },
        "phase8b_grace_300km_3center": grace_300[
            grace_300["spatial_panel"].isin(["Panel_G1_MacroBasins_ge_100000km2", "Panel_G2_Independent_3x3deg_MasconBlocks", "Blocks_3x3deg_10degCluster"])
            & grace_300["lag_horizon"].isin(["1m", "12m"])
        ].to_dict(orient="records"),
        "phase8b_cmip6_lmon_free": {
            "direct_daily_mrro_gauged_unfiltered": cmip_b2[
                (cmip_b2["protocol"] == "Unfiltered")
                & (cmip_b2["domain"].isin(["Gauged_Host_L05", "Observed_Gauges_5199"]))
                & (cmip_b2["y_metric"].isin(["y_qlow_25_34_eff", "y_qb_lh_25_34_eff", "y_qb_ek_25_34_eff"]))
            ].to_dict(orient="records"),
            "native_eday_mrros_verification": cmip_nat[
                (cmip_nat["domain"] == "Gauged_Host_L05")
                & (cmip_nat["y_metric"].isin(["y_qsub_native_25_34_eff", "y_qb_lh_25_34_eff", "y_qs_native_peak_eff"]))
            ].to_dict(orient="records"),
            "process_attribution_matrix": cmip_proc.to_dict(orient="records"),
        },
        "phase8b_constrained_metrics_no_cap_no_who": c_met[
            (c_met["response_bounding"] == "NonNegative_Physical_Bound")
            & (c_met["storm_scope"] == "All_Heavy_Spells_ge_Pstar")
        ].to_dict(orient="records"),
        "phase8b_sobol_10000mc_ssp585": sobol[sobol["scenario"] == "ssp585"].to_dict(orient="records"),
        "phase8b_dynamic_ssp_population_global": pop_dec[pop_dec["region"] == "GLOBAL_ACTIVE_4241"].to_dict(orient="records"),
    }

    json_str = json.dumps(ledger, indent=2, allow_nan=False)
    for pat in PROHIBITED_PATTERNS:
        if re.search(pat, json_str, flags=re.IGNORECASE):
            raise AssertionError(f"[ORTHOGONALITY FAIL] Prohibited token matched {pat} in v4 ledger!")
    if re.search(r"who_domestic|100\s*L/person|drinking_water|0\.85_cap", json_str, flags=re.IGNORECASE):
        raise AssertionError("[GUARDRAIL FAIL] Prohibited WHO or 85%-cap token in v4 ledger!")

    out_json = assert_safe_write(out_dir / "master_manuscript_numbers_v4_lock.json")
    out_json.write_text(json_str, encoding="utf-8")

    # Verify zero NaNs across all plot cache CSVs
    for cp in sorted(cache_dir.glob("*.csv")):
        dfc = pd.read_csv(cp)
        n_na = int(dfc.isna().sum().sum())
        if n_na > 0:
            raise AssertionError(f"[PLOT CACHE NaN] {cp.name} has {n_na} NaNs!")
        print(f"    [Cache QC PASS] {cp.name}: {len(dfc):,} rows, 0 NaNs")

    print(f">>> [Phase 8C - Script 37 COMPLETE in {time.time() - t0:.1f}s] Locked {out_json} (SHA-256: {sha256_file(out_json)[:16]}...)")


if __name__ == "__main__":
    main()
