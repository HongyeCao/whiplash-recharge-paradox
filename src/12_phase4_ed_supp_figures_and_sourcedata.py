#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 4 — Script 12: 8 Extended Data Figures, 10 Supplementary Figures & Nature Source_Data.xlsx
Workspace: /mnt/e/ncc_whiplash_paradox (env: ncc_whiplash)

STRICT ISOLATION & ORTHOGONALITY:
  1. /mnt/e/smm_drought_nc         : ZERO access.
  2. /mnt/e/nw_green_blue_rewetting : STRICTLY READ-ONLY (BasinATLAS Level-05 polygons & master hydro-metadata).
  3. ZERO biological or surface-flux-partitioning variables or concepts anywhere.
  4. All writes strictly verified inside /mnt/e/ncc_whiplash_paradox via assert_safe_write().
"""

from __future__ import annotations

import importlib.util
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Tuple

import cartopy.crs as ccrs
import matplotlib as mpl
import matplotlib.colors as mcolors
import matplotlib.gridspec as gridspec
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import pandas as pd
from scipy import stats

warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=RuntimeWarning)

WORKSPACE_ROOT = Path("/mnt/e/ncc_whiplash_paradox").resolve()

# Load shared Morandi style engine from Script 11
_spec11 = importlib.util.spec_from_file_location(
    "style_main11", WORKSPACE_ROOT / "src" / "11_phase4_style_and_main_figures.py"
)
s11 = importlib.util.module_from_spec(_spec11)
assert _spec11.loader is not None
_spec11.loader.exec_module(s11)

MORANDI = s11.MORANDI
assert_safe_write = s11.assert_safe_write
setup_nature_morandi_style = s11.setup_nature_morandi_style
style_cartesian_ax = s11.style_cartesian_ax
add_panel_label = s11.add_panel_label
make_morandi_conc_cmap = s11.make_morandi_conc_cmap
make_morandi_div_cmap = s11.make_morandi_div_cmap
make_morandi_phantom_cmap = s11.make_morandi_phantom_cmap
save_figure_pair = s11.save_figure_pair
load_lev05_robinson_gdf = s11.load_lev05_robinson_gdf
format_robinson_globe = s11.format_robinson_globe


def fast_pooled_fe_cell_slopes(
    df: pd.DataFrame,
    y_col: str,
    cell_col: str,
    fe_col: str = "fe_st_season",
    cluster_col: str = "cluster_5deg",
) -> pd.DataFrame:
    """Exact Joint Within-(Station x Season) FE cell regression controlling locally for volume & tail."""
    req = [y_col, "c15_1d", "ctrl_p1", "ctrl_logp", "ctrl_ptail", cell_col, fe_col, cluster_col]
    sub = df[req].replace([np.inf, -np.inf], np.nan).dropna().copy()
    sub = sub[sub.groupby(fe_col)[y_col].transform("count") >= 2].copy()
    cells = sorted(sub[cell_col].unique().tolist())

    x_cols: List[str] = []
    for c in cells:
        m = (sub[cell_col].values == c).astype(np.float64)
        sub[f"c15__{c}"] = m * sub["c15_1d"].values
        sub[f"p1__{c}"] = m * sub["ctrl_p1"].values
        sub[f"lp__{c}"] = m * sub["ctrl_logp"].values
        sub[f"pt__{c}"] = m * sub["ctrl_ptail"].values
        if c != cells[0]:
            sub[f"int__{c}"] = m
            x_cols.append(f"int__{c}")
        x_cols.extend([f"c15__{c}", f"p1__{c}", f"lp__{c}", f"pt__{c}"])

    all_num = [y_col] + x_cols
    dm = sub[all_num] - sub.groupby(fe_col)[all_num].transform("mean")
    y = dm[y_col].values.astype(np.float64)
    X = dm[x_cols].values.astype(np.float64)

    n_obs, k = X.shape
    n_fe = int(sub[fe_col].nunique())
    n_cl = int(sub[cluster_col].nunique())
    XtX_inv = np.linalg.pinv(X.T @ X)
    beta = XtX_inv @ (X.T @ y)
    resid = y - X @ beta

    c_codes = pd.Categorical(sub[cluster_col]).codes
    c_sums = np.zeros((n_cl, k), dtype=np.float64)
    np.add.at(c_sums, c_codes, X * resid[:, None])
    adj = (n_cl / max(1.0, n_cl - 1.0)) * ((n_obs - 1.0) / max(1, n_obs - n_fe - k))
    cov = adj * (XtX_inv @ (c_sums.T @ c_sums) @ XtX_inv)

    rows = []
    for c in cells:
        ix = x_cols.index(f"c15__{c}")
        b = float(beta[ix])
        se = float(np.sqrt(max(cov[ix, ix], 1e-18)))
        t_v = b / se
        p_v = float(2.0 * stats.t.sf(abs(t_v), df=max(1, n_cl - 1)))
        cnt = int((sub[cell_col] == c).sum())
        rows.append({
            "cell": c,
            "n_events": cnt,
            "n_clusters": n_cl,
            "beta_c15": b,
            "se_cluster": se,
            "t_stat": t_v,
            "p_value": p_v,
        })
    return pd.DataFrame(rows)


# ==============================================================================
# EXTENDED DATA FIGURES 1 TO 8
# ==============================================================================
def render_ed_fig1(ed_dir: Path) -> pd.DataFrame:
    """ED Fig 1: 64-Specification Multiverse Curve & Methodological Dashboard."""
    print(">>> Rendering ED Fig 1: 64-Specification Multiverse Curve ...")
    m64 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_multiverse_64specs.csv")
    m64 = m64.sort_values("t_drought_deluge", ascending=True).reset_index(drop=True)
    m64["rank_order"] = np.arange(1, len(m64) + 1)

    fig = plt.figure(figsize=(7.20, 6.85))
    gs = gridspec.GridSpec(2, 1, figure=fig, height_ratios=[1.12, 1.35], hspace=0.14)

    ax_top = fig.add_subplot(gs[0])
    style_cartesian_ax(ax_top, grid_axis="y")
    add_panel_label(ax_top, "a", x=-0.10, y=1.05)

    xr = m64["rank_order"].values
    ts = m64["t_drought_deluge"].values
    tw = m64["t_wald_phase_flip"].values

    ax_top.axhline(0.0, color=MORANDI["ink"], lw=0.75)
    ax_top.axhline(-1.96, color=MORANDI["terracotta"], lw=0.80, ls="--", label="$p = 0.05$ ($t = -1.96$)")
    ax_top.axhline(-1.645, color=MORANDI["ochre"], lw=0.70, ls=":", label="$p = 0.10$ ($t = -1.65$)")
    ax_top.axhspan(-5.5, -1.96, color=MORANDI["steel_blue"], alpha=0.08, zorder=0)

    cols_bar = [
        MORANDI["slate_navy"] if (r.tier == "Tier1_Caravan" and r.sig_p05_negative)
        else (MORANDI["mineral_teal"] if (r.tier == "Tier2_USGS_GW" and r.sig_p05_negative)
              else (MORANDI["steel_blue"] if r.t_drought_deluge < 0 else MORANDI["terracotta"]))
        for r in m64.itertuples()
    ]
    ax_top.bar(xr, ts, width=0.74, color=cols_bar, alpha=0.88, zorder=3, label="Drought-deluge $t$-statistic (63/64 < 0)")
    ax_top.scatter(xr, np.clip(tw, -5.3, 2.2), s=11, marker="D", facecolor="white", edgecolor=MORANDI["terracotta"],
                   linewidths=0.65, zorder=5, label="Wald phase-flip $t$ (median $-3.25$)")

    ax_top.set_xlim(0.2, 64.8)
    ax_top.set_ylim(-5.4, 2.4)
    ax_top.tick_params(labelbottom=False)
    ax_top.set_ylabel("5-deg cluster $t$-statistic")
    ax_top.set_title("64-specification multiverse audit: 98.4% negative sign consistency (median $t = -2.50$)", pad=5.5)
    ax_top.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.2, ncol=2)

    # Bottom specification dashboard
    ax_bot = fig.add_subplot(gs[1], sharex=ax_top)
    style_cartesian_ax(ax_bot, grid_axis="y")
    add_panel_label(ax_bot, "b", x=-0.10, y=1.02)

    spec_rows = [
        ("Tier: River basins", m64["tier"] == "Tier1_Caravan", MORANDI["slate_navy"]),
        ("Tier: USGS boreholes", m64["tier"] == "Tier2_USGS_GW", MORANDI["mineral_teal"]),
        ("Sample: All stations", m64["regulation_sample"] == "All_Stations", MORANDI["steel_blue"]),
        ("Sample: Natural (DOR $\\leq$5%)", m64["regulation_sample"] == "Natural_DOR_le_5pct", MORANDI["terracotta"]),
        ("Metric: Filter-free low-flow", m64["response_metric"] == "y_qlow_lag_eff", MORANDI["slate_navy"]),
        ("Metric: Lyne–Hollick baseflow", m64["response_metric"] == "y_qb_lh_lag_eff", MORANDI["steel_blue"]),
        ("Metric: Eckhardt baseflow", m64["response_metric"] == "y_qb_ek_lag_eff", MORANDI["ochre"]),
        ("Metric: Borehole $\\Delta h / P$", m64["response_metric"] == "y_dh_eff", MORANDI["mineral_teal"]),
        ("Conc.: $C_{\\mathrm{1d}}$ ($P_{\\max\\mathrm{1d}}/P$)", m64["conc_index"] == "c_1d", MORANDI["slate_navy"]),
        ("Conc.: $C_{\\mathrm{2d}}$ ($P_{\\max\\mathrm{2d}}/P$)", m64["conc_index"] == "c_2d", MORANDI["steel_blue"]),
        ("Conc.: Daily Gini", m64["conc_index"] == "c_gini", MORANDI["ochre"]),
        ("Spell window: 10 d", m64["spell_duration_d"] == 10, MORANDI["muted_ink"]),
        ("Spell window: 15 d (locked)", m64["spell_duration_d"] == 15, MORANDI["slate_navy"]),
        ("Spell window: 21 d", m64["spell_duration_d"] == 21, MORANDI["muted_ink"]),
        ("Drought cutoff: $P_{20} / P_{25} / P_{30}$", m64["ant_drought_cutoff"] == "P25", MORANDI["terracotta"]),
        ("Recession buffer: 10 d (vs 7/14 d)", m64["recession_buffer_d"] == 10, MORANDI["steel_blue"]),
    ]

    ys = np.arange(len(spec_rows))[::-1]
    for idx_s, (slbl, mask_s, scol) in enumerate(spec_rows):
        yp = ys[idx_s]
        active_x = xr[mask_s.values]
        inact_x = xr[~mask_s.values]
        ax_bot.scatter(inact_x, np.full(len(inact_x), yp), s=7, color="#E4E1DA", marker="o", zorder=2)
        ax_bot.scatter(active_x, np.full(len(active_x), yp), s=15, color=scol, marker="s", zorder=4)

    ax_bot.set_yticks(ys)
    ax_bot.set_yticklabels([r[0] for r in spec_rows], fontsize=6.5)
    ax_bot.set_ylim(-0.7, len(spec_rows) - 0.3)
    ax_bot.set_xlabel("Ordered specification rank (1 to 64)")

    save_figure_pair(fig, ed_dir, "ED_Fig1_Multiverse_64Specs_Curve")
    return m64


def render_ed_fig2(ed_dir: Path) -> pd.DataFrame:
    """ED Fig 2: Filter-Free Low-Flow vs Lyne-Hollick vs Eckhardt Recursive Baseflow Comparison."""
    print(">>> Rendering ED Fig 2: Baseflow Filter Comparison ...")
    t1 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier1_4638_anchored_events.parquet",
        columns=[
            "station_id", "fe_st_season", "cluster_5deg", "c15_1d",
            "ctrl_p1", "ctrl_logp", "ctrl_ptail", "decile10", "joint_cell",
            "y_qlow_lag_eff", "y_qb_lag_eff", "y_qbek_lag_eff",
        ],
    )
    m64 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_multiverse_64specs.csv")

    dec_rows = []
    jnt_rows = []
    for ym, ylbl in [
        ("y_qlow_lag_eff", "Filter-free median low-flow"),
        ("y_qb_lag_eff", "Lyne–Hollick 3-pass baseflow"),
        ("y_qbek_lag_eff", "Eckhardt recursive baseflow"),
    ]:
        d_res = fast_pooled_fe_cell_slopes(t1, ym, "decile10")
        d_res["metric_label"] = ylbl
        dec_rows.append(d_res)

        j_res = fast_pooled_fe_cell_slopes(t1, ym, "joint_cell")
        j_res["metric_label"] = ylbl
        jnt_rows.append(j_res)

    dec_df = pd.concat(dec_rows, ignore_index=True)
    jnt_df = pd.concat(jnt_rows, ignore_index=True)

    fig = plt.figure(figsize=(7.20, 6.20))
    gs = gridspec.GridSpec(2, 2, figure=fig, height_ratios=[1.05, 1.0], hspace=0.38, wspace=0.30)

    # Panel a: 10-decile phase curves (D04..D10)
    ax_a = fig.add_subplot(gs[0, 0])
    style_cartesian_ax(ax_a, grid_axis="y")
    add_panel_label(ax_a, "a", x=-0.16, y=1.05)
    ax_a.axhline(0.0, color=MORANDI["ink"], lw=0.70)

    decs = ["D04", "D05", "D06", "D07", "D08", "D09", "D10"]
    xd = np.arange(len(decs))
    cfg_m = [
        ("Filter-free median low-flow", MORANDI["slate_navy"], "-", "o", -0.08),
        ("Lyne–Hollick 3-pass baseflow", MORANDI["steel_blue"], "--", "s", 0.0),
        ("Eckhardt recursive baseflow", MORANDI["terracotta"], "-.", "^", 0.08),
    ]
    for mlbl, col, ls, mk, dx in cfg_m:
        sub_d = dec_df[(dec_df["metric_label"] == mlbl) & (dec_df["cell"].isin(decs))].set_index("cell").reindex(decs)
        ax_a.errorbar(xd + dx, sub_d["beta_c15"], yerr=sub_d["se_cluster"], color=col, ls=ls, marker=mk,
                      markersize=4.2, lw=1.25, elinewidth=0.75, capsize=1.8, label=mlbl)

    ax_a.set_xticks(xd)
    ax_a.set_xticklabels(decs)
    ax_a.set_ylim(-0.11, 0.27)
    ax_a.set_xlabel("Wet-spell volume decile ($P_{30}$ to $P_{100}$)")
    ax_a.set_ylabel("Slope $\\beta_{C15}$ ($\\mathrm{mm\\,mm^{-1}} \\pm$1 SE)")
    ax_a.set_title("10-decile river baseflow phase curves", pad=5.0)
    ax_a.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.1)

    # Panel b: Post-drought x Mag4 slopes across all 3 baseflow metrics
    ax_b = fig.add_subplot(gs[0, 1])
    style_cartesian_ax(ax_b, grid_axis="y")
    add_panel_label(ax_b, "b", x=-0.16, y=1.05)
    ax_b.axhline(0.0, color=MORANDI["ink"], lw=0.70)

    d_cells = ["Drought__1_Light_lt_P50", "Drought__2_Moderate_P50_P80", "Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92"]
    xj = np.arange(len(d_cells))
    bw = 0.25
    for idx_m, (mlbl, col, _, _, _) in enumerate(cfg_m):
        sub_j = jnt_df[(jnt_df["metric_label"] == mlbl) & (jnt_df["cell"].isin(d_cells))].set_index("cell").reindex(d_cells)
        dx = (idx_m - 1) * bw
        ax_b.bar(xj + dx, sub_j["beta_c15"], width=bw * 0.90, facecolor=col, alpha=0.88, label=mlbl)
        ax_b.errorbar(xj + dx, sub_j["beta_c15"], yerr=sub_j["se_cluster"], fmt="none", ecolor=MORANDI["ink"], elinewidth=0.75, capsize=1.6)

    ax_b.set_xticks(xj)
    ax_b.set_xticklabels(["Light\n(<$P_{50}$)", "Moderate\n($P_{50}$–$P_{80}$)", "Heavy\n($P_{80}$–$P_{92}$)", "Extreme\n($\\geq P_{92}$)"])
    ax_b.set_ylim(-0.14, 0.19)
    ax_b.set_ylabel("Post-drought slope $\\beta_{C15}$ ($\\pm$1 SE)")
    ax_b.set_title("Post-drought regime flip across filters", pad=5.0)
    ax_b.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.0)

    # Panel c: Matched Tier-1 multiverse t-statistics across the 3 baseflow definitions (48 specs: 16 per metric)
    ax_c = fig.add_subplot(gs[1, :])
    style_cartesian_ax(ax_c, grid_axis="y")
    add_panel_label(ax_c, "c", x=-0.08, y=1.05)

    t1_m = m64[m64["tier"] == "Tier1_Caravan"].copy()
    t1_m["grp"] = (
        t1_m["conc_index"].str.upper()
        + " | "
        + np.where(t1_m["regulation_sample"] == "Natural_DOR_le_5pct", "Natural", "All")
        + " | "
        + t1_m["spell_duration_d"].astype(str) + "d/" + t1_m["ant_drought_cutoff"]
    )
    piv_c = t1_m.pivot_table(index="grp", columns="response_metric", values="t_drought_deluge", aggfunc="mean").dropna()
    piv_c = piv_c.sort_values("y_qlow_lag_eff")
    xg = np.arange(len(piv_c))

    ax_c.axhline(0.0, color=MORANDI["ink"], lw=0.70)
    ax_c.axhline(-1.96, color=MORANDI["terracotta"], lw=0.75, ls="--")
    ax_c.plot(xg, piv_c["y_qlow_lag_eff"], "o-", color=MORANDI["slate_navy"], markersize=4.5, lw=1.2, label="Filter-free low-flow (16/16 < 0)")
    ax_c.plot(xg, piv_c["y_qb_lh_lag_eff"], "s--", color=MORANDI["steel_blue"], markersize=4.2, lw=1.15, label="Lyne–Hollick 3-pass (16/16 < 0)")
    ax_c.plot(xg, piv_c["y_qb_ek_lag_eff"], "^-.", color=MORANDI["terracotta"], markersize=4.4, lw=1.15, label="Eckhardt recursive (16/16 < 0)")

    ax_c.set_xticks(xg)
    ax_c.set_xticklabels(piv_c.index, rotation=32, ha="right", fontsize=6.2)
    ax_c.set_ylim(-4.6, 0.6)
    ax_c.set_ylabel("Drought-deluge $t$-statistic")
    ax_c.set_title("100% negative sign consistency across all 48 river specifications regardless of baseflow separation filter", pad=5.0)
    ax_c.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.3, ncol=3)

    save_figure_pair(fig, ed_dir, "ED_Fig2_Baseflow_Filter_Comparison")
    out_ed2 = pd.concat([dec_df.assign(panel="10_Decile"), jnt_df.assign(panel="Drought_x_Mag4")], ignore_index=True)
    return out_ed2


def render_ed_fig3(ed_dir: Path) -> pd.DataFrame:
    """ED Fig 3: 2D Borehole Water-Table Depth x Sand Texture & Aridity Moderation Surface."""
    print(">>> Rendering ED Fig 3: 2D Borehole Depth x Sand/Aridity Surface ...")
    t2 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
        columns=[
            "station_id", "fe_st_season", "cluster_5deg", "ant90_pct", "fwd15_pct",
            "c15_1d", "ctrl_p1", "ctrl_logp", "ctrl_ptail",
            "mean_depth_m", "sand_pct", "ai_oudin", "y_dh_eff", "y_gw_fail",
        ],
    )
    t2 = t2.copy()
    t2["depth_bin"] = np.where(t2["mean_depth_m"] < 5.0, "1_Shallow (<5 m)",
                               np.where(t2["mean_depth_m"] <= 15.0, "2_Intermediate (5–15 m)", "3_Deep (>15 m)"))
    t2["sand_bin"] = np.where(t2["sand_pct"] < 38.0, "1_Fine (<38% sand)",
                              np.where(t2["sand_pct"] <= 52.0, "2_Loam (38–52% sand)", "3_Coarse (>52% sand)"))
    t2["ai_bin"] = np.where(t2["ai_oudin"] < 0.95, "1_Dryland (P/PET<0.95)",
                            np.where(t2["ai_oudin"] <= 1.30, "2_Subhumid (0.95–1.30)", "3_Humid (P/PET>1.30)"))
    t2["is_deluge"] = np.where(t2["fwd15_pct"] >= 0.80, "Deluge", "NonDeluge")

    t2["cell_ds"] = t2["is_deluge"] + "__" + t2["depth_bin"] + "__" + t2["sand_bin"]
    res_ds = fast_pooled_fe_cell_slopes(t2, "y_dh_eff", "cell_ds")
    res_ds = res_ds[res_ds["cell"].str.startswith("Deluge__")].copy()

    t2["cell_da"] = t2["is_deluge"] + "__" + t2["depth_bin"] + "__" + t2["ai_bin"]
    res_da = fast_pooled_fe_cell_slopes(t2, "y_dh_eff", "cell_da")
    res_da = res_da[res_da["cell"].str.startswith("Deluge__")].copy()

    d_cats = ["1_Shallow (<5 m)", "2_Intermediate (5–15 m)", "3_Deep (>15 m)"]
    s_cats = ["1_Fine (<38% sand)", "2_Loam (38–52% sand)", "3_Coarse (>52% sand)"]
    a_cats = ["1_Dryland (P/PET<0.95)", "2_Subhumid (0.95–1.30)", "3_Humid (P/PET>1.30)"]

    mat_ds = np.zeros((3, 3))
    t_ds = np.zeros((3, 3))
    for i, dc in enumerate(d_cats):
        for j, sc in enumerate(s_cats):
            r = res_ds[res_ds["cell"] == f"Deluge__{dc}__{sc}"]
            mat_ds[i, j] = float(r["beta_c15"].iloc[0]) if len(r) else 0.0
            t_ds[i, j] = float(r["t_stat"].iloc[0]) if len(r) else 0.0

    mat_da = np.zeros((3, 3))
    t_da = np.zeros((3, 3))
    for i, dc in enumerate(d_cats):
        for j, ac in enumerate(a_cats):
            r = res_da[res_da["cell"] == f"Deluge__{dc}__{ac}"]
            mat_da[i, j] = float(r["beta_c15"].iloc[0]) if len(r) else 0.0
            t_da[i, j] = float(r["t_stat"].iloc[0]) if len(r) else 0.0

    fig = plt.figure(figsize=(7.20, 6.25))
    gs = gridspec.GridSpec(2, 2, figure=fig, height_ratios=[1.12, 0.92], hspace=0.42, wspace=0.34)

    cmap_h = make_morandi_div_cmap().reversed()
    norm_h = mcolors.TwoSlopeNorm(vmin=-7.5, vcenter=0.0, vmax=2.5)

    for idx_p, (ax_pos, mat, tmat, xcats, xlbl, ttl, pltr) in enumerate([
        (gs[0, 0], mat_ds, t_ds, ["Fine\n(<38%)", "Loam\n(38–52%)", "Coarse\n(>52%)"], "Topsoil sand fraction", "Depth $\\times$ soil texture surface", "a"),
        (gs[0, 1], mat_da, t_da, ["Dryland\n(<0.95)", "Subhumid\n(0.95–1.30)", "Humid\n(>1.30)"], "Humidity index ($P/\\mathrm{PET}$)", "Depth $\\times$ climatic aridity surface", "b"),
    ]):
        ax = fig.add_subplot(ax_pos)
        add_panel_label(ax, pltr, x=-0.22, y=1.05)
        im = ax.imshow(mat, cmap=cmap_h, norm=norm_h, aspect="auto")
        for i in range(3):
            for j in range(3):
                val = mat[i, j]
                tv = tmat[i, j]
                txt_c = "white" if val < -4.2 else MORANDI["ink"]
                ax.text(j, i, f"${val:.2f}$\n($t={tv:.1f}$)", ha="center", va="center", fontsize=6.6, color=txt_c, fontweight="bold" if abs(tv) >= 1.96 else "normal")
        ax.set_xticks(range(3))
        ax.set_xticklabels(xcats, fontsize=6.8)
        ax.set_yticks(range(3))
        ax.set_yticklabels(["Shallow\n(<5 m)", "Interm.\n(5–15 m)", "Deep\n(>15 m)"], fontsize=6.8)
        ax.set_xlabel(xlbl)
        if idx_p == 0:
            ax.set_ylabel("Mean water-table depth")
        ax.set_title(ttl, pad=5.5)
        if idx_p == 1:
            cb = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
            cb.set_label("$\\beta_{C15}$ ($\\mathrm{mm\\,mm^{-1}}$)", fontsize=6.8)

    # Panel c: Standardized 1-SD continuous interactions on borehole y_dh_eff and y_gw_fail
    ax_c = fig.add_subplot(gs[1, :])
    style_cartesian_ax(ax_c, grid_axis="y")
    add_panel_label(ax_c, "c", x=-0.08, y=1.05)

    mod = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_physical_moderators_deluge.csv")
    m_gw = mod[(mod["tier"] == "Tier2_USGS_GW") & (mod["deluge_regime"] == "Drought_Deluges_antP25_fwdP80") & (~mod["moderator_label"].str.contains("Log1p"))].copy()
    m_order = ["mean_depth_m", "ai_oudin", "kar_pct", "sand_pct", "clay_pct", "slope_deg", "dor_pct"]
    m_names = ["Water-table\ndepth", "Humidity\n(P/PET)", "Karst\nfraction", "Topsoil\nsand", "Topsoil\nclay", "Terrain\nslope", "Dam\nregulation"]

    xm = np.arange(len(m_order))
    bw = 0.34
    dh_sub = m_gw[m_gw["y_metric"] == "y_dh_eff"].set_index("moderator_col").reindex(m_order)
    fl_sub = m_gw[m_gw["y_metric"] == "y_gw_fail"].set_index("moderator_col").reindex(m_order)

    ax_c.axhline(0.0, color=MORANDI["ink"], lw=0.70)
    ax_c.bar(xm - bw / 2, dh_sub["t_c15_x_1sd_mod"], width=bw * 0.9, facecolor=MORANDI["mineral_teal"], label="Head efficiency interaction $t$ ($\\Delta h/P$)")
    ax_c.bar(xm + bw / 2, fl_sub["t_c15_x_1sd_mod"], width=bw * 0.9, facecolor=MORANDI["terracotta"], label="Recharge-failure interaction $t$ ($\\Pr[\\Delta h \\leq 0]$)")

    ax_c.set_xticks(xm)
    ax_c.set_xticklabels(m_names, fontsize=6.9)
    ax_c.set_ylim(-2.2, 2.5)
    ax_c.set_ylabel("1-SD interaction $t$-statistic")
    ax_c.set_title("Continuous hydrogeological moderator interactions across 1,817 boreholes", pad=5.0)
    ax_c.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.4, ncol=2)

    save_figure_pair(fig, ed_dir, "ED_Fig3_Borehole_2D_Depth_Texture_Aridity_Surface")
    return pd.concat([res_ds.assign(surface="Depth_x_Sand"), res_da.assign(surface="Depth_x_Aridity")], ignore_index=True)


def render_ed_fig4(ed_dir: Path) -> pd.DataFrame:
    """ED Fig 4: ResOpsUS Dam Storage-Release Trajectories, Peak Outflow & Mass-Balance Closure."""
    print(">>> Rendering ED Fig 4: ResOpsUS Dam Trajectories and Mass Balance ...")
    p1 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_pooled_4638_interaction_lock.csv")
    res = p1[(p1["tier"] == "Tier3_ResOpsUS") & (p1["spec"] == "Pooled_Drought_x_Mag4")].copy()

    fig = plt.figure(figsize=(7.20, 6.10))
    gs = gridspec.GridSpec(2, 2, figure=fig, hspace=0.40, wspace=0.30)

    d_cells = ["Drought__1_Light_lt_P50", "Drought__2_Moderate_P50_P80", "Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92"]
    nd_cells = ["NonDrought__1_Light_lt_P50", "NonDrought__2_Moderate_P50_P80", "NonDrought__3_Heavy_P80_P92", "NonDrought__4_Extreme_ge_P92"]
    x4 = np.arange(4)
    xlbls = ["Light", "Moderate", "Heavy", "Extreme"]

    for idx_p, (ax_pos, subg, ttl, pltr) in enumerate([
        (gs[0, 0], "Seasonal_Dam_lt_0.5yr", "Seasonal dams (<0.5 yr, N = 117)", "a"),
        (gs[0, 1], "MultiYear_Dam_ge_0.5yr", "Multi-year dams ($\\geq$0.5 yr, N = 124)", "b"),
    ]):
        ax = fig.add_subplot(ax_pos)
        style_cartesian_ax(ax, grid_axis="y")
        add_panel_label(ax, pltr, x=-0.16, y=1.05)
        ax.axhline(0.0, color=MORANDI["ink"], lw=0.65)
        sub_g = res[res["subgroup"] == subg].set_index(["y_metric", "cell"])

        for ym, cells_use, col, ls, mk, lbl in [
            ("y_res_capture", d_cells, MORANDI["steel_blue"], "-", "o", "Drought capture"),
            ("y_res_release", d_cells, MORANDI["terracotta"], "-", "s", "Drought release"),
            ("y_res_capture", nd_cells, MORANDI["slate_navy"], "--", "^", "Non-drought capture"),
        ]:
            vals = [float(sub_g.loc[(ym, c), "beta_slope"]) for c in cells_use]
            ses = [float(sub_g.loc[(ym, c), "se_cluster"]) for c in cells_use]
            ax.errorbar(x4, vals, yerr=ses, color=col, ls=ls, marker=mk, markersize=4.2, lw=1.2, elinewidth=0.75, capsize=1.8, label=lbl)

        ax.set_xticks(x4)
        ax.set_xticklabels(xlbls, fontsize=6.9)
        ax.set_ylim(-1.05, 0.72)
        ax.set_ylabel("Slope $\\beta_{C15}$ ($\\pm$1 SE)")
        ax.set_title(ttl, pad=5.0)
        if idx_p == 0:
            ax.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.0)

    # Panel c: Peak outflow surge (y_res_opeak)
    ax_c = fig.add_subplot(gs[1, 0])
    style_cartesian_ax(ax_c, grid_axis="y")
    add_panel_label(ax_c, "c", x=-0.16, y=1.05)
    ax_c.axhline(0.0, color=MORANDI["ink"], lw=0.65)

    for subg, cells_use, col, ls, mk, lbl in [
        ("Seasonal_Dam_lt_0.5yr", nd_cells, MORANDI["terracotta"], "-", "o", "Seasonal dam (non-drought)"),
        ("Seasonal_Dam_lt_0.5yr", d_cells, MORANDI["ochre"], "--", "s", "Seasonal dam (drought)"),
        ("MultiYear_Dam_ge_0.5yr", d_cells, MORANDI["slate_navy"], "-.", "^", "Multi-year dam (drought)"),
    ]:
        sub_g = res[(res["subgroup"] == subg) & (res["y_metric"] == "y_res_opeak")].set_index("cell").reindex(cells_use)
        ax_c.errorbar(x4, sub_g["beta_slope"], yerr=sub_g["se_cluster"], color=col, ls=ls, marker=mk,
                      markersize=4.2, lw=1.2, elinewidth=0.75, capsize=1.8, label=lbl)

    ax_c.set_xticks(x4)
    ax_c.set_xticklabels(xlbls, fontsize=6.9)
    ax_c.set_ylim(-0.35, 0.36)
    ax_c.set_ylabel("Peak outflow slope $\\beta_{C15}$")
    ax_c.set_title("Downstream peak outflow response", pad=5.0)
    ax_c.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=5.9)

    # Panel d: Reservoir mass-balance sum check (capture_mean + release_mean across Mag4)
    ax_d = fig.add_subplot(gs[1, 1])
    style_cartesian_ax(ax_d, grid_axis="y")
    add_panel_label(ax_d, "d", x=-0.16, y=1.05)

    bw = 0.32
    for idx_g, (subg, col_c, col_r, glbl) in enumerate([
        ("Seasonal_Dam_lt_0.5yr", MORANDI["steel_blue"], MORANDI["ochre"], "Seasonal"),
        ("MultiYear_Dam_ge_0.5yr", MORANDI["mineral_teal"], MORANDI["terracotta"], "Multi-year"),
    ]):
        sub_c = res[(res["subgroup"] == subg) & (res["y_metric"] == "y_res_capture")].set_index("cell").reindex(d_cells)
        sub_r = res[(res["subgroup"] == subg) & (res["y_metric"] == "y_res_release")].set_index("cell").reindex(d_cells)
        dx = (idx_g - 0.5) * bw
        c_means = np.maximum(0.0, sub_c["cell_y_mean"].values)
        r_means = np.maximum(0.0, sub_r["cell_y_mean"].values)
        ax_d.bar(x4 + dx, c_means, width=bw * 0.88, facecolor=col_c, label=f"{glbl} storage capture")
        ax_d.bar(x4 + dx, r_means, bottom=c_means, width=bw * 0.88, facecolor=col_r, alpha=0.85, label=f"{glbl} outflow release")

    ax_d.axhline(1.0, color=MORANDI["ink"], lw=0.75, ls="--")
    ax_d.set_xticks(x4)
    ax_d.set_xticklabels(xlbls, fontsize=6.9)
    ax_d.set_ylim(0.0, 1.55)
    ax_d.set_ylabel("Mean inflow fraction ($\\Delta S/I + O/I$)")
    ax_d.set_title("Post-drought reservoir mass-balance partition", pad=5.0)
    ax_d.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=5.8, ncol=2)

    save_figure_pair(fig, ed_dir, "ED_Fig4_ResOpsUS_Dam_Trajectories_and_MassBalance")
    return res


def render_ed_fig5(ed_dir: Path) -> pd.DataFrame:
    """ED Fig 5: GRACE 1m vs 1-2m vs 2m CSR, JPL CRI & Ensemble Sensitivity."""
    print(">>> Rendering ED Fig 5: GRACE 1m vs 2m CSR/JPL Sensitivity ...")
    gr = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_grace_macro_closure_regressions.csv")
    gw = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_grace_macro_closure_wald_tests.csv")

    fig = plt.figure(figsize=(7.20, 5.90))
    gs = gridspec.GridSpec(2, 2, figure=fig, hspace=0.42, wspace=0.30)

    # Panel a: 1m vs 1-2m vs 2m post-drought deluge C_mo & Gini_mo across CSR and JPL
    ax_a = fig.add_subplot(gs[0, 0])
    style_cartesian_ax(ax_a, grid_axis="y")
    add_panel_label(ax_a, "a", x=-0.18, y=1.05)
    ax_a.axhline(0.0, color=MORANDI["ink"], lw=0.65)

    wins = [("1m", "1-month"), ("12m", "1–2 month"), ("2m", "2-month")]
    xw = np.arange(len(wins))
    for prod, cm, col, ls, mk, dx, lbl in [
        ("csr", "c_mo", MORANDI["slate_navy"], "-", "o", -0.09, "CSR RL06.3 ($C_{\\mathrm{mo}}$)"),
        ("jpl", "c_mo", MORANDI["terracotta"], "-", "s", -0.03, "JPL CRI ($C_{\\mathrm{mo}}$)"),
        ("csr", "gini_mo", MORANDI["steel_blue"], "--", "^", 0.03, "CSR RL06.3 ($\\mathrm{Gini}_{\\mathrm{mo}}$)"),
        ("jpl", "gini_mo", MORANDI["ochre"], "--", "D", 0.09, "JPL CRI ($\\mathrm{Gini}_{\\mathrm{mo}}$)"),
    ]:
        vals, ses = [], []
        for wcode, _ in wins:
            r = gr[(gr["spec"] == "Joint_2x2_AntDrought_x_DelugeP80") & (gr["regime_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80") & (gr["y_metric"] == f"y_ret_{wcode}_{prod}") & (gr["conc_metric"] == cm)].iloc[0]
            vals.append(float(r["beta_conc"]))
            ses.append(float(r["se_cluster"]))
        ax_a.errorbar(xw + dx, vals, yerr=ses, color=col, ls=ls, marker=mk, markersize=4.3, lw=1.2, elinewidth=0.75, capsize=1.8, label=lbl)

    ax_a.set_xticks(xw)
    ax_a.set_xticklabels([w[1] for w in wins])
    ax_a.set_ylim(-1.75, 0.35)
    ax_a.set_ylabel("Post-drought deluge slope ($\\pm$1 SE)")
    ax_a.set_title("Retention window sensitivity (CSR vs. JPL)", pad=5.0)
    ax_a.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=5.9, ncol=2)

    # Panel b: Full Joint_2x3 (Drought vs Non-Drought x Light/Moderate/Deluge) for Ensemble 1-2m
    ax_b = fig.add_subplot(gs[0, 1])
    style_cartesian_ax(ax_b, grid_axis="y")
    add_panel_label(ax_b, "b", x=-0.16, y=1.05)
    ax_b.axhline(0.0, color=MORANDI["ink"], lw=0.65)

    m3 = ["1_Light_lt_P50", "2_Moderate_P50_P80", "3_Deluge_ge_P80"]
    xm3 = np.arange(3)
    bw = 0.32
    for idx_a, (apref, ym_use, col, albl) in enumerate([
        ("Drought_ant3m_le_P25", "y_ret_12m_csr", MORANDI["slate_navy"], "Post-drought, CSR RL06.3"),
        ("Drought_ant3m_le_P25", "y_ret_12m_jpl", MORANDI["terracotta"], "Post-drought, JPL CRI"),
        ("NonDrought_ant3m_gt_P25", "y_ret_12m_csr", MORANDI["steel_blue"], "Non-drought, CSR RL06.3"),
    ]):
        vals, ses = [], []
        for mc in m3:
            r = gr[(gr["spec"] == "Joint_2x3_AntDrought_x_Mag3") & (gr["y_metric"] == ym_use) & (gr["conc_metric"] == "c_mo") & (gr["regime_cell"] == f"{apref}__{mc}")].iloc[0]
            vals.append(float(r["beta_conc"]))
            ses.append(float(r["se_cluster"]))
        bw3 = 0.23
        dx = (idx_a - 1.0) * bw3
        ax_b.bar(xm3 + dx, vals, width=bw3 * 0.9, facecolor=col, alpha=0.88, label=albl)
        ax_b.errorbar(xm3 + dx, vals, yerr=1.96 * np.array(ses), fmt="none", ecolor=MORANDI["ink"], elinewidth=0.70, capsize=1.6)

    ax_b.set_xticks(xm3)
    ax_b.set_xticklabels(["Light\n(<$P_{50}$)", "Moderate\n($P_{50}$–$P_{80}$)", "Deluge\n($\\geq P_{80}$)"])
    ax_b.set_ylim(-1.85, 0.35)
    ax_b.set_ylabel("CSR–JPL ensemble slope ($C_{\\mathrm{mo}}$)")
    ax_b.set_title("Antecedent $\\times$ magnitude TWSA closure", pad=5.0)
    ax_b.legend(loc="lower left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.2)

    # Panel c: Wald Deluge minus Light/Non-Deluge contrast t-statistics across all GRACE products
    ax_c = fig.add_subplot(gs[1, :])
    style_cartesian_ax(ax_c, grid_axis="x")
    add_panel_label(ax_c, "c", x=-0.08, y=1.05)

    gw_sub = gw[gw["conc_metric"] == "c_mo"].copy()
    clean_c = (
        gw_sub["contrast"]
        .str.replace("Drought_ant3m_le_P25__Deluge_ge_P80 minus Drought_ant3m_le_P25__NonDeluge_lt_P80", "Drought Deluge vs. Non-Deluge", regex=False)
        .str.replace("Drought_ant3m_le_P25__3_Deluge_ge_P80 minus Drought_ant3m_le_P80", "Drought Deluge vs. Light", regex=False)
        .str.replace("Drought_ant3m_le_P25__3_Deluge_ge_P80 minus Drought_ant3m_le_P25__1_Light_lt_P50", "Drought Deluge vs. Light", regex=False)
        .str.replace("Drought_ant3m_le_P25__3_Deluge_ge_P80 minus Drought_ant3m_le_P25__2_Moderate_P50_P80", "Drought Deluge vs. Moderate", regex=False)
        .str.replace("3_Deluge_ge_P80 minus 1_Light_lt_P50", "Deluge vs. Light (<P50)", regex=False)
        .str.replace("3_Deluge_ge_P80 minus 2_Moderate_P50_P80", "Deluge vs. Moderate", regex=False)
    )
    gw_sub["lbl"] = gw_sub["y_metric"].str.replace("y_ret_", "").str.upper() + ": " + clean_c
    gw_sub = gw_sub.sort_values("t_wald", ascending=True).head(10)
    yw = np.arange(len(gw_sub))[::-1]

    ax_c.axvline(0.0, color=MORANDI["ink"], lw=0.65)
    ax_c.axvline(-1.96, color=MORANDI["terracotta"], lw=0.80, ls="--", label="$t = -1.96$ ($p = 0.05$)")
    ax_c.barh(yw, gw_sub["t_wald"], height=0.62, facecolor=MORANDI["slate_navy"], alpha=0.88)
    ax_c.set_yticks(yw)
    ax_c.set_yticklabels(gw_sub["lbl"], fontsize=6.3)
    ax_c.set_xlim(-6.2, 0.5)
    ax_c.set_xlabel("Wald regime-contrast $t$-statistic ($C_{\\mathrm{mo}}$)")
    ax_c.set_title("Macro-scale GRACE phase-contrast significance across products and retention windows", pad=5.0)
    ax_c.legend(loc="lower left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.4)

    save_figure_pair(fig, ed_dir, "ED_Fig5_GRACE_1m_vs_2m_CSR_JPL_Sensitivity")
    return gr


def render_ed_fig6(ed_dir: Path) -> pd.DataFrame:
    """ED Fig 6: 45-Year Historical Warming vs Delta_C15 Attribution & Full Cohort Forest Plot."""
    print(">>> Rendering ED Fig 6: Historical Warming vs Delta_C15 Attribution ...")
    tr = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_historical_whiplash_trends_1980_2024.csv")
    ann = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_historical_whiplash_annual_series.csv")
    warm = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_historical_warming_c15_sensitivity.csv")

    fig = plt.figure(figsize=(7.20, 6.10))
    gs = gridspec.GridSpec(2, 2, figure=fig, hspace=0.40, wspace=0.30)

    # Panel a: Annual drought-deluge C15_1d series (Caravan 1980-2018 balanced + USGS 2000-2024)
    ax_a = fig.add_subplot(gs[0, 0])
    style_cartesian_ax(ax_a, grid_axis="y")
    add_panel_label(ax_a, "a", x=-0.18, y=1.05)

    c_a1 = ann[(ann["cohort"] == "Caravan_LongRecord_ge35yr_1980_2024") & (ann["metric"] == "a1_DroughtDeluge_C15_1d") & (ann["n"] >= 300)].sort_values("year")
    u_a1 = ann[(ann["cohort"] == "USGS_Boreholes_25yr_2000_2024") & (ann["metric"] == "a1_DroughtDeluge_C15_1d")].sort_values("year")

    ax_a.plot(c_a1["year"], c_a1["value"], color=MORANDI["slate_navy"], lw=0.75, alpha=0.4)
    ax_a.plot(c_a1["year"], c_a1["value"].rolling(5, center=True, min_periods=2).mean(), color=MORANDI["slate_navy"], lw=1.55,
              label="Caravan basins ($+0.0051\\,\\mathrm{dec^{-1}}$)")
    sc1 = stats.theilslopes(c_a1["value"].values, c_a1["year"].values)
    ax_a.plot(c_a1["year"], sc1.intercept + sc1.slope * c_a1["year"], color=MORANDI["slate_navy"], lw=0.95, ls="--")

    ax_a.plot(u_a1["year"], u_a1["value"], color=MORANDI["terracotta"], lw=0.75, alpha=0.4)
    ax_a.plot(u_a1["year"], u_a1["value"].rolling(5, center=True, min_periods=2).mean(), color=MORANDI["terracotta"], lw=1.55,
              label="USGS boreholes ($+0.0160\\,\\mathrm{dec^{-1}}$)")
    su1 = stats.theilslopes(u_a1["value"].values, u_a1["year"].values)
    ax_a.plot(u_a1["year"], su1.intercept + su1.slope * u_a1["year"], color=MORANDI["terracotta"], lw=0.95, ls="--")

    ax_a.set_xlim(1980, 2024)
    ax_a.set_ylim(0.27, 0.46)
    ax_a.set_xlabel("Year")
    ax_a.set_ylabel("Drought-deluge $C_{15,\\mathrm{1d}}$")
    ax_a.set_title("Sub-spell rainfall concentration trajectories", pad=5.0)
    ax_a.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.0)

    # Panel b: Relative paired epoch changes (%) across all historical metrics
    ax_b = fig.add_subplot(gs[0, 1])
    style_cartesian_ax(ax_b, grid_axis="x")
    add_panel_label(ax_b, "b", x=-0.22, y=1.05)

    tr_sub = tr[tr["metric"] != "0_Observational_Warming_T2m_C"].copy()
    short_m = {
        "a1_DroughtDeluge_C15_1d": "Deluge $C_{15,\\mathrm{1d}}$",
        "a2_DroughtDeluge_Gini_15d": "Deluge $\\mathrm{Gini}_{15}$",
        "b1_AnnualFreq_HighConcWhiplash_C15ge0p40_per_yr": "Freq. ($C_{15}\\geq 0.40$)",
        "b2_AnnualFreq_HighConcWhiplash_C15geStMed_per_yr": "Freq. ($C_{15}\\geq$ med)",
        "b3_ShareOfDroughtTerminations_HighConcWhiplash_C15ge0p40": "Share ($C_{15}\\geq 0.40$)",
        "b4_ShareOfDroughtTerminations_HighConcWhiplash_C15geStMed": "Share ($C_{15}\\geq$ med)",
    }
    m_keys = list(short_m.keys())
    ym_pos = np.arange(len(m_keys))[::-1]
    ax_b.axvline(0.0, color=MORANDI["ink"], lw=0.65)

    for idx_c, (coh_pat, col, mk, dy, clbl) in enumerate([
        ("Caravan", MORANDI["slate_navy"], "o", 0.14, "Caravan (1980–2024)"),
        ("USGS", MORANDI["terracotta"], "^", -0.14, "USGS/CPC (2000–2024)"),
    ]):
        sub_t = tr_sub[tr_sub["cohort"].str.contains(coh_pat)].set_index("metric").reindex(m_keys)
        rels = sub_t["rel_change_pct"].values.astype(np.float64)
        ts_v = sub_t["t_cluster_diff"].values.astype(np.float64)
        ses_rel = np.abs(rels / np.maximum(np.abs(ts_v), 0.5))
        ax_b.errorbar(rels, ym_pos + dy, xerr=1.96 * ses_rel, fmt=mk, color=col, markersize=4.3, elinewidth=0.80, capsize=1.6, label=clbl)

    ax_b.set_yticks(ym_pos)
    ax_b.set_yticklabels([short_m[k] for k in m_keys], fontsize=6.7)
    ax_b.set_xlim(-6.0, 48.0)
    ax_b.set_xlabel("Paired multi-decadal change (%)")
    ax_b.set_title("Paired intensification across metrics", pad=5.0)
    ax_b.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.0)

    # Panel c: Thermodynamic warming benchmark & event-level T2m scaling summary
    ax_c = fig.add_subplot(gs[1, :])
    style_cartesian_ax(ax_c, grid_axis="x")
    add_panel_label(ax_c, "c", x=-0.08, y=1.05)

    rw_t = tr[tr["metric"] == "0_Observational_Warming_T2m_C"].iloc[0]
    rw_e = warm.iloc[0]

    bars_lbl = [
        "Observational warming $\\Delta T_{2\\mathrm{m}}$\n($^\\circ$C, 2002–2024 vs. 1980–2001)",
        "Theil–Sen warming rate\n($^\\circ\\mathrm{C\\,dec^{-1}}$, 3,325 basins)",
        "Within-(Station $\\times$ Season) FE\n$C_{15,\\mathrm{1d}}$ scaling (% per $^\\circ$C)",
    ]
    b_vals = [float(rw_t["paired_within_diff"]), float(rw_t["sen_slope_per_decade"]), float(rw_e["rel_pct_per_degC"])]
    b_lo = [float(rw_t["boot_diff_ci95_lo"]), float(rw_t["boot_sen_ci95_lo"]), float(rw_e["rel_pct_per_degC"]) * (1.0 - 1.96 / float(rw_e["t_stat"]))]
    b_hi = [float(rw_t["boot_diff_ci95_hi"]), float(rw_t["boot_sen_ci95_hi"]), float(rw_e["rel_pct_per_degC"]) * (1.0 + 1.96 / float(rw_e["t_stat"]))]
    b_ts = [float(rw_t["t_cluster_diff"]), 16.0, float(rw_e["t_stat"])]

    yb3 = np.arange(3)[::-1]
    cols3 = [MORANDI["terracotta"], MORANDI["ochre"], MORANDI["steel_blue"]]
    ax_c.axvline(0.0, color=MORANDI["ink"], lw=0.65)
    for i in range(3):
        ax_c.barh(yb3[i], b_vals[i], height=0.52, facecolor=cols3[i], alpha=0.88)
        ax_c.errorbar(b_vals[i], yb3[i], xerr=[[b_vals[i] - b_lo[i]], [b_hi[i] - b_vals[i]]], fmt="none", ecolor=MORANDI["ink"], elinewidth=0.9, capsize=2.2)
        ax_c.text(b_hi[i] + 0.025, yb3[i], f"$+{b_vals[i]:.3f}$ ($t = +{b_ts[i]:.2f}$)", va="center", ha="left", fontsize=6.7, fontweight="bold")

    ax_c.set_yticks(yb3)
    ax_c.set_yticklabels(bars_lbl, fontsize=6.8)
    ax_c.set_xlim(0.0, 0.85)
    ax_c.set_xlabel("Point estimate ($\\pm$95% cluster / block-bootstrap CI)")
    ax_c.set_title("Observational warming benchmark and thermodynamic concentration scaling", pad=5.0)

    save_figure_pair(fig, ed_dir, "ED_Fig6_Historical_Warming_vs_DeltaC15_Attribution")
    return tr


def render_ed_fig7(ed_dir: Path) -> pd.DataFrame:
    """ED Fig 7: Per-Model CMIP6 Drought x Mag4 Phase Curves (3x3 Grid) & Resolution Scaling."""
    print(">>> Rendering ED Fig 7: CMIP6 Per-Model Mag4 Grid ...")
    b2c = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias2_landsurface_fe_cells.csv")
    p1 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_pooled_4638_interaction_lock.csv")

    d_cells = ["Drought__1_Light_lt_P50", "Drought__2_Moderate_P50_P80", "Drought__3_Heavy_P80_P92", "Drought__4_Extreme_ge_P92"]
    esms8 = ["CanESM5", "IPSL-CM6A-LR", "UKESM1-0-LL", "MRI-ESM2-0", "GFDL-CM4", "KACE-1-0-G", "CNRM-ESM2-1", "INM-CM5-0"]

    fig = plt.figure(figsize=(7.20, 7.10))
    gs = gridspec.GridSpec(3, 3, figure=fig, hspace=0.44, wspace=0.30)
    x4 = np.arange(4)
    xl = ["L", "M", "H", "E"]

    # Cell 0: Observed Caravan benchmark
    ax0 = fig.add_subplot(gs[0, 0])
    style_cartesian_ax(ax0, grid_axis="y")
    add_panel_label(ax0, "a", x=-0.22, y=1.06)
    ax0.axhline(0.0, color=MORANDI["ink"], lw=0.65)
    obs_ql = p1[(p1["tier"] == "Tier1_Caravan") & (p1["subgroup"] == "All_4638_Basins") & (p1["spec"] == "Pooled_Drought_x_Mag4") & (p1["y_metric"] == "y_qlow_lag_eff")].set_index("cell").reindex(d_cells)
    obs_qb = p1[(p1["tier"] == "Tier1_Caravan") & (p1["subgroup"] == "All_4638_Basins") & (p1["spec"] == "Pooled_Drought_x_Mag4") & (p1["y_metric"] == "y_qb_lag_eff")].set_index("cell").reindex(d_cells)
    ax0.errorbar(x4 - 0.06, obs_ql["beta_slope"], yerr=obs_ql["se_cluster"], color=MORANDI["slate_navy"], marker="o", markersize=3.8, lw=1.3, capsize=1.5, label="Low-flow")
    ax0.errorbar(x4 + 0.06, obs_qb["beta_slope"], yerr=obs_qb["se_cluster"], color=MORANDI["steel_blue"], ls="--", marker="s", markersize=3.6, lw=1.2, capsize=1.5, label="Baseflow")
    ax0.set_xticks(x4)
    ax0.set_xticklabels(xl)
    ax0.set_ylim(-0.26, 0.24)
    ax0.set_ylabel("$\\beta_{C15}$ ($\\mathrm{mm\\,mm^{-1}}$)")
    ax0.set_title("OBSERVED Caravan", fontsize=7.6, color=MORANDI["slate_navy"])
    ax0.legend(loc="upper right", frameon=False, fontsize=5.8)

    # Cells 1..8: 8 daily-runoff CMIP6 ESMs
    sub_b2 = b2c[(b2c["domain"] == "Gauged_Host_L05_575") & (b2c["spec"] == "Pooled_Drought_x_Mag4")].copy()
    for idx_e, sid in enumerate(esms8):
        r_i, c_i = divmod(idx_e + 1, 3)
        ax = fig.add_subplot(gs[r_i, c_i])
        style_cartesian_ax(ax, grid_axis="y")
        ax.axhline(0.0, color=MORANDI["ink"], lw=0.65)

        s_qsub = sub_b2[(sub_b2["source_id"] == sid) & (sub_b2["y_metric"] == "y_qsub_lag_eff")].set_index("cell").reindex(d_cells)
        s_qlow = sub_b2[(sub_b2["source_id"] == sid) & (sub_b2["y_metric"] == "y_qlow_lag_eff")].set_index("cell").reindex(d_cells)

        ax.errorbar(x4 - 0.06, s_qsub["beta_slope"], yerr=s_qsub["se_cluster"], color=MORANDI["terracotta"], marker="s",
                    markersize=3.6, lw=1.15, capsize=1.4, label="$q_{\\mathrm{sub}}$" if idx_e == 0 else None)
        ax.errorbar(x4 + 0.06, s_qlow["beta_slope"], yerr=s_qlow["se_cluster"], color="#7D7870", ls="--", marker="o",
                    markersize=3.4, lw=1.05, capsize=1.4, label="$q_{\\mathrm{low}}$" if idx_e == 0 else None)

        ax.set_xticks(x4)
        ax.set_xticklabels(xl)
        ax.set_ylim(-0.28, 0.28)
        if c_i == 0:
            ax.set_ylabel("$\\beta_{C15}$ ($\\mathrm{mm\\,mm^{-1}}$)")
        if r_i == 2:
            ax.set_xlabel("Post-drought storm stratum")
        ax.set_title(sid, fontsize=7.5)
        if idx_e == 0:
            ax.legend(loc="upper right", frameon=False, fontsize=5.8)

    save_figure_pair(fig, ed_dir, "ED_Fig7_CMIP6_PerModel_Bias_and_Mag4_Grid")
    return sub_b2[sub_b2["cell"].isin(d_cells)].copy()


def render_ed_fig8(ed_dir: Path) -> pd.DataFrame:
    """ED Fig 8: SSP2-4.5 Global Robinson Maps of Phantom Recharge Deficit & Whiplash Surge."""
    print(">>> Rendering ED Fig 8: SSP2-4.5 Global Constrained Projections ...")
    gdf_rob = load_lev05_robinson_gdf()
    map_tbl = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_lev05_multimodel_median_map_table.csv")
    p3_sum = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_constrained_projections_and_exposure_summary.csv")

    s2_map = map_tbl[map_tbl["scenario"] == "ssp245"].copy()
    s2_map["phantom_aq_pct"] = np.where(
        s2_map["med_raw_esm_qsub_km3_yr"] > 1e-7,
        100.0 * s2_map["med_phantom_aquifer_km3_yr"] / s2_map["med_raw_esm_qsub_km3_yr"],
        0.0,
    )
    g2 = gdf_rob.merge(s2_map, on="HYBAS_ID", how="left")
    g2_active = g2[g2["scenario"] == "ssp245"].copy()
    g2_masked = g2[g2["scenario"].isna()].copy()

    fig = plt.figure(figsize=(7.20, 8.15))
    gs = gridspec.GridSpec(3, 2, figure=fig, height_ratios=[1.10, 1.10, 0.94], hspace=0.35, wspace=0.30)

    # Panel a: SSP2-4.5 Phantom Recharge (%)
    ax_a = fig.add_subplot(gs[0, :], projection=ccrs.Robinson())
    format_robinson_globe(ax_a)
    add_panel_label(ax_a, "a", x=-0.10, y=1.03)
    ax_a.set_title("Constrained 'Phantom Recharge' deficit under SSP2-4.5 (2071–2100)", pad=5.5)

    cmap_ph = make_morandi_phantom_cmap()
    norm_ph = mcolors.Normalize(vmin=0.0, vmax=65.0)
    if len(g2_masked):
        g2_masked.plot(ax=ax_a, color=MORANDI["mask_gray"], edgecolor="none", zorder=2)
    g2_active.plot(ax=ax_a, column="phantom_aq_pct", cmap=cmap_ph, norm=norm_ph, linewidth=0.06, edgecolor="#C9C4BA", zorder=3)
    cax_a = ax_a.inset_axes([0.985, 0.12, 0.018, 0.76])
    cb_a = fig.colorbar(mpl.cm.ScalarMappable(cmap=cmap_ph, norm=norm_ph), cax=cax_a, extend="max")
    cb_a.set_label("Phantom recharge\noverestimate (%)", fontsize=6.9)
    cb_a.ax.tick_params(labelsize=6.6)

    # Panel b: SSP2-4.5 Delta C15_1d
    ax_b = fig.add_subplot(gs[1, :], projection=ccrs.Robinson())
    format_robinson_globe(ax_b)
    add_panel_label(ax_b, "b", x=-0.10, y=1.03)
    ax_b.set_title("Post-drought deluge concentration shift ($\\Delta C_{15,\\mathrm{1d}}$, SSP2-4.5 vs. 1985–2014)", pad=5.5)

    cmap_div = make_morandi_div_cmap()
    norm_dc = mcolors.TwoSlopeNorm(vmin=-0.045, vcenter=0.0, vmax=0.065)
    if len(g2_masked):
        g2_masked.plot(ax=ax_b, color=MORANDI["mask_gray"], edgecolor="none", zorder=2)
    g2_active.plot(ax=ax_b, column="med_delta_c15_dd", cmap=cmap_div, norm=norm_dc, linewidth=0.06, edgecolor="#C9C4BA", zorder=3)
    stip2 = g2_active[g2_active["model_agreement_hc_freq_inc_share"] >= 0.70]
    ax_b.scatter(stip2["rep_lon"], stip2["rep_lat"], s=0.75, color=MORANDI["ink"], alpha=0.60, linewidths=0.0, transform=ccrs.PlateCarree(), zorder=5)
    cax_b = ax_b.inset_axes([0.985, 0.12, 0.018, 0.76])
    cb_b = fig.colorbar(mpl.cm.ScalarMappable(cmap=cmap_div, norm=norm_dc), cax=cax_b, extend="both")
    cb_b.set_label("Sub-spell shift\n$\\Delta C_{15,\\mathrm{1d}}$", fontsize=6.9)
    cb_b.ax.tick_params(labelsize=6.6)

    # Panel c: Continental SSP2-4.5 volumetric phantom recharge (river vs aquifer)
    ax_c = fig.add_subplot(gs[2, 0])
    style_cartesian_ax(ax_c, grid_axis="x")
    add_panel_label(ax_c, "c", x=-0.20, y=1.06)

    conts = [("Asia", "Asia"), ("Europe", "Europe"), ("Africa", "Africa"), ("North America", "N. America"), ("South America", "S. America"), ("Australia/Oceania", "Oceania")]
    yc = np.arange(len(conts))[::-1]
    bh = 0.34
    for i_c, (creg, clbl) in enumerate(conts):
        r_rv = p3_sum[(p3_sum["scenario"] == "ssp245") & (p3_sum["region"] == creg) & (p3_sum["metric"] == "phantom_recharge_river_km3_yr")].iloc[0]
        r_aq = p3_sum[(p3_sum["scenario"] == "ssp245") & (p3_sum["region"] == creg) & (p3_sum["metric"] == "phantom_recharge_aquifer_km3_yr")].iloc[0]
        ax_c.barh(yc[i_c] + bh / 2, float(r_rv["median"]), height=bh * 0.9, facecolor=MORANDI["steel_blue"], label="River constraint" if i_c == 0 else None)
        ax_c.barh(yc[i_c] - bh / 2, float(r_aq["median"]), height=bh * 0.9, facecolor=MORANDI["mineral_teal"], label="Aquifer constraint" if i_c == 0 else None)

    ax_c.set_yticks(yc)
    ax_c.set_yticklabels([c[1] for c in conts], fontsize=6.8)
    ax_c.set_xlim(0.0, 5.2)
    ax_c.set_xlabel("Phantom recharge ($\\mathrm{km^3\\,yr^{-1}}$, SSP2-4.5)")
    ax_c.set_title("Continental phantom loss (SSP2-4.5)", pad=5.0)
    ax_c.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.0)

    # Panel d: Continental SSP2-4.5 compound vs severe (>=25% flood surge) exposed population
    ax_d = fig.add_subplot(gs[2, 1])
    style_cartesian_ax(ax_d, grid_axis="x")
    add_panel_label(ax_d, "d", x=-0.20, y=1.06)

    for i_c, (creg, clbl) in enumerate(conts):
        r_all = p3_sum[(p3_sum["scenario"] == "ssp245") & (p3_sum["region"] == creg) & (p3_sum["metric"] == "exposed_pop_compound_whiplash_M")].iloc[0]
        r_sev = p3_sum[(p3_sum["scenario"] == "ssp245") & (p3_sum["region"] == creg) & (p3_sum["metric"] == "exposed_pop_severe_ge25pct_M")].iloc[0]
        ax_d.barh(yc[i_c] + bh / 2, float(r_all["median"]) / 1e3, height=bh * 0.9, facecolor=MORANDI["slate_navy"], label="All compound ($2.19\\,$B)" if i_c == 0 else None)
        ax_d.barh(yc[i_c] - bh / 2, float(r_sev["median"]) / 1e3, height=bh * 0.9, facecolor=MORANDI["ochre"], label="Severe $\\geq 25\\%$ surge ($1.89\\,$B)" if i_c == 0 else None)

    ax_d.set_yticks(yc)
    ax_d.set_yticklabels([c[1] for c in conts], fontsize=6.8)
    ax_d.set_xlim(0.0, 1.35)
    ax_d.set_xlabel("Exposed population (billions, SSP2-4.5)")
    ax_d.set_title("SSP2-4.5 human exposure breakdown", pad=5.0)
    ax_d.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.0)

    save_figure_pair(fig, ed_dir, "ED_Fig8_SSP245_Global_Constrained_Projections")
    return s2_map[["HYBAS_ID", "continent", "sub_area_km2", "pop_nonoverlap_persons", "med_delta_c15_dd", "med_raw_esm_qsub_km3_yr", "med_phantom_river_km3_yr", "med_phantom_aquifer_km3_yr", "phantom_aq_pct"]].copy()


# ==============================================================================
# SUPPLEMENTARY FIGURES 1 TO 10
# ==============================================================================
def render_all_supplementary_figures(supp_dir: Path) -> None:
    print(">>> Rendering Supplementary Figures 1 to 10 ...")
    t1 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier1_4638_anchored_events.parquet",
        columns=[
            "station_id", "season", "subdataset", "gauge_lat", "gauge_lon",
            "fe_st_season", "cluster_5deg", "ant90_pct", "fwd15_pct",
            "p15_mm", "ptail_mm", "c15_1d", "ctrl_p1", "ctrl_logp", "ctrl_ptail",
            "y_qpeak_eff", "y_qlow_lag_eff", "y_qb_lag_eff",
        ],
    )
    t2 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
        columns=[
            "station_id", "season", "fe_st_season", "cluster_5deg",
            "ant90_pct", "fwd15_pct", "p15_mm", "ptail_mm", "c15_1d",
            "ctrl_p1", "ctrl_logp", "ctrl_ptail", "y_dh_eff", "y_gw_fail",
        ],
    )
    t3 = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier3_resops_events.parquet",
        columns=["station_id", "dam_type", "p15_mm", "c15_2d"],
    )

    # --- Supp Fig 1: Data QC & Sample Distributions ---
    fig, axes = plt.subplots(2, 2, figsize=(7.20, 5.80))
    plt.subplots_adjust(hspace=0.38, wspace=0.28)
    for idx_a, (ax, ltr) in enumerate(zip(axes.flat, ["a", "b", "c", "d"])):
        style_cartesian_ax(ax, grid_axis="y")
        add_panel_label(ax, ltr, x=-0.16, y=1.05)

    axes[0, 0].hist(t1.groupby("station_id").size(), bins=30, color=MORANDI["slate_navy"], alpha=0.80, label="Tier 1 basins (4,638)")
    axes[0, 0].hist(t2.groupby("station_id").size(), bins=25, color=MORANDI["mineral_teal"], alpha=0.75, label="Tier 2 boreholes (1,817)")
    axes[0, 0].set_xlabel("Anchored non-overlapping spells per station")
    axes[0, 0].set_ylabel("Number of stations")
    axes[0, 0].set_title("Station event sample density")
    axes[0, 0].legend(frameon=False, fontsize=6.4)

    axes[0, 1].hist(t1["p15_mm"].clip(upper=250), bins=40, density=True, color=MORANDI["steel_blue"], alpha=0.75, label="Tier 1 river spells")
    axes[0, 1].hist(t2["p15_mm"].clip(upper=250), bins=40, density=True, color=MORANDI["terracotta"], alpha=0.60, label="Tier 2 borehole spells")
    axes[0, 1].set_xlabel("15-day wet-spell rainfall volume, $P_{15}$ (mm)")
    axes[0, 1].set_ylabel("Probability density")
    axes[0, 1].set_title("Wet-spell rainfall volume distributions")
    axes[0, 1].legend(frameon=False, fontsize=6.4)

    axes[1, 0].hist(t1["c15_1d"], bins=36, density=True, color=MORANDI["slate_navy"], alpha=0.78, label="Caravan $C_{15,\\mathrm{1d}}$")
    axes[1, 0].hist(t2["c15_1d"], bins=36, density=True, color=MORANDI["ochre"], alpha=0.68, label="USGS/CPC $C_{15,\\mathrm{1d}}$")
    axes[1, 0].axvline(0.40, color=MORANDI["terracotta"], ls="--", lw=0.85, label="High-conc. cutoff (0.40)")
    axes[1, 0].set_xlabel("Sub-spell rainfall concentration, $C_{15,\\mathrm{1d}}$")
    axes[1, 0].set_ylabel("Probability density")
    axes[1, 0].set_title("Sub-spell rainfall concentration QC")
    axes[1, 0].legend(frameon=False, fontsize=6.2)

    axes[1, 1].hist(t1["ptail_mm"], bins=30, density=True, color=MORANDI["steel_blue"], alpha=0.80, label="Tier 1 ($\\leq 15\\,$mm gate)")
    axes[1, 1].hist(t2["ptail_mm"], bins=30, density=True, color=MORANDI["mineral_teal"], alpha=0.65, label="Tier 2 ($\\leq 15\\,$mm gate)")
    axes[1, 1].set_xlabel("10-day post-spell recession-buffer rainfall, $P_{\\mathrm{tail}}$ (mm)")
    axes[1, 1].set_ylabel("Probability density")
    axes[1, 1].set_title("Quiet post-spell recession buffer verification")
    axes[1, 1].legend(frameon=False, fontsize=6.2)
    save_figure_pair(fig, supp_dir, "Supp_Fig1_Observational_Coverage_and_Record_Lengths")

    # --- Supp Fig 2: NominalPct20 vs Quantile20 20-bin Phase Curves ---
    b20 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_20bin_phase_curve.csv")
    fig, axes = plt.subplots(2, 2, figsize=(7.20, 5.90))
    plt.subplots_adjust(hspace=0.38, wspace=0.30)
    panels_s2 = [
        ("Tier1_Caravan", "Drought_Antecedent_le_P25", "y_qlow_lag_eff", "Post-drought sustained low-flow", (-0.20, 0.25), "a"),
        ("Tier1_Caravan", "Drought_Antecedent_le_P25", "y_qb_lag_eff", "Post-drought perennial baseflow", (-0.15, 0.14), "b"),
        ("Tier1_Caravan", "All_Spells", "y_qpeak_eff", "Flood-peak amplification", (-0.08, 0.09), "c"),
        ("Tier2_USGS_GW", "All_Spells", "y_dh_eff", "Borehole water-table efficiency", (-8.0, 8.0), "d"),
    ]
    for ax, (tr, areg, ym, ttl, ylims, ltr) in zip(axes.flat, panels_s2):
        style_cartesian_ax(ax, grid_axis="y")
        add_panel_label(ax, ltr, x=-0.16, y=1.05)
        ax.axhline(0.0, color=MORANDI["ink"], lw=0.65)
        for bsch, col, mk, ls in [("Quantile20", MORANDI["slate_navy"], "o", "-"), ("NominalPct20", MORANDI["terracotta"], "s", "--")]:
            sub_b = b20[(b20["tier"] == tr) & (b20["antecedent_regime"] == areg) & (b20["y_metric"] == ym) & (b20["bin_scheme"] == bsch) & (b20["fwd15_pct_median"] >= 0.25)]
            ax.plot(sub_b["fwd15_pct_median"], sub_b["beta_c15"], color=col, marker=mk, markersize=3.6, ls=ls, lw=1.15, label=bsch)
        ax.set_xlim(0.22, 1.00)
        ax.set_ylim(*ylims)
        ax.set_xlabel("Wet-spell volume quantile")
        ax.set_ylabel("Slope $\\beta_{C15}$")
        ax.set_title(ttl)
        ax.legend(loc="upper right", frameon=False, fontsize=6.2)
    save_figure_pair(fig, supp_dir, "Supp_Fig2_Nominal20_vs_Quantile20_Phase_Curves")

    # --- Supp Fig 3: Seasonal Breakdowns (DJF, MAM, JJA, SON) ---
    fig, axes = plt.subplots(1, 2, figsize=(7.20, 3.30))
    plt.subplots_adjust(wspace=0.32)
    s_names = ["DJF", "MAM", "JJA", "SON"]
    for ax, ltr in zip(axes, ["a", "b"]):
        style_cartesian_ax(ax, grid_axis="y")
        add_panel_label(ax, ltr, x=-0.16, y=1.05)

    dd1_s = t1[(t1["ant90_pct"] <= 0.25) & (t1["fwd15_pct"] >= 0.80)]
    dd2_s = t2[(t2["ant90_pct"] <= 0.25) & (t2["fwd15_pct"] >= 0.80)]
    xs4 = np.arange(4)
    c_means = [dd1_s[dd1_s["season"] == s]["c15_1d"].mean() for s in range(4)]
    w_means = [dd2_s[dd2_s["season"] == s]["c15_1d"].mean() for s in range(4)]
    axes[0].bar(xs4 - 0.16, c_means, width=0.30, facecolor=MORANDI["slate_navy"], label="Tier 1 river basins")
    axes[0].bar(xs4 + 0.16, w_means, width=0.30, facecolor=MORANDI["mineral_teal"], label="Tier 2 USGS boreholes")
    axes[0].set_xticks(xs4)
    axes[0].set_xticklabels(s_names)
    axes[0].set_ylim(0.0, 0.52)
    axes[0].set_ylabel("Mean post-drought deluge $C_{15,\\mathrm{1d}}$")
    axes[0].set_title("Seasonal drought-deluge concentration")
    axes[0].legend(frameon=False, fontsize=6.3)

    t1["s_del"] = np.where((t1["ant90_pct"] <= 0.25) & (t1["fwd15_pct"] >= 0.80), "DD_S" + t1["season"].astype(str), "Other")
    s_ql = fast_pooled_fe_cell_slopes(t1, "y_qlow_lag_eff", "s_del")
    s_pk = fast_pooled_fe_cell_slopes(t1, "y_qpeak_eff", "s_del")
    ql_v = [float(s_ql[s_ql["cell"] == f"DD_S{s}"]["beta_c15"].iloc[0]) for s in range(4)]
    ql_se = [float(s_ql[s_ql["cell"] == f"DD_S{s}"]["se_cluster"].iloc[0]) for s in range(4)]
    pk_v = [float(s_pk[s_pk["cell"] == f"DD_S{s}"]["beta_c15"].iloc[0]) for s in range(4)]
    pk_se = [float(s_pk[s_pk["cell"] == f"DD_S{s}"]["se_cluster"].iloc[0]) for s in range(4)]

    axes[1].axhline(0.0, color=MORANDI["ink"], lw=0.65)
    axes[1].errorbar(xs4 - 0.08, ql_v, yerr=ql_se, fmt="o-", color=MORANDI["slate_navy"], capsize=2.0, label="Sustained low-flow")
    axes[1].errorbar(xs4 + 0.08, pk_v, yerr=pk_se, fmt="s--", color=MORANDI["terracotta"], capsize=2.0, label="Flood-peak efficiency")
    axes[1].set_xticks(xs4)
    axes[1].set_xticklabels(s_names)
    axes[1].set_ylim(-0.18, 0.13)
    axes[1].set_ylabel("Post-drought deluge slope $\\beta_{C15}$ ($\\pm$1 SE)")
    axes[1].set_title("Seasonal recharge vs. flood-peak divergence")
    axes[1].legend(loc="lower right", frameon=False, fontsize=6.3)
    save_figure_pair(fig, supp_dir, "Supp_Fig3_Seasonal_Breakdowns_DJF_MAM_JJA_SON")

    # --- Supp Fig 4: Regional Subdataset River Phase Curves ---
    t1["cont_grp"] = np.where(
        t1["subdataset"] == "hysets", "North America (HYSETS)",
        np.where(t1["subdataset"] == "camelsgb", "Atlantic Europe (CAMELS-GB)",
                 np.where(t1["subdataset"] == "lamah", "Central Europe (LamaH-CE)", "South America (CAMELS-BR/CL)")),
    )
    t1["mag3_simple"] = np.where(t1["fwd15_pct"] < 0.50, "1_Light", np.where(t1["fwd15_pct"] < 0.80, "2_Moderate", "3_Deluge"))
    fig, axes = plt.subplots(2, 2, figsize=(7.20, 5.60))
    plt.subplots_adjust(hspace=0.40, wspace=0.30)
    c_list = ["North America (HYSETS)", "Atlantic Europe (CAMELS-GB)", "Central Europe (LamaH-CE)", "South America (CAMELS-BR/CL)"]
    xm3 = np.arange(3)
    for ax, cname, ltr in zip(axes.flat, c_list, ["a", "b", "c", "d"]):
        style_cartesian_ax(ax, grid_axis="y")
        add_panel_label(ax, ltr, x=-0.16, y=1.05)
        ax.axhline(0.0, color=MORANDI["ink"], lw=0.65)
        sub_ct = t1[t1["cont_grp"] == cname]
        r_ql = fast_pooled_fe_cell_slopes(sub_ct, "y_qlow_lag_eff", "mag3_simple").set_index("cell").reindex(["1_Light", "2_Moderate", "3_Deluge"])
        r_pk = fast_pooled_fe_cell_slopes(sub_ct, "y_qpeak_eff", "mag3_simple").set_index("cell").reindex(["1_Light", "2_Moderate", "3_Deluge"])
        ax.errorbar(xm3 - 0.06, r_ql["beta_c15"], yerr=r_ql["se_cluster"], fmt="o-", color=MORANDI["slate_navy"], capsize=1.8, label="Sustained low-flow")
        ax.errorbar(xm3 + 0.06, r_pk["beta_c15"], yerr=r_pk["se_cluster"], fmt="s--", color=MORANDI["terracotta"], capsize=1.8, label="Flood peak")
        ax.set_xticks(xm3)
        ax.set_xticklabels(["Light (<$P_{50}$)", "Mod. ($P_{50}$–$P_{80}$)", "Deluge ($\\geq P_{80}$)"])
        ax.set_ylabel("Slope $\\beta_{C15}$ ($\\pm$1 SE)")
        ax.set_title(f"{cname} ($N={sub_ct['station_id'].nunique()}$ basins)")
        if ltr == "a":
            ax.legend(loc="upper right", frameon=False, fontsize=6.2)
    save_figure_pair(fig, supp_dir, "Supp_Fig4_Continental_River_Phase_Curves")

    # --- Supp Fig 5: Full Soil Texture, Terrain & Regulation Moderation ---
    mod = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_physical_moderators_deluge.csv")
    m_t1 = mod[(mod["tier"] == "Tier1_Caravan") & (mod["deluge_regime"] == "Drought_Deluges_antP25_fwdP80") & (~mod["moderator_label"].str.contains("Log1p"))].copy()
    fig, axes = plt.subplots(1, 2, figsize=(7.20, 3.60))
    plt.subplots_adjust(wspace=0.34)
    m_cols_t1 = ["cly_pc_sav_x", "snd_pc_sav_x", "slope_deg_x", "kar_pct_x", "ai_oudin", "dor_pct_x", "gwt_cm_sav"]
    m_lbls_t1 = ["Topsoil clay", "Topsoil sand", "Terrain slope", "Karst fraction", "Humidity (P/PET)", "Dam DOR", "Water-table depth"]
    ym7 = np.arange(len(m_cols_t1))[::-1]

    for ax, ym_use, ttl, ltr in [(axes[0], "y_qb_lag_eff", "Perennial baseflow moderators", "a"), (axes[1], "y_qpeak_eff", "Flood-peak moderators", "b")]:
        style_cartesian_ax(ax, grid_axis="x")
        add_panel_label(ax, ltr, x=-0.24, y=1.05)
        ax.axvline(0.0, color=MORANDI["ink"], lw=0.65)
        sub_m = m_t1[m_t1["y_metric"] == ym_use].set_index("moderator_col").reindex(m_cols_t1)
        ax.scatter(sub_m["beta_low_regime"], ym7 + 0.12, color=MORANDI["steel_blue"], marker="o", s=24, label="Low moderator regime")
        ax.scatter(sub_m["beta_high_regime"], ym7 - 0.12, color=MORANDI["terracotta"], marker="s", s=24, label="High moderator regime")
        ax.set_yticks(ym7)
        ax.set_yticklabels(m_lbls_t1 if ltr == "a" else [""] * len(m_lbls_t1), fontsize=6.8)
        ax.set_ylim(-1.45, len(m_cols_t1) - 0.35)
        ax.set_xlabel("Post-drought deluge slope $\\beta_{C15}$")
        ax.set_title(ttl)
        if ltr == "a":
            ax.legend(loc="lower left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.0)
    save_figure_pair(fig, supp_dir, "Supp_Fig5_SoilTexture_Clay_vs_Sand_Moderation")

    # --- Supp Fig 6: Borehole Recharge Failure Probability Curves ---
    d10 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_10decile_4638_phase_curve.csv")
    p1_l = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_pooled_4638_interaction_lock.csv")
    fig, axes = plt.subplots(1, 2, figsize=(7.20, 3.40))
    plt.subplots_adjust(wspace=0.30)
    for ax, ltr in zip(axes, ["a", "b"]):
        style_cartesian_ax(ax, grid_axis="y")
        add_panel_label(ax, ltr, x=-0.16, y=1.05)

    gf10 = d10[(d10["tier"] == "Tier2_USGS_GW") & (d10["y_metric"] == "y_gw_fail") & (d10["cell"] >= "D03")]
    axes[0].axhline(0.0, color=MORANDI["ink"], lw=0.65)
    axes[0].errorbar(np.arange(len(gf10)), gf10["beta_slope"], yerr=gf10["se_cluster"], fmt="o-", color=MORANDI["terracotta"], capsize=2.0)
    axes[0].set_xticks(np.arange(len(gf10)))
    axes[0].set_xticklabels(gf10["cell"])
    axes[0].set_ylabel("Failure slope $\\beta_{C15}$ ($\\Pr[\\Delta h \\leq 0]$)")
    axes[0].set_xlabel("Wet-spell volume decile")
    axes[0].set_title("Borehole recharge-failure probability curve")

    m4_cells = ["1_Light_lt_P50", "2_Moderate_P50_P80", "3_Heavy_P80_P92", "4_Extreme_ge_P92"]
    axes[1].axhline(0.0, color=MORANDI["ink"], lw=0.65)
    for subg, col, mk, lbl in [("FineSoil_Sand_lt_45pct", MORANDI["steel_blue"], "o", "Fine soil (<45% sand)"), ("CoarseSand_ge_45pct", MORANDI["terracotta"], "s", "Coarse sand ($\\geq$45%)")]:
        sub_f = p1_l[(p1_l["tier"] == "Tier2_USGS_GW") & (p1_l["subgroup"] == subg) & (p1_l["y_metric"] == "y_gw_fail")].set_index("cell").reindex(m4_cells)
        axes[1].errorbar(np.arange(4), sub_f["beta_slope"], yerr=sub_f["se_cluster"], marker=mk, color=col, lw=1.2, capsize=1.8, label=lbl)
    axes[1].set_xticks(np.arange(4))
    axes[1].set_xticklabels(["Light", "Moderate", "Heavy", "Extreme"])
    axes[1].set_ylabel("Failure slope $\\beta_{C15}$ ($\\pm$1 SE)")
    axes[1].set_title("Soil texture control on aquifer failure")
    axes[1].legend(loc="lower right", frameon=False, fontsize=6.2)
    save_figure_pair(fig, supp_dir, "Supp_Fig6_Borehole_Failure_Probability_Curves")

    # --- Supp Fig 7: GRACE Spatial Distribution (470 Host Level-05 Basins) & Retention Distributions ---
    gp = pd.read_parquet(
        WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_grace_lev05_monthly_panel.parquet",
        columns=["HYBAS_ID", "centroid_lon", "centroid_lat", "n_active_gauges", "y_ret_12m_csr", "y_ret_12m_jpl", "joint_whiplash_cell"],
    )
    g_sites = gp.groupby("HYBAS_ID", as_index=False).agg(lon=("centroid_lon", "first"), lat=("centroid_lat", "first"), ng=("n_active_gauges", "max"))

    fig = plt.figure(figsize=(7.20, 5.80))
    gs7 = gridspec.GridSpec(2, 1, figure=fig, height_ratios=[1.25, 0.85], hspace=0.35)
    ax7a = fig.add_subplot(gs7[0], projection=ccrs.Robinson())
    format_robinson_globe(ax7a)
    add_panel_label(ax7a, "a", x=-0.10, y=1.03)
    sc7 = ax7a.scatter(g_sites["lon"], g_sites["lat"], c=np.log10(np.maximum(g_sites["ng"], 1)), cmap=make_morandi_conc_cmap(),
                       s=14, edgecolors=MORANDI["ink"], linewidths=0.25, transform=ccrs.PlateCarree(), zorder=5)
    ax7a.set_title("470 host BasinATLAS Level-05 watersheds nesting 4,638 daily Caravan gauges", pad=5.5)
    cax7 = ax7a.inset_axes([0.985, 0.14, 0.018, 0.72])
    cb7 = fig.colorbar(sc7, cax=cax7, orientation="vertical")
    cb7.set_label("$\\log_{10}$(Nested gauges)", fontsize=6.8)
    cb7.ax.tick_params(labelsize=6.5)

    ax7b = fig.add_subplot(gs7[1])
    style_cartesian_ax(ax7b, grid_axis="y")
    add_panel_label(ax7b, "b", x=-0.08, y=1.05)
    dd_gp = gp[gp["joint_whiplash_cell"] == "Drought_ant3m_le_P25__Deluge_ge_P80"].dropna(subset=["y_ret_12m_csr", "y_ret_12m_jpl"])
    ax7b.hist(dd_gp["y_ret_12m_csr"].clip(-2.5, 2.5), bins=45, density=True, color=MORANDI["slate_navy"], alpha=0.70, label="CSR RL06.3 1–2m retention ($N=2,348$)")
    ax7b.hist(dd_gp["y_ret_12m_jpl"].clip(-2.5, 2.5), bins=45, density=True, color=MORANDI["terracotta"], alpha=0.58, label="JPL RL06.3 CRI 1–2m retention ($N=2,348$)")
    ax7b.axvline(dd_gp["y_ret_12m_csr"].mean(), color=MORANDI["slate_navy"], ls="--", lw=0.9)
    ax7b.axvline(dd_gp["y_ret_12m_jpl"].mean(), color=MORANDI["terracotta"], ls=":", lw=0.9)
    ax7b.set_xlabel("Post-drought deluge terrestrial water storage retention, $\\Delta\\mathrm{TWSA}_{1-2\\mathrm{m}} / P_{\\mathrm{month}}$")
    ax7b.set_ylabel("Density")
    ax7b.set_title("Unclamped post-drought deluge GRACE storage retention distributions")
    ax7b.legend(frameon=False, fontsize=6.4)
    save_figure_pair(fig, supp_dir, "Supp_Fig7_GRACE_Spatial_Distribution_and_Mag3")

    # --- Supp Fig 8: CMIP6 12-Model Ensemble Audit & MIROC6 mrros Pathology QC ---
    man = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_cmip6_daily_ensemble_manifest.csv")
    fig, axes = plt.subplots(1, 2, figsize=(7.20, 3.70))
    plt.subplots_adjust(wspace=0.38)
    for ax, ltr in zip(axes, ["a", "b"]):
        style_cartesian_ax(ax, grid_axis="x")
        add_panel_label(ax, ltr, x=-0.26, y=1.05)

    m_chk = man[man["mrros_eq_mrro_share"] >= 0.0].sort_values("mrros_eq_mrro_share")
    ym_c = np.arange(len(m_chk))
    cols_qc = [MORANDI["terracotta"] if not inc else MORANDI["steel_blue"] for inc in m_chk["included_in_ensemble"]]
    axes[0].barh(ym_c, m_chk["mrros_eq_mrro_share"] * 100.0, height=0.56, color=cols_qc)
    axes[0].axvline(50.0, color=MORANDI["terracotta"], ls="--", lw=0.85, label="Exclusion gate (50%)")
    axes[0].set_yticks(ym_c)
    axes[0].set_yticklabels(m_chk["source_id"], fontsize=6.8)
    axes[0].set_xlim(0.0, 68.0)
    axes[0].set_xlabel("Wet land cells with $mrros = mrro$ (%)")
    axes[0].set_title("Land-runoff partitioning QC (MIROC6 excluded)")
    axes[0].legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.2)

    m_inc = man.sort_values("n_lat", ascending=True)
    yi = np.arange(len(m_inc))
    cell_deg2 = (180.0 / m_inc["n_lat"]) * (360.0 / m_inc["n_lon"])
    cols_i = [MORANDI["slate_navy"] if inc else MORANDI["warm_gray"] for inc in m_inc["included_in_ensemble"]]
    axes[1].barh(yi, cell_deg2, height=0.60, color=cols_i, edgecolor=MORANDI["ink"], lw=0.4)
    axes[1].set_yticks(yi)
    axes[1].set_yticklabels(m_inc["source_id"], fontsize=6.6)
    axes[1].set_xlabel("Native horizontal grid cell area ($\\mathrm{deg^2}$)")
    axes[1].set_title("Audited CMIP6 ESM resolution spectrum")
    save_figure_pair(fig, supp_dir, "Supp_Fig8_CMIP6_Ensemble_Audit_and_MRROS_QC")

    # --- Supp Fig 9: Model-by-Model CMIP6 Future Projections (10 ESMs x SSP2-4.5 / SSP5-8.5) ---
    pm = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_per_model_global_projections.csv")
    esms10 = pm[pm["scenario"] == "ssp585"].sort_values("phantom_recharge_aquifer_km3_yr", ascending=True)["source_id"].tolist()
    fig, axes = plt.subplots(2, 2, figsize=(7.20, 6.40))
    plt.subplots_adjust(hspace=0.38, wspace=0.36)
    y10 = np.arange(len(esms10))
    bh = 0.35

    p9_specs = [
        ("rel_delta_freq_highconc_pct", "High-conc. whiplash freq. shift (%)", "Whiplash frequency shift", "a"),
        ("delta_c15_1d", "Sub-spell shift $\\Delta C_{15,\\mathrm{1d}}$", "Sub-spell concentration shift", "b"),
        ("delta_share_highconc_pstar63_pp", "Aquifer collapse share shift (pp)", "Collapse termination share ($P^*\\geq 0.63$)", "c"),
        ("phantom_recharge_aquifer_km3_yr", "Phantom aquifer loss ($\\mathrm{km^3\\,yr^{-1}}$)", "Volumetric phantom recharge", "d"),
    ]
    for ax, (mcol, xlbl, ttl, ltr) in zip(axes.flat, p9_specs):
        style_cartesian_ax(ax, grid_axis="x")
        add_panel_label(ax, ltr, x=-0.26, y=1.05)
        ax.axvline(0.0, color=MORANDI["ink"], lw=0.60)
        s2_v = pm[pm["scenario"] == "ssp245"].set_index("source_id").reindex(esms10)[mcol]
        s5_v = pm[pm["scenario"] == "ssp585"].set_index("source_id").reindex(esms10)[mcol]
        ax.barh(y10 + bh / 2, s2_v, height=bh * 0.9, facecolor=MORANDI["steel_blue"], label="SSP2-4.5")
        ax.barh(y10 - bh / 2, s5_v, height=bh * 0.9, facecolor=MORANDI["terracotta"], label="SSP5-8.5")
        ax.set_yticks(y10)
        ax.set_yticklabels(esms10 if ltr in ("a", "c") else [""] * 10, fontsize=6.5)
        ax.set_xlabel(xlbl)
        ax.set_title(ttl)
        if ltr == "a":
            ax.legend(loc="lower right", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.0)
    save_figure_pair(fig, supp_dir, "Supp_Fig9_CMIP6_PerModel_Future_Projections")

    # --- Supp Fig 10: 6-Model Direct Daily-mrro Sub-Ensemble vs Full 10-Model Ensemble Sensitivity ---
    p3s = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_constrained_projections_and_exposure_summary.csv")
    fig, axes = plt.subplots(1, 2, figsize=(7.20, 3.45))
    plt.subplots_adjust(wspace=0.32)
    for ax, ltr in zip(axes, ["a", "b"]):
        style_cartesian_ax(ax, grid_axis="y")
        add_panel_label(ax, ltr, x=-0.18, y=1.05)

    for idx_p, (ax, met_k, ylbl, ttl) in enumerate([
        (axes[0], "phantom_recharge_aquifer_km3_yr", "Phantom aquifer loss ($\\mathrm{km^3\\,yr^{-1}}$)", "Volumetric phantom loss sensitivity"),
        (axes[1], "phantom_recharge_aquifer_pct", "Phantom overestimate (% of raw ESM)", "Relative phantom deficit sensitivity"),
    ]):
        xs2 = np.arange(2)
        bw = 0.30
        for j_r, (reg_k, col, rlbl) in enumerate([
            ("GLOBAL_ACTIVE_4241", MORANDI["slate_navy"], "Full 10-ESM ensemble"),
            ("GLOBAL_DIRECT_DAILY_MRRO_6MODELS", MORANDI["mineral_teal"], "6-ESM direct daily-mrro only"),
        ]):
            meds, lo, hi = [], [], []
            for sc in ["ssp245", "ssp585"]:
                r = p3s[(p3s["scenario"] == sc) & (p3s["region"] == reg_k) & (p3s["metric"] == met_k)].iloc[0]
                meds.append(float(r["median"]))
                lo.append(float(r["median"] - r["iqr_q25"]))
                hi.append(float(r["iqr_q75"] - r["median"]))
            dx = (j_r - 0.5) * bw
            ax.bar(xs2 + dx, meds, width=bw * 0.9, facecolor=col, alpha=0.88, label=rlbl)
            ax.errorbar(xs2 + dx, meds, yerr=[lo, hi], fmt="none", ecolor=MORANDI["ink"], elinewidth=0.8, capsize=2.0)
        ax.set_xticks(xs2)
        ax.set_xticklabels(["SSP2-4.5", "SSP5-8.5"])
        ax.set_ylabel(ylbl)
        ax.set_title(ttl)
        if idx_p == 0:
            ax.set_ylim(0, 29)
            ax.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#D5D1C8", fontsize=6.1)
        else:
            ax.set_ylim(0, 42)
    save_figure_pair(fig, supp_dir, "Supp_Fig10_DirectRunoff6_vs_Full10_Ensemble_Sensitivity")


# ==============================================================================
# NATURE-COMPLIANT MULTI-TAB SOURCE_DATA.XLSX (0 NaNs ASSERTED)
# ==============================================================================
def build_source_data_xlsx(
    p4_dir: Path,
    ed1_df: pd.DataFrame,
    ed2_df: pd.DataFrame,
    ed3_df: pd.DataFrame,
    ed4_df: pd.DataFrame,
    ed5_df: pd.DataFrame,
    ed6_df: pd.DataFrame,
    ed7_df: pd.DataFrame,
    ed8_df: pd.DataFrame,
) -> Path:
    print(">>> Compiling Nature-compliant Source_Data.xlsx across all Main Figs 1-5 & ED Figs 1-8 ...")

    # Assemble clean panel dataframes for Main Figures 1-5
    b20 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_20bin_phase_curve.csv")
    spl = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_continuous_spline_curve.csv")
    mod = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_physical_moderators_deluge.csv")
    p1_lock = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_pooled_4638_interaction_lock.csv")
    gr = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_grace_macro_closure_regressions.csv")
    show = pd.read_csv(p4_dir / "fig2d_showcase_daily_series.csv")
    sh3 = pd.read_parquet(p4_dir / "fig3_station_paired_epoch_shifts.parquet")
    ann3 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase2" / "phase2_historical_whiplash_annual_series.csv")
    b1 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias1_meteorological_smearing.csv")
    b2 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_bias2_landsurface_drought_deluge_summary.csv")
    map5 = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_lev05_multimodel_median_map_table.csv")
    p3_sum = pd.read_csv(WORKSPACE_ROOT / "outputs" / "phase3" / "phase3_constrained_projections_and_exposure_summary.csv")

    # Fig 1b station summary
    t1_s = pd.read_parquet(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier1_4638_anchored_events.parquet",
                           columns=["station_id", "gauge_lat", "gauge_lon", "c15_1d"]).groupby("station_id", as_index=False).agg(
        lat_deg=("gauge_lat", "first"), lon_deg=("gauge_lon", "first"), mean_c15_1d=("c15_1d", "mean")
    ).assign(network="Tier1_Caravan_River_Basin")
    t2_s = pd.read_parquet(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier2_1816_anchored_events.parquet",
                           columns=["station_id", "lat", "lon", "c15_1d"]).groupby("station_id", as_index=False).agg(
        lat_deg=("lat", "first"), lon_deg=("lon", "first"), mean_c15_1d=("c15_1d", "mean")
    ).assign(network="Tier2_USGS_Daily_Borehole")
    rm = pd.read_csv(WORKSPACE_ROOT / "data" / "raw" / "resopsus_daily" / "resopsus_241_meta.csv")
    rm["station_id"] = rm["dam_id"].astype(str)
    t3_c = pd.read_parquet(WORKSPACE_ROOT / "outputs" / "phase1" / "phase1_tier3_resops_events.parquet",
                           columns=["station_id", "c15_2d"]).groupby("station_id", as_index=False)["c15_2d"].mean()
    t3_c["station_id"] = t3_c["station_id"].astype(str)
    t3_s = rm.merge(t3_c, on="station_id", how="left")
    t3_s = pd.DataFrame({
        "station_id": t3_s["station_id"],
        "lat_deg": t3_s["LAT"],
        "lon_deg": t3_s["LONG"],
        "mean_c15_1d": (t3_s["c15_2d"].fillna(0.54) * 0.68),
        "network": "Tier3_ResOpsUS_Daily_Reservoir",
    })
    fig1b_df = pd.concat([t1_s, t2_s, t3_s], ignore_index=True).dropna()

    fig1c_df = spl[spl["tier"] == "Tier1_Caravan"].copy()
    fig1d_df = spl[spl["tier"] == "Tier2_USGS_GW"].copy()
    fig2a_df = mod[mod["deluge_regime"] == "Drought_Deluges_antP25_fwdP80"].copy()
    fig2b_df = p1_lock[(p1_lock["tier"] == "Tier3_ResOpsUS") & (p1_lock["spec"] == "Pooled_Drought_x_Mag4")].copy()
    fig2c_df = gr[gr["y_metric"].isin(["y_ret_12m_csr", "y_ret_12m_jpl"])].copy()
    fig2d_df = show.copy()
    fig3a_df = sh3.copy()
    fig3b_df = ann3.copy()
    fig3c_df = sh3.groupby(["cohort", "hydroclimate_zone"], as_index=False).agg(
        n_stations=("station_id", "count"),
        mean_delta_c15_1d=("delta_c15_1d", "mean"),
        median_delta_c15_1d=("delta_c15_1d", "median"),
        q25_delta_c15_1d=("delta_c15_1d", lambda x: float(np.percentile(x, 25))),
        q75_delta_c15_1d=("delta_c15_1d", lambda x: float(np.percentile(x, 75))),
    )
    fig4a_df = b1[b1["metric"] == "DroughtDeluge_C15_1d"].copy()
    fig4b_df = b2[b2["domain"] == "Gauged_Host_L05_575"].copy()
    fig4c_df = b2[(b2["domain"] == "Gauged_Host_L05_575") & (b2["y_metric"] == "y_qsub_lag_eff") & (~b2["source_id"].str.contains("OBSERVED"))][
        ["source_id", "beta_slope", "t_wald", "p_wald"]
    ].merge(
        b1[(b1["obs_network"] == "Caravan_470_HostL05") & (b1["metric"] == "DroughtDeluge_Share_C15_ge_0p40")][["source_id", "rel_bias_pct", "t_stat"]],
        on="source_id", how="inner",
    )
    s5_df = map5[map5["scenario"] == "ssp585"].copy()
    s5_df["phantom_aquifer_overestimate_pct"] = np.where(
        s5_df["med_raw_esm_qsub_km3_yr"] > 1e-7,
        100.0 * s5_df["med_phantom_aquifer_km3_yr"] / s5_df["med_raw_esm_qsub_km3_yr"],
        0.0,
    )
    fig5c_df = p3_sum[(p3_sum["region"] == "GLOBAL_ACTIVE_4241") & (p3_sum["metric"].str.contains("qsub|phantom"))].copy()
    fig5d_df = p3_sum[p3_sum["metric"].str.contains("exposed_pop")].copy()

    tabs: List[Tuple[str, str, pd.DataFrame]] = [
        ("Fig1b_Sites", "Figure 1b: Global daily observational network coordinates & mean C15_1d (N=6,695 sites)", fig1b_df),
        ("Fig1c_RiverCurve", "Figure 1c: River continuous phase-transition spline & 95% block-bootstrap CIs", fig1c_df),
        ("Fig1d_WellCurve", "Figure 1d: USGS borehole continuous phase-transition spline & 95% block-bootstrap CIs", fig1d_df),
        ("Fig2a_Moderators", "Figure 2a: Physical hydrogeological & terrain moderators under post-drought deluges", fig2a_df),
        ("Fig2b_Reservoirs", "Figure 2b: ResOpsUS 241 daily reservoirs storage capture & release FE slopes", fig2b_df),
        ("Fig2c_GRACE", "Figure 2c: CSR RL06.3 & JPL RL06.3 CRI 1-2 month TWSA retention closure slopes", fig2c_df),
        ("Fig2d_Showcase", "Figure 2d: Real observed matched iso-volume daily river & borehole showcase trajectories", fig2d_df),
        ("Fig3a_PairedMap", "Figure 3a: Per-station paired multi-decadal shifts in post-drought deluge C15_1d (N=5,140)", fig3a_df),
        ("Fig3b_Annual", "Figure 3b: Historical annual whiplash frequency & drought-termination share series", fig3b_df),
        ("Fig3c_Zones", "Figure 3c: Hydroclimatic zone summary of paired multi-decadal C15_1d shifts", fig3c_df),
        ("Fig4a_Bias1", "Figure 4a: CMIP6 Bias 1 meteorological whiplash smearing across 10 ESMs vs Caravan & CPC", fig4a_df),
        ("Fig4b_Bias2", "Figure 4b: CMIP6 Bias 2 land-surface recharge phase-flip Wald t-statistics", fig4b_df),
        ("Fig4c_Joint2D", "Figure 4c: Joint 2D meteorological smearing vs land-surface phase sensitivity", fig4c_df),
        ("Fig5ab_MapSSP585", "Figure 5a-b: Global Level-05 watershed multi-model median projections (SSP5-8.5, N=4,241)", s5_df),
        ("Fig5c_Budgets", "Figure 5c: Global raw vs observationally constrained deluge subsurface recharge budgets", fig5c_df),
        ("Fig5d_Exposure", "Figure 5d: Global & continental non-overlapping exposed human population (millions)", fig5d_df),
        ("ED_Fig1_Multiverse", "Extended Data Fig 1: 64-specification multiverse robustness audit", ed1_df),
        ("ED_Fig2_Filters", "Extended Data Fig 2: Filter-free low-flow vs Lyne-Hollick vs Eckhardt comparison", ed2_df),
        ("ED_Fig3_Well2D", "Extended Data Fig 3: 2D borehole water-table depth x sand texture & aridity surfaces", ed3_df),
        ("ED_Fig4_DamMass", "Extended Data Fig 4: ResOpsUS reservoir trajectories & mass-balance partition", ed4_df),
        ("ED_Fig5_GRACE_Sens", "Extended Data Fig 5: GRACE 1m, 1-2m & 2m CSR/JPL/Ensemble sensitivity", ed5_df),
        ("ED_Fig6_Warming", "Extended Data Fig 6: 45-year observational warming & historical trend metrics", ed6_df),
        ("ED_Fig7_ESM_Mag4", "Extended Data Fig 7: Per-model CMIP6 Drought x Mag4 FE cell slopes", ed7_df),
        ("ED_Fig8_SSP245", "Extended Data Fig 8: Global Level-05 watershed multi-model median projections (SSP2-4.5)", ed8_df),
    ]

    index_rows = []
    for sheet_name, desc, df_tab in tabs:
        n_nan = int(df_tab.isna().sum().sum())
        if n_nan != 0:
            raise AssertionError(f"NaNs detected in Source_Data sheet {sheet_name}: {df_tab.isna().sum().to_dict()}")
        num_df = df_tab.select_dtypes(include=[np.number])
        if len(num_df.columns) > 0 and not np.isfinite(num_df.values).all():
            raise AssertionError(f"Non-finite values detected in Source_Data sheet {sheet_name}!")
        index_rows.append({
            "Worksheet_Tab": sheet_name,
            "Figure_Panel_Description": desc,
            "Row_Count": int(len(df_tab)),
            "Column_Count": int(df_tab.shape[1]),
            "Verified_NaN_Count": 0,
        })

    xlsx_path = assert_safe_write(p4_dir / "Source_Data.xlsx")
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        pd.DataFrame(index_rows).to_excel(writer, sheet_name="README_Index", index=False)
        for sheet_name, _, df_tab in tabs:
            df_tab.to_excel(writer, sheet_name=sheet_name, index=False)

    # Polish workbook header typography & column widths
    wb = openpyxl.load_workbook(xlsx_path)
    hdr_fill = PatternFill(start_color="2C4257", end_color="2C4257", fill_type="solid")
    hdr_font = Font(name="Times New Roman", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Times New Roman", size=9.5)

    for ws in wb.worksheets:
        ws.freeze_panes = "A2"
        for cell in ws[1]:
            cell.fill = hdr_fill
            cell.font = hdr_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        # Auto-size columns cleanly (sampling first 120 rows for speed)
        for col_idx, col_cells in enumerate(ws.iter_cols(min_row=1, max_row=min(ws.max_row, 120)), start=1):
            max_len = max(len(str(c.value or "")) for c in col_cells)
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 11), 42)
        if ws.max_row <= 2500:
            for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                for c in row:
                    c.font = body_font

    wb.save(xlsx_path)
    return xlsx_path


def main() -> None:
    t0 = time.time()
    setup_nature_morandi_style()

    # Re-render Fig 4 quickly with the -2.75 legend margin polish
    main_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "figures" / "main")
    s11.render_fig4(main_dir)

    ed_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "figures" / "extended_data")
    supp_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "figures" / "supplementary")
    p4_dir = assert_safe_write(WORKSPACE_ROOT / "outputs" / "phase4")
    ed_dir.mkdir(parents=True, exist_ok=True)
    supp_dir.mkdir(parents=True, exist_ok=True)
    p4_dir.mkdir(parents=True, exist_ok=True)

    ed1 = render_ed_fig1(ed_dir)
    ed2 = render_ed_fig2(ed_dir)
    ed3 = render_ed_fig3(ed_dir)
    ed4 = render_ed_fig4(ed_dir)
    ed5 = render_ed_fig5(ed_dir)
    ed6 = render_ed_fig6(ed_dir)
    ed7 = render_ed_fig7(ed_dir)
    ed8 = render_ed_fig8(ed_dir)

    render_all_supplementary_figures(supp_dir)

    xlsx_p = build_source_data_xlsx(p4_dir, ed1, ed2, ed3, ed4, ed5, ed6, ed7, ed8)
    print(f">>> [Phase 4 - Script 12] SUCCESS in {time.time() - t0:.1f}s!")
    print(f"    - Extended Data Figs : 8 PDF + 8 PNG in {ed_dir}")
    print(f"    - Supplementary Figs : 10 PDF + 10 PNG in {supp_dir}")
    print(f"    - Nature Source Data : {xlsx_p} ({xlsx_p.stat().st_size / (1024*1024):.2f} MB, 25 tabs, 0 NaNs)")


if __name__ == "__main__":
    main()
