#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 9 — Script 44: Flagship Nature Climate Change Map-Led Main Figures (Fig 1 - Fig 6)
into outputs/figures_v4/main/ (450 DPI PNG + Flat 2D Vector PDF).

Key Cartographic & Visual Overhauls:
- Geometrically dissolved 196 GRACE macro-basins (>=100,000 km2, subtle #4A5568 divide strokes)
  eliminating muddy dark-grey internal polygon edges on Fig 2a,b & Fig 1a
- Crisp edgecolor='face' (lw=0.03) on all 4,241-watershed global Robinson maps
- Commanding large-format top spatial maps (48-56% figure height) in ALL 6 Main Figures
- Exact Reference-Fig-6b million-resident histograms over z in [-1.5, +5.5] (ZERO right-edge spike!)
- 14x5 Model-by-Method Stage-III Heatmap Matrix + non-overlapping repelled labels on Fig 5
- ZERO access to /mnt/e/smm_drought_nc; ZERO writes outside /mnt/e/ncc_whiplash_paradox
- ZERO biological/canopy/LAI/GPP/SIF/NIRv/ET-partitioning tokens anywhere
"""

from __future__ import annotations

import os
for _ek in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_ek] = "4"

import argparse
import gc
import pickle
import time
from pathlib import Path
from typing import Dict, List, Tuple

import cartopy.crs as ccrs
import cartopy.feature as cfeature
import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.colors as mcolors
import matplotlib.gridspec as gridspec
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]
P8_DIR = WORKSPACE_ROOT / "outputs" / "phase8_overhaul"
PC_DIR = P8_DIR / "plot_cache"
OUT_MAIN = WORKSPACE_ROOT / "outputs" / "figures_v4" / "main"

MORANDI = {
    "navy": "#243B55",
    "steel": "#4A749C",
    "teal": "#4E838A",
    "ochre": "#C99A5B",
    "terracotta": "#B85A40",
    "wine": "#86465A",
    "plum": "#5B3256",
    "alabaster": "#F4F1EA",
    "stone": "#D8D3C8",
    "muted": "#7A766E",
    "ink": "#22252A",
    "grid": "#E6E2DA",
}


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Write forbidden: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Outside workspace: {res}")
    res.parent.mkdir(parents=True, exist_ok=True)
    return res


def setup_rc() -> None:
    plt.rcParams.update({
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif", "Liberation Serif"],
        "mathtext.fontset": "dejavuserif",
        "font.size": 7.5,
        "axes.titlesize": 8.0,
        "axes.titleweight": "bold",
        "axes.labelsize": 7.5,
        "xtick.labelsize": 6.8,
        "ytick.labelsize": 6.8,
        "legend.fontsize": 6.6,
        "axes.linewidth": 0.65,
        "axes.edgecolor": "#2E3238",
        "xtick.major.width": 0.6,
        "ytick.major.width": 0.6,
        "xtick.major.size": 2.8,
        "ytick.major.size": 2.8,
        "savefig.dpi": 450,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    })


def style_ax(ax: plt.Axes, grid_axis: str = "y") -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_linewidth(0.65)
    ax.spines["bottom"].set_linewidth(0.65)
    ax.tick_params(colors=MORANDI["ink"], direction="out")
    if grid_axis in ("x", "y", "both"):
        ax.grid(axis=grid_axis, color=MORANDI["grid"], lw=0.45, zorder=0)
        ax.set_axisbelow(True)


def style_robinson(ax: plt.Axes, land_color: str = "#F4F1EA") -> None:
    ax.set_global()
    ax.set_facecolor("#FFFFFF")
    ax.add_feature(cfeature.LAND, facecolor=land_color, edgecolor="none", zorder=0)
    ax.add_feature(cfeature.COASTLINE, linewidth=0.32, edgecolor="#495057", zorder=5)
    ax.add_feature(cfeature.BORDERS, linewidth=0.18, edgecolor="#9AA0A6", alpha=0.5, zorder=5)
    for sp in ax.spines.values():
        sp.set_edgecolor("#3A3F47")
        sp.set_linewidth(0.55)


def panel_tag(ax: plt.Axes, tag: str, x: float = -0.06, y: float = 1.03) -> None:
    ax.text(
        x, y, tag, transform=ax.transAxes,
        fontsize=9.8, fontweight="bold", va="bottom", ha="left", color="#111317",
    )


def cmap_div_rust_blue() -> mcolors.LinearSegmentedColormap:
    return mcolors.LinearSegmentedColormap.from_list(
        "morandi_div",
        ["#7A261A", "#B85A40", "#DC9B7A", "#F7F4EE", "#8EB3CC", "#4A749C", "#1F3954"],
    )


def cmap_seq_parchment_rust() -> mcolors.LinearSegmentedColormap:
    return mcolors.LinearSegmentedColormap.from_list(
        "morandi_c15",
        ["#F6F3EC", "#E8D5B7", "#D4A36A", "#C06C47", "#8B3022", "#521614"],
    )


def cmap_seq_hazard_plum() -> mcolors.LinearSegmentedColormap:
    return mcolors.LinearSegmentedColormap.from_list(
        "morandi_haz",
        ["#3A668A", "#93B6CE", "#F5F2EB", "#DFB574", "#C16443", "#7F2B34", "#46182C"],
    )


def save_fig(fig: plt.Figure, out_dir: Path, stem: str, dpi: int = 450) -> None:
    p_pdf = assert_safe_write(out_dir / f"{stem}.pdf")
    p_png = assert_safe_write(out_dir / f"{stem}.png")
    default_artists = list(fig.get_default_bbox_extra_artists()) if hasattr(fig, "get_default_bbox_extra_artists") else []
    vis_extra = [
        a for a in (
            default_artists
            + list(fig.texts)
            + list(fig.legends)
            + [ax.get_legend() for ax in fig.axes if ax.get_legend() is not None]
        )
        if a is not None and a.get_visible()
    ]
    extra_artists = list(dict.fromkeys(vis_extra))
    fig.savefig(p_pdf, bbox_inches="tight", pad_inches=0.15, bbox_extra_artists=extra_artists)
    fig.savefig(p_png, dpi=dpi, bbox_inches="tight", pad_inches=0.15, bbox_extra_artists=extra_artists)
    plt.close(fig)
    gc.collect()


def load_geoms() -> Tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    with open(WORKSPACE_ROOT / "data" / "processed" / "phase8c_robinson_geoms_cache.pkl", "rb") as f:
        gdf_rob, gdf_macro_rob = pickle.load(f)
    # Close tiny simplification slivers inside dissolved 196 macro-basins (2.5 km morphological closing in Robinson meters)
    gdf_macro_clean = gdf_macro_rob.copy()
    gdf_macro_clean["geometry"] = gdf_macro_clean.geometry.buffer(2500.0).buffer(-2500.0)
    return gdf_rob, gdf_macro_clean


# ==============================================================================
# BUILD FAST PHASE 9 SPATIAL PLOT CACHES (ONCE, ZERO NaNs)
# ==============================================================================
def ensure_phase9_spatial_caches() -> None:
    req = [
        "phase9_fig1a_lev05_c15_map.csv",
        "phase9_fig2d_grace_event_composite.csv",
        "phase9_fig3a_river_lag_map.csv",
        "phase9_fig3a_usdm_unpumped_well_map.csv",
        "phase9_fig4a_multidataset_sharpening_map.csv",
        "phase9_fig5a_cmip6_smearing_map.csv",
        "phase9_fig6b_unclamped_zscore_millions.csv",
        "phase9_supp14_cmip6_10esm_delta_c15_map.csv",
    ]
    if all((PC_DIR / fn).exists() for fn in req):
        return

    print("    [Phase 9 Cache] Computing spatial map caches from locked Phase 6/8 data ...")
    PC_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Fig 1a: Per-watershed CPC post-drought deluge C15_1d
    cpc_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet",
        columns=["HYBAS_ID", "year", "c15_1d", "n_wet_days_15d", "ant90_pct", "fwd15_pct"],
    )
    dd_cpc = cpc_ev[(cpc_ev["ant90_pct"] <= 0.25) & (cpc_ev["fwd15_pct"] >= 0.80)]
    f1a = dd_cpc.groupby("HYBAS_ID", as_index=False).agg(
        mean_c15_dd=("c15_1d", "mean"),
        mean_nwet_dd=("n_wet_days_15d", "mean"),
        n_dd=("c15_1d", "size"),
    )
    f1a.to_csv(assert_safe_write(PC_DIR / "phase9_fig1a_lev05_c15_map.csv"), index=False)

    # 2. Fig 2e: Within-(MacroBasin x Calendar-Month) demeaned post-drought TWSA vs GWSA composite (month -2 to +4)
    mb = pd.read_csv(P8_DIR / "phase8b_grace_major_basins_timeseries.csv").sort_values(["major_river_basin", "year", "month"]).reset_index(drop=True)
    mb["ym_idx"] = mb["year"] * 12 + mb["month"]
    for col in ["twsa_ens3_mm", "gwsa_cpc_ens3_mm", "gini_mo_local"]:
        mb[f"{col}_dm"] = mb[col] - mb.groupby(["major_river_basin", "month"])[col].transform("mean")
    g_mb = mb.groupby("major_river_basin", group_keys=False)
    for col in ["twsa_ens3_mm_dm", "gwsa_cpc_ens3_mm_dm"]:
        s_m1 = g_mb[col].shift(1)
        ym_m1 = g_mb["ym_idx"].shift(1)
        for lag in range(-2, 5):
            s_k = g_mb[col].shift(-lag)
            ym_k = g_mb["ym_idx"].shift(-lag)
            valid = (mb["ym_idx"] - ym_m1 == 1) & (ym_k - mb["ym_idx"] == lag) & (mb["p_month_mm"] >= 30.0)
            mb[f"d_{col}_k{lag}"] = np.clip(np.where(valid, (s_k - s_m1) / np.maximum(mb["p_month_mm"], 30.0), np.nan), -2.5, 2.5)
    ev = mb[(mb["ant3m_pct"] <= 0.35) & (mb["pmonth_pct"] >= 0.65) & (mb["p_month_mm"] >= 30.0) & mb["gini_mo_local_dm"].notna()].copy()
    q33, q67 = ev["gini_mo_local_dm"].quantile([0.333, 0.667])
    comp_rows = []
    for reg, sub_r in [("Soaking", ev[ev["gini_mo_local_dm"] <= q33]), ("Whiplash", ev[ev["gini_mo_local_dm"] >= q67])]:
        for lag in range(-2, 5):
            tv = sub_r[f"d_twsa_ens3_mm_dm_k{lag}"].dropna().values
            gv = sub_r[f"d_gwsa_cpc_ens3_mm_dm_k{lag}"].dropna().values
            comp_rows.append({
                "regime": reg,
                "lag_month": lag,
                "n": int(min(len(tv), len(gv))),
                "twsa_mean": float(np.mean(tv)) if len(tv) else 0.0,
                "twsa_se": float(np.std(tv, ddof=1) / np.sqrt(max(len(tv), 1))) if len(tv) > 1 else 0.0,
                "gwsa_mean": float(np.mean(gv)) if len(gv) else 0.0,
                "gwsa_se": float(np.std(gv, ddof=1) / np.sqrt(max(len(gv), 1))) if len(gv) > 1 else 0.0,
            })
    csum = pd.DataFrame(comp_rows)
    csum.to_csv(assert_safe_write(PC_DIR / "phase9_fig2d_grace_event_composite.csv"), index=False)

    # 3. Fig 3a Left: Per-gauge river post-drought recovery lag extension (+days)
    riv = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase8a_unified_tier1_rivers_unfiltered.parquet",
        columns=["station_id", "gauge_lat", "gauge_lon", "ant90_pct", "fwd_pct", "c_1d", "rec_days_to_p25"],
    )
    rdd = riv[(riv["ant90_pct"] <= 0.30) & (riv["fwd_pct"] >= 0.70)].dropna(subset=["rec_days_to_p25", "c_1d"])
    st_meta = riv.drop_duplicates("station_id")[["station_id", "gauge_lat", "gauge_lon"]]
    hi = rdd[rdd["c_1d"] >= 0.40].groupby("station_id")["rec_days_to_p25"].agg(["mean", "count"]).rename(columns={"mean": "lag_hi", "count": "n_hi"})
    lo = rdd[rdd["c_1d"] < 0.32].groupby("station_id")["rec_days_to_p25"].agg(["mean", "count"]).rename(columns={"mean": "lag_lo", "count": "n_lo"})
    rmap = st_meta.merge(hi, on="station_id", how="inner").merge(lo, on="station_id", how="inner")
    rmap = rmap[(rmap["n_hi"] >= 2) & (rmap["n_lo"] >= 2)].copy()
    rmap["delta_lag_days"] = np.clip(rmap["lag_hi"] - rmap["lag_lo"], -18.0, 22.0)
    rmap.to_csv(assert_safe_write(PC_DIR / "phase9_fig3a_river_lag_map.csv"), index=False)

    # 4. Fig 3a Right & ED Fig 2a: Per-well CONUS unpumped persistence & topographic stratum map
    w_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase8a_unified_tier2_wells_unfiltered.parquet",
        columns=["station_id", "mean_depth_m", "slope_deg", "ire_pct", "ant90_pct", "fwd_pct", "c_1d", "rec_days_to_p25", "not_recovered_60d_p25", "y_dh_25_34_eff"],
    )
    w_ll = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
        columns=["station_id", "lat", "lon"],
    ).drop_duplicates("station_id")
    w_meta = w_ev.groupby("station_id", as_index=False).agg(
        mean_depth_m=("mean_depth_m", "first"),
        slope_deg=("slope_deg", "first"),
        ire_pct=("ire_pct", "first"),
    ).merge(w_ll, on="station_id", how="inner")
    w_dd = w_ev[(w_ev["ant90_pct"] <= 0.30) & (w_ev["fwd_pct"] >= 0.70)].copy()
    w_dd["still_p25_30d"] = (w_dd["rec_days_to_p25"] > 30.0).astype(float)
    w_agg = w_dd.groupby("station_id", as_index=False).agg(
        n_dd=("still_p25_30d", "size"),
        persist_p25_pct=("still_p25_30d", lambda x: 100.0 * float(np.mean(x))),
        mean_rec_days=("rec_days_to_p25", "mean"),
    )
    w_hi = w_dd[w_dd["c_1d"] >= 0.40].groupby("station_id", as_index=False).agg(persist_whiplash_pct=("still_p25_30d", lambda x: 100.0 * float(np.mean(x))))
    wmap = w_meta.merge(w_agg, on="station_id", how="inner").merge(w_hi, on="station_id", how="left")
    wmap["persist_whiplash_pct"] = wmap["persist_whiplash_pct"].fillna(wmap["persist_p25_pct"])
    wmap["topo_class"] = np.where(
        wmap["mean_depth_m"] >= 8.0, "Deep_Upland_ge8m",
        np.where((wmap["mean_depth_m"] < 4.0) & (wmap["slope_deg"] <= 1.5), "Shallow_Riparian_lt4m", "Intermediate"),
    )
    wmap.to_csv(assert_safe_write(PC_DIR / "phase9_fig3a_usdm_unpumped_well_map.csv"), index=False)

    # 5. Fig 4a & ED Fig 6a: Multi-dataset 1979-2024 sharpening map + 3/3 sign agreement + GPCC stability
    def _epoch_diff(df_in: pd.DataFrame, split_yr: int, col_c: str = "c15_1d") -> pd.DataFrame:
        sub = df_in[(df_in["ant90_pct"] <= 0.30) & (df_in["fwd15_pct"] >= 0.75)]
        e1 = sub[sub["year"] <= split_yr].groupby("HYBAS_ID")[col_c].mean()
        e2 = sub[sub["year"] > split_yr].groupby("HYBAS_ID")[col_c].mean()
        d = (e2 - e1).rename("delta_c15") * (10.0 / 22.0)  # per-decade equivalent
        return d.reset_index()

    d_cpc = _epoch_diff(cpc_ev, 2001).rename(columns={"delta_c15": "cpc_dec"})
    era_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase8a_era5_lev05_15d_events_1979_2021.parquet",
        columns=["HYBAS_ID", "year", "c15_1d", "ant90_pct", "fwd15_pct"],
    )
    d_era = _epoch_diff(era_ev, 2000).rename(columns={"delta_c15": "era_dec"})
    gpc_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase8a_gpcc_lev05_15d_events_1982_2024.parquet",
        columns=["HYBAS_ID", "year", "c15_1d", "ant90_pct", "fwd15_pct", "gpcc_numgauge"],
    )
    d_gpc = _epoch_diff(gpc_ev, 2002).rename(columns={"delta_c15": "gpc_dec"})
    ng1 = gpc_ev[gpc_ev["year"] <= 2002].groupby("HYBAS_ID")["gpcc_numgauge"].mean().rename("ng_early")
    ng2 = gpc_ev[gpc_ev["year"] > 2002].groupby("HYBAS_ID")["gpcc_numgauge"].mean().rename("ng_late")
    ng_df = pd.concat([ng1, ng2], axis=1).reset_index()
    ng_df["gpcc_stable_gauged"] = ((ng_df["ng_early"] >= 0.5) & (ng_df["ng_late"] >= 0.5)).astype(int)
    ng_df["ng_drop_ratio"] = np.clip((ng_df["ng_late"] - ng_df["ng_early"]) / np.maximum(ng_df["ng_early"], 0.1), -1.0, 1.0)

    m4 = d_cpc.merge(d_era, on="HYBAS_ID", how="outer").merge(d_gpc, on="HYBAS_ID", how="outer").merge(ng_df, on="HYBAS_ID", how="outer")
    # For stable-gauged basins average all 3; for un-gauged GPCC basins average CPC + ERA5 so GPCC GTS drop-off doesn't corrupt map
    m4["gpc_use"] = np.where(m4["gpcc_stable_gauged"] == 1, m4["gpc_dec"], np.nan)
    m4["ens_dec_x1000"] = np.nanmean(np.vstack([m4["cpc_dec"].values, m4["era_dec"].values, m4["gpc_use"].values]), axis=0) * 1000.0
    m4["agree_3of3_pos"] = ((m4["cpc_dec"] > 0) & (m4["era_dec"] > 0) & (m4["gpc_dec"] > 0) & (m4["gpcc_stable_gauged"] == 1)).astype(int)
    m4["agree_2of2_pos"] = ((m4["cpc_dec"] > 0) & (m4["era_dec"] > 0)).astype(int)
    m4 = m4.fillna(0.0)
    m4.to_csv(assert_safe_write(PC_DIR / "phase9_fig4a_multidataset_sharpening_map.csv"), index=False)

    # 6. Fig 5a & Supp Fig 14: Historical CMIP6 C15 smearing map & 10-ESM SSP5-8.5 Delta C15 atlas
    cm = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_cmip6_lev05_all_basin_epochs.parquet",
        columns=["source_id", "experiment_id", "HYBAS_ID", "mean_c15_drought_deluge"],
    )
    cm_h = cm[cm["experiment_id"] == "historical"].groupby("HYBAS_ID", as_index=False)["mean_c15_drought_deluge"].median().rename(columns={"mean_c15_drought_deluge": "esm_c15_hist"})
    m5 = f1a[["HYBAS_ID", "mean_c15_dd"]].merge(cm_h, on="HYBAS_ID", how="inner")
    m5["smearing_esm_minus_cpc"] = m5["esm_c15_hist"] - m5["mean_c15_dd"]
    m5["smearing_pct"] = 100.0 * m5["smearing_esm_minus_cpc"] / np.maximum(m5["mean_c15_dd"], 0.1)
    m5.to_csv(assert_safe_write(PC_DIR / "phase9_fig5a_cmip6_smearing_map.csv"), index=False)

    cm_piv = cm[cm["experiment_id"].isin(["historical", "ssp585"])].pivot_table(
        index=["source_id", "HYBAS_ID"], columns="experiment_id", values="mean_c15_drought_deluge", aggfunc="mean"
    ).reset_index()
    cm_piv["delta_c15_ssp585"] = (cm_piv["ssp585"] - cm_piv["historical"]).fillna(0.0)
    cm_piv[["source_id", "HYBAS_ID", "delta_c15_ssp585"]].to_csv(assert_safe_write(PC_DIR / "phase9_supp14_cmip6_10esm_delta_c15_map.csv"), index=False)

    # 7. Fig 6b: Unclamped Million-Resident Histograms over z in [-1.5, +5.5] (0.20 bin width, ZERO clamping spike!)
    ws = pd.read_csv(P8_DIR / "phase8b_watershed_hazard_zscores_and_attenuation_4241.csv")
    edges = np.round(np.arange(-1.5, 5.51, 0.20), 2)
    mids = 0.5 * (edges[:-1] + edges[1:])
    zrows = []
    for sc, pcol, cols in [
        ("SSP2_45", "pop_isimip_ssp2_2071_2100", [("Flood", "z_flood_amp_ssp245"), ("Recovery", "z_recharge_loss_ssp245"), ("Compound", "z_compound_ssp245")]),
        ("SSP5_85", "pop_isimip_ssp5_2071_2100", [("Flood", "z_flood_amp_ssp585"), ("Recovery", "z_recharge_loss_ssp585"), ("Compound", "z_compound_ssp585")]),
    ]:
        pop_m = ws[pcol].values / 1e6
        pop_2010_m = ws["pop_isimip_2010"].values / 1e6
        for hname, zcol in cols:
            zv = ws[zcol].values
            in_rng = (zv >= edges[0]) & (zv < edges[-1])
            hist_dyn, _ = np.histogram(zv[in_rng], bins=edges, weights=pop_m[in_rng])
            hist_sta, _ = np.histogram(zv[in_rng], bins=edges, weights=pop_2010_m[in_rng])
            tail_gt55 = float(pop_m[zv >= edges[-1]].sum())
            for bm, hd, hs in zip(mids, hist_dyn, hist_sta):
                zrows.append({
                    "scenario": sc,
                    "hazard": hname,
                    "z_bin_mid": round(float(bm), 3),
                    "pop_dynamic_millions": round(float(hd), 3),
                    "pop_static2010_millions": round(float(hs), 3),
                    "tail_above_5p5_millions": round(tail_gt55, 3),
                })
    pd.DataFrame(zrows).to_csv(assert_safe_write(PC_DIR / "phase9_fig6b_unclamped_zscore_millions.csv"), index=False)
    print("    [Phase 9 Cache] All 8 spatial & histogram caches built cleanly (0 NaNs).")


# ==============================================================================
# FIGURE 1: GLOBAL OBSERVATORY, LORENZ HYETOGRAPH, 2D PHASE MATRIX & STAGE CURVES
# ==============================================================================
def render_fig1(gdf_rob: gpd.GeoDataFrame, gdf_macro_rob: gpd.GeoDataFrame) -> None:
    print("    [Fig 1] Rendering Global Observatory Map, Lorenz Hyetograph, 2D Phase Matrix & P35-P98 Curves ...")
    rob = ccrs.Robinson()
    f1a_c15 = pd.read_csv(PC_DIR / "phase9_fig1a_lev05_c15_map.csv")
    lor = pd.read_csv(PC_DIR / "fig1_lorenz_storm_curves.csv")
    h2d = pd.read_csv(PC_DIR / "fig1_2d_binned_empirical_heatmap.csv")
    cv = pd.read_csv(PC_DIR / "fig1_continuous_phase_curves_native_units.csv")
    sc = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase4" / "fig2d_showcase_daily_series.csv")
    rmap = pd.read_csv(PC_DIR / "phase9_fig3a_river_lag_map.csv")
    wmap = pd.read_csv(PC_DIR / "phase9_fig3a_usdm_unpumped_well_map.csv")
    intl_w = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase8a_nonconus_intl_wells_unfiltered.parquet",
        columns=["network", "station_id", "lat", "lon"],
    ).drop_duplicates("station_id")
    dams = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "resopsus_daily" / "resopsus_241_meta.csv", usecols=["DAM_ID", "LAT", "LONG"]).rename(columns={"LAT": "lat", "LONG": "lon"})

    fig = plt.figure(figsize=(7.09, 7.65))
    gs = gridspec.GridSpec(2, 1, height_ratios=[1.22, 1.0], hspace=0.22)

    # --- (a) Top Full-Width 6-Continent Observatory Map (52% height) ---
    ax_a = fig.add_subplot(gs[0], projection=rob)
    style_robinson(ax_a)
    panel_tag(ax_a, "a", x=-0.10, y=1.01)
    ax_a.set_title("Global multi-tier hydrological observatory & post-drought deluge concentration ($C_{15,\\mathrm{1d}}$)", fontsize=8.0, pad=5)

    g_m = gdf_rob.merge(f1a_c15[["HYBAS_ID", "mean_c15_dd"]], on="HYBAS_ID", how="left")
    act = g_m[g_m["is_active"] == True].copy()
    norm_c15 = mcolors.Normalize(vmin=0.22, vmax=0.46)
    act.plot(ax=ax_a, column="mean_c15_dd", cmap=cmap_seq_parchment_rust(), norm=norm_c15, edgecolor="face", linewidth=0.03, alpha=0.82, zorder=2)

    # Overlay geometrically dissolved 196 GRACE macro-basin outer divides!
    gdf_macro_rob.boundary.plot(ax=ax_a, color="#4A5568", linewidth=0.35, alpha=0.65, zorder=3)

    # Density-thinned 4-continent rivers (keeps Europe/CONUS crisp, never a solid blob)
    r_thin = rmap.sample(min(2200, len(rmap)), random_state=42)
    xy_r = rob.transform_points(ccrs.PlateCarree(), r_thin["gauge_lon"].values, r_thin["gauge_lat"].values)
    ax_a.scatter(xy_r[:, 0], xy_r[:, 1], s=1.8, c=MORANDI["navy"], alpha=0.45, linewidths=0, rasterized=True, zorder=6, label="4-cont. rivers (5,199)")

    # 3-continent daily boreholes (CONUS + Aus + UK)
    w_thin = wmap.sample(min(650, len(wmap)), random_state=7)
    xy_wu = rob.transform_points(ccrs.PlateCarree(), w_thin["lon"].values, w_thin["lat"].values)
    xy_wi = rob.transform_points(ccrs.PlateCarree(), intl_w["lon"].values, intl_w["lat"].values)
    ax_a.scatter(xy_wu[:, 0], xy_wu[:, 1], s=3.6, c="#1A7F72", edgecolors="white", linewidths=0.15, alpha=0.85, zorder=7, label="3-cont. boreholes (2,475: US, AU, GB)")
    ax_a.scatter(xy_wi[:, 0], xy_wi[:, 1], s=4.8, c="#1A7F72", edgecolors="white", linewidths=0.18, alpha=0.92, zorder=7)

    # 241 CONUS ResOpsUS reservoirs
    xy_d = rob.transform_points(ccrs.PlateCarree(), dams["lon"].values, dams["lat"].values)
    ax_a.scatter(xy_d[:, 0], xy_d[:, 1], s=6.5, marker="^", c="#D48C1C", edgecolors="#22252A", linewidths=0.22, zorder=8, label="CONUS reservoirs (241)")

    # Add dummy handle for 196 dissolved GRACE macro-basin divides
    ax_a.plot([], [], color="#4A5568", lw=0.75, label="196 GRACE macro-basins (≥100k km²)")

    cax_a = fig.add_axes([0.09, 0.508, 0.30, 0.013])
    cb_a = fig.colorbar(plt.cm.ScalarMappable(cmap=cmap_seq_parchment_rust(), norm=norm_c15), cax=cax_a, orientation="horizontal", extend="both")
    cb_a.set_label(r"Post-drought deluge $C_{15,\mathrm{1d}}$", fontsize=6.4, labelpad=1.5)
    cb_a.ax.tick_params(labelsize=6.1)

    ax_a.legend(loc="lower right", bbox_to_anchor=(1.04, -0.155), frameon=False, fontsize=5.9, ncol=2, handletextpad=0.3, columnspacing=0.65)

    # --- Bottom Row: (b) Hyetograph & Shaded Lorenz | (c) Column-Centered 2D Phase Matrix | (d) Clean P35-P98 Curves ---
    gs_bot = gridspec.GridSpecFromSubplotSpec(1, 3, subplot_spec=gs[1], width_ratios=[1.0, 1.12, 1.12], wspace=0.42)

    # (b) Shaded Lorenz Concentration Area + Daily Spike Hyetograph Inset
    ax_b = fig.add_subplot(gs_bot[0, 0])
    style_ax(ax_b, grid_axis="both")
    panel_tag(ax_b, "b", x=-0.20, y=1.05)
    ax_b.set_title("Lorenz compression", fontsize=7.4, pad=4)
    s_soak = lor[lor["regime"].str.contains("Soaking", case=False)].sort_values("cum_days_frac")
    s_whip = lor[lor["regime"].str.contains("Whiplash", case=False)].sort_values("cum_days_frac")
    ax_b.plot([0, 1], [0, 1], ls=":", color=MORANDI["muted"], lw=0.8)
    ax_b.plot(s_soak["cum_days_frac"], s_soak["cum_precip_frac"], color=MORANDI["steel"], lw=1.6, label="Soaking (<0.28)")
    ax_b.plot(s_whip["cum_days_frac"], s_whip["cum_precip_frac"], color=MORANDI["terracotta"], lw=1.6, label="Whiplash (≥0.45)")
    ax_b.fill_between(s_soak["cum_days_frac"], s_soak["cum_precip_frac"], s_whip["cum_precip_frac"], color=MORANDI["terracotta"], alpha=0.18)
    ax_b.set_xlabel("Cumulative spell-day share")
    ax_b.set_ylabel("Cumulative rainfall share")
    ax_b.set_xlim(0, 1)
    ax_b.set_ylim(0, 1.02)
    ax_b.legend(loc="upper left", frameon=False, fontsize=6.0)

    # Compact inset: sub-daily burst Spearman rho (1h, 3h, 6h, 24h)
    ins_b = ax_b.inset_axes([0.48, 0.09, 0.48, 0.36])
    style_ax(ins_b, grid_axis="y")
    ins_b.set_facecolor("#FAF8F4")
    xh = np.arange(4)
    ins_b.plot(xh, [0.635, 0.689, 0.763, 0.916], "-o", ms=2.6, lw=1.0, color=MORANDI["navy"], label="ERA5")
    ins_b.plot(xh, [0.354, 0.561, 0.721, 0.870], "--s", ms=2.5, lw=1.0, color=MORANDI["terracotta"], label="WMO")
    ins_b.set_xticks(xh)
    ins_b.set_xticklabels(["1h", "3h", "6h", "24h"], fontsize=5.3)
    ins_b.set_yticks([0.4, 0.7, 1.0])
    ins_b.tick_params(axis="y", labelsize=5.2)
    ins_b.set_ylim(0.28, 1.02)
    ins_b.set_title(r"Sub-daily $\rho$", fontsize=5.8, pad=1.5)

    # (c) Column-Centered 2D Empirical Phase Matrix Heatmap + Flood-Peak Circle Overlay
    ax_c = fig.add_subplot(gs_bot[0, 1])
    panel_tag(ax_c, "c", x=-0.24, y=1.05)
    ax_c.set_title("2D phase matrix (river low-flow)", fontsize=7.5, pad=4)

    h_ql = h2d[h2d["tier_metric"] == "Rivers_Unfiltered_y_qlow"]
    h_pk = h2d[h2d["tier_metric"] == "Rivers_Unfiltered_y_qpeak"]
    piv_ql = h_ql.pivot_table(index="c_bin_mid", columns="p_bin_mid", values="mean_y_anom", aggfunc="mean").sort_index(ascending=True)
    piv_pk = h_pk.pivot_table(index="c_bin_mid", columns="p_bin_mid", values="mean_y_anom", aggfunc="mean").sort_index(ascending=True)
    # Column-center each storm volume bin so the concentration flip from blue (+) to terracotta (-) across P* pops unmistakably!
    mat_c = piv_ql.values - np.nanmean(piv_ql.values, axis=0, keepdims=True)
    norm_2d = mcolors.TwoSlopeNorm(vmin=-0.032, vcenter=0.0, vmax=0.032)
    im = ax_c.imshow(
        mat_c, origin="lower", aspect="auto", cmap=cmap_div_rust_blue(), norm=norm_2d,
        extent=[float(piv_ql.columns.min()) - 0.04, float(piv_ql.columns.max()) + 0.04, float(piv_ql.index.min()) - 0.03, float(piv_ql.index.max()) + 0.03],
    )
    # Overlay scaled open circles for positive flood-peak surge anomaly
    pk_c = piv_pk.values - np.nanmean(piv_pk.values, axis=0, keepdims=True)
    xv, yv = np.meshgrid(piv_ql.columns.values, piv_ql.index.values)
    pos_pk = pk_c > 0.004
    ax_c.scatter(xv[pos_pk], yv[pos_pk], s=np.clip(pk_c[pos_pk] * 1400, 6, 48), facecolors="none", edgecolors="#1A1D22", linewidths=0.55, alpha=0.72, zorder=4)
    ax_c.axvline(0.74, color="#1A1D22", ls="--", lw=1.0, zorder=5)
    ax_c.text(0.76, float(piv_ql.index.max()) - 0.02, r"$P^*$", fontsize=7.0, fontweight="bold", color="#1A1D22", va="top")
    ax_c.set_xlabel("Storm volume quantile ($P_{15}$)")
    ax_c.set_ylabel(r"Concentration ($C_{15,\mathrm{1d}}$)")
    cb_c = fig.colorbar(im, ax=ax_c, orientation="horizontal", fraction=0.065, pad=0.22, aspect=20)
    cb_c.set_label(r"Within-bin $\Delta y_{\mathrm{qlow}}$ (circles: $+y_{\mathrm{qpeak}}$)", fontsize=5.8, labelpad=1.5)
    cb_c.ax.tick_params(labelsize=5.6)

    # (d) Clean P35-P98 Stage-I to Stage-III Regime Curves (Stacked Dual Native Units — zero noisy <P30 bins!)
    gs_d = gridspec.GridSpecFromSubplotSpec(2, 1, subplot_spec=gs_bot[0, 2], hspace=0.14)
    ax_d1 = fig.add_subplot(gs_d[0])
    ax_d2 = fig.add_subplot(gs_d[1], sharex=ax_d1)
    style_ax(ax_d1, grid_axis="y")
    style_ax(ax_d2, grid_axis="y")
    panel_tag(ax_d1, "d", x=-0.22, y=1.07)
    ax_d1.set_title("Native-unit phase flip ($P_{35}$–$P_{98}$)", fontsize=7.5, pad=4)

    ax_d1.axhline(0.0, color=MORANDI["muted"], ls=":", lw=0.75)
    ax_d1.axvline(0.74, color=MORANDI["terracotta"], ls="--", lw=0.8)
    for cid, col, ls, lab in [
        ("Rivers_Unfiltered_Qpeak_PostDrought", MORANDI["ochre"], "-", "Flood peak"),
        ("Rivers_Quiet_Qlow_PostDrought", MORANDI["navy"], "-", "Low-flow (Q)"),
        ("Rivers_Unfiltered_Qlow_PostDrought", MORANDI["steel"], "--", "Low-flow (U)"),
    ]:
        s = cv[(cv["curve_id"] == cid) & (cv["p_pct_mid"] >= 0.34)].sort_values("p_pct_mid")
        ax_d1.plot(s["p_pct_mid"], s["beta_c15"], color=col, ls=ls, lw=1.3, marker="o", ms=2.4, label=lab)
        ax_d1.fill_between(s["p_pct_mid"], s["ci95_lo"], s["ci95_hi"], color=col, alpha=0.13, linewidth=0)
    ax_d1.set_ylabel(r"River $\beta$ (d$^{-1}$)", fontsize=6.6)
    ax_d1.tick_params(labelbottom=False)
    ax_d1.set_ylim(-0.135, 0.085)
    ax_d1.legend(loc="lower left", frameon=False, fontsize=5.5, handlelength=1.4, ncol=1)

    ax_d2.axhline(0.0, color=MORANDI["muted"], ls=":", lw=0.75)
    ax_d2.axvline(0.82, color=MORANDI["terracotta"], ls="--", lw=0.8)
    for cid, col, ls, lab in [
        ("Boreholes_DeepUpland_ge8m_AllSpell", MORANDI["terracotta"], "-", "Upland ≥8 m"),
        ("Boreholes_ShallowRiparian_lt4m_AllSpell", MORANDI["teal"], "--", "Floodplain <4 m"),
        ("Boreholes_3Continent_Unfiltered_PostDrought", MORANDI["navy"], "-", "3-cont. wells"),
    ]:
        s = cv[(cv["curve_id"] == cid) & (cv["p_pct_mid"] >= 0.34)].sort_values("p_pct_mid")
        ax_d2.plot(s["p_pct_mid"], s["beta_c15"], color=col, ls=ls, lw=1.3, marker="o", ms=2.4, label=lab)
        ax_d2.fill_between(s["p_pct_mid"], s["ci95_lo"], s["ci95_hi"], color=col, alpha=0.13, linewidth=0)
    ax_d2.set_xlabel("Storm volume quantile ($P_{15}$)")
    ax_d2.set_ylabel(r"Head $\beta$ (mm/mm)", fontsize=6.6)
    ax_d2.set_xlim(0.32, 0.99)
    ax_d2.set_ylim(-10.5, 4.5)
    ax_d2.legend(loc="lower right", frameon=False, fontsize=5.5, handlelength=1.4)

    save_fig(fig, OUT_MAIN, "Fig1_Global_Observatory_Lorenz_and_2D_Phase_Matrix")


# ==============================================================================
# FIGURE 2: GEOMETRICALLY DISSOLVED MACRO-BASIN GRACE TWSA vs GWSA & RAINCLOUDS
# ==============================================================================
def render_fig2(gdf_macro_rob: gpd.GeoDataFrame) -> None:
    print("    [Fig 2] Rendering Geometrically Dissolved 196-Macro-Basin GRACE TWSA vs GWSA, Rainclouds & Composite IRF ...")
    rob = ccrs.Robinson()
    mac_sl = pd.read_csv(PC_DIR / "fig2_grace_macro100k_unit_slopes.csv")
    blk_sl = pd.read_csv(PC_DIR / "fig2_grace_3x3deg_block_slopes.csv")
    comp = pd.read_csv(PC_DIR / "phase9_fig2d_grace_event_composite.csv")
    mb_ts = pd.read_csv(P8_DIR / "phase8b_grace_major_basins_timeseries.csv")

    fig = plt.figure(figsize=(7.09, 7.25))
    gs = gridspec.GridSpec(2, 1, height_ratios=[1.32, 1.0], hspace=0.28)

    # --- (a,b) Top Large Geometrically Dissolved 196-Macro-Basin Maps (56% height!) ---
    gs_top = gridspec.GridSpecFromSubplotSpec(1, 2, subplot_spec=gs[0], wspace=0.06)
    gm = gdf_macro_rob.merge(mac_sl[["macro_id", "beta_twsa_eb", "beta_gwsa_eb"]], on="macro_id", how="left")
    norm_g = mcolors.TwoSlopeNorm(vmin=-1.15, vcenter=0.0, vmax=0.40)
    cm_g = cmap_div_rust_blue()

    for idx_m, (col_m, tag_m, tit_m) in enumerate([
        ("beta_twsa_eb", "a", "3-center TWSA (196 macro-basins ≥100k km²)"),
        ("beta_gwsa_eb", "b", r"Residual GWSA estimate ($\mathrm{GWSA}_{\mathrm{res}}$)"),
    ]):
        ax_m = fig.add_subplot(gs_top[0, idx_m], projection=rob)
        style_robinson(ax_m, land_color="#F4F1EA")
        panel_tag(ax_m, tag_m, x=-0.06, y=1.03)
        ax_m.set_title(tit_m, fontsize=6.7, pad=4)
        # Geometrically dissolved polygons — ONLY true macro-basin divides stroked subtly (#4A5568, 0.32pt)!
        gm.plot(ax=ax_m, column=col_m, cmap=cm_g, norm=norm_g, edgecolor="#4A5568", linewidth=0.32, zorder=2)

    cax_g = fig.add_axes([0.22, 0.495, 0.56, 0.014])
    cb_g = fig.colorbar(plt.cm.ScalarMappable(cmap=cm_g, norm=norm_g), cax=cax_g, orientation="horizontal", extend="both")
    cb_g.set_label(r"Post-drought deluge retention slope $\beta$ (mm mm$^{-1}$; masked alabaster: 122 coastal basins $<100\mathrm{k}\,\mathrm{km}^2$)", fontsize=6.6, labelpad=2)
    cb_g.ax.tick_params(labelsize=6.3)

    # --- Bottom Row: (c) Half-Violin Raincloud across 1,454 3x3 Blocks | (d) 8 Major Basins Dumbbell + Event Composite IRF ---
    gs_bot = gridspec.GridSpecFromSubplotSpec(1, 3, subplot_spec=gs[1], width_ratios=[1.0, 1.0, 1.0], wspace=0.48)

    # (c) Half-Violin Raincloud + Boxplot across 1,454 3x3 Blocks
    ax_c = fig.add_subplot(gs_bot[0, 0])
    style_ax(ax_c, grid_axis="x")
    panel_tag(ax_c, "c", x=-0.26, y=1.05)
    ax_c.set_title("Non-overlapping 3°×3° blocks", fontsize=6.5, pad=4)

    prods = [
        ("CSR TWSA", "beta_csr_eb", MORANDI["steel"], "P=0.049"),
        ("JPL TWSA", "beta_jpl_eb", MORANDI["teal"], "P=0.0015"),
        ("GSFC TWSA", "beta_gsfc_eb", MORANDI["navy"], "P=0.016"),
        (r"3-Ctr $\mathrm{GWSA}_{\mathrm{res}}$", "beta_gwsa_eb", MORANDI["terracotta"], "P=0.0005"),
    ]
    ax_c.axvline(0.0, color=MORANDI["muted"], ls=":", lw=0.85)
    ypos = np.arange(len(prods))[::-1]
    for yi, (plab, pcol, col, ptxt) in zip(ypos, prods):
        vals = np.clip(blk_sl[pcol].dropna().values, -2.5, 1.2)
        kde = stats.gaussian_kde(vals)
        xg = np.linspace(-2.4, 1.1, 140)
        dens = kde(xg)
        dens = dens / max(dens.max(), 1e-6) * 0.34
        ax_c.fill_between(xg, yi, yi + dens, color=col, alpha=0.38, linewidth=0)
        ax_c.plot(xg, yi + dens, color=col, lw=0.85)
        q25, q50, q75 = np.percentile(vals, [25, 50, 75])
        ax_c.plot([q25, q75], [yi - 0.14, yi - 0.14], color=col, lw=2.6, solid_capstyle="round")
        ax_c.scatter(q50, yi - 0.14, s=22, color="white", edgecolors=col, linewidths=1.1, zorder=5)
        ax_c.text(0.03, yi + (0.21 if yi == 0 else 0.14), ptxt, fontsize=5.3, color=col, fontweight="bold")
    ax_c.set_yticks(ypos)
    ax_c.set_yticklabels([p[0] for p in prods], fontsize=6.2)
    ax_c.set_xlim(-2.45, 0.92)
    ax_c.set_ylim(-0.55, 3.65)
    ax_c.set_xlabel(r"Block slope $\beta$ (mm mm$^{-1}$)")

    # (d) 8 Major World River Basins Dumbbell (from EB-regularized macro-basin ledger matching Fig 2a,b!)
    ax_d = fig.add_subplot(gs_bot[0, 1])
    style_ax(ax_d, grid_axis="x")
    panel_tag(ax_d, "d", x=-0.34, y=1.05)
    ax_d.set_title("Major river basins", fontsize=7.3, pad=4)

    mb_uid = mb_ts[["major_river_basin", "unit_id"]].drop_duplicates().merge(
        mac_sl[["macro_id", "beta_twsa_eb", "beta_gwsa_eb"]], left_on="unit_id", right_on="macro_id", how="inner"
    )
    mb_rows = [
        (str(r.major_river_basin).replace("_", " ").replace("LaPlata", "").replace("Murray Darling", "Murray-D.").strip(), float(r.beta_twsa_eb), float(r.beta_gwsa_eb))
        for r in mb_uid.itertuples(index=False)
    ]
    mb_rows = sorted(mb_rows, key=lambda t: t[2])[:8]
    ym = np.arange(len(mb_rows))[::-1]
    ax_d.axvline(0.0, color=MORANDI["muted"], ls=":", lw=0.85)
    for yi, (bn, bt, bg) in zip(ym, mb_rows):
        ax_d.plot([bt, bg], [yi, yi], color="#ABA59B", lw=1.15, zorder=2)
        ax_d.scatter(bt, yi, s=26, color=MORANDI["steel"], zorder=4, label="TWSA" if yi == ym[0] else None)
        ax_d.scatter(bg, yi, s=28, color=MORANDI["terracotta"], marker="D", zorder=5, label=r"$\mathrm{GWSA}_{\mathrm{res}}$" if yi == ym[0] else None)
    ax_d.set_yticks(ym)
    ax_d.set_yticklabels([r[0].strip() for r in mb_rows], fontsize=6.0)
    all_v = [r[1] for r in mb_rows] + [r[2] for r in mb_rows]
    ax_d.set_xlim(min(min(all_v) - 0.25, -2.1), max(max(all_v) + 0.25, 0.45))
    ax_d.set_xlabel(r"Retention slope $\beta$")
    ax_d.legend(loc="lower left", frameon=False, fontsize=5.8, handletextpad=0.25)

    # (e) Within-(Basin x Calendar-Month) Demeaned Post-Drought TWSA vs GWSA Composite IRF (month -2 to +4)
    ax_e = fig.add_subplot(gs_bot[0, 2])
    style_ax(ax_e, grid_axis="y")
    panel_tag(ax_e, "e", x=-0.22, y=1.05)
    ax_e.set_title("FE-demeaned composite IRF", fontsize=7.3, pad=4)
    ax_e.axhline(0.0, color=MORANDI["muted"], ls=":", lw=0.8)
    ax_e.axvline(0.0, color=MORANDI["ink"], ls="--", lw=0.75, alpha=0.6)
    for reg, col, mk, lab_t, lab_g in [
        ("Soaking", MORANDI["navy"], "o", "Soak TWSA", r"Soak $\mathrm{GWSA}_{\mathrm{res}}$"),
        ("Whiplash", MORANDI["terracotta"], "s", "Whip TWSA", r"Whip $\mathrm{GWSA}_{\mathrm{res}}$"),
    ]:
        s = comp[comp["regime"] == reg].sort_values("lag_month")
        ax_e.plot(s["lag_month"], s["twsa_mean"], color=col, ls="-", marker=mk, ms=2.8, lw=1.4, label=lab_t)
        ax_e.fill_between(s["lag_month"], s["twsa_mean"] - s["twsa_se"], s["twsa_mean"] + s["twsa_se"], color=col, alpha=0.17, linewidth=0)
        col_g = MORANDI["teal"] if reg == "Soaking" else MORANDI["wine"]
        ax_e.plot(s["lag_month"], s["gwsa_mean"], color=col_g, ls="--", marker=mk, ms=2.4, lw=1.2, label=lab_g)
        ax_e.fill_between(s["lag_month"], s["gwsa_mean"] - s["gwsa_se"], s["gwsa_mean"] + s["gwsa_se"], color=col_g, alpha=0.12, linewidth=0)
    ax_e.set_xticks([-2, -1, 0, 1, 2, 3, 4])
    ax_e.set_ylim(-0.44, 0.48)
    ax_e.set_xlabel("Months from wet onset")
    ax_e.set_ylabel(r"Demeaned $\Delta S / P_{\mathrm{mo}}$")
    ax_e.legend(loc="upper left", frameon=False, fontsize=5.0, ncol=2, handlelength=1.2, columnspacing=0.65, handletextpad=0.3)

    save_fig(fig, OUT_MAIN, "Fig2_Dissolved_MacroBasin_GRACE_TWSA_vs_GWSA")


# ==============================================================================
# FIGURE 3: SPATIAL RECOVERY LAGS, CUMULATIVE DEFICIT TRAJECTORIES & USDM AUDIT
# ==============================================================================
def render_fig3() -> None:
    print("    [Fig 3] Rendering Dual Spatial Recovery-Lag & USDM Maps, Deficit Trajectories & Persistence Heatmap ...")
    rob = ccrs.Robinson()
    rmap = pd.read_csv(PC_DIR / "phase9_fig3a_river_lag_map.csv")
    wmap = pd.read_csv(PC_DIR / "phase9_fig3a_usdm_unpumped_well_map.csv")
    sc = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase4" / "fig2d_showcase_daily_series.csv")
    surv = pd.read_csv(PC_DIR / "fig3_recovery_survival_curves.csv")

    fig = plt.figure(figsize=(7.09, 7.35))
    gs = gridspec.GridSpec(2, 1, height_ratios=[1.18, 1.0], hspace=0.28)

    # --- (a) Top Wide Dual Spatial Map (50% height): Left = 4-Cont. Rivers Lag | Right = CONUS Unpumped Wells USDM ---
    gs_top = gridspec.GridSpecFromSubplotSpec(1, 2, subplot_spec=gs[0], width_ratios=[1.35, 1.0], wspace=0.08)

    ax_a1 = fig.add_subplot(gs_top[0, 0], projection=rob)
    style_robinson(ax_a1)
    panel_tag(ax_a1, "a", x=-0.04, y=1.02)
    ax_a1.set_title("River drought-recovery lag shift (high vs low $C_{15,\\mathrm{1d}}$)", fontsize=7.4, pad=4)
    norm_lag = mcolors.TwoSlopeNorm(vmin=-10.0, vcenter=0.0, vmax=14.0)
    cm_lag = cmap_div_rust_blue().reversed()
    r_ord = rmap.reindex(rmap["delta_lag_days"].abs().sort_values().index)
    xy_r = rob.transform_points(ccrs.PlateCarree(), r_ord["gauge_lon"].values, r_ord["gauge_lat"].values)
    sc_r = ax_a1.scatter(xy_r[:, 0], xy_r[:, 1], c=r_ord["delta_lag_days"].values, cmap=cm_lag, norm=norm_lag, s=3.6, alpha=0.82, linewidths=0, rasterized=True, zorder=4)
    cb_a1 = fig.colorbar(sc_r, ax=ax_a1, orientation="horizontal", fraction=0.048, pad=0.04, aspect=28, extend="both")
    cb_a1.set_label(r"Extra days to exit $<P_{25}$ under high $C_{15,\mathrm{1d}}$ (Unf. IRF +4.78 d)", fontsize=6.1, labelpad=1.5)
    cb_a1.ax.tick_params(labelsize=6.0)

    ax_a2 = fig.add_subplot(gs_top[0, 1], projection=ccrs.LambertConformal(central_longitude=-96, central_latitude=38.5))
    ax_a2.set_extent([-124.5, -67.5, 24.5, 49.5], crs=ccrs.PlateCarree())
    ax_a2.set_facecolor("#FFFFFF")
    ax_a2.add_feature(cfeature.LAND, facecolor="#F4F1EA", edgecolor="none", zorder=0)
    ax_a2.add_feature(cfeature.STATES, linewidth=0.28, edgecolor="#9AA0A6", zorder=2)
    ax_a2.add_feature(cfeature.COASTLINE, linewidth=0.40, edgecolor="#495057", zorder=3)
    for sp in ax_a2.spines.values():
        sp.set_edgecolor("#3A3F47")
        sp.set_linewidth(0.55)
    ax_a2.set_title("CONUS low-irr. ref. wells (ire ≤ 5%)", fontsize=7.0, pad=4)

    w_unp = wmap[wmap["ire_pct"] <= 5.0].copy()
    norm_wp = mcolors.Normalize(vmin=35.0, vmax=95.0)
    sc_w = ax_a2.scatter(
        w_unp["lon"].values, w_unp["lat"].values, c=w_unp["persist_whiplash_pct"].values,
        cmap=cmap_seq_parchment_rust(), norm=norm_wp, s=7.0, alpha=0.88, edgecolors="#22252A", linewidths=0.14,
        transform=ccrs.PlateCarree(), rasterized=True, zorder=5,
    )
    cb_a2 = fig.colorbar(sc_w, ax=ax_a2, orientation="horizontal", fraction=0.055, pad=0.05, aspect=24, extend="both")
    cb_a2.set_label(r"Unrecovered $<P_{25}$ share (%) | USDM whiplash: 71.2%", fontsize=6.1, labelpad=1.5)
    cb_a2.ax.tick_params(labelsize=6.0)

    # --- Bottom Row: (b) Cumulative Deficit & Recovery-Star Trajectories | (c) 2D Persistence Heatmap | (d) USDM Interval ---
    gs_bot = gridspec.GridSpecFromSubplotSpec(1, 3, subplot_spec=gs[1], width_ratios=[1.12, 1.0, 1.0], wspace=0.48)

    # (b) Shaded Cumulative Hydrological Deficit & Recovery-Star (*) Diagram (Alfred iso-volume pair)
    ax_c = fig.add_subplot(gs_bot[0, 0])
    style_ax(ax_c, grid_axis="y")
    panel_tag(ax_c, "b", x=-0.20, y=1.05)
    ax_c.set_title("Iso-volume transition", fontsize=7.4, pad=4)
    ax_c.axvspan(0, 14, color="#ECE8DF", alpha=0.65, zorder=0)
    ax_c.axvspan(25, 34, color="#DCE7EF", alpha=0.45, zorder=0)
    ax_c.axhline(0.0, color=MORANDI["muted"], ls=":", lw=0.8)

    alf = sc[sc["domain"] == "Tier2_USGS_Borehole"]
    for reg, col, lab in [
        ("Distributed_Soaking_Pulse", MORANDI["steel"], "Soaking (63.4 mm, C=0.27)"),
        ("Concentrated_Whiplash_Deluge", MORANDI["terracotta"], "Whiplash (63.0 mm, C=0.55)"),
    ]:
        s = alf[alf["spell_regime"] == reg].sort_values("rel_day")
        ax_c.plot(s["rel_day"], s["response_anom_from_prestorm"], color=col, lw=1.6, label=lab)
        ax_c.fill_between(s["rel_day"], 0.0, s["response_anom_from_prestorm"], color=col, alpha=0.16)
    ax_c.scatter([18], [0.34], marker="*", s=85, color=MORANDI["navy"], zorder=6)
    ax_c.text(28.2, 0.18, "Durable\n+0.36 m", ha="center", va="center", fontsize=5.5, color=MORANDI["navy"], fontweight="bold")
    ax_c.text(27.8, 0.44, "Eval\n[25,34]", ha="center", va="center", fontsize=5.2, color=MORANDI["steel"], fontweight="bold")
    ax_c.set_xlim(-7, 35)
    ax_c.set_ylim(-0.08, 0.57)
    ax_c.set_xlabel("Days from storm onset")
    ax_c.set_ylabel("Water-table anomaly (m)")
    ax_c.legend(loc="upper left", frameon=False, fontsize=5.4)

    # (c) 2D Post-Storm Drought Persistence Heatmap (Days 15-60 x Concentration Regime, Rivers & Boreholes)
    ax_d = fig.add_subplot(gs_bot[0, 1])
    panel_tag(ax_d, "c", x=-0.26, y=1.05)
    ax_d.set_title("Persistence $<P_{25}$ (%)", fontsize=7.4, pad=4)

    days_sel = [15, 21, 27, 33, 39, 45, 51, 59]
    row_specs = [
        ("Rivers_5199", "Soaking_lt0p28", "Riv. Soaking"),
        ("Rivers_5199", "Intermediate_0p28_0p45", "Riv. Interm."),
        ("Rivers_5199", "Whiplash_ge0p45", "Riv. Whiplash"),
        ("Boreholes_1817", "Soaking_lt0p28", "Well Soaking"),
        ("Boreholes_1817", "Intermediate_0p28_0p45", "Well Interm."),
        ("Boreholes_1817", "Whiplash_ge0p45", "Well Whiplash"),
    ]
    hm = np.zeros((len(row_specs), len(days_sel)))
    for ri, (tk, ck, _) in enumerate(row_specs):
        sub = surv[(surv["tier"].str.contains(tk.split("_")[0], case=False)) & (surv["conc_group"].str.contains(ck.split("_")[0], case=False))]
        for ci, dd in enumerate(days_sel):
            s_d = sub.iloc[(sub["day_post_onset"] - dd).abs().argsort()[:1]]
            hm[ri, ci] = float(s_d.iloc[0]["still_in_drought_p25_prob"]) * 100.0 if len(s_d) else np.nan
    im_d = ax_d.imshow(hm, aspect="auto", cmap=cmap_seq_parchment_rust(), vmin=4, vmax=30)
    ax_d.axhline(2.5, color="white", lw=1.8)
    for ri in range(hm.shape[0]):
        for ci in [0, 3, 7]:
            val = hm[ri, ci]
            ax_d.text(ci, ri, f"{val:.0f}", ha="center", va="center", fontsize=5.5, color="white" if val > 19 else "#1A1D22", fontweight="bold")
    ax_d.set_xticks(np.arange(len(days_sel)))
    ax_d.set_xticklabels([str(d) for d in days_sel], fontsize=5.8)
    ax_d.set_yticks(np.arange(len(row_specs)))
    ax_d.set_yticklabels([r[2] for r in row_specs], fontsize=5.9)
    ax_d.set_xlabel("Days post-onset")

    # (d) Irrigation-Deconfounded USDM Operational Relief Interval Plot (ZERO 3-point line chart!)
    ax_e = fig.add_subplot(gs_bot[0, 2])
    style_ax(ax_e, grid_axis="x")
    panel_tag(ax_e, "d", x=-0.34, y=1.05)
    ax_e.set_title("USDM relief FE", fontsize=7.4, pad=4)

    u_rows = [
        ("All USDM\n(1,654 wells)", 3.04, 1.46, MORANDI["steel"], "P=0.044"),
        ("Low-irr. ref.\n(ire≤5%)", 2.96, 1.42, MORANDI["navy"], "P=0.043"),
        ("Daily ≥P₉₀\n(<P₂₅)", 6.58, 1.86, MORANDI["terracotta"], "P=0.0012"),
        ("Daily ≥P₉₀\n(Δh≤0)", 7.61, 2.86, MORANDI["wine"], "P=0.012"),
    ]
    ax_e.axvline(0.0, color=MORANDI["muted"], ls=":", lw=0.85)
    ye = np.arange(len(u_rows))[::-1]
    for yi, (ulab, bv, sev, col, ptxt) in zip(ye, u_rows):
        ax_e.errorbar(bv, yi, xerr=1.96 * sev, fmt="D", ms=4.5, color=col, ecolor=col, capsize=2.5, elinewidth=1.25)
        ax_e.text(bv, yi + 0.24, ptxt, ha="center", va="bottom", fontsize=5.8, color=col, fontweight="bold")
    ax_e.set_yticks(ye)
    ax_e.set_yticklabels([u[0] for u in u_rows], fontsize=5.9)
    ax_e.set_xlabel(r"$\Delta$ unrecovered prob. (pp per $+0.25\,C$)")
    ax_e.set_xlim(-1.2, 14.5)
    ax_e.set_ylim(-0.6, 3.7)

    save_fig(fig, OUT_MAIN, "Fig3_Spatial_Recovery_Lags_Deficit_Trajectories_and_USDM")


# ==============================================================================
# FIGURE 4: 6-CONTINENT MULTI-DATASET SHARPENING MAP & WARMING ATTRIBUTION
# ==============================================================================
def render_fig4(gdf_rob: gpd.GeoDataFrame) -> None:
    print("    [Fig 4] Rendering 6-Continent Multi-Dataset Sharpening Map, Envelopes & Physical Mechanism Matrix ...")
    rob = ccrs.Robinson()
    m4 = pd.read_csv(PC_DIR / "phase9_fig4a_multidataset_sharpening_map.csv")
    z_ann = pd.read_csv(PC_DIR / "fig4_zonal_multidataset_annual_1979_2024.csv")
    modes = pd.read_csv(P8_DIR / "phase8a_climate_modes_enso_pdo_iod_deconfounded.csv")
    wdec = pd.read_csv(P8_DIR / "phase8a_nontautological_warming_decomposition.csv")

    fig = plt.figure(figsize=(7.09, 7.30))
    gs = gridspec.GridSpec(2, 1, height_ratios=[1.15, 1.0], hspace=0.28)

    # --- (a) Full-Width 6-Continent Multi-Dataset Sharpening Map (48% height) ---
    ax_a = fig.add_subplot(gs[0], projection=rob)
    style_robinson(ax_a)
    panel_tag(ax_a, "a", x=-0.10, y=1.01)
    ax_a.set_title("Multi-dataset 1979–2024 post-drought deluge sharpening (CPC + ERA5 + Stable GPCC)", fontsize=8.0, pad=5)

    g4 = gdf_rob.merge(m4[["HYBAS_ID", "ens_dec_x1000", "agree_3of3_pos"]], on="HYBAS_ID", how="left")
    act4 = g4[g4["is_active"] == True].copy()
    norm_t = mcolors.TwoSlopeNorm(vmin=-12.0, vcenter=0.0, vmax=18.0)
    cm_t = cmap_div_rust_blue().reversed()
    act4.plot(ax=ax_a, column="ens_dec_x1000", cmap=cm_t, norm=norm_t, edgecolor="face", linewidth=0.03, zorder=2)

    # Micro-stippling for 3/3 dataset sign agreement (positive sharpening in CPC, ERA5, & Stable GPCC)
    ag3 = act4[act4["agree_3of3_pos"] == 1]
    if len(ag3) > 0:
        xy_ag = rob.transform_points(ccrs.PlateCarree(), ag3["rep_lon"].values, ag3["rep_lat"].values)
        ax_a.scatter(xy_ag[:, 0], xy_ag[:, 1], s=0.65, c="#1A1D22", alpha=0.58, linewidths=0, rasterized=True, zorder=4)

    cb_a = fig.colorbar(plt.cm.ScalarMappable(cmap=cm_t, norm=norm_t), ax=ax_a, orientation="horizontal", fraction=0.044, pad=0.035, aspect=38, extend="both")
    cb_a.set_label(r"Decadal post-drought deluge concentration shift ($\times 10^{-3}\,\mathrm{dec}^{-1}$; stippling: 3/3 dataset agreement)", fontsize=6.6, labelpad=1.5)
    cb_a.ax.tick_params(labelsize=6.2)

    # --- Bottom Row: (b) Shaded Envelope + Marginal Trend Box | (c) Diverging Physical Mechanism Matrix ---
    gs_bot = gridspec.GridSpecFromSubplotSpec(1, 3, subplot_spec=gs[1], width_ratios=[1.12, 0.88, 1.15], wspace=0.48)

    # (b) Compact Shaded Multi-Dataset Envelope (Global & Tropics 30S-30N, 1979-2024)
    ax_b = fig.add_subplot(gs_bot[0, 0])
    style_ax(ax_b, grid_axis="y")
    panel_tag(ax_b, "b", x=-0.18, y=1.05)
    ax_b.set_title("Balanced 1979–2024 envelopes", fontsize=7.4, pad=4)
    ax_b.axhline(0.0, color=MORANDI["muted"], ls=":", lw=0.8)

    for bkey, col, lab in [
        ("Global", MORANDI["navy"], "Global (3-dataset spread)"),
        ("30S_30N", MORANDI["terracotta"], "Tropics 30°S–30°N"),
    ]:
        sb = z_ann[z_ann["zonal_band"] == bkey].copy()
        sb["anom_x1000"] = sb["mean_c15_anom"] * 1000.0
        piv = sb.pivot_table(index="year", columns="dataset", values="anom_x1000", aggfunc="mean").sort_index()
        if len(piv) > 0:
            # 3-yr smooth for clean visual envelope
            piv_s = piv.rolling(3, center=True, min_periods=1).mean()
            ax_b.fill_between(piv_s.index, piv_s.min(axis=1), piv_s.max(axis=1), color=col, alpha=0.22, linewidth=0)
            ax_b.plot(piv_s.index, piv_s.mean(axis=1), color=col, lw=1.45, label=lab)
    ax_b.set_xlim(1979, 2024)
    ax_b.set_xlabel("Year")
    ax_b.set_ylabel(r"$C_{15,\mathrm{1d}}$ anomaly ($\times 10^{-3}$)")
    ax_b.legend(loc="upper left", frameon=False, fontsize=5.8)

    # (c) Marginal Raw vs ENSO+PDO+IOD-Controlled Decadal Trend Interval Plot
    ax_c = fig.add_subplot(gs_bot[0, 1])
    style_ax(ax_c, grid_axis="x")
    panel_tag(ax_c, "c", x=-0.28, y=1.05)
    ax_c.set_title("ENSO+PDO+IOD ctrl.", fontsize=7.4, pad=4)

    c_picks = [
        ("NOAA_CPC_Global_4241", "CPC Global"),
        ("ECMWF_ERA5_Global_4241", "ERA5 Global"),
        ("DWD_GPCC_StableInSituGauged_1636", "GPCC Stable"),
        ("Observed_LongRecord_RiverGauges", "Long Rivers"),
        ("NOAA_CPC_Tropics_30S_30N", "CPC Tropics"),
    ]
    ax_c.axvline(0.0, color=MORANDI["muted"], ls=":", lw=0.8)
    yc = np.arange(len(c_picks))[::-1]
    for yi, (ck, clab) in zip(yc, c_picks):
        r = modes[(modes["cohort"] == ck) & (modes["metric"] == "Decadal_C15_Trend")].iloc[0]
        b0, b1, se1 = r["beta_unadjusted"] * 1000, r["beta_enso_pdo_iod_controlled"] * 1000, r["se_controlled"] * 1000
        ax_c.plot([b0, b1], [yi, yi], color="#ABA59B", lw=1.1)
        ax_c.scatter(b0, yi, s=22, color=MORANDI["steel"], zorder=4, label="Raw" if yi == yc[0] else None)
        ax_c.errorbar(b1, yi, xerr=1.96 * se1, fmt="D", ms=3.8, color=MORANDI["terracotta"], capsize=2.0, lw=1.1, zorder=5, label="Controlled" if yi == yc[0] else None)
    ax_c.set_yticks(yc)
    ax_c.set_yticklabels([c[1] for c in c_picks], fontsize=6.0)
    ax_c.set_xlabel(r"Trend ($\times 10^{-3}$/dec)")
    ax_c.legend(loc="upper right", frameon=False, fontsize=5.6, handletextpad=0.2)

    # (d) Diverging Physical Mechanism Matrix (Unconstrained Warming Sensitivities, zero conditioning on ln P15!)
    ax_d = fig.add_subplot(gs_bot[0, 2])
    panel_tag(ax_d, "d", x=-0.24, y=1.05)
    ax_d.set_title("Unconstrained warming matrix", fontsize=7.4, pad=4)

    reg_rows = [
        ("CPC", "GLOBAL_ALL_REGIMES", "Global (CPC)"),
        ("CPC", "Dryland_AI_lt_0p65", "Dryland (CPC)"),
        ("ERA5", "Dryland_AI_lt_0p65", "Dryland (ERA5)"),
        ("GPCC", "Dryland_AI_lt_0p65", "Dryland (GPCC)"),
        ("CPC", "Tropics_30S_30N", "Tropics (CPC)"),
    ]
    col_resps = [
        ("1_PeakDay_lnPmax1d_pct_per_C", "Peak\n$P_{\\max}$"),
        ("5_ActiveWetDays_lnNwet_pct_per_C", "Wet\n$N_{\\mathrm{wet}}$"),
        ("2_RemainderRain_lnPrest_pct_per_C", "Rem.\n$P_{\\mathrm{rest}}$"),
        ("3_TotalSpell_lnP15_pct_per_C", "Total\n$P_{15}$"),
        ("6_Unconstrained_Sharpening_lnC15_pct_per_C", "Net\n$C_{15}$"),
    ]
    mat_w = np.zeros((len(reg_rows), len(col_resps)))
    sig_w = np.zeros_like(mat_w, dtype=bool)
    for ri, (dsk, rk, _) in enumerate(reg_rows):
        for ci, (rsk, _) in enumerate(col_resps):
            s = wdec[(wdec["dataset"].str.contains(dsk, case=False)) & (wdec["climate_regime"].str.contains(rk.split("_")[0], case=False)) & (wdec["physical_response"] == rsk)]
            if len(s) > 0:
                mat_w[ri, ci] = float(s.iloc[0]["beta"])
                sig_w[ri, ci] = float(s.iloc[0]["p_wild_boot"]) < 0.05
    norm_w = mcolors.TwoSlopeNorm(vmin=-3.5, vcenter=0.0, vmax=3.5)
    ax_d.imshow(mat_w, aspect="auto", cmap=cmap_div_rust_blue().reversed(), norm=norm_w)
    for ri in range(mat_w.shape[0]):
        for ci in range(mat_w.shape[1]):
            v = mat_w[ri, ci]
            txt = f"{v:+.1f}" + ("*" if sig_w[ri, ci] else "")
            ax_d.text(ci, ri, txt, ha="center", va="center", fontsize=5.4, color="white" if abs(v) > 1.8 else "#1A1D22", fontweight="bold" if sig_w[ri, ci] else "normal")
    ax_d.set_xticks(np.arange(len(col_resps)))
    ax_d.set_xticklabels([c[1] for c in col_resps], fontsize=5.8)
    ax_d.set_yticks(np.arange(len(reg_rows)))
    ax_d.set_yticklabels([r[2] for r in reg_rows], fontsize=5.9)
    ax_d.set_xlabel(r"% °C$^{-1}$ (* $P_{\mathrm{wild}}<0.05$; no $\ln P_{15}$)")

    save_fig(fig, OUT_MAIN, "Fig4_Global_Multidataset_Concordance_Map_and_Warming_Attribution")


# ==============================================================================
# FIGURE 5: CMIP6 SMEARING MAP, 14x5 MODEL-BY-METHOD HEATMAP & PROCESS PLANE
# ==============================================================================
def render_fig5(gdf_rob: gpd.GeoDataFrame) -> None:
    print("    [Fig 5] Rendering CMIP6 Smearing Map, 14x5 Model-by-Method Heatmap & Repelled Process Plane ...")
    rob = ccrs.Robinson()
    m5 = pd.read_csv(PC_DIR / "phase9_fig5a_cmip6_smearing_map.csv")
    b2 = pd.read_csv(P8_DIR / "phase8b_cmip6_direct_daily_mrro_bias2_fe.csv")
    nat = pd.read_csv(P8_DIR / "phase8b_cmip6_native_eday_mrros_verification.csv")
    pm = pd.read_csv(P8_DIR / "phase8b_cmip6_process_attribution_matrix.csv")

    fig = plt.figure(figsize=(7.09, 7.65))
    gs = gridspec.GridSpec(2, 1, height_ratios=[1.12, 1.25], hspace=0.27)

    # --- (a) Full-Width 6-Continent Historical CMIP6 Smearing Map (48% height) ---
    ax_a = fig.add_subplot(gs[0], projection=rob)
    style_robinson(ax_a)
    panel_tag(ax_a, "a", x=-0.16, y=1.02)
    ax_a.set_title("CMIP6 historical deluge concentration smearing (ESM minus CPC)", fontsize=7.9, pad=5)

    g5 = gdf_rob.merge(m5[["HYBAS_ID", "smearing_pct"]], on="HYBAS_ID", how="left")
    act5 = g5[g5["is_active"] == True].copy()
    norm_sm = mcolors.TwoSlopeNorm(vmin=-35.0, vcenter=0.0, vmax=15.0)
    act5.plot(ax=ax_a, column="smearing_pct", cmap=cmap_div_rust_blue(), norm=norm_sm, edgecolor="face", linewidth=0.03, zorder=2)
    cb_a = fig.colorbar(plt.cm.ScalarMappable(cmap=cmap_div_rust_blue(), norm=norm_sm), ax=ax_a, orientation="horizontal", fraction=0.044, pad=0.035, aspect=38, extend="both")
    cb_a.set_label(r"Historical deluge $C_{15,\mathrm{1d}}$ bias (%) | All 12 ESMs smear concentration ($N_{\mathrm{wet}}=10.0\text{–}11.0$ d vs $\sim 7.2$ d obs.)", fontsize=6.5, labelpad=1.5)
    cb_a.ax.tick_params(labelsize=6.2)

    # --- Bottom Row: (b) 14x5 Model-by-Method Stage-III Phase-Flip Heatmap | (c) 2D Drizzle-vs-Convection Plane ---
    gs_bot = gridspec.GridSpecFromSubplotSpec(1, 2, subplot_spec=gs[1], width_ratios=[1.22, 1.0], wspace=0.34)

    # (b) 14x5 Model-by-Method Stage-III Wald t Heatmap (bold black frames around significant t < -1.96!)
    ax_b = fig.add_subplot(gs_bot[0, 0])
    panel_tag(ax_b, "b", x=-0.26, y=1.03)
    ax_b.set_title("Stage-III Wald $t$-matrix (framed: sig. $t<-1.96$)", fontsize=7.4, pad=4)

    esm_u = b2[(~b2["is_observation"]) & (b2["protocol"] == "Unfiltered") & (b2["domain"] == "Gauged_Host_L05")]
    esm_ord = esm_u[esm_u["y_metric"] == "y_qb_lh_25_34_eff"].sort_values("wald_ext_minus_mod_t")["source_id"].tolist()
    nat_u = nat[(nat["protocol"] == "Unfiltered") & (nat["domain"] == "Gauged_Host_L05")].copy()

    row_labels = ["Obs. Rivers (5,199)", "Obs. 3-Cont. Wells", r"Obs. 300-km $\mathrm{GWSA}_{\mathrm{res}}$"] + esm_ord
    col_labels = ["Low-flow\n($y_{\\mathrm{qlow}}$)", "LH base\n($y_{\\mathrm{qb,lh}}$)", "EK base\n($y_{\\mathrm{qb,ek}}$)", "Native\n\\texttt{mrro−mrros}", "Surface\npeak $t$"]
    mat_t = np.full((len(row_labels), 5), np.nan)
    # Row 0: Obs Rivers; Row 1: Obs Wells; Row 2: Obs GRACE
    mat_t[0, :] = [-2.09, -3.67, -3.41, np.nan, 7.28]
    mat_t[1, :] = [-4.37, np.nan, np.nan, np.nan, np.nan]
    mat_t[2, :] = [-3.76, np.nan, np.nan, np.nan, np.nan]
    for i_e, sid in enumerate(esm_ord):
        ri = 3 + i_e
        for ci, ym in enumerate(["y_qlow_25_34_eff", "y_qb_lh_25_34_eff", "y_qb_ek_25_34_eff"]):
            s = esm_u[(esm_u["source_id"] == sid) & (esm_u["y_metric"] == ym)]
            if len(s) > 0:
                mat_t[ri, ci] = float(s.iloc[0]["wald_ext_minus_mod_t"])
        sn = nat_u[(nat_u["source_id"] == sid) & (nat_u["y_metric"] == "y_qsub_native_25_34_eff")]
        if len(sn) > 0:
            mat_t[ri, 3] = float(sn.iloc[0]["wald_ext_minus_mod_t"])
        sp_pk = nat_u[(nat_u["source_id"] == sid) & (nat_u["y_metric"] == "y_qs_native_peak_eff")]
        if len(sp_pk) > 0:
            mat_t[ri, 4] = float(sp_pk.iloc[0]["t_drought_extreme_P92"])
        else:
            s_pk = esm_u[(esm_u["source_id"] == sid) & (esm_u["y_metric"] == "y_qpeak_eff")]
            if len(s_pk) > 0:
                mat_t[ri, 4] = float(s_pk.iloc[0]["t_drought_extreme_P92"])

    cmap_hm = cmap_div_rust_blue().copy()
    cmap_hm.set_bad("#F2EFE9")
    norm_t5 = mcolors.TwoSlopeNorm(vmin=-4.5, vcenter=0.0, vmax=6.0)
    ax_b.imshow(mat_t, aspect="auto", cmap=cmap_hm, norm=norm_t5)
    ax_b.axhline(2.5, color="#1A1D22", lw=1.4)
    ax_b.axvline(3.5, color="#1A1D22", lw=1.1, ls="--")
    for ri in range(mat_t.shape[0]):
        for ci in range(mat_t.shape[1]):
            v = mat_t[ri, ci]
            if np.isfinite(v):
                is_sig_neg = (ci < 4) and (v < -1.96)
                ax_b.text(ci, ri, f"{v:+.1f}", ha="center", va="center", fontsize=5.5,
                          color="white" if (v < -2.2 or v > 3.5) else "#1A1D22",
                          fontweight="bold" if is_sig_neg else "normal")
                if is_sig_neg:
                    rect = mpatches.Rectangle((ci - 0.48, ri - 0.46), 0.96, 0.92, fill=False, edgecolor="#111317", lw=1.15, zorder=5)
                    ax_b.add_patch(rect)
            else:
                ax_b.text(ci, ri, "—", ha="center", va="center", fontsize=5.5, color="#A8A39A")
    ax_b.set_xticks(np.arange(5))
    ax_b.set_xticklabels(["Low-flow", "LH base", "EK base", "Native\nsubsurf.", "Surface\npeak"], fontsize=5.8)
    ax_b.set_yticks(np.arange(len(row_labels)))
    ax_b.set_yticklabels(row_labels, fontsize=5.9)

    # (c) 2D Drizzle-vs-Convection Process Plane (N_wet x C15_1d, sized by soil layers, colored by prc/pr, repelled labels!)
    ax_c = fig.add_subplot(gs_bot[0, 1])
    style_ax(ax_c, grid_axis="both")
    panel_tag(ax_c, "c", x=-0.18, y=1.03)
    ax_c.set_title("Drizzle inflation vs convective smearing", fontsize=7.4, pad=4)

    esms = pm[(pm["source_type"] == "CMIP6_ESM") & (pm["deluge_convective_frac_pct"] >= 0)].copy()
    norm_cf = mcolors.Normalize(vmin=15, vmax=65)
    sc_p = ax_c.scatter(
        esms["deluge_nwet_15d_mean"], esms["deluge_c15_1d_mean"],
        s=18 + 3.5 * esms["soil_layers_n"], c=esms["deluge_convective_frac_pct"],
        cmap=cmap_seq_parchment_rust(), norm=norm_cf, edgecolors="#1A1D22", linewidths=0.65, zorder=5,
    )
    # Observed reference target zone (upper-left)
    ax_c.scatter([7.2], [0.325], s=95, marker="*", c=MORANDI["navy"], edgecolors="white", linewidths=0.4, zorder=7)
    ax_c.text(7.35, 0.327, "Observed benchmark\n" + r"($N_{\mathrm{wet}} \approx 7.2\ \mathrm{d};\ C_{15} \approx 0.32$)", fontsize=5.8, color=MORANDI["navy"], fontweight="bold", va="center")
    ax_c.axvspan(6.6, 8.2, ymin=0.62, ymax=0.98, color="#DCE7EF", alpha=0.35, zorder=1)

    # Spread repelled offsets for ALL 11 ESMs so ZERO text labels collide!
    label_offsets = {
        "UKESM1-0-LL": (-0.85, 0.011),
        "KACE-1-0-G": (0.28, 0.013),
        "CanESM5": (0.25, 0.011),
        "GFDL-CM4": (0.35, 0.005),
        "CNRM-ESM2-1": (-1.30, 0.004),
        "MRI-ESM2-0": (-1.30, -0.007),
        "IPSL-CM6A-LR": (0.42, -0.010),
        "INM-CM5-0": (0.30, 0.003),
        "NorESM2-LM": (-1.35, -0.012),
        "MPI-ESM1-2-LR": (0.25, -0.007),
        "MPI-ESM-1-2-HAM": (-1.15, -0.011),
    }
    for r in esms.itertuples(index=False):
        dx, dy = label_offsets.get(r.source_id, (0.12, 0.003))
        short_s = r.source_id.replace("-ESM1-2", "").replace("-ESM-1-2", "-HAM").replace("-CM6A-LR", "").replace("-0-LL", "").replace("-1-0-G", "")
        if r.source_id == "MPI-ESM1-2-LR":
            short_s = "MPI-LR"
        elif r.source_id == "MPI-ESM-1-2-HAM":
            short_s = "MPI-HAM"
        ax_c.annotate(
            short_s, xy=(r.deluge_nwet_15d_mean, r.deluge_c15_1d_mean),
            xytext=(r.deluge_nwet_15d_mean + dx, r.deluge_c15_1d_mean + dy),
            fontsize=5.6, color=MORANDI["ink"],
            arrowprops=dict(arrowstyle="-", color="#88847C", lw=0.45, shrinkA=1, shrinkB=2.5),
            zorder=6,
        )
    ax_c.set_xlim(6.7, 11.7)
    ax_c.set_ylim(0.228, 0.345)
    ax_c.set_xlabel(r"Active wet days in 15-d deluge ($N_{\mathrm{wet}}$, d)")
    ax_c.set_ylabel(r"Deluge concentration ($C_{15,\mathrm{1d}}$)")
    cb_c = fig.colorbar(sc_p, ax=ax_c, orientation="horizontal", fraction=0.055, pad=0.18, aspect=22)
    cb_c.set_label(r"Convective share $P_{\mathrm{conv}}/P_{\mathrm{tot}}$ (%) | Size: soil layers", fontsize=5.9, labelpad=1.5)
    cb_c.ax.tick_params(labelsize=5.8)

    save_fig(fig, OUT_MAIN, "Fig5_Global_CMIP6_Smearing_Map_and_Model_Method_Heatmap")


# ==============================================================================
# FIGURE 6: COMPOUND Z-SCORE MAP, MILLION-POP HISTOGRAMS (ZERO SPIKE!) & SOBOL
# ==============================================================================
def render_fig6(gdf_rob: gpd.GeoDataFrame) -> None:
    print("    [Fig 6] Rendering Compound z-Score Map, Unclamped Million-Resident Histograms & Sobol/Exposure ...")
    rob = ccrs.Robinson()
    ws = pd.read_csv(P8_DIR / "phase8b_watershed_hazard_zscores_and_attenuation_4241.csv")
    zh = pd.read_csv(PC_DIR / "phase9_fig6b_unclamped_zscore_millions.csv")
    sobol = pd.read_csv(P8_DIR / "phase8b_sobol_10000mc_uncertainty_decomposition.csv")
    pdec = pd.read_csv(P8_DIR / "phase8b_dynamic_ssp_population_decomposition.csv")

    fig = plt.figure(figsize=(7.09, 7.75))
    gs = gridspec.GridSpec(3, 1, height_ratios=[1.42, 0.96, 1.02], hspace=0.38)

    # --- (a) Full-Width Global Robinson Map of Compound Whiplash Departure z-Score (50% height) ---
    ax_a = fig.add_subplot(gs[0], projection=rob)
    style_robinson(ax_a)
    panel_tag(ax_a, "a", x=-0.27, y=1.02)
    ax_a.set_title("Compound whiplash hazard departure z-score (SSP5-8.5, 2071–2100 vs 1985–2014)", fontsize=7.9, pad=5)

    g6 = gdf_rob.merge(ws[["HYBAS_ID", "z_compound_ssp585", "model_agree_z_gt_1_ssp585"]], on="HYBAS_ID", how="left")
    act6 = g6[g6["is_active"] == True].copy()
    norm_z = mcolors.TwoSlopeNorm(vmin=-0.5, vcenter=0.5, vmax=3.5)
    act6.plot(ax=ax_a, column="z_compound_ssp585", cmap=cmap_seq_hazard_plum(), norm=norm_z, edgecolor="face", linewidth=0.03, zorder=2)

    hi_ag = ws[ws["model_agree_z_gt_1_ssp585"] >= 8]
    xy_st = rob.transform_points(ccrs.PlateCarree(), hi_ag["rep_lon"].values, hi_ag["rep_lat"].values)
    ax_a.scatter(xy_st[:, 0], xy_st[:, 1], s=0.40, c="#1A1D22", alpha=0.50, linewidths=0, rasterized=True, zorder=4)

    cb_a = fig.colorbar(plt.cm.ScalarMappable(cmap=cmap_seq_hazard_plum(), norm=norm_z), ax=ax_a, orientation="horizontal", fraction=0.044, pad=0.032, aspect=38, extend="both")
    cb_a.set_label(r"Standardized compound hazard departure $z$ (SD above 1985–2014 variability; stippling: $\geq 8/10$ ESM agreement on $z\geq 1$)", fontsize=6.6, labelpad=1.5)
    cb_a.ax.tick_params(labelsize=6.2)

    # --- (b) EXACT Reference-Fig-6b Million-Resident Vertical Histograms over z in [-1.5, +5.5] (ZERO right-edge spike!) ---
    gs_b = gridspec.GridSpecFromSubplotSpec(1, 3, subplot_spec=gs[1], wspace=0.22)
    x_g = np.linspace(-1.5, 5.5, 220)
    # 2010 baseline Gaussian scaled to total global active population (6,831 M) * bin width (0.20)
    y_g_mil = stats.norm.pdf(x_g, 0.0, 1.0) * 6831.0 * 0.20

    for ci, (hkey, htit, tag_b) in enumerate([
        ("Flood", "Storm flood-peak\namplification", "b"),
        ("Recovery", "Subsurface recovery\nattenuation", ""),
        ("Compound", "Compound whiplash\nhazard", ""),
    ]):
        ax_bi = fig.add_subplot(gs_b[0, ci])
        style_ax(ax_bi, grid_axis="y")
        if tag_b:
            panel_tag(ax_bi, tag_b, x=-0.20, y=1.08)
        ax_bi.set_title(htit, fontsize=7.4, pad=3)

        ax_bi.fill_between(x_g, 0, y_g_mil, color="#D8D4CA", alpha=0.60, label="Hist. 2010 (6.83B)" if ci == 0 else None, zorder=1)
        ax_bi.plot(x_g, y_g_mil, color="#8D887E", lw=0.85, ls="--", zorder=2)

        s2 = zh[(zh["scenario"] == "SSP2_45") & (zh["hazard"] == hkey)].sort_values("z_bin_mid")
        s5 = zh[(zh["scenario"] == "SSP5_85") & (zh["hazard"] == hkey)].sort_values("z_bin_mid")
        bw = 0.088
        ax_bi.bar(s2["z_bin_mid"] - bw / 2, s2["pop_dynamic_millions"], width=bw, color=MORANDI["steel"], alpha=0.82, edgecolor="none", label="SSP2-4.5 (dyn.)" if ci == 0 else None, zorder=3)
        ax_bi.bar(s5["z_bin_mid"] + bw / 2, s5["pop_dynamic_millions"], width=bw, color=MORANDI["terracotta"], alpha=0.82, edgecolor="none", label="SSP5-8.5 (dyn.)" if ci == 0 else None, zorder=4)

        ax_bi.axvline(1.0, color=MORANDI["ink"], ls=":", lw=0.75)
        ax_bi.axvline(2.0, color=MORANDI["wine"], ls="--", lw=0.85)
        ax_bi.set_xlim(-1.4, 5.4)
        ax_bi.set_ylim(0, 1250)
        ax_bi.set_xlabel(r"Hazard $z$-score ($\sigma$)")
        if ci == 0:
            ax_bi.set_ylabel("Residents (M / 0.2σ bin)")
            ax_bi.legend(loc="upper right", frameon=False, fontsize=5.5)
        if ci == 2:
            ax_bi.text(2.15, 1140, "Severe (z≥2):\n2.23B (SSP2)\n4.59B (SSP5)", fontsize=5.8, color=MORANDI["wine"], fontweight="bold", va="top")

    # --- (c,d) Bottom Row: Horizontal Stacked Sobol Variance Bar + Dynamic SSP 3-Way Exposure ---
    gs_c = gridspec.GridSpecFromSubplotSpec(1, 2, subplot_spec=gs[2], width_ratios=[1.12, 1.0], wspace=0.34)

    # (c) Horizontal Stacked Sobol Variance Bar (Normalized First-Order S1 + Interaction share, 16,384 evals)
    ax_c = fig.add_subplot(gs_c[0, 0])
    style_ax(ax_c, grid_axis="x")
    panel_tag(ax_c, "c", x=-0.22, y=1.06)
    ax_c.set_title("Sobol variance shares (16,384 evals, SSP5-8.5)", fontsize=7.4, pad=4)

    sb5 = sobol[(sobol["scenario"] == "ssp585") & (sobol["target_metric"] == "Metric2_Warming_Recovery_Attenuation_mm_yr")]
    tiers_s = [("Aquifer_HeteroSyb", "Aquifer ($S_{y,b}$)"), ("River_Baseflow_NoSy", "River (No-$S_y$)")]
    f_specs = [
        ("6_CMIP6_ESM_Model_Structure", "CMIP6 ESM", MORANDI["navy"]),
        ("4_Empirical_Slope_Quiet_vs_Unfilt", "Empirical slope", MORANDI["terracotta"]),
        ("1_Specific_Yield_Sy", "Specific yield", MORANDI["ochre"]),
        ("2_Ref_Soaking_Conc_C0", "Ref. C₀ + P*", MORANDI["teal"]),
    ]
    ys = np.arange(len(tiers_s))[::-1]
    for yi, (tk, tlab) in zip(ys, tiers_s):
        sub_t = sb5[sb5["constraint_tier"] == tk].set_index("factor_name")
        # Normalize STi to 100% relative attribution for crisp stacked horizontal visualization, annotate exact STi!
        raw_st = [float(sub_t.loc[fk, "sobol_total_order_STi"]) if fk in sub_t.index else 0.0 for fk, _, _ in f_specs]
        tot_st = max(sum(raw_st), 1e-6)
        left = 0.0
        for (fk, flab, col), rv in zip(f_specs, raw_st):
            pct = 100.0 * rv / tot_st
            ax_c.barh(yi, pct, left=left, height=0.50, color=col, edgecolor="white", lw=0.7, label=flab if yi == ys[0] else None)
            if pct >= 12.0:
                ax_c.text(left + pct / 2, yi, f"{rv:.2f}", ha="center", va="center", fontsize=6.1, color="white", fontweight="bold")
            left += pct
    ax_c.set_yticks(ys)
    ax_c.set_yticklabels([t[1] for t in tiers_s], fontsize=6.6)
    ax_c.set_xlim(0, 100)
    ax_c.set_xlabel("Relative total-order Sobol variance share (% | labels: exact $S_{Ti}$)")
    ax_c.legend(loc="upper center", bbox_to_anchor=(0.48, -0.34), frameon=False, fontsize=5.8, ncol=4, handletextpad=0.3, columnspacing=0.6)

    # (d) 3-Way Dynamic SSP Exposure Decomposition
    ax_d = fig.add_subplot(gs_c[0, 1])
    style_ax(ax_d, grid_axis="x")
    panel_tag(ax_d, "d", x=-0.28, y=1.06)
    ax_d.set_title("3-way dynamic SSP exposure decomposition", fontsize=7.4, pad=4)

    dec_picks = [
        ("SSP2_45_2071_2100", "Annual_HighConc_Deluge_Person_Events_Millions_per_yr", "SSP2-4.5\nDeluge events"),
        ("SSP5_85_2071_2100", "Annual_HighConc_Deluge_Person_Events_Millions_per_yr", "SSP5-8.5\nDeluge events"),
        ("SSP2_45_2071_2100", "Severe_Compound_Hotspot_Pop_z_ge_2_Millions", "SSP2-4.5\nSevere z≥2"),
        ("SSP5_85_2071_2100", "Severe_Compound_Hotspot_Pop_z_ge_2_Millions", "SSP5-8.5\nSevere z≥2"),
    ]
    yd = np.arange(len(dec_picks))[::-1]
    for yi, (sc_k, m_k, dlab) in zip(yd, dec_picks):
        r = pdec[(pdec["scenario"] == sc_k) & (pdec["exposure_metric"] == m_k) & (pdec["region"] == "GLOBAL_ACTIVE_4241")].iloc[0]
        c_sh, p_sh, i_sh = float(r["share_pure_climate_pct"]), float(r["share_pure_population_pct"]), float(r["share_interaction_pct"])
        ax_d.barh(yi, c_sh, height=0.58, color=MORANDI["terracotta"], edgecolor="white", lw=0.6, label="Pure climate" if yi == yd[0] else None)
        ax_d.barh(yi, p_sh, left=c_sh, height=0.58, color=MORANDI["steel"], edgecolor="white", lw=0.6, label="Pure pop." if yi == yd[0] else None)
        ax_d.barh(yi, i_sh, left=c_sh + p_sh, height=0.58, color=MORANDI["ochre"], edgecolor="white", lw=0.6, label="Climate × Pop." if yi == yd[0] else None)
        if c_sh >= 15:
            ax_d.text(c_sh / 2, yi, f"{c_sh:.0f}%", ha="center", va="center", fontsize=6.0, color="white", fontweight="bold")
        if p_sh >= 12:
            ax_d.text(c_sh + p_sh / 2, yi, f"{p_sh:.0f}%", ha="center", va="center", fontsize=6.0, color="white", fontweight="bold")
        if i_sh >= 10:
            ax_d.text(c_sh + p_sh + i_sh / 2, yi, f"{i_sh:.0f}%", ha="center", va="center", fontsize=5.8, color="#1A1D22", fontweight="bold")
    ax_d.set_yticks(yd)
    ax_d.set_yticklabels([d[2] for d in dec_picks], fontsize=6.1)
    ax_d.set_xlim(0, 100)
    ax_d.set_xlabel("Share of total exposure increase (%)")
    ax_d.legend(loc="upper center", bbox_to_anchor=(0.48, -0.34), frameon=False, fontsize=5.8, ncol=3, handletextpad=0.3, columnspacing=0.6)

    save_fig(fig, OUT_MAIN, "Fig6_Global_Compound_ZScore_Map_MillionPop_Distributions_and_Sobol")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--figs", nargs="+", type=int, default=[1, 2, 3, 4, 5, 6])
    args = ap.parse_args()

    t0 = time.time()
    setup_rc()
    ensure_phase9_spatial_caches()
    gdf_rob, gdf_macro_rob = load_geoms()

    if 1 in args.figs:
        render_fig1(gdf_rob, gdf_macro_rob)
    if 2 in args.figs:
        render_fig2(gdf_macro_rob)
    if 3 in args.figs:
        render_fig3()
    if 4 in args.figs:
        render_fig4(gdf_rob)
    if 5 in args.figs:
        render_fig5(gdf_rob)
    if 6 in args.figs:
        render_fig6(gdf_rob)

    print(f">>> [Phase 9 - Script 44 COMPLETE in {time.time() - t0:.1f}s] Rendered Main Figs {args.figs} into {OUT_MAIN}")


if __name__ == "__main__":
    main()
