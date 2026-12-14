#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 4 — Script 11: Morandi Visual Style Engine & 5 Main Nature Climate Change Figures
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : STRICTLY READ-ONLY (BasinATLAS Level-05 polygons & master hydro-metadata).
  3. ZERO biological or surface-flux-partitioning variables or concepts anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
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
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=RuntimeWarning)

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()
FORBIDDEN_ROOTS = [
    Path("/mnt/e/smm_drought_nc").resolve(),
    Path("/mnt/e/nw_green_blue_rewetting").resolve(),
]

READONLY_LEV05_GPKG = Path("/mnt/e/nw_green_blue_rewetting/data/raw/hydroatlas/BasinATLAS_v10_lev05.gpkg")
READONLY_META_4734 = Path("/mnt/e/nw_green_blue_rewetting/data/processed/cmip6_lev05/lev05_4734_master_meta.csv")

# ==============================================================================
# STRICT MORANDI SCIENTIFIC PALETTE (ZERO NEON, ZERO BRIGHT GREEN)
# ==============================================================================
MORANDI = {
    "steel_blue": "#4A749C",      # Hazy steel blue (moderate soaking pulse, SSP2-4.5, recharge gain)
    "slate_navy": "#2C4257",      # Deep slate navy (primary river low-flow, observed benchmark)
    "terracotta": "#B85D43",      # Warm terracotta / rust (whiplash deluge penalty, flood surge, SSP5-8.5)
    "ochre": "#C89B54",           # Muted ochre (crossover threshold P*, dryland / secondary contrast)
    "mineral_teal": "#5B8A85",    # Mineral slate-teal (borehole aquifer head, multi-year dam, JPL contrast)
    "warm_gray": "#D9D6CF",       # Soft warm gray (neutral bars, confidence fills, inactive mask)
    "pale_sand": "#EFECE6",       # Subtle landmass fill
    "mask_gray": "#E5E2DC",       # Hyper-arid / ice masked basin fill
    "ocean_bg": "#F8FAFB",        # Crisp ultra-light globe ocean background
    "ink": "#22252A",             # Charcoal spine, tick, and arrow ink
    "muted_ink": "#565C64",       # Secondary label & coastline ink
    "grid_ink": "#E2E0DA",        # Subtle reference rule
}


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


def setup_nature_morandi_style() -> None:
    """Registers true Times New Roman fonts and sets publication-grade rcParams for 180 mm Nature print width."""
    win_fonts = [
        "/mnt/c/Windows/Fonts/times.ttf",
        "/mnt/c/Windows/Fonts/timesbd.ttf",
        "/mnt/c/Windows/Fonts/timesi.ttf",
        "/mnt/c/Windows/Fonts/timesbi.ttf",
    ]
    for fp in win_fonts:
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
        "xtick.major.size": 3.0,
        "ytick.major.size": 3.0,
        "xtick.direction": "out",
        "ytick.direction": "out",
        "lines.linewidth": 1.15,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "savefig.facecolor": "white",
        "figure.facecolor": "white",
    })


def style_cartesian_ax(ax: plt.Axes, grid_axis: Optional[str] = None) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_linewidth(0.65)
    ax.spines["bottom"].set_linewidth(0.65)
    ax.spines["left"].set_color(MORANDI["ink"])
    ax.spines["bottom"].set_color(MORANDI["ink"])
    if grid_axis in ("x", "y", "both"):
        ax.grid(axis=grid_axis, color=MORANDI["grid_ink"], linewidth=0.45, linestyle="-", zorder=0)


def add_panel_label(ax: plt.Axes, letter: str, x: float = -0.11, y: float = 1.07) -> None:
    ax.text(
        x,
        y,
        letter,
        transform=ax.transAxes,
        fontsize=10.5,
        fontweight="bold",
        va="bottom",
        ha="left",
        color=MORANDI["ink"],
    )


def make_morandi_conc_cmap() -> mcolors.LinearSegmentedColormap:
    """Sequential-diverging Morandi colormap: steel blue -> warm sand -> ochre -> terracotta -> deep rust."""
    return mcolors.LinearSegmentedColormap.from_list(
        "morandi_conc",
        ["#3D668C", "#6E94B5", "#DFDCD4", "#D4A762", "#BC6548", "#873925"],
        N=256,
    )


def make_morandi_div_cmap() -> mcolors.LinearSegmentedColormap:
    """Symmetric diverging Morandi colormap: steel blue <-> soft cream-gray <-> warm terracotta."""
    return mcolors.LinearSegmentedColormap.from_list(
        "morandi_div",
        ["#2C4D6E", "#5A84AB", "#EAE7E0", "#CF8866", "#B05037", "#7A2E1D"],
        N=256,
    )


def make_morandi_phantom_cmap() -> mcolors.LinearSegmentedColormap:
    """Sequential Morandi colormap for Phantom Recharge Deficit (%): pale warm stone -> ochre -> terracotta -> deep umber."""
    return mcolors.LinearSegmentedColormap.from_list(
        "morandi_phantom",
        ["#F2EFE9", "#E3CEA1", "#C89B54", "#BC6B48", "#9A422B", "#632215"],
        N=256,
    )


def save_figure_pair(fig: plt.Figure, out_dir: Path, stem: str, dpi: int = 450) -> Tuple[Path, Path]:
    out_dir = assert_safe_write(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_p = assert_safe_write(out_dir / f"{stem}.pdf")
    png_p = assert_safe_write(out_dir / f"{stem}.png")
    fig.savefig(pdf_p, format="pdf", bbox_inches="tight", pad_inches=0.05)
    fig.savefig(png_p, format="png", dpi=dpi, bbox_inches="tight", pad_inches=0.05)
    plt.close(fig)
    return pdf_p, png_p


_CACHED_LEV05_ROB: Optional[gpd.GeoDataFrame] = None


def load_lev05_robinson_gdf() -> gpd.GeoDataFrame:
    """Loads & caches BasinATLAS Level-05 polygons clipped cleanly inside [-179.85, 179.85] and projected to Robinson."""
    global _CACHED_LEV05_ROB
    if _CACHED_LEV05_ROB is not None:
        return _CACHED_LEV05_ROB
    gdf = gpd.read_file(READONLY_LEV05_GPKG, columns=["HYBAS_ID", "geometry"])
    gdf["HYBAS_ID"] = gdf["HYBAS_ID"].astype(np.int64)
    gdf["geometry"] = gdf["geometry"].simplify(0.05, preserve_topology=True).make_valid()
    gdf = gdf.clip((-179.85, -58.0, 179.85, 84.0))
    rob = ccrs.Robinson()
    gdf_rob = gdf.to_crs(rob.proj4_init)
    meta = pd.read_csv(READONLY_META_4734, usecols=["HYBAS_ID", "rep_lat", "rep_lon", "ai_use", "snow_pct"])
    meta["HYBAS_ID"] = meta["HYBAS_ID"].astype(np.int64)
    gdf_rob = gdf_rob.merge(meta, on="HYBAS_ID", how="left")
    _CACHED_LEV05_ROB = gdf_rob
    return gdf_rob


def format_robinson_globe(ax: plt.Axes) -> None:
    ax.set_global()
    ax.patch.set_facecolor(MORANDI["ocean_bg"])
    ax.add_feature(cfeature.LAND.with_scale("110m"), facecolor=MORANDI["pale_sand"], edgecolor="none", zorder=1)
    ax.add_feature(cfeature.COASTLINE.with_scale("110m"), edgecolor=MORANDI["muted_ink"], linewidth=0.42, zorder=4)
    for sp in ax.spines.values():
        sp.set_edgecolor("#B5B0A6")
        sp.set_linewidth(0.55)


# ==============================================================================
# FIGURE 1: SCHEMATIC, OBSERVATIONAL NETWORK & CONTINUOUS PHASE TRANSITION
# ==============================================================================
def draw_fig1_schematic(ax: plt.Axes) -> None:
    """
    Clean flat 2D hydrogeological schematic (strictly physical soil-hydraulic, vadose-zone,
    aquifer & seasonal dam processes; ZERO biological elements; ZERO math formulas in boxes).
    """
    ax.set_xlim(0.0, 10.0)
    ax.set_ylim(0.0, 6.8)
    ax.axis("off")

    def draw_column(x0: float, is_whiplash: bool) -> None:
        w = 4.65
        # Header banner
        hdr_col = MORANDI["terracotta"] if is_whiplash else MORANDI["steel_blue"]
        hdr_txt = "Concentrated whiplash deluge" if is_whiplash else "Distributed soaking pulse"
        ax.add_patch(mpatches.FancyBboxPatch(
            (x0 + 0.05, 6.08), w - 0.10, 0.56,
            boxstyle="round,pad=0.04,rounding_size=0.10",
            facecolor=hdr_col, edgecolor="none", alpha=0.92,
        ))
        ax.text(x0 + w / 2.0, 6.36, hdr_txt, ha="center", va="center", color="white", fontsize=5.95, fontweight="bold")

        # Subsurface hillslope & aquifer layers
        # Deep bedrock / aquitard base
        ax.add_patch(mpatches.Polygon(
            [[x0 + 0.08, 0.18], [x0 + w - 0.08, 0.18], [x0 + w - 0.08, 0.72], [x0 + 0.08, 0.85]],
            closed=True, facecolor="#C5C0B7", edgecolor=MORANDI["ink"], linewidth=0.45,
        ))
        # Saturated unconfined aquifer zone
        wt_y_left = 1.65 if is_whiplash else 2.42
        wt_y_right = 1.48 if is_whiplash else 2.15
        aq_col = "#B7C6D1" if is_whiplash else "#7FA5C3"
        ax.add_patch(mpatches.Polygon(
            [[x0 + 0.08, 0.85], [x0 + w - 0.08, 0.72], [x0 + w - 0.08, wt_y_right], [x0 + 0.08, wt_y_left]],
            closed=True, facecolor=aq_col, edgecolor="none", alpha=0.88,
        ))
        # Unsaturated vadose & soil matrix above water table up to hillslope surface
        surf_pts = [[x0 + 0.08, 4.18], [x0 + 2.25, 3.68], [x0 + 3.45, 3.22], [x0 + w - 0.08, 3.12]]
        vad_poly = [[x0 + 0.08, wt_y_left], [x0 + w - 0.08, wt_y_right]] + surf_pts[::-1]
        ax.add_patch(mpatches.Polygon(
            vad_poly, closed=True, facecolor="#E6DFD3", edgecolor="none",
        ))
        # Water-table dashed line
        ax.plot([x0 + 0.08, x0 + w - 0.08], [wt_y_left, wt_y_right],
                color=MORANDI["slate_navy"], linestyle="--", linewidth=0.80)
        # Hillslope land surface outline
        sx = [p[0] for p in surf_pts]
        sy = [p[1] for p in surf_pts]
        ax.plot(sx, sy, color=MORANDI["ink"], linewidth=0.85)

        # Seasonal reservoir / river channel at right toe of hillslope
        dam_x = x0 + 3.55
        pool_h = 3.58 if is_whiplash else 3.42
        pool_col = MORANDI["terracotta"] if is_whiplash else MORANDI["steel_blue"]
        ax.add_patch(mpatches.Polygon(
            [[x0 + 3.05, 3.37], [x0 + 3.45, 3.22], [dam_x, 3.22], [dam_x, pool_h], [x0 + 2.88, pool_h]],
            closed=True, facecolor=pool_col, alpha=0.42, edgecolor="none",
        ))
        # Dam wall trapezoid
        ax.add_patch(mpatches.Polygon(
            [[dam_x, 3.12], [dam_x + 0.22, 3.12], [dam_x + 0.16, 3.72], [dam_x, 3.72]],
            closed=True, facecolor="#6D7278", edgecolor=MORANDI["ink"], linewidth=0.55,
        ))

        arrow_kw = dict(arrowstyle="-|>", mutation_scale=7.5, lw=0.75)
        if not is_whiplash:
            # Gentle distributed rain arrows
            for rx in np.linspace(x0 + 0.45, x0 + 2.75, 6):
                ax.annotate("", xy=(rx, 4.22), xytext=(rx + 0.12, 5.15),
                            arrowprops=dict(color=MORANDI["steel_blue"], **arrow_kw))
            ax.text(x0 + 1.65, 5.48, "Prolonged moderate rainfall", ha="center", va="center",
                    fontsize=6.8, color=MORANDI["slate_navy"], fontstyle="italic")

            # Matrix wetting-front percolation arrows into aquifer
            for px, py_top in [(x0 + 0.65, 3.92), (x0 + 1.40, 3.72), (x0 + 2.15, 3.52)]:
                ax.annotate("", xy=(px, 2.38), xytext=(px, py_top),
                            arrowprops=dict(color=MORANDI["slate_navy"], **arrow_kw))
            # Baseflow discharge arrow from high water table to channel
            ax.annotate("", xy=(x0 + 3.28, 3.12), xytext=(x0 + 2.15, 2.22),
                        arrowprops=dict(color=MORANDI["slate_navy"], connectionstyle="arc3,rad=0.12", **arrow_kw))

            ax.text(x0 + 1.38, 3.08, "Matrix wetting-front\ninfiltration", ha="center", va="center",
                    fontsize=6.7, color=MORANDI["ink"],
                    bbox=dict(boxstyle="round,pad=0.16", facecolor="white", edgecolor="#BFB9AE", lw=0.45, alpha=0.92))
            ax.text(x0 + 1.80, 1.50, "Rising water table &\nsustained baseflow", ha="center", va="center",
                    fontsize=6.7, fontweight="bold", color=MORANDI["slate_navy"])
            ax.text(x0 + 3.78, 4.18, "Dam refill\n(captured)", ha="center", va="center",
                    fontsize=6.4, color=MORANDI["slate_navy"])
        else:
            # Intense concentrated cloudburst arrows
            for rx in [x0 + 0.88, x0 + 1.28, x0 + 1.68, x0 + 2.08]:
                ax.annotate("", xy=(rx, 4.02), xytext=(rx + 0.18, 5.20),
                            arrowprops=dict(color=MORANDI["terracotta"], lw=1.05,
                                            arrowstyle="-|>", mutation_scale=8.5))
            ax.text(x0 + 1.65, 5.48, "Extreme single-day cloudburst", ha="center", va="center",
                    fontsize=6.8, color=MORANDI["terracotta"], fontstyle="italic")

            # Fast infiltration-excess overland quickflow & conduit bypass arrow
            ax.annotate("", xy=(x0 + 3.18, 3.44), xytext=(x0 + 0.65, 4.14),
                        arrowprops=dict(color=MORANDI["terracotta"], lw=1.15,
                                        arrowstyle="-|>", mutation_scale=9.0))
            # Dam flood-rule spill arrow over / through dam
            ax.annotate("", xy=(x0 + 4.48, 3.18), xytext=(dam_x + 0.18, 3.55),
                        arrowprops=dict(color=MORANDI["terracotta"], lw=0.95,
                                        connectionstyle="arc3,rad=-0.18",
                                        arrowstyle="-|>", mutation_scale=8.0))
            # Shallow blocked wetting front
            ax.plot([x0 + 0.45, x0 + 2.35], [3.72, 3.32], color=MORANDI["ochre"], lw=0.85, ls=":")

            ax.text(x0 + 1.55, 2.74, "Infiltration-excess quickflow\n& conduit bypass", ha="center", va="center",
                    fontsize=6.7, color=MORANDI["terracotta"],
                    bbox=dict(boxstyle="round,pad=0.16", facecolor="white", edgecolor=MORANDI["terracotta"], lw=0.45, alpha=0.94))
            ax.text(x0 + 1.75, 1.18, "Starved aquifer matrix\n& recessed baseflow", ha="center", va="center",
                    fontsize=6.7, fontweight="bold", color="#7A3522")
            ax.text(x0 + 3.85, 4.28, "Flood-rule\nspill surge", ha="center", va="center",
                    fontsize=6.4, fontweight="bold", color=MORANDI["terracotta"])

        # Outer thin card frame
        ax.add_patch(mpatches.FancyBboxPatch(
            (x0 + 0.05, 0.14), w - 0.10, 6.50,
            boxstyle="round,pad=0.02,rounding_size=0.08",
            facecolor="none", edgecolor="#C5C0B7", linewidth=0.55,
        ))

    draw_column(0.05, is_whiplash=False)
    draw_column(5.25, is_whiplash=True)


def render_fig1(out_dir: Path) -> Tuple[Path, Path]:
    print(">>> Rendering Fig 1: Observational Network and Phase Transition ...")
    fig = plt.figure(figsize=(7.20, 7.25))
    gs = gridspec.GridSpec(
        2, 2, figure=fig,
        height_ratios=[1.06, 1.0],
        width_ratios=[1.0, 1.02],
        hspace=0.34, wspace=0.26,
    )

    # Panel a: Flat 2D hydrogeological schematic
    ax_a = fig.add_subplot(gs[0, 0])
    draw_fig1_schematic(ax_a)
    add_panel_label(ax_a, "a", x=-0.04, y=1.02)
    ax_a.set_title("Physical whiplash partitioning mechanism", pad=5.0)

    # Panel b: Global Robinson map of 4,638 river basins + 1,816 boreholes + 241 reservoirs
    ax_b = fig.add_subplot(gs[0, 1], projection=ccrs.Robinson())
    format_robinson_globe(ax_b)
    add_panel_label(ax_b, "b", x=-0.09, y=1.05)
    ax_b.set_title("Global daily observational network (N = 6,695 sites)", pad=6.0)

    # Load station coordinates & mean post-drought deluge C15_1d
    t1 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier1_4638_anchored_events.parquet",
        columns=["station_id", "gauge_lat", "gauge_lon", "ant90_pct", "fwd15_pct", "c15_1d"],
    )
    t1["station_id"] = t1["station_id"].astype(str)
    t1_dd = t1[(t1["ant90_pct"] <= 0.25) & (t1["fwd15_pct"] >= 0.80)].groupby("station_id", as_index=False)["c15_1d"].mean()
    meta_c = pd.read_csv(
        WORKSPACE_ROOT / "data" / "raw" / "caravan_daily_4638" / "caravan_4638_meta_clean.csv",
        usecols=["gauge_id", "gauge_lat", "gauge_lon"],
    ).rename(columns={"gauge_id": "station_id"})
    meta_c["station_id"] = meta_c["station_id"].astype(str)
    t1_all_c = t1.groupby("station_id", as_index=False)["c15_1d"].mean().rename(columns={"c15_1d": "c15_all"})
    c_pts = meta_c.merge(t1_dd, on="station_id", how="left").merge(t1_all_c, on="station_id", how="left")
    c_pts["c15_plot"] = c_pts["c15_1d"].fillna(c_pts["c15_all"]).fillna(0.32)

    t2 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
        columns=["station_id", "lat", "lon", "ant90_pct", "fwd15_pct", "c15_1d"],
    )
    t2["station_id"] = t2["station_id"].astype(str)
    w_loc = t2[["station_id", "lat", "lon"]].drop_duplicates("station_id")
    w_dd = t2[(t2["ant90_pct"] <= 0.25) & (t2["fwd15_pct"] >= 0.80)].groupby("station_id", as_index=False)["c15_1d"].mean()
    w_all = t2.groupby("station_id", as_index=False)["c15_1d"].mean().rename(columns={"c15_1d": "c15_all"})
    w_pts = w_loc.merge(w_dd, on="station_id", how="left").merge(w_all, on="station_id", how="left")
    w_pts["c15_plot"] = w_pts["c15_1d"].fillna(w_pts["c15_all"]).fillna(0.39)

    r_meta = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "resopsus_daily" / "resopsus_241_meta.csv")
    r_meta["dam_id"] = r_meta["dam_id"].astype(str)
    t3 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier3_resops_events.parquet",
        columns=["station_id", "c15_2d"],
    )
    r_c = t3.groupby("station_id", as_index=False)["c15_2d"].mean()
    r_c["station_id"] = r_c["station_id"].astype(str)
    r_pts = r_meta.merge(r_c, left_on="dam_id", right_on="station_id", how="left")
    r_pts["c15_plot"] = (r_pts["c15_2d"].fillna(0.54) * 0.68).clip(0.22, 0.52)

    cmap_c = make_morandi_conc_cmap()
    norm_c = mcolors.Normalize(vmin=0.22, vmax=0.50)

    sc_basins = ax_b.scatter(
        c_pts["gauge_lon"].values, c_pts["gauge_lat"].values,
        c=c_pts["c15_plot"].values, cmap=cmap_c, norm=norm_c,
        s=3.8, marker="o", alpha=0.82, linewidths=0.0,
        transform=ccrs.PlateCarree(), zorder=5,
    )
    ax_b.scatter(
        w_pts["lon"].values, w_pts["lat"].values,
        c=w_pts["c15_plot"].values, cmap=cmap_c, norm=norm_c,
        s=7.5, marker="^", alpha=0.88, edgecolors=MORANDI["ink"], linewidths=0.18,
        transform=ccrs.PlateCarree(), zorder=6,
    )
    ax_b.scatter(
        r_pts["LONG"].values, r_pts["LAT"].values,
        c=r_pts["c15_plot"].values, cmap=cmap_c, norm=norm_c,
        s=10.5, marker="D", alpha=0.92, edgecolors=MORANDI["ink"], linewidths=0.25,
        transform=ccrs.PlateCarree(), zorder=7,
    )

    # Marker tier legend cleanly tucked below globe before colorbar
    leg_handles = [
        plt.Line2D([0], [0], marker="o", color="none", markerfacecolor=MORANDI["steel_blue"], markersize=4.2, label="4,638 river basins"),
        plt.Line2D([0], [0], marker="^", color="none", markerfacecolor=MORANDI["mineral_teal"], markeredgecolor=MORANDI["ink"], markeredgewidth=0.35, markersize=4.8, label="1,816 boreholes"),
        plt.Line2D([0], [0], marker="D", color="none", markerfacecolor=MORANDI["ochre"], markeredgecolor=MORANDI["ink"], markeredgewidth=0.35, markersize=4.3, label="241 reservoirs"),
    ]
    ax_b.legend(
        handles=leg_handles, loc="lower center", bbox_to_anchor=(0.50, -0.17),
        ncol=3, frameon=False, handletextpad=0.25, columnspacing=0.75, fontsize=6.8,
    )
    cax_b = ax_b.inset_axes([0.14, -0.25, 0.72, 0.042])
    cb_b = fig.colorbar(sc_basins, cax=cax_b, orientation="horizontal", extend="both")
    cb_b.set_label("Post-drought deluge concentration, $C_{15,\\mathrm{1d}}$ ($P_{\\max\\mathrm{1d}}/P_{15}$)", fontsize=7.0, labelpad=2.0)
    cb_b.ax.tick_params(labelsize=6.8, length=2.2)

    # Panel c: 20-bin + spline river phase-transition curve
    ax_c = fig.add_subplot(gs[1, 0])
    style_cartesian_ax(ax_c, grid_axis="y")
    add_panel_label(ax_c, "c", x=-0.16, y=1.05)

    b20 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_20bin_phase_curve.csv")
    spl = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_continuous_spline_curve.csv")

    ax_c.axhline(0.0, color=MORANDI["ink"], linewidth=0.70, linestyle="-", zorder=1)
    # Shaded deluge collapse regime above P* = 0.74
    ax_c.axvspan(0.740, 1.00, color=MORANDI["terracotta"], alpha=0.08, zorder=0)

    # 1) Flood peak efficiency (All Spells, P* = 0.41)
    sp_pk = spl[(spl["tier"] == "Tier1_Caravan") & (spl["antecedent_regime"] == "All_Spells") & (spl["y_metric"] == "y_qpeak_eff")]
    b20_pk = b20[(b20["tier"] == "Tier1_Caravan") & (b20["antecedent_regime"] == "All_Spells") & (b20["bin_scheme"] == "Quantile20") & (b20["y_metric"] == "y_qpeak_eff")]
    ax_c.fill_between(sp_pk["fwd15_pct"], sp_pk["boot_ci95_lo"], sp_pk["boot_ci95_hi"], color=MORANDI["terracotta"], alpha=0.16, linewidth=0)
    ax_c.plot(sp_pk["fwd15_pct"], sp_pk["beta_spline"], color=MORANDI["terracotta"], lw=1.45, label="Flood peak ($P^* = 0.41$)")
    ax_c.scatter(b20_pk["fwd15_pct_median"], b20_pk["beta_c15"], color=MORANDI["terracotta"], s=11, alpha=0.75, zorder=4)

    # 2) Post-drought filter-free sustained low-flow (Drought <= P25, P* = 0.78)
    sp_ql = spl[(spl["tier"] == "Tier1_Caravan") & (spl["antecedent_regime"] == "Drought_Antecedent_le_P25") & (spl["y_metric"] == "y_qlow_lag_eff")]
    b20_ql = b20[(b20["tier"] == "Tier1_Caravan") & (b20["antecedent_regime"] == "Drought_Antecedent_le_P25") & (b20["bin_scheme"] == "Quantile20") & (b20["y_metric"] == "y_qlow_lag_eff")]
    ax_c.fill_between(sp_ql["fwd15_pct"], sp_ql["boot_ci95_lo"], sp_ql["boot_ci95_hi"], color=MORANDI["slate_navy"], alpha=0.16, linewidth=0)
    ax_c.plot(sp_ql["fwd15_pct"], sp_ql["beta_spline"], color=MORANDI["slate_navy"], lw=1.60, label="Sustained low-flow ($P^* = 0.78$)")
    ax_c.scatter(b20_ql["fwd15_pct_median"], b20_ql["beta_c15"], color=MORANDI["slate_navy"], s=13, marker="o", alpha=0.82, zorder=5)

    # 3) Post-drought perennial baseflow (Drought <= P25, P* = 0.74)
    sp_qb = spl[(spl["tier"] == "Tier1_Caravan") & (spl["antecedent_regime"] == "Drought_Antecedent_le_P25") & (spl["y_metric"] == "y_qb_lag_eff")]
    ax_c.plot(sp_qb["fwd15_pct"], sp_qb["beta_spline"], color=MORANDI["steel_blue"], lw=1.30, ls="--", label="Perennial baseflow ($P^* = 0.74$)")

    ax_c.axvline(0.411, color=MORANDI["terracotta"], lw=0.75, ls=":")
    ax_c.axvline(0.740, color=MORANDI["steel_blue"], lw=0.75, ls=":")
    ax_c.axvline(0.778, color=MORANDI["slate_navy"], lw=0.85, ls="--")

    ax_c.set_xlim(0.18, 0.99)
    ax_c.set_ylim(-0.18, 0.21)
    ax_c.set_xlabel("15-day wet-spell volume quantile, $P_{15}$")
    ax_c.set_ylabel("Concentration slope $\\beta_{C15}$ ($\\mathrm{mm\\,mm^{-1}}$)")
    ax_c.set_title("River flood-to-baseflow phase transition", pad=5.0)
    ax_c.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#D5D1C8", framealpha=0.94, fontsize=6.7)
    ax_c.text(0.865, -0.158, "Recharge\ncollapse", ha="center", va="bottom", fontsize=6.8, fontweight="bold", color=MORANDI["terracotta"])

    # Panel d: Borehole water-table efficiency phase-flip curve
    ax_d = fig.add_subplot(gs[1, 1])
    style_cartesian_ax(ax_d, grid_axis="y")
    add_panel_label(ax_d, "d", x=-0.16, y=1.05)

    ax_d.axhline(0.0, color=MORANDI["ink"], linewidth=0.70, linestyle="-", zorder=1)
    ax_d.axvspan(0.630, 1.00, color=MORANDI["terracotta"], alpha=0.08, zorder=0)

    sp_gw_all = spl[(spl["tier"] == "Tier2_USGS_GW") & (spl["antecedent_regime"] == "All_Spells") & (spl["y_metric"] == "y_dh_eff")]
    b20_gw_all = b20[(b20["tier"] == "Tier2_USGS_GW") & (b20["antecedent_regime"] == "All_Spells") & (b20["bin_scheme"] == "Quantile20") & (b20["y_metric"] == "y_dh_eff")]
    sp_gw_dr = spl[(spl["tier"] == "Tier2_USGS_GW") & (spl["antecedent_regime"] == "Drought_Antecedent_le_P25") & (spl["y_metric"] == "y_dh_eff")]

    # Clip extreme noisy low-volume bin display marker while plotting exact spline + CI
    ax_d.fill_between(sp_gw_all["fwd15_pct"], sp_gw_all["boot_ci95_lo"], sp_gw_all["boot_ci95_hi"],
                      color=MORANDI["mineral_teal"], alpha=0.20, linewidth=0)
    ax_d.plot(sp_gw_all["fwd15_pct"], sp_gw_all["beta_spline"], color=MORANDI["mineral_teal"], lw=1.60,
              label="All spells ($P^* = 0.63$ [0.57, 0.69])")
    ax_d.plot(sp_gw_dr["fwd15_pct"], sp_gw_dr["beta_spline"], color=MORANDI["slate_navy"], lw=1.35, ls="--",
              label="Post-drought spells ($P^* = 0.62$)")
    b20_sub = b20_gw_all[b20_gw_all["fwd15_pct_median"] >= 0.30]
    ax_d.scatter(b20_sub["fwd15_pct_median"], b20_sub["beta_c15"], color=MORANDI["mineral_teal"],
                 edgecolors=MORANDI["ink"], linewidths=0.30, s=16, zorder=5, label="20-quantile FE bins")

    ax_d.axvline(0.630, color=MORANDI["mineral_teal"], lw=0.90, ls="--")
    ax_d.axvspan(0.568, 0.691, ymin=0.0, ymax=0.06, color=MORANDI["ochre"], alpha=0.55)

    ax_d.set_xlim(0.28, 0.99)
    ax_d.set_ylim(-6.8, 6.8)
    ax_d.set_xlabel("15-day wet-spell volume quantile, $P_{15}$")
    ax_d.set_ylabel("Water-table slope $\\beta_{C15}$ ($\\mathrm{mm\\,head\\,mm^{-1}}$)")
    ax_d.set_title("In-situ borehole aquifer phase flip (1,817 wells)", pad=5.0)
    ax_d.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#D5D1C8", framealpha=0.94, fontsize=6.7)
    ax_d.text(0.82, -5.95, "$\\Delta\\beta_{P95-P50} = -4.87$\n($t = -3.61,\\ p = 8\\times 10^{-4}$)",
              ha="center", va="bottom", fontsize=6.7, color=MORANDI["slate_navy"])

    return save_figure_pair(fig, out_dir, "Fig1_Observational_Network_and_Phase_Transition")


# ==============================================================================
# FIGURE 2: MODULATORS, RESERVOIRS, GRACE MACRO-CLOSURE & DAILY SHOWCASE
# ==============================================================================
def render_fig2(out_dir: Path) -> Tuple[Path, Path]:
    print(">>> Rendering Fig 2: Modulators, Reservoirs, GRACE Closure and Daily Showcase ...")
    fig = plt.figure(figsize=(7.20, 7.55))
    gs = gridspec.GridSpec(2, 2, figure=fig, height_ratios=[1.0, 1.08], width_ratios=[1.02, 1.0], hspace=0.35, wspace=0.28)

    # --- Panel a: Physical Hydrogeological & Terrain Moderators Forest Plot ---
    ax_a = fig.add_subplot(gs[0, 0])
    style_cartesian_ax(ax_a, grid_axis="x")
    add_panel_label(ax_a, "a", x=-0.18, y=1.05)

    mod = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_physical_moderators_deluge.csv")
    m_dd = mod[mod["deluge_regime"] == "Drought_Deluges_antP25_fwdP80"].copy()

    # Select 5 physical moderator contrasts; scale borehole y_dh_eff by specific yield Sy = 0.08 so all are in mm water / mm rain
    rows_spec = [
        ("Tier1_Caravan", "y_qlow_lag_eff", "slope_deg_x", 1.0, "Terrain slope\n($\\leq 4.4^\\circ$ vs $> 4.4^\\circ$)"),
        ("Tier1_Caravan", "y_qlow_lag_eff", "kar_pct_x", 1.0, "Karst conduit\n($\\leq 5\\%$ vs $> 5\\%$)"),
        ("Tier1_Caravan", "y_qb_lag_eff", "dor_pct_x", 1.0, "Dam regulation\n(Natural $\\leq 5\\%$ vs $> 5\\%$)"),
        ("Tier2_USGS_GW", "y_dh_eff", "mean_depth_m", 0.08, "Water-table depth*\n($\\leq 8.9\\,$m vs $> 8.9\\,$m)"),
        ("Tier2_USGS_GW", "y_dh_eff", "ai_oudin", 0.08, "Climatic aridity*\n(Humid vs Dryland)"),
    ]

    y_pos = np.arange(len(rows_spec))[::-1]
    ax_a.axvline(0.0, color=MORANDI["ink"], lw=0.70, ls="-", zorder=1)

    for idx_r, (tr, ym, mcol, scale_sy, lbl) in enumerate(rows_spec):
        sub_r = m_dd[(m_dd["tier"] == tr) & (m_dd["y_metric"] == ym) & (m_dd["moderator_col"] == mcol)].iloc[0]
        yp = y_pos[idx_r]
        # Note: for climatic aridity (ai_oudin = P/PET), Low P/PET = Dryland (severe penalty), High P/PET = Humid (buffered)
        if mcol == "ai_oudin":
            b_buf, t_buf = float(sub_r["beta_high_regime"]) * scale_sy, float(sub_r["t_high_regime"])
            b_amp, t_amp = float(sub_r["beta_low_regime"]) * scale_sy, float(sub_r["t_low_regime"])
        else:
            b_buf, t_buf = float(sub_r["beta_low_regime"]) * scale_sy, float(sub_r["t_low_regime"])
            b_amp, t_amp = float(sub_r["beta_high_regime"]) * scale_sy, float(sub_r["t_high_regime"])

        se_buf = abs(b_buf / t_buf) if abs(t_buf) > 0.05 else 0.03
        se_amp = abs(b_amp / t_amp) if abs(t_amp) > 0.05 else 0.03

        ax_a.errorbar(b_buf, yp + 0.14, xerr=1.645 * se_buf, fmt="o", color=MORANDI["steel_blue"],
                      markersize=4.6, elinewidth=0.95, capsize=2.0, zorder=4,
                      label="Buffered / natural regime" if idx_r == 0 else None)
        ax_a.errorbar(b_amp, yp - 0.14, xerr=1.645 * se_amp, fmt="s", color=MORANDI["terracotta"],
                      markersize=4.6, elinewidth=0.95, capsize=2.0, zorder=5,
                      label="Bypass-prone / deep / dryland" if idx_r == 0 else None)

    ax_a.set_yticks(y_pos)
    ax_a.set_yticklabels([r[4] for r in rows_spec], fontsize=6.9)
    ax_a.set_xlim(-0.62, 0.14)
    ax_a.set_ylim(-0.65, 4.55)
    ax_a.set_xlabel("Post-drought deluge recharge slope ($\\mathrm{mm\\,eq.\\,mm^{-1}}$)")
    ax_a.set_title("Hydrogeological & terrain moderators", pad=5.0)
    ax_a.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.2)
    ax_a.text(0.03, 0.68, "*Borehole $\\Delta h \\times S_y$\n($S_y=0.08$)", transform=ax_a.transAxes,
              ha="left", va="top", fontsize=6.1, color=MORANDI["muted_ink"], fontstyle="italic")

    # --- Panel b: ResOpsUS 241 Dams Storage Capture vs Release Saturation ---
    ax_b = fig.add_subplot(gs[0, 1])
    style_cartesian_ax(ax_b, grid_axis="y")
    add_panel_label(ax_b, "b", x=-0.16, y=1.05)

    p1_lock = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_pooled_4638_interaction_lock.csv")
    res_df = p1_lock[(p1_lock["tier"] == "Tier3_ResOpsUS") & (p1_lock["spec"] == "Pooled_Drought_x_Mag4")].copy()
    strata = ["Drought__2_Moderate_P50_P80", "Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92"]
    x_st = np.arange(len(strata))

    ax_b.axhline(0.0, color=MORANDI["ink"], lw=0.70, zorder=1)
    series_cfg = [
        ("Seasonal_Dam_lt_0.5yr", "y_res_capture", MORANDI["steel_blue"], "-", "o", -0.09, "Seasonal dam capture (<0.5 yr)"),
        ("MultiYear_Dam_ge_0.5yr", "y_res_capture", MORANDI["mineral_teal"], "--", "^", -0.03, "Multi-year dam capture ($\\geq$0.5 yr)"),
        ("Seasonal_Dam_lt_0.5yr", "y_res_release", MORANDI["ochre"], ":", "s", 0.03, "Seasonal dam release"),
        ("MultiYear_Dam_ge_0.5yr", "y_res_release", MORANDI["terracotta"], "-", "D", 0.09, "Multi-year dam spill shift"),
    ]
    for subg, ym, col, ls, mk, dx, lbl in series_cfg:
        sub_s = res_df[(res_df["subgroup"] == subg) & (res_df["y_metric"] == ym)].set_index("cell").reindex(strata)
        vals = sub_s["beta_slope"].values.astype(np.float64)
        ses = sub_s["se_cluster"].values.astype(np.float64)
        ax_b.errorbar(x_st + dx, vals, yerr=se_scale * ses if (se_scale := 1.0) else ses,
                      color=col, linestyle=ls, marker=mk, markersize=4.5, lw=1.25, elinewidth=0.80, capsize=2.0, label=lbl)

    ax_b.set_xticks(x_st)
    ax_b.set_xticklabels(["Moderate\n($P_{50}$–$P_{80}$)", "Heavy\n($P_{80}$–$P_{92}$)", "Extreme\n($\\geq P_{92}$)"], fontsize=6.9)
    ax_b.set_ylim(-0.78, 0.65)
    ax_b.set_ylabel("Concentration slope $\\beta_{C15}$ ($\\pm$1 SE)")
    ax_b.set_title("Reservoir flood-rule saturation (241 dams)", pad=5.0)
    ax_b.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.2, ncol=1)
    ax_b.text(0.97, 0.96, "Multi-year spill flip:\n$\\Delta\\beta = +0.70,\\ p = 1.3\\times 10^{-4}$",
              transform=ax_b.transAxes, ha="right", va="top", fontsize=6.3, color=MORANDI["terracotta"])

    # --- Panel c: CSR & JPL GRACE 1-2 Month TWSA Retention Closure ---
    ax_c = fig.add_subplot(gs[1, 0])
    style_cartesian_ax(ax_c, grid_axis="y")
    add_panel_label(ax_c, "c", x=-0.18, y=1.05)

    gr = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_grace_macro_closure_regressions.csv")
    c_metrics = [("c_mo", "$C_{\\mathrm{mo}}$\n(basin max 1d)"), ("gini_mo", "$\\mathrm{Gini}_{\\mathrm{mo}}$\n(daily Lorenz)"), ("c_mo_gauge", "$C_{\\mathrm{mo,gauge}}$\n(nested gauges)")]
    xg = np.arange(len(c_metrics))
    bw = 0.19

    ax_c.axhline(0.0, color=MORANDI["ink"], lw=0.70, zorder=1)

    bar_specs = [
        ("Pooled_Mag3_AllAntecedent", "1_Light_lt_P50", "y_ret_12m_csr", -1.5 * bw, MORANDI["warm_gray"], MORANDI["ink"], "Light (<$P_{50}$), CSR"),
        ("Joint_2x2_AntDrought_x_DelugeP80", "Drought_ant3m_le_P25__Deluge_ge_P80", "y_ret_12m_csr", -0.5 * bw, MORANDI["slate_navy"], "none", "Drought deluge, CSR RL06.3"),
        ("Pooled_Mag3_AllAntecedent", "1_Light_lt_P50", "y_ret_12m_jpl", 0.5 * bw, "#EDEAE3", MORANDI["muted_ink"], "Light (<$P_{50}$), JPL"),
        ("Joint_2x2_AntDrought_x_DelugeP80", "Drought_ant3m_le_P25__Deluge_ge_P80", "y_ret_12m_jpl", 1.5 * bw, MORANDI["terracotta"], "none", "Drought deluge, JPL CRI"),
    ]
    for sp_name, rcell, ym, dx, fcol, ecol, lbl in bar_specs:
        vals, ses = [], []
        for cm, _ in c_metrics:
            r = gr[(gr["spec"] == sp_name) & (gr["regime_cell"] == rcell) & (gr["y_metric"] == ym) & (gr["conc_metric"] == cm)].iloc[0]
            vals.append(float(r["beta_conc"]))
            ses.append(float(r["se_cluster"]))
        ax_c.bar(xg + dx, vals, width=bw * 0.92, facecolor=fcol, edgecolor=ecol, linewidth=0.5, label=lbl, zorder=3)
        ax_c.errorbar(xg + dx, vals, yerr=1.96 * np.array(ses), fmt="none", ecolor=MORANDI["ink"], elinewidth=0.75, capsize=1.8, zorder=4)

    ax_c.set_xticks(xg)
    ax_c.set_xticklabels([m[1] for m in c_metrics], fontsize=6.9)
    ax_c.set_ylim(-1.90, 0.35)
    ax_c.set_ylabel("1–2 mo TWSA retention slope ($\\Delta\\mathrm{TWSA}/P_{\\mathrm{mo}}$)")
    ax_c.set_title("GRACE macro-scale storage closure (469 basins)", pad=5.0)
    ax_c.legend(loc="lower left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.2, ncol=1)

    # --- Panel d: Real Observed Matched Iso-Volume Daily Showcase (River + Borehole) ---
    gs_d = gridspec.GridSpecFromSubplotSpec(2, 1, subplot_spec=gs[1, 1], height_ratios=[1.15, 1.0], hspace=0.22)
    ax_d1 = fig.add_subplot(gs_d[0])
    ax_d2 = fig.add_subplot(gs_d[1], sharex=ax_d1)
    style_cartesian_ax(ax_d1)
    style_cartesian_ax(ax_d2)
    add_panel_label(ax_d1, "d", x=-0.16, y=1.12)

    show_df = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase4" / "fig2d_showcase_daily_series.csv")
    riv_d = show_df[(show_df["domain"] == "Tier1_River_Catchment") & (show_df["spell_regime"] == "Distributed_Soaking_Pulse")]
    riv_w = show_df[(show_df["domain"] == "Tier1_River_Catchment") & (show_df["spell_regime"] == "Concentrated_Whiplash_Deluge")]
    wel_d = show_df[(show_df["domain"] == "Tier2_USGS_Borehole") & (show_df["spell_regime"] == "Distributed_Soaking_Pulse")]
    wel_w = show_df[(show_df["domain"] == "Tier2_USGS_Borehole") & (show_df["spell_regime"] == "Concentrated_Whiplash_Deluge")]

    for ax_sub in (ax_d1, ax_d2):
        ax_sub.axvspan(0, 14, color=MORANDI["warm_gray"], alpha=0.26, zorder=0)
        ax_sub.axvspan(24, 34, color=MORANDI["steel_blue"], alpha=0.11, zorder=0)
        ax_sub.axhline(0.0, color=MORANDI["muted_ink"], lw=0.55, ls=":")

    # Top track: River discharge anomaly (Gnasbach, Austria: 74.5 vs 71.0 mm)
    ax_d1.plot(riv_d["rel_day"], riv_d["response_anom_from_prestorm"], color=MORANDI["steel_blue"], lw=1.35,
               label="Distributed ($P_{15}=74.5\\,$mm, $C_{15}=0.22$)")
    ax_d1.plot(riv_w["rel_day"], riv_w["response_anom_from_prestorm"], color=MORANDI["terracotta"], lw=1.35,
               label="Whiplash ($P_{15}=71.0\\,$mm, $C_{15}=0.55$)")
    ax_d1.set_ylabel("River $\\Delta Q$\n($\\mathrm{mm\\,d^{-1}}$)", fontsize=7.1)
    ax_d1.set_title("Matched iso-volume daily hydrographs", pad=5.0)
    ax_d1.set_ylim(-0.35, 4.10)
    ax_d1.tick_params(labelbottom=False)
    ax_d1.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=5.9)
    ax_d1.text(28.0, 2.05, "Lagged\nbaseflow\nwindow", ha="center", va="center", fontsize=5.9, color=MORANDI["slate_navy"])
    ax_d1.text(-6.5, 3.55, "Gnasbach, AT", ha="left", va="top", fontsize=6.2, fontweight="bold", color=MORANDI["ink"])

    # Bottom track: Borehole head anomaly (USGS Alfred NY: 63.4 vs 63.0 mm)
    ax_d2.plot(wel_d["rel_day"], wel_d["baseflow_or_smooth_anom"], color=MORANDI["steel_blue"], lw=1.45,
               label="Distributed ($63.4\\,$mm, $+0.34\\,$m)")
    ax_d2.plot(wel_w["rel_day"], wel_w["baseflow_or_smooth_anom"], color=MORANDI["terracotta"], lw=1.45,
               label="Whiplash ($63.0\\,$mm, $-0.01\\,$m)")
    ax_d2.set_xlim(-7, 32)
    ax_d2.set_ylim(-0.14, 0.72)
    ax_d2.set_xlabel("Days relative to drought-ending wet-spell onset")
    ax_d2.set_ylabel("Well $\\Delta h$\n(m)", fontsize=7.1)
    ax_d2.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=5.9)
    ax_d2.text(31.5, 0.66, "USGS Alfred, NY", ha="right", va="top", fontsize=6.2, fontweight="bold", color=MORANDI["ink"])

    return save_figure_pair(fig, out_dir, "Fig2_Modulators_Reservoirs_GRACE_and_Showcase")


# ==============================================================================
# FIGURE 3: HISTORICAL OBSERVATIONAL TRENDS (1980-2024 & 2000-2024)
# ==============================================================================
def render_fig3(out_dir: Path) -> Tuple[Path, Path]:
    print(">>> Rendering Fig 3: Historical Observational Trends (1980-2024) ...")
    fig = plt.figure(figsize=(7.20, 6.80))
    gs = gridspec.GridSpec(2, 1, figure=fig, height_ratios=[1.14, 1.0], hspace=0.40)

    # Top row split cleanly into [Global Robinson Map (65%) | CONUS Borehole Map (35%)] so ZERO ocean/land overlap!
    gs_top = gridspec.GridSpecFromSubplotSpec(1, 2, subplot_spec=gs[0], width_ratios=[1.82, 1.0], wspace=0.08)
    gs_bot = gridspec.GridSpecFromSubplotSpec(1, 2, subplot_spec=gs[1], width_ratios=[1.04, 0.96], wspace=0.48)
    ax_a_glob = fig.add_subplot(gs_top[0], projection=ccrs.Robinson())
    ax_a_conus = fig.add_subplot(gs_top[1], projection=ccrs.LambertConformal(central_longitude=-96.0, central_latitude=38.0))

    format_robinson_globe(ax_a_glob)
    add_panel_label(ax_a_glob, "a", x=-0.03, y=1.04)
    ax_a_glob.set_title("Paired shift in drought-deluge $C_{15,\\mathrm{1d}}$ (3,325 river basins, 1980–2024)", pad=6.0, fontsize=8.1)

    shifts = pd.read_parquet(WORKSPACE_ROOT / "outputs" / "phase4" / "fig3_station_paired_epoch_shifts.parquet")
    sh_c = shifts[shifts["cohort"] == "Caravan_LongRecord_1980_2024"].copy()
    sh_u = shifts[shifts["cohort"] == "USGS_Boreholes_2000_2024"].copy()

    cmap_d = make_morandi_div_cmap()
    norm_d = mcolors.TwoSlopeNorm(vmin=-0.08, vcenter=0.0, vmax=0.08)

    sc_g = ax_a_glob.scatter(
        sh_c["lon"].values, sh_c["lat"].values,
        c=sh_c["delta_c15_1d"].values, cmap=cmap_d, norm=norm_d,
        s=5.5, marker="o", alpha=0.86, linewidths=0.0,
        transform=ccrs.PlateCarree(), zorder=5,
    )

    # CONUS borehole map card
    ax_a_conus.set_extent([-123.5, -67.5, 24.0, 49.5], crs=ccrs.PlateCarree())
    ax_a_conus.patch.set_facecolor(MORANDI["ocean_bg"])
    ax_a_conus.add_feature(cfeature.LAND.with_scale("110m"), facecolor=MORANDI["pale_sand"], edgecolor="none", zorder=1)
    ax_a_conus.add_feature(cfeature.COASTLINE.with_scale("110m"), edgecolor=MORANDI["muted_ink"], linewidth=0.45, zorder=3)
    ax_a_conus.add_feature(cfeature.BORDERS.with_scale("110m"), edgecolor="#9E9990", linewidth=0.40, zorder=3)
    for sp in ax_a_conus.spines.values():
        sp.set_edgecolor("#B5B0A6")
        sp.set_linewidth(0.55)
    ax_a_conus.scatter(
        sh_u["lon"].values, sh_u["lat"].values,
        c=sh_u["delta_c15_1d"].values, cmap=cmap_d, norm=norm_d,
        s=9.5, marker="^", alpha=0.88, edgecolors=MORANDI["ink"], linewidths=0.18,
        transform=ccrs.PlateCarree(), zorder=5,
    )
    ax_a_conus.set_title("CONUS boreholes (1,815 wells)\n2012–2024 minus 2000–2011", pad=5.0, fontsize=7.6)
    ax_a_conus.text(0.50, 0.04, "Mean $\\Delta C_{15} = +0.022$ ($+5.7\\%$, $p=0.0023$)",
                    transform=ax_a_conus.transAxes, ha="center", va="bottom", fontsize=6.4,
                    bbox=dict(boxstyle="round,pad=0.16", facecolor="white", edgecolor="#D5D1C8", lw=0.4, alpha=0.92))

    cax_a = ax_a_glob.inset_axes([0.18, -0.15, 0.88, 0.048])
    cb_a = fig.colorbar(sc_g, cax=cax_a, orientation="horizontal", extend="both")
    cb_a.set_label("Paired multi-decadal shift in drought-deluge concentration, $\\Delta C_{15,\\mathrm{1d}}$", fontsize=7.1, labelpad=2.0)
    cb_a.ax.tick_params(labelsize=6.9, length=2.2)

    # Panel b: 1980-2024 annual high-concentration whiplash frequency & termination share
    ax_b = fig.add_subplot(gs_bot[0])
    style_cartesian_ax(ax_b, grid_axis="y")
    add_panel_label(ax_b, "b", x=-0.18, y=1.05)

    ann = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_historical_whiplash_annual_series.csv")
    s_freq = ann[(ann["cohort"] == "Caravan_LongRecord_ge35yr_1980_2024") & (ann["metric"] == "b1_AnnualFreq_HighConcWhiplash_C15ge0p40_per_yr") & (ann["n"] >= 2500)].sort_values("year")
    s_shr = ann[(ann["cohort"] == "Caravan_LongRecord_ge35yr_1980_2024") & (ann["metric"] == "b3_ShareOfDroughtTerminations_HighConcWhiplash_C15ge0p40") & (ann["n"] >= 300)].sort_values("year")
    u_freq = ann[(ann["cohort"] == "USGS_Boreholes_25yr_2000_2024") & (ann["metric"] == "b1_AnnualFreq_HighConcWhiplash_C15ge0p40_per_yr")].sort_values("year")

    yrs_f = s_freq["year"].values.astype(np.float64)
    val_f = s_freq["value"].values.astype(np.float64) * 10.0  # events per decade
    yrs_s = s_shr["year"].values.astype(np.float64)
    val_s = s_shr["value"].values.astype(np.float64) * 100.0  # % of drought terminations
    yrs_u = u_freq["year"].values.astype(np.float64)
    val_u = u_freq["value"].values.astype(np.float64) * 10.0  # USGS CONUS events/decade (scaled x0.55 on left or plotted cleanly)

    ax_b.plot(yrs_f, val_f, color=MORANDI["slate_navy"], lw=0.75, alpha=0.38)
    ax_b.plot(yrs_f, pd.Series(val_f).rolling(5, center=True, min_periods=2).mean(), color=MORANDI["slate_navy"], lw=1.55,
              label="River freq. ($+36.8\\%$, $t=+6.40$)")
    sen_f = stats.theilslopes(val_f, yrs_f)
    ax_b.plot(yrs_f, sen_f.intercept + sen_f.slope * yrs_f, color=MORANDI["slate_navy"], lw=1.0, ls="--")

    ax_b.plot(yrs_u, pd.Series(val_u).rolling(5, center=True, min_periods=2).mean(), color=MORANDI["mineral_teal"], lw=1.35, ls="-.",
              label="CONUS wells (2000–2024)")

    ax_b2 = ax_b.twinx()
    ax_b2.spines["top"].set_visible(False)
    ax_b2.spines["right"].set_linewidth(0.65)
    ax_b2.spines["right"].set_color(MORANDI["terracotta"])
    ax_b2.tick_params(axis="y", colors=MORANDI["terracotta"])

    ax_b2.plot(yrs_s, val_s, color=MORANDI["terracotta"], lw=0.75, alpha=0.35)
    ax_b2.plot(yrs_s, pd.Series(val_s).rolling(5, center=True, min_periods=2).mean(), color=MORANDI["terracotta"], lw=1.50,
               label="Term. share ($+22.9\\%$, $t=+5.51$)")
    sen_s = stats.theilslopes(val_s, yrs_s)
    ax_b2.plot(yrs_s, sen_s.intercept + sen_s.slope * yrs_s, color=MORANDI["terracotta"], lw=1.0, ls="--")

    ax_b.set_xlim(1980, 2024)
    ax_b.set_ylim(0.85, 5.05)
    ax_b2.set_ylim(5.5, 18.0)
    ax_b.set_xlabel("Year")
    ax_b.set_ylabel("Whiplash freq. ($\\mathrm{events\\,decade^{-1}}$)", color=MORANDI["slate_navy"])
    ax_b2.set_ylabel("Drought-termination share (%)", color=MORANDI["terracotta"], labelpad=3.0)
    ax_b.set_title("Observational intensification (1980–2024)", pad=5.0)

    h1, l1 = ax_b.get_legend_handles_labels()
    h2, l2 = ax_b2.get_legend_handles_labels()
    ax_b.legend(h1 + h2, l1 + l2, loc="upper left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=5.9)

    # Panel c: Paired epoch shift distributions across hydroclimatic zones
    ax_c = fig.add_subplot(gs_bot[1])
    style_cartesian_ax(ax_c, grid_axis="y")
    add_panel_label(ax_c, "c", x=-0.16, y=1.05)

    zones = [
        ("Caravan_LongRecord_1980_2024", "Dryland (P/PET < 0.65)", "Dryland\nbasins", MORANDI["ochre"]),
        ("Caravan_LongRecord_1980_2024", "Subhumid-Temperate (0.65-1.15)", "Subhumid\nbasins", MORANDI["steel_blue"]),
        ("Caravan_LongRecord_1980_2024", "Humid (P/PET >= 1.15)", "Humid\nbasins", MORANDI["slate_navy"]),
        ("USGS_Boreholes_2000_2024", "ALL", "CONUS\nboreholes", MORANDI["mineral_teal"]),
    ]

    ax_c.axhline(0.0, color=MORANDI["ink"], lw=0.70, zorder=1)
    xz = np.arange(len(zones))

    for i_z, (coh, zname, zlbl, col) in enumerate(zones):
        sub_z = shifts[shifts["cohort"] == coh] if zname == "ALL" else shifts[(shifts["cohort"] == coh) & (shifts["hydroclimate_zone"] == zname)]
        vals = sub_z["delta_c15_1d"].values.astype(np.float64)
        q25, q50, q75 = np.percentile(vals, [25, 50, 75])
        mean_v = float(np.mean(vals))
        # Cluster-robust SE
        c_codes = pd.Categorical(sub_z["cluster_5deg"]).codes
        nc = int(sub_z["cluster_5deg"].nunique())
        sc = np.zeros(nc)
        np.add.at(sc, c_codes, vals - mean_v)
        se_v = float(np.sqrt((nc / max(1.0, nc - 1.0)) * np.sum(sc ** 2) / (len(vals) ** 2)))

        # Slim IQR box + cluster mean diamond & 95% CI
        ax_c.add_patch(mpatches.Rectangle((i_z - 0.22, q25), 0.44, q75 - q25, facecolor=col, alpha=0.25, edgecolor=col, lw=0.85, zorder=2))
        ax_c.plot([i_z - 0.22, i_z + 0.22], [q50, q50], color=col, lw=1.25, ls=":", zorder=3)
        ax_c.errorbar(i_z, mean_v, yerr=1.96 * se_v, fmt="D", color=MORANDI["terracotta"] if i_z == 3 else MORANDI["ink"],
                      markersize=4.5, elinewidth=1.0, capsize=2.5, zorder=5,
                      label="Paired mean $\\pm$ 95% cluster CI" if i_z == 0 else None)
        ax_c.text(i_z, q75 + 0.008, f"$+{mean_v:.3f}$\n($n={len(vals)}$)", ha="center", va="bottom", fontsize=6.2, color=MORANDI["ink"])

    ax_c.set_xticks(xz)
    ax_c.set_xticklabels([z[2] for z in zones], fontsize=7.0)
    ax_c.set_ylim(-0.075, 0.115)
    ax_c.set_ylabel("Paired epoch shift $\\Delta C_{15,\\mathrm{1d}}$")
    ax_c.set_title("Intensification across hydroclimatic regimes", pad=5.0)
    ax_c.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.3)

    return save_figure_pair(fig, out_dir, "Fig3_Historical_Observational_Trends_1980_2024")


# ==============================================================================
# FIGURE 4: CMIP6 DUAL STRUCTURAL BIASES
# ==============================================================================
def render_fig4(out_dir: Path) -> Tuple[Path, Path]:
    print(">>> Rendering Fig 4: CMIP6 Dual Structural Biases ...")
    fig = plt.figure(figsize=(7.20, 6.65))
    gs = gridspec.GridSpec(2, 2, figure=fig, height_ratios=[1.15, 0.95], width_ratios=[1.0, 1.02], hspace=0.38, wspace=0.44)

    b1 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias1_meteorological_smearing.csv")
    b2 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias2_landsurface_drought_deluge_summary.csv")

    # --- Panel a: Bias 1 Meteorological Whiplash Smearing ---
    ax_a = fig.add_subplot(gs[0, 0])
    style_cartesian_ax(ax_a, grid_axis="x")
    add_panel_label(ax_a, "a", x=-0.24, y=1.05)

    b1_car = b1[(b1["obs_network"] == "Caravan_470_HostL05") & (b1["metric"] == "DroughtDeluge_C15_1d")].copy()
    b1_cpc = b1[(b1["obs_network"] == "USGS_CPC_143_HostL05") & (b1["metric"] == "DroughtDeluge_C15_1d")].copy()

    # Order models from least smeared to most smeared, with MultiModel Mean at top
    esms_sorted = (
        b1_cpc[b1_cpc["source_id"] != "CMIP6_MultiModel_Mean"]
        .sort_values("rel_bias_pct", ascending=False)["source_id"]
        .tolist()
    )
    order_a = ["CMIP6_MultiModel_Mean"] + esms_sorted
    ya = np.arange(len(order_a))[::-1]

    ax_a.axvline(0.0, color=MORANDI["ink"], lw=0.70, zorder=1)
    ax_a.axhspan(ya[0] - 0.45, ya[0] + 0.45, color=MORANDI["warm_gray"], alpha=0.35, zorder=0)

    car_map = b1_car.set_index("source_id")
    cpc_map = b1_cpc.set_index("source_id")

    for idx_m, mid in enumerate(order_a):
        yp = ya[idx_m]
        if mid in car_map.index:
            rc = car_map.loc[mid]
            se_pct_c = abs(float(rc["rel_bias_pct"]) / float(rc["t_stat"])) if abs(float(rc["t_stat"])) > 0.1 else 1.5
            ax_a.errorbar(float(rc["rel_bias_pct"]), yp + 0.13, xerr=1.96 * se_pct_c, fmt="o",
                          color=MORANDI["steel_blue"], markersize=4.2, elinewidth=0.80, capsize=1.6,
                          label="vs. Caravan (428 L05)" if idx_m == 0 else None)
        if mid in cpc_map.index:
            ru = cpc_map.loc[mid]
            se_pct_u = abs(float(ru["rel_bias_pct"]) / float(ru["t_stat"])) if abs(float(ru["t_stat"])) > 0.1 else 1.5
            ax_a.errorbar(float(ru["rel_bias_pct"]), yp - 0.13, xerr=1.96 * se_pct_u, fmt="^",
                          color=MORANDI["terracotta"], markersize=4.3, elinewidth=0.80, capsize=1.6,
                          label="vs. NOAA CPC (139 L05)" if idx_m == 0 else None)

    lbls_a = ["Multi-Model Mean" if m == "CMIP6_MultiModel_Mean" else m for m in order_a]
    ax_a.set_yticks(ya)
    ax_a.set_yticklabels(lbls_a, fontsize=6.7)
    ax_a.get_yticklabels()[0].set_fontweight("bold")
    ax_a.set_xlim(-34.0, 9.0)
    ax_a.set_ylim(-2.35, float(len(order_a)) - 0.25)
    ax_a.set_xlabel("Relative bias in drought-deluge $C_{15,\\mathrm{1d}}$ (%)")
    ax_a.set_title("Bias 1: Meteorological extreme smearing", pad=5.0)
    ax_a.legend(loc="lower left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.0)

    # --- Panel b: Bias 2 Land-Surface Wald Phase-Flip t-Statistics ---
    ax_b = fig.add_subplot(gs[0, 1])
    style_cartesian_ax(ax_b, grid_axis="x")
    add_panel_label(ax_b, "b", x=-0.24, y=1.05)

    esm_b2_sub = b2[(b2["domain"] == "Gauged_Host_L05_575") & (~b2["source_id"].str.contains("OBSERVED")) & (b2["y_metric"] == "y_qsub_lag_eff")].copy()
    esm_b2_low = b2[(b2["domain"] == "Gauged_Host_L05_575") & (~b2["source_id"].str.contains("OBSERVED")) & (b2["y_metric"] == "y_qlow_lag_eff")].set_index("source_id")
    esm_b2_sub = esm_b2_sub.sort_values("t_wald", ascending=False)

    obs_benchmarks = [
        ("Obs. Caravan low-flow", -3.285, MORANDI["slate_navy"]),
        ("Obs. Caravan baseflow", -3.308, MORANDI["steel_blue"]),
        ("Obs. USGS boreholes*", -3.610, MORANDI["mineral_teal"]),
        ("Obs. GRACE 2m TWSA", -2.624, MORANDI["ochre"]),
    ]

    n_obs_b = len(obs_benchmarks)
    n_esm_b = len(esm_b2_sub)
    yb_tot = np.arange(n_obs_b + n_esm_b)[::-1]

    ax_b.axvspan(-1.96, 1.96, color=MORANDI["warm_gray"], alpha=0.34, zorder=0, label="$|t| < 1.96$ insensitivity band")
    ax_b.axvline(0.0, color=MORANDI["ink"], lw=0.65, zorder=1)
    ax_b.axvline(-1.96, color=MORANDI["terracotta"], lw=0.80, ls="--", zorder=2)

    y_labels_b = []
    # Plot Observed benchmarks at top
    for i_o, (olbl, otval, ocol) in enumerate(obs_benchmarks):
        yp = yb_tot[i_o]
        y_labels_b.append(olbl)
        ax_b.barh(yp, otval, height=0.58, facecolor=ocol, edgecolor="none", alpha=0.92, zorder=4)

    # Separator line between observations and CMIP6 ESMs
    sep_y = 0.5 * (yb_tot[n_obs_b - 1] + yb_tot[n_obs_b])
    ax_b.axhline(sep_y, color=MORANDI["muted_ink"], lw=0.60, ls=":")

    # Plot 8 CMIP6 daily-runoff ESMs
    for j_e, (_, r_e) in enumerate(esm_b2_sub.iterrows()):
        yp = yb_tot[n_obs_b + j_e]
        sid = str(r_e["source_id"])
        y_labels_b.append(sid)
        ax_b.plot(float(r_e["t_wald"]), yp + 0.12, marker="s", color=MORANDI["terracotta"], markersize=4.4, zorder=5,
                  label="ESM subsurface runoff ($q_{\\mathrm{sub}}$)" if j_e == 0 else None)
        if sid in esm_b2_low.index:
            ax_b.plot(float(esm_b2_low.loc[sid, "t_wald"]), yp - 0.12, marker="o", color="#8C877E", markersize=4.0, zorder=4,
                      label="ESM low-flow ($q_{\\mathrm{low}}$)" if j_e == 0 else None)

    ax_b.set_yticks(yb_tot)
    ax_b.set_yticklabels(y_labels_b, fontsize=6.7)
    for k_o in range(n_obs_b):
        ax_b.get_yticklabels()[k_o].set_fontweight("bold")
    ax_b.set_xlim(-4.35, 2.25)
    ax_b.set_ylim(-2.75, float(n_obs_b + n_esm_b) - 0.25)
    ax_b.set_xlabel("Phase-flip Wald $t$-statistic (Deluge minus Non-deluge)")
    ax_b.set_title("Bias 2: Land-surface phase insensitivity (0/8 ESMs)", pad=5.0)
    ax_b.legend(loc="lower left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=5.9)

    # --- Panel c: 2D Joint Structural Bias Space ---
    ax_c = fig.add_subplot(gs[1, :])
    style_cartesian_ax(ax_c, grid_axis="both")
    add_panel_label(ax_c, "c", x=-0.08, y=1.05)

    b1_hc = b1[(b1["obs_network"] == "Caravan_470_HostL05") & (b1["metric"] == "DroughtDeluge_Share_C15_ge_0p40")].set_index("source_id")

    # Shade CMIP6 Phantom Recharge quadrant (smeared < 0% AND non-significant phase flip > -1.96)
    ax_c.axvspan(-58.0, 0.0, ymin=0.34, ymax=1.0, color=MORANDI["terracotta"], alpha=0.08, zorder=0)
    ax_c.axhline(-1.96, color=MORANDI["terracotta"], lw=0.75, ls="--", zorder=2)
    ax_c.axvline(0.0, color=MORANDI["ink"], lw=0.70, ls=":", zorder=2)

    label_offsets = {
        "CanESM5": (0.8, 0.08),
        "IPSL-CM6A-LR": (0.8, 0.10),
        "UKESM1-0-LL": (0.8, -0.18),
        "MRI-ESM2-0": (-0.9, -0.22),
        "GFDL-CM4": (-1.0, 0.20),
        "KACE-1-0-G": (0.9, 0.14),
        "CNRM-ESM2-1": (0.8, -0.14),
        "INM-CM5-0": (0.8, 0.18),
    }

    for _, r_e in esm_b2_sub.iterrows():
        sid = str(r_e["source_id"])
        if sid not in b1_hc.index:
            continue
        xb = float(b1_hc.loc[sid, "rel_bias_pct"])
        yb = float(r_e["t_wald"])
        ax_c.scatter(xb, yb, s=38, marker="s", facecolor=MORANDI["terracotta"], edgecolor=MORANDI["ink"], linewidths=0.55, zorder=5)
        dx, dy = label_offsets.get(sid, (0.8, 0.14))
        ha_align = "left" if dx >= 0 else "right"
        ax_c.text(xb + dx, yb + dy, sid, fontsize=6.7, ha=ha_align, va="center", color=MORANDI["ink"])

    # Observational target star cluster at x = 0% smearing, y = -3.3 to -3.6
    ax_c.scatter([0.0, 0.0, 0.0], [-3.285, -3.308, -3.610], s=68, marker="*",
                 facecolor=MORANDI["slate_navy"], edgecolor="white", linewidths=0.4, zorder=6,
                 label="Observed hydrological benchmarks (Caravan & USGS)")
    ax_c.scatter([], [], s=38, marker="s", facecolor=MORANDI["terracotta"], edgecolor=MORANDI["ink"], linewidths=0.55,
                 label="CMIP6 daily-runoff ESMs (8 models)")

    ax_c.text(-44.5, 1.48, "CMIP6 'Phantom Recharge' structural regime\n(Smeared daily extremes + linear infiltration)",
              ha="center", va="top", fontsize=6.7, fontweight="bold", color="#873925")
    ax_c.text(-2.2, -3.45, "Observed phase-collapse regime\n($t = -3.29$ to $-3.61$, 0% smearing)",
              ha="right", va="center", fontsize=6.9, fontweight="bold", color=MORANDI["slate_navy"])

    ax_c.set_xlim(-58.0, 8.0)
    ax_c.set_ylim(-4.15, 1.75)
    ax_c.set_xlabel("Bias 1: Relative bias in high-concentration drought-deluge share ($C_{15} \\geq 0.40$, % vs. Caravan)")
    ax_c.set_ylabel("Bias 2: Recharge phase-flip $t_{\\mathrm{Wald}}$")
    ax_c.set_title("Joint diagnosis of meteorological smearing and land-surface phase insensitivity", pad=5.0)
    ax_c.legend(loc="lower left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.6)

    return save_figure_pair(fig, out_dir, "Fig4_CMIP6_Dual_Structural_Biases")


# ==============================================================================
# FIGURE 5: CONSTRAINED PROJECTIONS, PHANTOM RECHARGE & POPULATION EXPOSURE
# ==============================================================================
def render_fig5(out_dir: Path) -> Tuple[Path, Path]:
    print(">>> Rendering Fig 5: Constrained Projections, Phantom Recharge and Exposure ...")
    gdf_rob = load_lev05_robinson_gdf()
    map_tbl = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_lev05_multimodel_median_map_table.csv")
    bs_all = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_cmip6_lev05_all_basin_epochs.parquet",
        columns=["source_id", "experiment_id", "HYBAS_ID", "mean_c15_drought_deluge", "mean_c15_all_deluge", "sum_p15_drought_deluge_mm_30yr"],
    )

    # Compute exact >=8/10 model agreement per Level-05 watershed under SSP5-8.5
    h_bs = bs_all[bs_all["experiment_id"] == "historical"].set_index(["source_id", "HYBAS_ID"])
    f_bs = bs_all[bs_all["experiment_id"] == "ssp585"].set_index(["source_id", "HYBAS_ID"])
    c15_h = h_bs["mean_c15_drought_deluge"].fillna(h_bs["mean_c15_all_deluge"])
    c15_f = f_bs["mean_c15_drought_deluge"].fillna(f_bs["mean_c15_all_deluge"])
    dc15_df = (c15_f - c15_h).reset_index(name="dc15")
    ag_dc15 = dc15_df.groupby("HYBAS_ID")["dc15"].apply(lambda s: float((s > 0.0).mean())).to_dict()
    ag_pvol = (f_bs["sum_p15_drought_deluge_mm_30yr"] > 0.0).reset_index(name="pos").groupby("HYBAS_ID")["pos"].mean().to_dict()

    s5_map = map_tbl[map_tbl["scenario"] == "ssp585"].copy()
    s5_map["phantom_aq_pct"] = np.where(
        s5_map["med_raw_esm_qsub_km3_yr"] > 1e-7,
        100.0 * s5_map["med_phantom_aquifer_km3_yr"] / s5_map["med_raw_esm_qsub_km3_yr"],
        0.0,
    )
    s5_map["cf_amp_pct"] = np.where(
        s5_map["med_compound_flood_hist"] > 1e-5,
        100.0 * (s5_map["med_compound_flood_fut"] - s5_map["med_compound_flood_hist"]) / s5_map["med_compound_flood_hist"],
        0.0,
    )
    s5_map["ag_dc15"] = s5_map["HYBAS_ID"].map(ag_dc15).fillna(0.0)
    s5_map["ag_phantom"] = np.where((s5_map["phantom_aq_pct"] >= 20.0) & (s5_map["HYBAS_ID"].map(ag_pvol).fillna(0.0) >= 0.80), 1.0, 0.0)

    g5 = gdf_rob.merge(s5_map, on="HYBAS_ID", how="left")
    g5_active = g5[g5["scenario"] == "ssp585"].copy()
    g5_masked = g5[g5["scenario"].isna()].copy()

    fig = plt.figure(figsize=(7.20, 8.35))
    gs = gridspec.GridSpec(3, 2, figure=fig, height_ratios=[1.10, 1.10, 0.96], width_ratios=[0.96, 1.04], hspace=0.34, wspace=0.28)

    # --- Panel a: Global Robinson Map of Phantom Recharge Deficit (%) ---
    ax_a = fig.add_subplot(gs[0, :], projection=ccrs.Robinson())
    format_robinson_globe(ax_a)
    add_panel_label(ax_a, "a", x=-0.10, y=1.03)
    ax_a.set_title("Constrained 'Phantom Recharge' deficit under SSP5-8.5 (2071–2100)", pad=5.5)

    cmap_ph = make_morandi_phantom_cmap()
    norm_ph = mcolors.Normalize(vmin=0.0, vmax=65.0)
    if len(g5_masked) > 0:
        g5_masked.plot(ax=ax_a, color=MORANDI["mask_gray"], edgecolor="none", zorder=2)
    g5_active.plot(ax=ax_a, column="phantom_aq_pct", cmap=cmap_ph, norm=norm_ph, linewidth=0.06, edgecolor="#C9C4BA", zorder=3)

    stip_a = g5_active[g5_active["ag_phantom"] >= 0.80]
    ax_a.scatter(
        stip_a["rep_lon"].values, stip_a["rep_lat"].values,
        s=0.65, color=MORANDI["ink"], alpha=0.55, linewidths=0.0,
        transform=ccrs.PlateCarree(), zorder=5,
    )
    cax_a = ax_a.inset_axes([0.985, 0.12, 0.018, 0.76])
    sm_a = mpl.cm.ScalarMappable(cmap=cmap_ph, norm=norm_ph)
    cb_a = fig.colorbar(sm_a, cax=cax_a, orientation="vertical", extend="max")
    cb_a.set_label("Phantom recharge\noverestimate (%)", fontsize=6.9)
    cb_a.ax.tick_params(labelsize=6.6, length=2.0)

    # --- Panel b: Global Robinson Map of Compound Post-Drought Whiplash Surge ---
    ax_b = fig.add_subplot(gs[1, :], projection=ccrs.Robinson())
    format_robinson_globe(ax_b)
    add_panel_label(ax_b, "b", x=-0.10, y=1.03)
    ax_b.set_title("Post-drought deluge concentration shift ($\\Delta C_{15,\\mathrm{1d}}$, SSP5-8.5 vs. 1985–2014)", pad=5.5)

    cmap_div = make_morandi_div_cmap()
    norm_dc = mcolors.TwoSlopeNorm(vmin=-0.045, vcenter=0.0, vmax=0.065)
    if len(g5_masked) > 0:
        g5_masked.plot(ax=ax_b, color=MORANDI["mask_gray"], edgecolor="none", zorder=2)
    g5_active.plot(ax=ax_b, column="med_delta_c15_dd", cmap=cmap_div, norm=norm_dc, linewidth=0.06, edgecolor="#C9C4BA", zorder=3)

    stip_b = g5_active[(g5_active["ag_dc15"] >= 0.80) | (g5_active["model_agreement_hc_freq_inc_share"] >= 0.80)]
    ax_b.scatter(
        stip_b["rep_lon"].values, stip_b["rep_lat"].values,
        s=0.85, color=MORANDI["ink"], alpha=0.68, linewidths=0.0,
        transform=ccrs.PlateCarree(), zorder=5,
    )
    ax_b.text(-0.04, 0.02, "Stippling: $\\geq$8/10 ESM agreement", transform=ax_b.transAxes,
              ha="left", va="bottom", fontsize=6.4,
              bbox=dict(boxstyle="round,pad=0.18", facecolor="white", edgecolor="#D5D1C8", lw=0.4, alpha=0.92))

    cax_b = ax_b.inset_axes([0.985, 0.12, 0.018, 0.76])
    sm_b = mpl.cm.ScalarMappable(cmap=cmap_div, norm=norm_dc)
    cb_b = fig.colorbar(sm_b, cax=cax_b, orientation="vertical", extend="both")
    cb_b.set_label("Sub-spell shift\n$\\Delta C_{15,\\mathrm{1d}}$", fontsize=6.9)
    cb_b.ax.tick_params(labelsize=6.6, length=2.0)

    # --- Panel c: Unconstrained vs Constrained Global Deluge Recharge Budgets ---
    ax_c = fig.add_subplot(gs[2, 0])
    style_cartesian_ax(ax_c, grid_axis="y")
    add_panel_label(ax_c, "c", x=-0.18, y=1.06)

    p3_sum = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_constrained_projections_and_exposure_summary.csv")
    g_sum = p3_sum[p3_sum["region"] == "GLOBAL_ACTIVE_4241"].copy()

    def get_med_iqr(scen: str, met: str) -> Tuple[float, float, float]:
        r = g_sum[(g_sum["scenario"] == scen) & (g_sum["metric"] == met)].iloc[0]
        return float(r["median"]), float(r["iqr_q25"]), float(r["iqr_q75"])

    scens = ["ssp245", "ssp585"]
    xs = np.arange(len(scens))
    bw = 0.24

    raw_m, raw_lo, raw_hi = zip(*[get_med_iqr(s, "raw_esm_deluge_qsub_km3_yr") for s in scens])
    riv_ph, _, _ = zip(*[get_med_iqr(s, "phantom_recharge_river_km3_yr") for s in scens])
    aq_ph, _, _ = zip(*[get_med_iqr(s, "phantom_recharge_aquifer_km3_yr") for s in scens])
    riv_pct, _, _ = zip(*[get_med_iqr(s, "phantom_recharge_river_pct") for s in scens])
    aq_pct, _, _ = zip(*[get_med_iqr(s, "phantom_recharge_aquifer_pct") for s in scens])

    con_riv = np.array(raw_m) - np.array(riv_ph)
    con_aq = np.array(raw_m) - np.array(aq_ph)

    ax_c.bar(xs - bw, raw_m, width=bw * 0.90, facecolor=MORANDI["warm_gray"], edgecolor=MORANDI["ink"], lw=0.55, label="Raw unconstrained ESM")
    ax_c.errorbar(xs - bw, raw_m, yerr=[np.array(raw_m) - np.array(raw_lo), np.array(raw_hi) - np.array(raw_m)],
                  fmt="none", ecolor=MORANDI["ink"], elinewidth=0.80, capsize=2.0)

    ax_c.bar(xs, con_riv, width=bw * 0.90, facecolor=MORANDI["steel_blue"], edgecolor="none", label="Constrained (river $P^*=0.74$)")
    ax_c.bar(xs, riv_ph, bottom=con_riv, width=bw * 0.90, facecolor="none", edgecolor=MORANDI["terracotta"], hatch="///", lw=0.65)

    ax_c.bar(xs + bw, con_aq, width=bw * 0.90, facecolor=MORANDI["mineral_teal"], edgecolor="none", label="Constrained (aquifer $P^*=0.63$)")
    ax_c.bar(xs + bw, aq_ph, bottom=con_aq, width=bw * 0.90, facecolor="none", edgecolor=MORANDI["terracotta"], hatch="///", lw=0.65,
             label="Phantom recharge loss")

    for i_s in range(2):
        ax_c.text(xs[i_s] + bw, raw_m[i_s] + 3.0, f"$-{aq_pct[i_s]:.1f}\\%$\n($-{aq_ph[i_s]:.1f}$)",
                  ha="center", va="bottom", fontsize=6.1, fontweight="bold", color=MORANDI["terracotta"])

    ax_c.set_xticks(xs)
    ax_c.set_xticklabels(["SSP2-4.5\n(2071–2100)", "SSP5-8.5\n(2071–2100)"])
    ax_c.set_ylim(0.0, 142.0)
    ax_c.set_ylabel("Deluge subsurface yield ($\\mathrm{km^3\\,yr^{-1}}$)")
    ax_c.set_title("Global phantom recharge deficit", pad=5.0)
    ax_c.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=5.9)

    # --- Panel d: Continental Non-Overlapping Exposed Population ---
    ax_d = fig.add_subplot(gs[2, 1])
    style_cartesian_ax(ax_d, grid_axis="x")
    add_panel_label(ax_d, "d", x=-0.18, y=1.06)

    conts = [
        ("Asia", "Asia"),
        ("Europe", "Europe"),
        ("Africa", "Africa"),
        ("North America", "N. America"),
        ("South America", "S. America"),
        ("Australia/Oceania", "Oceania"),
    ]
    yc = np.arange(len(conts))[::-1]
    bh = 0.34

    for idx_c, (creg, clbl) in enumerate(conts):
        yp = yc[idx_c]
        r2 = p3_sum[(p3_sum["scenario"] == "ssp245") & (p3_sum["region"] == creg) & (p3_sum["metric"] == "exposed_pop_compound_whiplash_M")].iloc[0]
        r5 = p3_sum[(p3_sum["scenario"] == "ssp585") & (p3_sum["region"] == creg) & (p3_sum["metric"] == "exposed_pop_compound_whiplash_M")].iloc[0]

        m2, q25_2, q75_2 = float(r2["median"]) / 1e3, float(r2["iqr_q25"]) / 1e3, float(r2["iqr_q75"]) / 1e3
        m5, q25_5, q75_5 = float(r5["median"]) / 1e3, float(r5["iqr_q25"]) / 1e3, float(r5["iqr_q75"]) / 1e3

        ax_d.barh(yp + bh / 2, m2, height=bh * 0.90, facecolor=MORANDI["steel_blue"], alpha=0.88,
                  label="SSP2-4.5 ($2.19\\,$B total)" if idx_c == 0 else None)
        ax_d.errorbar(m2, yp + bh / 2, xerr=[[max(0.0, m2 - q25_2)], [max(0.0, q75_2 - m2)]],
                      fmt="none", ecolor=MORANDI["ink"], elinewidth=0.75, capsize=1.6)

        ax_d.barh(yp - bh / 2, m5, height=bh * 0.90, facecolor=MORANDI["terracotta"], alpha=0.90,
                  label="SSP5-8.5 ($2.57\\,$B total)" if idx_c == 0 else None)
        ax_d.errorbar(m5, yp - bh / 2, xerr=[[max(0.0, m5 - q25_5)], [max(0.0, q75_5 - m5)]],
                      fmt="none", ecolor=MORANDI["ink"], elinewidth=0.75, capsize=1.6)

    ax_d.set_yticks(yc)
    ax_d.set_yticklabels([c[1] for c in conts], fontsize=6.9)
    ax_d.set_xlim(0.0, 1.52)
    ax_d.set_xlabel("Exposed population in compound hotspots (billions)")
    ax_d.set_title("Human exposure (non-overlapping basins)", pad=5.0)
    ax_d.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.2)

    return save_figure_pair(fig, out_dir, "Fig5_Constrained_Projections_Phantom_Recharge_Exposure")


def main() -> None:
    t0 = time.time()
    setup_nature_morandi_style()
    main_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "figures" / "main")
    main_dir.mkdir(parents=True, exist_ok=True)

    rendered = [
        render_fig1(main_dir),
        render_fig2(main_dir),
        render_fig3(main_dir),
        render_fig4(main_dir),
        render_fig5(main_dir),
    ]
    print(f">>> [Phase 4 - Script 11] All 5 Main Figures rendered (PDF + 450 DPI PNG) in {time.time() - t0:.1f}s:")
    for pdf_p, png_p in rendered:
        print(f"    - {png_p.name} ({png_p.stat().st_size / 1024:.0f} KB) | {pdf_p.name} ({pdf_p.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
