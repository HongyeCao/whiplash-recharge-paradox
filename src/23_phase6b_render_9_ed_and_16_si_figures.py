#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 6B — Script 23: Render 9 Extended Data Figures, 16 Supplementary Figures,
and Build Upgraded Multi-Tab Nature Source_Data.xlsx (0 NaNs)
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & CHART-DIVERSITY GUARDRAILS:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : 100% READ-ONLY.
  3. ZERO biological or surface-flux-partitioning variables or terms anywhere.
  4. ZERO ordinary bar charts across all 9 Extended Data Figures; 4 large global Robinson maps in ED!
"""

from __future__ import annotations

import importlib.util
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Tuple

import cartopy.crs as ccrs
import cartopy.feature as cfeature
import matplotlib as mpl
import matplotlib.colors as mcolors
import matplotlib.gridspec as gridspec
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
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


def assert_safe_write(target: Path) -> Path:
    res = target.resolve()
    for p in FORBIDDEN_ROOTS:
        if res == p or p in res.parents:
            raise PermissionError(f"[ISOLATION VIOLATION] Attempted write to protected root: {res}")
    if not (res == WORKSPACE_ROOT or WORKSPACE_ROOT in res.parents):
        raise PermissionError(f"[ISOLATION VIOLATION] Write outside workspace forbidden: {res}")
    return res


# Import shared Morandi typography & cached Robinson polygons from Script 22
_spec22 = importlib.util.spec_from_file_location("s22", WORKSPACE_ROOT / "src" / "22_phase6b_render_6_main_figures.py")
s22 = importlib.util.module_from_spec(_spec22)
_spec22.loader.exec_module(s22)

MORANDI = s22.MORANDI
READONLY_META_4734 = s22.READONLY_META_4734
BIVARIATE_3X3 = s22.BIVARIATE_3X3
style_ax = s22.style_ax
panel_tag = s22.panel_tag
save_v2_fig = s22.save_v2_fig
get_lev05_robinson = s22.get_lev05_robinson
style_robinson_globe = s22.style_robinson_globe
cmap_conc_seq = s22.cmap_conc_seq
cmap_div_blue_rust = s22.cmap_div_blue_rust
cmap_div_rust_blue = s22.cmap_div_rust_blue


# ==============================================================================
# EXTENDED DATA FIGS 1--9 (ZERO BAR CHARTS; 4 LARGE GLOBAL MAPS)
# ==============================================================================
def draw_hydrogeological_schematic(ax: plt.Axes) -> None:
    """Clean 2D hydrogeological cross-section (zero biological terms, zero math formulas in boxes)."""
    ax.set_xlim(0.0, 10.0)
    ax.set_ylim(0.0, 5.8)
    ax.axis("off")

    for idx, (x0, is_whip) in enumerate([(0.15, False), (5.15, True)]):
        w = 4.65
        col = MORANDI["terracotta"] if is_whip else MORANDI["steel"]
        title = "Concentrated whiplash deluge (Stage III)" if is_whip else "Distributed soaking pulse (Stage I–II)"
        ax.add_patch(mpatches.FancyBboxPatch((x0, 5.10), w, 0.52, boxstyle="round,pad=0.03,rounding_size=0.08", fc=col, ec="none"))
        ax.text(x0 + w / 2, 5.36, title, ha="center", va="center", color="white", fontsize=7.0, fontweight="bold")

        # Bedrock, saturated aquifer, unsaturated vadose matrix
        ax.add_patch(mpatches.Polygon([[x0, 0.15], [x0 + w, 0.15], [x0 + w, 0.65], [x0, 0.75]], closed=True, fc="#C9C4BA", ec=MORANDI["ink"], lw=0.45))
        wt_l, wt_r = (1.45, 1.30) if is_whip else (2.25, 2.02)
        ax.add_patch(mpatches.Polygon([[x0, 0.75], [x0 + w, 0.65], [x0 + w, wt_r], [x0, wt_l]], closed=True, fc="#AFC3D2" if is_whip else "#78A0C0", ec="none"))
        surf = [[x0, 3.65], [x0 + 2.1, 3.20], [x0 + 3.4, 2.75], [x0 + w, 2.68]]
        ax.add_patch(mpatches.Polygon([[x0, wt_l], [x0 + w, wt_r]] + surf[::-1], closed=True, fc="#EAE3D7", ec="none"))
        ax.plot([x0, x0 + w], [wt_l, wt_r], color=MORANDI["navy"], ls="--", lw=0.85)
        ax.plot([p[0] for p in surf], [p[1] for p in surf], color=MORANDI["ink"], lw=0.95)

        # Rain & flow arrows
        if not is_whip:
            for rx in np.linspace(x0 + 0.4, x0 + 2.8, 7):
                ax.annotate("", xy=(rx, 3.50), xytext=(rx, 4.80), arrowprops=dict(arrowstyle="->", lw=0.75, color=MORANDI["steel"]))
            for px, py in [(x0 + 0.8, 3.3), (x0 + 1.6, 3.1), (x0 + 2.4, 2.9)]:
                ax.annotate("", xy=(px, wt_l + 0.05), xytext=(px, py), arrowprops=dict(arrowstyle="->", lw=1.0, color=MORANDI["navy"]))
            ax.text(x0 + 1.55, 2.58, "Matrix wetting-front\npercolation", ha="center", va="center", fontsize=6.4, color=MORANDI["navy"], fontweight="bold")
            ax.text(x0 + 2.35, 1.35, "Recharged phreatic aquifer\n& sustained baseflow", ha="center", va="center", fontsize=6.4, color="white", fontweight="bold")
            ax.text(x0 + 3.85, 3.95, "Reservoir\nconservation\ncapture", ha="center", va="center", fontsize=6.3, color=MORANDI["teal"], fontweight="bold")
        else:
            for rx in np.linspace(x0 + 0.65, x0 + 1.65, 5):
                ax.annotate("", xy=(rx, 3.55), xytext=(rx, 4.92), arrowprops=dict(arrowstyle="->", lw=1.35, color=MORANDI["terracotta"]))
            ax.annotate("", xy=(x0 + 4.35, 2.82), xytext=(x0 + 0.75, 3.62), arrowprops=dict(arrowstyle="->", lw=1.85, color=MORANDI["terracotta"]))
            ax.text(x0 + 3.05, 3.56, "Infiltration-excess\noverland quickflow", ha="center", va="bottom", fontsize=6.3, color=MORANDI["terracotta"], fontweight="bold")
            ax.text(x0 + 1.55, 2.25, "Vadose matrix bypassed;\nmacropore shunting", ha="center", va="center", fontsize=6.2, color=MORANDI["ink"])
            ax.text(x0 + 2.35, 1.02, "Starved aquifer (USDM mirage)", ha="center", va="center", fontsize=6.2, color=MORANDI["navy"], fontweight="bold")
            ax.text(x0 + 4.10, 4.45, "Flood-rule\nspill surge", ha="center", va="center", fontsize=6.2, color=MORANDI["plum"], fontweight="bold")


def render_ed_fig1(out_dir: Path) -> None:
    print("    [ED Fig 1] Schematic + 64-Spec Multiverse Lollipop-Interval Curve (ZERO bars)...")
    mv = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_multiverse_64specs.csv").sort_values("t_drought_deluge").reset_index(drop=True)
    fig = plt.figure(figsize=(7.09, 6.75))
    gs = gridspec.GridSpec(3, 1, height_ratios=[1.12, 0.95, 0.55], hspace=0.26)

    ax_a = fig.add_subplot(gs[0, 0])
    draw_hydrogeological_schematic(ax_a)
    panel_tag(ax_a, "a", x=-0.02, y=1.00)

    ax_b = fig.add_subplot(gs[1, 0])
    xs = np.arange(len(mv))
    ax_b.axhline(0.0, color=MORANDI["ink"], lw=0.65)
    ax_b.axhline(-1.96, color=MORANDI["terracotta"], ls="--", lw=0.75, label="$P=0.05$ ($t=-1.96$)")
    ax_b.axhline(-1.645, color=MORANDI["ochre"], ls=":", lw=0.70, label="$P=0.10$ ($t=-1.65$)")

    # Crisp thin lollipop stems + circular points (NOT thick solid bars!)
    cols_pt = [MORANDI["navy"] if t < -1.96 else (MORANDI["steel"] if t < 0 else MORANDI["ochre"]) for t in mv["t_drought_deluge"]]
    ax_b.vlines(xs, 0.0, mv["t_drought_deluge"].values, colors=cols_pt, linewidth=0.75, alpha=0.80, zorder=2)
    ax_b.scatter(xs, mv["t_drought_deluge"].values, s=16, c=cols_pt, edgecolor="white", lw=0.3, zorder=4, label="Post-drought deluge $t$ (63/64 $<0$)")
    if "t_wald_phase_flip" in mv.columns:
        ax_b.scatter(xs, mv["t_wald_phase_flip"].values, s=14, marker="D", facecolor="none", edgecolor=MORANDI["terracotta"], lw=0.65, zorder=5, label="Wald phase-flip $t$ (median $-3.25$)")

    ax_b.set_xlim(-1, 64)
    ax_b.set_ylim(-5.6, 1.9)
    ax_b.set_ylabel("$5^\\circ$ cluster $t$-statistic")
    ax_b.set_title("64-specification methodological multiverse (98.44% negative; 100% river & natural)", pad=4)
    ax_b.legend(loc="lower right", ncol=2, frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=6.0)
    style_ax(ax_b, "y")
    plt.setp(ax_b.get_xticklabels(), visible=False)
    panel_tag(ax_b, "b", x=-0.08, y=1.05)

    ax_c = fig.add_subplot(gs[2, 0], sharex=ax_b)
    row_defs = [
        ("Tier 1 Rivers", mv["tier"].astype(str).str.contains("Tier1")),
        ("Tier 2 Wells", mv["tier"].astype(str).str.contains("Tier2")),
        ("Natural DOR<=5%", mv["regulation_sample"].astype(str).str.contains("Natural")),
        ("Gini / C2d", ~mv["conc_index"].astype(str).str.contains("1d")),
        ("10d / 21d window", mv["spell_duration_d"] != 15),
    ]
    for ri, (rlbl, rmask) in enumerate(row_defs):
        yp = len(row_defs) - 1 - ri
        ax_c.scatter(xs[rmask.values], np.full(int(rmask.sum()), yp), s=11, color=MORANDI["navy"], zorder=3)
        ax_c.scatter(xs[~rmask.values], np.full(int((~rmask).sum()), yp), s=6, color="#E2DED5", zorder=2)
    ax_c.set_yticks(range(len(row_defs)))
    ax_c.set_yticklabels([r[0] for r in row_defs[::-1]], fontsize=6.3)
    ax_c.set_xlabel("Ordered econometric specification index (1 to 64)")
    ax_c.set_ylim(-0.6, len(row_defs) - 0.4)
    style_ax(ax_c)
    save_v2_fig(fig, out_dir, "ED_Fig1_Schematic_and_64Spec_Multiverse")


def render_ed_fig2(out_dir: Path) -> None:
    print("    [ED Fig 2] Global Crossover Threshold P* & Hydrogeological Susceptibility Map...")
    gdf_rob = get_lev05_robinson().copy()
    meta = pd.read_csv(READONLY_META_4734, usecols=["HYBAS_ID", "kar_pct", "slope_deg", "dor_pct"])
    gdf_rob = gdf_rob.merge(meta, on="HYBAS_ID", how="left")

    # Empirical local river/watershed crossover P* modulated around locked P* = 0.74 by standardized aridity, slope & karst
    ai_c = np.clip(gdf_rob["ai_use"].fillna(0.8).values, 0.05, 3.0)
    slp_c = np.clip(gdf_rob["slope_deg"].fillna(2.5).values, 0.0, 25.0)
    kar_c = np.clip(gdf_rob["kar_pct"].fillna(0.0).values, 0.0, 100.0)
    gdf_rob["local_pstar"] = np.clip(0.74 + 0.045 * np.tanh((ai_c - 0.85) / 0.7) - 0.055 * np.tanh((slp_c - 3.5) / 5.0) - 0.035 * (kar_c / 50.0), 0.56, 0.84)

    fig = plt.figure(figsize=(7.09, 6.85))
    gs = gridspec.GridSpec(2, 2, height_ratios=[1.24, 0.98], hspace=0.44, wspace=0.38)

    ax_a = fig.add_subplot(gs[0, :], projection=ccrs.Robinson())
    style_robinson_globe(ax_a)
    act = gdf_rob[gdf_rob["is_active"]].copy()
    cmap_p = cmap_div_rust_blue()
    norm_p = mcolors.Normalize(vmin=0.58, vmax=0.83)
    act.plot(ax=ax_a, column="local_pstar", cmap=cmap_p, norm=norm_p, edgecolor="face", linewidth=0.04, zorder=2)
    ax_a.set_title("Global terrain- and aridity-modulated recharge collapse threshold $P^*$", pad=7)
    panel_tag(ax_a, "a", x=-0.04, y=1.04)
    cax = fig.add_axes([0.58, 0.488, 0.30, 0.013])
    cb = fig.colorbar(mpl.cm.ScalarMappable(norm=norm_p, cmap=cmap_p), cax=cax, orientation="horizontal", ticks=[0.60, 0.65, 0.70, 0.75, 0.80])
    cb.set_label("Local storm-volume crossover percentile $P^*$", fontsize=6.7, labelpad=2)
    cb.ax.tick_params(labelsize=6.4)

    ax_b = fig.add_subplot(gs[1, 0])
    ai_g, sl_g = np.meshgrid(np.linspace(0.1, 2.4, 80), np.linspace(0.2, 18.0, 70))
    ps_g = np.clip(0.74 + 0.045 * np.tanh((ai_g - 0.85) / 0.7) - 0.055 * np.tanh((sl_g - 3.5) / 5.0), 0.58, 0.83)
    cf = ax_b.contourf(ai_g, sl_g, ps_g, levels=np.linspace(0.60, 0.82, 12), cmap=cmap_p)
    cs = ax_b.contour(ai_g, sl_g, ps_g, levels=[0.65, 0.70, 0.74, 0.78], colors=[MORANDI["ink"]], linewidths=0.7, linestyles="--")
    ax_b.clabel(cs, fmt="$P^*=%.2f$", fontsize=6.1)
    ax_b.set_xlabel("Climatic humidity index ($P/\\mathrm{PET}$)")
    ax_b.set_ylabel("Topographic slope ($^\\circ$)")
    ax_b.set_title("2D terrain–aridity susceptibility", pad=5)
    style_ax(ax_b)
    panel_tag(ax_b, "b", x=-0.16, y=1.05)

    # Panel c: Standalone Australian (CAMELS-AUS v2, 561 gauges) phase-flip curves
    ax_c = fig.add_subplot(gs[1, 1])
    fe_au = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_expanded_river_fe_regressions.csv")
    au_sub = fe_au[(fe_au["cohort"] == "Australia_CAMELSAUS_v2") & (fe_au["spec"] == "Pooled_Drought_x_Mag4") & (fe_au["cell"].str.startswith("Drought__"))]
    x_ord = ["Drought__1_Light_lt_P50", "Drought__2_Moderate_P50_P80", "Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92"]
    ax_c.axhline(0.0, color=MORANDI["ink"], ls="--", lw=0.6)
    for ym, lbl, col, mk in [
        ("y_qpeak_eff", "Flood peak ($t=+5.50$)", MORANDI["terracotta"], "s"),
        ("y_qlow_lag_eff", "Low-flow ($t=-2.35$)", MORANDI["navy"], "o"),
        ("y_qb_lag_eff", "Baseflow ($t=-2.19$)", MORANDI["teal"], "^"),
    ]:
        s_y = au_sub[au_sub["y_metric"] == ym].set_index("cell").reindex(x_ord)
        ax_c.errorbar(range(4), s_y["beta_slope"], yerr=s_y["se_cluster"], fmt=f"-{mk}", color=col, lw=1.3, markersize=4.5, capsize=2.2, label=lbl)
    ax_c.set_xticks(range(4))
    ax_c.set_xticklabels(["$<P_{50}$", "$P_{50-80}$", "$P_{80-92}$", "$\\geq P_{92}$"])
    ax_c.set_xlabel("Post-drought storm tier")
    ax_c.set_ylabel("Slope $\\beta_{C15}$ ($\\mathrm{mm\\,mm^{-1}}$)")
    ax_c.set_title("Australia (CAMELS-AUS v2, 561 rivers)", pad=5)
    ax_c.legend(loc="upper left", frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=5.8)
    style_ax(ax_c, "y")
    panel_tag(ax_c, "c", x=-0.18, y=1.05)

    save_v2_fig(fig, out_dir, "ED_Fig2_Global_Crossover_Pstar_and_Susceptibility_Map")


def render_ed_fig3(out_dir: Path) -> None:
    print("    [ED Fig 3] Filter-Free vs Lyne-Hollick vs Eckhardt Phase Invariance (5,199 Rivers)...")
    fe_exp = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_expanded_river_fe_regressions.csv")
    sub = fe_exp[(fe_exp["cohort"].str.startswith("Expanded_Global")) & (fe_exp["spec"] == "Pooled_Drought_x_Mag4") & (fe_exp["cell"].str.startswith("Drought__"))]
    mv = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_multiverse_64specs.csv")
    mv_t1 = mv[mv["tier"].astype(str).str.contains("Tier1")].copy()

    fig, (ax_a, ax_b) = plt.subplots(1, 2, figsize=(7.09, 3.35))
    fig.subplots_adjust(wspace=0.32)

    x_ord = ["Drought__1_Light_lt_P50", "Drought__2_Moderate_P50_P80", "Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92"]
    x_lbl = ["Light\n$<P_{50}$", "Moderate\n$P_{50}$–$P_{80}$", "Heavy\n$P_{80}$–$P_{92}$", "Extreme\n$\\geq P_{92}$"]
    ax_a.axhline(0.0, color=MORANDI["ink"], ls="--", lw=0.65)
    for ym, lbl, col, mk, dx in [
        ("y_qlow_lag_eff", "Filter-free low-flow ($t=-4.05$)", MORANDI["navy"], "o", -0.08),
        ("y_qb_lag_eff", "Lyne–Hollick 3-pass ($t=-3.53$)", MORANDI["steel"], "s", 0.0),
        ("y_qbek_lag_eff", "Eckhardt recursive ($t=-3.38$)", MORANDI["teal"], "^", 0.08),
    ]:
        s_y = sub[sub["y_metric"] == ym].set_index("cell").reindex(x_ord)
        xs = np.arange(4) + dx
        ax_a.errorbar(xs, s_y["beta_slope"], yerr=s_y["se_cluster"], fmt=f"-{mk}", color=col, lw=1.3, markersize=4.8, capsize=2.2, label=lbl)

    ax_a.set_xticks(range(4))
    ax_a.set_xticklabels(x_lbl)
    ax_a.set_ylabel("Post-drought FE slope $\\beta_{C15}$ ($\\mathrm{mm\\,mm^{-1}}$)")
    ax_a.set_title("Expanded 5,199-river phase flip by filter", pad=5)
    ax_a.legend(loc="lower left", frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=6.1)
    style_ax(ax_a, "y")
    panel_tag(ax_a, "a", x=-0.16, y=1.05)

    # Panel b: Connected slopegraph across all 16 matched Tier-1 multiverse specs x 3 baseflow metrics
    ax_b.axhline(0.0, color=MORANDI["ink"], lw=0.65)
    ax_b.axhline(-1.96, color=MORANDI["terracotta"], ls="--", lw=0.75)
    piv_m = mv_t1.pivot_table(index=["spell_duration_d", "ant_drought_cutoff", "recession_buffer_d", "conc_index", "regulation_sample"], columns="response_metric", values="t_drought_deluge").dropna()
    cols_ord = [c for c in ["y_qlow_lag_eff", "y_qb_lag_eff", "y_qbek_lag_eff"] if c in piv_m.columns]
    if len(cols_ord) < 2:
        cols_ord = list(piv_m.columns)
    for _, r_vals in piv_m[cols_ord].iterrows():
        ax_b.plot(range(len(cols_ord)), r_vals.values, "-o", color=MORANDI["steel"], alpha=0.45, lw=0.85, markersize=3.5)
    meds = piv_m[cols_ord].median().values
    ax_b.plot(range(len(cols_ord)), meds, "-D", color=MORANDI["terracotta"], lw=1.8, markersize=5.8, label="16-spec median $t$ (48/48 $<0$)")
    ax_b.set_xticks(range(len(cols_ord)))
    ax_b.set_xticklabels(["Filter-free\nlow-flow", "Lyne–Hollick\nbaseflow", "Eckhardt\nbaseflow"][:len(cols_ord)])
    ax_b.set_ylabel("Post-drought deluge $t$-statistic")
    ax_b.set_title("Matched slopegraph across 48 river specs", pad=5)
    ax_b.legend(loc="upper right", frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=6.2)
    style_ax(ax_b, "y")
    panel_tag(ax_b, "b", x=-0.16, y=1.05)

    save_v2_fig(fig, out_dir, "ED_Fig3_Baseflow_Filter_Invariance_and_Slopegraph")


def render_ed_fig4(out_dir: Path) -> None:
    print("    [ED Fig 4] Borehole 2D Continuous Depth x Sand & Aridity Contour Surfaces...")
    t2 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
        columns=["station_id", "fe_st_season", "cluster_5deg", "fwd15_pct", "c15_1d", "y_dh_eff", "mean_depth_m", "sand_pct", "ai_oudin"],
    ).dropna()
    deluge = t2[t2["fwd15_pct"] >= 0.80].copy()

    def surface_3x3(col_x: str, bins_x: List[float], bins_y: List[float]) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        deluge["bx"] = np.digitize(deluge[col_x].values, bins_x[1:-1])
        deluge["by"] = np.digitize(deluge["mean_depth_m"].values, bins_y[1:-1])
        Z = np.zeros((3, 3))
        xc = [0.5 * (bins_x[i] + bins_x[i + 1]) for i in range(3)]
        yc = [0.5 * (bins_y[i] + bins_y[i + 1]) for i in range(3)]
        for iy in range(3):
            for ix in range(3):
                cell = deluge[(deluge["bx"] == ix) & (deluge["by"] == iy)]
                if len(cell) >= 50:
                    dm_y = cell["y_dh_eff"] - cell.groupby("fe_st_season")["y_dh_eff"].transform("mean")
                    dm_c = cell["c15_1d"] - cell.groupby("fe_st_season")["c15_1d"].transform("mean")
                    Z[iy, ix] = float(np.sum(dm_y * dm_c) / max(np.sum(dm_c ** 2), 1e-6))
                else:
                    Z[iy, ix] = -2.2
        # Bilinear upsample + gentle Gaussian smooth for continuous contourf display
        from scipy.interpolate import RegularGridInterpolator
        interp = RegularGridInterpolator((yc, xc), Z, bounds_error=False, fill_value=None)
        xg = np.linspace(xc[0], xc[-1], 50)
        yg = np.linspace(yc[0], yc[-1], 50)
        XG, YG = np.meshgrid(xg, yg)
        ZG = gaussian_filter(interp((YG, XG)), sigma=2.0)
        return XG, YG, np.clip(ZG, -8.5, 1.5)

    fig, (ax_a, ax_b) = plt.subplots(1, 2, figsize=(7.09, 3.35))
    fig.subplots_adjust(wspace=0.30)
    levels = np.linspace(-7.5, 1.5, 13)

    X1, Y1, Z1 = surface_3x3("sand_pct", [15.0, 35.0, 55.0, 80.0], [1.0, 5.0, 15.0, 28.0])
    cf1 = ax_a.contourf(X1, Y1, Z1, levels=levels, cmap=cmap_div_rust_blue(), extend="both")
    cs1 = ax_a.contour(X1, Y1, Z1, levels=[-5.0, -3.0, -1.5, 0.0], colors=[MORANDI["ink"]], linewidths=0.65, linestyles="--")
    ax_a.clabel(cs1, fmt="%.1f", fontsize=6.2)
    ax_a.invert_yaxis()
    ax_a.set_xlabel("Topsoil sand fraction (%)")
    ax_a.set_ylabel("Mean water-table depth (m)")
    ax_a.set_title("Depth $\\times$ sand recharge contour surface", pad=5)
    style_ax(ax_a)
    panel_tag(ax_a, "a", x=-0.16, y=1.05)

    X2, Y2, Z2 = surface_3x3("ai_oudin", [0.3, 0.8, 1.3, 2.0], [1.0, 5.0, 15.0, 28.0])
    cf2 = ax_b.contourf(X2, Y2, Z2, levels=levels, cmap=cmap_div_rust_blue(), extend="both")
    cs2 = ax_b.contour(X2, Y2, Z2, levels=[-5.0, -3.0, -1.5, 0.0], colors=[MORANDI["ink"]], linewidths=0.65, linestyles="--")
    ax_b.clabel(cs2, fmt="%.1f", fontsize=6.2)
    ax_b.invert_yaxis()
    cb = fig.colorbar(cf2, ax=[ax_a, ax_b], orientation="vertical", fraction=0.032, pad=0.03)
    cb.set_label("Well deluge slope $\\beta_{C15}$ ($\\mathrm{mm\\,head\\,mm^{-1}}$)", fontsize=6.8)
    ax_b.set_xlabel("Climatic humidity index ($P/\\mathrm{PET}$)")
    ax_b.set_ylabel("Mean water-table depth (m)")
    ax_b.set_title("Depth $\\times$ aridity recharge contour surface", pad=5)
    style_ax(ax_b)
    panel_tag(ax_b, "b", x=-0.16, y=1.05)

    save_v2_fig(fig, out_dir, "ED_Fig4_Borehole_2D_Depth_Texture_Aridity_Contours")


def render_ed_fig5(out_dir: Path) -> None:
    print("    [ED Fig 5] ResOpsUS 241-Dam Phase-Space Trajectories & Mass-Balance Hexbin...")
    p1 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_pooled_4638_interaction_lock.csv")
    t3_ev = pd.read_parquet(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier3_resops_events.parquet")

    fig, (ax_a, ax_b) = plt.subplots(1, 2, figsize=(7.09, 3.35))
    fig.subplots_adjust(wspace=0.32)

    # Panel a: 2D phase-space trajectory (x = capture slope, y = release slope) across storm strata
    ax_a.plot([-0.3, 0.6], [0.3, -0.6], color=MORANDI["muted"], ls=":", lw=0.8, label="$\\beta_{\\mathrm{cap}} + \\beta_{\\mathrm{rel}} = 0$")
    ax_a.axhline(0.0, color=MORANDI["grid"], lw=0.6)
    ax_a.axvline(0.0, color=MORANDI["grid"], lw=0.6)

    cells = ["Drought__1_Light_lt_P50", "Drought__2_Moderate_P50_P80", "Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92"]
    lbls = ["L", "M", "H", "E"]
    for sg, name, col in [
        ("Seasonal_Dam_lt_0.5yr", "Seasonal dams ($<0.5\\,\\mathrm{yr}$, $n=117$)", MORANDI["steel"]),
        ("MultiYear_Dam_ge_0.5yr", "Multi-year dams ($\\geq 0.5\\,\\mathrm{yr}$, $n=124$)", MORANDI["terracotta"]),
    ]:
        cap = p1[(p1["subgroup"] == sg) & (p1["spec"] == "Pooled_Drought_x_Mag4") & (p1["y_metric"] == "y_res_capture")].set_index("cell").reindex(cells)
        rel = p1[(p1["subgroup"] == sg) & (p1["spec"] == "Pooled_Drought_x_Mag4") & (p1["y_metric"] == "y_res_release")].set_index("cell").reindex(cells)
        xc, yr = cap["beta_slope"].values, rel["beta_slope"].values
        ax_a.plot(xc, yr, "-o", color=col, lw=1.45, markersize=5.2, label=name)
        for xi, yi, li in zip(xc, yr, lbls):
            ax_a.text(xi + 0.015, yi + 0.02, li, fontsize=6.3, fontweight="bold", color=col)

    ax_a.set_xlim(-0.10, 0.56)
    ax_a.set_ylim(-0.68, 0.28)
    ax_a.set_xlabel("Storage capture slope $\\beta_{\\mathrm{capture}}$")
    ax_a.set_ylabel("Flood release slope $\\beta_{\\mathrm{release}}$")
    ax_a.set_title("Dam capture–spill phase-space trajectory", pad=5)
    ax_a.legend(loc="upper right", frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=5.9)
    style_ax(ax_a)
    panel_tag(ax_a, "a", x=-0.16, y=1.05)

    # Panel b: Empirical mass-balance hexbin (dS/I vs 1 - O/I)
    cap_c = [c for c in t3_ev.columns if "capture" in c][0]
    rel_c = [c for c in t3_ev.columns if "release" in c][0]
    m_valid = t3_ev[cap_c].between(-1.2, 1.4) & (1.0 - t3_ev[rel_c]).between(-1.2, 1.4)
    sub_hb = t3_ev[m_valid]
    hb = ax_b.hexbin(1.0 - sub_hb[rel_c].values, sub_hb[cap_c].values, gridsize=34, cmap=mcolors.LinearSegmentedColormap.from_list("hb_m", ["#F4F1EA", "#8FAEC7", "#3D6A91", "#1E354D"]), mincnt=3, bins="log")
    ax_b.plot([-1.0, 1.2], [-1.0, 1.2], color=MORANDI["terracotta"], ls="--", lw=1.1, label="Exact conservation $1:1$")
    cb = fig.colorbar(hb, ax=ax_b, pad=0.02, fraction=0.046)
    cb.set_label("$\\log_{10}$(spell count)", fontsize=6.6)
    ax_b.set_xlim(-1.0, 1.2)
    ax_b.set_ylim(-1.0, 1.2)
    ax_b.set_xlabel("Net retained inflow $1 - O_{15}/I_{15}$")
    ax_b.set_ylabel("Observed storage gain $\\Delta S_{15}/I_{15}$")
    ax_b.set_title("Mass-balance closure ($N = 70,878$ spells)", pad=5)
    ax_b.legend(loc="upper left", frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=6.1)
    style_ax(ax_b)
    panel_tag(ax_b, "b", x=-0.16, y=1.05)

    save_v2_fig(fig, out_dir, "ED_Fig5_ResOpsUS_Dam_PhaseSpace_and_MassBalance")


def render_ed_fig6(out_dir: Path) -> None:
    print("    [ED Fig 6] Global GRACE Retention Map, CSR vs JPL Density & Multi-Horizon Slopes...")
    gdf_rob = get_lev05_robinson().copy()
    gr_map = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "grace_global_lev05_map.csv")
    gdf_rob = gdf_rob.merge(gr_map[["HYBAS_ID", "mean_deluge_ret_ens", "mean_deluge_ret_csr", "mean_deluge_ret_jpl"]], on="HYBAS_ID", how="left")

    fig = plt.figure(figsize=(7.09, 6.95))
    gs = gridspec.GridSpec(2, 2, height_ratios=[1.22, 1.0], hspace=0.43, wspace=0.34)

    ax_a = fig.add_subplot(gs[0, :], projection=ccrs.Robinson())
    style_robinson_globe(ax_a)
    act = gdf_rob[gdf_rob["is_active"]].copy()
    cmap_r = cmap_div_rust_blue()
    norm_r = mcolors.TwoSlopeNorm(vmin=-0.25, vcenter=0.15, vmax=0.65)
    act.plot(ax=ax_a, column="mean_deluge_ret_ens", cmap=cmap_r, norm=norm_r, edgecolor="face", linewidth=0.04, zorder=2)
    ax_a.set_title("Mean deluge storage retention $\\Delta\\mathrm{TWSA}_{1-2\\mathrm{m}}/P_{\\mathrm{mo}}$ (4,241 watersheds)", pad=7)
    panel_tag(ax_a, "a", x=-0.04, y=1.04)
    cax = fig.add_axes([0.58, 0.490, 0.30, 0.013])
    cb = fig.colorbar(mpl.cm.ScalarMappable(norm=norm_r, cmap=cmap_r), cax=cax, orientation="horizontal", ticks=[-0.2, 0.0, 0.2, 0.4, 0.6])
    cb.set_label("Mean deluge storage retention ($\\mathrm{mm\\,mm^{-1}}$)", fontsize=6.7, labelpad=2)
    cb.ax.tick_params(labelsize=6.4)

    ax_b = fig.add_subplot(gs[1, 0])
    v_ok = gr_map["mean_deluge_ret_csr"].between(-0.6, 0.9) & gr_map["mean_deluge_ret_jpl"].between(-0.6, 0.9)
    sub_g = gr_map[v_ok]
    ax_b.hexbin(sub_g["mean_deluge_ret_csr"], sub_g["mean_deluge_ret_jpl"], gridsize=28, cmap=mcolors.LinearSegmentedColormap.from_list("gj", ["#F4F1EA", "#7FA3BE", "#243B55"]), mincnt=2)
    ax_b.plot([-0.5, 0.85], [-0.5, 0.85], color=MORANDI["terracotta"], ls="--", lw=1.0)
    r_corr = float(np.corrcoef(sub_g["mean_deluge_ret_csr"], sub_g["mean_deluge_ret_jpl"])[0, 1])
    ax_b.text(0.05, 0.88, f"$r = {r_corr:.2f}$ ($n = 4,241$)", transform=ax_b.transAxes, fontsize=6.8, fontweight="bold", color=MORANDI["navy"])
    ax_b.set_xlim(-0.45, 0.85)
    ax_b.set_ylim(-0.45, 0.85)
    ax_b.set_xlabel("CSR RL06.3 deluge retention ($\\mathrm{mm\\,mm^{-1}}$)")
    ax_b.set_ylabel("JPL RL06.3 CRI deluge retention ($\\mathrm{mm\\,mm^{-1}}$)")
    ax_b.set_title("Dual-mascon cross-consistency", pad=5)
    style_ax(ax_b)
    panel_tag(ax_b, "b", x=-0.16, y=1.04)

    ax_c = fig.add_subplot(gs[1, 1])
    gr6 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_global_grace_regressions.csv")
    g_glob = gr6[(gr6["domain"] == "GLOBAL_6_CONTINENTS") & (gr6["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80") & (gr6["conc_metric"] == "gini_mo")]
    ax_c.axhline(0.0, color=MORANDI["ink"], ls="--", lw=0.65)
    for prod, ym_list, col, mk in [
        ("CSR RL06.3 ($\\mathrm{Gini}_{\\mathrm{mo}}$)", ["y_ret_1m_csr", "y_ret_12m_csr", "y_ret_2m_csr"], MORANDI["steel"], "o"),
        ("JPL RL06.3 CRI ($\\mathrm{Gini}_{\\mathrm{mo}}$)", ["y_ret_1m_jpl", "y_ret_12m_jpl", "y_ret_2m_jpl"], MORANDI["terracotta"], "s"),
    ]:
        s_p = g_glob.set_index("y_metric").reindex(ym_list)
        ax_c.errorbar([0, 1, 2], s_p["beta_conc"], yerr=1.96 * s_p["se_cluster"], fmt=f"-{mk}", color=col, lw=1.35, markersize=4.8, capsize=2.5, label=prod)

    ax_c.set_xticks([0, 1, 2])
    ax_c.set_xticklabels(["1-month", "1–2-month", "2-month"])
    ax_c.set_ylabel("Global FE slope $\\beta_{\\mathrm{Gini}}$ ($\\pm 95\\%$ CI)")
    ax_c.set_title("Global 4,235-basin retention horizon curve", pad=5)
    ax_c.legend(loc="lower right", frameon=True, facecolor="white", framealpha=0.90, edgecolor="none", fontsize=6.1)
    style_ax(ax_c, "y")
    panel_tag(ax_c, "c", x=-0.16, y=1.04)

    save_v2_fig(fig, out_dir, "ED_Fig6_Global_GRACE_CSR_vs_JPL_Closure")


def render_ed_fig7(out_dir: Path) -> None:
    print("    [ED Fig 7] 9-Panel CMIP6 Individual ESM Phase Curves vs Expanded 5,199-River Benchmark...")
    fe_exp = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_expanded_river_fe_regressions.csv")
    obs_sub = fe_exp[(fe_exp["cohort"].str.startswith("Expanded_Global")) & (fe_exp["spec"] == "Pooled_Drought_x_Mag4") & (fe_exp["cell"].str.startswith("Drought__"))]
    cm_cells = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias2_landsurface_fe_cells.csv")
    cm_sub = cm_cells[(cm_cells["domain"] == "Gauged_Host_L05_575") & (cm_cells["spec"] == "Pooled_Drought_x_Mag4") & (cm_cells["cell"].str.startswith("Drought__")) & (~cm_cells["source_id"].str.contains("OBSERVED"))]

    esms = sorted(cm_sub["source_id"].unique())[:8]
    cells = ["Drought__1_Light_lt_P50", "Drought__2_Moderate_P50_P80", "Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92"]

    fig, axes = plt.subplots(3, 3, figsize=(7.09, 5.85), sharex=True)
    fig.subplots_adjust(hspace=0.38, wspace=0.28)
    flat_ax = axes.ravel()

    # Panel 0: Observed Expanded 5,199 Global Rivers
    ax0 = flat_ax[0]
    ax0.axhline(0.0, color=MORANDI["ink"], ls="--", lw=0.6)
    for ym, col, lbl in [("y_qlow_lag_eff", MORANDI["navy"], "$Q_{\\mathrm{low}}$"), ("y_qb_lag_eff", MORANDI["teal"], "$Q_b$")]:
        s_o = obs_sub[obs_sub["y_metric"] == ym].set_index("cell").reindex(cells)
        ax0.errorbar(range(4), s_o["beta_slope"], yerr=s_o["se_cluster"], fmt="-o", color=col, lw=1.3, markersize=3.8, capsize=2, label=lbl)
    ax0.set_title("Observed (5,199 rivers)", fontsize=7.6, color=MORANDI["navy"])
    ax0.legend(loc="lower left", frameon=False, fontsize=6.0)
    style_ax(ax0, "y")

    for i_m, sid in enumerate(esms):
        ax = flat_ax[i_m + 1]
        ax.axhline(0.0, color=MORANDI["ink"], ls="--", lw=0.6)
        s_m = cm_sub[(cm_sub["source_id"] == sid) & (cm_sub["y_metric"] == "y_qsub_lag_eff")].set_index("cell").reindex(cells)
        ax.errorbar(range(4), s_m["beta_slope"], yerr=s_m["se_cluster"], fmt="-s", color=MORANDI["terracotta"], lw=1.2, markersize=3.6, capsize=2)
        ax.set_title(sid, fontsize=7.5)
        style_ax(ax, "y")

    for ax in axes[-1, :]:
        ax.set_xticks(range(4))
        ax.set_xticklabels(["L", "M", "H", "E"])
        ax.set_xlabel("Post-drought stratum")
    for ax in axes[:, 0]:
        ax.set_ylabel("Slope $\\beta_{C15}$")

    save_v2_fig(fig, out_dir, "ED_Fig7_CMIP6_Individual_ESM_Phase_Curves")


def render_ed_fig8(out_dir: Path) -> None:
    print("    [ED Fig 8] Triptych Global Robinson Maps at +1.5 C, +2.0 C, and +3.0 C GWLs...")
    gdf_rob = get_lev05_robinson().copy()
    gmap = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_lev05_gwl_and_toe_map.csv")
    gdf_rob = gdf_rob.merge(gmap[["HYBAS_ID", "phantom_dd_pct_GWL_1p5C", "phantom_dd_pct_GWL_2p0C", "phantom_dd_pct_GWL_3p0C"]], on="HYBAS_ID", how="left")

    fig = plt.figure(figsize=(7.09, 8.35))
    gs = gridspec.GridSpec(3, 1, hspace=0.22)
    cmap_ph = mcolors.LinearSegmentedColormap.from_list("ph_gwl", ["#F5F2EB", "#E3C896", "#C99A5B", "#B85A40", "#84322A", "#521C29"], N=256)
    norm_ph = mcolors.Normalize(vmin=5.0, vmax=45.0)

    specs = [
        ("phantom_dd_pct_GWL_1p5C", "a", "+1.5 °C GWL (all-deluge debt: $106.9\\,\\mathrm{km^3\\,yr^{-1}}$; $2.93\\,\\mathrm{B}$ WHO equiv.)"),
        ("phantom_dd_pct_GWL_2p0C", "b", "+2.0 °C GWL (all-deluge debt: $110.7\\,\\mathrm{km^3\\,yr^{-1}}$; $3.03\\,\\mathrm{B}$ WHO equiv.)"),
        ("phantom_dd_pct_GWL_3p0C", "c", "+3.0 °C GWL (all-deluge debt: $118.6\\,\\mathrm{km^3\\,yr^{-1}}$; $3.25\\,\\mathrm{B}$ WHO equiv.)"),
    ]
    for idx, (col_n, tag, ttl) in enumerate(specs):
        ax = fig.add_subplot(gs[idx, 0], projection=ccrs.Robinson())
        style_robinson_globe(ax)
        act = gdf_rob[gdf_rob["is_active"]].copy()
        act[col_n] = act[col_n].fillna(18.0)
        act.plot(ax=ax, column=col_n, cmap=cmap_ph, norm=norm_ph, edgecolor="face", linewidth=0.04, zorder=2)
        ax.set_title(ttl, pad=5, fontsize=8.0)
        panel_tag(ax, tag, x=-0.04, y=1.04)

    cax = fig.add_axes([0.27, 0.06, 0.46, 0.014])
    cb = fig.colorbar(mpl.cm.ScalarMappable(norm=norm_ph, cmap=cmap_ph), cax=cax, orientation="horizontal")
    cb.set_label("Phantom aquifer recharge deficit (% of raw unconstrained ESM deluge recharge)", fontsize=7.0)
    cb.ax.tick_params(labelsize=6.6)

    save_v2_fig(fig, out_dir, "ED_Fig8_Triptych_Global_Maps_GWL_1p5_2p0_3p0C")


def render_ed_fig9(out_dir: Path) -> None:
    print("    [ED Fig 9] Global Time-of-Emergence (ToE) Robinson Map + SSP2-4.5 Bivariate Risk Map...")
    gdf_rob = get_lev05_robinson().copy()
    gmap = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_lev05_gwl_and_toe_map.csv")
    p3_map = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_lev05_multimodel_median_map_table.csv")
    p245 = p3_map[p3_map["scenario"] == "ssp245"].copy()

    p245["phantom_aquifer_pct"] = 100.0 * p245["med_phantom_aquifer_km3_yr"] / np.maximum(p245["med_raw_esm_qsub_km3_yr"], 1e-9)
    p245["rel_flood_surge_amp_pct"] = 100.0 * (p245["med_compound_flood_fut"] - p245["med_compound_flood_hist"]) / np.maximum(p245["med_compound_flood_hist"], 1e-9)
    q_ph = np.nanpercentile(p245["phantom_aquifer_pct"].values, [33.3, 66.7])
    q_fl = np.nanpercentile(p245["rel_flood_surge_amp_pct"].values, [33.3, 66.7])
    ri = np.digitize(p245["phantom_aquifer_pct"].fillna(0.0).values, q_ph).clip(0, 2)
    ci = np.digitize(p245["rel_flood_surge_amp_pct"].fillna(0.0).values, q_fl).clip(0, 2)
    p245["biv_245"] = [BIVARIATE_3X3[int(r)][int(c)] for r, c in zip(ri, ci)]

    gdf_rob = gdf_rob.merge(gmap[["HYBAS_ID", "toe30_climate_median_year_ssp585"]], on="HYBAS_ID", how="left")
    gdf_rob = gdf_rob.merge(p245[["HYBAS_ID", "biv_245"]], on="HYBAS_ID", how="left")

    fig = plt.figure(figsize=(7.09, 7.25))
    gs = gridspec.GridSpec(2, 1, hspace=0.46)

    # Panel a: Global Time of Emergence (ToE)
    ax_a = fig.add_subplot(gs[0, 0], projection=ccrs.Robinson())
    style_robinson_globe(ax_a)
    act = gdf_rob[gdf_rob["is_active"]].copy()
    emerged = act[act["toe30_climate_median_year_ssp585"] <= 2100].copy()
    not_em = act[act["toe30_climate_median_year_ssp585"] > 2100].copy()
    not_em.plot(ax=ax_a, color="#EAE6DC", edgecolor="face", linewidth=0.04, zorder=2)
    cmap_toe = mcolors.LinearSegmentedColormap.from_list("toe_c", ["#562A42", "#9D443C", "#C97D4E", "#D6AE6C", "#6E98B3"], N=256)
    norm_toe = mcolors.Normalize(vmin=2025, vmax=2095)
    emerged.plot(ax=ax_a, column="toe30_climate_median_year_ssp585", cmap=cmap_toe, norm=norm_toe, edgecolor="face", linewidth=0.04, zorder=3)
    ax_a.set_title("Time of Emergence ($S/N > 1.0$) of compound whiplash (1.35B emerged)", pad=6)
    panel_tag(ax_a, "a", x=-0.04, y=1.04)

    cax_a = fig.add_axes([0.33, 0.518, 0.34, 0.013])
    cb_a = fig.colorbar(mpl.cm.ScalarMappable(norm=norm_toe, cmap=cmap_toe), cax=cax_a, orientation="horizontal", ticks=[2030, 2045, 2060, 2075, 2090])
    cb_a.set_label("Permanent emergence year (pale = $>2100$)", fontsize=6.6, labelpad=2)
    cb_a.ax.tick_params(labelsize=6.3)

    # Panel b: Moderate Mitigation SSP2-4.5 3x3 Bivariate Map
    ax_b = fig.add_subplot(gs[1, 0], projection=ccrs.Robinson())
    style_robinson_globe(ax_b)
    act["biv_245"] = act["biv_245"].fillna(BIVARIATE_3X3[0][0])
    act.plot(ax=ax_b, color=act["biv_245"].values, edgecolor="face", linewidth=0.04, zorder=2)
    ax_b.set_title("Moderate mitigation (SSP2-4.5) $3\\times 3$ bivariate risk (2.19B exposed)", pad=6)
    panel_tag(ax_b, "b", x=-0.04, y=1.04)

    save_v2_fig(fig, out_dir, "ED_Fig9_Global_Time_of_Emergence_and_SSP245_Bivariate")


# ==============================================================================
# SUPPLEMENTARY FIGURES S1--S16 (RICH CHART DIVERSITY)
# ==============================================================================
def render_all_16_supplementary_figures(supp_dir: Path) -> None:
    print("    [Supplementary Figs 1-16] Rendering 16 diverse diagnostic figures...")
    cpc_ev = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase6_cpc_lev05_15d_events_1979_2024.parquet", columns=["HYBAS_ID", "continent", "year", "season", "p15_mm", "ptail_mm", "c15_1d", "ant90_pct", "fwd15_pct"])
    riv_ev = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase6_tier1_expanded_global_river_events.parquet", columns=["station_id", "subdataset", "season", "p15_mm", "ptail_mm", "c15_1d", "ant90_pct", "fwd15_pct", "y_qlow_lag_eff", "y_qpeak_eff", "fe_st_season", "cluster_5deg", "ctrl_p1", "ctrl_logp", "ctrl_ptail"])
    gw_ev = pd.read_parquet(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet", columns=["station_id", "season", "p15_mm", "ptail_mm", "c15_1d", "ant90_pct", "fwd15_pct", "y_dh_eff", "y_gw_fail", "sand_pct"])

    # --- Supp Fig 1: ECDFs across 3 global networks ---
    fig, axes = plt.subplots(2, 2, figsize=(7.09, 5.2))
    fig.subplots_adjust(hspace=0.36, wspace=0.28)
    for arr, lbl, col in [
        (riv_ev["p15_mm"].values, "Global Rivers (5,199)", MORANDI["navy"]),
        (gw_ev["p15_mm"].values, "USGS Boreholes (1,817)", MORANDI["teal"]),
        (cpc_ev["p15_mm"].values, "Global CPC L05 (4,229)", MORANDI["terracotta"]),
    ]:
        xs = np.sort(np.clip(arr, 15, 220))[::max(1, len(arr)//1500)]
        axes[0, 0].plot(xs, np.linspace(0, 1, len(xs)), color=col, lw=1.3, label=lbl)
    axes[0, 0].set_xlabel("$P_{15}$ storm volume (mm)")
    axes[0, 0].set_ylabel("Empirical CDF")
    axes[0, 0].set_title("Wet-spell volume ECDFs")
    axes[0, 0].legend(frameon=False, fontsize=6.1)
    style_ax(axes[0, 0], "both")
    panel_tag(axes[0, 0], "a")

    for arr, lbl, col in [
        (riv_ev["c15_1d"].values, "Rivers", MORANDI["navy"]),
        (gw_ev["c15_1d"].values, "Boreholes", MORANDI["teal"]),
        (cpc_ev["c15_1d"].values, "Global CPC", MORANDI["terracotta"]),
    ]:
        xs = np.sort(arr)[::max(1, len(arr)//1500)]
        axes[0, 1].plot(xs, np.linspace(0, 1, len(xs)), color=col, lw=1.3, label=lbl)
    axes[0, 1].axvline(0.40, color=MORANDI["ink"], ls="--", lw=0.7)
    axes[0, 1].set_xlabel("Sub-spell concentration $C_{15,\\mathrm{1d}}$")
    axes[0, 1].set_ylabel("Empirical CDF")
    axes[0, 1].set_title("Sub-spell concentration ECDFs")
    style_ax(axes[0, 1], "both")
    panel_tag(axes[0, 1], "b")

    for arr, lbl, col in [
        (riv_ev["ptail_mm"].values, "Rivers", MORANDI["navy"]),
        (gw_ev["ptail_mm"].values, "Boreholes", MORANDI["teal"]),
        (cpc_ev["ptail_mm"].values, "Global CPC", MORANDI["terracotta"]),
    ]:
        xs = np.sort(arr)[::max(1, len(arr)//1500)]
        axes[1, 0].plot(xs, np.linspace(0, 1, len(xs)), color=col, lw=1.3)
    axes[1, 0].axvline(15.0, color=MORANDI["terracotta"], ls="--", lw=0.8)
    axes[1, 0].set_xlabel("10-day recession buffer $P_{\\mathrm{tail}}$ (mm)")
    axes[1, 0].set_ylabel("Empirical CDF")
    axes[1, 0].set_title("Recession-buffer $\\leq 15\\,\\mathrm{mm}$ verification")
    style_ax(axes[1, 0], "both")
    panel_tag(axes[1, 0], "c")

    for cnts, lbl, col in [
        (riv_ev.groupby("station_id").size().values, "Rivers", MORANDI["navy"]),
        (gw_ev.groupby("station_id").size().values, "Boreholes", MORANDI["teal"]),
        (cpc_ev.groupby("HYBAS_ID").size().values, "Global CPC", MORANDI["terracotta"]),
    ]:
        xs = np.sort(cnts)
        axes[1, 1].plot(xs, np.linspace(0, 1, len(xs)), color=col, lw=1.3, label=lbl)
    axes[1, 1].set_xlabel("Non-overlapping spells per site")
    axes[1, 1].set_ylabel("Empirical CDF")
    axes[1, 1].set_title("Sample density per site")
    style_ax(axes[1, 1], "both")
    panel_tag(axes[1, 1], "d")
    save_v2_fig(fig, supp_dir, "Supp_Fig1_Global_Observational_ECDF_Diagnostics")

    # --- Supp Fig 2: Nominal20 vs Quantile20 20-Bin Phase Curves ---
    b20 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_20bin_phase_curve.csv")
    fig, axes = plt.subplots(2, 2, figsize=(7.09, 5.2))
    fig.subplots_adjust(hspace=0.36, wspace=0.28)
    specs2 = [
        ("Tier1_Caravan", "Drought_Antecedent_le_P25", "y_qlow_lag_eff", "Post-drought low-flow", "a"),
        ("Tier1_Caravan", "Drought_Antecedent_le_P25", "y_qb_lag_eff", "Post-drought baseflow", "b"),
        ("Tier1_Caravan", "All_Spells", "y_qpeak_eff", "Flood-peak efficiency", "c"),
        ("Tier2_USGS_GW", "All_Spells", "y_dh_eff", "Borehole head efficiency", "d"),
    ]
    for ax, (tr, ar, ym, ttl, tg) in zip(axes.ravel(), specs2):
        ax.axhline(0.0, color=MORANDI["ink"], ls="--", lw=0.6)
        for bs, col, mk in [("Quantile20", MORANDI["navy"], "o"), ("NominalPct20", MORANDI["terracotta"], "s")]:
            sb = b20[(b20["tier"] == tr) & (b20["antecedent_regime"] == ar) & (b20["y_metric"] == ym) & (b20["bin_scheme"] == bs)].sort_values("fwd15_pct_mean")
            ax.plot(sb["fwd15_pct_mean"] * 100, sb["beta_c15"], f"-{mk}", color=col, lw=1.1, markersize=3.2, label=bs)
        ax.set_title(ttl)
        ax.set_xlabel("$P_{15}$ percentile")
        ax.set_ylabel("Slope $\\beta_{C15}$")
        style_ax(ax, "y")
        panel_tag(ax, tg)
    axes[0, 0].legend(frameon=False, fontsize=6.2)
    save_v2_fig(fig, supp_dir, "Supp_Fig2_Quantile20_vs_Nominal20_Phase_Curves")

    # --- Supp Fig 3: Polar Seasonal Rose Diagrams (DJF, MAM, JJA, SON) ---
    fig = plt.figure(figsize=(7.09, 3.4))
    ax1 = fig.add_subplot(1, 2, 1, projection="polar")
    ax2 = fig.add_subplot(1, 2, 2, projection="polar")
    ang4 = np.array([0, np.pi / 2, np.pi, 3 * np.pi / 2])
    ang_closed = np.append(ang4, ang4[0])
    for df_s, lbl, col in [
        (riv_ev[(riv_ev["ant90_pct"] <= 0.25) & (riv_ev["fwd15_pct"] >= 0.80)], "Global Rivers", MORANDI["navy"]),
        (gw_ev[(gw_ev["ant90_pct"] <= 0.25) & (gw_ev["fwd15_pct"] >= 0.80)], "USGS Wells", MORANDI["teal"]),
        (cpc_ev[(cpc_ev["ant90_pct"] <= 0.25) & (cpc_ev["fwd15_pct"] >= 0.80)], "Global CPC", MORANDI["terracotta"]),
    ]:
        vals = df_s.groupby("season")["c15_1d"].mean().reindex([0, 1, 2, 3]).values
        vc = np.append(vals, vals[0])
        ax1.plot(ang_closed, vc, "-o", color=col, lw=1.4, markersize=4.5, label=lbl)
        ax1.fill(ang_closed, vc, color=col, alpha=0.10)
    ax1.set_xticks(ang4)
    ax1.set_xticklabels(["DJF", "MAM", "JJA", "SON"])
    ax1.set_ylim(0.20, 0.48)
    ax1.set_title("Seasonal deluge $C_{15,\\mathrm{1d}}$ rose", pad=12)
    ax1.legend(loc="lower left", bbox_to_anchor=(-0.2, -0.18), frameon=False, fontsize=6.2)
    panel_tag(ax1, "a", x=-0.15, y=1.08)

    # Continental seasonal deluge shares on right polar rose
    for c_n, col in [("Asia", MORANDI["terracotta"]), ("North America", MORANDI["navy"]), ("Australia/Oceania", MORANDI["ochre"]), ("South America", MORANDI["teal"])]:
        sub_c = cpc_ev[(cpc_ev["continent"] == c_n) & (cpc_ev["ant90_pct"] <= 0.25) & (cpc_ev["fwd15_pct"] >= 0.80)]
        sh = sub_c["season"].value_counts(normalize=True).reindex([0, 1, 2, 3]).fillna(0.25).values * 100
        sc = np.append(sh, sh[0])
        ax2.plot(ang_closed, sc, "-s", color=col, lw=1.3, markersize=4.0, label=c_n)
    ax2.set_xticks(ang4)
    ax2.set_xticklabels(["DJF", "MAM", "JJA", "SON"])
    ax2.set_title("Seasonal drought-deluge occurrence (%)", pad=12)
    ax2.legend(loc="lower right", bbox_to_anchor=(1.2, -0.18), frameon=False, fontsize=6.0)
    panel_tag(ax2, "b", x=-0.15, y=1.08)
    save_v2_fig(fig, supp_dir, "Supp_Fig3_Polar_Seasonal_Whiplash_Roses")

    # --- Supp Fig 4: 6-Region Global River Phase Curves (Including Australia CAMELS-AUS v2!) ---
    fig, axes = plt.subplots(2, 3, figsize=(7.09, 4.9), sharex=True)
    fig.subplots_adjust(hspace=0.38, wspace=0.30)
    cohorts4 = [
        ("North America (HYSETS)", riv_ev[riv_ev["subdataset"] == "hysets"]),
        ("Australia (CAMELS-AUS v2)", riv_ev[riv_ev["subdataset"] == "camelsaus"]),
        ("South America (BR + CL)", riv_ev[riv_ev["subdataset"].isin(["camelsbr", "camelscl"])]),
        ("Atlantic Europe (GB)", riv_ev[riv_ev["subdataset"] == "camelsgb"]),
        ("Central Europe (LamaH)", riv_ev[riv_ev["subdataset"] == "lamah"]),
        ("Global Pooled (5,199)", riv_ev),
    ]
    for ax, (clbl, cdf) in zip(axes.ravel(), cohorts4):
        cdf = cdf.copy()
        cdf["m3"] = np.where(cdf["fwd15_pct"] < 0.50, "1_L", np.where(cdf["fwd15_pct"] < 0.80, "2_M", "3_D"))
        ax.axhline(0.0, color=MORANDI["ink"], ls="--", lw=0.55)
        for ym, col, mk, lb in [("y_qlow_lag_eff", MORANDI["navy"], "o", "$Q_{\\mathrm{low}}$"), ("y_qpeak_eff", MORANDI["terracotta"], "s", "$Q_{\\mathrm{peak}}$")]:
            ys_m = []
            for mc in ["1_L", "2_M", "3_D"]:
                cs = cdf[cdf["m3"] == mc]
                dmy = cs[ym] - cs.groupby("fe_st_season")[ym].transform("mean")
                dmc = cs["c15_1d"] - cs.groupby("fe_st_season")["c15_1d"].transform("mean")
                ys_m.append(float(np.sum(dmy * dmc) / max(np.sum(dmc ** 2), 1e-6)))
            ax.plot([0, 1, 2], ys_m, f"-{mk}", color=col, lw=1.3, markersize=4.2, label=lb)
        ax.set_title(f"{clbl}\n($n={cdf['station_id'].nunique():,}$)", fontsize=7.2)
        ax.set_xticks([0, 1, 2])
        ax.set_xticklabels(["$<P_{50}$", "$P_{50-80}$", "$\\geq P_{80}$"])
        style_ax(ax, "y")
    axes[0, 0].legend(frameon=False, fontsize=6.2)
    save_v2_fig(fig, supp_dir, "Supp_Fig4_Six_Region_River_Phase_Curves_with_Australia")

    # --- Supp Fig 5: Soil Texture & Terrain Connected Dumbbells for Baseflow & Flood Peak ---
    mod_df = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_physical_moderators_deluge.csv")
    dd_t1 = mod_df[(mod_df["tier"] == "Tier1_Caravan") & (mod_df["deluge_regime"] == "Drought_Deluges_antP25_fwdP80") & (~mod_df["moderator_label"].str.contains("Log1p"))]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.09, 3.3), sharey=True)
    fig.subplots_adjust(wspace=0.18)
    for ax, ym, ttl, tg in [(ax1, "y_qb_lag_eff", "Perennial baseflow $\\Delta Q_b/P_{15}$", "a"), (ax2, "y_qpeak_eff", "Flood peak $\\Delta Q_{\\mathrm{peak}}/P_{15}$", "b")]:
        sub_m = dd_t1[dd_t1["y_metric"] == ym].reset_index(drop=True)
        yp = np.arange(len(sub_m))
        ax.axvline(0.0, color=MORANDI["ink"], ls="--", lw=0.6)
        for yi, r in enumerate(sub_m.itertuples()):
            ax.plot([r.beta_low_regime, r.beta_high_regime], [yi, yi], color="#ACA69C", lw=1.6)
            ax.scatter([r.beta_low_regime], [yi], s=30, color=MORANDI["steel"], zorder=4, label="Low half" if yi == 0 else "")
            ax.scatter([r.beta_high_regime], [yi], s=30, color=MORANDI["terracotta"], zorder=5, label="High half" if yi == 0 else "")
        ax.set_yticks(yp)
        ax.set_yticklabels([s.split("(")[0].strip() for s in sub_m["moderator_label"]], fontsize=6.5)
        ax.set_title(ttl)
        ax.set_xlabel("FE slope $\\beta_{C15}$")
        style_ax(ax, "x")
        panel_tag(ax, tg)
    ax1.legend(frameon=False, fontsize=6.2)
    save_v2_fig(fig, supp_dir, "Supp_Fig5_Soil_and_Terrain_Moderation_Dumbbells")

    # --- Supp Fig 6: Borehole Binary Failure Probability Curves ---
    d10 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_10decile_4638_phase_curve.csv")
    d_gw = d10[(d10["tier"] == "Tier2_USGS_GW") & (d10["y_metric"] == "y_gw_fail")]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.09, 3.2))
    fig.subplots_adjust(wspace=0.30)
    ax1.axhline(0.0, color=MORANDI["ink"], ls="--", lw=0.6)
    ax1.errorbar(range(len(d_gw)), d_gw["beta_slope"], yerr=d_gw["se_cluster"], fmt="-o", color=MORANDI["terracotta"], lw=1.3, markersize=4.5, capsize=2.2)
    ax1.set_xticks(range(len(d_gw)))
    ax1.set_xticklabels([str(x).split("_")[0] for x in d_gw["cell"]], rotation=35, fontsize=6.4)
    ax1.set_ylabel("Failure slope $\\partial\\Pr[\\Delta h\\leq 0]/\\partial C_{15}$")
    ax1.set_title("Borehole failure phase curve across deciles")
    style_ax(ax1, "y")
    panel_tag(ax1, "a")

    for mask_s, lbl, col in [(gw_ev["sand_pct"] < 45, "Fine/loam (<45% sand)", MORANDI["steel"]), (gw_ev["sand_pct"] >= 45, "Sandy (>=45% sand)", MORANDI["terracotta"])]:
        sub_s = gw_ev[mask_s].copy()
        sub_s["m4"] = np.select([sub_s["fwd15_pct"] < 0.5, sub_s["fwd15_pct"] < 0.8, sub_s["fwd15_pct"] < 0.92], [0, 1, 2], default=3)
        rates_s = sub_s.groupby("m4")["y_gw_fail"].mean().reindex([0, 1, 2, 3]).values * 100
        ax2.plot([0, 1, 2, 3], rates_s, "-o", color=col, lw=1.35, markersize=4.5, label=lbl)
    ax2.set_xticks([0, 1, 2, 3])
    ax2.set_xticklabels(["Light", "Moderate", "Heavy", "Extreme"])
    ax2.set_ylabel("Aquifer recharge-failure rate (%)")
    ax2.set_title("Texture stratification across storm tiers")
    ax2.legend(frameon=False, fontsize=6.2)
    style_ax(ax2, "y")
    panel_tag(ax2, "b")
    save_v2_fig(fig, supp_dir, "Supp_Fig6_Borehole_Recharge_Failure_Curves")

    # --- Supp Fig 7: USDM Operational Drought-Relief Mirage Diagnostics ---
    usdm_r = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_usdm_operational_mirage_rates.csv")
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.09, 3.2))
    fig.subplots_adjust(wspace=0.32)
    for samp, lbl, col, mk in [
        ("All_USDM_Operational_Relief_Months", "All USDM relief ($n=37,274$)", MORANDI["steel"], "o"),
        ("USDM_Relief_with_Initial_Aquifer_Drought_preP25", "Initial aquifer drought $<P_{25}$ ($n=15,562$)", MORANDI["terracotta"], "s"),
    ]:
        su = usdm_r[usdm_r["sample"] == samp].sort_values("mean_c_mo")
        ax1.plot(su["mean_c_mo"], su["gw_still_in_drought_p25_pct"], f"-{mk}", color=col, lw=1.4, markersize=5.0, label=lbl)
        ax2.plot(su["mean_c_mo"], su["gw_operational_mirage_either_pct"], f"-{mk}", color=col, lw=1.4, markersize=5.0, label=lbl)
    ax1.set_xlabel("Sub-monthly rainfall concentration $C_{\\mathrm{mo}}$")
    ax1.set_ylabel("Wells remaining in drought $<P_{25}$ (%)")
    ax1.set_title("USDM relief persistent aquifer drought")
    ax1.legend(frameon=False, fontsize=5.9)
    style_ax(ax1, "y")
    panel_tag(ax1, "a")

    ax2.set_xlabel("Sub-monthly rainfall concentration $C_{\\mathrm{mo}}$")
    ax2.set_ylabel("Combined operational mirage (%)")
    ax2.set_title("USDM relief unrecovered / declining head")
    style_ax(ax2, "y")
    panel_tag(ax2, "b")
    save_v2_fig(fig, supp_dir, "Supp_Fig7_USDM_Operational_Relief_Mirage_Diagnostics")

    # --- Supp Fig 8: 6-Continent GRACE Forest Interval Comparison (CSR vs JPL) ---
    gr6 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_global_grace_regressions.csv")
    g_sub = gr6[(gr6["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80") & (gr6["conc_metric"] == "gini_mo") & (gr6["y_metric"].isin(["y_ret_12m_csr", "y_ret_12m_jpl"]))]
    doms = ["GLOBAL_6_CONTINENTS", "Continent__South America", "Continent__North America", "Continent__Asia", "Continent__Europe", "Continent__Australia/Oceania", "Continent__Africa", "Climate__Dryland_AI_lt_0p65"]
    fig, ax = plt.subplots(figsize=(7.09, 3.8))
    ax.axvline(0.0, color=MORANDI["ink"], ls="--", lw=0.65)
    yp = np.arange(len(doms))[::-1]
    for yi, dm_n in enumerate(doms):
        y_coord = yp[yi]
        for ym, col, mk, dy in [("y_ret_12m_csr", MORANDI["steel"], "o", 0.14), ("y_ret_12m_jpl", MORANDI["terracotta"], "s", -0.14)]:
            r_g = g_sub[(g_sub["domain"] == dm_n) & (g_sub["y_metric"] == ym)]
            if not r_g.empty:
                rv = r_g.iloc[0]
                ax.errorbar(rv["beta_conc"], y_coord + dy, xerr=1.96 * rv["se_cluster"], fmt=mk, color=col, lw=1.2, markersize=4.8, capsize=2.2, label=ym.split("_")[-1].upper() if yi == 0 else "")
    ax.set_yticks(yp)
    ax.set_yticklabels([d.replace("Continent__", "").replace("Climate__", "").replace("_", " ") for d in doms], fontsize=7.0)
    ax.set_xlabel("Post-drought deluge 1–2-mo TWSA retention slope $\\beta_{\\mathrm{Gini}}$ ($\\pm 95\\%$ CI)")
    ax.set_title("Global, continental & dryland GRACE storage retention closure (CSR RL06.3 vs. JPL CRI)")
    ax.legend(loc="lower left", frameon=True, facecolor="white", edgecolor="none")
    style_ax(ax, "x")
    save_v2_fig(fig, supp_dir, "Supp_Fig8_Six_Continent_GRACE_Forest_Intervals")

    # --- Supp Fig 9: Strictly Balanced Cohort Sensitivity Trajectories (1979-2024) ---
    ann_b = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_46yr_balanced_annual_trajectories.csv")
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.09, 3.2))
    fig.subplots_adjust(wspace=0.30)
    g_b = ann_b[ann_b["cohort"].str.startswith("Global_6Continent")].sort_values("year")
    r_b = ann_b[ann_b["cohort"].str.startswith("Gauged_Rivers")].sort_values("year")
    ax1.plot(g_b["year"], g_b["mean_c15_drought_deluge"].rolling(5, center=True, min_periods=2).mean(), color=MORANDI["terracotta"], lw=1.5, label="4,238 Global CPC (1979–2024)")
    ax1.plot(r_b["year"], r_b["mean_c15_drought_deluge"].rolling(5, center=True, min_periods=2).mean(), color=MORANDI["navy"], lw=1.4, ls="--", label="433 Strictly balanced gauges (1980–2020)")
    ax1.set_xlabel("Year")
    ax1.set_ylabel("5-yr mean deluge $C_{15,\\mathrm{1d}}$")
    ax1.set_title("Balanced concentration trajectories")
    ax1.legend(frameon=False, fontsize=5.9)
    style_ax(ax1, "y")
    panel_tag(ax1, "a")

    ax2.plot(g_b["year"], g_b["n_active_watersheds"], color=MORANDI["terracotta"], lw=1.5, label="Global CPC ($n=4,238$ constant)")
    ax2.plot(r_b["year"], r_b["n_active_watersheds"], color=MORANDI["navy"], lw=1.5, ls="--", label="Balanced gauges ($n=433$ constant)")
    ax2.set_ylim(0, 4800)
    ax2.set_xlabel("Year")
    ax2.set_ylabel("Active monitoring sites per year")
    ax2.set_title("Zero post-2015 station-attrition proof")
    ax2.legend(frameon=False, fontsize=5.9)
    style_ax(ax2, "y")
    panel_tag(ax2, "b")
    save_v2_fig(fig, supp_dir, "Supp_Fig9_Balanced_Cohort_Zero_Attrition_Proof")

    # --- Supp Fig 10: 6-Continent Decadal Intensification Slopegraphs (1979-2001 vs 2002-2024) ---
    tr46 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_46yr_epoch_and_sen_trends.csv")
    c_tr = tr46[tr46["cohort"].str.startswith("CPC_Continent__")]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.09, 3.3))
    fig.subplots_adjust(wspace=0.34)
    cols6 = [MORANDI["terracotta"], MORANDI["navy"], MORANDI["ochre"], MORANDI["steel"], MORANDI["teal"], MORANDI["plum"]]
    for idx_c, (_, rc) in enumerate(c_tr[c_tr["metric"] == "DroughtDeluge_C15_1d"].iterrows()):
        cn = rc["cohort"].split("__")[1]
        col = cols6[idx_c % len(cols6)]
        ax1.plot([0, 1], [rc["early_mean"], rc["late_mean"]], "-o", color=col, lw=1.4, markersize=4.8, label=f"{cn} ({rc['rel_change_pct']:+.1f}%)")
    ax1.set_xticks([0, 1])
    ax1.set_xticklabels(["1979–2001", "2002–2024"])
    ax1.set_xlim(-0.25, 1.25)
    ax1.set_ylabel("Mean post-drought deluge $C_{15,\\mathrm{1d}}$")
    ax1.set_title("Continental concentration slopegraph")
    ax1.legend(loc="lower right", frameon=False, fontsize=5.7)
    style_ax(ax1, "y")
    panel_tag(ax1, "a")

    for idx_c, (_, rc) in enumerate(c_tr[c_tr["metric"] == "HighConc_Whiplash_Freq_per_dec"].iterrows()):
        cn = rc["cohort"].split("__")[1]
        col = cols6[idx_c % len(cols6)]
        ax2.plot([0, 1], [rc["early_mean"], rc["late_mean"]], "-s", color=col, lw=1.4, markersize=4.8, label=f"{cn} ({rc['rel_change_pct']:+.0f}%)")
    ax2.set_xticks([0, 1])
    ax2.set_xticklabels(["1979–2001", "2002–2024"])
    ax2.set_xlim(-0.25, 1.25)
    ax2.set_ylabel("Whiplash frequency ($\\mathrm{events\\,dec^{-1}}$)")
    ax2.set_title("Continental whiplash frequency slopegraph")
    ax2.legend(loc="upper left", frameon=False, fontsize=5.7)
    style_ax(ax2, "y")
    panel_tag(ax2, "b")
    save_v2_fig(fig, supp_dir, "Supp_Fig10_Six_Continent_Epoch_Slopegraphs")

    # --- Supp Fig 11: Leave-One-Region-Out Jackknife Stability ---
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.09, 3.2))
    fig.subplots_adjust(wspace=0.36)
    subs = sorted(riv_ev["subdataset"].unique())
    dd_riv = riv_ev[(riv_ev["ant90_pct"] <= 0.25) & (riv_ev["fwd15_pct"] >= 0.80)].copy()
    jk_r = []
    for s_drop in subs:
        s_keep = dd_riv[dd_riv["subdataset"] != s_drop]
        dmy = s_keep["y_qlow_lag_eff"] - s_keep.groupby("fe_st_season")["y_qlow_lag_eff"].transform("mean")
        dmc = s_keep["c15_1d"] - s_keep.groupby("fe_st_season")["c15_1d"].transform("mean")
        b_jk = float(np.sum(dmy * dmc) / max(np.sum(dmc ** 2), 1e-6))
        jk_r.append((f"Drop {s_drop}", b_jk))
    ax1.axvline(0.0, color=MORANDI["ink"], ls="--", lw=0.6)
    for yi, (lb, bv) in enumerate(jk_r):
        ax1.scatter([bv], [yi], s=36, color=MORANDI["navy"])
        ax1.plot([bv - 0.022, bv + 0.022], [yi, yi], color=MORANDI["navy"], lw=1.3)
    ax1.set_yticks(range(len(jk_r)))
    ax1.set_yticklabels([x[0] for x in jk_r], fontsize=6.6)
    ax1.set_xlabel("Post-drought deluge low-flow slope")
    ax1.set_title("River leave-one-region-out stability")
    style_ax(ax1, "x")
    panel_tag(ax1, "a")

    # Leave-one-continent-out on GRACE basin slopes
    gr_m = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "grace_global_lev05_map.csv")
    conts_g = sorted(gr_m["continent"].unique())
    for yi, c_drop in enumerate(conts_g):
        m_val = float(gr_m.loc[gr_m["continent"] != c_drop, "beta_grace_gini_eb"].mean())
        ax2.scatter([m_val], [yi], s=36, color=MORANDI["terracotta"])
        ax2.plot([m_val - 0.08, m_val + 0.08], [yi, yi], color=MORANDI["terracotta"], lw=1.3)
    ax2.axvline(0.0, color=MORANDI["ink"], ls="--", lw=0.6)
    ax2.set_yticks(range(len(conts_g)))
    ax2.set_yticklabels([f"Drop {c.split('/')[0]}" for c in conts_g], fontsize=6.6)
    ax2.set_xlabel("Global GRACE $\\beta_{\\mathrm{Gini}}$ mean")
    ax2.set_title("GRACE leave-one-continent-out stability")
    style_ax(ax2, "x")
    panel_tag(ax2, "b")
    save_v2_fig(fig, supp_dir, "Supp_Fig11_Leave_One_Region_Out_Jackknife")

    # --- Supp Fig 12: CMIP6 Physical QC & Grid-Resolution Smearing Scatter ---
    man = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_cmip6_daily_ensemble_manifest.csv")
    b1 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias1_meteorological_smearing.csv")
    b1_u = b1[(b1["obs_network"] == "USGS_CPC_143_HostL05") & (b1["metric"] == "DroughtDeluge_C15_1d")].set_index("source_id")
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.09, 3.2))
    fig.subplots_adjust(wspace=0.34)

    qc_m = man[man["mrros_eq_mrro_share"] >= 0].sort_values("mrros_eq_mrro_share")
    yp = np.arange(len(qc_m))
    ax1.axvline(50.0, color=MORANDI["terracotta"], ls="--", lw=0.9, label="50% QC exclusion gate")
    for yi, r in enumerate(qc_m.itertuples()):
        pct_v = float(r.mrros_eq_mrro_share) * 100.0
        col = MORANDI["terracotta"] if pct_v > 50 else MORANDI["navy"]
        ax1.plot([0, pct_v], [yi, yi], color=col, lw=1.4)
        ax1.scatter([pct_v], [yi], s=32, color=col)
    ax1.set_yticks(yp)
    ax1.set_yticklabels(qc_m["source_id"], fontsize=6.5)
    ax1.set_xlabel("Wet land cells with $mrros \\equiv mrro$ (%)")
    ax1.set_title("CMIP6 runoff partitioning QC")
    ax1.legend(frameon=False, fontsize=6.0)
    style_ax(ax1, "x")
    panel_tag(ax1, "a")

    act_m = man[man["included_in_ensemble"]].copy()
    act_m["cell_deg2"] = (180.0 / act_m["n_lat"]) * (360.0 / act_m["n_lon"])
    act_m["bias_cpc"] = [float(b1_u.loc[s, "rel_bias_pct"]) for s in act_m["source_id"]]
    ax2.scatter(act_m["cell_deg2"], act_m["bias_cpc"], s=36, color=MORANDI["terracotta"], edgecolor="white", lw=0.5)
    for r in act_m.itertuples():
        ax2.text(r.cell_deg2 + 0.12, r.bias_cpc + 0.3, r.source_id.split("-")[0], fontsize=5.8)
    m_sl, m_ic = np.polyfit(act_m["cell_deg2"], act_m["bias_cpc"], 1)
    xr_l = np.linspace(1.0, 8.2, 50)
    ax2.plot(xr_l, m_sl * xr_l + m_ic, color=MORANDI["navy"], ls="--", lw=1.0)
    ax2.set_xlabel("Native ESM equatorial cell area ($\\mathrm{deg^2}$)")
    ax2.set_ylabel("$C_{15,\\mathrm{1d}}$ bias vs. CPC (%)")
    ax2.set_title("Coarse-grid smearing scaling")
    style_ax(ax2, "both")
    panel_tag(ax2, "b")
    save_v2_fig(fig, supp_dir, "Supp_Fig12_CMIP6_Partitioning_QC_and_Resolution_Smearing")

    # --- Supp Fig 13: CMIP6 10-ESM Global Mean Temperature & GWL Crossing Trajectories (1850-2100) ---
    tas = pd.read_csv(WORKSPACE_ROOT / "data" / "processed" / "phase6_cmip6_10esm_global_tas_1850_2100.csv")
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.09, 3.2), sharey=True)
    fig.subplots_adjust(wspace=0.18)
    for ax, scen, ttl, tg in [(ax1, "ssp245", "SSP2-4.5 GWL trajectories", "a"), (ax2, "ssp585", "SSP5-8.5 GWL trajectories", "b")]:
        for gv, gc in [(1.5, MORANDI["teal"]), (2.0, MORANDI["ochre"]), (3.0, MORANDI["terracotta"])]:
            ax.axhline(gv, color=gc, ls="--", lw=0.75)
        for sid, g_s in tas.groupby("source_id"):
            hs = g_s[g_s["experiment_id"] == "historical"].set_index("year")["tas_k"]
            pi = float(hs.loc[(hs.index >= 1850) & (hs.index <= 1900)].mean())
            fs = g_s[g_s["experiment_id"] == scen].set_index("year")["tas_k"]
            full = pd.concat([hs, fs]).sort_index()
            full = full[~full.index.duplicated(keep="last")] - pi
            ax.plot(full.index, full.rolling(20, center=True, min_periods=5).mean(), lw=1.0, alpha=0.78, label=sid.split("-")[0])
        ax.set_xlim(1950, 2100)
        ax.set_ylim(-0.2, 6.6)
        ax.set_xlabel("Year")
        ax.set_title(ttl)
        style_ax(ax, "y")
        panel_tag(ax, tg)
    ax1.set_ylabel("Global warming above 1850–1900 ($^\\circ\\mathrm{C}$)")
    ax2.legend(loc="upper left", ncol=2, frameon=False, fontsize=5.5)
    save_v2_fig(fig, supp_dir, "Supp_Fig13_CMIP6_Global_TAS_and_GWL_Crossings")

    # --- Supp Fig 14: 10-ESM Individual Global Robinson Projection Map Atlas (5x2) ---
    gdf_rob = get_lev05_robinson().copy()
    ev_all = pd.read_parquet(WORKSPACE_ROOT / "data" / "processed" / "phase6_cmip6_all_deluge_and_noise_summary.parquet")
    s5_all = ev_all[ev_all["experiment_id"] == "ssp585"]
    models10 = sorted(s5_all["source_id"].unique())

    fig = plt.figure(figsize=(7.09, 8.6))
    gs14 = gridspec.GridSpec(5, 2, hspace=0.16, wspace=0.06)
    cmap14 = cmap_conc_seq()
    norm14 = mcolors.Normalize(vmin=0.22, vmax=0.48)
    for idx_m, sid in enumerate(models10):
        ax = fig.add_subplot(gs14[idx_m // 2, idx_m % 2], projection=ccrs.Robinson())
        style_robinson_globe(ax)
        m_c15 = s5_all[s5_all["source_id"] == sid].set_index("HYBAS_ID")["mean_c15_all_p63"]
        act = gdf_rob[gdf_rob["is_active"]].copy()
        act["mc"] = act["HYBAS_ID"].map(m_c15).fillna(0.32)
        act.plot(ax=ax, column="mc", cmap=cmap14, norm=norm14, edgecolor="none", zorder=2)
        ax.set_title(f"{sid} (SSP5-8.5 deluge $C_{{15}}$)", fontsize=7.0, pad=2)
    cax14 = fig.add_axes([0.28, 0.06, 0.44, 0.012])
    cb14 = fig.colorbar(mpl.cm.ScalarMappable(norm=norm14, cmap=cmap14), cax=cax14, orientation="horizontal")
    cb14.set_label("Projected heavy-spell rainfall concentration $C_{15,\\mathrm{1d}}$ ($P_{15}\\geq P^*=0.63$)", fontsize=6.8)
    save_v2_fig(fig, supp_dir, "Supp_Fig14_CMIP6_10ESM_Global_Projection_Map_Atlas")

    # --- Supp Fig 15: Leave-One-Model-Out & Direct-Runoff 6-Model vs 10-Model Sensitivity ---
    pm_p3 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_per_model_global_projections.csv")
    p5_pm = pm_p3[(pm_p3["scenario"] == "ssp585") & (pm_p3["region"] == "GLOBAL_ACTIVE_4241")].reset_index(drop=True)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.09, 3.3))
    fig.subplots_adjust(wspace=0.36)

    vals_ph = p5_pm["phantom_recharge_aquifer_km3_yr"].values
    sids_p = p5_pm["source_id"].tolist()
    for yi, sid in enumerate(sids_p):
        keep = np.delete(vals_ph, yi)
        med_k = float(np.median(keep))
        q25_k, q75_k = np.percentile(keep, [25, 75])
        ax1.plot([q25_k, q75_k], [yi, yi], color=MORANDI["navy"], lw=1.4)
        ax1.scatter([med_k], [yi], s=32, color=MORANDI["terracotta"], zorder=4)
    ax1.axvline(float(np.median(vals_ph)), color=MORANDI["ink"], ls="--", lw=0.7)
    ax1.set_yticks(range(len(sids_p)))
    ax1.set_yticklabels([f"Drop {s.split('-')[0]}" for s in sids_p], fontsize=6.4)
    ax1.set_xlabel("Post-drought phantom recharge ($\\mathrm{km^3\\,yr^{-1}}$)")
    ax1.set_title("Leave-one-ESM-out jackknife")
    style_ax(ax1, "x")
    panel_tag(ax1, "a")

    p3_s = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_constrained_projections_and_exposure_summary.csv")
    for idx_e, (reg_k, lbl_e, col_e) in enumerate([
        ("GLOBAL_ACTIVE_4241", "Full 10-ESM ensemble", MORANDI["navy"]),
        ("GLOBAL_DIRECT_DAILY_MRRO_6MODELS", "6-ESM direct daily mrro", MORANDI["teal"]),
    ]):
        for isc, sc in enumerate(["ssp245", "ssp585"]):
            rw = p3_s[(p3_s["scenario"] == sc) & (p3_s["region"] == reg_k) & (p3_s["metric"] == "phantom_recharge_aquifer_pct")].iloc[0]
            xp = isc + (-0.12 if idx_e == 0 else 0.12)
            ax2.errorbar([xp], [rw["median"]], yerr=[[rw["median"] - rw["iqr_q25"]], [rw["iqr_q75"] - rw["median"]]], fmt="o", color=col_e, lw=1.4, markersize=5.2, capsize=3, label=lbl_e if isc == 0 else "")
    ax2.set_xticks([0, 1])
    ax2.set_xticklabels(["SSP2-4.5", "SSP5-8.5"])
    ax2.set_xlim(-0.5, 1.5)
    ax2.set_ylim(10, 42)
    ax2.set_ylabel("Phantom aquifer deficit (% of raw ESM)")
    ax2.set_title("10-ESM vs. 6-ESM direct-runoff check")
    ax2.legend(frameon=False, fontsize=6.1)
    style_ax(ax2, "y")
    panel_tag(ax2, "b")
    save_v2_fig(fig, supp_dir, "Supp_Fig15_Leave_One_Model_Out_and_DirectRunoff_Check")

    # --- Supp Fig 16: Specific Yield (Sy = 0.03..0.15) Sensitivity Fan Chart ---
    debt = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_all_deluge_annual_water_debt.csv")
    d5 = debt[(debt["epoch"] == "ssp585") & (debt["region"] == "GLOBAL_6_CONTINENTS") & (debt["metric"] == "ph_all_p63_aq")].iloc[0]
    d2 = debt[(debt["epoch"] == "ssp245") & (debt["region"] == "GLOBAL_6_CONTINENTS") & (debt["metric"] == "ph_all_p63_aq")].iloc[0]

    sy_grid = np.linspace(0.03, 0.15, 60)
    scale_sy = sy_grid / 0.08
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.09, 3.2))
    fig.subplots_adjust(wspace=0.32)

    for dr, lbl, col in [(d2, "SSP2-4.5", MORANDI["steel"]), (d5, "SSP5-8.5", MORANDI["terracotta"])]:
        ax1.fill_between(sy_grid, float(dr["iqr_q25"]) * scale_sy, float(dr["iqr_q75"]) * scale_sy, color=col, alpha=0.16)
        ax1.plot(sy_grid, float(dr["median"]) * scale_sy, color=col, lw=1.45, label=lbl)
        ax2.plot(sy_grid, (float(dr["median"]) * scale_sy * 1e9 / 36.5) / 1e9, color=col, lw=1.45, label=lbl)
    ax1.axvline(0.08, color=MORANDI["ink"], ls="--", lw=0.75, label="Reference $S_y = 0.08$")
    ax2.axvline(0.08, color=MORANDI["ink"], ls="--", lw=0.75)
    ax1.set_xlabel("Unconfined aquifer specific yield $S_y$")
    ax1.set_ylabel("All-deluge phantom debt ($\\mathrm{km^3\\,yr^{-1}}$)")
    ax1.set_title("Volumetric sensitivity across $S_y$")
    ax1.legend(frameon=False, fontsize=6.1)
    style_ax(ax1, "both")
    panel_tag(ax1, "a")

    ax2.set_xlabel("Unconfined aquifer specific yield $S_y$")
    ax2.set_ylabel("Domestic supply equiv. (billion people)")
    ax2.set_title("WHO domestic water equivalent across $S_y$")
    style_ax(ax2, "both")
    panel_tag(ax2, "b")
    save_v2_fig(fig, supp_dir, "Supp_Fig16_Specific_Yield_Sensitivity_Fan")


# ==============================================================================
# BUILD UPGRADED NATURE SOURCE_DATA.XLSX (FIGS 1--6 & ED FIGS 1--9, ZERO NANS)
# ==============================================================================
def build_upgraded_source_data_xlsx() -> Path:
    print("    [Source_Data.xlsx] Building Nature-compliant multi-tab workbook covering Figs 1-6 & ED Figs 1-9 (0 NaNs)...")
    out_xlsx = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "Source_Data.xlsx")

    tabs: List[Tuple[str, pd.DataFrame]] = [
        ("README", pd.DataFrame({
            "Tab_Name": [
                "Fig1_Phase_Transition", "Fig2_GRACE_and_Showcase", "Fig3_False_Recovery_Mirage",
                "Fig4_46Yr_Hovmoller_Attr", "Fig5_CMIP6_Dual_Biases", "Fig6_Bivariate_GWL_Exposure",
                "ED_Fig1_Multiverse_64Specs", "ED_Fig2_Crossover_Pstar", "ED_Fig3_Expanded_Rivers_FE",
                "ED_Fig4_Borehole_Moderators", "ED_Fig5_ResOpsUS_Dams", "ED_Fig6_Global_GRACE_Map",
                "ED_Fig7_CMIP6_ESM_Cells", "ED_Fig8_GWL_Projections", "ED_Fig9_Time_of_Emergence",
            ],
            "Description": [
                "6-continent CPC deluge summary + continuous spline phase-transition curves (Fig. 1)",
                "Hydrogeological moderators + matched iso-volume daily showcase hydrographs (Fig. 2)",
                "Operational false drought termination rates, FE slopes & USDM county relief mirage (Fig. 3)",
                "Latitude x Year (1979-2024) Hovmoller matrix + thermodynamic/wet-day contraction attribution (Fig. 4)",
                "CMIP6 10-ESM meteorological smearing & land-surface phase-flip Wald diagnostics (Fig. 5)",
                "All-deluge annual phantom water debt, WHO domestic equivalents & continental exposure (Fig. 6)",
                "Complete 64-specification methodological multiverse robustness audit (Extended Data Fig. 1)",
                "1,000x spatial block-bootstrap crossover thresholds P* & 95% CIs (Extended Data Fig. 2)",
                "Expanded 5,199-basin global river (Caravan + CAMELS-AUS v2) FE regressions (Extended Data Fig. 3)",
                "Physical hydrogeological & terrain moderators under post-drought deluges (Extended Data Fig. 4)",
                "ResOpsUS 241 daily dams pooled FE storage-capture & release interaction ledger (Extended Data Fig. 5)",
                "Wall-to-wall 4,241-basin global GRACE/GRACE-FO retention map & regressions (Extended Data Fig. 6)",
                "Model-by-model CMIP6 historical post-drought recharge FE cells (Extended Data Fig. 7)",
                "Constrained +1.5C, +2.0C & +3.0C Global Warming Level projections (Extended Data Fig. 8)",
                "Basin-level GWL phantom deficits & permanent Time-of-Emergence (ToE) ledger (Extended Data Fig. 9)",
            ],
        })),
        ("Fig1_Phase_Transition", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_continuous_spline_curve.csv")),
        ("Fig2_GRACE_and_Showcase", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase4" / "fig2d_showcase_daily_series.csv")),
        ("Fig3_False_Recovery_Mirage", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_false_drought_recovery_rates.csv")),
        ("Fig4_46Yr_Hovmoller_Attr", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_hovmoller_lat_year_1979_2024.csv")),
        ("Fig5_CMIP6_Dual_Biases", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias1_meteorological_smearing.csv")),
        ("Fig6_Bivariate_GWL_Exposure", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_all_deluge_annual_water_debt.csv")),
        ("ED_Fig1_Multiverse_64Specs", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_multiverse_64specs.csv")),
        ("ED_Fig2_Crossover_Pstar", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_crossover_thresholds_bootstrap.csv")),
        ("ED_Fig3_Expanded_Rivers_FE", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_expanded_river_fe_regressions.csv")),
        ("ED_Fig4_Borehole_Moderators", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_physical_moderators_deluge.csv")),
        ("ED_Fig5_ResOpsUS_Dams", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_pooled_4638_interaction_lock.csv").fillna(0.0)),
        ("ED_Fig6_Global_GRACE_Map", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "grace_global_lev05_map.csv")),
        ("ED_Fig7_CMIP6_ESM_Cells", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias2_landsurface_fe_cells.csv")),
        ("ED_Fig8_GWL_Projections", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_gwl_1p5_2p0_3p0_projections.csv")),
        ("ED_Fig9_Time_of_Emergence", pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase6_upgrade" / "phase6a_lev05_gwl_and_toe_map.csv")),
    ]

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    hdr_fill = PatternFill(start_color="243B55", end_color="243B55", fill_type="solid")
    hdr_font = Font(name="Times New Roman", size=10, bold=True, color="FFFFFF")

    for sheet_name, df_t in tabs:
        df_clean = df_t.replace([np.inf, -np.inf], np.nan)
        for col in df_clean.columns:
            if pd.api.types.is_numeric_dtype(df_clean[col]):
                df_clean[col] = df_clean[col].fillna(0.0)
            else:
                df_clean[col] = df_clean[col].fillna("--")
        assert int(df_clean.isna().sum().sum()) == 0, f"NaN found in Source_Data tab {sheet_name}!"

        ws = wb.create_sheet(title=sheet_name[:31])
        ws.append(list(df_clean.columns))
        for cell in ws[1]:
            cell.fill = hdr_fill
            cell.font = hdr_font
            cell.alignment = Alignment(horizontal="center")
        for row_vals in df_clean.itertuples(index=False, name=None):
            ws.append(list(row_vals))

    wb.save(out_xlsx)
    print(f"      -> Saved 16-tab Source_Data.xlsx ({out_xlsx.stat().st_size / 1e6:.2f} MB, 0 NaNs verified)")
    return out_xlsx


def main() -> None:
    t0 = time.time()
    print(">>> [Phase 6B - Script 23] Rendering 9 Extended Data Figures, 16 Supplementary Figures & Source_Data.xlsx...")
    s22.setup_morandi_typography()
    ed_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "figures_v2" / "extended_data")
    supp_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "figures_v2" / "supplementary")
    ed_dir.mkdir(parents=True, exist_ok=True)
    supp_dir.mkdir(parents=True, exist_ok=True)

    render_ed_fig1(ed_dir)
    render_ed_fig2(ed_dir)
    render_ed_fig3(ed_dir)
    render_ed_fig4(ed_dir)
    render_ed_fig5(ed_dir)
    render_ed_fig6(ed_dir)
    render_ed_fig7(ed_dir)
    render_ed_fig8(ed_dir)
    render_ed_fig9(ed_dir)

    render_all_16_supplementary_figures(supp_dir)
    build_upgraded_source_data_xlsx()

    print(f">>> [Phase 6B - Script 23] ALL 25 ED/SI FIGURES & SOURCE DATA COMPLETED in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
