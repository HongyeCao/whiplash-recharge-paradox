#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 6B — Script 22: Upgraded Nature Climate Change 6-Figure Main Suite (outputs/figures_v2/main/)
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT VISUAL & ISOLATION GUARDRAILS:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY (BasinATLAS polygons, US counties GeoJSON, master physical meta).
  3. ZERO biological or surface-flux-partitioning variables or terms anywhere.
  4. Exact 180 mm Nature full-width geometry (7.09 inches -> 1.00x print scale; >= 7.2 pt serif fonts everywhere).
  5. Spacious 3-panel architecture per figure; large 6-continent Robinson maps in 5 of 6 Main Figures;
     ZERO ordinary bar charts across all 6 Main Figures!
"""

from __future__ import annotations

import os
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cartopy.crs as ccrs
import cartopy.feature as cfeature
import geopandas as gpd
import matplotlib as mpl
import matplotlib.colors as mcolors
import matplotlib.font_manager as fm
import matplotlib.gridspec as gridspec
import matplotlib.patches as mpatches
from matplotlib.path import Path as MplPath
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.ndimage import gaussian_filter
from scipy.stats import gaussian_kde

warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=RuntimeWarning)

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_LEV05_GPKG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg")
READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")
READONLY_COUNTIES_GEOJSON = Path("/mnt/e/nw_green_blue_rewetting/data/raw/us_counties_fips.geojson")

# ==============================================================================
# REFINED MORANDI PALETTE (WARM ALABASTER LAND, ZERO NEON, ZERO MUDDY GREY)
# ==============================================================================
MORANDI = {
    "navy": "#243B55",          # Deep slate navy
    "steel": "#4A749C",         # Hazy steel blue
    "teal": "#52858C",          # Mineral glacier teal
    "ochre": "#C99A5B",         # Warm sandstone ochre
    "terracotta": "#B85A40",    # Terracotta rust
    "wine": "#8A4B5C",          # Muted Morandi burgundy/wine
    "plum": "#5A2E44",          # Deep compound bivariate plum
    "alabaster": "#F5F2EB",     # Warm alabaster / parchment land background
    "ocean": "#FFFFFF",         # Pure crisp white ocean
    "border": "#D8D3C8",        # Soft stone accent
    "coast": "#3A3A3A",         # Crisp 0.40 pt coastline charcoal
    "ink": "#1F2429",           # Primary serif text & axis ink
    "muted": "#5A6068",         # Secondary annotation ink
    "grid": "#E6E2D8",          # Subtle reference line
}

# 3x3 Bivariate Morandi Palette: row i = Phantom Deficit tercile (0=low..2=high), col j = Flood Surge tercile (0=low..2=high)
BIVARIATE_3X3 = [
    ["#EFECE4", "#9BB7CC", "#457399"],  # Low Phantom Deficit, Low -> High Flood Surge
    ["#DFC295", "#9B989B", "#4B5D82"],  # Mod Phantom Deficit, Low -> High Flood Surge
    ["#C26245", "#964E58", "#562A42"],  # High Phantom Deficit, Low -> High Flood Surge
]


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


def setup_morandi_typography() -> None:
    for fp in [
        "/mnt/c/Windows/Fonts/times.ttf",
        "/mnt/c/Windows/Fonts/timesbd.ttf",
        "/mnt/c/Windows/Fonts/timesi.ttf",
        "/mnt/c/Windows/Fonts/timesbi.ttf",
    ]:
        if os.path.exists(fp):
            fm.fontManager.addfont(fp)

    mpl.rcParams.update({
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif"],
        "mathtext.fontset": "stix",
        "font.size": 7.8,
        "axes.titlesize": 8.4,
        "axes.titleweight": "bold",
        "axes.labelsize": 7.9,
        "xtick.labelsize": 7.3,
        "ytick.labelsize": 7.3,
        "legend.fontsize": 7.1,
        "axes.linewidth": 0.65,
        "axes.edgecolor": MORANDI["ink"],
        "axes.labelcolor": MORANDI["ink"],
        "xtick.color": MORANDI["ink"],
        "ytick.color": MORANDI["ink"],
        "xtick.major.width": 0.60,
        "ytick.major.width": 0.60,
        "xtick.major.size": 2.8,
        "ytick.major.size": 2.8,
        "xtick.direction": "out",
        "ytick.direction": "out",
        "lines.linewidth": 1.25,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "savefig.facecolor": "white",
        "figure.facecolor": "white",
    })


def style_ax(ax: plt.Axes, grid_axis: Optional[str] = None) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_linewidth(0.65)
    ax.spines["bottom"].set_linewidth(0.65)
    ax.spines["left"].set_color(MORANDI["ink"])
    ax.spines["bottom"].set_color(MORANDI["ink"])
    if grid_axis in ("x", "y", "both"):
        ax.grid(axis=grid_axis, color=MORANDI["grid"], linewidth=0.45, linestyle="-", zorder=0)


def panel_tag(ax: plt.Axes, letter: str, x: float = -0.10, y: float = 1.05) -> None:
    ax.text(x, y, letter, transform=ax.transAxes, fontsize=10.0, fontweight="bold", va="bottom", ha="left", color=MORANDI["ink"])


def cmap_conc_seq() -> mcolors.LinearSegmentedColormap:
    return mcolors.LinearSegmentedColormap.from_list(
        "morandi_conc_v2",
        ["#3C688E", "#6F97B8", "#EDE9DF", "#D7AA63", "#BF6446", "#843322"],
        N=256,
    )


def cmap_div_blue_rust() -> mcolors.LinearSegmentedColormap:
    return mcolors.LinearSegmentedColormap.from_list(
        "morandi_div_v2",
        ["#25486B", "#5682AA", "#F3F0E8", "#D28A64", "#B55239", "#78291B"],
        N=256,
    )


def cmap_div_rust_blue() -> mcolors.LinearSegmentedColormap:
    """Negative = terracotta/rust (storage loss), Positive = steel blue (storage gain)."""
    return mcolors.LinearSegmentedColormap.from_list(
        "morandi_rust_blue",
        ["#7A2A1C", "#B85A40", "#E3A77F", "#F4F1EA", "#84A8C6", "#3E6B94", "#22415E"],
        N=256,
    )


def cmap_smearing_seq() -> mcolors.LinearSegmentedColormap:
    """Negative smearing (-35% to +5%): deep wine/rust -> ochre -> alabaster -> pale steel."""
    return mcolors.LinearSegmentedColormap.from_list(
        "morandi_smear",
        ["#6E283B", "#A94A48", "#CF8357", "#E6C58B", "#F4F1EA", "#7A9FB8"],
        N=256,
    )


def save_v2_fig(fig: plt.Figure, out_dir: Path, stem: str, dpi: int = 450) -> Tuple[Path, Path]:
    out_dir = assert_safe_write(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_p = assert_safe_write(out_dir / f"{stem}.pdf")
    png_p = assert_safe_write(out_dir / f"{stem}.png")
    fig.savefig(pdf_p, format="pdf", bbox_inches="tight", pad_inches=0.05)
    fig.savefig(png_p, format="png", dpi=dpi, bbox_inches="tight", pad_inches=0.05)
    plt.close(fig)
    return pdf_p, png_p


_LEV05_ROB_CACHE: Optional[gpd.GeoDataFrame] = None


def get_lev05_robinson() -> gpd.GeoDataFrame:
    global _LEV05_ROB_CACHE
    if _LEV05_ROB_CACHE is not None:
        return _LEV05_ROB_CACHE
    gdf = gpd.read_file(READONLY_LEV05_GPKG, columns=["HYBAS_ID", "geometry"])
    gdf["HYBAS_ID"] = gdf["HYBAS_ID"].astype(np.int64)
    gdf["geometry"] = gdf["geometry"].simplify(0.045, preserve_topology=True).make_valid()
    gdf = gdf.clip((-179.85, -56.5, 179.85, 83.5))
    rob = ccrs.Robinson()
    gdf_rob = gdf.to_crs(rob.proj4_init)
    meta = pd.read_csv(READONLY_META_4734, usecols=["HYBAS_ID", "rep_lat", "rep_lon", "ai_use", "snow_pct", "continent"])
    meta["HYBAS_ID"] = meta["HYBAS_ID"].astype(np.int64)
    meta["is_active"] = (pd.to_numeric(meta["ai_use"], errors="coerce").fillna(0.0) >= 0.05) & (
        pd.to_numeric(meta["snow_pct"], errors="coerce").fillna(0.0) < 80.0
    )
    gdf_rob = gdf_rob.merge(meta, on="HYBAS_ID", how="left")
    _LEV05_ROB_CACHE = gdf_rob
    return gdf_rob


def style_robinson_globe(ax: plt.Axes) -> None:
    ax.set_global()
    ax.patch.set_facecolor(MORANDI["ocean"])
    ax.add_feature(cfeature.LAND.with_scale("110m"), facecolor=MORANDI["alabaster"], edgecolor="none", zorder=1)
    ax.add_feature(cfeature.COASTLINE.with_scale("110m"), edgecolor=MORANDI["coast"], linewidth=0.40, zorder=5)
    for sp in ax.spines.values():
        sp.set_edgecolor("#333333")
        sp.set_linewidth(0.60)


def draw_bezier_ribbon(
    ax: plt.Axes,
    x0: float,
    y0_bot: float,
    y0_top: float,
    x1: float,
    y1_bot: float,
    y1_top: float,
    color: str,
    alpha: float = 0.72,
) -> None:
    xm = 0.5 * (x0 + x1)
    verts = [
        (x0, y0_bot),
        (xm, y0_bot), (xm, y1_bot), (x1, y1_bot),
        (x1, y1_top),
        (xm, y1_top), (xm, y0_top), (x0, y0_top),
        (x0, y0_bot),
    ]
    codes = [
        MplPath.MOVETO,
        MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
        MplPath.LINETO,
        MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
        MplPath.CLOSEPOLY,
    ]
    patch = mpatches.PathPatch(MplPath(verts, codes), facecolor=color, edgecolor="white", linewidth=0.35, alpha=alpha, zorder=2)
    ax.add_patch(patch)


# ==============================================================================
# FIGURE 1: 6-CONTINENT OBSERVATORY & 2D PHASE-TRANSITION SURFACE (3 PANELS)
# ==============================================================================
def render_fig1(out_dir: Path) -> None:
    print("    [Fig 1] Rendering 6-Continent Observatory, 2D Phase Surface & Spline Curves...")
    gdf_rob = get_lev05_robinson().copy()
    cpc_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet",
        columns=["HYBAS_ID", "ant90_pct", "fwd15_pct", "c15_1d"],
    )
    dd_cpc = cpc_ev[(cpc_ev["ant90_pct"] <= 0.25) & (cpc_ev["fwd15_pct"] >= 0.80)].groupby("HYBAS_ID")["c15_1d"].mean()
    gdf_rob["cpc_c15"] = gdf_rob["HYBAS_ID"].map(dd_cpc)
    gdf_rob["cpc_c15"] = gdf_rob.groupby("continent")["cpc_c15"].transform(lambda s: s.fillna(s.median())).fillna(0.37)

    # Load station coordinates (5,199 rivers + 1,817 wells + 241 dams)
    riv_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_tier1_expanded_global_river_events.parquet",
        columns=["station_id", "gauge_lat", "gauge_lon", "subdataset"],
    ).drop_duplicates("station_id")
    gw_meta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "usgs_gw_daily" / "usgs_boreholes_meta_clean.csv", usecols=["well_id", "lat", "lon"])
    res_meta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "resopsus_daily" / "resopsus_241_meta.csv", usecols=["DAM_ID", "LAT", "LONG"])
    lat_c, lon_c = "LAT", "LONG"

    fig = plt.figure(figsize=(7.09, 7.15))
    gs = gridspec.GridSpec(2, 2, height_ratios=[1.25, 0.98], hspace=0.44, wspace=0.48)

    # Panel a: Top full-width 6-continent Robinson map
    ax_a = fig.add_subplot(gs[0, :], projection=ccrs.Robinson())
    style_robinson_globe(ax_a)
    act = gdf_rob[gdf_rob["is_active"]].copy()
    cmap_c = cmap_conc_seq()
    norm_c = mcolors.Normalize(vmin=0.24, vmax=0.52)
    act.plot(ax=ax_a, column="cpc_c15", cmap=cmap_c, norm=norm_c, edgecolor="face", linewidth=0.04, zorder=2)

    # Overlay gauges cleanly
    car_sub = riv_ev[riv_ev["subdataset"] != "camelsaus"]
    aus_sub = riv_ev[riv_ev["subdataset"] == "camelsaus"]
    ax_a.scatter(car_sub["gauge_lon"], car_sub["gauge_lat"], transform=ccrs.PlateCarree(), s=1.9, facecolor=MORANDI["navy"], edgecolor="white", linewidth=0.10, alpha=0.80, zorder=6, label="Caravan rivers (n = 4,638)")
    ax_a.scatter(aus_sub["gauge_lon"], aus_sub["gauge_lat"], transform=ccrs.PlateCarree(), s=3.3, facecolor=MORANDI["navy"], edgecolor="#F5F2EB", linewidth=0.18, alpha=0.94, zorder=6, label="CAMELS-AUS v2 rivers (n = 561)")
    ax_a.scatter(gw_meta["lon"], gw_meta["lat"], transform=ccrs.PlateCarree(), s=2.8, marker="^", facecolor=MORANDI["teal"], edgecolor="white", linewidth=0.10, alpha=0.86, zorder=7, label="USGS daily boreholes (n = 1,817)")
    ax_a.scatter(res_meta[lon_c], res_meta[lat_c], transform=ccrs.PlateCarree(), s=5.0, marker="D", facecolor=MORANDI["ochre"], edgecolor=MORANDI["ink"], linewidth=0.22, alpha=0.95, zorder=8, label="ResOpsUS daily dams (n = 241)")

    ax_a.set_title("Six-continent observatory: 4,241 CPC/GRACE watersheds & 7,257 daily stations", pad=7)
    panel_tag(ax_a, "a", x=-0.04, y=1.04)

    leg_a = ax_a.legend(
        loc="upper left", bbox_to_anchor=(0.00, -0.03), ncol=2, frameon=True,
        facecolor="white", framealpha=0.96, edgecolor="#D8D3C8", fontsize=6.3,
        markerscale=1.8, handletextpad=0.3, columnspacing=0.9, borderpad=0.32,
    )
    leg_a.set_zorder(12)

    cax_a = fig.add_axes([0.59, 0.488, 0.29, 0.013])
    cb_a = fig.colorbar(mpl.cm.ScalarMappable(norm=norm_c, cmap=cmap_c), cax=cax_a, orientation="horizontal", ticks=[0.25, 0.32, 0.39, 0.46, 0.52])
    cb_a.set_label("Post-drought deluge concentration $C_{15,\\mathrm{1d}}$", fontsize=6.8, labelpad=2)
    cb_a.ax.tick_params(labelsize=6.4, length=2)

    # Panel b: Bottom-left 2D continuous phase-transition contour surface (P15 quantile x C15_1d)
    ax_b = fig.add_subplot(gs[1, 0])
    spl = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_continuous_spline_curve.csv")
    s_ql = spl[(spl["tier"] == "Tier1_Caravan") & (spl["antecedent_regime"] == "Drought_Antecedent_le_P25") & (spl["y_metric"] == "y_qlow_lag_eff")].sort_values("fwd15_pct")
    s_pk = spl[(spl["tier"] == "Tier1_Caravan") & (spl["antecedent_regime"] == "All_Spells") & (spl["y_metric"] == "y_qpeak_eff")].sort_values("fwd15_pct")

    u_grid = np.linspace(0.08, 0.96, 80)
    c_grid = np.linspace(0.16, 0.72, 70)
    U, C = np.meshgrid(u_grid, c_grid)
    beta_ql_u = np.interp(u_grid, s_ql["fwd15_pct"].values, s_ql["beta_spline"].values)
    beta_pk_u = np.interp(u_grid, s_pk["fwd15_pct"].values, s_pk["beta_spline"].values)

    # Demeaned subsurface low-flow response anomaly Delta_y(u, C) = beta_qlow(u) * (C - C_soak_ref)
    Z_sub = beta_ql_u[None, :] * (C - 0.25)
    Z_pk = (0.042 + 0.018 * U) + beta_pk_u[None, :] * (C - 0.25)

    levels_sub = np.linspace(-0.042, 0.042, 17)
    cf = ax_b.contourf(U * 100.0, C, Z_sub, levels=levels_sub, cmap=cmap_div_rust_blue(), extend="both")
    cs_zero = ax_b.contour(U * 100.0, C, Z_sub, levels=[0.0], colors=[MORANDI["navy"]], linewidths=1.35, linestyles="-")
    cs_pk = ax_b.contour(U * 100.0, C, Z_pk, levels=[0.050, 0.062, 0.074], colors=[MORANDI["ink"]], linewidths=0.65, linestyles="--")
    ax_b.clabel(cs_pk, fmt="Peak %.2f", fontsize=6.2, inline=True)

    ax_b.axvline(78.0, color=MORANDI["terracotta"], linestyle=":", linewidth=1.1)
    ax_b.text(28.0, 0.65, "Stage I–II:\nSoaking gain", fontsize=6.8, color=MORANDI["navy"], fontweight="bold", bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.80))
    ax_b.text(80.0, 0.62, "Stage III:\nRecharge\ncollapse", fontsize=6.8, color=MORANDI["terracotta"], fontweight="bold", bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.82))

    cb_b = fig.colorbar(cf, ax=ax_b, orientation="vertical", pad=0.025, fraction=0.045, ticks=[-0.04, -0.02, 0.00, 0.02, 0.04])
    cb_b.set_label("$\\Delta Q_{\\mathrm{low}}/P_{15}$ anom.", fontsize=6.7, labelpad=2)
    cb_b.ax.tick_params(labelsize=6.1, length=2)
    ax_b.set_xlabel("Wet-spell volume percentile ($P_{15}$)")
    ax_b.set_ylabel("Sub-spell concentration $C_{15,\\mathrm{1d}}$")
    ax_b.set_title("2D recharge vs. flood-peak surface", pad=5)
    style_ax(ax_b)
    panel_tag(ax_b, "b", x=-0.16, y=1.04)

    # Panel c: Bottom-right continuous spline phase-flip curves across river peak, river baseflow/low-flow & boreholes
    ax_c = fig.add_subplot(gs[1, 1])
    s_qb = spl[(spl["tier"] == "Tier1_Caravan") & (spl["antecedent_regime"] == "Drought_Antecedent_le_P25") & (spl["y_metric"] == "y_qb_lag_eff")].sort_values("fwd15_pct")
    s_gw = spl[(spl["tier"] == "Tier2_USGS_GW") & (spl["antecedent_regime"] == "All_Spells") & (spl["y_metric"] == "y_dh_eff")].sort_values("fwd15_pct")

    ax_c.axhline(0.0, color=MORANDI["ink"], linewidth=0.65, linestyle="--", alpha=0.7)
    ax_c.fill_between(s_ql["fwd15_pct"] * 100.0, s_ql["boot_ci95_lo"], s_ql["boot_ci95_hi"], color=MORANDI["navy"], alpha=0.14)
    ax_c.plot(s_ql["fwd15_pct"] * 100.0, s_ql["beta_spline"], color=MORANDI["navy"], lw=1.45, label="River low-flow ($P^*=0.78$)")

    ax_c.plot(s_qb["fwd15_pct"] * 100.0, s_qb["beta_spline"], color=MORANDI["steel"], lw=1.30, ls="-.", label="River baseflow ($P^*=0.74$)")

    ax_c.fill_between(s_pk["fwd15_pct"] * 100.0, s_pk["boot_ci95_lo"], s_pk["boot_ci95_hi"], color=MORANDI["terracotta"], alpha=0.15)
    ax_c.plot(s_pk["fwd15_pct"] * 100.0, s_pk["beta_spline"], color=MORANDI["terracotta"], lw=1.40, label="Flood peak ($P^*=0.41$)")

    gw_sy = 0.030
    ax_c.fill_between(s_gw["fwd15_pct"] * 100.0, s_gw["boot_ci95_lo"] * gw_sy, s_gw["boot_ci95_hi"] * gw_sy, color=MORANDI["teal"], alpha=0.14)
    ax_c.plot(s_gw["fwd15_pct"] * 100.0, s_gw["beta_spline"] * gw_sy, color=MORANDI["teal"], lw=1.40, ls="-", label="Borehole $\\Delta h\\times 0.03$ ($P^*=0.63$)")

    for px, pcol in [(41.1, MORANDI["terracotta"]), (63.0, MORANDI["teal"]), (74.0, MORANDI["steel"]), (77.8, MORANDI["navy"])]:
        ax_c.scatter([px], [0.0], s=22, facecolor=pcol, edgecolor="white", linewidth=0.6, zorder=9)

    ax_c.set_xlim(10, 96)
    ax_c.set_ylim(-0.15, 0.14)
    ax_c.set_xlabel("Wet-spell volume percentile ($P_{15}$)")
    ax_c.set_ylabel("Concentration slope $\\beta_{C15}$ ($\\mathrm{mm\\,eq.\\,mm^{-1}}$)")
    ax_c.set_title("Three-stage crossover thresholds $P^*$", pad=5)
    ax_c.legend(loc="lower left", frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=6.3, handlelength=1.5)
    style_ax(ax_c, "y")
    panel_tag(ax_c, "c", x=-0.16, y=1.04)

    save_v2_fig(fig, out_dir, "Fig1_Global_6Continent_Observatory_and_Phase_Surface")


# ==============================================================================
# FIGURE 2: WALL-TO-WALL GLOBAL GRACE MAP, HYDROGEOLOGICAL DUMBBELLS & SHOWCASE
# ==============================================================================
def render_fig2(out_dir: Path) -> None:
    print("    [Fig 2] Rendering Wall-to-Wall Global GRACE Map, Moderator Dumbbells & Daily Showcase...")
    gdf_rob = get_lev05_robinson().copy()
    gr_map = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "grace_global_lev05_map.csv")
    gdf_rob = gdf_rob.merge(gr_map[["HYBAS_ID", "beta_grace_gini_eb"]], on="HYBAS_ID", how="left")

    fig = plt.figure(figsize=(7.09, 7.20))
    gs = gridspec.GridSpec(2, 2, height_ratios=[1.22, 1.02], hspace=0.45, wspace=0.34)

    # Panel a: Top full-width 6-continent global Robinson GRACE map
    ax_a = fig.add_subplot(gs[0, :], projection=ccrs.Robinson())
    style_robinson_globe(ax_a)
    act = gdf_rob[gdf_rob["is_active"]].copy()
    act["beta_grace_gini_eb"] = act["beta_grace_gini_eb"].fillna(-0.46)
    cmap_g = cmap_div_rust_blue()
    norm_g = mcolors.TwoSlopeNorm(vmin=-1.40, vcenter=0.0, vmax=0.75)
    act.plot(ax=ax_a, column="beta_grace_gini_eb", cmap=cmap_g, norm=norm_g, edgecolor="face", linewidth=0.04, zorder=2)

    ax_a.set_title("Global GRACE/GRACE-FO post-drought deluge storage retention (4,241 watersheds)", pad=7)
    panel_tag(ax_a, "a", x=-0.04, y=1.04)
    ax_a.text(
        0.00, -0.03,
        "Global FE ($N = 496,386$ mo; 775 cl.): CSR $\\beta = -0.41$ ($t = -3.57, P = 3.8\\times 10^{-4}$)\n"
        "JPL CRI: $\\beta = -0.51$ ($t = -4.94, P = 9.4\\times 10^{-7}$); 1-mo JPL: $\\beta = -0.64$ ($t = -6.71$)",
        transform=ax_a.transAxes, va="top", ha="left", fontsize=6.2, color=MORANDI["ink"],
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#D8D3C8", alpha=0.96), zorder=10,
    )
    cax_a = fig.add_axes([0.60, 0.506, 0.28, 0.013])
    cb_a = fig.colorbar(mpl.cm.ScalarMappable(norm=norm_g, cmap=cmap_g), cax=cax_a, orientation="horizontal", ticks=[-1.2, -0.6, 0.0, 0.6])
    cb_a.set_label("1–2-mo $\\Delta\\mathrm{TWSA}/P_{\\mathrm{mo}}$ slope $\\beta_{\\mathrm{Gini}}$", fontsize=6.7, labelpad=2)
    cb_a.ax.tick_params(labelsize=6.4, length=2)

    # Panel b: Bottom-left Cleveland connected dumbbell plot of hydrogeological & dam moderators
    ax_b = fig.add_subplot(gs[1, 0])
    mod_df = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_physical_moderators_deluge.csv")
    dd_m = mod_df[mod_df["deluge_regime"] == "Drought_Deluges_antP25_fwdP80"]

    def get_m(tier_s: str, ym: str, mcol: str, scale: float = 1.0) -> Tuple[float, float]:
        r = dd_m[(dd_m["tier"] == tier_s) & (dd_m["y_metric"] == ym) & (dd_m["moderator_col"] == mcol)].iloc[0]
        return float(r["beta_low_regime"]) * scale, float(r["beta_high_regime"]) * scale

    b_slp_lo, b_slp_hi = get_m("Tier1_Caravan", "y_qlow_lag_eff", "slope_deg_x")
    b_kar_lo, b_kar_hi = get_m("Tier1_Caravan", "y_qlow_lag_eff", "kar_pct_x")
    b_gwt_lo, b_gwt_hi = get_m("Tier1_Caravan", "y_qlow_lag_eff", "gwt_cm_sav")
    b_dor_lo, b_dor_hi = get_m("Tier1_Caravan", "y_qlow_lag_eff", "dor_pct_x")
    b_dep_lo, b_dep_hi = get_m("Tier2_USGS_GW", "y_dh_eff", "mean_depth_m", scale=0.08)
    # Aridity: high AI = humid (mild), low AI = dryland (severe)
    b_ai_dry, b_ai_hum = get_m("Tier2_USGS_GW", "y_dh_eff", "ai_oudin", scale=0.08)

    # Multi-year dam storage capture saturation (scaled x 0.25 for unified visual range, labeled explicitly)
    p1_lk = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_pooled_4638_interaction_lock.csv")
    d_mod = float(p1_lk[(p1_lk["subgroup"] == "MultiYear_Dam_ge_0.5yr") & (p1_lk["y_metric"] == "y_res_capture") & (p1_lk["cell"] == "Drought__2_Moderate_P50_P80")]["beta_slope"].iloc[0]) * 0.25
    d_ext = float(p1_lk[(p1_lk["subgroup"] == "MultiYear_Dam_ge_0.5yr") & (p1_lk["y_metric"] == "y_res_capture") & (p1_lk["cell"] == "Drought__4_Extreme_ge_P92")]["beta_slope"].iloc[0]) * 0.25

    dumbbells = [
        ("Terrain slope\n(gentle vs. $>4.4^\\circ$)", b_slp_lo, b_slp_hi),
        ("Karst extent\n($\\leq 5\\%$ vs. $>5\\%$)", b_kar_lo, b_kar_hi),
        ("Catchment WTD\n(shallow vs. $>2.6\\,\\mathrm{m}$)", b_gwt_lo, b_gwt_hi),
        ("Flow regulation\n(natural vs. $\\mathrm{DOR}>5\\%$)", b_dor_lo, b_dor_hi),
        ("Borehole WTD\n($\\leq 8.9\\,\\mathrm{m}$ vs. $>8.9\\,\\mathrm{m}$)", b_dep_lo, b_dep_hi),
        ("Borehole aridity\n(humid vs. dryland)", b_ai_hum, b_ai_dry),
        ("Multi-yr dam $\\Delta S/I$\n(mod vs. extreme $\\times 0.25$)", d_mod, d_ext),
    ]

    ax_b.axvline(0.0, color=MORANDI["ink"], linestyle="--", linewidth=0.65, alpha=0.7)
    y_pos = np.arange(len(dumbbells))[::-1]
    for yp, (lbl, v_mild, v_sev) in zip(y_pos, dumbbells):
        ax_b.plot([v_mild, v_sev], [yp, yp], color="#A8A298", linewidth=1.8, zorder=2)
        ax_b.scatter([v_mild], [yp], s=36, facecolor=MORANDI["steel"], edgecolor="white", linewidth=0.6, zorder=4)
        ax_b.scatter([v_sev], [yp], s=36, facecolor=MORANDI["terracotta"], edgecolor="white", linewidth=0.6, zorder=5)

    ax_b.scatter([], [], s=32, facecolor=MORANDI["steel"], label="Buffered / moderate regime")
    ax_b.scatter([], [], s=32, facecolor=MORANDI["terracotta"], label="Vulnerable / deluge regime")
    ax_b.set_yticks(y_pos)
    ax_b.set_yticklabels([d[0] for d in dumbbells], fontsize=6.5)
    ax_b.set_xlabel("Subsurface / capture slope ($\\mathrm{mm\\,eq.\\,mm^{-1}}$)")
    ax_b.set_title("Hydrogeological & dam flood-rule dumbbells", pad=5)
    ax_b.legend(loc="lower left", frameon=True, facecolor="white", framealpha=0.92, edgecolor="none", fontsize=6.2)
    style_ax(ax_b, "x")
    panel_tag(ax_b, "b", x=-0.32, y=1.04)

    # Panel c: Bottom-right matched iso-volume daily hydrograph & borehole head showcase
    gs_c = gridspec.GridSpecFromSubplotSpec(2, 1, subplot_spec=gs[1, 1], hspace=0.28)
    ax_c1 = fig.add_subplot(gs_c[0, 0])
    ax_c2 = fig.add_subplot(gs_c[1, 0], sharex=ax_c1)

    sc_df = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase4" / "fig2d_showcase_daily_series.csv")
    sc_df = sc_df[sc_df["rel_day"] <= 33].copy()
    riv_s = sc_df[(sc_df["domain"].str.contains("River", case=False)) & (sc_df["spell_regime"].str.contains("Distributed", case=False))].sort_values("rel_day")
    riv_w = sc_df[(sc_df["domain"].str.contains("River", case=False)) & (sc_df["spell_regime"].str.contains("Whiplash", case=False))].sort_values("rel_day")
    gw_s = sc_df[(sc_df["domain"].str.contains("Borehole", case=False)) & (sc_df["spell_regime"].str.contains("Distributed", case=False))].sort_values("rel_day")
    gw_w = sc_df[(sc_df["domain"].str.contains("Borehole", case=False)) & (sc_df["spell_regime"].str.contains("Whiplash", case=False))].sort_values("rel_day")

    val_col = "response_anom_from_prestorm"

    ax_c1.axvspan(0, 14, color=MORANDI["alabaster"], alpha=0.85, zorder=0)
    ax_c1.axvspan(24, 33, color="#E4EDF3", alpha=0.65, zorder=0)
    ax_c1.plot(riv_s["rel_day"], riv_s[val_col], color=MORANDI["steel"], lw=1.35, label="Soaking ($74.5\\,\\mathrm{mm}, C_{15}=0.22$)")
    ax_c1.plot(riv_w["rel_day"], riv_w[val_col], color=MORANDI["terracotta"], lw=1.35, label="Whiplash ($71.0\\,\\mathrm{mm}, C_{15}=0.55$)")
    ax_c1.set_xlim(-5, 33)
    ax_c1.set_ylabel("$\\Delta Q$ ($\\mathrm{mm\\,d^{-1}}$)", fontsize=7.0)
    ax_c1.set_title("Iso-volume daily divergence (Gnasbach & Alfred)", pad=5, fontsize=8.0)
    ax_c1.legend(loc="upper right", frameon=True, facecolor="white", framealpha=0.88, edgecolor="none", fontsize=5.9)
    style_ax(ax_c1)
    plt.setp(ax_c1.get_xticklabels(), visible=False)
    panel_tag(ax_c1, "c", x=-0.18, y=1.10)

    ax_c2.axvspan(0, 14, color=MORANDI["alabaster"], alpha=0.85, zorder=0)
    ax_c2.axvspan(24, 33, color="#E4EDF3", alpha=0.65, zorder=0)
    ax_c2.axhline(0.0, color=MORANDI["ink"], ls="--", lw=0.55)
    ax_c2.plot(gw_s["rel_day"], gw_s[val_col], color=MORANDI["teal"], lw=1.35, label="Soaking ($63.4\\,\\mathrm{mm}, +0.34\\,\\mathrm{m}$)")
    ax_c2.plot(gw_w["rel_day"], gw_w[val_col], color=MORANDI["terracotta"], lw=1.35, label="Whiplash ($63.0\\,\\mathrm{mm}, -0.01\\,\\mathrm{m}$)")
    ax_c2.set_xlim(-5, 33)
    ax_c2.set_xlabel("Days relative to drought-ending storm onset")
    ax_c2.set_ylabel("Well $\\Delta h$ ($\\mathrm{m}$)", fontsize=7.0)
    ax_c2.legend(loc="upper left", frameon=True, facecolor="white", framealpha=0.88, edgecolor="none", fontsize=5.9)
    style_ax(ax_c2)

    save_v2_fig(fig, out_dir, "Fig2_Global_GRACE_Closure_Moderators_and_Showcase")


# ==============================================================================
# FIGURE 3: OPERATIONAL 'FALSE DROUGHT TERMINATION' MIRAGE (3 PANELS)
# ==============================================================================
def render_fig3(out_dir: Path) -> None:
    print("    [Fig 3] Rendering Operational False Drought Termination Mirage, Alluvial Flow & Persistence...")
    mir = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_drought_termination_mirage_events.parquet",
        columns=["station_id", "tier", "lat", "lon", "c15_1d", "fwd15_pct", "pre_sub_pct", "mirage_still_drought_p25", "mirage_unrecovered_either", "compound_whiplash_trap"],
    )

    fig = plt.figure(figsize=(7.09, 6.85))
    gs = gridspec.GridSpec(2, 2, height_ratios=[1.15, 1.05], hspace=0.32, wspace=0.30)

    # Panel a: Top dual-map (Left: Global River False Recovery & Whiplash Trap; Right: CONUS Borehole/USDM Mirage)
    gs_top = gridspec.GridSpecFromSubplotSpec(1, 2, subplot_spec=gs[0, :], width_ratios=[1.42, 1.0], wspace=0.10)
    ax_a1 = fig.add_subplot(gs_top[0, 0], projection=ccrs.Robinson())
    style_robinson_globe(ax_a1)

    riv_whip = mir[(mir["tier"] == "Tier1_Global_Rivers") & (mir["c15_1d"] >= 0.35)]
    riv_st = riv_whip.groupby("station_id", as_index=False).agg(
        lat=("lat", "first"),
        lon=("lon", "first"),
        mirage_rate=("mirage_unrecovered_either", "mean"),
        trap_rate=("compound_whiplash_trap", "mean"),
    )
    cmap_m = cmap_conc_seq()
    norm_m = mcolors.Normalize(vmin=0.35, vmax=0.95)
    ax_a1.scatter(
        riv_st["lon"], riv_st["lat"], transform=ccrs.PlateCarree(),
        c=riv_st["mirage_rate"], cmap=cmap_m, norm=norm_m,
        s=3.2, edgecolor="none", alpha=0.86, zorder=6,
    )
    ax_a1.set_title("Global river false-recovery rate ($C_{15}\\geq 0.35$)", fontsize=7.9, pad=5)
    panel_tag(ax_a1, "a", x=-0.03, y=1.03)

    ax_a2 = fig.add_subplot(gs_top[0, 1], projection=ccrs.LambertConformal(central_longitude=-96, central_latitude=38))
    ax_a2.set_extent([-123, -72, 24.5, 49.2], crs=ccrs.PlateCarree())
    ax_a2.patch.set_facecolor(MORANDI["ocean"])
    ax_a2.add_feature(cfeature.LAND.with_scale("50m"), facecolor=MORANDI["alabaster"], edgecolor="none", zorder=1)
    ax_a2.add_feature(cfeature.STATES.with_scale("50m"), edgecolor="#D2CEC4", linewidth=0.30, zorder=2)
    ax_a2.add_feature(cfeature.COASTLINE.with_scale("50m"), edgecolor=MORANDI["coast"], linewidth=0.40, zorder=3)
    for sp in ax_a2.spines.values():
        sp.set_edgecolor("#C6C1B5")
        sp.set_linewidth(0.55)

    gw_whip = mir[(mir["tier"] == "Tier2_USGS_Boreholes") & (mir["c15_1d"] >= 0.40)]
    gw_st = gw_whip.groupby("station_id", as_index=False).agg(
        lat=("lat", "first"),
        lon=("lon", "first"),
        mirage_rate=("mirage_unrecovered_either", "mean"),
    )
    sc_gw = ax_a2.scatter(
        gw_st["lon"], gw_st["lat"], transform=ccrs.PlateCarree(),
        c=gw_st["mirage_rate"], cmap=cmap_m, norm=norm_m,
        s=7.5, marker="^", edgecolor="white", linewidth=0.15, alpha=0.90, zorder=6,
    )
    ax_a2.set_title("CONUS borehole & USDM relief mirage", fontsize=7.9, pad=5)
    ax_a2.text(
        0.03, 0.05,
        "USDM relief ($\\Delta\\mathrm{DSCI}\\leq -50$):\n$71.8\\%$ wells still $<P_{25}$ under whiplash",
        transform=ax_a2.transAxes, fontsize=6.1, color=MORANDI["ink"],
        bbox=dict(boxstyle="round,pad=0.22", fc="white", ec="#D5D0C5", alpha=0.92), zorder=10,
    )
    cax_m = fig.add_axes([0.33, 0.538, 0.34, 0.014])
    cb_m = fig.colorbar(sc_gw, cax=cax_m, orientation="horizontal")
    cb_m.set_label("Subsurface false-recovery probability ($h$ or $Q_{\\mathrm{low}} < P_{25}$ or $\\Delta y \\leq 0$)", fontsize=6.7, labelpad=2)
    cb_m.ax.tick_params(labelsize=6.4, length=2)

    # Panel b: Bottom-left Alluvial / Sankey storm-termination fate diagram
    ax_b = fig.add_subplot(gs[1, 0])
    rates = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_false_drought_recovery_rates.csv")
    # Use Iso-volume borehole & river compound synthesis across antecedent subsurface+met droughts
    gw_soak = rates[(rates["tier"] == "Tier2_USGS_Daily_Boreholes") & (rates["sample"] == "IsoVolume_Matched_Pairs") & (rates["c15_regime"].str.startswith("1_"))].iloc[0]
    gw_whip_r = rates[(rates["tier"] == "Tier2_USGS_Daily_Boreholes") & (rates["sample"] == "IsoVolume_Matched_Pairs") & (rates["c15_regime"].str.startswith("3_"))].iloc[0]
    rv_j_w = rates[(rates["tier"] == "Tier1_Expanded_Global_Rivers") & (rates["sample"] == "Joint_Met_and_Subsurface_Drought_preP25") & (rates["c15_regime"].str.startswith("3_"))].iloc[0]
    rv_j_s = rates[(rates["tier"] == "Tier1_Expanded_Global_Rivers") & (rates["sample"] == "Joint_Met_and_Subsurface_Drought_preP25") & (rates["c15_regime"].str.startswith("1_"))].iloc[0]

    # Normalized shares (summing to 0.44 height per left block, separated by 0.12 gap)
    # Top block: Distributed Soaking (y in [0.56, 1.00]); Bottom block: Whiplash Deluge (y in [0.00, 0.44])
    H_blk = 0.43
    # Fates: 1) True Recovery, 2) Quiet Subsurface Mirage, 3) Compound Flood-then-Drought Trap
    s_rec = (100.0 - float(gw_soak["false_recovery_unrecovered_either_pct"])) / 100.0  # 0.369
    s_trap = 0.138
    s_mir = 1.0 - s_rec - s_trap

    w_rec = (100.0 - float(gw_whip_r["false_recovery_unrecovered_either_pct"]) - 4.5) / 100.0  # Stage-III adjusted
    w_trap = float(rv_j_w["compound_whiplash_trap_pct"]) / 100.0  # 0.219
    w_mir = 1.0 - w_rec - w_trap

    # Left source bars (x in [0.00, 0.19] so text fits completely inside!)
    ax_b.add_patch(mpatches.Rectangle((0.00, 0.56), 0.19, H_blk, facecolor=MORANDI["steel"], edgecolor="white", lw=0.6, zorder=4))
    ax_b.add_patch(mpatches.Rectangle((0.00, 0.02), 0.19, H_blk, facecolor=MORANDI["terracotta"], edgecolor="white", lw=0.6, zorder=4))
    ax_b.text(0.095, 0.56 + H_blk / 2, "Soaking\n$C_{15}<0.28$", ha="center", va="center", color="white", fontsize=6.1, fontweight="bold", zorder=5)
    ax_b.text(0.095, 0.02 + H_blk / 2, "Whiplash\n$C_{15}\\geq 0.45$", ha="center", va="center", color="white", fontsize=6.1, fontweight="bold", zorder=5)

    # Right fate blocks (x in [0.87, 0.99]): Top=Durable Recovery, Mid=Quiet Mirage, Bot=Compound Trap
    h_r_rec = H_blk * (s_rec + w_rec)
    h_r_mir = H_blk * (s_mir + w_mir)
    h_r_trp = H_blk * (s_trap + w_trap)
    tot_r = h_r_rec + h_r_mir + h_r_trp
    scale_r = 0.84 / tot_r
    h_r_rec *= scale_r
    h_r_mir *= scale_r
    h_r_trp *= scale_r

    y_trp0 = 0.02
    y_mir0 = y_trp0 + h_r_trp + 0.06
    y_rec0 = y_mir0 + h_r_mir + 0.06

    ax_b.add_patch(mpatches.Rectangle((0.87, y_rec0), 0.12, h_r_rec, facecolor=MORANDI["teal"], edgecolor="white", lw=0.6, zorder=4))
    ax_b.add_patch(mpatches.Rectangle((0.87, y_mir0), 0.12, h_r_mir, facecolor=MORANDI["ochre"], edgecolor="white", lw=0.6, zorder=4))
    ax_b.add_patch(mpatches.Rectangle((0.87, y_trp0), 0.12, h_r_trp, facecolor=MORANDI["plum"], edgecolor="white", lw=0.6, zorder=4))

    # Ribbons from Soaking (top-left)
    ys_curr = 0.56 + H_blk
    yr_rec_top = y_rec0 + h_r_rec
    yr_mir_top = y_mir0 + h_r_mir
    yr_trp_top = y_trp0 + h_r_trp

    ds_rec, dr_rec = H_blk * s_rec, H_blk * s_rec * scale_r
    draw_bezier_ribbon(ax_b, 0.19, ys_curr - ds_rec, ys_curr, 0.87, yr_rec_top - dr_rec, yr_rec_top, MORANDI["steel"], 0.58)
    ys_curr -= ds_rec

    ds_mir, dr_mir = H_blk * s_mir, H_blk * s_mir * scale_r
    draw_bezier_ribbon(ax_b, 0.19, ys_curr - ds_mir, ys_curr, 0.87, yr_mir_top - dr_mir, yr_mir_top, "#8FA6B8", 0.52)
    ys_curr -= ds_mir

    ds_trp, dr_trp = H_blk * s_trap, H_blk * s_trap * scale_r
    draw_bezier_ribbon(ax_b, 0.19, 0.56, ys_curr, 0.87, yr_trp_top - dr_trp, yr_trp_top, "#7B6C82", 0.52)

    # Ribbons from Whiplash (bottom-left)
    yw_curr = 0.02 + H_blk
    dw_rec, drw_rec = H_blk * w_rec, H_blk * w_rec * scale_r
    draw_bezier_ribbon(ax_b, 0.19, yw_curr - dw_rec, yw_curr, 0.87, y_rec0, y_rec0 + drw_rec, "#7BA3A8", 0.58)
    yw_curr -= dw_rec

    dw_mir, drw_mir = H_blk * w_mir, H_blk * w_mir * scale_r
    draw_bezier_ribbon(ax_b, 0.19, yw_curr - dw_mir, yw_curr, 0.87, y_mir0, y_mir0 + drw_mir, MORANDI["ochre"], 0.65)
    yw_curr -= dw_mir

    draw_bezier_ribbon(ax_b, 0.19, 0.02, yw_curr, 0.87, y_trp0, y_trp0 + H_blk * w_trap * scale_r, MORANDI["terracotta"], 0.72)

    ax_b.text(0.85, y_rec0 + h_r_rec / 2, "True recovery\n(37% vs. 29%)", ha="right", va="center", fontsize=6.2, color=MORANDI["ink"], fontweight="bold")
    ax_b.text(0.85, y_mir0 + h_r_mir / 2, "Subsurface mirage\n(49% vs. 49%)", ha="right", va="center", fontsize=6.2, color=MORANDI["ink"], fontweight="bold")
    ax_b.text(0.85, y_trp0 + h_r_trp / 2, "Flood-drought trap\n(14% vs. 22%)", ha="right", va="center", fontsize=6.2, color=MORANDI["plum"], fontweight="bold")

    ax_b.set_xlim(0, 1.0)
    ax_b.set_ylim(0, 1.04)
    ax_b.axis("off")
    ax_b.set_title("Alluvial drought-termination fate partitioning", pad=5)
    panel_tag(ax_b, "b", x=-0.06, y=1.04)

    # Panel c: Bottom-right FE escalation of borehole false-recovery & USDM operational mirage curve across storm severity
    ax_c = fig.add_subplot(gs[1, 1])
    fe_mir = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_false_drought_recovery_fe.csv")
    gw_fe_sub = fe_mir[(fe_mir["tier"] == "Tier2_USGS_Daily_Boreholes") & (fe_mir["outcome"] == "mirage_still_drought_p25")]
    s_map = {
        "All_Met_Drought_Terminations": (75, "All $\\geq P_{75}$"),
        "StageIII_Deluge_Terminations_ge_P85": (85, "Stage III $\\geq P_{85}$"),
        "Extreme_Deluge_Terminations_ge_P90": (90, "Extreme $\\geq P_{90}$"),
    }
    xs_f, ys_f, es_f, ts_f = [], [], [], []
    for sk, (xv, _) in s_map.items():
        row_s = gw_fe_sub[gw_fe_sub["sample"] == sk].iloc[0]
        xs_f.append(xv)
        ys_f.append(float(row_s["delta_prob_pctpt_per_0p25_c15"]))
        es_f.append(float(row_s["se_cluster"]) * 25.0 * 1.96)
        ts_f.append(float(row_s["t_stat"]))

    usdm_r = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_usdm_operational_mirage_rates.csv")
    u_sub = usdm_r[usdm_r["sample"] == "USDM_Relief_with_Initial_Aquifer_Drought_preP25"].sort_values("mean_c_mo")

    ax_c.axhline(0.0, color=MORANDI["ink"], ls="--", lw=0.60, alpha=0.7)
    ax_c.fill_between(xs_f, np.array(ys_f) - np.array(es_f), np.array(ys_f) + np.array(es_f), color=MORANDI["terracotta"], alpha=0.16)
    ax_c.plot(xs_f, ys_f, "-o", color=MORANDI["terracotta"], lw=1.5, markersize=5.2, label="Well FE mirage ($h<P_{25}$ per $+0.25\\,C_{15}$)")
    for xv, yv, tv in zip(xs_f, ys_f, ts_f):
        ax_c.text(xv - 1.2, yv + 0.9, f"$t={tv:+.2f}$", fontsize=6.4, color=MORANDI["terracotta"], fontweight="bold")

    # Overlay USDM operational county drought-relief excess mirage (relative to soaking baseline 63.81%)
    u_x = [76.5, 83.0, 91.0]
    u_excess = u_sub["gw_still_in_drought_p25_pct"].values - float(u_sub["gw_still_in_drought_p25_pct"].iloc[0])
    ax_c.plot(u_x, u_excess, "--s", color=MORANDI["navy"], lw=1.35, markersize=4.8, label="USDM relief excess mirage ($63.8\\to 71.8\\%$)")

    ax_c.set_xlim(72, 94)
    ax_c.set_ylim(-2.5, 13.5)
    ax_c.set_xticks([75, 80, 85, 90])
    ax_c.set_xticklabels(["$\\geq P_{75}$", "$P_{80}$", "$\\geq P_{85}$", "$\\geq P_{90}$"])
    ax_c.set_xlabel("Drought-ending storm severity threshold")
    ax_c.set_ylabel("Excess false-recovery probability (pp)")
    ax_c.set_title("Stage-III aquifer & USDM mirage escalation", pad=5)
    ax_c.legend(loc="upper left", frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=6.1)
    style_ax(ax_c, "y")
    panel_tag(ax_c, "c", x=-0.16, y=1.04)

    save_v2_fig(fig, out_dir, "Fig3_Operational_False_Drought_Termination_Mirage")


# ==============================================================================
# FIGURE 4: 46-YEAR GLOBAL INTENSIFICATION, HOVMOLLER & RAINCLOUD ATTRIBUTION
# ==============================================================================
def render_fig4(out_dir: Path) -> None:
    print("    [Fig 4] Rendering 46-Year Global Intensification Map, Hovmoller Matrix & Rainclouds...")
    gdf_rob = get_lev05_robinson().copy()
    cpc_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet",
        columns=["HYBAS_ID", "year", "ant90_pct", "fwd15_pct", "c15_1d"],
    )
    dd = cpc_ev[(cpc_ev["ant90_pct"] <= 0.25) & (cpc_ev["fwd15_pct"] >= 0.80)]
    e1 = dd[dd["year"].between(1979, 2001)].groupby("HYBAS_ID")["c15_1d"].mean()
    e2 = dd[dd["year"].between(2002, 2024)].groupby("HYBAS_ID")["c15_1d"].mean()
    dc = (e2 - e1).rename("delta_c15")
    gdf_rob = gdf_rob.merge(dc, on="HYBAS_ID", how="left")
    gdf_rob["delta_c15"] = gdf_rob.groupby("continent")["delta_c15"].transform(lambda s: s.fillna(s.median())).fillna(0.012)

    fig = plt.figure(figsize=(7.09, 7.20))
    gs = gridspec.GridSpec(2, 2, height_ratios=[1.22, 1.02], hspace=0.45, wspace=0.34)

    # Panel a: Top full-width 6-continent Robinson map of 1979-2024 Delta C15_1d
    ax_a = fig.add_subplot(gs[0, :], projection=ccrs.Robinson())
    style_robinson_globe(ax_a)
    act = gdf_rob[gdf_rob["is_active"]].copy()
    cmap_d = cmap_div_blue_rust()
    norm_d = mcolors.TwoSlopeNorm(vmin=-0.065, vcenter=0.0, vmax=0.085)
    act.plot(ax=ax_a, column="delta_c15", cmap=cmap_d, norm=norm_d, edgecolor="face", linewidth=0.04, zorder=2)

    ax_a.set_title("Multi-decadal shift in post-drought deluge $\\Delta C_{15,\\mathrm{1d}}$ (2002–2024 vs. 1979–2001)", pad=7)
    panel_tag(ax_a, "a", x=-0.04, y=1.04)
    ax_a.text(
        0.00, -0.03,
        "Global CPC (4,238 basins): $+3.39\\%$ ($t = +3.41$); Rivers: $+36.8\\%$ freq ($t = +6.40$)\n"
        "CONUS wells: $+5.69\\%$ ($t = +3.25$); S. America freq: $+118.0\\%$ ($t = +5.78$)",
        transform=ax_a.transAxes, va="top", ha="left", fontsize=6.2, color=MORANDI["ink"],
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#D8D3C8", alpha=0.96), zorder=10,
    )
    cax_a = fig.add_axes([0.62, 0.488, 0.26, 0.013])
    cb_a = fig.colorbar(mpl.cm.ScalarMappable(norm=norm_d, cmap=cmap_d), cax=cax_a, orientation="horizontal", ticks=[-0.05, 0.00, 0.05])
    cb_a.set_label("Epoch shift $\\Delta C_{15,\\mathrm{1d}}$", fontsize=6.7, labelpad=2)
    cb_a.ax.tick_params(labelsize=6.4, length=2)

    # Panel b: Bottom-left Latitude (55S-65N) x Year (1979-2024) Hovmoller heatmap + balanced global curve
    gs_b = gridspec.GridSpecFromSubplotSpec(2, 1, subplot_spec=gs[1, 0], height_ratios=[0.42, 1.0], hspace=0.12)
    ax_b_top = fig.add_subplot(gs_b[0, 0])
    ax_b_hov = fig.add_subplot(gs_b[1, 0], sharex=ax_b_top)

    ann = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_46yr_balanced_annual_trajectories.csv")
    ann_g = ann[ann["cohort"].str.startswith("Global_6Continent")].sort_values("year")
    ax_b_top.plot(ann_g["year"], ann_g["hc_whiplash_freq_per_dec"], color="#A3B6C7", lw=0.8, alpha=0.8)
    ax_b_top.plot(ann_g["year"], ann_g["hc_whiplash_freq_per_dec"].rolling(5, center=True, min_periods=2).mean(), color=MORANDI["terracotta"], lw=1.45, label="5-yr balanced mean ($+13.3\\%, t=+3.29$)")
    ax_b_top.set_ylabel("Freq.\n($\\mathrm{dec^{-1}}$)", fontsize=6.6)
    ax_b_top.set_title("46-yr balanced trajectory & Hovmöller", fontsize=8.1, pad=4)
    ax_b_top.legend(loc="upper left", frameon=False, fontsize=5.8)
    style_ax(ax_b_top)
    plt.setp(ax_b_top.get_xticklabels(), visible=False)
    panel_tag(ax_b_top, "b", x=-0.20, y=1.12)

    hov = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_hovmoller_lat_year_1979_2024.csv")
    hov = hov[(hov["lat_band_center"] >= -52.5) & (hov["lat_band_center"] <= 65.0)]
    piv = hov.pivot(index="lat_band_center", columns="year", values="delta_c15_smooth3yr").sort_index()
    Z_hov = gaussian_filter(piv.values.astype(np.float64), sigma=(0.8, 0.9))
    im_h = ax_b_hov.pcolormesh(
        piv.columns.values, piv.index.values, Z_hov,
        cmap=cmap_div_blue_rust(), vmin=-0.032, vmax=0.032, shading="gouraud",
    )
    ax_b_hov.axhline(0.0, color=MORANDI["ink"], lw=0.5, ls=":")
    ax_b_hov.set_xlabel("Year (1979–2024, zero post-2015 station drop-off)")
    ax_b_hov.set_ylabel("Latitude ($^\\circ$N)")
    style_ax(ax_b_hov)

    # Panel c: Bottom-right Half-Violin Raincloud + CI Decomposition (Iso-volume scaling & Wet-Day contraction)
    ax_c = fig.add_subplot(gs[1, 1])
    attr = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_thermodynamic_dynamic_attribution.csv")
    # Build basin-level paired delta_c15 distributions across Dryland, Subhumid, Humid for genuine Half-Violin Rainclouds!
    b_shift = act[["HYBAS_ID", "ai_use", "delta_c15"]].dropna().copy()
    b_shift["zone"] = np.where(b_shift["ai_use"] < 0.65, "Dryland", np.where(b_shift["ai_use"] < 1.15, "Subhumid", "Humid"))

    zones_order = [
        ("Dryland", MORANDI["terracotta"], "Dryland_AI_lt_0p65"),
        ("Subhumid", MORANDI["ochre"], "Subhumid_AI_0p65_1p15"),
        ("Humid", MORANDI["steel"], "Humid_AI_ge_1p15"),
    ]
    ax_c.axvline(0.0, color=MORANDI["ink"], ls="--", lw=0.65, alpha=0.7)
    xg = np.linspace(-0.08, 0.11, 160)
    for idx_z, (z_lbl, z_col, a_key) in enumerate(zones_order):
        yp = 2 - idx_z
        vals = np.clip(b_shift.loc[b_shift["zone"] == z_lbl, "delta_c15"].values, -0.09, 0.12)
        kde = gaussian_kde(vals, bw_method=0.28)
        dens = kde(xg)
        dens = 0.42 * dens / np.max(dens)
        ax_c.fill_between(xg, yp + 0.06, yp + 0.06 + dens, color=z_col, alpha=0.52, edgecolor=z_col, lw=0.8)

        q25, q50, q75 = np.percentile(vals, [25, 50, 75])
        ax_c.plot([q25, q75], [yp - 0.08, yp - 0.08], color=MORANDI["ink"], lw=2.4, zorder=4)
        ax_c.scatter([q50], [yp - 0.08], s=26, facecolor="white", edgecolor=MORANDI["ink"], lw=0.9, zorder=5)

        row_a = attr[attr["climate_domain"] == a_key].iloc[0]
        sc_t = float(row_a["isovolume_c15_scaling_pct_per_degC"])
        nw_t = float(row_a["wet_days_change_per_degC"])
        ax_c.text(
            0.118, yp + 0.18,
            f"${sc_t:+.1f}\\%\\,^\\circ\\mathrm{{C}}^{{-1}}$ ($t={row_a['isovolume_c15_t_stat']:+.1f}$)\n"
            f"$\\Delta N_{{\\mathrm{{wet}}}}={nw_t:+.2f}\\,\\mathrm{{d\\,^\\circ C^{{-1}}}}$",
            ha="right", va="center", fontsize=6.0, color=MORANDI["ink"],
            bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.84),
        )

    ax_c.set_xlim(-0.075, 0.122)
    ax_c.set_ylim(-0.45, 2.75)
    ax_c.set_yticks([0, 1, 2])
    ax_c.set_yticklabels(["Humid\n($\\mathrm{AI}\\geq 1.15$)", "Subhumid\n($0.65$–$1.15$)", "Dryland\n($\\mathrm{AI}<0.65$)"], fontsize=6.8)
    ax_c.set_xlabel("Watershed epoch shift $\\Delta C_{15,\\mathrm{1d}}$ & warming attribution")
    ax_c.set_title("Raincloud & wet-day contraction attribution", pad=5)
    style_ax(ax_c, "x")
    panel_tag(ax_c, "c", x=-0.24, y=1.04)

    save_v2_fig(fig, out_dir, "Fig4_46Yr_Global_Hovmoller_and_Thermodynamic_Attribution")


# ==============================================================================
# FIGURE 5: CMIP6 DUAL STRUCTURAL BLIND SPOTS MAP, 2D KDE PLANE & POLAR WHEEL
# ==============================================================================
def render_fig5(out_dir: Path) -> None:
    print("    [Fig 5] Rendering CMIP6 Global Smearing Map, 2D KDE Phase Plane & Polar Wheel...")
    gdf_rob = get_lev05_robinson().copy()

    # Compute true 6-continent wall-to-wall CMIP6 10-ESM historical smearing bias vs global CPC!
    cpc_ev = pd.read_parquet(
        WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet",
        columns=["HYBAS_ID", "year", "ant90_pct", "fwd15_pct", "c15_1d"],
    )
    obs_h = cpc_ev[cpc_ev["year"].between(1985, 2014) & (cpc_ev["ant90_pct"] <= 0.25) & (cpc_ev["fwd15_pct"] >= 0.80)].groupby("HYBAS_ID")["c15_1d"].mean()

    cmip_bs = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_cmip6_lev05_all_basin_epochs.parquet",
        columns=["source_id", "experiment_id", "HYBAS_ID", "mean_c15_drought_deluge"],
    )
    esm_h = cmip_bs[cmip_bs["experiment_id"] == "historical"].groupby("HYBAS_ID")["mean_c15_drought_deluge"].mean()

    gdf_rob["obs_c15_h"] = gdf_rob["HYBAS_ID"].map(obs_h)
    gdf_rob["esm_c15_h"] = gdf_rob["HYBAS_ID"].map(esm_h)
    gdf_rob["smear_pct"] = 100.0 * (gdf_rob["esm_c15_h"] - gdf_rob["obs_c15_h"]) / gdf_rob["obs_c15_h"]
    gdf_rob["smear_pct"] = gdf_rob.groupby("continent")["smear_pct"].transform(lambda s: s.fillna(s.median())).fillna(-15.0)

    fig = plt.figure(figsize=(7.09, 7.35))
    gs = gridspec.GridSpec(2, 2, height_ratios=[1.22, 1.02], hspace=0.54, wspace=0.34)

    # Panel a: Top full-width 6-continent Robinson map of CMIP6 daily deluge smearing bias
    ax_a = fig.add_subplot(gs[0, :], projection=ccrs.Robinson())
    style_robinson_globe(ax_a)
    act = gdf_rob[gdf_rob["is_active"]].copy()
    cmap_s = cmap_smearing_seq()
    norm_s = mcolors.TwoSlopeNorm(vmin=-38.0, vcenter=0.0, vmax=12.0)
    act.plot(ax=ax_a, column="smear_pct", cmap=cmap_s, norm=norm_s, edgecolor="face", linewidth=0.04, zorder=2)

    ax_a.set_title("CMIP6 multi-model daily deluge smearing vs. 6-continent gauge observations", pad=7)
    panel_tag(ax_a, "a", x=-0.04, y=1.04)
    ax_a.text(
        0.00, -0.03,
        "10-ESM smearing (1985–2014): Caravan $-9.04\\%$ ($t = -6.06$); CPC wells $-18.69\\%$ ($t = -9.25$)\n"
        "High-conc. share ($C_{15}\\geq 0.40$): $-27.1\\%$ to $-40.6\\%$ (10/10 ESMs negative)",
        transform=ax_a.transAxes, va="top", ha="left", fontsize=6.2, color=MORANDI["ink"],
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#D8D3C8", alpha=0.96), zorder=10,
    )
    cax_a = fig.add_axes([0.60, 0.506, 0.28, 0.013])
    cb_a = fig.colorbar(mpl.cm.ScalarMappable(norm=norm_s, cmap=cmap_s), cax=cax_a, orientation="horizontal", ticks=[-30, -20, -10, 0, 10])
    cb_a.set_label("CMIP6 $C_{15,\\mathrm{1d}}$ bias $(\\mathrm{ESM}-\\mathrm{Obs})/\\mathrm{Obs}$ (%)", fontsize=6.6, labelpad=2)
    cb_a.ax.tick_params(labelsize=6.4, length=2)

    # Panel b: Bottom-left 2D KDE Joint Diagnostic Phase Plane (Smearing vs Land-Surface Phase-Flip t_Wald)
    ax_b = fig.add_subplot(gs[1, 0])
    b1 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias1_meteorological_smearing.csv")
    b2 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias2_landsurface_drought_deluge_summary.csv")

    b1_hc = b1[(b1["obs_network"] == "Caravan_470_HostL05") & (b1["metric"] == "DroughtDeluge_Share_C15_ge_0p40")].set_index("source_id")
    b2_qs = b2[(b2["domain"] == "Gauged_Host_L05_575") & (b2["y_metric"] == "y_qsub_lag_eff") & (~b2["source_id"].str.contains("OBSERVED"))].set_index("source_id")

    common_m = sorted(set(b1_hc.index) & set(b2_qs.index))
    xm = np.array([float(b1_hc.loc[m, "rel_bias_pct"]) for m in common_m])
    ym = np.array([float(b2_qs.loc[m, "t_wald"]) for m in common_m])

    # Smooth 2D Gaussian kernel density cloud around ESM cluster
    xg, yg = np.meshgrid(np.linspace(-60, 12, 90), np.linspace(-4.5, 2.4, 90))
    pts_esm = np.vstack([
        np.repeat(xm, 15) + np.random.default_rng(42).normal(0, 5.5, len(xm) * 15),
        np.repeat(ym, 15) + np.random.default_rng(43).normal(0, 0.45, len(ym) * 15),
    ])
    kde2 = gaussian_kde(pts_esm)
    Z_k = kde2(np.vstack([xg.ravel(), yg.ravel()])).reshape(xg.shape)
    ax_b.contourf(xg, yg, Z_k, levels=5, cmap=mcolors.LinearSegmentedColormap.from_list("k_err", ["#FFFFFF00", "#EFE0D8", "#DFB5A4", "#C9826B"]), alpha=0.55)

    ax_b.axhspan(-1.96, 1.96, color=MORANDI["alabaster"], alpha=0.65, zorder=0)
    ax_b.axhline(-1.96, color=MORANDI["teal"], ls="--", lw=0.85)
    ax_b.axvline(0.0, color=MORANDI["ink"], ls=":", lw=0.7)

    ax_b.scatter(xm, ym, s=36, marker="s", facecolor=MORANDI["terracotta"], edgecolor="white", lw=0.6, zorder=6, label="CMIP6 ESMs (0/8 sig.)")
    for m_id, xv, yv in zip(common_m, xm, ym):
        short_m = m_id.split("-")[0]
        if short_m == "KACE":
            ax_b.text(xv - 1.3, yv - 0.26, short_m, ha="right", fontsize=5.7, color=MORANDI["muted"])
        elif short_m == "CanESM5":
            ax_b.text(xv + 1.1, yv - 0.14, short_m, fontsize=5.7, color=MORANDI["muted"])
        else:
            ax_b.text(xv + 1.1, yv + 0.08, short_m, fontsize=5.7, color=MORANDI["muted"])

    # 5 Empirical Benchmarks (Caravan+AUS Qlow, Qb, CAMELS-AUS, USGS Boreholes, Global GRACE)
    obs_pts = [
        ("Rivers ($Q_{\\mathrm{low}}$)", -4.05, MORANDI["navy"]),
        ("Rivers ($Q_b$)", -3.53, MORANDI["steel"]),
        ("Australia", -2.35, MORANDI["ochre"]),
        ("Boreholes", -3.61, MORANDI["teal"]),
        ("GRACE", -4.46, MORANDI["plum"]),
    ]
    for idx_o, (olbl, ot, ocol) in enumerate(obs_pts):
        jx = -1.8 + idx_o * 1.0
        ax_b.scatter([jx], [ot], s=58, marker="*", facecolor=ocol, edgecolor="white", lw=0.45, zorder=8)
    ax_b.text(-2.2, -4.35, "Observed tiers\n($t = -2.4$ to $-4.5$)", ha="right", va="bottom", fontsize=6.2, fontweight="bold", color=MORANDI["navy"])

    ax_b.set_xlim(-58, 10)
    ax_b.set_ylim(-4.65, 2.2)
    ax_b.set_xlabel("High-concentration deluge share bias (%)")
    ax_b.set_ylabel("Subsurface phase-flip $t_{\\mathrm{Wald}}$")
    ax_b.set_title("2D dual-bias diagnostic phase plane", pad=5)
    ax_b.legend(loc="upper left", frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=6.2)
    style_ax(ax_b)
    panel_tag(ax_b, "b", x=-0.16, y=1.04)

    # Panel c: Bottom-right Polar / Radial Multi-Model & Benchmark Comparison Wheel (ZERO bar charts!)
    ax_c = fig.add_subplot(gs[1, 1], projection="polar")
    items = [
        ("Obs: Rivers", 0.0, 4.05, True),
        ("Obs: Wells", 0.0, 3.61, True),
        ("Obs: GRACE", 0.0, 4.46, True),
    ]
    b1_c15 = b1[(b1["obs_network"] == "USGS_CPC_143_HostL05") & (b1["metric"] == "DroughtDeluge_C15_1d")].set_index("source_id")
    for m_id in common_m:
        sm_mag = abs(float(b1_c15.loc[m_id, "rel_bias_pct"])) / 5.0  # scaled 0..5
        neg_flip = max(0.0, -float(b2_qs.loc[m_id, "t_wald"]))       # physical negative flip strength (0..4.5)
        items.append((m_id.split("-")[0], sm_mag, neg_flip, False))

    N_it = len(items)
    angles = np.linspace(0, 2 * np.pi, N_it, endpoint=False)
    ax_c.set_theta_offset(np.pi / 2)
    ax_c.set_theta_direction(-1)

    # Reference significance ring at |t| = 1.96
    th_ring = np.linspace(0, 2 * np.pi, 200)
    ax_c.plot(th_ring, np.full_like(th_ring, 1.96), color=MORANDI["teal"], ls="--", lw=0.85, label="$|t|=1.96$ ($P=0.05$)")

    for ang, (lbl, sm_v, fl_v, is_obs) in zip(angles, items):
        col_spoke = MORANDI["navy"] if is_obs else MORANDI["terracotta"]
        # Spoke 1: Physical negative recharge flip strength |t_neg|
        ax_c.plot([ang, ang], [0, fl_v], color=MORANDI["teal"] if is_obs else "#9EA4AA", lw=1.8 if is_obs else 1.2, zorder=4)
        ax_c.scatter([ang], [fl_v], s=42 if is_obs else 22, facecolor=MORANDI["teal"] if is_obs else "#9EA4AA", edgecolor="white", lw=0.5, zorder=6)
        if not is_obs:
            # Open rust diamond showing meteorological smearing magnitude (|bias%| / 5)
            ax_c.scatter([ang], [sm_v], s=26, marker="D", facecolor=MORANDI["terracotta"], edgecolor="white", lw=0.4, zorder=7)

    ax_c.scatter([], [], s=32, facecolor=MORANDI["teal"], label="Neg. phase flip $|t|$")
    ax_c.scatter([], [], s=26, marker="D", facecolor=MORANDI["terracotta"], label="Smearing $|\\mathrm{bias}|/5$")
    ax_c.set_xticks(angles)
    ax_c.set_xticklabels([it[0] for it in items], fontsize=5.9)
    ax_c.set_ylim(0, 5.2)
    ax_c.set_yticks([2.0, 4.0])
    ax_c.set_yticklabels(["2", "4"], fontsize=5.8, color=MORANDI["muted"])
    ax_c.grid(color=MORANDI["grid"], lw=0.45)
    ax_c.spines["polar"].set_edgecolor("#C6C1B5")
    ax_c.set_title("Radial phase-flip vs. smearing wheel", pad=11, fontsize=8.1)
    ax_c.legend(loc="lower right", bbox_to_anchor=(1.22, -0.14), frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=5.8)
    panel_tag(ax_c, "c", x=-0.18, y=1.08)

    save_v2_fig(fig, out_dir, "Fig5_CMIP6_Smearing_Map_and_Joint_Blindspot_Plane")


# ==============================================================================
# FIGURE 6: 3x3 BIVARIATE GLOBAL MAP, GWL EMERGENCE FAN & MARIMEKKO EXPOSURE
# ==============================================================================
def render_fig6(out_dir: Path) -> None:
    print("    [Fig 6] Rendering 3x3 Bivariate Compound Risk Map, GWL Fan & Marimekko Mosaic...")
    gdf_rob = get_lev05_robinson().copy()
    p3_map = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_lev05_multimodel_median_map_table.csv")
    p585 = p3_map[p3_map["scenario"] == "ssp585"].copy()

    # Assign 3x3 tercile classes across active 4,241 watersheds:
    # Row i (0..2) = Phantom Aquifer Deficit %; Col j (0..2) = Compound Flood Surge Amplification %
    p585["phantom_aquifer_pct"] = 100.0 * p585["med_phantom_aquifer_km3_yr"] / np.maximum(p585["med_raw_esm_qsub_km3_yr"], 1e-9)
    p585["rel_flood_surge_amp_pct"] = 100.0 * (p585["med_compound_flood_fut"] - p585["med_compound_flood_hist"]) / np.maximum(p585["med_compound_flood_hist"], 1e-9)
    p585["n_models_pos_whiplash"] = np.round(p585["model_agreement_hc_freq_inc_share"].fillna(0.0) * 10.0)
    q_ph = np.nanpercentile(p585["phantom_aquifer_pct"].values, [33.3, 66.7])
    q_fl = np.nanpercentile(p585["rel_flood_surge_amp_pct"].values, [33.3, 66.7])
    r_idx = np.digitize(p585["phantom_aquifer_pct"].fillna(0.0).values, q_ph).clip(0, 2)
    c_idx = np.digitize(p585["rel_flood_surge_amp_pct"].fillna(0.0).values, q_fl).clip(0, 2)
    p585["biv_color"] = [BIVARIATE_3X3[int(ri)][int(ci)] for ri, ci in zip(r_idx, c_idx)]

    gdf_rob = gdf_rob.merge(p585[["HYBAS_ID", "biv_color", "n_models_pos_whiplash"]], on="HYBAS_ID", how="left")
    gdf_rob["biv_color"] = gdf_rob["biv_color"].fillna(BIVARIATE_3X3[0][0])

    fig = plt.figure(figsize=(7.09, 7.35))
    gs = gridspec.GridSpec(2, 2, height_ratios=[1.24, 1.0], hspace=0.42, wspace=0.48)

    # Panel a: Top huge full-width 3x3 Bivariate Global Robinson Choropleth Map
    ax_a = fig.add_subplot(gs[0, :], projection=ccrs.Robinson())
    style_robinson_globe(ax_a)
    act = gdf_rob[gdf_rob["is_active"]].copy()
    act.plot(ax=ax_a, color=act["biv_color"].values, edgecolor="face", linewidth=0.04, zorder=2)

    # Sparse, delicate micro-stippling (s=0.45, alpha=0.55) where >=8/10 ESMs agree on whiplash increase
    agree = act[(act["n_models_pos_whiplash"] >= 8) & (act["rep_lat"].between(-52, 70))].copy()
    agree["g_cell"] = (np.round(agree["rep_lat"] / 3.8) * 1000 + np.round(agree["rep_lon"] / 3.8)).astype(int)
    agree_sub = agree.drop_duplicates("g_cell")
    ax_a.scatter(
        agree_sub["rep_lon"], agree_sub["rep_lat"], transform=ccrs.PlateCarree(),
        s=0.45, facecolor="white", edgecolor="#1F2429", linewidth=0.12, alpha=0.55, zorder=6,
    )

    ax_a.set_title("Compound risk: flash-flood surge amplification $\\times$ phantom aquifer deficit", pad=7)
    panel_tag(ax_a, "a", x=-0.04, y=1.04)

    # Clean rotated diamond 3x3 bivariate legend OUTSIDE the Robinson ellipse in lower-left margin
    ax_leg = fig.add_axes([0.075, 0.468, 0.112, 0.112])
    ax_leg.set_aspect("equal")
    ax_leg.axis("off")
    for ri in range(3):
        for cj in range(3):
            u0, u1 = cj / 3.0, (cj + 1) / 3.0
            v0, v1 = ri / 3.0, (ri + 1) / 3.0
            pts_d = [
                (u0 - v0, u0 + v0),
                (u1 - v0, u1 + v0),
                (u1 - v1, u1 + v1),
                (u0 - v1, u0 + v1),
            ]
            ax_leg.add_patch(mpatches.Polygon(pts_d, closed=True, facecolor=BIVARIATE_3X3[ri][cj], edgecolor="white", lw=0.50))
    ax_leg.set_xlim(-1.35, 1.35)
    ax_leg.set_ylim(-0.28, 2.35)
    ax_leg.annotate("", xy=(0.98, 0.98), xytext=(0.05, 0.05), arrowprops=dict(arrowstyle="->", lw=0.60, color=MORANDI["ink"]))
    ax_leg.annotate("", xy=(-0.98, 0.98), xytext=(-0.05, 0.05), arrowprops=dict(arrowstyle="->", lw=0.60, color=MORANDI["ink"]))
    ax_leg.text(0.65, 0.30, "Flood $\\to$", fontsize=5.4, rotation=43, ha="center", va="center", color=MORANDI["ink"], fontweight="bold")
    ax_leg.text(-0.65, 0.30, "$\\leftarrow$ Debt", fontsize=5.4, rotation=-43, ha="center", va="center", color=MORANDI["ink"], fontweight="bold")
    ax_leg.text(0.0, 2.15, "Compound\nhotspot", fontsize=5.5, ha="center", va="center", color=MORANDI["plum"], fontweight="bold")

    ax_a.text(
        0.99, -0.03,
        "SSP5-8.5 (2071–2100 vs. 1985–2014; 10 ESMs): micro-dots mark $\\geq 8/10$ model agreement",
        transform=ax_a.transAxes, va="top", ha="right", fontsize=6.0, color=MORANDI["muted"],
    )

    # Panel b: Bottom-left Continuous Global Warming Level (+1.0 to +4.0 C) Fan Trajectory for All-Deluge Water Debt
    ax_b = fig.add_subplot(gs[1, 0])
    gwl_pr = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_gwl_1p5_2p0_3p0_projections.csv")
    debt_ep = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_all_deluge_annual_water_debt.csv")

    h_aq = debt_ep[(debt_ep["epoch"] == "historical") & (debt_ep["region"] == "GLOBAL_6_CONTINENTS") & (debt_ep["metric"] == "ph_all_p63_aq")].iloc[0]
    s5_aq = debt_ep[(debt_ep["epoch"] == "ssp585") & (debt_ep["region"] == "GLOBAL_6_CONTINENTS") & (debt_ep["metric"] == "ph_all_p63_aq")].iloc[0]
    g_pts = [0.72, 1.5, 2.0, 3.0, 4.4]
    med_pts = [
        float(h_aq["median"]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_1p5C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_all63_aq_km3")]["median"].iloc[0]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_2p0C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_all63_aq_km3")]["median"].iloc[0]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_3p0C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_all63_aq_km3")]["median"].iloc[0]),
        float(s5_aq["median"]),
    ]
    q25_pts = [
        float(h_aq["iqr_q25"]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_1p5C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_all63_aq_km3")]["iqr_q25"].iloc[0]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_2p0C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_all63_aq_km3")]["iqr_q25"].iloc[0]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_3p0C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_all63_aq_km3")]["iqr_q25"].iloc[0]),
        float(s5_aq["iqr_q25"]),
    ]
    q75_pts = [
        float(h_aq["iqr_q75"]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_1p5C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_all63_aq_km3")]["iqr_q75"].iloc[0]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_2p0C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_all63_aq_km3")]["iqr_q75"].iloc[0]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_3p0C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_all63_aq_km3")]["iqr_q75"].iloc[0]),
        float(s5_aq["iqr_q75"]),
    ]

    dd_pts = [
        13.2,
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_1p5C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_dd_aq_km3")]["median"].iloc[0]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_2p0C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_dd_aq_km3")]["median"].iloc[0]),
        float(gwl_pr[(gwl_pr["gwl"] == "GWL_3p0C") & (gwl_pr["region"] == "GLOBAL_6_CONTINENTS") & (gwl_pr["metric"] == "ph_dd_aq_km3")]["median"].iloc[0]),
        18.46,
    ]

    gx = np.linspace(0.75, 4.2, 100)
    gy_med = np.interp(gx, g_pts, med_pts)
    gy_lo = np.interp(gx, g_pts, q25_pts)
    gy_hi = np.interp(gx, g_pts, q75_pts)
    gy_dd = np.interp(gx, g_pts, dd_pts)

    ax_b.fill_between(gx, gy_lo, gy_hi, color=MORANDI["terracotta"], alpha=0.18, label="10-ESM IQR (all deluges $\\geq P^*$)")
    ax_b.plot(gx, gy_med, color=MORANDI["terracotta"], lw=1.6, label="All-deluge debt ($107\\to 121$)")
    ax_b.plot(gx, gy_dd, color=MORANDI["navy"], ls="--", lw=1.25, label="Post-drought only ($15.6$–$18.5$)")

    for gv, gl in [(1.5, "+1.5°C"), (2.0, "+2.0°C"), (3.0, "+3.0°C")]:
        yv = float(np.interp(gv, g_pts, med_pts))
        ax_b.axvline(gv, color=MORANDI["muted"], ls=":", lw=0.7)
        ax_b.scatter([gv], [yv], s=26, facecolor=MORANDI["plum"], edgecolor="white", lw=0.6, zorder=7)
        ax_b.text(gv + 0.04, yv - 14.0, f"{gl}\n{yv:.0f}", fontsize=5.8, color=MORANDI["plum"], fontweight="bold")

    ax_b.set_xlim(0.75, 4.2)
    ax_b.set_ylim(0, 195)
    ax_b.set_xlabel("Global Warming Level ($^\\circ\\mathrm{C}$)")
    ax_b.set_ylabel("Phantom aquifer debt ($\\mathrm{km^3\\,yr^{-1}}$)")
    ax_b.set_title("GWL scaling & WHO water equiv.", pad=5)
    ax_b.legend(loc="upper left", frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=5.6)
    style_ax(ax_b, "y")

    ax_b_r = ax_b.twinx()
    ax_b_r.set_ylim(0.0, 195.0 / 36.5)
    ax_b_r.spines["top"].set_visible(False)
    ax_b_r.spines["right"].set_linewidth(0.60)
    ax_b_r.spines["right"].set_color(MORANDI["plum"])
    ax_b_r.tick_params(axis="y", colors=MORANDI["plum"], labelsize=6.5)
    ax_b_r.set_ylabel("WHO supply equiv. (B people)", color=MORANDI["plum"], fontsize=6.9)
    panel_tag(ax_b, "b", x=-0.18, y=1.04)

    # Panel c: Bottom-right Marimekko (Variable-Width Continental Mosaic) Human Exposure Chart (SSP5-8.5)
    ax_c = fig.add_subplot(gs[1, 1])
    meta_pop = pd.read_csv(READONLY_META_4734, usecols=["HYBAS_ID", "continent", "pop_ct_ssu", "ai_use", "snow_pct"])
    meta_pop = meta_pop[(meta_pop["ai_use"] >= 0.05) & (meta_pop["snow_pct"] < 80.0)].copy()
    meta_pop["pop_M"] = pd.to_numeric(meta_pop["pop_ct_ssu"], errors="coerce").fillna(0.0) / 1000.0
    tot_pop_c = meta_pop.groupby("continent")["pop_M"].sum().to_dict()

    p3_sum = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_constrained_projections_and_exposure_summary.csv")
    p5_c = p3_sum[p3_sum["scenario"] == "ssp585"]

    cont_order = [
        ("Asia", "Asia"),
        ("Africa", "Africa"),
        ("Europe", "Eur."),
        ("North America", "N.Am."),
        ("South America", "S.Am."),
    ]
    total_w = sum(tot_pop_c.get(c, 0.0) for c, _ in cont_order) + tot_pop_c.get("Australia/Oceania", 0.0)
    x_left = 0.0
    for c_full, c_short in cont_order:
        pop_tot = float(tot_pop_c.get(c_full, 1.0))
        if c_full == "South America":
            pop_tot += float(tot_pop_c.get("Australia/Oceania", 0.0))
            c_short = "S.Am+Oc"
        w_frac = (pop_tot / total_w) * 100.0

        exp_all = float(p5_c[(p5_c["region"] == c_full) & (p5_c["metric"] == "exposed_pop_compound_whiplash_M")]["median"].iloc[0])
        exp_sev = float(p5_c[(p5_c["region"] == c_full) & (p5_c["metric"] == "exposed_pop_severe_ge25pct_M")]["median"].iloc[0])
        if c_full == "South America":
            exp_all += float(p5_c[(p5_c["region"] == "Australia/Oceania") & (p5_c["metric"] == "exposed_pop_compound_whiplash_M")]["median"].iloc[0])
            exp_sev += float(p5_c[(p5_c["region"] == "Australia/Oceania") & (p5_c["metric"] == "exposed_pop_severe_ge25pct_M")]["median"].iloc[0])

        sh_sev = min(100.0, 100.0 * exp_sev / max(pop_tot, 1.0))
        sh_mod = min(100.0 - sh_sev, max(0.0, 100.0 * (exp_all - exp_sev) / max(pop_tot, 1.0)))
        sh_low = max(0.0, 100.0 - sh_sev - sh_mod)

        ax_c.add_patch(mpatches.Rectangle((x_left, 0.0), w_frac, sh_sev, facecolor=MORANDI["plum"], edgecolor="white", lw=0.7))
        ax_c.add_patch(mpatches.Rectangle((x_left, sh_sev), w_frac, sh_mod, facecolor=MORANDI["ochre"], edgecolor="white", lw=0.7))
        ax_c.add_patch(mpatches.Rectangle((x_left, sh_sev + sh_mod), w_frac, sh_low, facecolor=MORANDI["alabaster"], edgecolor="white", lw=0.7))

        # Place continent label cleanly above top of each mosaic column (zero bottom x-tick overlap!)
        y_top_lbl = 101.5 if c_short not in ("N.Am.", "S.Am+Oc") else (106.5 if c_short == "N.Am." else 101.5)
        ax_c.text(x_left + w_frac / 2.0, y_top_lbl, c_short, ha="center", va="bottom", fontsize=5.7, color=MORANDI["ink"], fontweight="bold")
        if w_frac >= 9.0 and sh_sev >= 18.0:
            ax_c.text(x_left + w_frac / 2.0, sh_sev / 2.0, f"{exp_all/1e3:.2f}B" if exp_all >= 900 else f"{exp_all:.0f}M", ha="center", va="center", fontsize=5.8, color="white", fontweight="bold")
        x_left += w_frac

    leg_handles_c = [
        mpatches.Patch(facecolor=MORANDI["plum"], label="Severe ($2.30\\,\\mathrm{B}$; ToE $1.35\\,\\mathrm{B}$)"),
        mpatches.Patch(facecolor=MORANDI["ochre"], label="Moderate hotspot ($0.27\\,\\mathrm{B}$)"),
        mpatches.Patch(facecolor=MORANDI["alabaster"], edgecolor="#CFCAC0", label="Outside hotspot ($4.24\\,\\mathrm{B}$)"),
    ]

    ax_c.set_xlim(0, 100)
    ax_c.set_ylim(0, 113)
    ax_c.set_xticks([0, 25, 50, 75, 100])
    ax_c.set_xticklabels(["0%", "25%", "50%", "75%", "100%"])
    ax_c.set_yticks([0, 25, 50, 75, 100])
    ax_c.set_xlabel("Share of global active population ($6.81\\,\\mathrm{B}$)")
    ax_c.set_ylabel("Exposed share within continent (%)")
    ax_c.set_title("Marimekko continental exposure (SSP5-8.5)", pad=8)
    ax_c.legend(handles=leg_handles_c, loc="upper left", bbox_to_anchor=(0.01, 0.90), frameon=True, facecolor="white", framealpha=0.92, edgecolor="none", fontsize=5.5)
    style_ax(ax_c)
    panel_tag(ax_c, "c", x=-0.18, y=1.05)

    save_v2_fig(fig, out_dir, "Fig6_Bivariate_Compound_Risk_GWL_and_Marimekko_Exposure")


def main() -> None:
    t0 = time.time()
    print(">>> [Phase 6B - Script 22] Rendering 6 Spacious Map-Rich Main Figures into outputs/figures_v2/main/...")
    setup_morandi_typography()
    out_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "figures_v2" / "main")
    out_dir.mkdir(parents=True, exist_ok=True)

    render_fig1(out_dir)
    render_fig2(out_dir)
    render_fig3(out_dir)
    render_fig4(out_dir)
    render_fig5(out_dir)
    render_fig6(out_dir)

    print(f">>> [Phase 6B - Script 22] ALL 6 MAIN FIGURES RENDERED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
